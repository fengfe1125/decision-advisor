#!/usr/bin/env python3
"""Zero-LLM offline retrieval replay benchmark for Decision Advisor.

Replays synthetic persona vaults + stress-test probe suites directly through
``app.search_index.hybrid_search`` (both ``local_bge_zh`` vector mode and
``disabled`` lexical-only mode) in a few seconds with zero API calls.

Usage:
    uv run python evals/retrieval-replay/run_replay.py
    uv run python evals/retrieval-replay/run_replay.py --modes local_bge_zh --show-misses
    uv run python evals/retrieval-replay/run_replay.py --json
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

APP_ROOT = Path(__file__).resolve().parents[2]
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
if str(APP_ROOT) not in sys.path:
    sys.path.insert(0, str(APP_ROOT))


def run_fixture(
    fixture_dir: Path,
    *,
    modes: tuple[str, ...] = ("local_bge_zh", "disabled"),
    top_k: int = 5,
) -> dict[str, Any]:
    probes_path = fixture_dir / "probes.json"
    vault_dir = fixture_dir / "vault"
    payload = json.loads(probes_path.read_text(encoding="utf-8"))
    probes: list[dict[str, Any]] = payload["probes"]

    report: dict[str, Any] = {
        "fixture": fixture_dir.name,
        "persona": payload.get("persona", fixture_dir.name),
        "probe_count": len(probes),
        "modes": {},
    }

    with tempfile.TemporaryDirectory(prefix="da-replay-") as td:
        os.environ["DECISION_DB_PATH"] = str(Path(td) / "replay.db")
        os.environ["DECISION_VAULT_PATH"] = str(vault_dir)

        from app.config import EmbeddingConfig
        from app.db import init_db
        from app.memory_store import MemoryStore
        from app.search_index import EmbeddingEngine, hybrid_search, sync_vault_index

        init_db()
        store = MemoryStore(vault_dir)

        for mode in modes:
            emb = EmbeddingEngine(EmbeddingConfig(mode=mode))
            if mode != "disabled" and emb.embed_texts(["测试"])[0] is None:
                report["modes"][mode] = {"skipped": True, "reason": "embedding model unavailable"}
                continue
            sync_vault_index(store, embedder=emb, force_rebuild=True)

            by_style: dict[str, dict[str, float]] = {}
            tot_rec = tot_prec = tot_rr = 0.0
            tot_ret = 0
            empty_count = 0
            misses: list[dict[str, Any]] = []
            improved: list[str] = []
            regressed: list[str] = []

            for p in probes:
                expected = set(p["expected_paths"])
                retrieved_all: list[str] = []
                seen: set[str] = set()
                first_rank: int | None = None
                for turn_q in p["turns"]:
                    hits = hybrid_search(store, turn_q, top_k=top_k, embedder=emb)
                    for idx, h in enumerate(hits, start=1):
                        rp = h["doc"].rel_path
                        if rp in expected and first_rank is None:
                            first_rank = idx
                        if rp not in seen:
                            seen.add(rp)
                            retrieved_all.append(rp)

                if not retrieved_all:
                    empty_count += 1
                hit_set = expected & set(retrieved_all)
                rec = len(hit_set) / len(expected) if expected else 1.0
                prec = len(hit_set) / len(retrieved_all) if retrieved_all else 0.0
                rr = (1.0 / first_rank) if first_rank else 0.0

                tot_rec += rec
                tot_prec += prec
                tot_rr += rr
                tot_ret += len(retrieved_all)

                st = by_style.setdefault(p["style"], {"n": 0, "rec": 0.0, "prec": 0.0, "rr": 0.0, "ret": 0})
                st["n"] += 1
                st["rec"] += rec
                st["prec"] += prec
                st["rr"] += rr
                st["ret"] += len(retrieved_all)

                base_rec = (p.get("baseline_v047") or {}).get("recall")
                if isinstance(base_rec, (int, float)):
                    if round(rec, 3) > round(float(base_rec), 3):
                        improved.append(p["id"])
                    elif round(rec, 3) < round(float(base_rec), 3):
                        regressed.append(p["id"])

                if rec < 1.0:
                    misses.append(
                        {
                            "id": p["id"],
                            "style": p["style"],
                            "recall": round(rec, 3),
                            "strict_precision": round(prec, 3),
                            "missed": sorted(expected - hit_set),
                            "retrieved": retrieved_all,
                        }
                    )

            n = max(1, len(probes))
            style_summary = {
                k: {
                    "count": int(d["n"]),
                    "recall": round(d["rec"] / d["n"], 3),
                    "strict_precision": round(d["prec"] / d["n"], 3),
                    "mrr": round(d["rr"] / d["n"], 3),
                    "avg_retrieved": round(d["ret"] / d["n"], 2),
                }
                for k, d in by_style.items()
            }
            report["modes"][mode] = {
                "overall": {
                    "recall": round(tot_rec / n, 3),
                    "strict_precision": round(tot_prec / n, 3),
                    "mrr": round(tot_rr / n, 3),
                    "avg_retrieved": round(tot_ret / n, 2),
                    "empty_results": empty_count,
                },
                "by_style": style_summary,
                "vs_baseline_v047": {
                    "improved_ids": improved,
                    "regressed_ids": regressed,
                },
                "misses": misses,
            }

    return report


def _print_table(report: dict[str, Any], *, show_misses: bool = False) -> None:
    print(f"# Offline Retrieval Replay · {report['persona']} ({report['probe_count']} probes)")
    for mode, data in report["modes"].items():
        print(f"\n## Mode: `{mode}`")
        if data.get("skipped"):
            print(f"  skipped: {data.get('reason')}")
            continue
        ov = data["overall"]
        vs = data["vs_baseline_v047"]
        print(
            f"  OVERALL: recall={ov['recall']:.3f}  strict_prec={ov['strict_precision']:.3f}  "
            f"mrr={ov['mrr']:.3f}  avg_ret={ov['avg_retrieved']:.2f}  empty={ov['empty_results']}"
        )
        print(
            f"  vs v0.47 baseline: +{len(vs['improved_ids'])} improved {vs['improved_ids']}  "
            f"-{len(vs['regressed_ids'])} regressed {vs['regressed_ids']}"
        )
        for style, st in data["by_style"].items():
            print(
                f"    - {style:8s} ({st['count']:2d}): recall={st['recall']:.3f}  "
                f"strict_prec={st['strict_precision']:.3f}  mrr={st['mrr']:.3f}  avg_ret={st['avg_retrieved']:.2f}"
            )
        if show_misses and data["misses"]:
            print(f"  Misses ({len(data['misses'])}):")
            for m in data["misses"]:
                print(f"    [{m['id']}] ({m['style']}) rec={m['recall']} missed={m['missed']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run zero-LLM offline retrieval replay benchmarks.")
    parser.add_argument("--fixture", default="xiaojian", help="Fixture folder name under fixtures/")
    parser.add_argument("--modes", nargs="+", default=["local_bge_zh", "disabled"], choices=["local_bge_zh", "disabled"])
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--show-misses", action="store_true")
    parser.add_argument("--json", action="store_true", dest="as_json")
    args = parser.parse_args()

    fixture_dir = FIXTURES_DIR / args.fixture
    if not fixture_dir.is_dir():
        print(f"Fixture not found: {fixture_dir}", file=sys.stderr)
        return 2

    report = run_fixture(fixture_dir, modes=tuple(args.modes), top_k=args.top_k)
    if args.as_json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        _print_table(report, show_misses=args.show_misses)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
