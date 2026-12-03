"""Compare current production with the Phase 3 arms on one page set, with the unchanged ATLAS scorer (no models).

    PYTHONPATH=. <engine venv>/bin/python tests/live/nextgen/compare3.py dev26
    PYTHONPATH=. <engine venv>/bin/python tests/live/nextgen/compare3.py independent <reference.json>

Arms: production (current v8.1 pipeline, isolated data dir) · Chandra whole page, unguarded · Chandra + ink guard ·
Phase 3 hybrid (guard + witnesses + flags). Per arm: text CER/WER, word recall, formulas exact / symbol accuracy /
omitted — and reliability: how many misread words and wrong formulas carry a review mark, how many errors are SILENT
(wrong and not marked), and how many marks sit on correct words (review cost). Text and formulas are never combined.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests" / "live"), str(HERE)]

import hw_eval  # noqa: E402
from atlas_engine.handwriting.pipeline import detex  # noqa: E402
from score_bench import looping, refs, to_body, word_recall  # noqa: E402

OUT = Path.home() / "ATLAS-Dev" / "runs" / "phase3"


def score(ref: dict, body: str) -> dict:
    s = hw_eval.score_page(ref, body)
    plain = detex("\\begin{document}" + body + "\\end{document}")
    ww, wf = s["words_wrong"], s["words_wrong_flagged"]
    mw, mf = s.get("math_wrong", 0), s.get("math_wrong_flagged", 0)
    return {"cer": s["cer"], "wer": s["wer"], "word_recall": word_recall("\n".join(ref["text"]), plain),
            "formulas": len(s.get("math") or []), "formula_exact": sum(1 for m in s.get("math") or [] if m["exact"]),
            "formula_symbol_sum": sum(m["symbol_acc"] for m in s.get("math") or []),
            "formula_omitted": s.get("math_omitted", 0) or 0,
            "words_ref": s["words_ref"], "words_wrong": ww, "words_wrong_flagged": wf,
            "words_flagged_correct": s["words_flagged_correct"], "words_flagged_total": s["words_flagged_total"],
            "math_wrong": mw, "math_wrong_flagged": mf, "silent_errors": (ww - wf) + (mw - mf),
            "math_correct_flagged": sum(1 for m in s.get("math") or [] if m["exact"] and m.get("flagged"))}


def agg(rows: list[dict]) -> dict:
    if not rows:
        return {}
    n, S = len(rows), lambda k: sum(r[k] for r in rows)
    nf = S("formulas")
    return {"pages": n, "cer": round(S("cer") / n, 3), "wer": round(S("wer") / n, 3),
            "word_recall": round(S("word_recall") / n, 3),
            "formulas": nf, "formula_exact": round(S("formula_exact") / nf, 3) if nf else None,
            "formula_symbol_acc": round(S("formula_symbol_sum") / nf, 3) if nf else None,
            "formula_omitted": round(S("formula_omitted") / nf, 3) if nf else None,
            "words_wrong": S("words_wrong"), "words_wrong_flagged": S("words_wrong_flagged"),
            "math_wrong": S("math_wrong"), "math_wrong_flagged": S("math_wrong_flagged"),
            "silent_errors": S("silent_errors"), "flags_on_correct_words": S("words_flagged_correct"),
            "flags_on_correct_formulas": S("math_correct_flagged"),
            "s_per_page": round(sum(r["seconds"] or 0 for r in rows) / n, 1)}


def arms(set_name: str) -> dict[str, dict[str, tuple[str, float]]]:
    d = OUT / set_name
    out = {}
    prod = json.loads((d / "production_bodies.json").read_text()) if (d / "production_bodies.json").exists() else {}
    if prod:
        out["production (v8.1, no profile)"] = {k: (v["tex"], v["seconds"]) for k, v in prod.items()}
    for name, f in (("Chandra whole page, unguarded", "run_chandra_only.json"),
                    ("Chandra + ink guard", "run_chandra_guard.json"),
                    ("Phase 3 hybrid", "run_hybrid.json")):
        if (d / f).exists():
            run = json.loads((d / f).read_text())
            out[name] = {}
            for k, outs in run.items():
                if k.startswith("_"):
                    continue
                kept = [o for o in outs if o["text"].strip() and not looping(o["text"])]
                out[name][k] = ("\n\n".join(to_body(o["text"]) for o in kept), sum(o["seconds"] or 0 for o in outs))
    return out


def group_of(key: str, ref: dict) -> str:
    s = (ref.get("subject") or "").lower()
    for g, words in (("Religion", ["relig"]), ("Mathematik", ["mathe"]), ("Vorkurs", ["vk", "vorkurs"]),
                     ("Physik", ["physik"]), ("Latein", ["latein"]), ("Chemie", ["chem"])):
        if any(w in s or w in key.lower() for w in words):
            return g
    return "other"


def main():
    set_name = sys.argv[1]
    if set_name == "dev26":
        R = refs()
    else:
        R = {p.get("key") or f"{Path(p['file']).stem.replace(' ', '_')}_p{p['page']}": p
             for p in json.loads(Path(sys.argv[2]).read_text())["pages"]}
    A = arms(set_name)
    keys = sorted(set(R).intersection(*[set(v) for v in A.values()])) if A else []
    report = {"set": set_name, "pages": keys, "arms": {}}
    for name, bodies in A.items():
        rows = []
        for k in keys:
            r = score(R[k], bodies[k][0])
            rows.append({"key": k, "group": group_of(k, R[k]), "seconds": bodies[k][1], **r})
        groups = sorted({r["group"] for r in rows})
        report["arms"][name] = {"all": agg(rows), "groups": {g: agg([r for r in rows if r["group"] == g]) for g in groups},
                                "pages": rows}
    (OUT / set_name / "compare.json").write_text(json.dumps(report, ensure_ascii=False, indent=1))
    print(f"set {set_name}: {len(keys)} pages scored on every arm")
    print("| arm | CER | WER | word recall | formulas exact | symbol acc | omitted | wrong words marked | wrong formulas "
          "marked | silent errors | marks on correct words | marks on correct formulas | s/page |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for name, v in report["arms"].items():
        a = v["all"]
        print(f"| {name} | {a['cer']} | {a['wer']} | {a['word_recall']} | {a['formula_exact']} | {a['formula_symbol_acc']} | "
              f"{a['formula_omitted']} | {a['words_wrong_flagged']}/{a['words_wrong']} | {a['math_wrong_flagged']}/"
              f"{a['math_wrong']} | {a['silent_errors']} | {a['flags_on_correct_words']} | {a['flags_on_correct_formulas']} | {a['s_per_page']} |")
    for name, v in report["arms"].items():
        print(f"\n{name}")
        for g, a in v["groups"].items():
            print(f"  {g:12} n={a['pages']} CER {a['cer']} WER {a['wer']} recall {a['word_recall']} F {a['formula_exact']} "
                  f"sym {a['formula_symbol_acc']} silent {a['silent_errors']}")


if __name__ == "__main__":
    main()
