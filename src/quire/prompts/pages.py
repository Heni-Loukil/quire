"""Prompt for writing one wiki page from its source files."""

WRITE_PAGE = """Write a wiki page titled "{title}" about this part of the codebase.

In 200 to 400 words cover what it does, why it exists, and how it works.
Write prose, not bullet lists. Describe only what the code shows; invent
nothing. Do not repeat the source code. Do not write a title heading, it is
added separately.

Source files:

{sources}
"""
