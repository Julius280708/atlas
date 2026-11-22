import json, re
from pathlib import Path

def alts_for(t):
    """Notation variants of the same written formula (generated once, part of the annotation)."""
    out = set()
    v = t
    for a, b in ((r"\arg", "arg"), (r"\tan", "tan"), (r"\varphi", r"\phi"), (r"\mathbb{N}", "N"), (r"\mathbb{Z}", "Z"),
                 (r"\mathbb{R}", "R")):
        v = v.replace(a, b)
    if v != t:
        out.add(v)
    v2 = t.replace(r"\varphi", r"\phi")
    if v2 != t:
        out.add(v2)
    v3 = re.sub(r"(\d),(\d)", r"\1{,}\2", t)
    if v3 != t:
        out.add(v3)
    return sorted(out)

def M(*items):
    out = []
    for it in items:
        if isinstance(it, tuple):
            tex, extra = it[0], list(it[1:])
        else:
            tex, extra = it, []
        a = sorted(set(alts_for(tex) + extra))
        out.append({"tex": tex, **({"alts": a} if a else {})})
    return out

pages = [
 {"file": "07-10-2026 VK H.pdf", "page": 2, "subject": "Mathematik", "category": ["mathematics", "mixed", "diagram"],
  "text": [
   "1.4 Anordnung komplexer Zahlen", "Satz 4:", "Es ist weder $i > 0$ noch $i < 0$", "Beweis:",
   "Angenommen $i > 0$", "$\\Rightarrow i \\cdot i > 0 \\Rightarrow -1 > 0$ ↯", "Angenommen $i < 0$",
   "$\\Rightarrow -i > 0$", "$(-i)(-i) > 0 \\Rightarrow i \\cdot i > 0 \\Rightarrow -1 > 0$ ↯", "Folgerung:",
   "Die Zahl $i$ kann man nicht auf dem Zahlenstrahl eintragen.", "Und jede andere Zahl mit $Im(z) \\neq 0$ auch nicht."],
  "math": M("i > 0", "i < 0", "i > 0", "\\Rightarrow i \\cdot i > 0 \\Rightarrow -1 > 0", "i < 0", "\\Rightarrow -i > 0",
            "(-i)(-i) > 0 \\Rightarrow i \\cdot i > 0 \\Rightarrow -1 > 0",
            ("Im(z) \\neq 0", "\\operatorname{Im}(z) \\neq 0", "\\mathrm{Im}(z) \\neq 0")),
  "figures": [{"kind": "complex_plane", "labels": ["Re", "Im", "2+i"],
               "content": "axes Re (right) and Im (up) with ticks -3..3 and i, -i; points 2+i and -2-i marked with x"}],
  "crossed_out": []},
 {"file": "30-09-2026 Mathe H.pdf", "page": 2, "subject": "Mathematik", "category": ["mathematics", "calculus", "mixed"],
  "text": [
   "Rechnerische Überprüfung von Stammfunktionen:", "Bsp: Ist $F(x) = 3x(x^2+1)$", "die Stammfunktion von",
   "$f(x) = 3 \\cdot 2x$", "Vorgehen: $F(x)$ ableiten", "$F(x) = 3x^3 + 3x$", "$F'(x) = 9x^2 + 3$",
   "Nein! $F'$ ist nicht die Ableitung von $F$"],
  "math": M("F(x) = 3x(x^2+1)", "f(x) = 3 \\cdot 2x", "F(x)", "F(x) = 3x^3 + 3x", "F'(x) = 9x^2 + 3"),
  "figures": [], "crossed_out": []},
 {"file": "21-10-2026 VK H.pdf", "page": 1, "subject": "Mathematik", "category": ["mathematics", "fractions", "greek", "diagram"],
  "text": [
   "Definition 11:", "Der Winkel zwischen der positiven reellen Achse und dem Vektor $z$ heißt Argument von $z$, kurz $\\arg(z)$",
   "In der Regel wird $\\arg(z)$ im Bogenmaß angegeben.",
   "$t\\varphi = \\frac{Im(z)}{Re(z)}$", "Satz 5:",
   "$\\arg(z) = \\tan^{-1}(\\frac{Im(z)}{Re(z)})$ falls $z$ im I. Quadranten liegt", "Beispiele:",
   "$\\arg(1+i) = \\tan^{-1}(\\frac{1}{1}) = \\frac{\\pi}{4}$", "$\\arg(1) = 0$", "$\\arg(i) = \\frac{\\pi}{2}$",
   "$\\arg(-i) = \\frac{3\\pi}{2}$ oder $-\\frac{\\pi}{2}$ oder $n\\pi + \\frac{3\\pi}{2}$ $n \\in \\mathbb{N}$", "Satz 6:",
   "Wenn $\\varphi_0$ ein Argument von $z$ ist, dann ist auch $\\varphi = \\varphi_0 + 2\\pi k$ mit $k \\in \\mathbb{Z}$ ein Argument von $z$",
   "Beispiele:", "$\\arg(2+3i) = \\tan^{-1}(\\frac{3}{2}) = 0,98$", "falscher Quadrant",
   "$\\arg(-1+i) = \\frac{3}{4}\\pi$ II Quadrant", "$\\arg(1-i) = \\tan^{-1}(\\frac{-1}{1}) = -\\frac{1}{4}\\pi$ IV Quadrant"],
  "math": M("\\arg(z)", "\\arg(z)", ("t\\varphi = \\frac{Im(z)}{Re(z)}", "\\tan\\varphi = \\frac{Im(z)}{Re(z)}"),
            "\\arg(z) = \\tan^{-1}(\\frac{Im(z)}{Re(z)})", "\\arg(1+i) = \\tan^{-1}(\\frac{1}{1}) = \\frac{\\pi}{4}",
            "\\arg(1) = 0", "\\arg(i) = \\frac{\\pi}{2}", "\\arg(-i) = \\frac{3\\pi}{2}", "-\\frac{\\pi}{2}",
            "n\\pi + \\frac{3\\pi}{2}", "n \\in \\mathbb{N}", "\\varphi_0", "\\varphi = \\varphi_0 + 2\\pi k", "k \\in \\mathbb{Z}",
            "\\arg(2+3i) = \\tan^{-1}(\\frac{3}{2}) = 0,98", "\\arg(-1+i) = \\frac{3}{4}\\pi",
            "\\arg(1-i) = \\tan^{-1}(\\frac{-1}{1}) = -\\frac{1}{4}\\pi"),
  "figures": [{"kind": "angle_sketch", "labels": ["a", "b"], "content": "axes, a line from the origin, angle φ (green) between the positive axis and the line, horizontal leg a and vertical leg b"},
              {"kind": "complex_plane", "labels": ["Re(z)", "Im(z)", "z"], "content": "axes Re(z) (right) and Im(z) (up); vector z (green) from the origin into the first quadrant; angle φ; legs Re(z) (horizontal) and Im(z) (vertical) with a right angle"}],
  "crossed_out": ["tan^{-1}(1/0) ↯ after arg(i)", "arg(-1+i) = tan^{-1}(1/-1) = -1/4 π (red strike)"]},
 {"file": "10-11-2026 VK H.pdf", "page": 1, "subject": "Mathematik", "category": ["mathematics", "exponents", "fractions", "greek", "multi-line", "diagram"],
  "text": [
   "Satz 9:", "Wenn $z = r \\cdot e^{i\\varphi}$, dann ist $\\overline{z} = r \\cdot e^{-i\\varphi}$", "Beweis:",
   "Komplexe Konjugation ≙ Spiegelung an reeller Achse.", "Satz 10: Euler'sche Identität", "$e^{i\\pi} = -1$", "Satz 11:",
   "$z_1 = r_1 e^{i\\varphi_1}$ $z_2 = r_2 e^{i\\varphi_2}$",
   "$\\Rightarrow z_1 \\cdot z_2 = r_1 \\cdot r_2 \\cdot e^{i(\\varphi_1+\\varphi_2)}$", "Satz 12:",
   "$z_1 = r_1 e^{i\\varphi_1}$ $z_2 = r_2 \\cdot e^{i\\varphi_2}$", "$e^{i} \\cdot e^{\\varphi}$",
   "$\\Rightarrow \\frac{z_1}{z_2} = \\frac{r_1}{r_2} \\cdot e^{i(\\varphi_1-\\varphi_2)}$", "Beispiel:",
   "$z_1 = 2 \\cdot e^{i\\frac{\\pi}{3}}$ $z_2 = 2 \\cdot e^{\\frac{2\\pi i}{3}}$",
   "$z_1 \\cdot z_2 = r_1 \\cdot r_2 \\cdot e^{i(\\varphi_1+\\varphi_2)} = 2 \\cdot 2 \\cdot e^{i(\\frac{\\pi}{3}+\\frac{2\\pi}{3})}$",
   "$= 4e^{i\\pi}$", "$= -4$",
   "$\\frac{z_2}{z_1} = \\frac{2e^{i\\frac{2\\pi}{3}}}{2e^{i\\frac{\\pi}{3}}} = e^{i(\\frac{2\\pi}{3}-\\frac{\\pi}{3})} = e^{i\\frac{\\pi}{3}}$",
   "$\\overline{z_1} = 2e^{-i\\frac{\\pi}{3}}$ $\\overline{z_2} = 2e^{-i\\frac{2\\pi}{3}}$",
   "$z_1 \\cdot \\overline{z_1} = 2e^{i\\frac{\\pi}{3}} \\cdot 2e^{-i\\frac{\\pi}{3}} = 4e^{i(\\frac{\\pi}{3}-\\frac{\\pi}{3})} = 4$",
   "allgemein: $z_1 \\cdot \\overline{z_1} = |z_1|^2$"],
  "math": M(("z = r \\cdot e^{i\\varphi}", "z_1 = r \\cdot e^{i\\varphi}"), "\\overline{z} = r \\cdot e^{-i\\varphi}", "e^{i\\pi} = -1",
            "z_1 = r_1 e^{i\\varphi_1}", "z_2 = r_2 e^{i\\varphi_2}", "\\Rightarrow z_1 \\cdot z_2 = r_1 \\cdot r_2 \\cdot e^{i(\\varphi_1+\\varphi_2)}",
            "z_1 = r_1 e^{i\\varphi_1}", "z_2 = r_2 \\cdot e^{i\\varphi_2}", "e^{i} \\cdot e^{\\varphi}",
            "\\Rightarrow \\frac{z_1}{z_2} = \\frac{r_1}{r_2} \\cdot e^{i(\\varphi_1-\\varphi_2)}",
            "z_1 = 2 \\cdot e^{i\\frac{\\pi}{3}}", "z_2 = 2 \\cdot e^{\\frac{2\\pi i}{3}}",
            "z_1 \\cdot z_2 = r_1 \\cdot r_2 \\cdot e^{i(\\varphi_1+\\varphi_2)} = 2 \\cdot 2 \\cdot e^{i(\\frac{\\pi}{3}+\\frac{2\\pi}{3})}",
            "= 4e^{i\\pi}", "= -4",
            "\\frac{z_2}{z_1} = \\frac{2e^{i\\frac{2\\pi}{3}}}{2e^{i\\frac{\\pi}{3}}} = e^{i(\\frac{2\\pi}{3}-\\frac{\\pi}{3})} = e^{i\\frac{\\pi}{3}}",
            "\\overline{z_1} = 2e^{-i\\frac{\\pi}{3}}", "\\overline{z_2} = 2e^{-i\\frac{2\\pi}{3}}",
            "z_1 \\cdot \\overline{z_1} = 2e^{i\\frac{\\pi}{3}} \\cdot 2e^{-i\\frac{\\pi}{3}} = 4e^{i(\\frac{\\pi}{3}-\\frac{\\pi}{3})} = 4",
            "z_1 \\cdot \\overline{z_1} = |z_1|^2"),
  "figures": [{"kind": "complex_plane", "labels": ["Re", "Im", "z_1", "z_2", "1", "2"],
               "content": "axes Re (right) and Im (up); circle of radius 2 (ticks 1 and 2 on Re); red arrows from the origin to z_1 (60°) and z_2 (120°) on the circle; z_2/z_1 near radius 1; arcs for φ_1 and φ_1+φ_2; z_1·z_2 at -4 on the negative real axis"}],
  "crossed_out": []},
 {"file": "11-11-2026 Religion H.pdf", "page": 1, "subject": "Religion", "category": ["religion", "text", "highlighter", "bullets", "margin_sketch"],
  "text": [
   "II Beziehung zw. Mensch und Gott in bibl. Traditionen - Grundelemente des bibl. Gottesverständnis",
   "1. Unverfügbarkeit und Nähe - der Name Gottes",
   "- biblischer Gott = Gott mit Namen ⇒ er ist den Menschen ein Gegenüber, das sie kennen und ansprechen können",
   "- Selbstdarstellung Gottes: „Ich bin da“ / „Ich bin, der ich sein werde“ JHWH",
   "- Der Name drückt eine Bedeutung aus:", "- Zuspruch der Anwesenheit Gottes",
   "- nicht zeitlich festgelegt, sondern umspannt die Zeit",
   "- nicht abschließbar bestimmt, bleibt rätselhaft / offen, Geheimnis", "2. Gott als Schöpfer",
   "Absicht der bibl. Schöpfungstext: keine naturwissenschaftl. Tatsachen-Berichte über das Wie der Weltentstehung",
   "sondern: Gattung der Texte: Mythos; drücken Sinn und Wert der Welt metaphorisch aus; Ausdruck des Glaubens der Verfasser:",
   "- Gott = Warum der Welt, steht hinter ihr, will Welt",
   "- Gott hat Macht aus Nichts / „wüst und leer“ (gestaltloses) Leben zu schaffen",
   "- Mensch ist gewollt von Gott und steht in Beziehung zu Gott", "- Besondere Verantwortung & Stellung des Menschen",
   "- Gott ist präsent und bleibt geheimnisvoll", "- Gott bewertet seine Schöpfung als Gut, Mensch sehr gut"],
  "math": [],
  "figures": [{"kind": "margin_sketch", "labels": [], "content": "pen doodle of a face/figure in the right margin (not related to the text)"}],
  "crossed_out": []},
 {"file": "29-09-26 Religion H.pdf", "page": 1, "subject": "Religion", "category": ["religion", "text", "bullets", "headings"],
  "text": [
   "Religion", "2. Sinnangebote", "a) Merkmale von Lebenssinn in der empirischen Sinnforschung:",
   "Sinn = etwas, dass wir Dingen zuschreiben; nicht-objektiv, sondern individuell", "Merkmale:",
   "- Bedeutsamkeit (es ist nicht egal, was ich tue)", "- Stimmigkeit (was ich tue entspricht dem, was mir wichtig ist)",
   "- Orientierung (ich weiß, in welche Richtung mein Leben gehen soll)", "- Zugehörigkeit (ich habe einen Platz in dieser Welt)",
   "b) Sinnangebote: Wissenschaft, Werbung, Politik, Filme",
   "machen Sinnangebote, z.B. versprechen Sinn durch erfüllende Tätigkeiten, pos. Einfluss auf die Gesellschaft und das damit verbundene Versprechen einer aktiven, sicheren, frei zu gestaltenden Zukunft."],
  "math": [], "figures": [], "crossed_out": []},
]
about = ("V3 test set (2026-11-22): six further pages from ~/Downloads/handwritting, transcribed by the development "
         "assistant (Claude) from 150-dpi crops BEFORE any V3 change and before any model ran on them. NOT confirmed by "
         "the writer. Never used for development: only the final V3-vs-baseline comparison. Conventions as "
         "reference.json; formula 'alts' include notation variants (\\arg/arg, \\tan/tan, \\varphi/\\phi, \\mathbb{N}/N, "
         "decimal comma). Excluded: '20-10-2026 Religion H.pdf' shows the same notes as the baseline page "
         "'21-10-2026 Religion H.pdf' (duplicate photo) and would leak. No integrals, sums, limits or matrices occur in "
         "the available handwriting.")
Path("/Users/julius/Projects/atlas/engine/tests/data/handwriting/reference_v3.json").write_text(
    json.dumps({"about": about, "pages": pages}, ensure_ascii=False, indent=1))
print(sum(len(p["math"]) for p in pages), "formulas,", sum(len(p["text"]) for p in pages), "lines")
