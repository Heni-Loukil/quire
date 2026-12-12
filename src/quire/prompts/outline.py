"""Prompts for deciding which wiki pages a repository deserves."""

OUTLINE = """You are cataloguing a software repository.

Below is its structure: every file with its one line description, the README,
and the commit subjects.

Propose multiple wiki pages. A page is an IDEA, not a file. One idea
may span several files, and one large file may hold several ideas. Skip
boilerplate, packaging and CI.

Cover every significant module. Prefer a page that groups several related
files over several pages holding one file each.

Never propose two pages whose summaries overlap. If two candidates describe
the same work, merge them into one page.

For each page give:
- title: a human title, for example "Chunking strategies"
- slug: kebab-case, for example "chunking-strategies"
- summary: one sentence
- sources: the exact file paths from the listing that back this page
- aliases: up to three other short names for the same idea, as the code or
  README would say them, for example ["chunker", "text splitting"]. Leave it
  empty when there are none.

Use only paths that appear in the listing. Reply with JSON only.

{orientation}
"""

COVERAGE = """Some files of the repository "{repo}" are not covered by any page yet.

Existing pages:

{pages}

Uncovered files:

{files}

Assign every uncovered file to the page where it belongs. Reuse an existing
slug to add files to that page. Only invent a new page when no existing page
fits, and then group the remaining files sensibly rather than making one page
per file.

Reply in the same JSON format: title, slug, summary, sources. For an existing
page, list only the files you are adding to it.
"""

SPLIT = """This wiki page covers too many files to describe well.

Title: {title}
Summary: {summary}
Files:

{files}

Split it into two to four focused pages, each about one idea, each with at
most {limit} files. Every file listed above must appear in exactly one of the
new pages. Use only the paths listed above.

Reply in the same JSON format: title, slug, summary, sources.
"""
