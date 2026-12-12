from quire.model import FakeClient
from quire.outline import PageSpec
from quire.similar import candidates, find_similar, similar_relations
from quire.write_pages import Page


def _page(slug: str, title: str, summary: str, aliases: list[str] | None = None) -> Page:
    spec = PageSpec(title=title, slug=slug, summary=summary, aliases=aliases or [])
    return Page(spec=spec, body="")


def _wiki() -> dict[str, list[Page]]:
    return {
        "one": [
            _page("context-compression", "Context compression", "Shrinks old tool outputs."),
            _page("data-loading", "Data loading", "Reads the data files."),
        ],
        "two": [
            _page("compressor", "Context compressor", "Summarises tool outputs to save context."),
            _page("data-export", "Data export", "Writes the data out."),
        ],
        "three": [_page("billing", "Billing", "Charges customers monthly.")],
    }


def test_the_same_idea_in_two_projects_is_a_candidate() -> None:
    pairs = {(c.left, c.right) for c in candidates(_wiki())}
    assert ("one/context-compression", "two/compressor") in pairs


def test_a_shared_vague_word_is_not_enough() -> None:
    pairs = {(c.left, c.right) for c in candidates(_wiki())}
    # both only share "data", which most pages here use
    assert ("one/data-loading", "two/data-export") not in pairs
    assert not any("billing" in left + right for left, right in pairs)


def test_pages_of_one_project_are_never_paired() -> None:
    wiki = {"one": [_page("a", "Context compression", "x"), _page("b", "Context compressor", "y")]}
    assert candidates(wiki) == []


def test_the_model_confirms_and_its_verdicts_are_reused() -> None:
    client = FakeClient(['{"same": [1]}'])
    confirmed, verdicts = find_similar(_wiki(), client)
    assert [(c.left, c.right) for c in confirmed] == [("one/context-compression", "two/compressor")]

    again = FakeClient([])  # nothing queued: a second call would fail
    confirmed_again, _ = find_similar(_wiki(), again, verdicts)
    assert again.prompts == []
    assert confirmed_again == confirmed


def test_a_rejected_pair_is_not_linked() -> None:
    confirmed, verdicts = find_similar(_wiki(), FakeClient(['{"same": []}']))
    assert confirmed == []
    assert verdicts and not any(verdicts.values())


def test_a_broken_reply_confirms_nothing() -> None:
    confirmed, verdicts = find_similar(_wiki(), FakeClient(['{"same": [1']))
    assert confirmed == [] and verdicts == {}


def test_confirmed_pairs_become_similar_relations() -> None:
    confirmed, _ = find_similar(_wiki(), FakeClient(['{"same": [1]}']))
    (relation,) = similar_relations(confirmed)
    assert (relation.source, relation.target, relation.kind) == (
        "context-compression",
        "compressor",
        "SIMILAR",
    )
