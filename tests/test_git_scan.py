from pathlib import Path

from quire.git_scan import discover_repos, scan_repo


def test_scan_collects_human_authors_only(tiny_repo: Path) -> None:
    facts = scan_repo(tiny_repo)
    assert facts.authors == {"Ada Lovelace": 1}


def test_scan_maps_files_to_authors(tiny_repo: Path) -> None:
    facts = scan_repo(tiny_repo)
    assert facts.files_by_author["Ada Lovelace"] == {"alpha.py"}


def test_scan_collects_commit_subjects(tiny_repo: Path) -> None:
    facts = scan_repo(tiny_repo)
    assert "feat: add alpha" in facts.commit_subjects


def test_discover_repos_finds_git_dirs(tiny_repo: Path) -> None:
    found = discover_repos(tiny_repo.parent)
    assert tiny_repo in found

def test_scan_records_the_files_of_each_commit(tiny_repo: Path) -> None:
    facts = scan_repo(tiny_repo)
    # the bot commit is skipped, so only the human commit remains
    assert facts.commit_files == [["alpha.py"]]


def test_scan_records_author_emails(tiny_repo: Path) -> None:
    facts = scan_repo(tiny_repo)
    assert facts.emails_by_author == {"Ada Lovelace": {"ada@example.com"}}


def test_bots_are_recognised_by_their_naming_conventions() -> None:
    from quire.git_scan import is_bot

    assert is_bot("dependabot[bot]")
    assert is_bot("codecrafters-bot")
    assert is_bot("Release_Bot")
    assert not is_bot("Abbot Smith")
    assert not is_bot("Sam Carter")
