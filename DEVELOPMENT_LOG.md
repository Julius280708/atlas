# ATLAS — Development Log

## 2026-11-18 — Stage 1: Foundation

**Environment.** Apple M1 Pro (8 cores), 16 GB unified memory, macOS 26.6, Xcode 26 / Swift 6.2
(must use `xcrun swift`; the swiftly 6.1 toolchain on PATH fails against the SDK), TeX Live 2025
(pdflatex, latexmk, amsmath/amsthm/biblatex present), Python 3.13, Ollama 0.32.5, ~16 GB free disk.

**Model evaluation.** Checked the Ollama library in Nov 2026. For a 16 GB Apple Silicon Mac the
practical candidates are qwen3.5:9b (6.6 GB, text+image), gemma4:12b (7.7 GB), gemma4:e4b,
qwen3-vl:8b and Llama 3.x 8B (2024 vintage, weaker). Chose **qwen3.5:9b** for all chat roles and for
vision: one model covers tutoring, structured JSON and handwriting/maths transcription, which
avoids swapping two ~6 GB models through 16 GB of RAM. Measured on this Mac: ~13 tok/s generation,
7 s cold load, 5.3–5.7 GB GPU memory at 8k context, valid JSON under schema-constrained decoding,
good German. Embeddings: **qwen3-embedding:0.6b** (multilingual, 0.6 GB).

**Architecture.** SwiftUI app (native shell) + Python engine (FastAPI on 127.0.0.1 with random port
and bearer token, launched and supervised by the app; exits if the app dies) + `atlas-vision`
Swift CLI for Apple Vision OCR. SQLite (WAL, FTS5) with versioned migrations, daily backups
(14 kept), integrity check on open and automatic restore from the newest valid backup when the
database is corrupt (tested by corrupting the file).

**Design system.** Warm paper neutrals, ink text, one sienna accent; SF Pro for interface,
New York for reading; hairline separators, no gradients/glows. Academic content (markdown + LaTeX)
is rendered by a bundled offline KaTeX + marked in an auto-sizing WKWebView.

Tests: 10 passed.
