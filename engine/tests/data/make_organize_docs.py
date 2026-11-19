"""Test documents for automatic note organisation (NEWLY CREATED test data, except the English paper).

    .venv/bin/python tests/data/make_organize_docs.py   → tests/data/generated/organize/

  analysis_folgen.pdf        German mathematics lecture notes (typed, LaTeX)          expected: Mathematik › Analysis
  physik_mechanik.jpg        handwritten physics notes (handwriting font)              expected: Physik › Mechanik
  reichsgruendung.pdf        German history document (typed)                           expected: Geschichte › …
  attention_paper.pdf        English scientific paper (arXiv 1706.03762, downloaded)   expected: Informatik › KI / ML
  qm_mathematik.pdf          physics + mathematics (Hilbert spaces in QM)              expected: Physik › Quantenmechanik
                                                                                         + Mathematik (secondary)
  analysis_folgen_kopie.pdf  exact copy of the first document under another name      expected: duplicate
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from make_testdocs import FONTS, page  # noqa: E402

OUT = HERE / "generated" / "organize"

ANALYSIS = r"""
\section*{Analysis I -- Vorlesung 5: Folgen und Grenzwerte}
\textbf{Definition.} Eine Folge $(a_n)$ reeller Zahlen heißt konvergent gegen $a$, wenn es zu jedem $\varepsilon>0$ ein
$N\in\mathbb{N}$ gibt mit $|a_n-a|<\varepsilon$ für alle $n\ge N$.

\textbf{Satz (Monotonieprinzip).} Jede monotone und beschränkte Folge reeller Zahlen konvergiert.

\textbf{Satz von Bolzano--Weierstraß.} Jede beschränkte Folge in $\mathbb{R}$ besitzt eine konvergente Teilfolge.

\textbf{Beispiel.} Die Folge $a_n = (1+\tfrac1n)^n$ ist monoton wachsend und durch $3$ beschränkt; ihr Grenzwert ist die
Eulersche Zahl $e$.

\textbf{Cauchy-Kriterium.} Eine Folge konvergiert genau dann, wenn sie eine Cauchy-Folge ist, d.\,h. wenn es zu jedem
$\varepsilon>0$ ein $N$ gibt mit $|a_n-a_m|<\varepsilon$ für alle $n,m\ge N$. Daraus folgt die Vollständigkeit von $\mathbb{R}$.

\textbf{Reihen.} Die geometrische Reihe $\sum_{k=0}^\infty q^k$ konvergiert für $|q|<1$ gegen $\frac{1}{1-q}$; die
harmonische Reihe divergiert. Das Quotientenkriterium und das Wurzelkriterium entscheiden über absolute Konvergenz.
"""

HISTORY = r"""
\section*{Die Reichsgründung 1871}
Am 18. Januar 1871 wurde im Spiegelsaal von Versailles der preußische König Wilhelm I. zum Deutschen Kaiser
proklamiert. Vorausgegangen waren die drei Einigungskriege: der Deutsch-Dänische Krieg 1864, der Deutsche Krieg 1866
gegen Österreich und der Deutsch-Französische Krieg 1870/71.

Otto von Bismarck, preußischer Ministerpräsident und erster Reichskanzler, verfolgte eine kleindeutsche Lösung ohne
Österreich. Die Reichsverfassung vom 16. April 1871 schuf einen Bundesstaat aus 25 Gliedstaaten mit dem Bundesrat als
Vertretung der Länder und dem Reichstag, der nach allgemeinem und gleichem Männerwahlrecht gewählt wurde.

In der Geschichtswissenschaft ist umstritten, ob die Reichsgründung als ``Revolution von oben'' zu deuten ist. Die
Kontinuitätsdebatte fragt, inwieweit die obrigkeitsstaatliche Struktur des Kaiserreichs die spätere deutsche Geschichte
prägte. Hans-Ulrich Wehler vertrat die These vom deutschen Sonderweg; Thomas Nipperdey betonte die Offenheit der Entwicklung.
"""

QM_MATH = r"""
\section*{Mathematische Methoden der Quantenmechanik}
Der Zustandsraum eines quantenmechanischen Systems ist ein separabler Hilbertraum $\mathcal{H}$ mit Skalarprodukt
$\langle\cdot,\cdot\rangle$. Observablen werden durch selbstadjungierte Operatoren $A=A^\dagger$ beschrieben.

\textbf{Spektralsatz.} Jeder selbstadjungierte Operator besitzt eine Spektralzerlegung $A=\int \lambda\,dE_\lambda$; im
endlichdimensionalen Fall ist $A$ unitär diagonalisierbar mit reellen Eigenwerten und einer Orthonormalbasis aus Eigenvektoren.

\textbf{Messung.} Die möglichen Messwerte sind die Eigenwerte von $A$; die Wahrscheinlichkeit für den Eigenwert $a_k$
im Zustand $\psi$ ist $|\langle e_k,\psi\rangle|^2$ (Bornsche Regel).

\textbf{Zeitentwicklung.} Die Schrödinger-Gleichung $i\hbar\,\partial_t\psi = H\psi$ wird durch den unitären Operator
$U(t)=e^{-iHt/\hbar}$ gelöst. Kommutierende Operatoren besitzen eine gemeinsame Eigenbasis; aus $[x,p]=i\hbar$ folgt die
Heisenbergsche Unschärferelation $\Delta x\,\Delta p\ge \hbar/2$.

\textbf{Lineare Algebra.} Basiswechsel, Tensorprodukte $\mathcal{H}_1\otimes\mathcal{H}_2$ für zusammengesetzte Systeme
und die Spur $\mathrm{tr}(\rho A)$ für Erwartungswerte gemischter Zustände sind die wichtigsten Werkzeuge.
"""


def tex_pdf(body: str, out: Path) -> None:
    doc = (r"\documentclass{article}\usepackage[utf8]{inputenc}\usepackage[T1]{fontenc}\usepackage[ngerman]{babel}"
           r"\usepackage{amsmath,amssymb}\begin{document}" + body + r"\end{document}")
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "x.tex").write_text(doc)
        subprocess.run(["pdflatex", "-interaction=nonstopmode", "x.tex"], cwd=d, capture_output=True, check=True)
        shutil.copy(Path(d) / "x.pdf", out)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    tex_pdf(ANALYSIS, OUT / "analysis_folgen.pdf")
    shutil.copy(OUT / "analysis_folgen.pdf", OUT / "analysis_folgen_kopie.pdf")
    tex_pdf(HISTORY, OUT / "reichsgruendung.pdf")
    tex_pdf(QM_MATH, OUT / "qm_mathematik.pdf")
    lines = [("h", "Mechanik – Vorlesung 2"),
             ("t", "Newtonsche Axiome: Ein Körper bleibt in Ruhe oder gleichförmiger Bewegung, solange keine Kraft wirkt."),
             ("t", "Zweites Axiom: Kraft gleich Masse mal Beschleunigung, F = m a. Die Kraft ist die Änderung des Impulses p = m v."),
             ("t", "Energieerhaltung: Im konservativen Kraftfeld ist die Summe aus kinetischer Energie und potentieller Energie konstant."),
             ("t", "Beispiel: Beim freien Fall gilt v = g t und die Fallhöhe h = g t² / 2. Der Luftwiderstand wird vernachlässigt."),
             ("t", "Drehimpuls: L = r × p bleibt bei Zentralkräften erhalten (Keplers zweites Gesetz).")]
    page(lines, seed=42, font_path=FONTS[1]).save(OUT / "physik_mechanik.jpg", "JPEG", quality=85)
    paper = OUT / "attention_paper.pdf"
    if not paper.exists():
        req = urllib.request.Request("https://arxiv.org/pdf/1706.03762v7", headers={"User-Agent": "ATLAS test data (local)"})
        paper.write_bytes(urllib.request.urlopen(req, timeout=60).read())
    print("written:", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
