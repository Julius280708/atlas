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

## Next
- [ ] Handwritten matrices: 0 % exact for every reader tested. Evaluate TexTeller (≈1.25 GB ONNX, Apache-2.0) — ask first (disk)
- [ ] Real handwriting test set from the user's own notes (current text pages use handwriting fonts)
- [ ] Terminology: factual errors expressed in valid words (e.g. wrong treaty name) are out of reach of term checks
- [ ] Research reports: more full-text sources when OpenAlex is limited (Crossref abstracts are often missing)
- [ ] Optional `OLLAMA_NUM_PARALLEL=2` guide (lets the tutor answer during background work at ≈+1 GB memory) — Ollama is the user's own server
- [ ] LMU LSF connector for use inside the MWN (cannot be developed from outside the network)
- [ ] VoiceOver audit of icon-only buttons; Dynamic Type for reading views
- [ ] Signed/notarised distribution build; install to /Applications (deliberately not done yet)
