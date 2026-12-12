from pathlib import Path

from pydantic import BaseModel

from quire.model import FakeClient


class Outline(BaseModel):
    pages: list[str]


def test_fake_client_returns_queued_responses() -> None:
    client = FakeClient(['{"pages": ["a", "b"]}'])
    result = client.complete("anything", schema=Outline)
    assert isinstance(result, Outline)
    assert result.pages == ["a", "b"]


def test_fake_client_records_prompts() -> None:
    client = FakeClient(["first", "second"])
    client.complete("prompt one")
    client.complete("prompt two")
    assert client.prompts == ["prompt one", "prompt two"]

def test_json_payload_strips_code_fences() -> None:
    from quire.model import _json_payload

    fenced = '```json\n{"pages": []}\n```'
    assert _json_payload(fenced) == '{"pages": []}'


def test_json_payload_finds_an_object_inside_prose() -> None:
    from quire.model import _json_payload

    assert _json_payload('Sure! {"pages": []} hope that helps') == '{"pages": []}'


def test_json_payload_rejects_a_reply_without_json() -> None:
    import pytest

    from quire.model import _json_payload

    with pytest.raises(ValueError, match="no JSON object"):
        _json_payload("I cannot help with that.")


def test_make_client_rejects_an_unknown_provider() -> None:
    import pytest

    from quire.model import make_client

    with pytest.raises(ValueError, match="unknown provider"):
        make_client("gpt")


def test_the_prompt_budget_follows_the_model_window() -> None:
    from quire.model import prompt_budget

    small = FakeClient([], context_tokens=8192, output_tokens=1024)
    large = FakeClient([], context_tokens=1_000_000, output_tokens=16_000)
    assert prompt_budget(small) < 8192 - 1024
    assert prompt_budget(large) > 100 * prompt_budget(small)


def test_the_openai_provider_needs_a_model_name() -> None:
    import pytest

    from quire.model import make_client

    with pytest.raises(ValueError, match="needs --model"):
        make_client("openai")


def _fake_claude(tmp_path: Path, reply: dict[str, object]) -> str:
    """A stand-in for the claude CLI: records how it was called, answers like it."""
    import stat

    log = tmp_path / "calls.json"
    script = tmp_path / "claude"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, sys\n"
        f"open({str(log)!r}, 'w').write(json.dumps("
        "{'argv': sys.argv[1:], 'cwd': os.getcwd(), 'stdin': sys.stdin.read()}))\n"
        f"print(json.dumps({reply!r}))\n"
    )
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


def test_claude_code_runs_without_tools_in_an_empty_folder(tmp_path: Path) -> None:
    import json

    from quire.model import ClaudeCodeClient

    binary = _fake_claude(
        tmp_path, {"is_error": False, "result": "{}", "structured_output": {"pages": ["a"]}}
    )
    client = ClaudeCodeClient(model="opus", binary=binary)
    result = client.complete("outline this", schema=Outline)

    assert isinstance(result, Outline) and result.pages == ["a"]
    call = json.loads((tmp_path / "calls.json").read_text())
    argv = call["argv"]
    assert argv[argv.index("--tools") + 1] == ""  # it can reply, never act
    assert "--no-session-persistence" in argv
    assert "--json-schema" in argv
    assert call["stdin"] == "outline this"  # the prompt never goes through argv
    assert call["cwd"] != str(tmp_path)  # a throwaway folder: no CLAUDE.md is read
    assert client.context_tokens == 1_000_000


def test_claude_code_errors_are_reported(tmp_path: Path) -> None:
    import pytest

    from quire.model import ClaudeCodeClient

    binary = _fake_claude(tmp_path, {"is_error": True, "result": "Not logged in"})
    with pytest.raises(RuntimeError, match="Not logged in"):
        ClaudeCodeClient(binary=binary).complete("hi")
