from quire.model import FakeClient
from quire.orient import FileSummary, Orientation
from quire.outline import propose_outline


def _orientation() -> Orientation:
    return Orientation(
        repo="demo",
        files=[FileSummary(path="chunker/pdf.py", docstring="PDF page chunker.")],
        commit_subjects=["feat: add pdf page chunker"],
    )


def test_outline_parses_pages() -> None:
    raw = (
        '{"pages": [{"title": "Chunking", "slug": "chunking",'
        ' "summary": "How documents are split.", "sources": ["chunker/pdf.py"]}]}'
    )
    outline = propose_outline(_orientation(), FakeClient([raw]))
    # one file, fully covered by the first pass, so no coverage call is made
    assert outline.pages[0].slug == "chunking"
    assert outline.pages[0].sources == ["chunker/pdf.py"]


def test_outline_drops_pages_citing_unknown_files() -> None:
    raw = (
        '{"pages": [{"title": "Ghost", "slug": "ghost",'
        ' "summary": "Not real.", "sources": ["does/not/exist.py"]}]}'
    )
    empty = '{"pages": []}'
    assert propose_outline(_orientation(), FakeClient([raw, empty])).pages == []


def test_outline_drops_pages_without_sources() -> None:
    raw = '{"pages": [{"title": "Vague", "slug": "vague", "summary": "No files.", "sources": []}]}'
    empty = '{"pages": []}'
    assert propose_outline(_orientation(), FakeClient([raw, empty])).pages == []


def test_outline_repairs_mistyped_directory() -> None:
    raw = (
        '{"pages": [{"title": "Chunking", "slug": "chunking", "summary": "s",'
        ' "sources": ["wrong/dir/pdf.py"]}]}'
    )
    outline = propose_outline(_orientation(), FakeClient([raw]))
    assert outline.pages[0].sources == ["chunker/pdf.py"]


def test_outline_runs_a_coverage_pass_for_missed_files() -> None:
    orientation = Orientation(
        repo="demo",
        files=[
            FileSummary(path="chunker/pdf.py", docstring="PDF page chunker."),
            FileSummary(path="agents/agent.py", docstring="The agent."),
        ],
    )
    first = (
        '{"pages": [{"title": "Chunking", "slug": "chunking", "summary": "s",'
        ' "sources": ["chunker/pdf.py"]}]}'
    )
    second = (
        '{"pages": [{"title": "Agent", "slug": "agent", "summary": "s",'
        ' "sources": ["agents/agent.py"]}]}'
    )
    outline = propose_outline(orientation, FakeClient([first, second]))
    assert [p.slug for p in outline.pages] == ["chunking", "agent"]


def test_coverage_pass_does_not_duplicate_slugs() -> None:
    orientation = Orientation(
        repo="demo",
        files=[
            FileSummary(path="chunker/pdf.py", docstring="PDF page chunker."),
            FileSummary(path="agents/agent.py", docstring="The agent."),
        ],
    )
    first = (
        '{"pages": [{"title": "Chunking", "slug": "chunking", "summary": "s",'
        ' "sources": ["chunker/pdf.py"]}]}'
    )
    second = (
        '{"pages": [{"title": "Chunking again", "slug": "chunking", "summary": "s",'
        ' "sources": ["agents/agent.py"]}]}'
    )
    outline = propose_outline(orientation, FakeClient([first, second]))
    assert [p.slug for p in outline.pages] == ["chunking"]


def test_oversized_pages_are_split() -> None:
    files = [f"mod/f{i}.py" for i in range(9)]
    orientation = Orientation(
        repo="demo", files=[FileSummary(path=f, docstring="x") for f in files]
    )
    first = (
        '{"pages": [{"title": "Everything", "slug": "everything", "summary": "s",'
        f' "sources": {files!r}'.replace("'", '"') + "}]}"
    )
    split = (
        '{"pages": ['
        '{"title": "A", "slug": "a", "summary": "s", "sources": '
        + str(files[:5]).replace("'", '"')
        + "},"
        '{"title": "B", "slug": "b", "summary": "s", "sources": '
        + str(files[5:]).replace("'", '"')
        + "}]}"
    )
    outline = propose_outline(orientation, FakeClient([first, split]))
    assert [p.slug for p in outline.pages] == ["a", "b"]
    assert all(len(p.sources) <= 7 for p in outline.pages)


def test_split_is_rejected_when_it_loses_files() -> None:
    files = [f"mod/f{i}.py" for i in range(9)]
    orientation = Orientation(
        repo="demo", files=[FileSummary(path=f, docstring="x") for f in files]
    )
    first = (
        '{"pages": [{"title": "Everything", "slug": "everything", "summary": "s",'
        f' "sources": {files!r}'.replace("'", '"') + "}]}"
    )
    lossy = (
        '{"pages": [{"title": "A", "slug": "a", "summary": "s", "sources": '
        + str(files[:3]).replace("'", '"')
        + "}]}"
    )
    outline = propose_outline(orientation, FakeClient([first, lossy]))
    assert [p.slug for p in outline.pages] == ["everything"]
