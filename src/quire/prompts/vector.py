"""Prompt for answering from retrieved source chunks."""

ANSWER_FROM_SOURCE = """Answer this question about a codebase using only the source
excerpts below.

Question: {question}

{chunks}

Cite the files you used, as path:line-line. Describe only what the excerpts
show. If they do not answer the question, say so plainly.
"""
