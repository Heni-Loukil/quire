"""The only place quire talks to a language model.

Two backends implement one protocol: a local Ollama model, and the Anthropic
API for anyone without a GPU. Local is the default, and it is the only one
that should ever see private code.

Everything else depends on the ModelClient protocol, never on Ollama, so
tests can swap in FakeClient and run offline in milliseconds.
"""

from __future__ import annotations

import json
from typing import Protocol

from pydantic import BaseModel

# A deliberately pessimistic rate: English prose runs near 4 characters per
# token, code and identifiers nearer 3. Underestimating the count is the
# failure that matters, because an over-long prompt is cut silently.
CHARS_PER_TOKEN = 3.0


def estimate_tokens(text: str) -> int:
    """A provider-free token estimate, on the safe side."""
    return int(len(text) / CHARS_PER_TOKEN) + 1


class ModelClient(Protocol):
    """What every backend offers: a completion, and the size of its window.

    ``context_tokens`` is the whole window the model reads, prompt and reply
    together; ``output_tokens`` is what one reply may use of it. Prompts are
    sized from these, so a 1M-token model is never squeezed into the budget
    of an 8k local one, and a local one is never sent what it cannot hold.
    """

    @property
    def context_tokens(self) -> int: ...

    @property
    def output_tokens(self) -> int: ...

    def complete(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel: ...


def prompt_budget(client: ModelClient, margin: float = 0.9) -> int:
    """Tokens a prompt may use: the window, minus the reply, minus a margin."""
    return int((client.context_tokens - client.output_tokens) * margin)


class FakeClient:
    """Test double. Returns queued responses, records prompts, never uses the network."""

    def __init__(
        self, responses: list[str], context_tokens: int = 1_000_000, output_tokens: int = 1024
    ) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []
        self.context_tokens = context_tokens
        self.output_tokens = output_tokens

    def complete(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel:
        self.prompts.append(prompt)
        raw = self._responses.pop(0)
        return schema.model_validate_json(raw) if schema else raw


class OllamaClient:
    """Local Ollama.

    think=False matters: Qwen3 emits hidden reasoning by default, which
    costs hundreds of tokens per call and corrupts JSON output.
    """

    def __init__(
        self,
        host: str = "http://localhost:11434",
        model: str = "qwen3:8b",
        num_ctx: int = 8192,
        temperature: float = 0.2,
        num_predict: int = 1024,
    ) -> None:
        from ollama import Client

        self._client = Client(host=host)
        self._model = model
        # num_predict is not a nicety: Ollama defaults to unlimited output, and
        # a model that falls into a repetition loop inside a JSON string will
        # then generate until the context fills and keep going as it shifts.
        # One call was still running after 280 seconds without this cap.
        self._options = {
            "num_ctx": num_ctx,
            "temperature": temperature,
            "num_predict": num_predict,
        }
        self._num_ctx = num_ctx
        self.output_tokens = num_predict
        self._window: int | None = None

    @property
    def context_tokens(self) -> int:
        """The window really in use: the num_ctx asked for, capped by the model.

        Ollama allocates num_ctx, not the model's maximum (qwen3:8b supports
        40,960 tokens; quire asks for 8,192 to fit an 8 GB GPU), and it drops
        the start of a prompt that does not fit without saying so.
        """
        if self._window is None:
            window = self._num_ctx
            try:
                info = self._client.show(self._model).modelinfo or {}
                limits = [int(v) for k, v in info.items() if k.endswith(".context_length")]
                if limits:
                    window = min(window, *limits)
            except Exception:
                pass
            self._window = window
        return self._window

    def complete(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel:
        response = self._client.chat(
            model=self._model,
            messages=[{"role": "user", "content": prompt}],
            options=self._options,
            format=schema.model_json_schema() if schema else None,
            think=False,
        )
        content = response.message.content or ""
        if schema is None:
            return content
        try:
            return schema.model_validate(json.loads(content))
        except (json.JSONDecodeError, ValueError) as error:
            # truncated output is the usual cause: a capped generation cut a
            # string mid token, so say so rather than raising a bare decode error
            raise ValueError(f"model returned unparseable JSON: {content[:200]!r}") from error

def _json_payload(text: str) -> str:
    """Pull the JSON object out of a reply that may be wrapped in prose or fences."""
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("```")[1]
        cleaned = cleaned.removeprefix("json").strip()

    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start == -1 or end == -1:
        raise ValueError(f"no JSON object in model reply: {text[:200]!r}")
    return cleaned[start : end + 1]


DEFAULT_CLAUDE = "claude-opus-5-5"


class AnthropicClient:
    """Claude via the Anthropic API, for machines without a GPU.

    Never point this at private code: unlike the local backend, every prompt
    leaves the machine. Credentials come from the environment the SDK reads:
    ``ant auth login`` or ``ANTHROPIC_API_KEY``.
    """

    def __init__(self, model: str = DEFAULT_CLAUDE, max_tokens: int = 16_000) -> None:
        import anthropic

        self._client = anthropic.Anthropic()
        self._model = model
        self.output_tokens = max_tokens
        self._window: int | None = None

    @property
    def context_tokens(self) -> int:
        """Asked of the Models API, which reports each model's input limit."""
        if self._window is None:
            try:
                info = self._client.models.retrieve(self._model)
                self._window = int(getattr(info, "max_input_tokens", 0) or 0) or 200_000
            except Exception:
                self._window = 200_000
        return self._window

    def complete(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel:
        content = prompt
        if schema is not None:
            content = (
                f"{prompt}\n\nReply with a single JSON object and nothing else. "
                f"It must match this schema:\n{json.dumps(schema.model_json_schema())}"
            )

        # server-side fallbacks: if a safety classifier declines, the API reruns
        # the request on a fallback model inside the same call
        response = self._client.beta.messages.create(
            model=self._model,
            max_tokens=self.output_tokens,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": content}],
        )
        if response.stop_reason == "refusal":
            raise RuntimeError(f"the model declined this request ({self._model})")
        text = "".join(block.text for block in response.content if block.type == "text")

        if schema is None:
            return text
        return schema.model_validate_json(_json_payload(text))


DEFAULT_GEMINI = "gemini-2.5-flash"


class GeminiClient:
    """Google Gemini, with its API key in ``GEMINI_API_KEY``.

    Prompts leave the machine, as with every hosted backend.
    """

    def __init__(self, model: str = DEFAULT_GEMINI, max_tokens: int = 8_192) -> None:
        from google import genai

        self._client = genai.Client()
        self._model = model
        self.output_tokens = max_tokens
        self._window: int | None = None

    @property
    def context_tokens(self) -> int:
        if self._window is None:
            try:
                info = self._client.models.get(model=self._model)
                self._window = int(getattr(info, "input_token_limit", 0) or 0) or 128_000
            except Exception:
                self._window = 128_000
        return self._window

    def complete(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel:
        from google.genai import types

        config = types.GenerateContentConfig(max_output_tokens=self.output_tokens)
        if schema is not None:
            config.response_mime_type = "application/json"
            config.response_schema = schema
        response = self._client.models.generate_content(
            model=self._model, contents=prompt, config=config
        )
        text = response.text or ""
        if schema is None:
            return text
        return schema.model_validate_json(_json_payload(text))


class OpenAICompatibleClient:
    """Any server speaking the OpenAI chat API: OpenAI itself, or Mistral,
    Groq, OpenRouter, vLLM, LM Studio, llama.cpp, and many more, by base URL.

    That API does not report a context window, so it is given with --context.
    """

    def __init__(
        self,
        model: str,
        base_url: str | None = None,
        api_key_env: str = "OPENAI_API_KEY",
        context: int = 32_768,
        max_tokens: int = 4_096,
    ) -> None:
        import os

        from openai import OpenAI

        # local servers accept any key; hosted ones read theirs from the environment
        key = os.environ.get(api_key_env) or ("not-needed" if base_url else None)
        self._client = OpenAI(base_url=base_url, api_key=key)
        self._model = model
        self._local = base_url is not None
        self.context_tokens = context
        self.output_tokens = max_tokens

    def complete(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel:
        from openai import omit

        content = prompt
        if schema is not None:
            content = (
                f"{prompt}\n\nReply with a single JSON object and nothing else. "
                f"It must match this schema:\n{json.dumps(schema.model_json_schema())}"
            )
        # OpenAI's newer models take max_completion_tokens; most other servers
        # still take only max_tokens
        response = self._client.chat.completions.create(
            model=self._model,
            messages=[{"role": "user", "content": content}],
            response_format={"type": "json_object"} if schema is not None else omit,
            max_tokens=self.output_tokens if self._local else omit,
            max_completion_tokens=omit if self._local else self.output_tokens,
        )
        text = response.choices[0].message.content or ""
        if schema is None:
            return text
        return schema.model_validate_json(_json_payload(text))


CLAUDE_CODE_SYSTEM = (
    "You are the language model behind quire, a tool that documents code. "
    "Follow the user's instructions exactly."
)


class ClaudeCodeClient:
    """The Claude Code CLI as a model, with the login it already has.

    ``claude -p`` answers one prompt and exits. It runs with no tools, so it
    can only reply, never read or change files; in an empty folder, so no
    project instructions are picked up; and without saving a session. No API
    key is needed: it uses whatever account Claude Code is signed in to, and
    the usage counts against that account. As with every hosted backend,
    prompts leave the machine.

    Each call starts a process (a few seconds) and carries Claude Code's own
    setup, about 13,000 tokens, which the cache makes cheap after the first.
    """

    def __init__(
        self, model: str | None = None, binary: str = "claude", timeout: int = 600
    ) -> None:
        import shutil

        found = shutil.which(binary)
        if found is None:
            raise FileNotFoundError(
                "the claude-code provider needs Claude Code: https://claude.com/claude-code"
            )
        self._binary = found
        self._model = model
        self._timeout = timeout
        self.output_tokens = 16_000
        # current Claude models read 1M tokens; an unrecognised name gets the
        # smaller window, which errs on the safe side
        current = model is None or model in {"opus", "sonnet", "haiku"} or any(
            model.startswith(prefix) for prefix in ("claude-opus-5", "claude-sonnet-5",
                                                    "claude-haiku-5", "claude-fable-5")
        )
        self.context_tokens = 1_000_000 if current else 200_000

    def complete(self, prompt: str, schema: type[BaseModel] | None = None) -> str | BaseModel:
        import subprocess
        import tempfile

        command = [
            self._binary, "-p",
            "--output-format", "json",
            "--tools", "",
            "--no-session-persistence",
            "--system-prompt", CLAUDE_CODE_SYSTEM,
        ]
        if self._model:
            command += ["--model", self._model]
        if schema is not None:
            command += ["--json-schema", json.dumps(schema.model_json_schema())]

        with tempfile.TemporaryDirectory() as empty:
            # the prompt goes through stdin: a long one would overflow argv
            result = subprocess.run(
                command, input=prompt, capture_output=True, text=True,
                cwd=empty, timeout=self._timeout, check=False,
            )
        try:
            reply = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            detail = (result.stderr or result.stdout).strip()[:300]
            raise RuntimeError(f"claude -p failed: {detail}") from error
        if reply.get("is_error"):
            raise RuntimeError(f"claude -p failed: {str(reply.get('result'))[:300]}")

        if schema is None:
            return str(reply.get("result", ""))
        structured = reply.get("structured_output")
        if structured is not None:
            return schema.model_validate(structured)
        return schema.model_validate_json(_json_payload(str(reply.get("result", ""))))


PROVIDERS = ("ollama", "anthropic", "gemini", "openai", "claude-code")


def make_client(provider: str, **kwargs: object) -> ModelClient:
    """Build a backend by name, so the CLI never imports one directly.

    Hosted SDKs are optional extras, imported only when chosen.
    """
    if provider == "ollama":
        return OllamaClient(**kwargs)  # type: ignore[arg-type]
    if provider == "anthropic":
        return AnthropicClient(model=str(kwargs.get("model") or DEFAULT_CLAUDE))
    if provider == "gemini":
        return GeminiClient(model=str(kwargs.get("model") or DEFAULT_GEMINI))
    if provider == "claude-code":
        model = kwargs.get("model")
        return ClaudeCodeClient(model=str(model) if model else None)
    if provider == "openai":
        if not kwargs.get("model"):
            raise ValueError("the openai provider needs --model")
        return OpenAICompatibleClient(**kwargs)  # type: ignore[arg-type]
    raise ValueError(f"unknown provider: {provider!r}")
