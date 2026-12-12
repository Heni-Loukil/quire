"""Write one wiki page per outlined page.

The model writes prose. It never decides who wrote the code: authorship is
joined from git, because a page's sources and a person's touched files are
both facts we already hold.
"""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel

from quire.link import Suggestion
from quire.model import CHARS_PER_TOKEN, ModelClient, prompt_budget
from quire.outline import PageSpec
from quire.prompts.pages import WRITE_PAGE

MAX_SOURCE_CHARS = 16_000



class Page(BaseModel):
    """A written page, with the people who touched its source files."""

    spec: PageSpec
    body: str
    authors: list[str] = []
    truncated: bool = False
    # links a model proposed and code verified, kept apart from the prose so
    # they can be applied again on every build
    suggested: list[Suggestion] = []


def read_sources(
    repo: Path, sources: list[str], budget: int = MAX_SOURCE_CHARS
) -> tuple[str, bool]:
    """Concatenate source files up to a character budget.

    The budget is shared evenly rather than spent first come first served, so
    a single long module cannot crowd out the other files on the page.
    Returns the text and whether anything was cut.
    """
    existing = [relative for relative in sources if (repo / relative).is_file()]
    if not existing:
        return "", False

    share = max(budget // len(existing), 500)
    chunks: list[str] = []
    truncated = False

    for relative in existing:
        text = (repo / relative).read_text(encoding="utf-8", errors="ignore")
        if len(text) > share:
            text = text[:share]
            truncated = True
        chunks.append(f"--- {relative} ---\n{text}")

    return "\n\n".join(chunks), truncated


def authors_of(sources: list[str], files_by_author: dict[str, set[str]]) -> list[str]:
    """Everyone who touched at least one of this page's source files."""
    wanted = set(sources)
    return sorted(name for name, files in files_by_author.items() if files & wanted)


def source_budget(client: ModelClient) -> int:
    """Characters of source a page may be written from, sized from the model.

    About 70% of the prompt budget, leaving room for the instructions. An
    8k-token model gets roughly the 16,000 characters quire always used; a
    model with a 1M-token window reads whole modules instead of excerpts.
    """
    chars = int(prompt_budget(client) * CHARS_PER_TOKEN * 0.7)
    return max(min(chars, 400_000), 4_000)


def write_page(
    spec: PageSpec,
    repo: Path,
    client: ModelClient,
    files_by_author: dict[str, set[str]],
) -> Page:
    sources, truncated = read_sources(repo, spec.sources, source_budget(client))
    body = client.complete(WRITE_PAGE.format(title=spec.title, sources=sources))
    if not isinstance(body, str):  # pragma: no cover - defensive
        raise TypeError("expected prose, not a model")

    return Page(
        spec=spec,
        body=body.strip(),
        authors=authors_of(spec.sources, files_by_author),
        truncated=truncated,
    )


def render_markdown(page: Page, repo: str) -> str:
    """Obsidian compatible markdown: YAML frontmatter, then the prose."""
    lines = [
        "---",
        f"title: {page.spec.title}",
        f"repo: {repo}",
        f"summary: {page.spec.summary}",
        "sources:",
        *[f"  - {source}" for source in page.spec.sources],
        "aliases:",
        # quoted, since an alias is model output and may hold a colon
        *[f"  - {json.dumps(alias)}" for alias in page.spec.aliases],
        "authors:",
        *[f"  - {author}" for author in page.authors],
        "---",
        "",
        f"# {page.spec.title}",
        "",
        page.body,
        "",
    ]
    return "\n".join(lines)
