import json
from pathlib import Path

from quire.viewer import collect, render, write_viewer


def _page(wiki: Path, repo: str, slug: str, authors: list[str], body: str) -> None:
    folder = wiki / "concepts" / repo
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slug}.md").write_text(
        f"---\ntitle: {slug.title()}\nrepo: {repo}\nsummary: About {slug}.\nsources:\n"
        f"  - src/{slug}.py\naliases:\n  - \"the {slug}: alias\"\nauthors:\n"
        + "".join(f"  - {a}\n" for a in authors)
        + f"---\n\n# {slug.title()}\n\n{body}\n"
    )


def _wiki(tmp_path: Path) -> Path:
    wiki = tmp_path / "wiki"
    related = "Uses [[beta|the beta]].\n\n## Related\n\n- [[gamma]]"
    _page(wiki, "demo", "alpha", ["Ada Lovelace"], related)
    _page(wiki, "demo", "beta", ["Ada Lovelace", "Bob"], "Plain.")
    _page(wiki, "other", "beta", ["Bob"], "Same slug, other repo.")
    _page(wiki, "demo", "gamma", ["Bob"], "Plain.")
    (wiki / "graph.json").write_text(
        json.dumps(
            {"nodes": [], "edges": [
                {"source": "alpha", "target": "gamma", "kind": "IMPORTS"},
                {"source": "alpha", "target": "beta", "kind": "CHANGES_WITH", "weight": 3},
                {"source": "alpha", "target": "beta", "kind": "AUTHORED"},
            ]}
        )
    )
    return wiki


def test_collect_reads_nodes_details_and_edges(tmp_path: Path) -> None:
    data = collect(_wiki(tmp_path))
    nodes = {n["id"]: n for n in data["nodes"]}
    alpha = nodes["c:demo/alpha"]
    assert alpha["summary"] == "About alpha."
    assert alpha["aliases"] == ["the alpha: alias"]
    assert {"p:ada-lovelace", "p:bob", "r:demo", "r:other"} <= set(nodes)

    edges = {(e["source"], e["target"], e["kind"]) for e in data["edges"]}
    # a mention in the prose, resolved to the beta of the same repository
    assert ("c:demo/alpha", "c:demo/beta", "MENTIONS") in edges
    # links in the Related section are relations, not mentions
    assert ("c:demo/alpha", "c:demo/gamma", "MENTIONS") not in edges
    assert ("c:demo/alpha", "c:demo/gamma", "IMPORTS") in edges
    assert ("p:ada-lovelace", "c:demo/alpha", "AUTHORED") in edges
    weights = {(e["source"], e["kind"]): e["weight"] for e in data["edges"]}
    assert weights[("c:demo/alpha", "CHANGES_WITH")] == 3


def test_stats_count_single_owner_concepts(tmp_path: Path) -> None:
    stats = collect(_wiki(tmp_path))["stats"]
    assert stats["concepts"] == 4
    assert stats["projects"] == 2
    # alpha (Ada), other/beta (Bob) and gamma (Bob) each have one author
    assert stats["single_owner"] == 3


def test_render_cannot_be_broken_by_page_text() -> None:
    data = {"nodes": [{"id": "x", "summary": "</script><script>alert(1)</script>"}]}
    page = render(data, "a <b> title")
    assert "</script><script>alert" not in page
    assert "<title>a &lt;b&gt; title</title>" in page


def test_write_viewer_works_without_graph_json(tmp_path: Path) -> None:
    wiki = _wiki(tmp_path)
    (wiki / "graph.json").unlink()
    page = write_viewer(wiki)
    assert page.name == "graph.html"
    assert '"c:demo/alpha"' in page.read_text()


def test_people_link_straight_to_their_projects(tmp_path: Path) -> None:
    data = collect(_wiki(tmp_path))
    weights = {
        (e["source"], e["target"]): e["weight"]
        for e in data["edges"]
        if e["kind"] == "CONTRIBUTED_TO"
    }
    # Bob worked on beta and gamma in demo, and on beta in other
    assert weights[("p:bob", "r:demo")] == 2
    assert weights[("p:bob", "r:other")] == 1
    assert weights[("p:ada-lovelace", "r:demo")] == 2
