"""Connect wiki pages to each other.

Two kinds of connection, kept apart on purpose:

- Mentions: a page's prose names another page, by its title or an alias.
  Found by matching text, deterministic, and turned into inline wikilinks.
- Relations: facts about the code that the prose may never state. A page's
  files import another page's files, or git shows both sets of files
  changing in the same commits. Read from the AST and from history, never
  guessed, and listed in a "Related" section with the evidence.

A model may also suggest mentions the matcher cannot see ("compressing old
tool outputs" for a page titled "Context compression"), but only through
``apply_suggestions``, which checks every suggestion against the page text.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from collections.abc import Callable, Iterable
from itertools import combinations
from pathlib import Path

from pydantic import BaseModel, Field

# a link is [[slug]] or [[slug|shown text]]; text inside one is never relinked
_WIKILINK = re.compile(r"\[\[[^\]]*\]\]")
_WORD = re.compile(r"[a-z0-9]+")

# longest first, so "ations" is tried before "s"
_SUFFIXES = (
    "ations", "ation", "ings", "ing", "ions", "ion", "ers", "er", "ors", "or",
    "ies", "es", "ed", "s",
)
MIN_STEM = 4
_ENDINGS = "(?:" + "|".join([*_SUFFIXES, "e", "y"]) + ")?"

# a commit touching this many files is a rename, a formatter run or an initial
# import: every pair of files in it would look related, so it says nothing
MAX_COMMIT_FILES = 30
MIN_SHARED_COMMITS = 2
MAX_SUGGESTION_CHARS = 60
MAX_SUGGESTION_WORDS = 6
# a stem found in more than this share of page descriptions is too common to
# show that a phrase is about one page in particular
MAX_EVIDENCE_SHARE = 0.25
# words too common to count as evidence that a phrase is about a page
_STOPWORDS = {
    "the", "and", "for", "with", "from", "that", "this", "into", "used", "uses",
    "data", "code", "file", "files", "each", "other", "based", "module", "system",
}


def stem(word: str) -> str:
    """Cut a common English suffix so "compression" and "compressor" meet.

    Crude on purpose: it only has to make two forms of one word agree. A stem
    shorter than four letters is kept whole, because "ing" stripped from
    "ring" would match every word starting with "r".
    """
    lowered = word.lower()
    for suffix in _SUFFIXES:
        if lowered.endswith(suffix) and len(lowered) - len(suffix) >= MIN_STEM:
            return lowered[: -len(suffix)]
    # "shared" loses "ed" and becomes "shar", so "share" must lose its "e"
    # too, or the two forms never meet
    if lowered.endswith("e") and len(lowered) - 1 >= MIN_STEM:
        return lowered[:-1]
    return lowered


def phrase_pattern(phrase: str) -> re.Pattern[str] | None:
    """A regex matching the phrase in any of its word forms.

    "Context compression" matches "context compressor" and "Context-Compression",
    because each word becomes its stem followed by any word characters.
    """
    words = _WORD.findall(phrase.lower())
    if not words:
        return None
    # only real word endings may follow a stem. Any letters at all ("main\w*")
    # let the alias "main" match "maintaining" and "app" match "appropriate",
    # which turned one page into a hub linked from every project
    body = r"[\s\-_]+".join(rf"{re.escape(stem(word))}{_ENDINGS}" for word in words)
    return re.compile(rf"(?<![\w\[|]){body}(?![\w\]])", re.IGNORECASE)


def _replace_first_outside_links(
    body: str, pattern: re.Pattern[str], replace: Callable[[re.Match[str]], str]
) -> tuple[str, bool]:
    """Replace the first match that is not already inside a wikilink."""
    cursor = 0
    for link in [*_WIKILINK.finditer(body), None]:
        end = link.start() if link else len(body)
        match = pattern.search(body, cursor, end)
        if match:
            return body[: match.start()] + replace(match) + body[match.end() :], True
        if link is None:
            break
        cursor = link.end()
    return body, False


def autolink(body: str, phrases: dict[str, str], self_slug: str) -> str:
    """Wrap the first mention of each other page in a wikilink.

    ``phrases`` maps a title or alias to its slug. Longest phrases go first, so
    "chunking strategies" is not eaten by "chunking". A page is linked once,
    because a page peppered with the same link reads badly in Obsidian.
    """
    linked = body
    done: set[str] = {self_slug}
    for phrase, slug in sorted(phrases.items(), key=lambda item: -len(item[0])):
        if slug in done or f"[[{slug}" in linked:
            continue
        pattern = phrase_pattern(phrase)
        if pattern is None:
            continue

        # keep the words as written, so "Agent Tools" does not become "agent tools".
        # target is bound now, not when the replacement runs: a bare closure
        # would read the loop variable later, the classic late binding bug
        def replace(match: re.Match[str], target: str = slug) -> str:
            return f"[[{target}|{match.group(0)}]]"

        linked, changed = _replace_first_outside_links(linked, pattern, replace)
        if changed:
            done.add(slug)
    return linked


class Suggestion(BaseModel):
    slug: str
    phrase: str


class Suggestions(BaseModel):
    """Short strings only: prose inside constrained JSON can run away (see ask.Step)."""

    links: list[Suggestion] = Field(default_factory=list)


# code abbreviates what questions spell out: "context size" never matched
# num_ctx until both sides were mapped to one form
_ABBREVIATIONS = {
    "ctx": "context", "num": "number", "max": "maximum", "min": "minimum",
    "cfg": "configuration", "config": "configuration", "param": "parameter",
    "params": "parameter", "msg": "message", "dir": "directory", "repo": "repository",
    "repos": "repository", "db": "database", "dims": "dimension", "len": "length",
}


def content_stems(text: str) -> set[str]:
    """Stems of the words that carry meaning, for comparing two short texts."""
    words = (_ABBREVIATIONS.get(w, w) for w in _WORD.findall(text.lower()))
    return {stem(w) for w in words if len(w) > 2 and w not in _STOPWORDS}


def common_stems(descriptions: dict[str, str]) -> set[str]:
    """Stems that appear in too many page descriptions to identify any one page.

    Measured on quire's own wiki: "wiki" was in 7 of 12 descriptions, and it
    let "suggesting links between wiki pages" through as a link to the wiki
    navigation page. The same idea as inverse document frequency, as a cut-off.
    """
    if len(descriptions) < 4:
        return set()
    counts = Counter(stem for text in descriptions.values() for stem in content_stems(text))
    limit = len(descriptions) * MAX_EVIDENCE_SHARE
    return {stem for stem, count in counts.items() if count > limit}


def apply_suggestions(
    body: str, suggestions: Suggestions, known: dict[str, str], self_slug: str
) -> tuple[str, list[Suggestion]]:
    """Link the phrases a model proposed, keeping only the ones that check out.

    ``known`` maps each slug to what describes its page: title, aliases and
    summary. A suggestion survives when its page exists, is not this page,
    is not linked yet, its phrase is short and occurs word for word in the
    text, and the phrase shares a meaningful word with the page it points to.

    Stems shared by many pages do not count (see common_stems).

    The overlap check exists because of a real miss: "forming the basis for
    vector-based search" was linked to the wiki navigation page. The phrase
    was in the text, so existence alone proved nothing about the target.
    Returns the new body and the slugs that were linked.
    """
    linked = body
    accepted: list[Suggestion] = []
    common = common_stems(known)
    for suggestion in suggestions.links:
        slug, phrase = suggestion.slug, suggestion.phrase.strip()
        if slug not in known or slug == self_slug or f"[[{slug}" in linked:
            continue
        if not phrase or len(phrase) > MAX_SUGGESTION_CHARS:
            continue
        if len(phrase.split()) > MAX_SUGGESTION_WORDS:
            continue
        if not (content_stems(phrase) & content_stems(known[slug])) - common:
            continue
        pattern = re.compile(rf"(?<![\w\[|]){re.escape(phrase)}(?![\w\]])", re.IGNORECASE)

        def replace(match: re.Match[str], target: str = slug) -> str:
            return f"[[{target}|{match.group(0)}]]"

        linked, changed = _replace_first_outside_links(linked, pattern, replace)
        if changed:
            accepted.append(Suggestion(slug=slug, phrase=phrase))
    return linked, accepted


def strip_links(body: str) -> str:
    """Prose with every wikilink turned back into its words.

    Links are recomputed on every build from the prose, the titles and the
    stored suggestions, so a fix to the linking rules reaches every page, not
    only the ones whose code changed.
    """
    return re.sub(
        r"\[\[([^\]|]+)(?:\|([^\]]*))?\]\]",
        lambda m: m.group(2) if m.group(2) is not None else m.group(1),
        body,
    )


class Relation(BaseModel):
    """A fact connecting two pages, with the evidence behind it."""

    source: str
    target: str
    kind: str  # IMPORTS or CHANGES_WITH
    weight: int = 1
    evidence: str = ""


def _module_names(path: str) -> list[str]:
    """Every dotted name a file can be imported by.

    ``src/quire/link.py`` is ``src.quire.link``, ``quire.link`` or ``link``
    depending on where the import root is, which the AST cannot tell us.
    A package's ``__init__.py`` is the package itself.
    """
    parts = path.removesuffix(".py").split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return [".".join(parts[i:]) for i in range(len(parts))]


def _imported_modules(source: str, path: str) -> set[str]:
    """Dotted names a file imports, with relative imports made absolute."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()

    package = path.removesuffix(".py").split("/")[:-1]
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - node.level + 1]
                module = ".".join([*base, *([node.module] if node.module else [])])
            else:
                module = node.module or ""
            if module:
                found.add(module)
                # "from quire import link" imports the module quire.link
                found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


def import_relations(repo: Path, sources_by_slug: dict[str, list[str]]) -> list[Relation]:
    """Page A relates to page B when a file of A imports a file of B."""
    owner: dict[str, str] = {}
    for slug, sources in sources_by_slug.items():
        for source in sources:
            if source.endswith(".py"):
                for name in _module_names(source):
                    owner.setdefault(name, slug)

    pairs: dict[tuple[str, str], set[str]] = {}
    for slug, sources in sources_by_slug.items():
        for source in sources:
            file = repo / source
            if not source.endswith(".py") or not file.is_file():
                continue
            text = file.read_text(encoding="utf-8", errors="ignore")
            for module in _imported_modules(text, source):
                target = owner.get(module)
                if target and target != slug:
                    pairs.setdefault((slug, target), set()).add(f"{source} imports {module}")

    return [
        Relation(
            source=a,
            target=b,
            kind="IMPORTS",
            weight=len(why),
            evidence="; ".join(sorted(why)[:2]),
        )
        for (a, b), why in sorted(pairs.items())
    ]


def cochange_relations(
    commit_files: Iterable[list[str]],
    sources_by_slug: dict[str, list[str]],
    min_shared: int = MIN_SHARED_COMMITS,
) -> list[Relation]:
    """Pages whose files keep changing in the same commits belong together.

    This is the relation only git can give, and one the prose never states:
    two modules nobody describes as related, yet every feature touches both.
    """
    owner: dict[str, set[str]] = {}
    for slug, sources in sources_by_slug.items():
        for source in sources:
            owner.setdefault(source, set()).add(slug)

    shared: dict[tuple[str, str], int] = {}
    for files in commit_files:
        if len(files) > MAX_COMMIT_FILES:
            continue
        slugs = sorted({slug for file in files for slug in owner.get(file, ())})
        for a, b in combinations(slugs, 2):
            shared[(a, b)] = shared.get((a, b), 0) + 1

    return [
        Relation(
            source=a,
            target=b,
            kind="CHANGES_WITH",
            weight=count,
            evidence=f"changed together in {count} commits",
        )
        for (a, b), count in sorted(shared.items())
        if count >= min_shared
    ]
