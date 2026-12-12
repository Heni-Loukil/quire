"""Prompt for suggesting links between wiki pages that plain matching misses."""

SUGGEST_LINKS = """Below is one wiki page about a codebase, then the other pages of the
same wiki.

Find places where this page talks about the idea of another page without
using its title, for example "compressing old tool outputs" for a page titled
"Context compression".

For each one give:
- slug: the other page's exact slug from the list
- phrase: the exact words from THIS page that refer to it, copied character
  for character, at most six words. Prefer a short noun phrase such as
  "tool outputs", never a whole clause

Only suggest a link when the phrase really refers to that page's idea. Fewer
good links are better than many weak ones. Reply with JSON only.

This page ({slug}):

{body}

Other pages:

{pages}
"""
