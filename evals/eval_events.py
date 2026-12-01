"""Structured event log for the eval harnesses (consumed live by the eval console).

Each eval script accepts ``--events <file>``. When given, every step of a run is
appended to that file as one JSON object per line, flushed immediately, so the
console can follow a run while it is still going:

``run_start``   eval id, meta, the scenario file and the planned cases
``case_start``  one case (scenario × arm × trial) begins
``api_call``    a request to the backend under test and its JSON response
``llm_call``    every model call: stage, system prompt, messages, raw reply, cost
``vault_diff``  files the case created / modified / removed, with before and after text
``case_end``    the case's checks and verdict
``log``         a progress line (the same text the script prints)
``run_end``     aggregate numbers and the Markdown report

Without ``--events`` the log is a no-op, so the scripts behave exactly as before.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from app.providers import normalize_usage

# Identify which pipeline stage issued a model call by its system prompt.
try:  # imported lazily so a partial checkout still runs the evals
    from app.jev_gate import JEV_SYSTEM_PROMPT
except Exception:  # noqa: BLE001
    JEV_SYSTEM_PROMPT = None
try:
    from app.proposal_dedup import DEDUP_SYSTEM_PROMPT
except Exception:  # noqa: BLE001
    DEDUP_SYSTEM_PROMPT = None


def stage_of(system_prompt: str) -> str:
    if DEDUP_SYSTEM_PROMPT and system_prompt == DEDUP_SYSTEM_PROMPT:
        return "dedup"
    if JEV_SYSTEM_PROMPT and system_prompt == JEV_SYSTEM_PROMPT:
        return "jev"
    return "extract"


class EventLog:
    def __init__(self, path: str | Path | None) -> None:
        self.path = Path(path) if path else None
        self._fh = None
        self.seq = 0
        self.case: str | None = None
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = self.path.open("a", encoding="utf-8")

    @property
    def enabled(self) -> bool:
        return self._fh is not None

    def emit(self, type_: str, **data: Any) -> None:
        if not self._fh:
            return
        self.seq += 1
        event = {"seq": self.seq, "t": round(time.time(), 3), "type": type_}
        if self.case is not None and "case" not in data:
            event["case"] = self.case
        event.update(data)
        self._fh.write(json.dumps(event, ensure_ascii=False, default=str) + "\n")
        self._fh.flush()

    def start_case(self, case_id: str, **data: Any) -> None:
        self.case = case_id
        self.emit("case_start", **data)

    def end_case(self, **data: Any) -> None:
        self.emit("case_end", **data)
        self.case = None

    def log(self, text: str) -> None:
        print(text, flush=True)
        self.emit("log", text=text)

    def api_call(self, method: str, path: str, body: Any, status: int, response: Any) -> None:
        self.emit("api_call", method=method, path=path, request=body, status=status, response=response)

    def vault_diff(self, before: dict[str, str], after: dict[str, str]) -> None:
        if not self.enabled:
            return
        files = []
        for p in sorted(set(before) | set(after)):
            b, a = before.get(p), after.get(p)
            if b == a:
                continue
            status = "created" if b is None else "removed" if a is None else "modified"
            files.append({"path": p, "status": status, "before": b, "after": a})
        self.emit("vault_diff", files=files)

    def close(self) -> None:
        if self._fh:
            self._fh.close()
            self._fh = None


class RecordingLlm:
    """Wraps the real call_llm: counts calls, tokens and latency, and logs each call."""

    def __init__(self, real, events: EventLog | None = None):
        self.real = real
        self.events = events or EventLog(None)
        self.stage: str | None = None  # overrides the stage guessed from the system prompt
        self.reset()

    def reset(self) -> None:
        self.calls = 0
        self.seconds = 0.0
        self.tokens = {"input": 0, "output": 0}

    async def __call__(self, provider, system_prompt, messages, *args, **kwargs):
        t0 = time.perf_counter()
        result = None
        error = None
        try:
            result = await self.real(provider, system_prompt, messages, *args, **kwargs)
            return result
        except Exception as exc:  # noqa: BLE001 - logged, then re-raised
            error = f"{type(exc).__name__}: {exc}"[:2000]
            raise
        finally:
            seconds = time.perf_counter() - t0
            self.calls += 1
            self.seconds += seconds
            usage = normalize_usage(getattr(result, "usage", None)) or {}
            tin, tout = int(usage.get("input") or 0), int(usage.get("output") or 0)
            self.tokens["input"] += tin
            self.tokens["output"] += tout
            self.events.emit(
                "llm_call",
                stage=self.stage or stage_of(system_prompt),
                model=getattr(result, "model", "") or getattr(provider, "model", ""),
                params={k: v for k, v in kwargs.items() if k in ("temperature", "max_tokens", "reasoning_effort")},
                system=system_prompt,
                messages=messages,
                response=getattr(result, "content", None),
                reasoning=getattr(result, "reasoning", "") or "",
                seconds=round(seconds, 2),
                tokens={"input": tin, "output": tout},
                error=error,
            )
