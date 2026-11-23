"""Calibration of the V4 verification (offline, finished runs with region 'final' texts).

    PYTHONPATH=. .venv/bin/python tests/live/hw_verify_calibration.py results.json:ref.json [...] [--agree 0.8]

Region truth: the letters/digits of a region's final text (review notes removed, the main reading of uncertain
passages kept) are matched to the best-fitting substring of the page reference (approximate substring matching);
a region is CORRECT when the edit distance is ≤ 5 % of its length. Content the region lost at its edges is not seen here
(that is checked at page level: missing content). Regions with < 8 letters/digits (noise, labels) are left out. Reports for the stored verdicts and, with --agree, for
another agreement threshold:
  precision      share of VERIFIED regions that are correct  (trust)
  coverage       share of regions that are VERIFIED           (usefulness)
  FAR            incorrect regions that were VERIFIED / incorrect regions
  FRR            correct regions that were not VERIFIED / correct regions
  calibration    agreement bins → share correct
Page level: VERIFIED pages vs pages that are fully correct (every region correct and text CER ≤ 0.05)."""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


def sig(t: str) -> str:
    return "".join(re.findall(r"[a-z0-9äöüß]", re.sub(r"\\[A-Za-z]+", " ", t or "").lower()))


def substring_distance(a: str, ref: str) -> int:
    """Edit distance of `a` to the best-matching substring of `ref` (Sellers: free start and end in ref)."""
    if not a:
        return 0
    prev = [0] * (len(ref) + 1)
    for i, ca in enumerate(a, 1):
        cur = [i] + [0] * len(ref)
        for j, cr in enumerate(ref, 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cr))
        prev = cur
    return min(prev)


def main(specs: list[str], agree: float | None) -> None:
    import importlib
    from atlas_engine.handwriting.pipeline import detex
    from atlas_engine.handwriting.verify import _clean_marks
    rows, pages = [], []
    for spec in specs:
        res_path, ref_name = spec.split(":")[:2]
        os.environ["HW_REF"] = ref_name
        import hw_eval
        importlib.reload(hw_eval)
        ref = {(p["file"], p["page"]): p for p in json.loads(Path(hw_eval.REF).read_text())["pages"]}
        for pg in json.loads(Path(res_path).read_text())["pages"]:
            rp = ref[(pg["file"], pg["page"])]
            rec = json.loads((Path(pg["dir"]) / "recognition.json").read_text())
            v = rec.get("verification") or {}
            checks = {c["rid"]: c for c in (v.get("regions") or {}).get("items") or []}
            regs = [r for p in rec.get("pages", []) for r in p.get("regions", [])
                    if r.get("status") in ("read", "second_only", "unread")]
            texts = [detex("\\begin{document}" + _clean_marks(r.get("final") or "") + "\\end{document}") for r in regs]
            from atlas_engine.handwriting import verify as VV
            dens = {}
            for r_ in regs:
                f_ = r_.get("final") or ""
                if r_.get("status") == "read" and f_ and not VV.LF._MATH_SEG.search(f_):
                    dens.setdefault(r_.get("page"), []).append(VV.letters_per_width(f_, r_["box"]))
            pdens = {p_: sorted(v)[len(v) // 2] for p_, v in dens.items() if len(v) >= 3}
            ref_sig = sig(detex("\\begin{document}" + "\n".join(rp["text"]) + "\\end{document}"))
            all_ok = True
            for r, t in zip(regs, texts):
                a_ = sig(t)
                if len(a_) < 8:
                    continue
                err = substring_distance(a_, ref_sig) / len(a_)
                c = checks.get(r["rid"], {})
                ok = err <= 0.05
                all_ok &= ok
                rows.append({"file": pg["file"], "rid": r["rid"], "err": round(err, 3), "correct": ok,
                             "verified": bool(c.get("verified")), "agreement": c.get("agreement"),
                             "reasons": c.get("reasons"), "cls": c.get("class"), "source": c.get("source"),
                             "marks": (r.get("final") or "").count("\\unsicher") + (r.get("final") or "").count("\\pruefen"),
                             "chars": len(a_),
                             "strict": VV.strict_reasons(r.get("final") or "", r.get("box"), pdens.get(r.get("page")))})
            pages.append({"file": pg["file"], "page": pg["page"], "verdict": v.get("overall"), "all_regions_ok": all_ok})

    def report(name, verified_of):
        ver = [r for r in rows if verified_of(r)]
        cor = [r for r in rows if r["correct"]]
        inc = [r for r in rows if not r["correct"]]
        prec = sum(r["correct"] for r in ver) / len(ver) if ver else None
        print(f"{name}: regions {len(rows)}  correct {len(cor)}  verified {len(ver)}  "
              f"precision {prec if prec is None else round(prec, 3)}  coverage {round(len(ver) / max(1, len(rows)), 3)}  "
              f"FAR {round(sum(verified_of(r) for r in inc) / max(1, len(inc)), 3)}  "
              f"FRR {round(sum(not verified_of(r) for r in cor) / max(1, len(cor)), 3)}")
    if os.environ.get("CAL_DUMP"):
        Path(os.environ["CAL_DUMP"]).write_text(json.dumps(rows, ensure_ascii=False))
    report("stored verdicts", lambda r: r["verified"])
    if os.environ.get("CAL_STRICT"):
        report("V5 strict rules", lambda r: r["verified"] and not r["strict"])
    if agree is not None:
        def alt(r):
            rs = [x for x in (r["reasons"] or []) if not x.startswith("Leser stimmen")]
            return not rs and r["agreement"] is not None and r["agreement"] >= agree
        report(f"agreement ≥ {agree}", alt)
    print("calibration (agreement → share correct):")
    for lo, hi in ((0, 0.5), (0.5, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 0.95), (0.95, 1.01)):
        b = [r for r in rows if r["agreement"] is not None and lo <= r["agreement"] < hi]
        if b:
            print(f"  [{lo:.2f}, {min(hi, 1):.2f})  n={len(b):3}  correct {sum(r['correct'] for r in b) / len(b):.2f}")
    nv = [r for r in rows if r["agreement"] is None]
    if nv:
        print(f"  no second reading  n={len(nv)}  correct {sum(r['correct'] for r in nv) / len(nv):.2f}")
    pv = [p for p in pages if p["verdict"] == "VERIFIED"]
    print(f"pages {len(pages)}: VERIFIED {len(pv)} (of them fully correct {sum(p['all_regions_ok'] for p in pv)}); "
          f"fully correct pages {sum(p['all_regions_ok'] for p in pages)}; verdicts "
          f"{ {k: sum(1 for p in pages if p['verdict'] == k) for k in ('VERIFIED', 'NEEDS REVIEW', 'UNRELIABLE', 'FAILED')} }")


if __name__ == "__main__":
    args = sys.argv[1:]
    ag = None
    if "--agree" in args:
        i = args.index("--agree")
        ag = float(args[i + 1])
        args = args[:i] + args[i + 2:]
    main(args, ag)
