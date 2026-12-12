import json
from pathlib import Path

from quire.assemble import build_graph, slugify, write_wiki
from quire.git_scan import RepoFacts
from quire.outline import PageSpec
from quire.write_pages import Page


def _page(slug: str = "alpha", authors: list[str] | None = None, body: str = "Body.") -> Page:
    return Page(
        spec=PageSpec(title=slug.title(), slug=slug, summary="A summary.", sources=[f"{slug}.py"]),
        body=body,
        authors=authors if authors is not None else ["Ada Lovelace"],
    )


def _facts(tmp_path: Path) -> RepoFacts:
    return RepoFacts(name="demo", path=tmp_path, trunk="main")


def test_slugify_handles_punctuation_and_case() -> None:
    assert slugify("Jon Paul DOE") == "jon-paul-doe"
    assert slugify("an.vanberg") == "an-vanberg"


def test_write_wiki_creates_the_expected_layout(tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    write_wiki({"demo": [_page()]}, {"demo": _facts(tmp_path)}, out)

    assert (out / "index.md").is_file()
    assert (out / "concepts" / "demo" / "alpha.md").is_file()
    assert (out / "people" / "ada-lovelace.md").is_file()
    assert (out / "projects" / "demo.md").is_file()
    assert (out / "graph.json").is_file()


def test_person_page_lists_their_pages(tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    write_wiki({"demo": [_page()]}, {"demo": _facts(tmp_path)}, out)

    text = (out / "people" / "ada-lovelace.md").read_text()
    assert "# Ada Lovelace" in text
    assert "[[alpha|Alpha]]" in text


def test_project_page_lists_pages_and_contributors(tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    write_wiki({"demo": [_page(authors=["Ada Lovelace", "Bob"])]}, {"demo": _facts(tmp_path)}, out)

    text = (out / "projects" / "demo.md").read_text()
    assert "Trunk branch: `main`" in text
    assert "[[alpha|Alpha]]" in text
    assert "[[ada-lovelace|Ada Lovelace]]" in text
    assert "[[bob|Bob]]" in text


def test_pages_are_autolinked_to_each_other(tmp_path: Path) -> None:
    pages = [_page("alpha", body="This builds on beta to do its work."), _page("beta")]
    out = tmp_path / "wiki"
    write_wiki({"demo": pages}, {"demo": _facts(tmp_path)}, out)

    text = (out / "concepts" / "demo" / "alpha.md").read_text()
    assert "[[beta|beta]]" in text


def test_graph_has_typed_nodes_and_edges() -> None:
    graph = build_graph({"demo": [_page()]})

    kinds = {node["type"] for node in graph["nodes"]}
    assert kinds == {"Project", "Concept", "Person"}

    edges = {(e["source"], e["target"], e["kind"]) for e in graph["edges"]}
    assert ("alpha", "demo", "PART_OF") in edges
    assert ("ada-lovelace", "alpha", "AUTHORED") in edges
    assert ("ada-lovelace", "demo", "CONTRIBUTED_TO") in edges


def test_graph_json_is_valid(tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    write_wiki({"demo": [_page()]}, {"demo": _facts(tmp_path)}, out)
    graph = json.loads((out / "graph.json").read_text())
    assert graph["nodes"] and graph["edges"]


def test_pages_are_linked_by_alias(tmp_path: Path) -> None:
    beta = _page("beta")
    beta.spec.aliases = ["the store"]
    pages = [_page("alpha", body="Results go to the store."), beta]
    out = tmp_path / "wiki"
    write_wiki({"demo": pages}, {"demo": _facts(tmp_path)}, out)
    assert "[[beta|the store]]" in (out / "concepts" / "demo" / "alpha.md").read_text()
    assert '- "the store"' in (out / "concepts" / "demo" / "beta.md").read_text()


def test_related_section_and_graph_come_from_git_and_imports(tmp_path: Path) -> None:
    (tmp_path / "alpha.py").write_text("import beta\n")
    (tmp_path / "beta.py").write_text("X = 1\n")
    facts = RepoFacts(
        name="demo",
        path=tmp_path,
        trunk="main",
        commit_files=[["alpha.py", "beta.py"], ["alpha.py", "beta.py"]],
    )
    out = tmp_path / "wiki"
    write_wiki({"demo": [_page("alpha"), _page("beta")]}, {"demo": facts}, out)

    alpha = (out / "concepts" / "demo" / "alpha.md").read_text()
    assert "## Related" in alpha
    # one line per related page, with every reason on it
    assert "- [[beta|Beta]]: imports it; changed together in 2 commits" in alpha
    assert alpha.count("[[beta|") == 1

    graph = json.loads((out / "graph.json").read_text())
    kinds = {(e["source"], e["target"], e["kind"]) for e in graph["edges"]}
    assert ("alpha", "beta", "IMPORTS") in kinds
    assert ("alpha", "beta", "CHANGES_WITH") in kinds


def test_manifest_records_where_each_repo_lives(tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    write_wiki({"demo": [_page()]}, {"demo": _facts(tmp_path)}, out)
    manifest = json.loads((out / "quire.json").read_text())
    assert manifest["repos"]["demo"] == str(tmp_path.resolve())


def test_a_rebuild_removes_its_own_stale_pages_and_nothing_else(tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    write_wiki({"demo": [_page("alpha"), _page("beta")]}, {"demo": _facts(tmp_path)}, out)
    # a note the user wrote in the same folder, for example in Obsidian
    (out / "concepts" / "demo" / "my-notes.md").write_text("mine")
    (out / "ideas.md").write_text("mine too")

    write_wiki({"demo": [_page("alpha")]}, {"demo": _facts(tmp_path)}, out)

    assert (out / "concepts" / "demo" / "alpha.md").is_file()
    assert not (out / "concepts" / "demo" / "beta.md").exists()
    assert (out / "concepts" / "demo" / "my-notes.md").read_text() == "mine"
    assert (out / "ideas.md").read_text() == "mine too"


def test_mentions_stay_inside_their_own_project(tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    here = _page("alpha", body="This uses the beta module.")
    other = _page("beta")
    write_wiki(
        {"one": [here], "two": [other]},
        {"one": _facts(tmp_path), "two": _facts(tmp_path)},
        out,
    )
    # "beta" names a page of another project: coincidence, not a link
    assert "[[" not in (out / "concepts" / "one" / "alpha.md").read_text().split("## Related")[0]


def test_a_slug_used_by_two_projects_is_made_unique(tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    write_wiki(
        {"one": [_page("cli")], "two": [_page("cli")]},
        {"one": _facts(tmp_path), "two": _facts(tmp_path)},
        out,
    )
    assert (out / "concepts" / "one" / "cli.md").is_file()
    assert (out / "concepts" / "two" / "cli-two.md").is_file()


def test_stored_suggestions_survive_a_rebuild_and_old_links_do_not(tmp_path: Path) -> None:
    from quire.assemble import load_repo_pages
    from quire.link import Suggestion

    out = tmp_path / "wiki"
    alpha = _page("alpha", body="It shrinks old tool outputs, kept in [[ghost|a ghost]].")
    alpha.suggested = [Suggestion(slug="beta", phrase="old tool outputs")]
    beta = _page("beta")
    beta.spec.summary = "Compresses tool outputs."
    write_wiki({"demo": [alpha, beta]}, {"demo": _facts(tmp_path)}, out)

    reused = load_repo_pages(out, "demo", {"Ada Lovelace": {"alpha.py", "beta.py"}})
    assert reused is not None
    page = next(p for p in reused if p.spec.slug == "alpha")
    assert "[[" not in page.body  # prose only; links are rebuilt
    assert [(s.slug, s.phrase) for s in page.suggested] == [("beta", "old tool outputs")]

    write_wiki({"demo": reused}, {"demo": _facts(tmp_path)}, out)
    text = (out / "concepts" / "demo" / "alpha.md").read_text()
    assert "[[beta|old tool outputs]]" in text
    assert "[[ghost" not in text
