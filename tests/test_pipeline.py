from pathlib import Path

from quire.model import FakeClient
from quire.pipeline import build


def _responses() -> list[str]:
    identities = '{"groups": [{"canonical": "Ada Lovelace", "variants": []}]}'
    outline = (
        '{"pages": [{"title": "Alpha", "slug": "alpha",'
        ' "summary": "The alpha module.", "sources": ["alpha.py"]}]}'
    )
    coverage = '{"pages": []}'
    body = "Alpha does things."
    return [identities, outline, coverage, body]


def test_build_produces_a_wiki(tiny_repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    build(tiny_repo.parent, out, FakeClient(_responses()))

    assert (out / "index.md").is_file()
    assert (out / "concepts" / "tiny" / "alpha.md").is_file()
    assert "Ada Lovelace" in (out / "projects" / "tiny.md").read_text()


def test_build_reports_progress(tiny_repo: Path, tmp_path: Path) -> None:
    lines: list[str] = []
    build(tiny_repo.parent, tmp_path / "wiki", FakeClient(_responses()), report=lines.append)

    assert any("found 1 repositories" in line for line in lines)
    assert any("wiki written to" in line for line in lines)


def test_build_says_so_when_there_are_no_repos(tmp_path: Path) -> None:
    lines: list[str] = []
    build(tmp_path, tmp_path / "wiki", FakeClient([]), report=lines.append)
    assert any("no git repositories" in line for line in lines)


def test_suggested_links_are_verified_before_use() -> None:
    from quire.link import Suggestions
    from quire.outline import PageSpec
    from quire.pipeline import suggest_links
    from quire.write_pages import Page

    def page(slug: str, body: str, summary: str) -> Page:
        return Page(spec=PageSpec(title=slug, slug=slug, summary=summary, sources=[]), body=body)

    pages = [
        page("alpha", "It shrinks old tool outputs.", "The agent loop."),
        page("beta", "Nothing here.", "Compresses tool outputs."),
    ]
    client = FakeClient(
        [
            '{"links": [{"slug": "beta", "phrase": "old tool outputs"}]}',
            '{"links": [{"slug": "alpha", "phrase": "invented words"}]}',
        ]
    )
    assert suggest_links(pages, client) == 1
    # verified and stored; the prose itself is linked when the wiki is written
    assert [(link.slug, link.phrase) for link in pages[0].suggested] == [
        ("beta", "old tool outputs")
    ]
    assert pages[1].suggested == []
    assert Suggestions().links == []


def test_build_inside_a_repository_says_how_to_fix_it(tiny_repo: Path, tmp_path: Path) -> None:
    lines: list[str] = []
    build(tiny_repo, tmp_path / "wiki", FakeClient([]), report=lines.append)
    assert any("run it from the parent" in line for line in lines)


def test_a_wiki_is_never_replaced_by_the_build_of_another_folder(
    tiny_repo: Path, tmp_path: Path
) -> None:
    out = tmp_path / "wiki"
    build(tiny_repo.parent, out, FakeClient(_responses()))
    first = (out / "concepts" / "tiny" / "alpha.md").read_text()

    other = tmp_path / "other_repos"
    other.mkdir()
    lines: list[str] = []
    # no responses queued: the check must happen before any model call
    build(other, out, FakeClient([]), report=lines.append)

    assert any("already holds the wiki of" in line for line in lines)
    assert (out / "concepts" / "tiny" / "alpha.md").read_text() == first


def test_rebuilding_the_same_folder_is_allowed(tiny_repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    build(tiny_repo.parent, out, FakeClient(_responses()))
    lines: list[str] = []
    build(tiny_repo.parent, out, FakeClient(_responses()), report=lines.append)
    assert any("wiki written to" in line for line in lines)


def _commit(repo: Path, name: str, text: str) -> None:
    import subprocess

    (repo / name).write_text(text)
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-qm", f"add {name}"], cwd=repo, check=True, capture_output=True
    )


def _second_repo(parent: Path) -> Path:
    import subprocess

    repo = parent / "second"
    repo.mkdir()
    for args in (["init", "-q", "-b", "main"], ["config", "user.email", "b@x.org"],
                 ["config", "user.name", "Bob Builder"]):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    _commit(repo, "gamma.py", '"""Gamma."""\n')
    return repo


def _second_responses() -> list[str]:
    outline = (
        '{"pages": [{"title": "Gamma", "slug": "gamma",'
        ' "summary": "The gamma module.", "sources": ["gamma.py"]}]}'
    )
    # one file, so no coverage pass: outline, then the page
    return [outline, "Gamma does things."]


def test_an_unchanged_repository_is_not_sent_to_the_model_again(
    tiny_repo: Path, tmp_path: Path
) -> None:
    out = tmp_path / "wiki"
    build(tiny_repo.parent, out, FakeClient(_responses()))
    before = (out / "concepts" / "tiny" / "alpha.md").read_text()

    lines: list[str] = []
    client = FakeClient([])  # any model call would fail: nothing is queued
    build(tiny_repo.parent, out, client, report=lines.append)

    assert client.prompts == []
    assert any("unchanged since the last build, 1 pages kept" in line for line in lines)
    assert (out / "concepts" / "tiny" / "alpha.md").read_text() == before


def test_a_new_repository_is_added_and_the_rest_kept(tiny_repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    build(tiny_repo.parent, out, FakeClient(_responses()))
    _second_repo(tiny_repo.parent)

    # one identity call for the new committer, then the new repo's outline and page
    identities = (
        '{"groups": [{"canonical": "Ada Lovelace", "variants": []},'
        ' {"canonical": "Bob Builder", "variants": []}]}'
    )
    lines: list[str] = []
    client = FakeClient([identities, *_second_responses()])
    build(tiny_repo.parent, out, client, report=lines.append)

    assert any("tiny: unchanged" in line for line in lines)
    assert any("second: new" in line for line in lines)
    assert (out / "concepts" / "second" / "gamma.md").is_file()
    assert (out / "concepts" / "tiny" / "alpha.md").is_file()
    assert "[[second]]" in (out / "index.md").read_text()


def test_a_new_commit_rebuilds_only_that_repository(tiny_repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    second = _second_repo(tiny_repo.parent)
    identities = (
        '{"groups": [{"canonical": "Ada Lovelace", "variants": []},'
        ' {"canonical": "Bob Builder", "variants": []}]}'
    )
    outline = (
        '{"pages": [{"title": "Alpha", "slug": "alpha",'
        ' "summary": "The alpha module.", "sources": ["alpha.py"]}]}'
    )
    # repositories are built in name order: second, then tiny
    build(tiny_repo.parent, out, FakeClient(
        [identities, *_second_responses(), outline, '{"pages": []}', "Alpha does things."]
    ))

    _commit(second, "gamma.py", '"""Gamma, improved."""\n')
    lines: list[str] = []
    build(tiny_repo.parent, out, FakeClient(_second_responses()), report=lines.append)

    assert any("tiny: unchanged" in line for line in lines)
    assert any("second: changed" in line for line in lines)


def test_a_removed_repository_leaves_the_wiki(tiny_repo: Path, tmp_path: Path) -> None:
    import shutil

    out = tmp_path / "wiki"
    second = _second_repo(tiny_repo.parent)
    identities = (
        '{"groups": [{"canonical": "Ada Lovelace", "variants": []},'
        ' {"canonical": "Bob Builder", "variants": []}]}'
    )
    outline = (
        '{"pages": [{"title": "Alpha", "slug": "alpha",'
        ' "summary": "The alpha module.", "sources": ["alpha.py"]}]}'
    )
    # repositories are built in name order: second, then tiny
    build(tiny_repo.parent, out, FakeClient(
        [identities, *_second_responses(), outline, '{"pages": []}', "Alpha does things."]
    ))
    shutil.rmtree(second)

    lines: list[str] = []
    build(tiny_repo.parent, out, FakeClient([]), report=lines.append)

    assert any("removed from the wiki: second" in line for line in lines)
    assert not (out / "concepts" / "second" / "gamma.md").exists()
    assert (out / "concepts" / "tiny" / "alpha.md").is_file()


def test_full_rebuilds_even_unchanged_repositories(tiny_repo: Path, tmp_path: Path) -> None:
    out = tmp_path / "wiki"
    build(tiny_repo.parent, out, FakeClient(_responses()))
    client = FakeClient(_responses())
    build(tiny_repo.parent, out, client, full=True)
    assert client.prompts  # the model was asked again
