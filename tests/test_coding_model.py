import pytest

from app.coding import model as llm_client
from app.coding.model import LLMClient, LLMError, parse_args, rescue_tool_calls
from app.llm.providers import Connection
from tests.streaming import call

TOOLS = [{"name": "read_file", "description": "Read", "parameters": {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}}]
HI = [{"role": "user", "content": "hi"}]


def openai_client(provider):
    return LLMClient(Connection("custom", "openai", provider.key, provider.url + "/v1", "fake-coder", True), 60000)


def claude(provider):
    return LLMClient(Connection("anthropic", "anthropic", "sk-ant-test", provider.url, "claude-test"))


def test_ollama_is_recognised_by_its_address():
    def api(provider, url):
        return llm_client.dialect(Connection(provider, "openai", "", url, "m")).api
    assert api("custom", "http://localhost:11434/v1") == api("server", "http://127.0.0.1:11434/v1") == "ollama"
    assert api("custom", "http://localhost:8000/v1") == api("openai", "https://api.openai.com/v1") == "openai"


def test_parse_args_repairs_only_the_obvious():
    assert parse_args('{"a": 1,}') == {"a": 1}
    assert parse_args('```json\n{"a": "x\ny"}\n```') == {"a": "x\ny"}
    assert parse_args('"{\\"a\\": 1}"') == {"a": 1}
    assert parse_args('{"content": "cut o') is None
    assert parse_args("[1]") is None


def test_rescue_tool_calls_written_as_text():
    calls, rest = rescue_tool_calls('Reading.\n<tool_call>\n{"name": "read_file", "arguments": {"path": "a.py"}}\n</tool_call>', {"read_file"})
    assert calls[0].args == {"path": "a.py"} and rest == "Reading."
    assert rescue_tool_calls('Use {"name": "other", "arguments": {}} here', {"read_file"})[0] == []


@pytest.mark.asyncio
async def test_streamed_tool_calls_and_usage(provider):
    provider.script = [{"text": "Let me look.", "calls": [("read_file", {"path": "a.py"}), ("read_file", {"path": "b.py"})]}]
    seen = []

    async def on_text(channel, text):
        seen.append(text)
    c = openai_client(provider)
    r = await c.complete("sys", HI, TOOLS, on_text)
    assert [x.args["path"] for x in r.tool_calls] == ["a.py", "b.py"] and r.stop == "tools"
    assert "".join(seen) == r.text == "Let me look."
    assert (r.usage.input, r.usage.cached, r.usage.output) == (1000, 200, 50)
    provider.script = [{"text": "done"}]
    await c.complete("sys", HI + [{"role": "assistant", "reply": r}, {"role": "tool", "results": [
        {"id": x.id, "name": x.name, "content": "ok", "is_error": False} for x in r.tool_calls]}], TOOLS)
    sent = provider.requests[-1]["messages"]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "tool", "tool"]
    assert sent[2]["tool_calls"][0]["id"] == sent[3]["tool_call_id"]


@pytest.mark.asyncio
async def test_model_without_tools_switches_to_text_protocol(provider):
    provider.script = [{"status": 400, "error": "fake-coder does not support tools"},
                       {"text": 'Ok\n```tool_call\n{"name": "read_file", "arguments": {"path": "a.py"}}\n```'}]
    c = openai_client(provider)
    r = await c.complete("sys", HI, TOOLS)
    assert r.tool_calls[0].args == {"path": "a.py"} and r.text == "Ok"
    assert "tools" not in provider.requests[1] and "read_file" in provider.requests[1]["messages"][0]["content"]


@pytest.mark.asyncio
async def test_refused_parameter_is_dropped(provider):
    provider.script = [{"status": 400, "error": "Unknown field: stream_options"}, {"text": "fine"}]
    assert (await openai_client(provider).complete("s", HI)).text == "fine"
    assert "stream_options" not in provider.requests[1]


@pytest.mark.asyncio
@pytest.mark.parametrize("status,error,kind", [(400, "maximum context length is 60000 tokens", "context"), (404, "no such model", "not_found"), (400, "bad", "bad_request")])
async def test_errors_are_classified(provider, status, error, kind):
    provider.script = [{"status": status, "error": error}]
    with pytest.raises(LLMError) as e:
        await openai_client(provider).complete("s", HI)
    assert e.value.kind == kind


@pytest.mark.asyncio
async def test_anthropic_replays_thinking_unchanged(provider):
    provider.script = [{"text": "Looking", **call("read_file", path="a.py")}, {"text": "done"}]
    c = claude(provider)
    r = await c.complete("sys", HI, TOOLS)
    assert (r.text, r.reasoning, r.stop, r.tool_calls[0].args) == ("Looking", "hmm", "tools", {"path": "a.py"})
    assert (r.usage.input, r.usage.cached) == (105, 90)
    await c.complete("sys", HI + [{"role": "assistant", "reply": r}, {"role": "tool", "results": [
        {"id": "toolu_0", "name": "read_file", "content": "x", "is_error": False}]}], TOOLS)
    first, second = provider.requests
    assert second["messages"][:1] == first["messages"] and second["system"] == first["system"] and second["tools"] == first["tools"]
    assert second["messages"][1]["content"][0] == {"type": "thinking", "thinking": "hmm", "signature": "sig1"}
    assert second["messages"][2]["content"][0]["tool_use_id"] == "toolu_0"
    assert first["cache_control"] == {"type": "ephemeral"} and "temperature" not in first


@pytest.mark.asyncio
async def test_anthropic_older_model_drops_adaptive_thinking(provider, monkeypatch):
    provider.script = [{"status": 400, "error": "adaptive thinking is not supported on this model"}, {"text": "ok"}]
    assert (await claude(provider).complete("s", HI)).text == "ok"
    assert "thinking" not in provider.requests[1]


@pytest.mark.asyncio
async def test_refusal_is_an_error_not_an_answer(provider, monkeypatch):
    provider.script = [{"text": "", "finish": "refusal"}]
    with pytest.raises(LLMError) as e:
        await claude(provider).complete("s", HI)
    assert e.value.kind == "refusal"


@pytest.mark.asyncio
async def test_broken_stream_is_retried(provider, monkeypatch):
    async def quick(_):
        return None
    monkeypatch.setattr(llm_client.asyncio, "sleep", quick)
    provider.script = [{"status": 500, "error": "x"}] * 2 + [{"text": "back"}]
    c = openai_client(provider)
    c._client.max_retries = 0  # the SDK's own retries are not what is being tested
    assert (await c.complete("s", HI)).text == "back"


@pytest.mark.asyncio
async def test_ollama_is_told_the_context_window(provider, monkeypatch):
    provider.script = [{"text": "Ok", **call("read_file", path="a.py")}, {"status": 400, "error": "m does not support tools"}, {"text": "x"}]
    monkeypatch.setattr(llm_client, "dialect", lambda c: llm_client.Dialect("ollama", "ollama", 16_384))
    c = LLMClient(Connection("custom", "openai", "", provider.url + "/v1", "m", True))
    r = await c.complete("s", HI, TOOLS)
    assert provider.requests[0]["options"]["num_ctx"] == 16384
    assert r.tool_calls[0].args == {"path": "a.py"} and r.stop == "tools" and r.usage.input == 70
    await c.complete("s", HI + [{"role": "assistant", "reply": r}, {"role": "tool", "results": [
        {"id": r.tool_calls[0].id, "name": "read_file", "content": "body", "is_error": False}]}], TOOLS)
    sent = provider.requests[1]["messages"]
    assert sent[2]["tool_calls"][0]["function"]["arguments"] == {"path": "a.py"} and sent[3]["tool_name"] == "read_file"
    assert c.text_tools and "tools" not in provider.requests[2]


@pytest.mark.asyncio
async def test_a_call_written_as_text_next_to_a_real_one_is_not_lost(provider):
    written = '{"name": "read_file", "arguments": {"path": "a.py"}}'
    provider.script = [{"text": f"First {written}", "calls": [("read_file", {"path": "b.py"})]}, {"text": written, "calls": [("read_file", {"path": "a.py"})]}]
    c = openai_client(provider)
    assert [t.args["path"] for t in (await c.complete("s", HI, TOOLS)).tool_calls] == ["a.py", "b.py"]
    assert len((await c.complete("s", HI, TOOLS)).tool_calls) == 1  # the same call twice is one call
    await c.close()
