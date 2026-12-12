"""Prompts for navigating the wiki and writing the final answer."""

NAVIGATE = """Answer a question about a codebase. You have a wiki that describes it, and
you can open the real source files behind each wiki page.

Question: {question}

{index}

Every page you may read, by exact slug:

{slugs}

Pages already read: {read_so_far}

Pages linked from what you read, not opened yet: {linked}

Source files you may open (from pages you read and search results):

{files}

{settings}

{opened}

Choose one action.

- "read": open wiki pages. Put their slugs in "slugs". Start here.
- "search": grep every wiki page AND every source file for a few words. Put
  them in "query", using words the code itself would use. Use it when no page title
  obviously matches the question, or when the pages you read do not say.
  Files found this way can then be opened with "code".
- "code": open one source file from the list above. Put its path in "path".
  For a long file you first get a list of its functions and classes; then
  open one by putting its name in "symbol". Use this when the question is
  about how something is done exactly: a value, a condition, an order of
  steps. Wiki pages summarise; the code is the fact.
- "answer": you have enough. Put the slugs you used in "slugs".

You have {steps_left} steps left. When only one remains you must answer.
Answer only from pages and code you have opened. The index lists summaries,
not facts: never answer from it alone.

Reply with JSON only.
"""

ANSWER = """Answer this question using only the wiki pages and source code below.

Question: {question}

{pages}

{code}

Answer in a short paragraph. When you state something the code shows, cite
it as path:start-end, using the line numbers shown. Limits, sizes and
defaults are often in the settings list: check it first. Do not invent anything
the pages or the code do not say. If they do not answer the question, say so,
and say only that: you have seen part of the codebase, so never conclude that
something does not exist anywhere.
"""
