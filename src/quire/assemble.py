"""Write the wiki tree: concepts, people, projects, index and graph.

No model runs here. Every page and every edge follows from data already
gathered, which is why this stage is fast and fully testable.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from quire.git_scan import RepoFacts
from quire.link import (
    Relation,
    Suggestion,
    Suggestions,
    apply_suggestions,
    autolink,
    cochange_relations,
    import_relations,
    strip_links,
)
from quire.viewer import write_viewer
from quire.write_pages import Page, render_markdown


def slugify(name: str) -> str:
    """A filesystem and wikilink safe name."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"


def build_graph(
    pages_by_repo: dict[str, list[Page]],
    relations: list[Relation] | None = None,
    mentions: list[tuple[str, str]] | None = None,
) -> dict[str, list[dict[str, str | int]]]:
    """Nodes and edges for anything that reads graphs rather than markdown."""
    nodes: list[dict[str, str | int]] = []
    edges: list[dict[str, str | int]] = []
    people: set[str] = set()

    for repo, pages in pages_by_repo.items():
        nodes.append({"id": repo, "type": "Project", "label": repo})

        for page in pages:
            nodes.append(
                {"id": page.spec.slug, "type": "Concept", "label": page.spec.title, "repo": repo}
            )
            edges.append({"source": page.spec.slug, "target": repo, "kind": "PART_OF"})

            for author in page.authors:
                person = slugify(author)
                if person not in people:
                    people.add(person)
                    nodes.append({"id": person, "type": "Person", "label": author})
                edges.append({"source": person, "target": page.spec.slug, "kind": "AUTHORED"})
                edges.append({"source": person, "target": repo, "kind": "CONTRIBUTED_TO"})

    for source, target in mentions or []:
        edges.append({"source": source, "target": target, "kind": "MENTIONS"})

    for relation in relations or []:
        edges.append(
            {
                "source": relation.source,
                "target": relation.target,
                "kind": relation.kind,
                "weight": relation.weight,
            }
        )

    unique_edges = {(e["source"], e["target"], e["kind"]): e for e in edges}
    return {"nodes": nodes, "edges": list(unique_edges.values())}


_LINK_TARGET = re.compile(r"\[\[([a-z0-9-]+)")


def drop_dangling_links(body: str, known: set[str]) -> str:
    """Turn links to pages that no longer exist back into plain text.

    A reused page keeps the links it was written with; when a sync removes
    the page one of them points to, the words stay and the link goes.
    """

    def unlink(match: re.Match[str]) -> str:
        target, _, shown = match.group(1).partition("|")
        return match.group(0) if target in known else (shown or target)

    return re.sub(r"\[\[([^\]]+)\]\]", unlink, body)


def load_repo_pages(
    out: Path, repo: str, files_by_author: dict[str, set[str]]
) -> list[Page] | None:
    """The pages a previous build wrote for one repository, ready to reuse.

    Only files listed in the manifest are read: a note someone added by hand
    in the same folder is theirs, not a page to republish. The Related
    section is dropped, since it is recomputed; authors are joined from git
    again, because identities may have changed since. None means the pages
    cannot be trusted and the repository should be rebuilt.
    """
    from quire import frontmatter
    from quire.outline import PageSpec
    from quire.write_pages import authors_of

    manifest = read_manifest(out)
    listed = set(manifest.get("files", []))
    stored = manifest.get("suggested", {})
    pages: list[Page] = []
    for path in sorted((out / "concepts" / repo).glob("*.md")):
        if str(path.relative_to(out)) not in listed:
            continue
        fields, body = frontmatter.parse(path.read_text(encoding="utf-8"))
        title = frontmatter.text_field(fields, "title")
        if not title:
            return None
        body = body.split("\n## Related", 1)[0].strip()
        heading = f"# {title}"
        if body.startswith(heading):
            body = body[len(heading):].strip()
        sources = frontmatter.list_field(fields, "sources")
        spec = PageSpec(
            title=title,
            slug=path.stem,
            summary=frontmatter.text_field(fields, "summary"),
            sources=sources,
            aliases=frontmatter.list_field(fields, "aliases"),
        )
        pages.append(
            Page(
                spec=spec,
                body=strip_links(body),
                authors=authors_of(sources, files_by_author),
                suggested=[Suggestion(**item) for item in stored.get(f"{repo}/{path.stem}", [])],
            )
        )
    return pages or None


def mentioned_slugs(body: str) -> list[str]:
    """Pages linked from the prose, in order, without repeats."""
    return list(dict.fromkeys(match.group(1) for match in _LINK_TARGET.finditer(body)))


def link_phrases(pages: list[Page]) -> dict[str, str]:
    """Every title and alias of one repository's pages, mapped to its page.

    Per repository on purpose: a page describes its own project, so a phrase
    in it that happens to name another project's page is coincidence, not a
    link. When two pages claim the same phrase, neither keeps it: a phrase
    that could mean either page is better left unlinked than linked at random.
    """
    phrases: dict[str, str] = {}
    contested: set[str] = set()
    if pages:
        for page in pages:
            for phrase in [page.spec.title, *page.spec.aliases]:
                key = phrase.lower()
                if key in phrases and phrases[key] != page.spec.slug:
                    contested.add(key)
                phrases.setdefault(key, page.spec.slug)
    return {phrase: slug for phrase, slug in phrases.items() if phrase not in contested}


def unique_slugs(pages_by_repo: dict[str, list[Page]]) -> None:
    """Give every page a slug no other repository uses.

    Two repositories can both have a page named ``cli``; wikilinks, Obsidian
    and graph.json all identify a page by its slug, so a collision would join
    two unrelated pages. The first repository, in name order, keeps the slug;
    later ones get the repository's name appended, which stays stable from
    one build to the next.
    """
    taken: set[str] = set()
    for repo in sorted(pages_by_repo):
        for i, page in enumerate(pages_by_repo[repo]):
            slug = page.spec.slug
            if slug in taken:
                slug = f"{slug}-{slugify(repo)}"
                pages_by_repo[repo][i] = page.model_copy(
                    update={"spec": page.spec.model_copy(update={"slug": slug})}
                )
            taken.add(slug)


def find_relations(
    pages_by_repo: dict[str, list[Page]], facts_by_repo: dict[str, RepoFacts]
) -> list[Relation]:
    """Imports and co-changes between pages of the same repository."""
    relations: list[Relation] = []
    for repo, pages in pages_by_repo.items():
        sources = {page.spec.slug: page.spec.sources for page in pages}
        facts = facts_by_repo.get(repo)
        if facts is None:
            continue
        relations += import_relations(facts.path, sources)
        relations += cochange_relations(facts.commit_files, sources)
    return relations


def related_section(
    slug: str,
    relations: list[Relation],
    titles: dict[str, str],
    repo_of: dict[str, str] | None = None,
) -> str:
    """A "Related" list for one page, each line saying why, strongest first."""
    reasons: dict[str, list[str]] = {}
    strength: dict[str, int] = {}
    for relation in relations:
        if relation.source == slug:
            other = relation.target
            why = "imports it" if relation.kind == "IMPORTS" else relation.evidence
        elif relation.target == slug:
            other = relation.source
            why = "imported by it" if relation.kind == "IMPORTS" else relation.evidence
        else:
            continue
        if relation.kind == "SIMILAR":
            why = f"the same idea, in {(repo_of or {}).get(other, 'another project')}"
        if why not in reasons.setdefault(other, []):
            reasons[other].append(why)
        strength[other] = strength.get(other, 0) + relation.weight

    # one line per page, the most connected first, every reason on that line
    lines = [
        f"- [[{other}|{titles.get(other, other)}]]: {'; '.join(reasons[other])}"
        for other in sorted(reasons, key=lambda o: (-strength[o], o))
    ]
    return "## Related\n\n" + "\n".join(lines) if lines else ""


def _generated_files(out: Path) -> set[str]:
    """Files the previous build wrote, as recorded in its manifest."""
    manifest = out / MANIFEST
    if not manifest.is_file():
        return set()
    try:
        return set(json.loads(manifest.read_text(encoding="utf-8")).get("files", []))
    except json.JSONDecodeError:
        return set()


def _remove_stale(out: Path, before: set[str], now: set[str]) -> None:
    """Delete pages the last build wrote and this one did not.

    Only files listed in quire's own manifest are ever removed: the wiki folder
    may be an Obsidian vault holding notes a person wrote, and those are never
    quire's to delete.
    """
    root = out.resolve()
    for relative in sorted(before - now):
        target = (out / relative).resolve()
        if root in target.parents and target.suffix == ".md" and target.is_file():
            target.unlink()


def write_wiki(
    pages_by_repo: dict[str, list[Page]],
    facts_by_repo: dict[str, RepoFacts],
    out: Path,
    source: Path | None = None,
    state: dict[str, Any] | None = None,
    extra_relations: list[Relation] | None = None,
) -> None:
    previous = _generated_files(out)
    unique_slugs(pages_by_repo)
    relations = find_relations(pages_by_repo, facts_by_repo) + (extra_relations or [])
    repo_of = {page.spec.slug: repo for repo, pages in pages_by_repo.items() for page in pages}
    titles = {
        page.spec.slug: page.spec.title for pages in pages_by_repo.values() for page in pages
    }

    mentions: list[tuple[str, str]] = []
    for repo, pages in pages_by_repo.items():
        directory = out / "concepts" / repo
        directory.mkdir(parents=True, exist_ok=True)
        phrases = link_phrases(pages)
        known = {
            page.spec.slug: " ".join([page.spec.title, *page.spec.aliases, page.spec.summary])
            for page in pages
        }
        for page in pages:
            # links are rebuilt from the prose every time: stored suggestions
            # first (they were verified against this prose), then titles and
            # aliases of the same repository
            page.body = strip_links(page.body)
            if page.suggested:
                page.body, _ = apply_suggestions(
                    page.body, Suggestions(links=page.suggested), known, page.spec.slug
                )
            page.body = autolink(page.body, phrases, self_slug=page.spec.slug)
            # links written in the prose, before any Related section is added
            mentions += [
                (page.spec.slug, target)
                for target in mentioned_slugs(page.body)
                if target in titles and target != page.spec.slug
            ]
            related = related_section(page.spec.slug, relations, titles, repo_of)
            if related and "## Related" not in page.body:
                page.body = f"{page.body}\n\n{related}"
            (directory / f"{page.spec.slug}.md").write_text(render_markdown(page, repo))

    _write_people(pages_by_repo, out)
    _write_projects(pages_by_repo, facts_by_repo, out)
    _write_index(pages_by_repo, out)
    graph = build_graph(pages_by_repo, relations, mentions)
    (out / "graph.json").write_text(json.dumps(graph, indent=2))
    written = {
        str(path.relative_to(out))
        for folder in ("concepts", "people", "projects")
        for path in (out / folder).rglob("*.md")
        if _belongs_to(path, out, pages_by_repo)
    } | {"index.md"}
    _remove_stale(out, previous, written)
    suggested = {
        f"{repo}/{page.spec.slug}": [link.model_dump() for link in page.suggested]
        for repo, pages in pages_by_repo.items()
        for page in pages
        if page.suggested
    }
    _write_manifest(facts_by_repo, out, written, source, {**(state or {}), "suggested": suggested})
    write_viewer(out)


MANIFEST = "quire.json"


def _belongs_to(path: Path, out: Path, pages_by_repo: dict[str, list[Page]]) -> bool:
    """Was this file written by this build? People and projects pages are named
    after data this build holds; concept pages after its slugs."""
    relative = path.relative_to(out)
    kind = relative.parts[0]
    if kind == "concepts":
        repo, stem = relative.parts[1], path.stem
        return any(page.spec.slug == stem for page in pages_by_repo.get(repo, []))
    if kind == "projects":
        return path.stem in pages_by_repo
    people = {slugify(a) for pages in pages_by_repo.values() for p in pages for a in p.authors}
    return path.stem in people


# bump when the pages quire writes change shape, so the next build redoes them
WIKI_FORMAT = 2


def read_manifest(out: Path) -> dict[str, Any]:
    """The previous build's manifest, or an empty one."""
    manifest = out / MANIFEST
    if not manifest.is_file():
        return {}
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def built_from(out: Path) -> str | None:
    """The folder of repositories an existing wiki was built from, if recorded."""
    manifest = out / MANIFEST
    if not manifest.is_file():
        return None
    try:
        source = json.loads(manifest.read_text(encoding="utf-8")).get("source")
    except json.JSONDecodeError:
        return None
    return str(source) if source else None


def _write_manifest(
    facts_by_repo: dict[str, RepoFacts],
    out: Path,
    files: set[str],
    source: Path | None,
    state: dict[str, Any] | None = None,
) -> None:
    """Where each repository lives, so ask can open the real source files, which
    files this build wrote, so the next build can remove the stale ones, and the
    folder it was built from, so a build of another folder cannot replace it."""
    repos = {name: str(facts.path.resolve()) for name, facts in facts_by_repo.items()}
    data: dict[str, Any] = {
        "format": WIKI_FORMAT,
        "source": str(source.resolve()) if source else None,
        "repos": repos,
        "files": sorted(files),
        **(state or {}),
    }
    (out / MANIFEST).write_text(json.dumps(data, indent=2))


def _write_people(pages_by_repo: dict[str, list[Page]], out: Path) -> None:
    """One page per person, listing what they worked on, joined from git."""
    work: dict[str, dict[str, list[Page]]] = {}
    for repo, pages in pages_by_repo.items():
        for page in pages:
            for author in page.authors:
                work.setdefault(author, {}).setdefault(repo, []).append(page)

    directory = out / "people"
    directory.mkdir(parents=True, exist_ok=True)

    for person, by_repo in work.items():
        lines = [f"# {person}", ""]
        for repo in sorted(by_repo):
            lines += [f"## [[{repo}]]", ""]
            lines += [
                f"- [[{page.spec.slug}|{page.spec.title}]] — {page.spec.summary}"
                for page in sorted(by_repo[repo], key=lambda p: p.spec.slug)
            ]
            lines.append("")
        (directory / f"{slugify(person)}.md").write_text("\n".join(lines))


def _write_projects(
    pages_by_repo: dict[str, list[Page]], facts_by_repo: dict[str, RepoFacts], out: Path
) -> None:
    directory = out / "projects"
    directory.mkdir(parents=True, exist_ok=True)

    for repo, pages in pages_by_repo.items():
        facts = facts_by_repo.get(repo)
        contributors = sorted({author for page in pages for author in page.authors})

        lines = [f"# {repo}", ""]
        if facts is not None:
            lines += [f"Trunk branch: `{facts.trunk}`", ""]
        lines += ["## Concepts", ""]
        lines += [
            f"- [[{page.spec.slug}|{page.spec.title}]] — {page.spec.summary}"
            for page in sorted(pages, key=lambda p: p.spec.slug)
        ]
        lines += ["", "## Contributors", ""]
        lines += [f"- [[{slugify(person)}|{person}]]" for person in contributors]
        (directory / f"{repo}.md").write_text("\n".join(lines))


def _write_index(pages_by_repo: dict[str, list[Page]], out: Path) -> None:
    """The map an agent reads before opening anything else."""
    lines = ["# Index", ""]
    for repo in sorted(pages_by_repo):
        lines += [f"## [[{repo}]]", ""]
        lines += [
            f"- [[{page.spec.slug}|{page.spec.title}]] — {page.spec.summary}"
            for page in sorted(pages_by_repo[repo], key=lambda p: p.spec.slug)
        ]
        lines.append("")
    (out / "index.md").write_text("\n".join(lines))
