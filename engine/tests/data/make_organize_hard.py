"""Difficult test documents for automatic note organisation (NEWLY CREATED test data).

    .venv/bin/python tests/data/make_organize_hard.py   → tests/data/generated/organize_hard/

Each file has an expectation in EXPECTED (primary subject, acceptable alternatives, secondary subject, and what
confidence handling is acceptable). The documents are deliberately harder than the first set: handwriting with
formulas, derivations, several subjects in one document, English, unstructured fragments, an image-only scan,
ambiguous terminology, almost no text, and a duplicate under a different file name.
"""
from __future__ import annotations

import random
import shutil
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from make_organize_docs import tex_pdf  # noqa: E402
from make_testdocs import FONTS, page  # noqa: E402

OUT = HERE / "generated" / "organize_hard"

# fach: expected primary subject; alt: also acceptable; sub: words one of which the subtopic should contain;
# sec: expected secondary subject (None = none required); conf: acceptable states ("auto", "suggested", "unassigned")
EXPECTED = {
    "hw_mathe_integrale.jpg": {"fach": "Mathematik", "alt": [], "sub": ["Analysis", "Integral"], "sec": None,
                               "conf": ["auto", "suggested"], "what": "handwritten mathematics with formulas"},
    "hw_physik_oszillator.jpg": {"fach": "Physik", "alt": [], "sub": ["Mechanik", "Schwingung", "Oszillator"], "sec": "Mathematik",
                                 "conf": ["auto", "suggested"], "what": "handwritten physics derivation (harmonic oscillator, ODE)"},
    "oekonometrie_regression.pdf": {"fach": "Wirtschaft", "alt": ["Mathematik", "Statistik"], "sub": ["Ökonometrie", "Regression", "Statistik"],
                                    "sec": "any", "conf": ["auto", "suggested"], "what": "two subjects: econometrics = economics + statistics"},
    "kant_ethics_en.pdf": {"fach": "Philosophie", "alt": [], "sub": ["Ethik", "Kant", "Moral"], "sec": None,
                           "conf": ["auto", "suggested"], "what": "English philosophy notes"},
    "vl3_stichpunkte.txt": {"fach": "Wirtschaft", "alt": [], "sub": ["Geld", "Makro", "Inflation", "Zins"], "sec": None,
                            "conf": ["auto", "suggested", "unassigned"], "what": "poorly structured fragments with abbreviations"},
    "scan_zellbiologie.pdf": {"fach": "Biologie", "alt": [], "sub": ["Zell", "Mitose"], "sec": None,
                              "conf": ["auto", "suggested"], "what": "image-only scanned PDF (no text layer)"},
    "ringe_koerper.pdf": {"fach": "Mathematik", "alt": [], "sub": ["Algebra"], "sec": None,
                          "conf": ["auto", "suggested"], "what": "ambiguous terms (Ring, Körper, Ideal) — algebra, not physics"},
    "spannung_drama.pdf": {"fach": "Literatur", "alt": ["Literaturwissenschaft", "Germanistik"], "sub": ["Drama", "Dramen", "Lessing"],
                           "sec": None, "conf": ["auto", "suggested"], "what": "ambiguous term 'Spannung' — literature, not electricity"},
    "notiz_kurz.txt": {"fach": None, "alt": [], "sub": [], "sec": None, "conf": ["suggested", "unassigned"],
                       "what": "almost no text — must not be filed automatically"},
    "Kopie von hw_mathe_integrale (2).jpg": {"duplicate_of": "hw_mathe_integrale.jpg", "what": "duplicate under another name"},
}

ECONOMETRICS = r"""
\section*{Ökonometrie I -- Vorlesung 6: Das lineare Regressionsmodell}
Wir betrachten das Modell $y_i = \beta_0 + \beta_1 x_i + u_i$ mit $E[u_i \mid x_i] = 0$. Der KQ-Schätzer (OLS) minimiert
$\sum_i (y_i - \beta_0 - \beta_1 x_i)^2$ und liefert $\hat\beta_1 = \frac{\sum (x_i-\bar x)(y_i-\bar y)}{\sum (x_i-\bar x)^2}$.

\textbf{Gauß-Markov-Theorem.} Unter Homoskedastie und Exogenität ist der KQ-Schätzer der beste lineare unverzerrte Schätzer.

\textbf{Anwendung: Lohngleichung.} Regressiert man den logarithmierten Stundenlohn auf die Bildungsjahre, misst $\beta_1$
die Bildungsrendite. Ein ausgelassener Faktor (Fähigkeit) verzerrt den Schätzer nach oben (omitted variable bias).

\textbf{Inferenz.} Der $t$-Test prüft $H_0: \beta_1 = 0$; robuste Standardfehler nach White sind bei Heteroskedastie nötig.
Instrumentvariablen (2SLS) lösen das Endogenitätsproblem, etwa mit der Entfernung zur nächsten Hochschule als Instrument.
"""

KANT = r"""
\section*{Ethics -- Week 4: Kant's Moral Philosophy}
Kant argues that the moral worth of an action lies in the maxim from which it is done, not in its consequences.
A good will is the only thing good without qualification.

\textbf{The categorical imperative.} First formulation: act only according to that maxim whereby you can at the same time
will that it should become a universal law. Second formulation: treat humanity never merely as a means, but always also
as an end.

\textbf{Hypothetical vs.\ categorical.} Hypothetical imperatives depend on desires (if you want X, do Y); the categorical
imperative binds every rational agent unconditionally.

\textbf{Objections.} Critics point to conflicts of duties (the murderer at the door) and argue that the universalisability
test is too formal. Compare with utilitarianism (Mill), which judges actions by their consequences.
"""

RINGS = r"""
\section*{Algebra -- Kapitel 3: Ringe, Ideale und Körper}
Ein Ring $(R,+,\cdot)$ ist eine abelsche Gruppe bezüglich $+$ mit assoziativer, distributiver Multiplikation.
Ein Körper ist ein kommutativer Ring, in dem jedes Element $\neq 0$ ein multiplikatives Inverses besitzt.

\textbf{Ideale.} Eine Teilmenge $I \subseteq R$ heißt Ideal, wenn $I$ eine Untergruppe ist und $rI \subseteq I$ für alle $r\in R$.
Der Faktorring $R/I$ ist genau dann ein Körper, wenn $I$ ein maximales Ideal ist.

\textbf{Beispiele.} $\mathbb{Z}/p\mathbb{Z}$ ist für eine Primzahl $p$ ein Körper. Der Polynomring $K[x]$ über einem Körper
ist ein Hauptidealring; $K[x]/(f)$ ist ein Körper, wenn $f$ irreduzibel ist. Die Charakteristik eines Körpers ist $0$ oder prim.
"""

DRAMA = r"""
\section*{Dramenanalyse: Spannung und Konflikt in Lessings \glqq Emilia Galotti\grqq}
Die Spannung eines Dramas entsteht aus dem Konflikt zwischen den Figuren und der Frage, wie er gelöst wird.
Lessing baut sie im Aufbau nach Freytags Pyramide auf: Exposition, steigende Handlung, Höhepunkt, fallende Handlung, Katastrophe.

\textbf{Figurenkonstellation.} Der Prinz von Guastalla begehrt Emilia; sein Kammerherr Marinelli intrigiert, Odoardo Galotti
verkörpert die bürgerliche Tugend. Die Spannung steigert sich durch retardierende Momente.

\textbf{Bürgerliches Trauerspiel.} Emilia Galotti kritisiert die Willkür des Adels. Die Katastrophe – Odoardo tötet seine
Tochter, um ihre Tugend zu bewahren – ist bis heute umstritten. Sprachlich prägt die Prosa den Dialog.
"""

SCAN_TEXT = [
    "Zellbiologie - Mitose",
    "Die Mitose ist die Kernteilung, bei der aus einer Zelle zwei",
    "genetisch identische Tochterzellen entstehen.",
    "Phasen: Prophase - Chromosomen kondensieren, Spindel bildet sich.",
    "Metaphase - Chromosomen ordnen sich in der Äquatorialebene.",
    "Anaphase - Schwesterchromatiden werden zu den Polen gezogen.",
    "Telophase - Kernhüllen bilden sich neu, Zytokinese folgt.",
    "Kontrollpunkte (Checkpoints) verhindern Fehler; Ausfall kann",
    "zu Krebs führen. Im Gegensatz dazu halbiert die Meiose den",
    "Chromosomensatz und erzeugt Keimzellen.",
]

NOTES_RAW = """VL3 Makro  14.11.

BIP real vs nominal -> Deflator
Inflation ↑ => EZB Leitzins ↑ (Taylor-Regel?)
  i = r* + π + 0,5(π-π*) + 0,5(y-y*)
Geldmenge M1/M2/M3 ... Quantitätsgl. MV = PY
!! Klausur: Transmissionsmechanismus, Zinskanal, Kreditkanal
Phillipskurve kurzfr. vs langfr.?? nachlesen Blanchard Kap. 8
"""

NOTE_TINY = "Morgen 10 Uhr, Raum B 006 – Unterlagen mitbringen.\n"


def scanned_pdf(lines: list[str], out: Path, seed: int = 7) -> None:
    """Typed page photographed/scanned: rendered to an image (noise, rotation, blur) and saved as an image-only PDF."""
    rnd = random.Random(seed)
    img = Image.new("RGB", (1654, 2339), (248, 246, 240))
    d = ImageDraw.Draw(img)
    f_h = ImageFont.truetype("/System/Library/Fonts/Supplemental/Times New Roman.ttf", 54)
    f_t = ImageFont.truetype("/System/Library/Fonts/Supplemental/Times New Roman.ttf", 38)
    y = 180
    for i, ln in enumerate(lines):
        d.text((160, y), ln, fill=(30, 30, 30), font=f_h if i == 0 else f_t)
        y += 90 if i == 0 else 62
    for _ in range(9000):                                   # speckle
        x, yy = rnd.randrange(img.width), rnd.randrange(img.height)
        img.putpixel((x, yy), (rnd.randint(150, 200),) * 3)
    img = img.rotate(rnd.uniform(-1.2, 1.2), resample=Image.BICUBIC, fillcolor=(230, 228, 222)).filter(ImageFilter.GaussianBlur(0.8))
    img.save(out, "PDF", resolution=200)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    page([("h", "Analysis 2 – Integrale"),
          ("t", "Hauptsatz: Ist f stetig und F eine Stammfunktion, so gilt ∫ von a bis b f(x) dx = F(b) − F(a)."),
          ("t", "Partielle Integration: ∫ u v' dx = u v − ∫ u' v dx"),
          ("t", "Bsp: ∫ x eˣ dx = x eˣ − eˣ + C"),
          ("t", "Substitution: x = g(t), dx = g'(t) dt"),
          ("t", "Uneigentliches Integral: ∫ von 1 bis ∞ 1/x² dx = 1 (konvergent), ∫ 1/x dx divergiert.")],
         seed=5, font_path=FONTS[0]).save(OUT / "hw_mathe_integrale.jpg", "JPEG", quality=85)
    shutil.copy(OUT / "hw_mathe_integrale.jpg", OUT / "Kopie von hw_mathe_integrale (2).jpg")
    page([("h", "Harmonischer Oszillator – Herleitung"),
          ("t", "Feder: F = −k x. Newton: m x'' = −k x  ⇒  x'' + ω² x = 0 mit ω = √(k/m)."),
          ("t", "Ansatz x(t) = A cos(ωt) + B sin(ωt); Anfangsbedingungen x(0) = x₀, v(0) = v₀ ⇒ A = x₀, B = v₀/ω."),
          ("t", "Energie: E = ½ m v² + ½ k x² = ½ k A² ist erhalten."),
          ("t", "Gedämpft: m x'' + γ x' + k x = 0, charakteristische Gleichung λ² + (γ/m)λ + ω² = 0."),
          ("t", "Schwingfall, Kriechfall, aperiodischer Grenzfall je nach Diskriminante.")],
         seed=9, font_path=FONTS[1]).save(OUT / "hw_physik_oszillator.jpg", "JPEG", quality=85)
    tex_pdf(ECONOMETRICS, OUT / "oekonometrie_regression.pdf")
    tex_pdf(KANT, OUT / "kant_ethics_en.pdf")
    tex_pdf(RINGS, OUT / "ringe_koerper.pdf")
    tex_pdf(DRAMA, OUT / "spannung_drama.pdf")
    scanned_pdf(SCAN_TEXT, OUT / "scan_zellbiologie.pdf")
    (OUT / "vl3_stichpunkte.txt").write_text(NOTES_RAW)
    (OUT / "notiz_kurz.txt").write_text(NOTE_TINY)
    print("written:", sorted(p.name for p in OUT.iterdir()))


if __name__ == "__main__":
    main()
