"""Prompt for confirming that two pages from different projects describe the same idea."""

SAME_IDEA = """Below are pairs of wiki pages. In each pair the two pages come from
DIFFERENT software projects. For each pair, decide whether both pages describe
the same kind of component or technique, so that someone who built one would
recognise the other as "the same idea, done again elsewhere".

Same idea: both are a command-line interface; both compress an LLM's context;
both resolve duplicate identities.
Not the same idea: they only share a vague word ("data", "model", "system"),
or one is about a domain the other is not.

Pairs:

{pairs}

Reply with JSON only: "same" is the list of pair numbers that describe the
same idea. Leave out every pair you are not sure about.
"""
