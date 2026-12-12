"""Turn a wiki into graph.html: one self-contained page that shows the graph.

The viewer reads the wiki itself, not the build's memory: concept pages give
the nodes, their details and the links written in their prose, and graph.json
adds the relations only the build could compute (imports, co-changes). So it
works on any quire wiki, an old one included, and reflects edits made by hand.

The page needs no server, no install and no network: the data is embedded,
and the layout and drawing are plain JavaScript on a canvas.
"""

from __future__ import annotations

import html
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

from quire import frontmatter

VIEWER = "graph.html"
_TEMPLATE = Path(__file__).with_name("viewer.html")
_DATA_SLOT = "/*__QUIRE_DATA__*/null"
_TITLE_SLOT = "__QUIRE_TITLE__"
_LINK_TARGET = re.compile(r"\[\[([a-z0-9-]+)")
_RELATED = "\n## Related"
RELATION_KINDS = {"IMPORTS", "CHANGES_WITH", "SIMILAR"}


def _slug(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "unknown"


def _first_paragraph(body: str, limit: int = 420) -> str:
    """The opening prose of a page, as a fallback summary."""
    for block in body.split("\n\n"):
        text = block.strip()
        if text and not text.startswith("#"):
            text = re.sub(r"\[\[[^\]|]*\|([^\]]*)\]\]", r"\1", text)
            text = re.sub(r"\[\[([^\]]*)\]\]", r"\1", text)
            return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "..."
    return ""


def collect(wiki: Path) -> dict[str, Any]:
    """Nodes, edges and statistics for the viewer, read from a wiki folder."""
    nodes: dict[str, dict[str, Any]] = {}
    edges: dict[tuple[str, str, str], dict[str, Any]] = {}
    by_slug: dict[str, list[str]] = {}
    bodies: dict[str, str] = {}

    def edge(source: str, target: str, kind: str, weight: int = 1) -> None:
        if source != target:
            edges[(source, target, kind)] = {
                "source": source, "target": target, "kind": kind, "weight": weight,
            }

    for path in sorted(wiki.glob("concepts/*/*.md")):
        fields, body = frontmatter.parse(path.read_text(encoding="utf-8", errors="ignore"))
        repo = frontmatter.text_field(fields, "repo") or path.parent.name
        node_id = f"c:{repo}/{path.stem}"
        authors = frontmatter.list_field(fields, "authors")
        nodes[node_id] = {
            "id": node_id,
            "type": "concept",
            "slug": path.stem,
            "label": frontmatter.text_field(fields, "title") or path.stem,
            "repo": repo,
            "summary": frontmatter.text_field(fields, "summary") or _first_paragraph(body),
            "authors": authors,
            "sources": frontmatter.list_field(fields, "sources"),
            "aliases": frontmatter.list_field(fields, "aliases"),
            "file": str(path.relative_to(wiki)),
        }
        by_slug.setdefault(path.stem, []).append(node_id)
        bodies[node_id] = body.split(_RELATED, 1)[0]

        project = f"r:{repo}"
        nodes.setdefault(project, {"id": project, "type": "project", "label": repo})
        edge(node_id, project, "PART_OF")
        for author in authors:
            person = f"p:{_slug(author)}"
            nodes.setdefault(person, {"id": person, "type": "person", "label": author})
            edge(person, node_id, "AUTHORED")
            # the direct person to project link, as a person's own wiki page
            # has it; its weight is how many of the project's concepts they touched
            key = (person, project, "CONTRIBUTED_TO")
            weight = int(edges[key]["weight"]) + 1 if key in edges else 1
            edge(person, project, "CONTRIBUTED_TO", weight)

    def resolve(slug: str, near: str) -> str | None:
        """A slug may exist in several repositories: prefer the one beside ``near``."""
        candidates = by_slug.get(slug, [])
        repo = nodes[near]["repo"] if near in nodes else None
        same = [c for c in candidates if nodes[c]["repo"] == repo]
        choices = same or candidates
        return choices[0] if choices else None

    for node_id, body in bodies.items():
        for slug in dict.fromkeys(m.group(1) for m in _LINK_TARGET.finditer(body)):
            target = resolve(slug, node_id)
            if target:
                edge(node_id, target, "MENTIONS")

    graph_file = wiki / "graph.json"
    if graph_file.is_file():
        graph = json.loads(graph_file.read_text(encoding="utf-8"))
        for raw in graph.get("edges", []):
            if raw.get("kind") not in RELATION_KINDS:
                continue
            source = resolve(str(raw["source"]), "")
            target = resolve(str(raw["target"]), source or "")
            if source and target:
                edge(source, target, str(raw["kind"]), int(raw.get("weight", 1)))

    concepts = [n for n in nodes.values() if n["type"] == "concept"]
    single = [n["id"] for n in concepts if len(n["authors"]) == 1]
    stats = {
        "concepts": len(concepts),
        "people": sum(n["type"] == "person" for n in nodes.values()),
        "projects": sum(n["type"] == "project" for n in nodes.values()),
        "links": sum(e["kind"] in RELATION_KINDS | {"MENTIONS"} for e in edges.values()),
        "single_owner": len(single),
    }
    return {
        "nodes": list(nodes.values()),
        "edges": list(edges.values()),
        "stats": stats,
        "generated": date.today().isoformat(),
    }


def render(data: dict[str, Any], title: str) -> str:
    """The viewer page with the data embedded.

    ``</`` is escaped so a page summary holding "</script>" cannot end the
    script element early.
    """
    template = _TEMPLATE.read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return template.replace(_TITLE_SLOT, html.escape(title)).replace(_DATA_SLOT, payload)


def write_viewer(wiki: Path) -> Path:
    """Write graph.html next to the wiki's index and return its path."""
    data = collect(wiki)
    projects = sorted(n["label"] for n in data["nodes"] if n["type"] == "project")
    title = "quire: " + (", ".join(projects) if projects else "wiki")
    target = wiki / VIEWER
    target.write_text(render(data, title), encoding="utf-8")
    return target
