from pathlib import Path

import pytest

from quire.ask import ask_source
from quire.chunking import Chunk
from quire.model import FakeClient
from quire.vector import FakeEmbedder, VectorIndex


def _chunks() -> list[Chunk]:
    return [
        Chunk(
            repo="demo",
            path="compressor.py",
            start_line=1,
            end_line=20,
            symbol="compress_old_tool_outputs",
            text="summarise previous tool outputs to free context window space",
        ),
        Chunk(
            repo="demo",
            path="chunker.py",
            start_line=1,
            end_line=30,
            symbol="split_pdf_pages",
            text="split a pdf into page level chunks before embedding",
        ),
        Chunk(
            repo="other",
            path="ingest.py",
            start_line=1,
            end_line=10,
            symbol="load",
            text="read delta tables from storage",
        ),
    ]


def test_build_stores_every_chunk(tmp_path: Path) -> None:
    index = VectorIndex(tmp_path / "db", FakeEmbedder())
    assert index.build(_chunks()) == 3


def test_search_returns_hits_with_payload(tmp_path: Path) -> None:
    index = VectorIndex(tmp_path / "db", FakeEmbedder())
    index.build(_chunks())

    hits = index.search("summarise previous tool outputs", top_k=2)

    assert hits
    assert hits[0].chunk.path == "compressor.py"
    assert hits[0].chunk.symbol == "compress_old_tool_outputs"


def test_search_can_filter_to_one_repo(tmp_path: Path) -> None:
    index = VectorIndex(tmp_path / "db", FakeEmbedder())
    index.build(_chunks())

    hits = index.search("read delta tables from storage", top_k=5, repo="other")

    assert hits
    assert {hit.chunk.repo for hit in hits} == {"other"}


def test_ask_source_answers_with_citations(tmp_path: Path) -> None:
    index = VectorIndex(tmp_path / "db", FakeEmbedder())
    index.build(_chunks())

    answer = ask_source(index, "how is context freed?", FakeClient(["It summarises tool outputs."]))

    assert answer.text == "It summarises tool outputs."
    assert any("compressor.py" in citation for citation in answer.pages_used)


def test_ask_source_says_so_when_nothing_is_retrieved(tmp_path: Path) -> None:
    index = VectorIndex(tmp_path / "db", FakeEmbedder())
    index.build([])

    answer = ask_source(index, "anything?", FakeClient(["unused"]))
    assert "nothing was retrieved" in answer.text


@pytest.mark.parametrize("query", ["split a pdf into pages", "page level chunks"])
def test_search_finds_the_chunker_for_chunking_questions(tmp_path: Path, query: str) -> None:
    index = VectorIndex(tmp_path / "db", FakeEmbedder())
    index.build(_chunks())

    assert index.search(query, top_k=1)[0].chunk.path == "chunker.py"


def test_repeated_citations_are_listed_once(tmp_path: Path) -> None:
    repeated = [
        Chunk(repo="demo", path="a.py", start_line=1, end_line=9, symbol="f", text="alpha text"),
        Chunk(repo="demo", path="a.py", start_line=1, end_line=9, symbol="f", text="alpha again"),
    ]
    index = VectorIndex(tmp_path / "db", FakeEmbedder())
    index.build(repeated)

    answer = ask_source(index, "alpha", FakeClient(["ok"]), top_k=2)
    assert answer.pages_used == ["a.py:1-9 (f)"]
