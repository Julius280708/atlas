#!/bin/zsh
# Visual smoke test of the screens that previously lacked inspection: Notebook (document, pages, LaTeX data),
# Examinations (open + graded), Knowledge Graph, Library, Research. Runs in the background inspection mode
# (never takes focus), captures each screen by window ID and checks:
#   * the capture contains a rendered screen (not blank),
#   * the app logged no decode errors (engine JSON ↔ Swift models).
# Usage: scripts/ui_smoke.sh [light|dark]
set -euo pipefail
ROOT=${0:A:h:h}
MODE=${1:-light}
OUT=${ATLAS_SMOKE_OUT:-$ROOT/build/ui-smoke}
DATA=$(mktemp -d /tmp/atlas-smoke-XXXX)
mkdir -p $OUT
cd $ROOT/engine
ATLAS_FIXTURE_DIR=$DATA .venv/bin/python tests/contract/dump_fixtures.py >/dev/null 2>&1
ids=$DATA/fixture_ids.json
nid=$(python3 -c "import json;print(json.load(open('$ids'))['nid'])")
eid=$(python3 -c "import json;print(json.load(open('$ids'))['graded'])")
oid=$(python3 -c "import json;print(json.load(open('$ids'))['open_exam'])")
cid=$(python3 -c "import json;print(json.load(open('$ids'))['concept'])")
(cd $ROOT/app && env -u TOOLCHAINS xcrun swift build >/dev/null)
I=$ROOT/scripts/ui_inspect.sh
$I launch $DATA $MODE
fail=0
VISION=$ROOT/app/.build/release/atlas-vision
[[ -x $VISION ]] || (cd $ROOT/app && env -u TOOLCHAINS xcrun swift build -c release --product atlas-vision >/dev/null)
check() {   # name, nav-command, expected text (all must be read back from the rendered window by OCR)
  local name=$1 nav=$2; shift 2
  $I nav "$nav" 4
  $I shot $OUT/$name-$MODE.png
  text=$($VISION ocr $OUT/$name-$MODE.png --langs en-US,de-DE | python3 -c "import sys,json;print(' '.join(l['text'] for l in json.load(sys.stdin)['lines']).lower())")
  missing=()
  for want in "$@"; do [[ $text == *${(L)want}* ]] || missing+=("$want"); done
  if (( ${#missing} )); then echo "FAIL $name: not on screen: ${missing[*]}"; fail=1; else echo "ok   $name ($*)"; fi
}
check notebook "notebook/note/$nid" "Hilbertraum" "Definition" "Dokument" "LaTeX" "Physik"
check exam-open "exams/exam/$oid" "Frage 1" "Completeness with an inner product" "Finite dimension only" "Wie sicher bist du"
check exam-graded "exams/exam/$eid" "Nach Konzept" "Antworten und Rückmeldung" "Genauigkeit"
check revision "exams/review" "Wiederholung" "Verteilte Wiederholung"
check graph "graph/concept/$cid" "Konzept" "Erklären" "Feynman"
check library "library" "Introduction to Quantum Mechanics" "Immatrikulation erforderlich" "Open Access"
check research "library/research" "Berichte" "Elektromagnetische Felder" "Recherche"
$I quit
# offline state: the engine cannot reach Ollama → a banner explains what still works
pkill -x ATLAS 2>/dev/null || true; sleep 1
ATLAS_INSPECT=1 ATLAS_NO_BACKGROUND=1 ATLAS_DATA_DIR=$DATA ATLAS_APPEARANCE=$MODE ATLAS_OLLAMA_URL=http://127.0.0.1:9 \
  $ROOT/app/.build/debug/ATLAS >>/tmp/atlas-ui.log 2>&1 &
sleep 10
check offline "home" "läuft nicht" "Ollama starten" "Erneut prüfen"
$I quit
if grep -q "decode error" /tmp/atlas-ui.log; then echo "FAIL: decode errors:"; grep "decode error" /tmp/atlas-ui.log; fail=1; fi
rm -rf $DATA
[[ $fail == 0 ]] && echo "UI smoke test passed ($MODE) — screenshots in $OUT" || exit 1
