"""Independent evaluation set for V5+ (Phase 8): new handwritten pages with transcriptions verified by the writer.

    # 1. new pages (PDFs or photos) in a folder that no earlier set used → page images + one template per page
    PYTHONPATH=. .venv/bin/python tests/live/hw_reference_kit.py prepare <folder> <work_dir>
    # 2. the writer fills each <work_dir>/<page>.txt — easiest in the reference studio (nextgen/reference_studio/server.py):
    #    one handwritten line per line, formulas as $…$, uncertain passages as [?…?], header fields
    # 3. build the reference set (only pages marked verified_by_user: yes)
    PYTHONPATH=. .venv/bin/python tests/live/hw_reference_kit.py build <work_dir> tests/data/handwriting/reference_v5.json

Rules enforced here: a page that is already part of a development set (same file name and page, or the same rendered
image) is refused; nothing is transcribed automatically (the templates are empty — an assistant draft would bias the
reference towards the system); pages without verified_by_user: yes are left out unless --allow-unverified, and are then
marked as such in the output. The set must not be used for development: run it once per version, after freezing."""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / "data" / "handwriting"
DEV_SETS = ["reference.json", "reference_holdout.json", "reference_v3.json", "reference_v4.json"]

TEMPLATE = """# file: {file}
# page: {page}
# subject:
# transcribed_by:
# verified_by_user: no
# frames: 0
# graphs: 0
# diagrams: 0
# Write below, one handwritten line per line, in reading order. Formulas as LaTeX between $…$ (e.g. $f'(x) = 2x$).
# Crossed-out text: leave out. Drawings: only their written labels, on a line starting with "% figure:".
# Lines starting with # are ignored. Set verified_by_user: yes only after the writer has checked every line.
"""


def _dev_pages() -> set[tuple[str, int]]:
    out = set()
    for name in DEV_SETS:
        p = DATA / name
        if p.exists():
            out |= {(q["file"], q["page"]) for q in json.loads(p.read_text())["pages"]}
    return out


def prepare(folder: str, work: str) -> None:
    from PIL import Image

    from atlas_engine.handwriting import pages as P
    src, out = Path(folder).expanduser(), Path(work).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    dev = _dev_pages()
    hashes = {}
    known = out / "dev_image_hashes.json"
    seen = json.loads(known.read_text()) if known.exists() else {}
    n = 0
    for f in sorted(src.iterdir()):
        if f.suffix.lower() not in (".pdf", ".png", ".jpg", ".jpeg", ".heic"):
            continue
        tmp = out / "_render"
        tmp.mkdir(exist_ok=True)
        for k, img_path in enumerate(P.import_pages([f], tmp), 1):
            if (f.name, k) in dev:
                print(f"refused (development page): {f.name} p{k}")
                continue
            h = hashlib.sha256(Image.open(img_path).tobytes()).hexdigest()[:16]
            if h in seen or h in hashes:
                print(f"refused (same image as an earlier page): {f.name} p{k}")
                continue
            hashes[h] = f"{f.name}:{k}"
            stem = re.sub(r"[^\w.-]+", "_", f.stem) + f"_p{k}"
            if any(g != f and g.stem == f.stem and g.suffix.lower() in (".pdf", ".png", ".jpg", ".jpeg", ".heic")
                   for g in src.iterdir()):  # same name as another scan (e.g. .jpeg and .pdf): keep both
                stem = re.sub(r"[^\w.-]+", "_", f.stem) + f"_{f.suffix.lower().lstrip('.')}_p{k}"
            Image.open(img_path).save(out / f"{stem}.png")
            txt = out / f"{stem}.txt"
            if not txt.exists():
                txt.write_text(TEMPLATE.format(file=f.name, page=k))
            n += 1
    (out / "new_image_hashes.json").write_text(json.dumps(hashes, indent=1))
    print(f"{n} new pages prepared in {out} — fill the .txt files (one per page)")


def _alts(t: str) -> list[str]:
    sys.path.insert(0, str(DATA))
    from make_reference_v4 import alts_for  # same alternative spellings as the V4 set
    return alts_for(t)


# Whole LaTeX written by the writer in the reference studio: "% latex: <kind>" … "% end latex", kept verbatim.
# figure/graph/diagram blocks count as figures (their labels are what the scorer looks for in the TikZ output);
# math blocks add one formula per row; table blocks are kept in "latex_blocks" only (not scored yet).
BLK_START = re.compile(r"^\s*% latex(?::\s*(\w+))?\s*$")
BLK_END = re.compile(r"^\s*% end latex\s*$")
FIGURE_KINDS = ("figure", "graph", "diagram")


def _latex_labels(code: str) -> list[str]:
    """The written labels of a drawing: node texts and label={…} of TikZ code, else every $…$ in it."""
    texts = [m.group(1) for m in re.finditer(r"\bnode\b[^{;]*?\{((?:[^{}]|\{[^{}]*\})*)\}", code)]
    texts += [m.group(1) for m in re.finditer(r"label\s*=\s*(?:[^:{},]*:)?\{((?:[^{}]|\{[^{}]*\})*)\}", code)]
    if not texts:
        texts = re.findall(r"\$[^$]+\$", code)
    return [w for t in texts for w in re.findall(r"\$[^$]+\$|\S+", t)]


def _math_rows(code: str) -> list[str]:
    """One formula per row of a multi-line maths block (aligned, align*, gathered, …): wrappers and & removed."""
    code = re.sub(r"\\(begin|end)\{[^}]*\}(\{[^}]*\})?|^\s*(\\\[|\$\$)|(\\\]|\$\$)\s*$", "", code.strip())
    rows = [re.sub(r"\s+", " ", r.replace("&", "")).strip() for r in re.split(r"\\\\(?:\[[^]]*\])?", code)]
    return [r for r in rows if r]


def build(work: str, out_path: str, allow_unverified: bool = False) -> None:
    pages, skipped = [], []
    for txt in sorted(Path(work).expanduser().glob("*.txt")):
        head, body, blocks, blk = {}, [], [], None
        for ln in txt.read_text().splitlines():
            m = re.match(r"#\s*(\w+):\s*(.*)$", ln)
            if blk is not None:  # inside a LaTeX block: every line verbatim, until "% end latex"
                if BLK_END.match(ln):
                    blocks.append(blk)
                    blk = None
                else:
                    blk["latex"].append(ln.rstrip())
            elif BLK_START.match(ln):
                blk = {"kind": (BLK_START.match(ln).group(1) or "figure").lower(), "latex": []}
            elif m and m.group(1) in ("file", "page", "subject", "transcribed_by", "verified_by_user", "frames", "graphs",
                                     "diagrams"):
                head[m.group(1)] = m.group(2).strip()
            elif ln.startswith("#") or not ln.strip():
                continue
            else:
                body.append(ln.rstrip())
        if blk is not None:
            skipped.append((txt.name, "LaTeX block without \"% end latex\""))
            continue
        blocks = [dict(b, latex="\n".join(b["latex"]).strip("\n")) for b in blocks]
        verified = head.get("verified_by_user", "no").lower() in ("yes", "ja", "true")
        if not (body or blocks) or (not verified and not allow_unverified):
            skipped.append((txt.name, "empty" if not body else "not verified by the writer"))
            continue
        raw = [ln for ln in body if not ln.startswith("% figure:")]
        # uncertain passages, written [?…?] in the reference studio: kept in the text, listed separately
        uncertain = [m.group(1).strip() for ln in raw for m in re.finditer(r"\[\?(.*?)\?\]", ln)]
        unsure_tex = {m.group(1).strip() for u in uncertain for m in re.finditer(r"\$([^$]+)\$", u)}
        text = [ln.replace("[?", "").replace("?]", "") for ln in raw]
        maths = [m.group(1).strip() for ln in text for m in re.finditer(r"\$([^$]+)\$", ln)]
        maths += [r for b in blocks if b["kind"] == "math" for r in _math_rows(b["latex"])]
        pages.append({"key": txt.stem, "file": head["file"], "page": int(head["page"]), "subject": head.get("subject") or "",
                      "text": text, "math": [{"tex": t, "alts": _alts(t), "uncertain": t in unsure_tex} for t in maths],
                      "uncertain": uncertain,
                      "figures": [{"kind": "labels", "labels": ln[len("% figure:"):].split()} for ln in body
                                  if ln.startswith("% figure:")]
                                 + [{"kind": b["kind"], "labels": _latex_labels(b["latex"]), "latex": b["latex"]}
                                    for b in blocks if b["kind"] in FIGURE_KINDS],
                      "latex_blocks": blocks,
                      "structure": {k: int(head.get(k) or 0) for k in ("frames", "graphs", "diagrams")},
                      "transcribed_by": head.get("transcribed_by") or "", "verified_by_user": verified,
                      "crossed_out": []})
    about = ("V5 independent evaluation set: pages no earlier set used; transcriptions "
             + ("verified by the writer" if all(p["verified_by_user"] for p in pages) else
                "PARTLY NOT VERIFIED by the writer (built with --allow-unverified)")
             + ". Never used for development; run once per frozen version.")
    Path(out_path).write_text(json.dumps({"about": about, "independent_test_set": True, "never_train": True, "pages": pages}, ensure_ascii=False, indent=1))
    print(f"{len(pages)} pages → {out_path}; skipped: {skipped}")


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["prepare"] and len(a) == 3:
        prepare(a[1], a[2])
    elif a[:1] == ["build"] and len(a) >= 3:
        build(a[1], a[2], "--allow-unverified" in a)
    else:
        print(__doc__)
