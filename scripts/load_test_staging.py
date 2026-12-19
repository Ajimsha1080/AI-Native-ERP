"""
Staging load-test script using httpx + asyncio.

Usage:
    python scripts/load_test_staging.py --base-url https://staging.example.com --token <JWT> --concurrency 50 --requests 500
"""

import argparse
import asyncio
import statistics
import time
from typing import List

import httpx


async def run_load_test(
    base_url: str,
    path: str,
    token: str,
    concurrency: int,
    total_requests: int,
) -> dict:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    sem = asyncio.Semaphore(concurrency)
    latencies_ms: List[float] = []
    errors = 0

    async with httpx.AsyncClient(base_url=base_url.rstrip("/"), timeout=15.0) as client:
        async def _one():
            nonlocal errors
            async with sem:
                t0 = time.perf_counter()
                try:
                    resp = await client.get(path, headers=headers)
                    if resp.status_code >= 400:
                        errors += 1
                except Exception:
                    errors += 1
                finally:
                    latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        t_start = time.perf_counter()
        await asyncio.gather(*(_one() for _ in range(total_requests)))
        duration_s = time.perf_counter() - t_start

    latencies_ms.sort()
    p50 = statistics.median(latencies_ms) if latencies_ms else 0.0
    p95 = latencies_ms[int(len(latencies_ms) * 0.95)] if latencies_ms else 0.0
    p99 = latencies_ms[int(len(latencies_ms) * 0.99)] if latencies_ms else 0.0
    return {
        "total_requests": total_requests,
        "concurrency": concurrency,
        "errors": errors,
        "rps": round(total_requests / max(duration_s, 0.001), 2),
        "p50_ms": round(p50, 2),
        "p95_ms": round(p95, 2),
        "p99_ms": round(p99, 2),
    }


def check_pool_budget(
    api_max_tasks: int = 10,
    worker_tasks: int = 1,
    beat_tasks: int = 1,
    pool_size: int = 20,
    max_overflow: int = 30,
    rds_max_connections: int = 3590,
) -> dict:
    """Verify max SQLAlchemy async+sync connections stay under RDS max_connections."""
    per_task = pool_size + max_overflow
    worst_case = (api_max_tasks + worker_tasks + beat_tasks) * per_task
    return {
        "worst_case_async_connections": worst_case,
        "rds_max_connections": rds_max_connections,
        "utilization_pct": round(worst_case / rds_max_connections * 100, 1),
        "safe": worst_case < int(rds_max_connections * 0.8),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Staging HTTP load test.")
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--path", default="/health")
    parser.add_argument("--token", default="")
    parser.add_argument("--concurrency", type=int, default=20)
    parser.add_argument("--requests", type=int, default=200)
    args = parser.parse_args()
    print("Pool budget (default db.r6g.xlarge):", check_pool_budget())
    print("Load test result:", asyncio.run(run_load_test(args.base_url, args.path, args.token, args.concurrency, args.requests)))
