"""Run every pass in order, from a folder of repositories to a wiki."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from quire.assemble import (
    WIKI_FORMAT,
    built_from,
    load_repo_pages,
    read_manifest,
    unique_slugs,
    write_wiki,
)
from quire.git_scan import RepoFacts, discover_repos, fingerprint, scan_repo
from quire.identities import IDENTITY_VERSION, resolve_identities
from quire.link import Suggestions, apply_suggestions
from quire.model import ModelClient
from quire.orient import orient
from quire.outline import propose_outline
from quire.prompts.link import SUGGEST_LINKS
from quire.similar import Candidate, find_similar, similar_relations
from quire.write_pages import Page, write_page

Reporter = Callable[[str], None]


def _canonical_files_by_author(
    facts: RepoFacts, identities: dict[str, str]
) -> dict[str, set[str]]:
    """Fold every name variant's touched files into one entry per person."""
    folded: dict[str, set[str]] = {}
    for author, files in facts.files_by_author.items():
        folded.setdefault(identities.get(author, author), set()).update(files)
    return folded


MAX_SUGGEST_BODY_CHARS = 6_000


def suggest_links(pages: list[Page], client: ModelClient) -> int:
    """Ask the model for links plain matching misses, and keep the verified ones.

    One call per page. Every suggestion is checked against the page text by
    apply_suggestions, so a wrong slug or an invented phrase links nothing.
    Returns how many links were added.
    """
    known = {
        page.spec.slug: " ".join([page.spec.title, *page.spec.aliases, page.spec.summary])
        for page in pages
    }
    added = 0
    for page in pages:
        others = "\n".join(
            f"- {other.spec.slug}: {other.spec.title}. {other.spec.summary}"
            for other in pages
            if other.spec.slug != page.spec.slug
        )
        if not others:
            return 0
        answer = client.complete(
            SUGGEST_LINKS.format(
                slug=page.spec.slug, body=page.body[:MAX_SUGGEST_BODY_CHARS], pages=others
            ),
            schema=Suggestions,
        )
        if not isinstance(answer, Suggestions):  # pragma: no cover - defensive
            continue
        # verified now, applied when the wiki is written, and kept for later builds
        _, accepted = apply_suggestions(page.body, answer, known, page.spec.slug)
        page.suggested = accepted
        added += len(accepted)
    return added


def build(
    folder: Path,
    out: Path,
    client: ModelClient,
    report: Reporter = lambda _: None,
    identity_overrides: dict[str, str] | None = None,
    suggest: bool = False,
    full: bool = False,
) -> None:
    """Build the wiki of a folder of repositories, or bring an existing one up to date.

    A repository whose branches have not moved since the last build keeps its
    pages: no model call is made for it. New and changed repositories are
    written again, removed ones leave the wiki, and everything that joins the
    repositories (people, links, index, graph) is recomputed each time, which
    is cheap and is what connects a new project to the rest. ``full`` rebuilds
    every repository, for example after switching to another model.
    """
    previous = built_from(out)
    if previous and previous != str(folder.resolve()):
        # checked before any model call: a rebuild of another folder into the
        # same wiki used to replace the first wiki's pages without a word
        report(f"{out} already holds the wiki of {previous}")
        report(f"choose another --out for {folder.resolve()}, or delete {out} first")
        return

    repos = discover_repos(folder)
    if not repos:
        report(f"no git repositories in {folder}")
        if (folder / ".git").exists():
            # the most common mistake: running build inside one repository
            report(
                "this folder is itself a repository; quire reads a folder of repositories,"
                f" so run it from the parent: quire build {folder.resolve().parent}"
            )
        return

    facts_by_repo: dict[str, RepoFacts] = {}
    for repo in repos:
        facts_by_repo[repo.name] = scan_repo(repo)
    report(f"found {len(repos)} repositories")

    manifest = read_manifest(out)
    fresh = full or manifest.get("format") != WIKI_FORMAT
    same_rules = manifest.get("identity_version") == IDENTITY_VERSION
    known_people: dict[str, str] = (
        dict(manifest.get("identities", {})) if same_rules and not fresh else {}
    )
    known_prints: dict[str, str] = {} if fresh else dict(manifest.get("fingerprints", {}))

    names = sorted({author for facts in facts_by_repo.values() for author in facts.authors})
    if names and all(name in known_people for name in names):
        # nobody new: the people were settled by an earlier build
        identities = {name: known_people[name] for name in names}
        overrides = identity_overrides or {}
        identities.update({name: overrides[name] for name in names if name in overrides})
        report(f"{len(names)} committer names, all known from the last build")
    else:
        emails: dict[str, set[str]] = {}
        for facts in facts_by_repo.values():
            for author, addresses in facts.emails_by_author.items():
                emails.setdefault(author, set()).update(addresses)
        identities = resolve_identities(names, client, identity_overrides, emails)
        report(f"{len(names)} committer names resolved to {len(set(identities.values()))} people")

    prints = {repo.name: fingerprint(repo) for repo in repos}
    pages_by_repo: dict[str, list[Page]] = {}
    for repo in repos:
        facts = facts_by_repo[repo.name]
        by_author = _canonical_files_by_author(facts, identities)
        if known_prints.get(repo.name) == prints[repo.name]:
            reused = load_repo_pages(out, repo.name, by_author)
            if reused:
                report(f"{repo.name}: unchanged since the last build, {len(reused)} pages kept")
                pages_by_repo[repo.name] = reused
                continue
        status = "new" if repo.name not in known_prints else "changed"
        report(f"{repo.name}: {status if not fresh else 'building'}")
        outline = propose_outline(orient(repo, facts), client)
        report(f"{repo.name}: {len(outline.pages)} pages")

        pages: list[Page] = []
        for index, spec in enumerate(outline.pages, start=1):
            report(f"  [{index}/{len(outline.pages)}] {spec.slug}")
            pages.append(write_page(spec, repo, client, by_author))
        if suggest:
            report(f"  {suggest_links(pages, client)} links suggested and verified")
        pages_by_repo[repo.name] = pages

    gone = sorted(set(known_prints) - set(prints))
    if gone:
        report(f"no longer in the folder, removed from the wiki: {', '.join(gone)}")

    # the same idea in different projects: candidates by arithmetic, judged
    # by the model, verdicts remembered so a sync only asks about new pairs
    unique_slugs(pages_by_repo)
    similar: list[Candidate] = []
    verdicts: dict[str, bool] = {}
    if len(pages_by_repo) > 1:
        similar, verdicts = find_similar(
            pages_by_repo, client, {} if fresh else manifest.get("similar_verdicts", {})
        )
        if similar:
            report(f"{len(similar)} ideas found again in another project")

    out.mkdir(parents=True, exist_ok=True)
    state = {
        "similar_verdicts": verdicts,
        "fingerprints": prints,
        "identities": identities,
        "identity_version": IDENTITY_VERSION,
    }
    write_wiki(
        pages_by_repo,
        facts_by_repo,
        out,
        source=folder,
        state=state,
        extra_relations=similar_relations(similar),
    )
    report(f"wiki written to {out}")
    report(f"open {out / 'graph.html'} in a browser to explore the graph")
