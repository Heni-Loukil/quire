"""Read the frontmatter quire writes at the top of every concept page.

quire writes this block itself, in two shapes only: ``key: value`` and a key
followed by ``  - item`` lines. A small reader for exactly those shapes keeps
the project free of a YAML dependency. Items may be JSON quoted, because
aliases come from a model and can hold a colon.
"""

from __future__ import annotations

import json

Value = str | list[str]


def _unquote(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] == '"':
        try:
            return str(json.loads(raw))
        except json.JSONDecodeError:
            return raw[1:-1]
    return raw


def parse(text: str) -> tuple[dict[str, Value], str]:
    """Split a page into its frontmatter fields and its body.

    A page with no frontmatter returns an empty dict and the text unchanged.
    """
    if not text.startswith("---\n"):
        return {}, text
    head, found, body = text[4:].partition("\n---\n")
    if not found:
        return {}, text

    fields: dict[str, Value] = {}
    current = ""
    for line in head.splitlines():
        if line.startswith("  - ") and current:
            existing = fields.get(current)
            items = existing if isinstance(existing, list) else []
            items.append(_unquote(line[4:]))
            fields[current] = items
        elif ":" in line and not line.startswith(" "):
            key, _, value = line.partition(":")
            current = key.strip()
            fields[current] = _unquote(value) if value.strip() else []
    return fields, body.lstrip("\n")


def text_field(fields: dict[str, Value], key: str) -> str:
    value = fields.get(key, "")
    return value if isinstance(value, str) else ""


def list_field(fields: dict[str, Value], key: str) -> list[str]:
    value = fields.get(key, [])
    return value if isinstance(value, list) else []
