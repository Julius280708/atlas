"""Re-score saved evaluation runs with the current metric (same scorer for V1 and V2 outputs).

    PYTHONPATH=. .venv/bin/python tests/live/hw_rescore.py <results.json> [reference file name]

Reads each page's .tex from the run's document folder ("dir"), recomputes hw_eval.score_page and prints the summary.
Writes <results>_rescored.json. Used because the metric changed during V2 (the "could not be translated" placeholder no
longer counts as recognised text, \\unleserlich / \\par are not text) — old and new runs are compared on equal terms."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "live")]


def main(res_path: str, ref_name: str | None) -> None:
    if ref_name:
        os.environ["HW_REF"] = ref_name
    import hw_eval
    ref = json.loads(Path(hw_eval.REF).read_text())
    by_file = {p["file"]: p for p in ref["pages"]}
    res = json.loads(Path(res_path).read_text())
    for pg in res["pages"]:
        d = Path(pg["dir"])
        tex_files = [f for f in d.glob("*.tex")]
        if not tex_files:
            print("missing", d)
            continue
        pg["text"] = hw_eval.score_page(by_file[pg["file"]], tex_files[0].read_text())
    res["summary"] = hw_eval.summarise(res)
    out = Path(res_path).with_name(Path(res_path).stem + "_rescored.json")
    out.write_text(json.dumps(res, ensure_ascii=False, indent=1))
    for pg in res["pages"]:
        t = pg["text"]
        print(f"{pg['file']}: CER {t['cer']} WER {t['wer']} exact {t.get('math_exact')} sym {t.get('math_symbol_acc')} "
              f"missing {t.get('math_missing')} wrong_flagged {t.get('math_wrong_flagged')}/{t.get('math_wrong')}")
    s = res["summary"]
    print({k: s[k] for k in ("cer_mean", "wer_weighted", "math_n", "math_exact", "math_symbol_acc", "math_wrong",
                             "math_wrong_flagged", "math_silent_errors", "math_not_own_segment", "math_omitted", "math_correct_flagged", "words_wrong",
                             "words_wrong_flagged", "compile_ok")})


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
