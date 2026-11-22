"""Per reference line: what did each run read for it? (offline, stored runs only)

    PYTHONPATH=. .venv/bin/python tests/live/hw_line_analysis.py <out.json> run1.json:ref.json[:name] ...

The page text of each run is aligned word by word to the reference (difflib on normalised words); output words are
assigned to the reference line of the reference words they align with (inserted words to the preceding line). Per line:
the hypothesis text and its CER, the line class (prose / mixed / math — from the reference: share of characters inside
$…$), and per run the size of the reading unit that contained the line (lines of the region).
Also reports the line-order agreement: Kendall-type share of reference line pairs whose words appear in the same order."""
from __future__ import annotations

import difflib
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))


def line_class(t: str) -> str:
    m = sum(len(x) for x in re.findall(r"\$[^$]*\$", t))
    share = m / max(1, len(t))
    return "math" if share > 0.6 else "mixed" if share > 0.05 else "prose"


def hyps_per_line(ref_lines: list[str], plain: str):
    from atlas_engine.handwriting.training import norm_text
    rw, owner = [], []
    for i, l in enumerate(ref_lines):
        ws = norm_text(l).split()
        rw += ws
        owner += [i] * len(ws)
    ow = norm_text(plain).split()
    sm = difflib.SequenceMatcher(None, [w.lower() for w in rw], [w.lower() for w in ow], autojunk=False)
    out = [[] for _ in ref_lines]
    inserted: list[str] = []                           # output words aligned to no reference word (counted apart)
    order = []                                         # (ref line, output position) of matched words
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            for k in range(i2 - i1):
                out[owner[i1 + k]].append(ow[j1 + k])
                order.append((owner[i1 + k], j1 + k))
        elif op == "replace":
            n_r, n_o = i2 - i1, j2 - j1
            for k in range(n_o):
                out[owner[i1 + min(n_r - 1, k * n_r // max(1, n_o))]].append(ow[j1 + k])
        elif op == "insert":
            inserted.append(" ".join(ow[j1:j2]))
    return [" ".join(x) for x in out], inserted


def reading_order(ref_lines: list[str], plain: str) -> dict:
    """Share of consecutive reference line pairs (both found) whose words appear in the same order in the output.
    Words are located by a word alignment that allows moves: each reference line is matched on its own against the
    whole output (longest matching block), so a moved line is found at its new position."""
    from atlas_engine.handwriting.training import norm_text
    ow = [w.lower() for w in norm_text(plain).split()]
    pos = []
    for l in ref_lines:
        rw = [w.lower() for w in norm_text(l).split()]
        if len(rw) < 2:
            pos.append(None)
            continue
        sm = difflib.SequenceMatcher(None, rw, ow, autojunk=False)
        blocks = [b for b in sm.get_matching_blocks() if b.size]
        best = max(blocks, key=lambda b: b.size, default=None)
        pos.append(best.b if best and best.size >= max(2, len(rw) // 3) else None)
    pairs = [(a, b) for a, b in zip(pos, pos[1:]) if a is not None and b is not None]
    ok = sum(1 for a, b in pairs if b > a)
    return {"pairs": len(pairs), "in_order": ok, "accuracy": round(ok / len(pairs), 3) if pairs else None}


def main(out_path: str, specs: list[str]) -> None:
    from atlas_engine.handwriting.pipeline import detex
    from atlas_engine.handwriting.training import cer, norm_text
    rows = []
    for spec in specs:
        parts = spec.split(":")
        res_path, ref_name = parts[0], parts[1]
        name = parts[2] if len(parts) > 2 else Path(res_path).stem
        os.environ["HW_REF"] = ref_name
        import importlib
        import hw_eval
        importlib.reload(hw_eval)
        ref = {(p["file"], p["page"]): p for p in json.loads(Path(hw_eval.REF).read_text())["pages"]}
        for pg in json.loads(Path(res_path).read_text())["pages"]:
            rp = ref[(pg["file"], pg["page"])]
            d = Path(pg["dir"])
            texf = next(iter(d.glob("*.tex")), None)
            tex = texf.read_text(errors="replace") if texf else ""
            plain = detex("\\begin{document}" + hw_eval.page_body(tex, pg["page"]) + "\\end{document}")
            hyps, ins = hyps_per_line(rp["text"], plain)
            rows.append({"run": name, "file": pg["file"], "page": pg["page"], "subject": rp.get("subject"),
                         "inserted_words": sum(len(x.split()) for x in ins), "inserted": ins})
            for i, (l, h) in enumerate(zip(rp["text"], hyps)):
                if not norm_text(l).strip():
                    continue
                rows.append({"run": name, "file": pg["file"], "page": pg["page"], "subject": rp.get("subject"),
                             "line": i, "ref": l, "hyp": h, "cls": line_class(l), "chars": len(norm_text(l)),
                             "cer": round(cer(h, l), 4)})
    Path(out_path).write_text(json.dumps(rows, ensure_ascii=False, indent=0))
    # summary: char-weighted CER per run and class
    from collections import defaultdict
    agg = defaultdict(lambda: [0.0, 0])
    ins = defaultdict(int)
    for r in rows:
        if "inserted_words" in r:
            ins[r["run"]] += r["inserted_words"]
            continue
        for key in ((r["run"], r["cls"]), (r["run"], "all"), (r["run"], r["subject"])):
            agg[key][0] += r["cer"] * r["chars"]
            agg[key][1] += r["chars"]
    for k in sorted(agg):
        print(f"{k[0]:12} {k[1]:28} weighted CER {agg[k][0] / max(1, agg[k][1]):.3f}  chars {agg[k][1]}")
    print("inserted words (no reference counterpart):", dict(ins))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
