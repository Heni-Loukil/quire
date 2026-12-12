"""Command line entry point for quire."""

from __future__ import annotations

import argparse
from pathlib import Path


def _add_model_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--provider",
        choices=("ollama", "anthropic", "gemini", "openai", "claude-code"),
        default="ollama",
        help=(
            "ollama runs locally and keeps private code on this machine; the others send"
            " prompts to a hosted API. openai covers any OpenAI-compatible server;"
            " claude-code uses the Claude Code CLI and the account it is signed in to"
        ),
    )
    parser.add_argument("--model", default=None, help="defaults per provider")
    parser.add_argument("--host", default="http://localhost:11434", help="ollama only")
    parser.add_argument(
        "--num-ctx", type=int, default=8192, dest="num_ctx", help="ollama context size, in tokens"
    )
    parser.add_argument(
        "--base-url", default=None, dest="base_url",
        help="openai provider: the server's URL, e.g. http://localhost:1234/v1 for LM Studio",
    )
    parser.add_argument(
        "--api-key-env", default="OPENAI_API_KEY", dest="api_key_env",
        help="openai provider: the environment variable holding the key",
    )
    parser.add_argument(
        "--context", type=int, default=None,
        help="openai provider: the model's context window in tokens (default 32768)",
    )


def model_mismatch(provider: str, model: str | None) -> str | None:
    """Catch a model named for another backend before any request is made.

    Without this, `--model claude` reaches Ollama and comes back as a fifteen
    line traceback ending in "model 'claude' not found".
    """
    if model is None:
        return None
    family = (
        "anthropic" if model.startswith("claude")
        else "gemini" if model.startswith("gemini")
        else None
    )
    if provider == "ollama" and family:
        return (
            f"{model!r} is a {family} model, but the provider is ollama.\n"
            f"Try: --provider {family} --model {model}"
        )
    if provider == "anthropic" and family != "anthropic":
        return (
            f"{model!r} does not look like an Anthropic model.\n"
            "Anthropic models are named like claude-opus-5-5 or claude-sonnet-5-5."
        )
    if provider == "claude-code" and family != "anthropic" and model not in {
        "opus", "sonnet", "haiku"
    }:
        return f"{model!r} is not a Claude model; try --model opus or --model claude-opus-5-5."
    if provider == "gemini" and family != "gemini":
        return f"{model!r} does not look like a Gemini model (named like gemini-2.5-flash)."
    return None


def _client(args: argparse.Namespace) -> object:
    from quire.model import make_client

    if args.provider == "anthropic":
        return make_client("anthropic", model=args.model)
    if args.provider == "gemini":
        return make_client("gemini", model=args.model)
    if args.provider == "claude-code":
        return make_client("claude-code", model=args.model)
    if args.provider == "openai":
        options: dict[str, object] = {
            "model": args.model, "base_url": args.base_url, "api_key_env": args.api_key_env
        }
        if args.context:
            options["context"] = args.context
        return make_client("openai", **options)
    return make_client(
        "ollama",
        host=args.host,
        model=args.model or "qwen3:8b",
        num_ctx=args.num_ctx,
    )


def _build(args: argparse.Namespace) -> int:
    if not args.folder.is_dir():
        print(f"not a directory: {args.folder}")
        return 1

    problem = model_mismatch(args.provider, args.model)
    if problem:
        print(problem)
        return 2

    overrides: dict[str, str] | None = None
    if args.identities is not None:
        if not args.identities.is_file():
            print(f"no identities file at {args.identities}")
            return 1
        from quire.identities import load_overrides

        overrides = load_overrides(args.identities)

    from quire.pipeline import build as run_build

    run_build(
        args.folder,
        args.out,
        _client(args),  # type: ignore[arg-type]
        # flushed line by line: a build takes minutes, and its progress must
        # show live even when the output goes to a pipe or a log file
        report=lambda line: print(line, flush=True),
        identity_overrides=overrides,
        suggest=args.suggest_links,
        full=args.full,
    )
    return 0


def _sync(args: argparse.Namespace) -> int:
    """Bring a wiki up to date with the folder it was built from."""
    from quire.assemble import built_from

    source = built_from(args.wiki)
    if source is None:
        print(f"{args.wiki} does not record where it was built from;"
              f" run `quire build <folder> --out {args.wiki}` once")
        return 1
    if not Path(source).is_dir():
        print(f"{source}, the folder this wiki was built from, no longer exists")
        return 1
    args.folder = Path(source)
    args.out = args.wiki
    return _build(args)


def _index(args: argparse.Namespace) -> int:
    if not args.folder.is_dir():
        print(f"not a directory: {args.folder}")
        return 1

    from quire.vector import SentenceTransformerEmbedder, index_repos

    stored = index_repos(args.folder, args.db, SentenceTransformerEmbedder(args.embedder))
    print(f"indexed {stored} chunks into {args.db}")
    return 0


def _ask_source(args: argparse.Namespace) -> int:
    if not args.db.is_dir():
        print(f"no index at {args.db}; run `quire index` first")
        return 1

    from quire.ask import ask_source
    from quire.vector import SentenceTransformerEmbedder, VectorIndex

    index = VectorIndex(args.db, SentenceTransformerEmbedder(args.embedder))
    answer = ask_source(index, args.question, _client(args), top_k=args.top_k)  # type: ignore[arg-type]

    if args.trace:
        for step in answer.trace:
            print(f"  . {step}")
        print()
    print(answer.text)
    if answer.pages_used:
        print()
        print("sources: " + ", ".join(answer.pages_used))
    return 0


def _ask(args: argparse.Namespace) -> int:
    if args.retrieval == "source":
        return _ask_source(args)

    if not (args.wiki / "index.md").is_file():
        print(f"no wiki at {args.wiki}; run `quire build` first")
        return 1

    problem = model_mismatch(args.provider, args.model)
    if problem:
        print(problem)
        return 2

    from quire.ask import ask

    repos = None
    if args.repos is not None:
        # repositories moved since the build: look for each one by name here
        repos = {child.name: child for child in args.repos.iterdir() if child.is_dir()}
    else:
        from quire.ask import load_repos

        missing = [name for name, path in load_repos(args.wiki).items() if not path.is_dir()]
        if missing:
            # without this the agent answers from the wiki alone and the user
            # never learns that the code was out of reach
            print(
                f"warning: source code not found for {', '.join(missing)}; answers will "
                "come from the wiki only. Pass --repos <folder> if the repositories moved.\n"
            )

    answer = ask(args.wiki, args.question, _client(args), repos=repos)  # type: ignore[arg-type]

    if args.trace:
        for step in answer.trace:
            print(f"  . {step}")
        print()
    print(answer.text)
    if answer.pages_used:
        print()
        print("pages: " + ", ".join(answer.pages_used))
    if answer.code_used:
        print("code:  " + ", ".join(answer.code_used))
    if answer.unverified:
        print()
        print("warning: these citations point to lines that were never opened:")
        for citation in answer.unverified:
            print(f"  - {citation}")
    return 0


def _view(args: argparse.Namespace) -> int:
    if not (args.wiki / "concepts").is_dir():
        print(f"no wiki at {args.wiki}; run `quire build` first")
        return 1

    from quire.viewer import write_viewer

    page = write_viewer(args.wiki)
    print(f"graph written to {page}")
    if not args.no_open:
        import webbrowser

        # a missing browser is not an error: the file is written either way
        if not webbrowser.open(page.resolve().as_uri()):
            print("open it in any browser; it needs no server and no network")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="quire")
    sub = parser.add_subparsers(dest="command")

    build = sub.add_parser("build", help="build a wiki from a folder of repositories")
    build.add_argument("folder", type=Path)
    build.add_argument("--out", type=Path, default=Path("./wiki"))
    build.add_argument(
        "--identities",
        type=Path,
        default=None,
        help="TOML file of known name variants, settled before any model is asked",
    )
    build.add_argument(
        "--full", action="store_true",
        help="rebuild every repository, not only new and changed ones",
    )
    build.add_argument(
        "--suggest-links",
        action="store_true",
        dest="suggest_links",
        help="one extra model call per page to find links plain matching misses",
    )
    _add_model_arguments(build)

    indexer = sub.add_parser("index", help="embed repository source files for retrieval")
    indexer.add_argument("folder", type=Path)
    indexer.add_argument("--db", type=Path, default=Path("./qdrant_data"))
    indexer.add_argument("--embedder", default="all-MiniLM-L6-v2")

    query = sub.add_parser("ask", help="ask a question about a generated wiki")
    query.add_argument("question")
    query.add_argument("--wiki", type=Path, default=Path("./wiki"))
    query.add_argument(
        "--retrieval",
        choices=("navigation", "source"),
        default="navigation",
        help="navigation reads the wiki; source retrieves code chunks from the index",
    )
    query.add_argument("--db", type=Path, default=Path("./qdrant_data"))
    query.add_argument("--embedder", default="all-MiniLM-L6-v2")
    query.add_argument("--top-k", type=int, default=6, dest="top_k")
    query.add_argument("--trace", action="store_true", help="show the navigation steps")
    query.add_argument(
        "--repos",
        type=Path,
        default=None,
        help="folder holding the repositories, if they moved since the build",
    )
    _add_model_arguments(query)

    syncer = sub.add_parser(
        "sync", help="update a wiki: add new repositories, refresh changed ones"
    )
    syncer.add_argument("--wiki", type=Path, default=Path("./wiki"))
    syncer.add_argument("--full", action="store_true", help="rebuild every repository")
    syncer.add_argument("--suggest-links", action="store_true", dest="suggest_links")
    syncer.add_argument("--identities", type=Path, default=None)
    _add_model_arguments(syncer)

    viewer = sub.add_parser("view", help="write graph.html for a wiki and open it")
    viewer.add_argument("--wiki", type=Path, default=Path("./wiki"))
    viewer.add_argument(
        "--no-open", action="store_true", dest="no_open", help="write the file only"
    )

    args = parser.parse_args(argv)
    try:
        return _dispatch(args, parser)
    except ModuleNotFoundError as error:
        extra = {"anthropic": "cloud", "google": "gemini", "openai": "openai"}.get(
            (error.name or "").split(".")[0]
        )
        if extra is None:
            raise
        print(f"this provider needs an optional extra: uv tool install 'quire[{extra}]'")
        return 4
    except ValueError as error:
        if "needs --model" not in str(error):
            raise
        print(error)
        return 2
    except FileNotFoundError as error:
        if "claude-code provider" not in str(error):
            raise
        print(error)
        return 4
    except ConnectionError as error:
        # a bare traceback buries the one sentence that matters
        print(f"cannot reach the model server: {error}")
        print("Start Ollama (https://ollama.com), or pass --host if it runs elsewhere.")
        return 3


def _dispatch(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    if args.command == "build":
        return _build(args)
    if args.command == "index":
        return _index(args)
    if args.command == "ask":
        return _ask(args)
    if args.command == "view":
        return _view(args)
    if args.command == "sync":
        return _sync(args)

    parser.print_usage()
    return 2
