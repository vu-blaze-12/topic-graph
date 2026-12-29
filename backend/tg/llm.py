"""The only place that talks to Claude.

Every call has a versioned prompt file, a pydantic output schema, an on-disk cache,
and a log line. The key is read from the environment variable named in the config and
never logged.

Default provider: Harvard's HUIT gateway to Amazon Bedrock. It authenticates with an
x-api-key header. The SDK's Bedrock client always signs requests with AWS credentials,
so it gets placeholder credentials. Server-side refusal fallbacks are not available on
Bedrock, so a refusal counts as invalid output and gets the step's fallback.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from .schema import LLMConfig

PROMPTS = Path(__file__).resolve().parent.parent / "prompts"
KEY_FORMAT = re.compile(r"^[A-Za-z0-9._~+/=-]{16,}$")


def read_key(env_name: str) -> str:
    """Return the API key from the environment, or fail without ever showing its value.

    Args:
        env_name: Name of the environment variable that holds the key.

    Returns:
        The key, stripped of surrounding whitespace.

    Raises:
        RuntimeError: The variable is unset or does not look like a single-line key.
    """
    key = os.environ.get(env_name, "").strip()
    if not key:
        raise RuntimeError(f"environment variable {env_name} is not set (see .env)")
    if not KEY_FORMAT.match(key):
        raise RuntimeError(
            f"{env_name} does not look like a single-line API key (length {len(key)}, "
            f"{key.count(chr(10))} line breaks). Fix the value in .env. It is not shown here."
        )
    return key


T = TypeVar("T", bound=BaseModel)


class InvalidOutput(Exception):
    """The model output could not be used. The caller applies its step's fallback."""


def prompt_text(prompt_id: str) -> str:
    """Return the text of the prompt file `prompts/<prompt_id>.txt`."""
    return (PROMPTS / f"{prompt_id}.txt").read_text()


def render(prompt_id: str, inputs: dict[str, Any]) -> tuple[str, str, str]:
    """Split a prompt file into system, context, and item parts.

    Parts are separated by lines '---'. The system part is fixed. The context part is
    shared by many calls (for example the whole document) and carries the cache
    breakpoint. The item part changes per call and comes last. A missing context part
    is empty. Inputs fill {placeholders} in the context and item parts.

    Args:
        prompt_id: Name of the prompt file without the extension.
        inputs: Values for the placeholders.

    Returns:
        The system, context, and item texts.
    """
    parts = [p.strip() for p in prompt_text(prompt_id).split("\n---\n")]
    if len(parts) == 2:
        parts = [parts[0], "", parts[1]]
    system, context, item = parts
    return system, context.format(**inputs), item.format(**inputs)


@dataclass
class Stats:
    """Counters for the calls of one run: requests, cache hits, tokens, and failures."""

    calls: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    refusals: int = 0
    invalid: int = 0
    seconds: float = 0.0
    models_answered: set[str] = field(default_factory=set)

    def as_dict(self) -> dict[str, Any]:
        """Return the counters as a JSON-ready dict, with the model names sorted."""
        stats = dict(self.__dict__)
        stats["models_answered"] = sorted(self.models_answered)
        return stats


class LLM:
    """Cached, logged, schema-validated calls to Claude.

    Attributes:
        cfg: Model and provider settings.
        run_dir: Folder of the run. The cache and the call log live inside it.
        cache_dir: Folder with one JSON file per cached answer.
        log_path: The JSON-lines call log.
        use_cache: Whether cached answers are read.
        stats: Counters for this run.
        lock: Guards the counters and the log, since steps call from several threads.
        on_done: Called after every call, finished or failed, to report progress.
    """

    def __init__(
        self, cfg: LLMConfig, run_dir: Path, client: Any = None, use_cache: bool = True
    ) -> None:
        """Create the cache folder and prepare the client.

        Args:
            cfg: Model and provider settings.
            run_dir: Folder of the run.
            client: A client to use instead of the Bedrock client, for example in tests.
            use_cache: Whether cached answers are read.
        """
        self.cfg = cfg
        self.run_dir = run_dir
        self.cache_dir = run_dir / "llm_cache"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.log_path = run_dir / "llm_log.jsonl"
        self.use_cache = use_cache
        self._client = client
        self._secret: str | None = None
        self.stats = Stats()
        self.lock = threading.Lock()
        self.on_done: Callable[[], None] | None = None

    @property
    def client(self) -> Any:
        """The API client, created on first use so the key is read only when a call is made."""
        if self._client is None:
            key = read_key(self.cfg.api_key_env)
            self._secret = key
            from anthropic import AnthropicBedrock  # pyright: ignore[reportPrivateImportUsage]

            self._client = AnthropicBedrock(
                aws_access_key="unused",
                aws_secret_key="unused",
                aws_region="us-east-1",
                base_url=self.cfg.base_url,
                default_headers={"x-api-key": key},
            )
        return self._client

    def cache_key(
        self, prompt_id: str, system: str, user: list[str], schema: type[BaseModel]
    ) -> str:
        """Return the hash of everything that can change the answer of a call.

        Args:
            prompt_id: Name of the prompt file. Its content hash is part of the key.
            system: The rendered system part.
            user: The rendered context and item parts.
            schema: The output schema. Its JSON schema is part of the key.

        Returns:
            A hex SHA-256 digest.
        """
        parts = {
            "model": self.cfg.model,
            "prompt_id": prompt_id,
            "prompt_version": hashlib.sha256(prompt_text(prompt_id).encode()).hexdigest(),
            "schema": schema.model_json_schema(),
            "effort": self.cfg.effort,
            "max_tokens": self.cfg.max_tokens,
            "provider": self.cfg.provider,
            "base_url": self.cfg.base_url,
            "system": system,
            "user": user,
        }
        return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()

    def call(
        self,
        prompt_id: str,
        inputs: dict[str, Any],
        schema: type[T],
        check: Callable[[T], None] | None = None,
    ) -> T:
        """Return a validated answer, from the cache or from one request with one retry.

        Args:
            prompt_id: Name of the prompt file.
            inputs: Values for the prompt's placeholders.
            schema: The output schema.
            check: The step's own validation, for example of known IDs. It raises
                InvalidOutput for an unusable answer.

        Returns:
            The validated answer.

        Raises:
            InvalidOutput: Both attempts gave no usable answer.
        """
        try:
            return self._call(prompt_id, inputs, schema, check)
        finally:
            if self.on_done:
                self.on_done()

    def _call(
        self,
        prompt_id: str,
        inputs: dict[str, Any],
        schema: type[T],
        check: Callable[[T], None] | None = None,
    ) -> T:
        """Do the work of `call`.

        The context part gets its own cache breakpoint. A top-level cache_control would
        cache up to the item block, which differs on every call and is never reused.

        This is the per-call retry loop: any exception from the API request is logged with
        the key removed and the request is tried once more, so one network or gateway error
        does not stop a run. After the second failure the step's fallback applies.
        """
        system, context, item = render(prompt_id, inputs)
        key = self.cache_key(prompt_id, system, [context, item], schema)
        content: list[dict[str, Any]] = []
        if context:
            content.append(
                {"type": "text", "text": context, "cache_control": {"type": "ephemeral"}}
            )
        content.append({"type": "text", "text": item})
        path = self.cache_dir / f"{key}.json"
        if self.use_cache and path.exists():
            out = schema.model_validate_json(path.read_text())
            if check:
                check(out)
            with self.lock:
                self.stats.cache_hits += 1
            self._log(prompt_id, key, cache_hit=True)
            return out

        last_error = ""
        for attempt in (1, 2):
            start = time.monotonic()
            try:
                response = self.client.messages.parse(
                    model=self.cfg.model,
                    max_tokens=self.cfg.max_tokens,
                    system=system,
                    messages=[{"role": "user", "content": content}],
                    output_format=schema,
                    output_config={"effort": self.cfg.effort},
                )
            except Exception as e:  # noqa: BLE001
                last_error = f"{type(e).__name__}: {e}"
                self._log(
                    prompt_id,
                    key,
                    attempt=attempt,
                    error=last_error,
                    latency=time.monotonic() - start,
                )
                continue
            latency = time.monotonic() - start
            self._account(response, latency)
            stop = getattr(response, "stop_reason", None)
            if stop == "refusal":
                with self.lock:
                    self.stats.refusals += 1
            outcome = _checked_output(response, stop, schema, check)
            self._log(
                prompt_id,
                key,
                attempt=attempt,
                latency=latency,
                stop_reason=stop,
                model=getattr(response, "model", None),
                usage=_usage(response),
                error=outcome if isinstance(outcome, str) else None,
            )
            if isinstance(outcome, str):
                last_error = outcome
                continue
            path.write_text(outcome.model_dump_json())
            return outcome
        with self.lock:
            self.stats.invalid += 1
        raise InvalidOutput(last_error)

    def _account(self, response: Any, latency: float) -> None:
        """Add the request's time, token usage, and answering model to the counters."""
        with self.lock:
            self.stats.calls += 1
            self.stats.seconds += latency
            usage = _usage(response)
            self.stats.input_tokens += usage.get("input_tokens") or 0
            self.stats.output_tokens += usage.get("output_tokens") or 0
            self.stats.cache_read_input_tokens += usage.get("cache_read_input_tokens") or 0
            self.stats.cache_creation_input_tokens += usage.get("cache_creation_input_tokens") or 0
            model = getattr(response, "model", None)
            if model:
                self.stats.models_answered.add(model)

    def _log(self, prompt_id: str, key: str, **fields: Any) -> None:
        """Append one entry to the call log.

        Some HTTP errors echo request headers, so the API key is removed from the error
        text before it is written.
        """
        entry = {"time": time.time(), "prompt_id": prompt_id, "key": key[:16], **fields}
        if self._secret and "error" in entry and entry["error"]:
            entry["error"] = str(entry["error"]).replace(self._secret, "<redacted>")
        with self.lock, self.log_path.open("a") as f:
            f.write(json.dumps(entry, default=str) + "\n")


def _checked_output(
    response: Any, stop: str | None, schema: type[T], check: Callable[[T], None] | None
) -> T | str:
    """Return the validated answer of a response, or the reason it cannot be used."""
    if stop == "refusal":
        return "refusal"
    if stop == "max_tokens":
        return "max_tokens"
    parsed = getattr(response, "parsed_output", None)
    if parsed is None:
        return "no parsed output"
    try:
        validated = schema.model_validate(parsed.model_dump())
        if check:
            check(validated)
    except (ValidationError, InvalidOutput) as e:
        return f"invalid: {e}"
    return validated


def _usage(response: Any) -> dict[str, Any]:
    """Return the token counts of a response, with None for counts it does not report."""
    usage = getattr(response, "usage", None)
    if usage is None:
        return {}
    return {
        name: getattr(usage, name, None)
        for name in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        )
    }
