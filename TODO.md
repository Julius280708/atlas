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
- [x] Visual inspection of all ten screens, light and dark; ui_smoke.sh 8/8 light, 8/8 dark (2026-11-19)
- [x] 17-step workflow 17/17 in three consecutive runs
- [ ] Inspect the separate module window (capture failed during QA)
- [x] Bundle rebuilt (not installed); README/DEVELOPMENT_LOG results for 2.0
- [x] Research 2.0: economics/humanities coverage (broader course names, textbook query, evaluator fixes)
- [ ] Research: law (German) — no suitable course source reachable; LMU LSF only inside the MWN
- [ ] Research: survey textbook for broad history topics (main text is often a specialised study)
- [ ] Discover: fetch OCW syllabus pages so chapter-level physics topics can be verified (Quantenmechanik recall)
- [ ] Discover: remaining loosely fitting sources after the model check; occasional English title
- [ ] Re-run Research VWL live after the last textbook-query change (unit-tested only)
- [ ] Organisation: real (not generated) difficult notes from the user

## Handwritten notes → LaTeX studio (2026-11-20)
- [x] Engine subsystem `handwriting/` (pages, reader, latexfix, tikz, template, compiler, personal, store, pipeline,
      training, api); SwiftUI section with PDF|LaTeX workspace, review, figures, pages, profile
- [x] Folder `~/Downloads/handwritting` analysed (read-only); reference transcriptions of 5 pages for measurement
- [x] Live evaluation on the user's pages (v1 → v2), TikZ test set (7 engineering drawings), acceptance workflow
- [x] Visual inspection of the new screens — done in V2 with real clicks/typing (light, dark, 1280 and 1000 pt)
- [ ] The writer's "1" is read as 4/a/5: needs confirmed examples in the profile (first thing to confirm)
- [ ] TexTeller fine-tuning on the writer's equations once ≥ 300 equations are confirmed (training.finetune_status)
- [ ] Apple Vision `customWords` from the profile (Vision is only used for line cutting at the moment)
- [ ] Drawings: reconstruction is weak (0 ok of 6 real drawings, 1 ok of 7 synthetic); better grounding of drawing boxes;
      a stronger vision model for scenes would need a download (ask first)
- [ ] Comparison check too lenient on some sketches (beam passed as "prüfen"); geometric similarity calibration
- [ ] Words: only 13 of 139 misread words are marked — token probability misses confident errors

## Handwriting studio V2 (2026-11-20)
- [x] Region layout, two readers (qwen3-vl:8b-instruct + qwen3.5:9b), consensus marks, completeness tracking per region
- [x] Held-out test set (5 further pages, transcribed before tuning) and same-metric rescoring of V1/V2 runs
- [x] Traced-stroke TikZ with geometric validation; ink-based drawing boxes (text beside a sketch stays text)
- [x] Correction history with context and reason; known symbol confusions mark formulas even when readers agree
- [x] Visual test with real interactions; 9 UI defects found and fixed (see DEVELOPMENT_LOG)
- [ ] Real coloured-pencil graphs on photographed grid paper are not reconstructed (0/5 ok): pencil axes are as light as
      the grid; label reader (qwen3.5) falls into token-spaced OCR output on small crops — read labels with qwen3-vl
- [ ] Line segmentation merges lines connected by long strokes (a whole Religion page became one region; it was read
      correctly, but review crops are then coarse)
- [ ] Word errors the readers share are not caught (e.g. „Geschick“ for „Geschmack“): a German word list / spell
      checker as an additional signal (NSSpellChecker via atlas-vision) — never as automatic replacement
- [ ] Processing time 7–10 min per page (qwen3-vl ≈ 11 s per line at 1400 px); test 1000 px crops for speed
- [x] Profile image examples leaked text into unrelated pages → off by default (hw.profile_mode=text_math), leak
      detection in every reading (2026-11-21)
- [ ] Formula image examples (text_math_img) gave 36 → 49 % exact formulas on the held-out pages but text CER
      0.136 → 0.137 and were unstable (showing the same examples as `\[ … \]` instead of bare: 34 %); needs more
      held-out pages than five before it can be the default
- [ ] With text facts in the prompt more wrong formulas go unflagged (12 → 15 of 34) — check with more pages
- [ ] One formula omitted and 6–10 merged into neighbouring formulas on the held-out pages in every arm
- [ ] Profile measured only with simulated confirmations (assistant's transcriptions); real effect needs the writer's own
      confirmations
- [ ] The CLT-only toolchain needs scripts/swift.sh (stale PackageDescription interface, SwiftUI macro plugin missing for
      the macOS 27 SDK, flaky Swift Testing plugin) — reinstalling Xcode removes the need


## Handwriting V3 follow-ups (2026-11-22)
- [x] Prose regression of block reading: V4 paragraph reading (dev gains, no net gain on unseen pages — see V4)
- [x] Line order in block reading: second reader's order used when both have the same lines (V4)
- [x] Verifier thresholds: calibrated on regions (V4, docs/handwriting-v4.md §5a, §10)
- [ ] Personalisation evaluation once real corrections exist (≥ 6 from ≥ 2 documents)
- [x] Visual inspection of V3/V4 screens (done 2026-11-22, background capture); correction flow with real clicks still open
- [ ] Photographed pencil graphs (axes removed with the grid); table detection

## Handwriting V4 follow-ups / V5 (2026-11-22, measured priorities in docs/handwriting-v4.md §12)
- [x] Segmentation fallback per area: V5 page analysis (frames, graphs) + V2-style regions (frame failure fixed; graph pages still weak)
- [ ] Sketched graphs: keep together, never read axis labels as body text
- [x] Region VERIFIED: short lines and printed text never confirmed (V5); formula lines still confirmable on agreement
- [ ] New unseen transcribed pages (~10) before any further tuning; all 26 current pages have been used
- [ ] Default choice V2 vs V4 (V2 better text/formulas on unseen pages, V4 safer: ledger, verification) — decide with new pages
- [ ] Correction flow in the app with real clicks (needs the Mac free)
- [ ] Word crops in the review list can be narrow strips that do not show the word

## Handwriting V5 follow-ups / V6 (2026-11-23, docs/handwriting-v5.md §13)
- [ ] ~10 new handwritten pages with writer-verified transcriptions (hw_reference_kit.py) — independent V2–V5 comparison
- [ ] Graph pages: labels and writing inside drawings as text lines; faint pencil graphs
- [ ] Formulas in V5 regions: small-block re-reading of formula lines (V3 had 44 % exact, V5 35 %)
- [ ] Formula confirmation only with an image check (TexTeller), not reader agreement alone
- [x] Review UX: change an item's kind (formula ↔ text) — V6 "Typ" menu
- [ ] Inspect import and processing in the V5 app (not done: models were busy with the benchmark)

## Handwriting V6 follow-ups (2026-11-26, docs/handwriting-v6.md §11)
- [ ] Real corrections in the app (≥ 6 from ≥ 2 documents, text and maths) → leave-one-document-out evaluation in Settings
- [ ] Character-level crops for symbol corrections (visual evidence below word level)
- [ ] Capture paths for reading-order and diagram-label corrections; use classification examples in recognition
- [ ] Fine-tuning only if hundreds of verified formula pairs exist (TexTeller, PyTorch weights needed)

## Handwriting V7 follow-ups (2026-11-26, docs/handwriting-v7.md §10)
- [ ] Real corrections (≥ 6 from ≥ 2 documents) → first measured effect of V6/V7 learning
- [ ] Use reading-order examples in recognition; capture paths for diagram labels and formula boundaries
- [ ] Group "Zuletzt gelernt" by pattern with document names


## V8 Notizbuch follow-ups (2026-11-27, docs/notebook-v8.md §8)
- Run *Notizbuch ordnen* on the user's own data (with permission) and measure with real corrections.
- Inspect in the app: popovers (topics, details, relationships), assignment sheet, category sheets, grid view, import
  via the open dialog; final screenshots on corrected data (screen was locked).
- Subject-level near-duplicates (Religion / Religionswissenschaft); granularity drift between runs.
- Use the original page image when recognised handwriting is ambiguous for classification.
- Re-measure continuation links live after the title-sequence fix.
- Typed-note editor header clips long titles.
