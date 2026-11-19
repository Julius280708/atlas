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


async def test_stalled_model_is_detected(engine, monkeypatch):
    """A runner that sends one token and then hangs must not block ATLAS indefinitely."""
    import asyncio
    import atlas_engine.llm as L

    async def handler(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: application/x-ndjson\r\nTransfer-Encoding: chunked\r\n\r\n")
        line = b'{"message":{"content":"Hel"},"done":false}\n'
        writer.write(f"{len(line):x}\r\n".encode() + line + b"\r\n")
        await writer.drain()
        await asyncio.sleep(30)            # hang

    server = await asyncio.start_server(handler, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    monkeypatch.setattr(L, "FIRST_TOKEN_S", 2)
    monkeypatch.setattr(L, "STALL_S", 1)
    llm = L.LLM(engine.db, base_url=f"http://127.0.0.1:{port}")
    llm.set_role_config("tutor", model="x")
    import time
    t = time.time()
    with pytest.raises(L.LLMError, match="nicht mehr geantwortet"):
        await llm.chat("tutor", [{"role": "user", "content": "hi"}])
    assert time.time() - t < 10 and llm.stalls == 2    # one retry, then a clear error
    server.close()


def test_context_size_is_shared_per_model(engine):
    """Avoid Ollama runner reloads: roles on the same model share one context size."""
    llm = engine.llm
    for r in ("tutor", "research", "evaluator", "document", "vision"):
        llm.set_role_config(r, model="m")
    llm.set_role_config("research", num_ctx=16384)
    llm.set_role_config("tutor", num_ctx=8192)
    opts = llm._options(llm.role_config("tutor"), {"num_ctx": 4096, "temperature": 0.0})
    assert opts["num_ctx"] == 16384 and opts["temperature"] == 0.0
    llm.set_role_config("vision", model="other", num_ctx=4096)
    assert llm._options(llm.role_config("vision"))["num_ctx"] == 4096


def test_conform_rejects_wrong_shape_and_unwraps():
    import pytest
    from atlas_engine.llm import conform
    schema = {"type": "object", "properties": {"sub_questions": {"type": "array"}}, "required": ["sub_questions"]}
    with pytest.raises(ValueError):
        conform(["What are taxes?", "Who pays?"], schema)          # the 'taxes' research failure
    with pytest.raises(ValueError):
        conform({"other": 1}, schema)
    assert conform([{"sub_questions": ["a"]}], schema) == {"sub_questions": ["a"]}
    assert conform({"sub_questions": "a"}, schema) == {"sub_questions": ["a"]}


async def test_cjk_drift_is_asked_again(engine, monkeypatch):
    from atlas_engine.llm import foreign_script
    answers = iter(['{"summary": "Ursache-Wirkung zwischen变化的 fields"}', '{"summary": "Ursache und Wirkung veränderlicher Felder"}'])
    seen = []

    async def fake_chat(role, messages, **kw):
        seen.append(messages)
        return next(answers)
    monkeypatch.setattr(engine.llm, "chat", fake_chat)
    out = await engine.llm.chat_json("tutor", [{"role": "user", "content": "Fasse zusammen"}],
                                     {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]})
    assert out["summary"] == "Ursache und Wirkung veränderlicher Felder" and len(seen) == 2
    assert foreign_script("変化") and not foreign_script("Ampère, Schrödinger, Ελλάδα")
