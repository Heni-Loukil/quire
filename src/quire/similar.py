"""Find the same idea implemented in different projects.

"I have built something like this before, but where?" is the question this
answers. Two pages from different repositories are linked as similar when
their titles, aliases and summaries share distinctive words, and a model,
shown both, confirms they describe the same idea.

The pages stay separate: two implementations of one idea are related, not
identical. Merging them would mix their files, their authors and their
history, and a wrong merge is the hardest error to notice.

Candidates come from TF-IDF: a word shared by two pages counts for more the
rarer it is across the whole wiki, so "compression" links pages and "data"
does not. It is plain arithmetic, needs no embedding model, and its scores can
be explained. The model only judges the short list it produces.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from itertools import combinations

from pydantic import BaseModel, Field

from quire.link import Relation, content_stems
from quire.model import ModelClient
from quire.prompts.similar import SAME_IDEA
from quire.write_pages import Page

MIN_SCORE = 0.2
MAX_PER_PAGE = 3
MAX_PAIRS_PER_CALL = 30


class SameIdea(BaseModel):
    same: list[int] = Field(default_factory=list)


class Candidate(BaseModel):
    left: str  # "repo/slug"
    right: str
    score: float


def _description(page: Page) -> str:
    return " ".join([page.spec.title, *page.spec.aliases, page.spec.summary])


def _vectors(pages: dict[str, Page]) -> dict[str, dict[str, float]]:
    """A unit TF-IDF vector per page, over the stems of its description.

    Title and aliases are counted twice, since they name the idea; the summary
    describes it.
    """
    bags: dict[str, Counter[str]] = {}
    for key, page in pages.items():
        named = content_stems(" ".join([page.spec.title, *page.spec.aliases]))
        described = content_stems(page.spec.summary)
        bags[key] = Counter({stem: 2 for stem in named}) + Counter(described)

    frequency = Counter(stem for bag in bags.values() for stem in bag)
    total = len(bags)
    vectors: dict[str, dict[str, float]] = {}
    for key, bag in bags.items():
        weights = {
            stem: count * math.log((1 + total) / (1 + frequency[stem]))
            for stem, count in bag.items()
        }
        norm = math.sqrt(sum(w * w for w in weights.values())) or 1.0
        vectors[key] = {stem: w / norm for stem, w in weights.items() if w > 0}
    return vectors


def candidates(pages_by_repo: dict[str, list[Page]]) -> list[Candidate]:
    """Pairs of pages from different repositories that look alike, best first.

    Each page keeps at most its three best matches, so a generic page cannot
    collect a match in every project.
    """
    pages = {f"{repo}/{p.spec.slug}": p for repo, ps in pages_by_repo.items() for p in ps}
    vectors = _vectors(pages)
    scored: list[Candidate] = []
    for left, right in combinations(sorted(pages), 2):
        if left.split("/", 1)[0] == right.split("/", 1)[0]:
            continue
        a, b = vectors[left], vectors[right]
        score = sum(w * b.get(stem, 0.0) for stem, w in a.items())
        if score >= MIN_SCORE:
            scored.append(Candidate(left=left, right=right, score=round(score, 3)))

    scored.sort(key=lambda c: -c.score)
    kept: list[Candidate] = []
    per_page: Counter[str] = Counter()
    for candidate in scored:
        if per_page[candidate.left] < MAX_PER_PAGE and per_page[candidate.right] < MAX_PER_PAGE:
            kept.append(candidate)
            per_page[candidate.left] += 1
            per_page[candidate.right] += 1
    return kept


def _verdict_key(candidate: Candidate, pages: dict[str, Page]) -> str:
    """Names both pages and what they say, so an edited page is judged again."""
    text = "|".join(
        f"{key}:{_description(pages[key])}" for key in sorted([candidate.left, candidate.right])
    )
    return hashlib.sha256(text.encode()).hexdigest()[:20]


def find_similar(
    pages_by_repo: dict[str, list[Page]],
    client: ModelClient,
    verdicts: dict[str, bool] | None = None,
) -> tuple[list[Candidate], dict[str, bool]]:
    """Confirmed pairs, and every verdict so far for the next build to reuse.

    Pairs judged by an earlier build are not sent again; the rest go to the
    model in one call per thirty pairs. A failed reply confirms nothing.
    """
    pages = {f"{repo}/{p.spec.slug}": p for repo, ps in pages_by_repo.items() for p in ps}
    known = dict(verdicts or {})
    pairs = candidates(pages_by_repo)
    unknown = [c for c in pairs if _verdict_key(c, pages) not in known]

    for start in range(0, len(unknown), MAX_PAIRS_PER_CALL):
        batch = unknown[start : start + MAX_PAIRS_PER_CALL]
        listing = "\n\n".join(
            f"{i}. [{c.left.split('/')[0]}] {_description(pages[c.left])}\n"
            f"   [{c.right.split('/')[0]}] {_description(pages[c.right])}"
            for i, c in enumerate(batch, start=1)
        )
        try:
            answer = client.complete(SAME_IDEA.format(pairs=listing), schema=SameIdea)
        except (ValueError, RuntimeError):
            continue  # unjudged pairs are simply asked again next time
        chosen = set(answer.same) if isinstance(answer, SameIdea) else set()
        for i, candidate in enumerate(batch, start=1):
            known[_verdict_key(candidate, pages)] = i in chosen

    confirmed = [c for c in pairs if known.get(_verdict_key(c, pages))]
    return confirmed, known


def similar_relations(confirmed: list[Candidate]) -> list[Relation]:
    return [
        Relation(
            source=c.left.split("/", 1)[1],
            target=c.right.split("/", 1)[1],
            kind="SIMILAR",
            weight=max(1, round(c.score * 10)),
            evidence="the same idea in another project",
        )
        for c in confirmed
    ]
