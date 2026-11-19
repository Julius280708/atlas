# ATLAS — TODO

## Done
- [x] Stages 1–7 (foundation → polish), 17-step workflow
- [x] Production pass: visual inspection of every screen (light/dark, empty, minimum size, error states) and fixes
- [x] Non-intrusive UI inspection mode + OCR-asserted visual smoke tests; Swift contract tests per screen
- [x] Handwritten maths benchmark (200 expressions, 3 readers); Pix2Text MFR as independent third reader
- [x] German terminology validation (IATE, Wikidata, TUM catalogue, DWDS, German Wikipedia, OpenAlex)
- [x] Performance benchmark on the M1 Pro; shared context size per model (≈5 s reload avoided per switch)
- [x] Stall detection for hung Ollama runners; output caps; honest progress (real counts only)
- [x] Recovery of interrupted work; per-note build lock; atomic PDF writes; window-close/quit handling
- [x] OpenAlex budget detection, optional free key, Crossref fallback
- [x] TexTeller 3.0 integrated (primary equation reader), new uncontaminated benchmark, equation review sheet
- [x] Library → Research restricted to LMU + BSB (B3Kat SRU, OPACplus incl. open access, MDZ OCR); staged statuses,
      failures kept with diagnosis and Retry; "taxes" failure fixed (schema validation)

## Next
- [ ] Handwritten matrices / multi-line: still 0 % exact (TexTeller symbol accuracy 0.63). Possible: per-cell
      recognition after detecting the matrix grid; evaluate TexTeller_en (clean training split) for a fair score
- [ ] Mixed handwritten text + maths: every reader drops the words — split text and maths regions before reading
- [ ] Real handwriting test set from the user's own notes (current text pages use handwriting fonts)
- [ ] Terminology: factual errors expressed in valid words (e.g. wrong treaty name) are out of reach of term checks
- [ ] Library Research: LMU's own open-access repositories (Open Access LMU, edoc) disallow /cgi/ in robots.txt —
      ask UB LMU for a sanctioned interface; BSB article-level discovery (CDI) not used
- [ ] Library Research: DOAB/OAPEN refuse automated access from this network — investigate their API terms
- [ ] Optional `OLLAMA_NUM_PARALLEL=2` guide (lets the tutor answer during background work at ≈+1 GB memory) — Ollama is the user's own server
- [ ] LMU LSF connector for use inside the MWN (cannot be developed from outside the network)
- [ ] VoiceOver audit of icon-only buttons; Dynamic Type for reading views
- [ ] Signed/notarised distribution build; install to /Applications (deliberately not done yet)

## ATLAS 2.0 — open items (2026-11-19)
- [x] Live verification: Research 2.0 on 5 topics + programme from research, Discover (2 runs), note organisation (2 runs),
      17-step regression (16/17 without TUM catalogue; rerun with catalogue see DEVELOPMENT_LOG)
- [ ] Visual inspection of the German UI, Discover v2, Research 2.0 and the notebook organisation (display was asleep)
- [ ] ui_smoke.sh light/dark with the new German expectations
- [x] Bundle rebuilt (not installed); README/DEVELOPMENT_LOG results for 2.0
- [ ] Research 2.0: course connectors for economics and humanities (e.g. LMU/TUM WiSo catalogues, OPEN vhb economics)
- [ ] Discover: better recall for broad subjects without weakening verification
