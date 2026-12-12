"""Ask the model which wiki pages a repository deserves.

The model sees only the orientation summary, never the full source. It
answers with pages and the files behind each one, and that file mapping is
what later joins pages to the people who wrote them.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from quire import ModelClient, Orientation
from quire.prompts.outline import COVERAGE, OUTLINE, SPLIT

MAX_SOURCES = 7





class PageSpec(BaseModel):
    """One proposed wiki page and the files it is written from."""

    title: str
    slug: str
    summary: str
    sources: list[str] = Field(default_factory=list)
    # other short names people use for the idea; autolinking matches these too
    aliases: list[str] = Field(default_factory=list)


class RepoOutline(BaseModel):
    pages: list[PageSpec] = Field(default_factory=list)


def _repair_sources(sources: list[str], known: set[str]) -> list[str] | None:
    """Fix near miss paths, or return None if a source cannot be resolved.

    Models mistype directories: ``billing_srvce`` for ``billing_service``. When a bad
    path's file name matches exactly one real file, that is the intended file.
    """
    by_name: dict[str, list[str]] = {}
    for path in known:
        by_name.setdefault(path.rsplit("/", 1)[-1], []).append(path)

    repaired: list[str] = []
    for source in sources:
        if source in known:
            repaired.append(source)
            continue
        candidates = by_name.get(source.rsplit("/", 1)[-1], [])
        if len(candidates) != 1:
            return None
        repaired.append(candidates[0])
    return repaired


MAX_ALIASES = 3
MAX_ALIAS_CHARS = 40


def _clean_aliases(page: PageSpec) -> list[str]:
    """Keep a few short, distinct aliases that differ from the title.

    An alias becomes a pattern matched against every other page, so a long or
    generic one ("the code") would link half the wiki to this page.
    """
    seen = {page.title.lower()}
    kept: list[str] = []
    for alias in page.aliases:
        cleaned = " ".join(alias.split())
        if len(cleaned) < 3 or len(cleaned) > MAX_ALIAS_CHARS or cleaned.lower() in seen:
            continue
        seen.add(cleaned.lower())
        kept.append(cleaned)
    return kept[:MAX_ALIASES]


def _validate(pages: list[PageSpec], known: set[str]) -> list[PageSpec]:
    kept: list[PageSpec] = []
    for page in pages:
        if not page.sources:
            continue
        repaired = _repair_sources(page.sources, known)
        if repaired is None:
            continue
        kept.append(
            page.model_copy(update={"sources": repaired, "aliases": _clean_aliases(page)})
        )
    return kept


def uncovered(pages: list[PageSpec], known: set[str]) -> list[str]:
    """Files that no page claims as a source."""
    covered = {source for page in pages for source in page.sources}
    return sorted(known - covered)


def _split_oversized(
    pages: list[PageSpec], known: set[str], client: ModelClient, limit: int = MAX_SOURCES
) -> list[PageSpec]:
    """Break up pages that cover too much.

    A page holding a whole package produces a shallow summary, cannot be read
    into an 8k context when it is written, and makes its author edges
    meaningless: "Sam wrote agent-architecture" says far less than "Sam
    wrote context-compression".
    """
    result: list[PageSpec] = []
    for page in pages:
        if len(page.sources) <= limit:
            result.append(page)
            continue

        listing = "\n".join(f"- {path}" for path in page.sources)
        answer = client.complete(
            SPLIT.format(
                title=page.title, summary=page.summary, files=listing, limit=limit
            ),
            schema=RepoOutline,
        )
        parts: list[PageSpec] = []
        if isinstance(answer, RepoOutline):
            parts = _validate(answer.pages, set(page.sources))

        covered = {source for part in parts for source in part.sources}
        if parts and covered == set(page.sources):
            result.extend(parts)
        else:
            result.append(page)
    return result


def propose_outline(orientation: Orientation, client: ModelClient) -> RepoOutline:
    """Propose pages, repair near miss paths, then cover whatever was missed.

    One pass over a long file listing reliably forgets files: on a real
    repository the first pass covered 66 of 78, omitting the main agent
    module. The uncovered set is computable, so a second, much smaller
    prompt asks about exactly those files.
    """
    known = {f.path for f in orientation.files}

    first = client.complete(
        OUTLINE.format(orientation=orientation.to_prompt()), schema=RepoOutline
    )
    if not isinstance(first, RepoOutline):  # pragma: no cover - defensive
        raise TypeError("expected a RepoOutline")
    pages = _validate(first.pages, known)

    missing = uncovered(pages, known)
    if missing:
        listing = "\n".join(f"- {path}" for path in missing)
        existing_pages = "\n".join(f"- {p.slug}: {p.summary}" for p in pages)
        second = client.complete(
            COVERAGE.format(
                repo=orientation.repo, pages=existing_pages, files=listing
            ),
            schema=RepoOutline,
        )
        if isinstance(second, RepoOutline):
            by_slug = {page.slug: page for page in pages}
            for page in _validate(second.pages, known):
                existing = by_slug.get(page.slug)
                if existing is None:
                    pages.append(page)
                    by_slug[page.slug] = page
                    continue
                merged = list(dict.fromkeys([*existing.sources, *page.sources]))
                by_slug[page.slug] = existing.model_copy(update={"sources": merged})
            pages = [by_slug[page.slug] for page in pages]

    pages = _split_oversized(pages, known, client)
    return RepoOutline(pages=pages)
