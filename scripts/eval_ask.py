"""Score `quire ask` on questions about quire's own code.

One question at a time misleads: the local model is not deterministic, so a
change can look like a fix by luck. Each case is asked several times and
passes when the answer contains the fact it must state. Every expected fact
was checked by hand against the code.

    uv run python scripts/eval_ask.py <wiki> [--runs 2]
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

from quire.ask import ask
from quire.model import OllamaClient

# (question, any of these strings must appear in the answer, case ignored)
CASES: list[tuple[str, list[str]]] = [
    ("How many steps does the navigation agent get before it must answer?", ["6"]),
    ("What is the most files a wiki page may cover before it is split?", ["7"]),
    ("How many shared commits make two pages related?", ["2"]),
    ("Above how many files is a commit ignored when relating pages?", ["30"]),
    ("Which committers are never treated as people?", ["[bot]", "bot"]),
    ("What happens when the model returns JSON that cannot be parsed?", ["ValueError"]),
    ("Which embedding model is used by default for source retrieval?", ["MiniLM"]),
    ("What is the largest size of one source chunk?", ["4000", "4_000", "4,000"]),
    ("What must two committer names share to be merged?", ["last", "surname"]),
    ("What context size does the Ollama client use by default?", ["8192"]),
]


def contains(text: str, fact: str) -> bool:
    """A number must appear as a whole number: "2" must not pass on "128"."""
    if fact.isdigit():
        return re.search(rf"(?<![\d_]){fact}(?![\d_])", text) is not None
    return fact.lower() in text.lower()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("wiki", type=Path)
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--out", type=Path, default=None)
    args = parser.parse_args()

    client = OllamaClient()
    results = []
    for question, expected in CASES:
        for run in range(args.runs):
            start = time.time()
            answer = ask(args.wiki, question, client)
            ok = any(contains(answer.text, fact) for fact in expected)
            results.append(
                {
                    "question": question,
                    "run": run,
                    "pass": ok,
                    "steps": answer.steps,
                    "seconds": round(time.time() - start, 1),
                    "unverified": answer.unverified,
                    "trace": answer.trace,
                    "answer": answer.text,
                }
            )
            print(f"{'PASS' if ok else 'FAIL'}  {question}  ({answer.steps} steps)", flush=True)

    passed = sum(r["pass"] for r in results)
    unverified = sum(len(r["unverified"]) for r in results)
    print(f"\n{passed}/{len(results)} passed, {unverified} unverified citations")
    if args.out:
        args.out.write_text(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
