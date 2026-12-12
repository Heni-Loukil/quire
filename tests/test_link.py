from pathlib import Path

from quire.link import (
    Suggestion,
    Suggestions,
    apply_suggestions,
    autolink,
    cochange_relations,
    import_relations,
    stem,
)


def test_autolink_wraps_a_known_title() -> None:
    titles = {"chunking strategies": "chunking-strategies"}
    out = autolink("We rely on chunking strategies here.", titles, self_slug="other")
    assert "[[chunking-strategies|chunking strategies]]" in out


def test_autolink_never_links_a_page_to_itself() -> None:
    titles = {"chunking strategies": "chunking-strategies"}
    out = autolink("About chunking strategies.", titles, self_slug="chunking-strategies")
    assert "[[" not in out


def test_autolink_links_each_title_once() -> None:
    titles = {"guardrails": "guardrails"}
    out = autolink("guardrails and more guardrails", titles, self_slug="x")
    assert out.count("[[") == 1


def test_autolink_prefers_the_longest_title() -> None:
    titles = {"chunking": "chunking", "chunking strategies": "chunking-strategies"}
    out = autolink("We use chunking strategies.", titles, self_slug="x")
    assert "[[chunking-strategies|chunking strategies]]" in out
    assert "[[chunking|chunking]]" not in out


def test_autolink_is_case_insensitive() -> None:
    titles = {"agent tools": "agent-tools"}
    out = autolink("The Agent Tools are listed below.", titles, self_slug="x")
    assert "[[agent-tools|Agent Tools]]" in out


def test_stem_lets_two_forms_of_a_word_meet() -> None:
    assert stem("compression") == stem("compressor") == "compress"
    assert stem("guardrails") == "guardrail"
    # a stem under four letters is kept whole, or "ring" would match "r..."
    assert stem("ring") == "ring"


def test_autolink_matches_another_word_form() -> None:
    titles = {"context compression": "context-compression"}
    out = autolink("The context compressor shrinks old outputs.", titles, self_slug="x")
    assert "[[context-compression|context compressor]]" in out


def test_autolink_matches_an_alias() -> None:
    phrases = {"chunking strategies": "chunking", "text splitting": "chunking"}
    out = autolink("Documents go through text splitting first.", phrases, self_slug="x")
    assert "[[chunking|text splitting]]" in out


def test_autolink_never_links_inside_an_existing_link() -> None:
    titles = {"agent": "agent", "agent tools": "agent-tools"}
    out = autolink("See [[setup|agent setup]] and the agent here.", titles, self_slug="x")
    assert "[[setup|agent setup]]" in out
    assert "the [[agent|agent]] here" in out


def test_suggestions_are_kept_only_when_they_check_out() -> None:
    body = "It shrinks old tool outputs before the next call."
    suggestions = Suggestions(
        links=[
            Suggestion(slug="context-compression", phrase="old tool outputs"),
            Suggestion(slug="ghost-page", phrase="next call"),
            Suggestion(slug="retries", phrase="a phrase that is not in the text"),
            Suggestion(slug="self", phrase="shrinks"),
        ]
    )
    known = {
        "context-compression": "Context compression. Shrinks old tool outputs.",
        "retries": "Retries",
        "self": "Self",
    }
    out, accepted = apply_suggestions(body, suggestions, known, self_slug="self")
    assert [link.slug for link in accepted] == ["context-compression"]
    assert "[[context-compression|old tool outputs]]" in out
    assert out.count("[[") == 1


def test_a_suggestion_must_share_a_word_with_its_target() -> None:
    body = "This forms the basis for vector search."
    wrong = Suggestions(links=[Suggestion(slug="wiki-navigation", phrase="vector search")])
    known = {"wiki-navigation": "Wiki navigation. Wiki traversal. Answers by reading pages."}
    out, accepted = apply_suggestions(body, wrong, known, self_slug="x")
    assert accepted == []
    assert "[[" not in out


def test_a_suggestion_cannot_be_a_whole_clause() -> None:
    body = "Chunks are then used for indexing and retrieval later on."
    long = Suggestions(
        links=[Suggestion(slug="vr", phrase="then used for indexing and retrieval later on")]
    )
    _, accepted = apply_suggestions(body, long, {"vr": "Vector retrieval"}, self_slug="x")
    assert accepted == []


def _write(repo: Path, path: str, text: str) -> None:
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text)


def test_import_relations_follow_absolute_and_relative_imports(tmp_path: Path) -> None:
    _write(tmp_path, "src/pkg/agent.py", "from pkg.tools import run\nfrom . import store\n")
    _write(tmp_path, "src/pkg/tools.py", "def run() -> None: ...\n")
    _write(tmp_path, "src/pkg/store.py", "import json\n")
    sources = {
        "agent": ["src/pkg/agent.py"],
        "tools": ["src/pkg/tools.py"],
        "store": ["src/pkg/store.py"],
    }
    relations = {(r.source, r.target, r.kind) for r in import_relations(tmp_path, sources)}
    assert relations == {("agent", "tools", "IMPORTS"), ("agent", "store", "IMPORTS")}


def test_cochange_needs_repeated_shared_commits() -> None:
    sources = {"a": ["a.py"], "b": ["b.py"], "c": ["c.py"]}
    commits = [["a.py", "b.py"], ["a.py", "b.py"], ["a.py", "c.py"]]
    relations = cochange_relations(commits, sources)
    assert [(r.source, r.target, r.weight) for r in relations] == [("a", "b", 2)]


def test_cochange_ignores_huge_commits() -> None:
    sources = {"a": ["a.py"], "b": ["b.py"]}
    huge = ["a.py", "b.py", *[f"f{i}.py" for i in range(40)]]
    assert cochange_relations([huge, huge, huge], sources) == []


def test_a_word_every_page_shares_is_not_evidence() -> None:
    known = {
        "wiki-navigation": "Wiki navigation. Answers questions by reading pages.",
        "wiki-assembly": "Wiki assembly. Writes the pages.",
        "wiki-index": "Wiki index. Lists the pages.",
        "link-suggestions": "Link suggestions between pages of the wiki.",
        "git-facts": "Git facts. Reads history.",
    }
    body = "It also covers suggesting wiki links."
    wrong = Suggestions(links=[Suggestion(slug="wiki-navigation", phrase="suggesting wiki links")])
    _, accepted = apply_suggestions(body, wrong, known, self_slug="x")
    assert accepted == []

    right = Suggestions(links=[Suggestion(slug="link-suggestions", phrase="suggesting wiki links")])
    _, accepted = apply_suggestions(body, right, known, self_slug="x")
    assert [link.slug for link in accepted] == ["link-suggestions"]


def test_code_abbreviations_meet_the_words_they_stand_for() -> None:
    from quire.link import content_stems

    assert content_stems("context size") & content_stems("num_ctx: int = 8192")
    assert content_stems("maximum steps") <= content_stems("MAX_STEPS = 6")


def test_an_alias_never_matches_the_start_of_a_longer_word() -> None:
    from quire.link import phrase_pattern

    def matches(phrase: str, text: str) -> bool:
        pattern = phrase_pattern(phrase)
        return pattern is not None and pattern.search(text) is not None

    # a real build linked "maintaining" to a page aliased "main"
    assert not matches("main", "maintaining the cache")
    assert not matches("app", "an appropriate limit")
    assert matches("main", "the main loop")
    assert matches("chunking strategies", "each chunking strategy")


def test_links_are_stripped_back_to_their_words() -> None:
    from quire.link import strip_links

    assert strip_links("see [[a|the alpha]] and [[b]].") == "see the alpha and b."
