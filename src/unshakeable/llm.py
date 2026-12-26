"""Chat completions through the Sprites gateway, with strict JSON output. Standard library only.

The Reader and the Planner use this. Their Sprites hold no key: the gateway adds the
credential, and their egress policy allows nothing else. The base URL is the LLM
connector's gateway URL, from `sprite-env connectors list` or net.gateways().
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Mapping, Optional


class LLMError(RuntimeError):
    pass


@dataclass
class Reply:
    data: dict
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)


def chat_json(
    base: str,
    model: str,
    system: str,
    user: str,
    schema: Mapping[str, Any],
    name: str,
    *,
    max_tokens: int = 400,
    timeout: float = 60,
    retries: int = 2,
    temperature: float = 0,
    reasoning: Optional[Mapping[str, Any]] = None,
    provider: Optional[Mapping[str, Any]] = None,
) -> Reply:
    """One chat completion whose answer must match `schema` (JSON Schema, strict mode)."""
    body = {
        "model": model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "response_format": {"type": "json_schema", "json_schema": {"name": name, "strict": True, "schema": schema}},
        # Route only to providers that honour response_format, and report the cost.
        "provider": {"require_parameters": True, **(provider or {})},
        "usage": {"include": True},
    }
    if reasoning:  # e.g. {"max_tokens": 4000}: a thinking model can't spend its whole answer thinking
        body["reasoning"] = dict(reasoning)
    data = json.dumps(body).encode()
    url = base.rstrip("/") + "/chat/completions"
    last: Optional[Exception] = None
    for attempt in range(retries + 1):
        t0 = time.monotonic()
        req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                out = json.loads(resp.read())
        except urllib.error.HTTPError as e:
            detail = e.read()[:300]
            last = LLMError(f"HTTP {e.code}: {detail!r}")
            # A provider that failed to produce valid JSON is worth another try: the next
            # attempt may be routed elsewhere. Other 4xx errors are ours and won't improve.
            upstream = e.code == 400 and (b"Upstream error" in detail or b"validate JSON" in detail)
            if (e.code in (408, 429, 500, 502, 503, 504) or upstream) and attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise last from None
        except (urllib.error.URLError, TimeoutError) as e:
            last = LLMError(f"network: {e}")
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise last from None
        seconds = time.monotonic() - t0
        try:
            content = out["choices"][0]["message"]["content"]
            parsed = json.loads(content) if isinstance(content, str) else content
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
            last = LLMError(f"no JSON answer: {e}; {str(out)[:300]}")
            if attempt < retries:
                continue
            raise last from None
        if not isinstance(parsed, dict):
            last = LLMError("answer is not a JSON object")
            if attempt < retries:
                continue
            raise last
        usage = out.get("usage") or {}
        return Reply(
            data=parsed,
            model=out.get("model", model),
            prompt_tokens=int(usage.get("prompt_tokens") or 0),
            completion_tokens=int(usage.get("completion_tokens") or 0),
            cost_usd=float(usage.get("cost") or 0.0),
            seconds=seconds,
            raw=out,
        )
    raise last or LLMError("no answer")
