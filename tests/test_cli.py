from pathlib import Path

import pytest

from quire.cli import main


def test_main_with_no_args_returns_usage_error() -> None:
    assert main([]) == 2

def test_build_requires_existing_folder(tmp_path: Path) -> None:
    missing = tmp_path / "nope"
    assert main(["build", str(missing)]) == 1    

def test_ask_without_a_wiki_returns_an_error(tmp_path: Path) -> None:
    assert main(["ask", "anything", "--wiki", str(tmp_path / "missing")]) == 1


def test_a_claude_model_on_ollama_is_caught() -> None:
    from quire.cli import model_mismatch

    problem = model_mismatch("ollama", "claude-opus-5")
    assert problem is not None
    assert "--provider anthropic" in problem


def test_an_ollama_model_on_anthropic_is_caught() -> None:
    from quire.cli import model_mismatch

    assert model_mismatch("anthropic", "qwen3:8b") is not None


def test_matching_pairs_pass() -> None:
    from quire.cli import model_mismatch

    assert model_mismatch("ollama", "qwen3:8b") is None
    assert model_mismatch("anthropic", "claude-sonnet-5") is None
    assert model_mismatch("ollama", None) is None


def test_ask_rejects_a_mismatched_model_before_any_request(tmp_path: Path) -> None:
    wiki = tmp_path / "wiki"
    wiki.mkdir()
    (wiki / "index.md").write_text("# Index\n")

    assert main(["ask", "anything", "--wiki", str(wiki), "--model", "claude-opus-5"]) == 2


def test_an_unreachable_model_server_gives_a_short_message(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    import quire.cli as cli

    def refuse(_: object) -> int:
        raise ConnectionError("Failed to connect to Ollama.")

    monkeypatch.setattr(cli, "_ask", refuse)
    assert cli.main(["ask", "anything", "--wiki", str(tmp_path)]) == 3
    out = capsys.readouterr().out
    assert "cannot reach the model server" in out
    assert "Traceback" not in out


def test_a_model_from_another_family_is_caught_before_any_request() -> None:
    from quire.cli import model_mismatch

    assert "provider gemini" in (model_mismatch("ollama", "gemini-2.5-flash") or "")
    assert model_mismatch("anthropic", "gpt-5") is not None
    assert model_mismatch("gemini", "claude-opus-5-5") is not None
    assert model_mismatch("openai", "mistral-large") is None
    assert model_mismatch("anthropic", "claude-opus-5-5") is None


def test_sync_needs_a_wiki_that_records_its_source(tmp_path: Path) -> None:
    (tmp_path / "wiki").mkdir()
    assert main(["sync", "--wiki", str(tmp_path / "wiki")]) == 1
