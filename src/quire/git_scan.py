"""Facts extracted from git. No LLM involved.

Everything here is deterministic: given the same repository, the same
answers come back every time. Concept pages are written by a model later,
but who wrote what is never guessed — it is read out of git history.
"""

from __future__ import annotations

import hashlib
import re
import subprocess
from pathlib import Path

from pydantic import BaseModel, Field

BOT_NAMES = {"Copilot", "git stash", "GitHub", "GitHub Action", "github-actions"}
TRUNK_CANDIDATES = ("main", "master", "dev")


class RepoFacts(BaseModel):
    """Everything git can tell us about one repository."""

    name: str
    path: Path
    trunk: str
    authors: dict[str, int] = Field(default_factory=dict)
    files_by_author: dict[str, set[str]] = Field(default_factory=dict)
    commit_subjects: list[str] = Field(default_factory=list)
    # files touched by each commit, one entry per commit: which files change
    # together is a fact about how the code is really organised
    commit_files: list[list[str]] = Field(default_factory=list)
    # the email addresses each name committed with: a far stronger key than
    # the name, since one person types their name several ways but rarely
    # changes their address
    emails_by_author: dict[str, set[str]] = Field(default_factory=dict)


def _git(path: Path, *args: str) -> str:
    """Run a git command inside ``path`` and return its stdout.

    ``git -C <path>`` runs as if we had changed directory first, so the
    caller's working directory and the repository's checked out branch are
    both irrelevant.
    """
    result = subprocess.run(
        ["git", "-C", str(path), *args], check=True, capture_output=True, text=True
    )
    return result.stdout


_BOT = re.compile(r"(\[bot\]|[-_ ]bot)$", re.IGNORECASE)


def is_bot(author: str) -> bool:
    """True for automated committers, which should never become people.

    Covers GitHub's ``name[bot]`` apps and the ``name-bot`` convention, as in
    ``codecrafters-bot``, which a real build first turned into a person.
    """
    return author in BOT_NAMES or bool(_BOT.search(author.strip()))


def detect_trunk(path: Path) -> str:
    """Find the repository's main line of development.

    Used only as a label on the project page. The scan itself reads every
    ref, so the trunk is never a filter.
    """
    refs = _git(path, "for-each-ref", "--format=%(refname:short)", "refs/heads").split()
    for candidate in TRUNK_CANDIDATES:
        if candidate in refs:
            return candidate
    return refs[0] if refs else "main"


def discover_repos(folder: Path) -> list[Path]:
    """Return every immediate subdirectory of ``folder`` that is a git repository."""
    return sorted(p.parent for p in folder.glob("*/.git"))


def scan_repo(path: Path) -> RepoFacts:
    """Read authors, touched files and commit subjects from every branch.

    ``--all`` is essential. Plain ``git log`` reads HEAD, which shows only
    the checked out branch: on one real repository that was 39 commits
    where every ref held 174.

    The log is printed as ``\\0<author>\\0<email>\\0<subject>`` followed by
    the files that commit touched, so splitting on NUL yields repeating
    author / email / "subject plus files" chunks.
    """
    facts = RepoFacts(name=path.name, path=path, trunk=detect_trunk(path))

    # %aN and %aE apply the repository's .mailmap, git's own answer to "these
    # names are one person", so a team that maintains one gets it for free
    log = _git(path, "log", "--all", "--format=%x00%aN%x00%aE%x00%s", "--name-only")
    entries = log.split("\x00")

    i = 1
    while i + 2 < len(entries):
        author = entries[i].strip()
        email = entries[i + 1].strip().lower()
        subject, _, files_blob = entries[i + 2].partition("\n")

        if not is_bot(author):
            facts.authors[author] = facts.authors.get(author, 0) + 1
            facts.commit_subjects.append(subject.strip())
            touched = {line for line in files_blob.split("\n") if line.strip()}
            facts.files_by_author.setdefault(author, set()).update(touched)
            if email:
                facts.emails_by_author.setdefault(author, set()).add(email)
            if touched:
                facts.commit_files.append(sorted(touched))

        i += 3

    return facts


def fingerprint(path: Path) -> str:
    """A short hash of every branch and tag and the commit it points to.

    Any new commit, on any branch, changes it; nothing else does. Uncommitted
    edits do not count: quire describes history, not a working copy.
    """
    refs = _git(path, "for-each-ref", "--format=%(refname) %(objectname)")
    return hashlib.sha256(refs.encode()).hexdigest()[:16]
