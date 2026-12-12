# quire

> **quire**: a gathering of pages, folded and sewn together into a book.

[![ci](https://github.com/Heni-Loukil/quire/actions/workflows/ci.yml/badge.svg)](https://github.com/Heni-Loukil/quire/actions/workflows/ci.yml)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776AB?logo=python&logoColor=white)
![License: MIT](https://img.shields.io/badge/license-MIT-green)
![Runs locally](https://img.shields.io/badge/LLM-local_with_Ollama-000000?logo=ollama&logoColor=white)

Point quire at a folder of git repositories. It reads the code and the git
history, writes an interlinked Markdown wiki, and draws a knowledge graph of
**what was built, by whom, and where the same idea was built again**. Then you
can ask it questions, and it answers by walking from the wiki down to the
exact lines of code, with citations it has checked.

![The graph of quire's own code](docs/graph.png)

- **A wiki of every project**: one page per idea (not per file), written from
  the source, linked to the pages it imports, changes with and mentions.
  Plain Markdown, so it also opens as an [Obsidian](https://obsidian.md) vault.
- **Who built what, from git**: authors come from history, never from the
  model. Name variants of one person are merged; the concepts only one person
  has touched are flagged.
- **"I built this before, but where?"**: the same idea in two projects is
  linked across them.
- **Answers you can check**: every `file:line` in an answer is verified
  against the lines the agent really opened.
- **Local first**: runs on a laptop GPU with [Ollama](https://ollama.com), so
  your code never leaves the machine. Claude, Gemini and any OpenAI-compatible
  server work too.

Other LLM wiki tools take documents as input. Quire takes **repositories**,
and treats git history as a source of facts.

## Quick start

```bash
# 1. install quire (needs uv: https://docs.astral.sh/uv/)
uv tool install git+https://github.com/Heni-Loukil/quire

# 2. install Ollama (https://ollama.com/download) and get a model
ollama pull qwen3:8b

# 3. build a wiki of every repository in a folder
cd ~/projects
quire build . --out wiki

# 4. look at it, ask it, keep it up to date
quire view                                   # opens wiki/graph.html
quire ask "How do we handle PDF extraction?"
quire sync                                   # after new commits or a new repo
```

## Installation

**You need**: `git`, Python 3.12 or newer, and
[uv](https://docs.astral.sh/uv/getting-started/installation/). uv installs
quire in its own isolated environment and puts a `quire` command on your
PATH, so it works from any folder.

```bash
uv tool install git+https://github.com/Heni-Loukil/quire
quire --help
```

Other ways:

```bash
# try it once, without installing
uvx --from git+https://github.com/Heni-Loukil/quire quire build . --out wiki

# from a clone, to change the code
git clone https://github.com/Heni-Loukil/quire && cd quire
uv sync --extra dev
uv run quire --help
```

Optional extras add a provider or a feature, and are installed only if you
ask for them:

| Extra | Adds | Install |
|---|---|---|
| `cloud` | Claude through the Anthropic API | `uv tool install "quire[cloud] @ git+https://github.com/Heni-Loukil/quire"` |
| `gemini` | Google Gemini | same, with `quire[gemini]` |
| `openai` | any OpenAI-compatible server | same, with `quire[openai]` |
| `vector` | `quire index`: code search by meaning | same, with `quire[vector]` (pulls PyTorch, large) |

To update or remove it: `uv tool upgrade quire`, `uv tool uninstall quire`.

## Setting up the local model (Ollama)

Quire uses Ollama by default: the model runs on your machine and nothing is
sent anywhere.

1. **Install Ollama.** On Linux and WSL:
   `curl -fsSL https://ollama.com/install.sh | sh`. On macOS and Windows,
   use the installer from [ollama.com/download](https://ollama.com/download).
2. **Download the model** quire was tuned on (about 5 GB):
   ```bash
   ollama pull qwen3:8b
   ```
3. **Check it runs on your GPU**: start a build, and in another terminal run
   `ollama ps`. The `PROCESSOR` column should say `100% GPU`. If part of the
   model runs on the CPU, everything still works, only slower.

**Choosing the context size.** `--num-ctx` (default 8192 tokens) is how much
text the model reads at once, and it costs GPU memory. 8192 fits qwen3 8B on
an 8 GB GPU. With more memory, raise it (`--num-ctx 16384`, up to the 40960
qwen3 8B supports) or use a larger model (`--model qwen3:14b`). Quire sizes
every prompt to the window in use, so a small window never silently loses
the question.

**Ollama on another machine**, or on Windows while quire runs in WSL: pass
its address, for example `--host http://192.168.1.20:11434`.

## Using quire

### Build a wiki

```bash
quire build ~/projects --out ~/wikis/work
```

Quire reads every **direct subfolder that is a git repository** (`notes/`
without a `.git` is skipped). A build prints its progress:

```
found 4 repositories
141 committer names resolved to 114 people
repo-a: building
repo-a: 15 pages
  [1/15] context-compression
  ...
3 ideas found again in another project
wiki written to /home/me/wikis/work
open /home/me/wikis/work/graph.html in a browser to explore the graph
```

Time is mostly the model writing pages: on an 8 GB laptop GPU, about 2
minutes for a repository of 35 files, about 7 minutes for five small
repositories with `--suggest-links`.

One wiki folder holds the wiki of one folder of repositories: building a
different folder into the same `--out` is refused rather than overwriting it.

### See the graph

```bash
quire view --wiki ~/wikis/work
```

`graph.html` is a single file that opens in any browser, offline.

- **Click** a node: the camera glides to it and a panel shows its summary,
  authors, source files, and what it imports, changes with and mentions.
  **Esc** zooms back out.
- **People**: what someone worked on, in which projects, and what only they
  have touched.
- **Knowledge risk**: rings the concepts only one person has worked on.
- **Same idea elsewhere**: faint rose lines join pages that describe the same
  idea in different projects; **Group similar ideas** draws each set as one node.
- **Filters** per node and link type, search with `/`, light and dark themes.
  Hide the concepts to get a people and projects overview.
- Link to a node or a view: `graph.html#c:repo/slug`, `graph.html?view=overview`.

The first picture is laid out for reading: each project gets its own area,
crossing lines are reduced, and labels are kept apart. On five real
repositories: crossing lines 508 to 296, overlapping labels 8 to 0, in 0.2 s.

### Ask questions

```bash
quire ask "How many steps does the navigation agent get?" --wiki ~/wikis/work --trace
```

```
  . read ['wiki-navigation']
  . answer challenged: no code opened
  . code src/quire/ask.py -> src/quire/ask.py:1-33
  . answer

The navigation agent is limited to a maximum of 6 steps, as defined by
`MAX_STEPS = 6` (src/quire/ask.py:31).

pages: wiki-navigation
code:  src/quire/ask.py:1-33
```

`--trace` shows the steps. Without it you see the answer and its sources. A
citation to lines the agent never opened is printed as a warning.

### Keep it up to date

```bash
quire sync --wiki ~/wikis/work
```

`sync` remembers which folder the wiki came from. A repository whose
branches have not moved keeps its pages with no model call; a new or changed
one is written again; a removed one leaves the wiki. People, links and the
graph are recomputed every time, which is what connects a new project to the
others. Measured: a sync with nothing new takes 0.25 s; adding a project
costs only that project's pages (33 s for a small one).

Only commits count: uncommitted edits do not trigger a rebuild. Use `--full`
to rebuild everything, for example after changing models.

## Commands

| Command | What it does |
|---|---|
| `quire build <folder>` | Build or update the wiki of a folder of repositories |
| `quire sync` | Update a wiki from the folder it was built from |
| `quire view` | Write `graph.html` for a wiki and open it |
| `quire ask "<question>"` | Answer a question from the wiki and the code |
| `quire index <folder>` | Embed source code for `ask --retrieval source` (needs `quire[vector]`) |

**`build`** and **`sync`**

| Option | Default | Meaning |
|---|---|---|
| `--out` (build) / `--wiki` (sync) | `./wiki` | The wiki folder |
| `--full` | off | Rebuild every repository, not only new and changed ones |
| `--suggest-links` | off | One extra model call per page to find links plain matching misses; each one is verified |
| `--identities FILE` | none | A TOML file of known name variants (see below) |

**`ask`**

| Option | Default | Meaning |
|---|---|---|
| `--wiki` | `./wiki` | The wiki to read |
| `--trace` | off | Print each step the agent took |
| `--repos FOLDER` | from the wiki | Where the repositories are, if they moved since the build |
| `--retrieval navigation\|source` | `navigation` | Walk the wiki, or search code by meaning (after `quire index`) |

**`view`**: `--wiki` (default `./wiki`), `--no-open` to write the file only.

**Model options**, on every command that calls a model:

| Option | Default | Meaning |
|---|---|---|
| `--provider` | `ollama` | `ollama`, `anthropic`, `gemini`, `openai` or `claude-code` |
| `--model` | per provider | e.g. `qwen3:14b`, `claude-opus-5-5`, `gemini-2.5-pro` |
| `--host` | `http://localhost:11434` | Where Ollama runs |
| `--num-ctx` | `8192` | Ollama context size, in tokens |
| `--base-url` | none | `openai` provider: the server's URL |
| `--api-key-env` | `OPENAI_API_KEY` | `openai` provider: the variable holding the key |
| `--context` | `32768` | `openai` provider: the model's context window |

## Other models

| Provider | Install | Credentials | Context window |
|---|---|---|---|
| `ollama` (default) | built in | none, runs locally | `--num-ctx`, capped by the model |
| `anthropic` | `quire[cloud]` | `ant auth login`, or `ANTHROPIC_API_KEY` | read from the Models API |
| `claude-code` | Claude Code installed | the account Claude Code is signed in to | 1M tokens |
| `gemini` | `quire[gemini]` | `GEMINI_API_KEY` | read from the Gemini API |
| `openai` | `quire[openai]` | `OPENAI_API_KEY`, or `--api-key-env` | `--context` |

```bash
quire build . --provider anthropic                        # claude-opus-5-5 by default
quire ask "..." --provider claude-code                    # your Claude Code login, no API key
quire build . --provider gemini --model gemini-2.5-pro
quire ask "..." --provider openai --base-url http://localhost:1234/v1 --model qwen3-14b --context 32768
```

`openai` covers any server that speaks the OpenAI chat API: OpenAI, Mistral,
Groq, OpenRouter, or a local vLLM, LM Studio or llama.cpp server.
`claude-code` runs `claude -p` with no tools, in an empty folder, without
saving a session, and uses your Claude Code account's usage.

Every provider except Ollama sends your code to that provider. A larger
model reads whole files instead of excerpts, and writes better pages.

## People and identities

One person commits under several names. Quire settles them in order, from
the most reliable evidence to the least:

1. your `--identities` file, if you give one;
2. the repository's `.mailmap`, git's own list of name variants;
3. the same email address;
4. spelling rules: case, separators, `Last, First`, markers like `[External]`,
   enterprise account suffixes like `jane-doe_acme`, names written without spaces;
5. the model, only for the names left that share a last name, and every merge
   it proposes is rejected unless the last names match.

On 141 real committer spellings across four repositories, the rules alone
found 114 people; two names were left for the model. Bots (`name[bot]`,
`name-bot`) never become people.

A hand-written file settles names for good:

```toml
# people.toml
[people]
"Ada Lovelace" = ["ada", "a.lovelace", "ada-l_acme"]
```

```bash
quire build . --identities people.toml
```

## What a build writes

```
wiki/
  index.md                 every page with its one-line summary
  concepts/<repo>/*.md     one page per idea: frontmatter, prose, Related section
  people/*.md              what each person worked on, by project
  projects/*.md            a project's pages and contributors
  graph.json               nodes and edges, for other tools
  graph.html               the graph viewer
  quire.json               where the repositories live, and what the last build saw
```

Concept pages carry `title`, `summary`, `sources`, `aliases` and `authors`
in their frontmatter, which Obsidian shows as properties. Open the `wiki/`
folder as an Obsidian vault for its own graph view, backlinks and search.
Quire only ever deletes files it wrote itself, so your own notes in the same
folder are safe.

## How it works

```
repos ──► git facts ──► outline ──► pages ──► links ──► wiki + graph
          (no model)    (model)     (model)   (facts + checked model)
```

1. **Git facts.** Authors, emails, the files each person touched and the
   files each commit changed, read from every branch. No model.
2. **Identities**, as above.
3. **Outline.** The model proposes pages, each an idea with the files behind
   it. Code repairs mistyped paths, covers files the model forgot, and splits
   pages that cover too many files.
4. **Pages.** One page per idea, written from its source files, sized to the
   model's context window. Authors are joined from git.
5. **Links**, all checked:
   - **Mentions**: a page names another page of the same project by title or
     alias, in any of its word forms.
   - **Imports** (from the Python AST) and **changed together** (files
     modified in the same commits, from git), listed in a Related section
     with the reason.
   - **Suggested** (`--suggest-links`): kept only if the phrase is in the
     text and shares a meaningful word with its target.
   - **Same idea elsewhere**: candidates from TF-IDF over titles, aliases and
     summaries, judged by the model in one call, verdicts remembered. On five
     real repositories, four candidates went to qwen3 8B; it kept the two real
     pairs and rejected the two false ones.

**Asking** is a small agent: it reads pages, follows links, searches the
wiki and the code, and opens the files a page lists, a whole file if short,
one function at a time if long. It sees every constant and default argument
of those files with its line number. It may only open files a page or a
search pointed to, and each prompt is fitted to the model's window before it
is sent.

## Design rule

**Git and the file system give facts. The model gives judgment. Code checks
every model answer.** Each guard exists because of a real failure:

| Failure seen | Guard |
|---|---|
| The model merged all 11 committers into one person | A merge needs matching last names |
| The outline cited files that do not exist | Paths are repaired or the page is dropped |
| The first outline forgot 12 of 78 files | A second pass covers exactly the missing ones |
| An alias "main" linked every page saying "maintaining" | Only real word endings may follow a stem |
| A suggested link pointed to the wrong page | The phrase must share a meaningful word with its target |
| The word "wiki" made unrelated pages look related | Words found in many pages do not count as evidence |
| The agent wanted the code but sent the wrong action | A file path with no new page means "open the code" |
| The agent answered from a summary without checking | It is challenged once to open the code |
| A model reply ran for 280 seconds inside a JSON string | Decisions hold no prose, and output length is capped |
| A file was cut by line numbers, and the agent concluded the rest did not exist | Files that do not fit open as an outline of functions |
| A rule lived in a file whose page never mentioned it | Search covers the source code |
| The model copied the prompt's example query, five times | No copyable example; a repeated search is pointed out |
| Ollama drops the start of an over-long prompt, where the question is (found in review, before it hit) | Every prompt is measured and shrunk, never the question |
| A rebuild into another folder's wiki replaced it | One wiki folder belongs to one source folder |

## Evaluation

`scripts/eval_ask.py` asks 10 questions about quire's own code, twice each,
with qwen3 8B, and checks that the answer states the fact found by hand in
the code. One question at a time misleads: the model is not deterministic,
so a change can look like a fix by luck.

| Version | Score | Change |
|---|---|---|
| 1 | 9/20 | Baseline: pages, then source files, with checked citations |
| 2 | 13/20 | Constants and default arguments listed from the AST |
| 3 | 12/20 | Seed code search with the question's words, shown as code |
| 4 | 6/20 | The same seed, shown only as pointers |
| 5 | 16/20 | Seed removed; code abbreviations (ctx, max, num) mapped |
| 6 | **17/20** | Prompts fitted to the context window (did not trigger on this small wiki) |

Versions 3 and 4 stay in the table on purpose: lines that only shared words
with the question looked like evidence, and the agent once answered "128
steps" from an unrelated batch size. Noisy context is worse than none. In
every version the failures were misses ("the code does not say"), not
invented values.

## Limitations

- **Best on Python.** Imports, constants and code chunking read the Python
  AST. Other languages get the wiki, the people graph and co-change links,
  but fewer code links.
- **Tested for real** with Ollama (qwen3 8B) for everything, and with Claude
  Code for questions. The `anthropic`, `gemini` and `openai` providers are
  implemented against their SDKs but have not been run against the live
  services yet: treat them as experimental.
- **Authorship is "touched the files"**, not "understands them": a one-line
  fix counts, setup work outside the pages does not show. Read the knowledge
  risk view as a hint.
- **A folder of repositories, one level deep**: a single repository is built
  from its parent folder.

## Privacy

With Ollama, nothing leaves your machine. With any other provider, the code
quire reads is sent to that provider. A wiki contains summaries of your code
and the names of its authors: keep the wiki of private code private.

## Development

```bash
git clone https://github.com/Heni-Loukil/quire && cd quire
uv sync --extra dev
uv run pytest            # offline, with a fake model, about 2 seconds
uv run ruff check .
uv run mypy src tests
```

CI runs the same three checks on Python 3.12 and 3.13 for every push.

## License

[MIT](LICENSE)
