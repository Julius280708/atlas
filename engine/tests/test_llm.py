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
