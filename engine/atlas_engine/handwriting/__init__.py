"""Handwritten notes → LaTeX studio.

Separate components with narrow interfaces:
  pages      import (PDF / images) → page images; ink mask and crops
  layout     drawing / region detection on a page
  reader     handwriting + mathematics recognition with per-word confidence (vision model log-probabilities,
             TexTeller cross-check for equations)
  personal   personal handwriting profile: confirmed corrections, vocabulary, examples
  tikz       drawing → structured scene → TikZ, compiled and compared with the original
  template   recognised elements → complete LaTeX document (no Markdown anywhere)
  compiler   latexmk with line-mapped errors; a failed build never replaces the last good PDF
  store      documents, files and database rows
  pipeline   orchestration of one document (progress, recovery)
"""
