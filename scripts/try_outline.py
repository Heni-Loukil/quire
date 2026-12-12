"""Propose pages for one repository and print them.

    uv run python scripts/try_outline.py path/to/folder-of-repos/some-repo
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

from quire.git_scan import scan_repo
from quire.model import OllamaClient
from quire.orient import orient
from quire.outline import propose_outline


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2

    repo = Path(sys.argv[1])
    orientation = orient(repo, scan_repo(repo))
    print(f"repo: {repo.name}   prompt ~{len(orientation.to_prompt()) // 4} tokens")

    started = time.time()
    outline = propose_outline(orientation, OllamaClient())
    print(f"took {time.time() - started:.1f}s -> {len(outline.pages)} pages\n")

    for page in outline.pages:
        print(f"  {page.slug:38} {len(page.sources):>2} files :: {page.summary[:70]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
