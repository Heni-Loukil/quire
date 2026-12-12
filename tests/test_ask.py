from pathlib import Path

from quire.ask import (
    Excerpt,
    View,
    ask,
    linked_slugs,
    load_pages,
    open_source,
    search_pages,
    split_frontmatter,
    verify_citations,
)
from quire.model import FakeClient


def _wiki(tmp_path: Path) -> Path:
    wiki = tmp_path / "wiki"
    concepts = wiki / "concepts" / "demo"
    concepts.mkdir(parents=True)
    (wiki / "index.md").write_text("# Index\n\n- [[alpha|Alpha]] — the alpha module.\n")
    (concepts / "alpha.md").write_text(
        "# Alpha\n\nAlpha compresses context after each tool call. See [[beta]].\n"
    )
    (concepts / "beta.md").write_text("# Beta\n\nBeta stores chunks in Delta tables.\n")
    return wiki


def test_load_pages_reads_every_concept(tmp_path: Path) -> None:
    assert set(load_pages(_wiki(tmp_path))) == {"alpha", "beta"}


def test_search_finds_a_page_by_its_words(tmp_path: Path) -> None:
    pages = load_pages(_wiki(tmp_path))
    assert "alpha" in search_pages(pages, "compresses context")
    assert "no page mentions" in search_pages(pages, "kubernetes")


def test_linked_slugs_extracts_wikilinks() -> None:
    assert linked_slugs("see [[beta]] and [[gamma|Gamma]]") == ["beta", "gamma"]


def test_ask_reads_then_answers(tmp_path: Path) -> None:
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["alpha"]}',
            '{"action": "answer", "slugs": ["alpha"]}',
            "It compresses context.",
        ]
    )
    answer = ask(_wiki(tmp_path), "How is context handled?", client)

    assert answer.text == "It compresses context."
    assert answer.pages_used == ["alpha"]
    assert answer.steps == 2


def test_ask_can_search_before_reading(tmp_path: Path) -> None:
    client = FakeClient(
        [
            '{"action": "search", "query": "Delta"}',
            '{"action": "read", "slugs": ["beta"]}',
            '{"action": "answer", "slugs": ["beta"]}',
            "In Delta tables.",
        ]
    )
    answer = ask(_wiki(tmp_path), "Where are chunks stored?", client)

    assert answer.text == "In Delta tables."
    assert answer.trace[0].startswith("search")


def test_ask_ignores_slugs_that_do_not_exist(tmp_path: Path) -> None:
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["ghost"]}',
            '{"action": "answer", "slugs": []}',
        ]
    )
    answer = ask(_wiki(tmp_path), "anything?", client)
    assert answer.pages_used == []
    assert "no page was read" in answer.text


def test_ask_must_answer_on_the_last_step(tmp_path: Path) -> None:
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["alpha"]}',
            '{"action": "read", "slugs": ["beta"]}',
            "Forced answer on the final step.",
        ]
    )
    answer = ask(_wiki(tmp_path), "anything?", client, max_steps=2)
    assert answer.steps == 2
    assert answer.text == "Forced answer on the final step."


def test_answering_without_reading_is_refused(tmp_path: Path) -> None:
    client = FakeClient(['{"action": "answer", "slugs": []}'])
    answer = ask(_wiki(tmp_path), "anything?", client)
    assert "no page was read" in answer.text
    assert answer.pages_used == []


def test_unknown_slugs_are_reported_back_to_the_agent(tmp_path: Path) -> None:
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["ghost"]}',
            '{"action": "read", "slugs": ["alpha"]}',
            '{"action": "answer", "slugs": ["alpha"]}',
            "Real answer.",
        ]
    )
    answer = ask(_wiki(tmp_path), "anything?", client)
    assert answer.text == "Real answer."
    assert answer.pages_used == ["alpha"]


def _wiki_with_code(tmp_path: Path) -> tuple[Path, Path]:
    """A wiki page whose frontmatter points at a real file in a real folder."""
    repo = tmp_path / "repos" / "demo"
    repo.mkdir(parents=True)
    (repo / "retry.py").write_text(
        '"""Retries."""\n\nMAX_ATTEMPTS = 5\n\n\ndef backoff(attempt: int) -> float:\n'
        "    return 2.0 ** attempt\n"
    )
    wiki = tmp_path / "wiki"
    concepts = wiki / "concepts" / "demo"
    concepts.mkdir(parents=True)
    (wiki / "index.md").write_text("# Index\n\n- [[retries|Retries]] — retry policy.\n")
    (concepts / "retries.md").write_text(
        "---\ntitle: Retries\nrepo: demo\nsummary: s\nsources:\n  - retry.py\n"
        "aliases:\nauthors:\n  - Ada\n---\n\n# Retries\n\nFailed calls are retried.\n"
    )
    return wiki, repo.parent


def test_frontmatter_gives_repo_and_sources(tmp_path: Path) -> None:
    wiki, _ = _wiki_with_code(tmp_path)
    meta, body = split_frontmatter((wiki / "concepts" / "demo" / "retries.md").read_text())
    assert meta.repo == "demo"
    assert meta.sources == ["retry.py"]
    assert body.startswith("# Retries")


def test_ask_follows_a_page_into_its_source_file(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["retries"]}',
            '{"action": "code", "path": "retry.py"}',
            '{"action": "answer", "slugs": ["retries"]}',
            "It tries 5 times (retry.py:3-3).",
        ]
    )
    answer = ask(wiki, "How many attempts?", client, repos={"demo": repos / "demo"})

    assert answer.code_used == ["retry.py:1-7"]
    assert answer.unverified == []
    # the agent saw the numbered file before answering
    assert "    3 | MAX_ATTEMPTS = 5" in client.prompts[2]


def test_code_is_refused_until_a_page_lists_it(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "code", "path": "retry.py"}',
            '{"action": "answer", "slugs": []}',
        ]
    )
    answer = ask(wiki, "anything?", client, repos={"demo": repos / "demo"})
    assert answer.trace[0] == "code refused retry.py"
    assert "not a source of any page you have read" in client.prompts[1]


def test_unverified_citations_are_reported(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["retries"]}',
            '{"action": "answer", "slugs": ["retries"]}',
            '{"action": "answer", "slugs": ["retries"]}',
            "Five attempts, see retry.py:3-3 and agent.py:10-20.",
        ]
    )
    answer = ask(wiki, "How many attempts?", client, repos={"demo": repos / "demo"})
    # reading the page showed retry.py's settings, MAX_ATTEMPTS at line 3
    # among them, so that citation is backed; agent.py was never shown
    assert answer.unverified == ["agent.py:10-20"]


def test_a_long_file_opens_as_an_outline_then_by_symbol(tmp_path: Path) -> None:
    file = tmp_path / "big.py"
    body = "\n".join(f"    x{i} = {i}" for i in range(400))
    file.write_text(
        f'"""Big."""\n\n\ndef first() -> None:\n{body}\n\n\ndef second() -> int:\n    return 2\n'
    )

    excerpt, note = open_source(file, "big.py")
    assert "first (lines" in note and "second (lines" in note
    assert excerpt is not None and excerpt.start == 1

    excerpt, note = open_source(file, "big.py", symbol="second")
    assert note == ""
    assert excerpt is not None and "return 2" in excerpt.text


def test_verify_accepts_lines_inside_an_opened_range() -> None:
    excerpts = [Excerpt(path="src/a.py", start=10, end=40, text="")]
    assert verify_citations("see src/a.py:12-20", excerpts) == []
    assert verify_citations("see src/a.py:5-12", excerpts) == ["src/a.py:5-12"]


def test_a_repeated_read_points_the_agent_to_the_code(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["retries"]}',
            '{"action": "read", "slugs": ["retries"]}',
            '{"action": "answer", "slugs": ["retries"]}',
            '{"action": "answer", "slugs": ["retries"]}',
            "Answer.",
        ]
    )
    ask(wiki, "How many attempts?", client, repos={"demo": repos / "demo"})
    assert '"code" with "path" set to one of: retry.py' in client.prompts[2]


def test_a_path_with_the_wrong_label_still_opens_the_code(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["retries"]}',
            # the real qwen3 reply: right file, wrong action
            '{"action": "read", "slugs": ["retries"], "path": "retry.py"}',
            '{"action": "answer", "slugs": ["retries"]}',
            "Five.",
        ]
    )
    answer = ask(wiki, "How many attempts?", client, repos={"demo": repos / "demo"})
    assert answer.code_used == ["retry.py:1-7"]


def test_answering_without_code_is_challenged_once(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["retries"]}',
            '{"action": "answer", "slugs": ["retries"]}',
            '{"action": "code", "path": "retry.py"}',
            '{"action": "answer", "slugs": ["retries"]}',
            "Five (retry.py:3-3).",
        ]
    )
    answer = ask(wiki, "How many attempts?", client, repos={"demo": repos / "demo"})
    assert "answer challenged: no code opened" in answer.trace
    assert "you have opened no code" in client.prompts[2]
    assert answer.code_used == ["retry.py:1-7"]
    assert answer.unverified == []


def test_reopening_the_same_code_is_pointed_out(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "read", "slugs": ["retries"]}',
            '{"action": "code", "path": "retry.py"}',
            '{"action": "code", "path": "retry.py"}',
            '{"action": "answer", "slugs": ["retries"]}',
            "Five.",
        ]
    )
    answer = ask(wiki, "How many attempts?", client, repos={"demo": repos / "demo"})
    assert "code again retry.py" in answer.trace
    assert "You already opened retry.py:1-7" in client.prompts[3]
    assert answer.code_used == ["retry.py:1-7"]


def test_a_file_that_does_not_fit_once_numbered_opens_as_an_outline(tmp_path: Path) -> None:
    file = tmp_path / "mid.py"
    # under 4,000 raw characters, over the view budget once lines are numbered
    lines = "\n".join(f"    v{i} = {i}" for i in range(230))
    source = f"def first() -> None:\n{lines}\n\n\ndef skip_bots() -> bool:\n    return True\n"
    assert len(source) < 4_000
    file.write_text(source)
    excerpt, note = open_source(file, "mid.py")
    assert "skip_bots (lines" in note
    assert excerpt is None or "skip_bots" not in excerpt.text


def test_search_brings_back_citable_code(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "search", "query": "max attempts"}',
            '{"action": "answer", "slugs": []}',
            "Five (retry.py:3-3).",
        ]
    )
    answer = ask(wiki, "How many attempts?", client, repos={"demo": repos / "demo"})
    # "max attempts" matched MAX_ATTEMPTS word by word, without reading any page,
    # and the hit came back with its surrounding lines as citable evidence
    assert "retry.py:3 (page retries): MAX_ATTEMPTS = 5" in client.prompts[1]
    assert "    3 | MAX_ATTEMPTS = 5" in client.prompts[1]
    assert answer.code_used == ["retry.py:1-6"]
    assert answer.unverified == []


def test_repeating_a_search_is_pointed_out(tmp_path: Path) -> None:
    wiki, repos = _wiki_with_code(tmp_path)
    client = FakeClient(
        [
            '{"action": "search", "query": "attempts"}',
            '{"action": "search", "query": "Attempts"}',
            '{"action": "answer", "slugs": []}',
            '{"action": "answer", "slugs": []}',
        ]
    )
    answer = ask(wiki, "How many?", client, repos={"demo": repos / "demo"})
    assert answer.trace[1] == "search again 'Attempts'"
    assert "You already searched for 'Attempts'" in client.prompts[2]


def test_search_falls_back_to_lines_holding_most_words(tmp_path: Path) -> None:
    from quire.ask import PageMeta, search_code

    (tmp_path / "link.py").write_text(
        "# a commit touching this many files says nothing\nMAX_COMMIT_FILES = 30\n"
    )
    meta = {"links": PageMeta(repo="demo", sources=["link.py"])}
    hits = search_code(meta, {"demo": tmp_path}, "ignored commit files")
    # no line says "ignored", but the two lines with "commit" and "files" come
    # back, the constant first, since that is where a value lives
    assert [hit.line for hit in hits] == [2, 1]


def test_settings_lists_constants_and_default_arguments(tmp_path: Path) -> None:
    from quire.ask import settings_of

    file = tmp_path / "client.py"
    file.write_text(
        "MAX_STEPS = 6\nname = 'x'\n\n\nclass C:\n"
        "    def __init__(self, host: str = 'h', num_ctx: int = 8192, x=None) -> None:\n"
        "        pass\n"
    )
    shown = [setting.text for setting in settings_of(file, "client.py")]
    assert shown[0] == "    1 | MAX_STEPS = 6"
    assert any("num_ctx" in line and "8192" in line for line in shown)
    # lowercase module names and None defaults are not settings
    assert not any("name = " in line or "x=None" in line for line in shown)


def _crowded_view() -> View:
    big = "x = 1\n" * 400
    return View(
        index="# Index\n\n" + "\n".join(f"- [[p{i}|Page {i}]] about thing {i}" for i in range(200))
        + "\n- [[retries|Retries]] about retry attempts",
        slugs=", ".join(f"p{i}" for i in range(200)),
        read={"retries": "Retries are attempted. " * 300},
        excerpts=[Excerpt(path=f"f{i}.py", start=1, end=400, text=big) for i in range(4)],
        settings=[],
    )


def test_a_prompt_too_big_for_a_small_window_is_shrunk_but_keeps_the_question() -> None:
    from quire.ask import Limits, fit_navigation
    from quire.model import FakeClient, estimate_tokens

    limits = Limits.for_client(FakeClient([], context_tokens=8192, output_tokens=1024))
    question = "How many retry attempts are made?"
    prompt, cuts = fit_navigation(
        _crowded_view(), question, linked=[], files=[], steps_left=3, limits=limits
    )
    assert estimate_tokens(prompt) <= limits.budget_tokens
    assert cuts  # something had to give
    assert question in prompt  # never the question
    assert "Choose one action." in prompt  # never the instructions
    # the newest code excerpt survives longest
    assert "=== code f3.py:1-400 ===" in prompt


def test_a_large_window_gets_everything_and_wider_views() -> None:
    from quire.ask import CODE_VIEW_CHARS, Limits, fit_navigation
    from quire.model import FakeClient

    limits = Limits.for_client(FakeClient([], context_tokens=1_000_000, output_tokens=16_000))
    prompt, cuts = fit_navigation(
        _crowded_view(), "anything?", linked=[], files=[], steps_left=3, limits=limits
    )
    assert cuts == ""
    assert all(f"=== code f{i}.py:1-400 ===" in prompt for i in range(4))
    assert limits.code_chars > CODE_VIEW_CHARS


def test_the_answer_prompt_is_fitted_too(tmp_path: Path) -> None:
    from quire.ask import Limits, fit_answer
    from quire.model import FakeClient, estimate_tokens

    limits = Limits.for_client(FakeClient([], context_tokens=8192, output_tokens=1024))
    view = _crowded_view()
    # six excerpts of 3,000 characters: about 6,000 tokens of code alone
    many = [Excerpt(path=f"g{i}.py", start=1, end=500, text="y = 2\n" * 500) for i in range(6)]
    prompt, cuts = fit_answer("How many?", view.read, many, [], limits)
    assert estimate_tokens(prompt) <= limits.budget_tokens
    assert "How many?" in prompt and cuts
