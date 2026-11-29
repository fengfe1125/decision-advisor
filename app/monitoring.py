"""In-process service metrics for the status dashboard (`/status`).

Everything is kept in memory: per-minute request buckets for the last hour,
periodic resource samples, and the most recent server errors. Nothing here
needs extra dependencies; Linux /proc is read when available (the VPS), with
portable fallbacks for local runs on macOS.
"""

from __future__ import annotations

import os
import platform
import shutil
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

HISTORY_MINUTES = 60
SAMPLE_INTERVAL_SEC = 15
MAX_LATENCY_SAMPLES_PER_MINUTE = 400

STARTED_AT = time.time()
_lock = threading.Lock()


@dataclass
class _MinuteBucket:
    minute: int  # unix time // 60
    count: int = 0
    client_errors: int = 0
    server_errors: int = 0
    total_ms: float = 0.0
    max_ms: float = 0.0
    latencies: list[float] = field(default_factory=list)


_buckets: deque[_MinuteBucket] = deque(maxlen=HISTORY_MINUTES)
_samples: deque[dict[str, Any]] = deque(maxlen=HISTORY_MINUTES * 60 // SAMPLE_INTERVAL_SEC)
_recent_errors: deque[dict[str, Any]] = deque(maxlen=20)
_route_counts: dict[str, int] = {}
_totals = {"requests": 0, "server_errors": 0, "client_errors": 0}
_last_cpu: tuple[float, float] | None = None  # (wall, cpu seconds)
_last_sample_at = 0.0

# Paths that only feed the dashboard itself; tracked separately so polling
# the page does not drown out real traffic.
_SELF_PATHS = ("/status", "/admin", "/api/status/")


def _route_key(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    if not parts:
        return "/"
    # Collapse ids such as /api/sessions/sess_ab12 -> /api/sessions/{id}
    out = []
    for p in parts[:3]:
        if p.startswith(("sess_", "prop_")) or (len(p) > 16 and any(c.isdigit() for c in p)):
            out.append("{id}")
        else:
            out.append(p)
    return "/" + "/".join(out)


def record_request(path: str, status: int, elapsed_ms: float, method: str = "GET", detail: str = "") -> None:
    if path.startswith(_SELF_PATHS):
        return
    minute = int(time.time() // 60)
    with _lock:
        if not _buckets or _buckets[-1].minute != minute:
            _buckets.append(_MinuteBucket(minute=minute))
        b = _buckets[-1]
        b.count += 1
        b.total_ms += elapsed_ms
        b.max_ms = max(b.max_ms, elapsed_ms)
        if len(b.latencies) < MAX_LATENCY_SAMPLES_PER_MINUTE:
            b.latencies.append(elapsed_ms)
        _totals["requests"] += 1
        if status >= 500:
            b.server_errors += 1
            _totals["server_errors"] += 1
            _recent_errors.appendleft(
                {
                    "at": datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds"),
                    "method": method,
                    "path": _route_key(path),
                    "status": status,
                    "detail": detail[:200],
                }
            )
        elif status >= 400:
            b.client_errors += 1
            _totals["client_errors"] += 1
        key = _route_key(path)
        _route_counts[key] = _route_counts.get(key, 0) + 1
    maybe_sample()


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(pct / 100 * (len(ordered) - 1)))))
    return ordered[idx]


def _read_proc_kv(path: str) -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        for line in Path(path).read_text().splitlines():
            if ":" not in line:
                continue
            k, v = line.split(":", 1)
            num = v.strip().split(" ")[0]
            if num.isdigit():
                out[k.strip()] = int(num)
    except OSError:
        pass
    return out


def process_rss_mb() -> float:
    status = _read_proc_kv("/proc/self/status")
    if "VmRSS" in status:
        return status["VmRSS"] / 1024
    try:
        import resource

        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # macOS reports bytes, Linux kilobytes.
        return peak / (1024 * 1024) if platform.system() == "Darwin" else peak / 1024
    except Exception:
        return 0.0


def system_memory_mb() -> tuple[float, float]:
    """(used, total) in MB; (0, 0) when unknown."""
    info = _read_proc_kv("/proc/meminfo")
    if "MemTotal" in info:
        total = info["MemTotal"] / 1024
        avail = info.get("MemAvailable", info.get("MemFree", 0)) / 1024
        return total - avail, total
    return 0.0, 0.0


def _process_cpu_percent() -> float:
    global _last_cpu
    now = time.monotonic()
    t = os.times()
    cpu = t.user + t.system
    prev = _last_cpu
    _last_cpu = (now, cpu)
    if not prev or now - prev[0] < 0.5:
        return 0.0
    return max(0.0, min(100.0 * (os.cpu_count() or 1), (cpu - prev[1]) / (now - prev[0]) * 100))


def _load_avg() -> tuple[float, float, float]:
    try:
        return os.getloadavg()
    except OSError:
        return 0.0, 0.0, 0.0


def maybe_sample(force: bool = False) -> None:
    global _last_sample_at
    now = time.time()
    with _lock:
        if not force and now - _last_sample_at < SAMPLE_INTERVAL_SEC:
            return
        _last_sample_at = now
    used, total = system_memory_mb()
    sample = {
        "t": int(now),
        "rss_mb": round(process_rss_mb(), 1),
        "cpu_pct": round(_process_cpu_percent(), 1),
        "load1": round(_load_avg()[0], 2),
        "sys_mem_used_mb": round(used, 0),
        "sys_mem_total_mb": round(total, 0),
    }
    with _lock:
        _samples.append(sample)


def _minute_series(now_minute: int) -> list[dict[str, Any]]:
    by_minute = {b.minute: b for b in _buckets}
    series = []
    for m in range(now_minute - HISTORY_MINUTES + 1, now_minute + 1):
        b = by_minute.get(m)
        series.append(
            {
                "t": m * 60,
                "requests": b.count if b else 0,
                "errors": b.server_errors if b else 0,
                "client_errors": b.client_errors if b else 0,
                "avg_ms": round(b.total_ms / b.count, 1) if b and b.count else None,
                "p95_ms": round(_percentile(b.latencies, 95), 1) if b and b.latencies else None,
            }
        )
    return series


def disk_usage(path: Path) -> dict[str, float]:
    try:
        u = shutil.disk_usage(path)
        return {"used_gb": round(u.used / 1e9, 2), "total_gb": round(u.total / 1e9, 2)}
    except OSError:
        return {"used_gb": 0.0, "total_gb": 0.0}


def snapshot(data_dir: Path) -> dict[str, Any]:
    maybe_sample(force=True)
    now = time.time()
    with _lock:
        series = _minute_series(int(now // 60))
        samples = list(_samples)
        errors = list(_recent_errors)
        routes = sorted(_route_counts.items(), key=lambda kv: kv[1], reverse=True)[:8]
        totals = dict(_totals)
    hour_requests = sum(p["requests"] for p in series)
    hour_errors = sum(p["errors"] for p in series)
    all_latencies: list[float] = []
    with _lock:
        for b in _buckets:
            all_latencies.extend(b.latencies)
    latest = samples[-1] if samples else {}
    load = _load_avg()
    return {
        "generated_at": int(now),
        "started_at": int(STARTED_AT),
        "uptime_sec": int(now - STARTED_AT),
        "totals": totals,
        "hour": {
            "requests": hour_requests,
            "server_errors": hour_errors,
            "error_rate": round(hour_errors / hour_requests, 4) if hour_requests else 0.0,
            "p50_ms": round(_percentile(all_latencies, 50), 1),
            "p95_ms": round(_percentile(all_latencies, 95), 1),
        },
        "series": series,
        "samples": samples,
        "recent_errors": errors,
        "top_routes": [{"route": r, "count": c} for r, c in routes],
        "system": {
            "platform": f"{platform.system()} {platform.release()}",
            "python": platform.python_version(),
            "cpu_count": os.cpu_count() or 1,
            "load": [round(x, 2) for x in load],
            "rss_mb": latest.get("rss_mb", 0.0),
            "cpu_pct": latest.get("cpu_pct", 0.0),
            "sys_mem_used_mb": latest.get("sys_mem_used_mb", 0.0),
            "sys_mem_total_mb": latest.get("sys_mem_total_mb", 0.0),
            "disk": disk_usage(data_dir),
        },
    }


def reset() -> None:
    """Testing helper."""
    global _last_sample_at, _last_cpu
    with _lock:
        _buckets.clear()
        _samples.clear()
        _recent_errors.clear()
        _route_counts.clear()
        for k in _totals:
            _totals[k] = 0
        _last_sample_at = 0.0
        _last_cpu = None
