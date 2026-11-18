import pytest

from atlas_engine.llm import LLM, parse_json, hardware_info


def test_parse_json_variants():
    assert parse_json('{"a":1}') == {"a": 1}
    assert parse_json('```json\n{"a":1}\n```') == {"a": 1}
    assert parse_json('<think>hmm</think>\n{"a":[1,2]}') == {"a": [1, 2]}
    assert parse_json('Sure! Here it is: {"a":2} hope that helps') == {"a": 2}
    with pytest.raises(ValueError):
        parse_json("no json here")


def test_role_configs_independent(engine):
    llm = engine.llm
    llm.set_role_config("tutor", model="m-a", temperature=0.9)
    llm.set_role_config("evaluator", model="m-b", num_ctx=4096)
    assert llm.role_config("tutor").model == "m-a"
    assert llm.role_config("tutor").temperature == 0.9
    assert llm.role_config("evaluator").model == "m-b"
    assert llm.role_config("evaluator").num_ctx == 4096
    assert llm.role_config("evaluator").temperature == 0.1  # default kept


def test_hardware_info():
    h = hardware_info()
    assert h["memory_total"] > 0
    assert h["cores"] > 0


def test_latex_escape_repair():
    # unescaped LaTeX inside JSON strings (what models often produce)
    raw = r'{"a": "$\frac{1}{2}$ and $\beta$ and $\theta$, $\rho$, $\nabla f$, $\alpha$, $\langle\psi|$", "b": "line1\nline2", "c": "tab\there"}'
    d = parse_json(raw)
    assert d["a"] == r"$\frac{1}{2}$ and $\beta$ and $\theta$, $\rho$, $\nabla f$, $\alpha$, $\langle\psi|$"
    assert d["b"] == "line1\nline2"      # genuine newline kept
    assert d["c"] == "tab\there"         # 'there' is not a LaTeX command → real tab
    # correctly escaped JSON is untouched
    assert parse_json(r'{"x": "$\\frac{a}{b}$ \\\\ next"}')["x"] == r"$\frac{a}{b}$ \\ next"
    # over-escaped LaTeX collapses
    assert parse_json(r'{"x": "$\\\\rangle$"}')["x"] == r"$\rangle$"
    # lone surrogate does not crash
    assert "�" in parse_json('{"x": "bad \\ud835 char"}')["x"]
    # unicode escapes survive
    assert parse_json('{"x": "\\u00e4"}')["x"] == "ä"
