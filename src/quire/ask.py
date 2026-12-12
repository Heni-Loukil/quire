"""Answer questions by navigating the wiki, then the code behind it.

Retrieval is navigation: read the index, open the pages that look relevant,
grep when a name is not obvious, follow links, and when a summary is not
precise enough, open the source files a page was written from. No embeddings
and no vector store on this path, which is the point of the LLM Wiki pattern.

Every page lists its source files in its frontmatter, so a page is also a
pointer into the code. The agent may only open files listed by pages it has
read: it follows the trail, it does not wander the disk.

Every code citation in the final answer is checked against the lines that
were actually opened. A citation to a file or a line range nobody opened is
reported as unverified rather than shown as a source.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from quire import frontmatter
from quire.chunking import Chunk, chunk_file
from quire.link import content_stems
from quire.model import CHARS_PER_TOKEN, ModelClient, estimate_tokens, prompt_budget
from quire.prompts.ask import ANSWER, NAVIGATE
from quire.prompts.vector import ANSWER_FROM_SOURCE

MAX_STEPS = 6
SEARCH_CONTEXT = 160
MAX_HITS = 6
# an 8k context holds the index, a few pages and a few excerpts, no more
PAGE_VIEW_CHARS = 2_500
CODE_VIEW_CHARS = 3_500
MANIFEST = "quire.json"

class Limits(BaseModel):
    """How much the agent may see at once, sized from the model's window.

    The floors are what an 8k-token local model can hold, and what every
    evaluation so far was measured with; a model with a larger window gets
    proportionally larger views (whole files, whole pages), up to a cap.
    """

    budget_tokens: int
    page_chars: int
    code_chars: int

    @classmethod
    def for_client(cls, client: ModelClient) -> Limits:
        budget = prompt_budget(client)
        chars = budget * CHARS_PER_TOKEN
        return cls(
            budget_tokens=budget,
            page_chars=int(min(max(chars * 0.08, PAGE_VIEW_CHARS), 40_000)),
            code_chars=int(min(max(chars * 0.15, CODE_VIEW_CHARS), 80_000)),
        )


_CITATION = re.compile(r"([\w./\-]+\.[a-z]{1,5}):(\d+)(?:-(\d+))?")


class Step(BaseModel):
    """One decision by the navigating agent.

    Deliberately holds no prose. An unbounded string inside a constrained JSON
    schema let the model run away mid-string: one call was still generating
    after 280 seconds, and capping the output only truncated the JSON instead.
    The answer is written by a separate, unconstrained call.
    """

    # an enum, not a free string: Ollama turns the schema into a grammar, so
    # the model cannot invent an action, and it sees every option it has
    # no default either: a default of "read" pulled the model toward reading
    action: Literal["read", "search", "code", "answer"]
    slugs: list[str] = Field(default_factory=list)
    query: str = ""
    path: str = ""
    symbol: str = ""


class Answer(BaseModel):
    text: str
    pages_used: list[str] = Field(default_factory=list)
    code_used: list[str] = Field(default_factory=list)
    unverified: list[str] = Field(default_factory=list)
    steps: int = 0
    trace: list[str] = Field(default_factory=list)


class Excerpt(BaseModel):
    """Lines of one file that the agent opened, numbered as in the file."""

    path: str
    start: int
    end: int
    text: str

    @property
    def citation(self) -> str:
        return f"{self.path}:{self.start}-{self.end}"


class PageMeta(BaseModel):
    repo: str = ""
    sources: list[str] = Field(default_factory=list)


def load_pages(wiki: Path) -> dict[str, str]:
    """Every concept page in the wiki, keyed by slug."""
    return {
        path.stem: path.read_text(encoding="utf-8", errors="ignore")
        for path in sorted(wiki.glob("concepts/*/*.md"))
    }


def split_frontmatter(text: str) -> tuple[PageMeta, str]:
    """Read repo and sources from a page's frontmatter, and return the prose."""
    fields, body = frontmatter.parse(text)
    meta = PageMeta(
        repo=frontmatter.text_field(fields, "repo"),
        sources=frontmatter.list_field(fields, "sources"),
    )
    return meta, body


def load_repos(wiki: Path) -> dict[str, Path]:
    """Where the build found each repository, from the wiki's manifest."""
    manifest = wiki / MANIFEST
    if not manifest.is_file():
        return {}
    data = json.loads(manifest.read_text(encoding="utf-8"))
    return {name: Path(path) for name, path in data.get("repos", {}).items()}


def search_pages(pages: dict[str, str], query: str, limit: int = MAX_HITS) -> str:
    """Grep with a little context, the way a person would skim."""
    if not query.strip():
        return "no query given"

    pattern = re.compile(re.escape(query), re.IGNORECASE)
    hits: list[str] = []
    for slug, text in pages.items():
        match = pattern.search(text)
        if match is None:
            continue
        start = max(match.start() - SEARCH_CONTEXT // 2, 0)
        snippet = text[start : start + SEARCH_CONTEXT].replace("\n", " ")
        hits.append(f"- {slug}: ...{snippet}...")
        if len(hits) >= limit:
            break

    return "\n".join(hits) if hits else f"no page mentions {query!r}"


_CONSTANT_LINE = re.compile(r"\s*[A-Z][A-Z0-9_]+\s*[:=]")
MAX_SETTINGS = 30


def settings_of(file: Path, path: str) -> list[Excerpt]:
    """Constants and default arguments of a file, one line each, from the AST.

    Questions like "what is the limit" are answered by a constant at the top
    of a file or a default argument, and the words of the question rarely
    match its name: 5 of the 6 failures in the first evaluation were exactly
    this. Listing them is cheap, deterministic, and makes them citable.
    """
    source = file.read_text(encoding="utf-8", errors="ignore")
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines = source.splitlines()
    found: dict[int, str] = {}

    for node in tree.body:
        target = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target = node.targets[0]
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target = node.target
        if isinstance(target, ast.Name) and target.id.isupper():
            found[node.lineno] = lines[node.lineno - 1].strip()

    for func in ast.walk(tree):
        if not isinstance(func, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        arguments = [*func.args.args, *func.args.kwonlyargs]
        padding: list[ast.expr | None] = [None] * (len(func.args.args) - len(func.args.defaults))
        defaults = [*padding, *func.args.defaults, *func.args.kw_defaults]
        per_line: dict[int, list[str]] = {}
        for argument, default in zip(arguments, defaults, strict=False):
            if isinstance(default, ast.Constant) and default.value is not None:
                # several defaults often share one line: keep them all
                per_line.setdefault(argument.lineno, []).append(
                    f"{argument.arg}={default.value!r}"
                )
        for line, pairs in per_line.items():
            found.setdefault(line, f"{func.name}({', '.join(pairs)})")

    return [
        Excerpt(path=path, start=line, end=line, text=f"{line:>5} | {text[:120]}")
        for line, text in sorted(found.items())[:MAX_SETTINGS]
    ]


class CodeHit(BaseModel):
    path: str
    line: int
    text: str
    slug: str
    repo: str


MAX_CODE_HITS = 8
HITS_WITH_CONTEXT = 4
HIT_CONTEXT_LINES = 3


def hit_excerpts(hits: list[CodeHit], repos: dict[str, Path]) -> list[Excerpt]:
    """The best hits with a few lines around each, as code the agent has seen.

    After a search found the right lines, the agent still answered from a page
    summary and invented the behaviour. Showing the lines themselves makes the
    evidence impossible to skip, and registering them makes them citable.
    """
    excerpts: list[Excerpt] = []
    for hit in hits[:HITS_WITH_CONTEXT]:
        root = repos.get(hit.repo)
        file = root / hit.path if root else None
        if file is None or not file.is_file():
            continue
        lines = file.read_text(encoding="utf-8", errors="ignore").splitlines()
        start = max(hit.line - HIT_CONTEXT_LINES, 1)
        end = min(hit.line + HIT_CONTEXT_LINES, len(lines))
        if any(e.path == hit.path and e.start <= hit.line <= e.end for e in excerpts):
            continue
        text, last = number_lines(lines[start - 1 : end], start)
        excerpts.append(Excerpt(path=hit.path, start=start, end=last, text=text))
    return excerpts


def search_code(
    meta: dict[str, PageMeta],
    repos: dict[str, Path],
    query: str,
    limit: int = MAX_CODE_HITS,
    min_score: int | None = None,
) -> list[CodeHit]:
    """Grep the source files of every page, matching word stems, not exact text.

    Navigation alone cannot reach code whose page summary never mentions the
    topic: a rule living in link.py was never found, because its page was
    summarised only as building the wiki.

    Lines holding every query stem come first. When none does, lines holding
    the most stems are returned instead, because code rarely uses the words
    a question uses.
    """
    wanted = content_stems(query)
    if not wanted:
        return []

    scored: list[tuple[float, CodeHit]] = []
    seen: set[str] = set()
    for slug, page in sorted(meta.items()):
        root = repos.get(page.repo)
        if root is None:
            continue
        for source in page.sources:
            file = root / source
            if source in seen or not file.is_file():
                continue
            seen.add(source)
            lines = file.read_text(encoding="utf-8", errors="ignore").splitlines()
            for number, line in enumerate(lines, start=1):
                score: float = len(wanted & content_stems(line))
                if score and _CONSTANT_LINE.match(line):
                    # a tie between a comment and a constant goes to the
                    # constant: it is where the value a question wants lives
                    score += 0.5
                if score:
                    hit = CodeHit(
                        path=source, line=number, text=line.strip()[:160], slug=slug, repo=page.repo
                    )
                    scored.append((score, hit))

    if not scored:
        return []
    best = int(max(score for score, _ in scored))
    # a partial match must still hold most of the words, or one common word
    # like "file" would return the first eight lines of the codebase
    floor = best if best == len(wanted) else max(best, (len(wanted) + 1) // 2)
    if min_score is not None:
        floor = min_score
    ranked = sorted(
        (item for item in scored if item[0] >= floor), key=lambda item: -item[0]
    )
    return [hit for _, hit in ranked[:limit]]


def linked_slugs(text: str) -> list[str]:
    """Slugs this page links to, so the agent can follow them."""
    return sorted({match.group(1) for match in re.finditer(r"\[\[([a-z0-9-]+)", text)})


def number_lines(
    lines: list[str], first: int, budget: int = CODE_VIEW_CHARS
) -> tuple[str, int]:
    """Prefix each line with its number in the file, stopping at a budget.

    Cuts at a line boundary and returns the last line shown, so a citation
    built from the result never claims lines the agent did not see.
    """
    shown: list[str] = []
    used = 0
    last = first - 1
    for offset, line in enumerate(lines):
        rendered = f"{first + offset:>5} | {line}"
        if shown and used + len(rendered) > budget:
            break
        shown.append(rendered)
        used += len(rendered) + 1
        last = first + offset
    return "\n".join(shown), last


def _find_symbol(chunks: list[Chunk], symbol: str) -> Chunk | None:
    wanted = symbol.strip().lower()
    for chunk in chunks:
        if chunk.symbol.lower() == wanted:
            return chunk
    return None


def open_source(
    file: Path, path: str, symbol: str = "", budget: int = CODE_VIEW_CHARS
) -> tuple[Excerpt | None, str]:
    """Open a file the way a person would: whole if short, by symbol if long.

    Returns the excerpt that was shown, if any, and a note for the agent.
    """
    source = file.read_text(encoding="utf-8", errors="ignore")
    lines = source.splitlines()
    chunks = chunk_file(file, "", path)

    if symbol:
        chunk = _find_symbol(chunks, symbol)
        if chunk is None:
            names = ", ".join(dict.fromkeys(c.symbol for c in chunks if c.symbol)) or "none"
            return None, f"{path} has no symbol {symbol!r}. Its symbols: {names}."
        text, last = number_lines(
            lines[chunk.start_line - 1 : chunk.end_line], chunk.start_line, budget
        )
        return Excerpt(path=path, start=chunk.start_line, end=last, text=text), ""

    has_symbols = any(c.symbol and c.symbol != "module header" for c in chunks)
    text, last = number_lines(lines, 1, budget)
    # decide on what fits once numbered, not on the raw size: a 3,900 character
    # file passed a raw size check, lost its last 18 lines to the line numbers,
    # and the agent then concluded the code it could not see did not exist
    if last >= len(lines) or not has_symbols:
        note = "" if last >= len(lines) else f"Only lines 1-{last} of {len(lines)} fit."
        return Excerpt(path=path, start=1, end=last, text=text), note

    outline = "\n".join(
        f"- {c.symbol} (lines {c.start_line}-{c.end_line})"
        for c in {c.symbol: c for c in chunks if c.symbol and c.symbol != "module header"}.values()
    )
    header = next((c for c in chunks if c.symbol == "module header"), None)
    note = (
        f"{path} is long ({len(lines)} lines). Open one of its symbols with"
        f' "symbol":\n{outline}'
    )
    if header is None:
        return None, note
    # the full budget: constants live at the top of a file, and a cut at line
    # 33 hid MIN_SHARED_COMMITS, declared a few lines further down
    text, last = number_lines(lines[: header.end_line], 1, budget)
    return Excerpt(path=path, start=1, end=last, text=text), note


def verify_citations(text: str, excerpts: list[Excerpt]) -> list[str]:
    """Citations in the answer that point outside every opened excerpt."""
    bad: list[str] = []
    for match in _CITATION.finditer(text):
        path, start = match.group(1), int(match.group(2))
        end = int(match.group(3) or start)
        ok = any(
            (path.endswith(e.path) or e.path.endswith(path)) and e.start <= start and end <= e.end
            for e in excerpts
        )
        if not ok:
            bad.append(match.group(0))
    return list(dict.fromkeys(bad))


def _strip(text: str, budget: int) -> str:
    return text if len(text) <= budget else text[:budget] + "\n[... page cut here ...]"


def ask(
    wiki: Path,
    question: str,
    client: ModelClient,
    max_steps: int = MAX_STEPS,
    repos: dict[str, Path] | None = None,
) -> Answer:
    index = (wiki / "index.md").read_text(encoding="utf-8", errors="ignore")
    raw = load_pages(wiki)
    parsed = {slug: split_frontmatter(text) for slug, text in raw.items()}
    pages = {slug: body for slug, (_, body) in parsed.items()}
    meta = {slug: page_meta for slug, (page_meta, _) in parsed.items()}
    repos = repos if repos is not None else load_repos(wiki)

    read: dict[str, str] = {}
    excerpts: list[Excerpt] = []
    trace: list[str] = []
    notice = ""
    search_hits = ""
    challenged = False
    found: dict[str, str] = {}
    searched: set[str] = set()
    settings_cache: dict[str, list[Excerpt]] = {}
    slug_list = ", ".join(sorted(pages))
    limits = Limits.for_client(client)

    for step in range(max_steps):
        # a file is openable when a page read, or a search result, points to it
        allowed = {
            **found,
            **{source: meta[slug].repo for slug in read for source in meta[slug].sources},
        }
        settings = _settings_for(allowed, repos, settings_cache)
        linked = sorted(
            {target for body in read.values() for target in linked_slugs(body)}
            - set(read)
            - {"index"}
        )
        linked = [slug for slug in linked if slug in pages]

        view = View(
            index=index,
            slugs=slug_list,
            read=read,
            excerpts=excerpts,
            settings=settings,
            search_hits=search_hits,
            notice=notice,
        )
        prompt, cuts = fit_navigation(
            view,
            question=question,
            linked=linked,
            files=sorted(allowed),
            steps_left=max_steps - step,
            limits=limits,
        )
        if cuts:
            trace.append(f"fit: {cuts}")
        decision = client.complete(prompt, schema=Step)
        if not isinstance(decision, Step):  # pragma: no cover - defensive
            break

        decision = _intent(decision, pages, read)

        files = sorted(allowed)
        last_step = step == max_steps - 1
        no_code_yet = not excerpts and bool(files)
        if decision.action == "answer" and no_code_yet and not challenged and not last_step:
            # answering from summaries alone is the agent's favourite shortcut:
            # it answered "not defined" about a value the page did not hold.
            # Push back once; a second answer stands.
            challenged = True
            trace.append("answer challenged: no code opened")
            notice = (
                "Before answering: you have opened no code. The pages are summaries. "
                f'These files may state it exactly: {", ".join(files)}. Choose "code" with '
                '"path" set to one of them, or choose "answer" again if the pages are enough.'
            )
            continue

        if decision.action == "answer" or last_step:
            trace.append("answer")
            return _answer(
                question, decision, read, excerpts, settings, client, step + 1, trace, limits
            )

        notice = ""
        if decision.action == "search" and decision.query.strip().lower() in searched:
            # qwen3 copied the prompt's example query, found nothing, and sent
            # the same search five times; each repeat must cost it something
            trace.append(f"search again {decision.query!r}")
            notice = (
                f"You already searched for {decision.query!r}; the results are above. "
                "Search with different words (shorter, or the names the code would use), "
                "read a page, or open a file."
            )
            continue

        if decision.action == "search":
            searched.add(decision.query.strip().lower())
            trace.append(f"search {decision.query!r}")
            hits = search_pages(pages, decision.query)
            code_hits = search_code(meta, repos, decision.query)
            for hit in code_hits:
                found[hit.path] = hit.repo
            for excerpt in hit_excerpts(code_hits, repos):
                if all(e.citation != excerpt.citation for e in excerpts):
                    excerpts.append(excerpt)
            listing = "\n".join(
                f"- {hit.path}:{hit.line} (page {hit.slug}): {hit.text}" for hit in code_hits
            ) or "no source line matches"
            search_hits = (
                f"Search results for {decision.query!r}:\n\nIn wiki pages:\n{hits}\n\n"
                f"In source code (you may open these files):\n{listing}"
            )
            continue

        if decision.action == "code":
            notice = _open_code(decision, allowed, repos, excerpts, trace, limits.code_chars)
            continue

        wanted = [slug for slug in decision.slugs if slug in pages and slug not in read]
        unknown = [slug for slug in decision.slugs if slug not in pages]
        trace.append(f"read {wanted}" if wanted else f"read nothing new {decision.slugs}")

        # tell the agent what went wrong, or it repeats the same bad request
        if unknown:
            notice = f"These slugs do not exist: {', '.join(unknown)}. Use the exact slugs listed."
        elif not wanted:
            # a small model loops here: on a real question it asked for the
            # same page five times in a row and never opened the code
            files = sorted({src for slug in read for src in meta[slug].sources})
            notice = "You have already read those pages. Do not read them again."
            if files:
                notice += (
                    ' To see exact values in the code, choose "code" with "path" set to'
                    f" one of: {', '.join(files)}."
                )
            notice += " Or read a different page, or answer."

        for slug in wanted:
            read[slug] = pages[slug]

    return Answer(text="I could not find an answer in the wiki.", steps=max_steps, trace=trace)


def _intent(decision: Step, pages: dict[str, str], read: dict[str, str]) -> Step:
    """Trust the fields that carry intent over the label.

    On a real question qwen3 8B replied with action "read", a page it had
    already read, and the right source file in "path": the right intent with
    the wrong label, several times in a row. A path with no new page to read
    can only mean "open this file".
    """
    new_pages = [slug for slug in decision.slugs if slug in pages and slug not in read]
    if decision.action == "read" and decision.path.strip() and not new_pages:
        return decision.model_copy(update={"action": "code"})
    return decision


MAX_SETTINGS_SHOWN = 40


def _settings_for(
    allowed: dict[str, str], repos: dict[str, Path], cache: dict[str, list[Excerpt]]
) -> list[Excerpt]:
    """Settings of every file the agent may open, read once per file."""
    shown: list[Excerpt] = []
    for path, repo in sorted(allowed.items()):
        if path not in cache:
            root = repos.get(repo)
            file = root / path if root else None
            ok = file is not None and path.endswith(".py") and file.is_file()
            cache[path] = settings_of(file, path) if ok and file is not None else []
        shown.extend(cache[path])
    return shown[:MAX_SETTINGS_SHOWN]


def _render_settings(settings: list[Excerpt]) -> str:
    if not settings:
        return ""
    by_file: dict[str, list[str]] = {}
    for setting in settings:
        by_file.setdefault(setting.path, []).append(setting.text)
    blocks = [f"--- {path} ---\n" + "\n".join(lines) for path, lines in by_file.items()]
    title = "Settings in these files (constants and default arguments, with line numbers):"
    return f"{title}\n\n" + "\n".join(blocks)


def _open_code(
    decision: Step,
    allowed: dict[str, str],
    repos: dict[str, Path],
    excerpts: list[Excerpt],
    trace: list[str],
    budget: int = CODE_VIEW_CHARS,
) -> str:
    """Open the requested file if the trail allows it. Returns a note for the agent."""
    path = decision.path.strip()
    label = f"{path}#{decision.symbol}" if decision.symbol else path
    if path not in allowed:
        trace.append(f"code refused {label}")
        return (
            f"{path!r} is not a source of any page you have read. "
            "Read the page that lists it first, then open it by its exact path."
        )

    root = repos.get(allowed[path])
    file = root / path if root else None
    if file is None or not file.is_file():
        trace.append(f"code missing {label}")
        return f"The source of {path} is not available on this machine. Answer from the wiki."

    excerpt, note = open_source(file, path, decision.symbol, budget)
    if excerpt is not None and any(e.citation == excerpt.citation for e in excerpts):
        # without this the agent reopened one function three times in a row,
        # because a silent skip looked to it like the code had not arrived
        trace.append(f"code again {label}")
        return (
            f"You already opened {excerpt.citation}; it is shown above. "
            "Do not open it again: open a different symbol or file, or answer."
        )
    if excerpt is not None:
        excerpts.append(excerpt)
    trace.append(f"code {label}" + (f" -> {excerpt.citation}" if excerpt else ""))
    return note


def _answer(
    question: str,
    decision: Step,
    read: dict[str, str],
    excerpts: list[Excerpt],
    settings: list[Excerpt],
    client: ModelClient,
    steps: int,
    trace: list[str],
    limits: Limits | None = None,
) -> Answer:
    if not read and not excerpts:
        # the index holds summaries, not facts: answering from it alone is a
        # confident guess, which is worse than admitting the miss
        return Answer(
            text="I could not find an answer: no page was read.", steps=steps, trace=trace
        )

    limits = limits or Limits.for_client(client)
    used = [slug for slug in decision.slugs if slug in read] or list(read)
    prompt, cuts = fit_answer(question, {s: read[s] for s in used}, excerpts, settings, limits)
    if cuts:
        trace.append(f"fit: {cuts}")
    prose = str(client.complete(prompt)).strip()

    # only what the model was shown can back a citation
    shown = [e for e in excerpts if e.citation in prompt] + settings
    return Answer(
        text=prose or "I could not find an answer in the wiki.",
        pages_used=used,
        code_used=[e.citation for e in excerpts if e.citation in prompt],
        unverified=verify_citations(prose, shown),
        steps=steps,
        trace=trace,
    )


# ---------------------------------------------------------------------------
# Fitting a prompt into the model's window
#
# Ollama drops the start of a prompt longer than its context, silently, and
# the start is where the question and the instructions are. So every prompt
# is measured before it is sent, and when it is too long it is shrunk in a
# fixed order, least useful first. The question and the instructions are
# never cut. Each cut leaves a one line note, so the model knows something
# was set aside and can open it again.
# ---------------------------------------------------------------------------


class View(BaseModel):
    """Everything the agent has gathered, before it is sized to fit."""

    index: str
    slugs: str
    read: dict[str, str]
    excerpts: list[Excerpt]
    settings: list[Excerpt]
    search_hits: str = ""
    notice: str = ""


def _index_for(index: str, question: str) -> str:
    """The table of contents cut to project headings and pages the question names."""
    wanted = content_stems(question)
    kept = [
        line
        for line in index.splitlines()
        if line.startswith("#") or (line.startswith("- ") and wanted & content_stems(line))
    ]
    return "\n".join(kept) + "\n[table of contents shortened to the pages that match the question]"


def _navigation_text(
    view: View,
    question: str,
    linked: list[str],
    files: list[str],
    steps_left: int,
    page_chars: int,
    keep_excerpts: int,
    short_index: bool,
    max_settings: int,
) -> str:
    excerpts = view.excerpts[-keep_excerpts:] if keep_excerpts else []
    dropped = len(view.excerpts) - len(excerpts)
    opened: list[str] = [view.search_hits] if view.search_hits else []
    opened += [f"=== page {s} ===\n{_strip(b, page_chars)}" for s, b in view.read.items()]
    if dropped:
        opened.append(
            f"[{dropped} older code excerpt(s) set aside to fit the context; open them again"
            " if you need them]"
        )
    opened += [f"=== code {e.citation} ===\n{e.text}" for e in excerpts]
    return NAVIGATE.format(
        question=question,
        index=_index_for(view.index, question) if short_index else view.index,
        slugs=view.slugs,
        read_so_far=", ".join(view.read) or "none",
        linked=", ".join(linked) or "none",
        files="\n".join(f"- {path}" for path in files) or "none yet",
        settings=_render_settings(view.settings[:max_settings]),
        opened=f"{view.notice}\n\n" + "\n\n".join(opened),
        steps_left=steps_left,
    )


def fit_navigation(
    view: View,
    question: str,
    linked: list[str],
    files: list[str],
    steps_left: int,
    limits: Limits,
) -> tuple[str, str]:
    """The navigation prompt, shrunk until it fits. Returns it and what was cut."""
    everything = len(view.excerpts)
    # each level gives up more, least useful first
    levels = [
        ("", limits.page_chars, everything, False, MAX_SETTINGS_SHOWN),
        ("older code set aside", limits.page_chars, 2, False, MAX_SETTINGS_SHOWN),
        ("only the newest code kept", limits.page_chars, 1, False, MAX_SETTINGS_SHOWN),
        ("table of contents shortened", limits.page_chars, 1, True, MAX_SETTINGS_SHOWN),
        ("pages shortened", 600, 1, True, 12),
        ("pages reduced to their opening", 200, 1, True, 6),
    ]
    for label, page_chars, keep, short, settings in levels:
        prompt = _navigation_text(
            view, question, linked, files, steps_left, page_chars, keep, short, settings
        )
        if estimate_tokens(prompt) <= limits.budget_tokens:
            return prompt, label
    return _hard_cut(prompt, limits.budget_tokens), "cut to the context window"


def fit_answer(
    question: str,
    pages: dict[str, str],
    excerpts: list[Excerpt],
    settings: list[Excerpt],
    limits: Limits,
) -> tuple[str, str]:
    """The answer prompt, shrunk the same way: older code first, then pages."""
    levels = [
        ("", 6_000 if limits.page_chars == PAGE_VIEW_CHARS else limits.page_chars, len(excerpts)),
        ("older code set aside", 6_000, 3),
        ("pages shortened", 2_000, 2),
        ("pages shortened further", 600, 1),
    ]
    for label, page_chars, keep in levels:
        kept = excerpts[-keep:] if keep else []
        body = "\n\n".join(
            f"=== {slug} ===\n{_strip(text, page_chars)}" for slug, text in pages.items()
        )
        code = "\n\n".join(f"=== {e.citation} ===\n{e.text}" for e in kept)
        if settings:
            code += "\n\n" + _render_settings(settings)
        prompt = ANSWER.format(question=question, pages=body, code=code)
        if estimate_tokens(prompt) <= limits.budget_tokens:
            return prompt, label
    return _hard_cut(prompt, limits.budget_tokens), "cut to the context window"


def _hard_cut(prompt: str, budget_tokens: int) -> str:
    """Last resort: keep the start (question, instructions) and the end (the
    choice to make), and cut the middle, where the gathered material is."""
    limit = int(budget_tokens * CHARS_PER_TOKEN)
    if len(prompt) <= limit:
        return prompt
    head = prompt[: limit * 2 // 3]
    tail = prompt[-(limit // 3) + 60 :]
    return f"{head}\n[... material cut to fit the context window ...]\n{tail}"


def ask_source(index: object, question: str, client: ModelClient, top_k: int = 6) -> Answer:
    """Answer from source chunks retrieved by similarity, not by navigation.

    The wiki holds distilled descriptions, which is the wrong resolution for a
    question about one file or one function. This path goes to the code.
    """
    hits = index.search(question, top_k=top_k)  # type: ignore[attr-defined]
    if not hits:
        return Answer(text="I could not find an answer: nothing was retrieved.", steps=1)

    excerpts = "\n\n".join(
        f"=== {hit.chunk.citation} ===\n{hit.chunk.text}" for hit in hits
    )
    prose = client.complete(ANSWER_FROM_SOURCE.format(question=question, chunks=excerpts))

    # several chunks can come from one symbol, so the same citation repeats
    citations = list(dict.fromkeys(hit.chunk.citation for hit in hits))

    return Answer(
        text=str(prose).strip() or "I could not find an answer in the source.",
        pages_used=citations,
        steps=1,
        trace=[f"retrieved {len(hits)} chunks"],
    )
