from pathlib import Path

from quire.model import FakeClient
from quire.outline import PageSpec
from quire.write_pages import authors_of, read_sources, render_markdown, write_page


def _spec() -> PageSpec:
    return PageSpec(title="Alpha", slug="alpha", summary="The alpha module.", sources=["alpha.py"])


def test_authors_come_from_git_not_the_model(tmp_path: Path) -> None:
    (tmp_path / "alpha.py").write_text('"""Alpha."""\n')
    page = write_page(
        _spec(),
        repo=tmp_path,
        client=FakeClient(["Alpha does things."]),
        files_by_author={"Ada Lovelace": {"alpha.py"}, "Bob": {"other.py"}},
    )
    assert page.authors == ["Ada Lovelace"]


def test_authors_of_matches_any_shared_file() -> None:
    by_author = {"Ada": {"a.py", "b.py"}, "Bob": {"c.py"}}
    assert authors_of(["b.py"], by_author) == ["Ada"]
    assert authors_of(["a.py", "c.py"], by_author) == ["Ada", "Bob"]


def test_read_sources_shares_the_budget_between_files(tmp_path: Path) -> None:
    (tmp_path / "big.py").write_text("x" * 5000)
    (tmp_path / "small.py").write_text("y" * 10)

    text, truncated = read_sources(tmp_path, ["big.py", "small.py"], budget=2000)

    assert truncated is True
    assert "yyyyyyyyyy" in text
    assert text.count("x") == 1000


def test_read_sources_ignores_missing_files(tmp_path: Path) -> None:
    (tmp_path / "alpha.py").write_text("real")
    text, truncated = read_sources(tmp_path, ["alpha.py", "ghost.py"])
    assert "real" in text
    assert "ghost.py" not in text
    assert truncated is False


def test_markdown_has_frontmatter_and_heading(tmp_path: Path) -> None:
    (tmp_path / "alpha.py").write_text('"""Alpha."""\n')
    page = write_page(_spec(), tmp_path, FakeClient(["Body text."]), {})

    md = render_markdown(page, repo="demo")

    assert md.startswith("---\n")
    assert "title: Alpha" in md
    assert "repo: demo" in md
    assert "  - alpha.py" in md
    assert "# Alpha" in md
    assert "Body text." in md
