#!/usr/bin/env python3
"""Sandbox backend for free chat with a test persona.

Runs the real backend (``app.main``) on 127.0.0.1 against ``<sandbox>/vault`` with its
own database, git history and config, so nothing outside the persona directory is
read or written. The eval console starts it, proxies the page's requests to it with
the token from ``SANDBOX_TOKEN``, and stops it when idle.

Every model call (chat replies included, with the full system prompt that carries the
memory files) is appended to ``<sandbox>/llm.jsonl`` for the page's "model calls" view.

For an onboarding-journey persona (``<persona>/journey/`` exists) it also serves
``/lab/journey/*`` from ``journey.py``: simulated onboarding steps, recall probes and
the judge's report, all run in this process against the same vault.

Usage: python evals/persona-lab/sandbox.py --dir <persona>/sandbox --port 8792 --kind ... --model ...
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP_ROOT = HERE.parents[1]
sys.path.insert(0, str(APP_ROOT))
sys.path.insert(0, str(HERE))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    import lab

    lab.provider_args(ap)
    ap.add_argument("--dir", required=True)
    ap.add_argument("--port", type=int, required=True)
    args = ap.parse_args()
    sandbox = Path(args.dir).resolve()
    token = os.environ.get("SANDBOX_TOKEN", "").strip()
    if len(token) < 16:
        print("SANDBOX_TOKEN missing", file=sys.stderr)
        return 2

    # Pin every path the backend reads to the sandbox before app modules are imported.
    os.environ.pop("ADVISOR_DATA_DIR", None)
    os.environ.pop("DECISION_VAULT_PATH", None)
    os.environ["ADVISOR_DEPLOYMENT_MODE"] = "embedded_local"
    os.environ["ADVISOR_CONFIG_PATH"] = str(sandbox / "config.local.json")
    os.environ["DECISION_DB_PATH"] = str(sandbox / "advisor_state.db")
    os.environ["DECISION_GIT_DIR"] = str(sandbox / ".memory-git")
    if args.kind != "chatgpt_oauth":
        os.environ["ADVISOR_CHATGPT_OAUTH_PATH"] = str(sandbox / "chatgpt_oauth.local.json")

    provider, err = lab.build_provider(args)
    if err:
        print(err, file=sys.stderr)
        return 2

    import uvicorn

    import app.main as main_mod
    from app.config import AppConfig, EmbeddingConfig, save_config
    from evals.eval_events import EventLog, RecordingLlm

    provider.id, provider.name = "sandbox", f"沙盒 · {args.model}"
    save_config(
        AppConfig(
            vault_path=str(sandbox / "vault"),
            access_token=token,
            active_provider_id=provider.id,
            providers=[provider],
            embedding=EmbeddingConfig(mode=args.embedding),
        )
    )
    events = EventLog(sandbox / "llm.jsonl")
    llm = RecordingLlm(main_mod.call_llm, events)
    main_mod.call_llm = llm
    main_mod.trigger_basic_memory_reindex = lambda: None
    real_stream = main_mod.stream_llm

    async def recorded_stream(provider, system_prompt, messages, **kwargs):
        t0 = time.perf_counter()
        text: list[str] = []
        reasoning: list[str] = []
        error = None
        meta = kwargs.get("meta_out")
        try:
            async for chunk in real_stream(provider, system_prompt, messages, **kwargs):
                if chunk.get("type") == "text":
                    text.append(chunk.get("delta", ""))
                elif chunk.get("type") == "reasoning":
                    reasoning.append(chunk.get("delta", ""))
                yield chunk
        except Exception as exc:  # noqa: BLE001 - logged, then re-raised
            error = f"{type(exc).__name__}: {exc}"[:2000]
            raise
        finally:
            from app.providers import normalize_usage

            usage = normalize_usage((meta or {}).get("usage")) or {}
            events.emit(
                "llm_call",
                stage="chat",
                model=str((meta or {}).get("model") or provider.model),
                params={k: v for k, v in kwargs.items() if k in ("temperature", "max_tokens", "reasoning_effort")},
                system=system_prompt,
                messages=messages,
                response="".join(text),
                reasoning="".join(reasoning),
                seconds=round(time.perf_counter() - t0, 2),
                tokens={"input": int(usage.get("input") or 0), "output": int(usage.get("output") or 0)},
                error=error,
            )

    main_mod.stream_llm = recorded_stream

    # Onboarding journey (only for personas created as one: <persona>/journey exists).
    if (sandbox.parent / "journey").is_dir():
        import journey

        jr = journey.Journey(sandbox.parent, main_mod.app, token, llm, provider)
        main_mod.app.include_router(journey.make_router(jr, main_mod.require_auth))

    uvicorn.run(main_mod.app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
