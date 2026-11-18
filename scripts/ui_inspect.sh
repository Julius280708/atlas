#!/bin/zsh
# Non-intrusive UI inspection: ATLAS runs in the background (never takes focus), is navigated by
# notification and captured by window ID — safe to use while someone is working on the Mac.
#   ui_inspect.sh launch <datadir> [light|dark]
#   ui_inspect.sh nav <section[/route/id]>  e.g. notebook/note/1, learning/programme/1, exams/exam/1
#   ui_inspect.sh shot <out.png>
#   ui_inspect.sh quit
set -euo pipefail
T=${0:A:h}/tools/inspect
ROOT=${0:A:h:h}
case $1 in
  launch)
    pkill -x ATLAS 2>/dev/null || true; sleep 1
    ATLAS_INSPECT=1 ATLAS_NO_BACKGROUND=1 ATLAS_DATA_DIR=$2 ATLAS_APPEARANCE=${3:-light} \
      $ROOT/app/.build/debug/ATLAS >/tmp/atlas-ui.log 2>&1 &
    for i in {1..40}; do $T shot /dev/null >/dev/null 2>&1 && break; sleep 0.5; done
    sleep 5 ;;
  nav) $T nav "$2"; sleep ${3:-3} ;;
  shot) $T shot "$2" ;;
  quit) pkill -x ATLAS 2>/dev/null || true ;;
esac
