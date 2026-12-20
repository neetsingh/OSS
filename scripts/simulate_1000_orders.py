#!/usr/bin/env python3
"""Submit 1,000 simulated TMF641 NTN activation orders to exercise the
orchestrator retry, timeout-after-commit lookup, and DLQ paths against
the activation stub's ~10% random failure/timeout rate.

Zero external dependencies (Python standard library only).

Examples:
  python3 scripts/simulate_1000_orders.py --username admin --password secret
  python3 scripts/simulate_1000_orders.py --token "$JWT" --count 1000 --concurrency 20 --wait
  python3 scripts/simulate_1000_orders.py --count 200 --wait --timeout 180
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import random
import sys
import time
import urllib.error
import urllib.request
import uuid
from collections import Counter

DEFAULT_PARTNER_ID = "00000000-0000-4000-8000-000000000001"


def http_json(url: str, *, method: str = "GET", body: dict | None = None,
              headers: dict[str, str] | None = None, timeout: float = 15.0) -> tuple[int, dict | list | str]:
    req_headers = {"Accept": "application/json", **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            try:
                return resp.status, json.loads(raw)
            except ValueError:
                return resp.status, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def login(api_url: str, username: str, password: str) -> str:
    status, payload = http_json(
        f"{api_url}/auth/login",
        method="POST",
        body={"username": username, "password": password},
    )
    if status != 200 or not isinstance(payload, dict):
        raise RuntimeError(f"Login failed (HTTP {status}): {payload}")
    token = payload.get("access_token") or payload.get("token")
    if not token:
        raise RuntimeError(f"Login response missing token: {payload}")
    return str(token)


def build_payload(partner_id: str, run_tag: str, index: int) -> dict:
    # Deterministic unique 15-digit IMSI and E.164 MSISDN
    suffix = f"{index:06d}{random.randint(1000, 9999)}"
    imsi = f"99999{suffix}"
    msisdn = f"1555{suffix}"
    return {
        "externalId": f"SIM-{run_tag}-{index:04d}",
        "partnerId": partner_id,
        "category": "NTN_ACTIVATION",
        "priority": "1",
        "serviceOrderItem": [{
            "id": "1",
            "action": "add",
            "service": {
                "serviceSpecification": {
                    "id": "NTN_IoT_Connectivity_CFS",
                    "name": "NTN IoT Connectivity",
                },
                "serviceCharacteristic": [
                    {"name": "imsi", "value": imsi},
                    {"name": "msisdn", "value": msisdn},
                    {"name": "imsiType", "value": "OSS_LOCAL"},
                    {"name": "dataMode", "value": "NIDD"},
                    {"name": "apnName", "value": "oss.iot.nidd"},
                    {"name": "allowedRegions", "value": ["US", "CA"]},
                    {"name": "qosTier", "value": "STANDARD"},
                    {"name": "subscriberState", "value": "ACTIVE"},
                ],
            },
        }],
    }


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round((pct / 100.0) * (len(ordered) - 1))))
    return ordered[idx]


def submit_one(api_url: str, token: str, partner_id: str, run_tag: str, index: int) -> dict:
    payload = build_payload(partner_id, run_tag, index)
    started = time.monotonic()
    try:
        status, body = http_json(
            f"{api_url}/tmf-api/serviceOrdering/v4/serviceOrder",
            method="POST",
            body=payload,
            headers={
                "Authorization": f"Bearer {token}",
                "X-Correlation-ID": str(uuid.uuid4()),
            },
        )
        elapsed_ms = (time.monotonic() - started) * 1000.0
        order_id = body.get("id") if isinstance(body, dict) else None
        return {"index": index, "status": status, "order_id": order_id, "elapsed_ms": elapsed_ms, "error": None if status < 300 else str(body)[:200]}
    except Exception as exc:
        elapsed_ms = (time.monotonic() - started) * 1000.0
        return {"index": index, "status": 0, "order_id": None, "elapsed_ms": elapsed_ms, "error": str(exc)}


def poll_outcomes(api_url: str, token: str, order_ids: list[str], timeout_sec: float, concurrency: int) -> Counter[str]:
    headers = {"Authorization": f"Bearer {token}"}
    terminal = {"completed", "failed", "manual_review"}
    pending = set(order_ids)
    states: dict[str, str] = {}
    deadline = time.monotonic() + timeout_sec

    print(f"\n==> Waiting for {len(pending)} orders to reach terminal state (timeout {timeout_sec:.0f}s)...")
    while pending and time.monotonic() < deadline:
        def fetch(oid: str) -> tuple[str, str]:
            st, body = http_json(f"{api_url}/service-orders/{oid}", headers=headers, timeout=10.0)
            if st == 200 and isinstance(body, dict):
                return oid, str(body.get("status", "unknown"))
            return oid, "poll_error"

        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            for oid, state in pool.map(fetch, list(pending)):
                states[oid] = state
                if state in terminal:
                    pending.discard(oid)

        counts = Counter(states.values())
        print(f"    remaining={len(pending)} | " + " ".join(f"{k}={v}" for k, v in sorted(counts.items())))
        if pending:
            time.sleep(2.0)

    return Counter(states.values())


def main() -> int:
    parser = argparse.ArgumentParser(description="Simulate 1,000 TMF641 activation orders against the NTN OSS stack.")
    parser.add_argument("--api-url", default="http://127.0.0.1:8000", help="Backend API base URL")
    parser.add_argument("--partner-id", default=DEFAULT_PARTNER_ID, help="Active partner UUID")
    parser.add_argument("--count", type=int, default=1000, help="Number of orders to submit")
    parser.add_argument("--concurrency", type=int, default=10, help="Parallel worker threads")
    parser.add_argument("--username", default=os.getenv("OSS_USERNAME", ""), help="Operator username")
    parser.add_argument("--password", default=os.getenv("OSS_PASSWORD", ""), help="Operator password")
    parser.add_argument("--token", default=os.getenv("OSS_TOKEN", ""), help="Pre-existing JWT bearer token")
    parser.add_argument("--wait", action="store_true", help="Poll submitted orders until terminal state")
    parser.add_argument("--timeout", type=float, default=300.0, help="Max seconds to wait with --wait")
    args = parser.parse_args()

    api_url = args.api_url.rstrip("/")
    token = args.token
    if not token:
        if not args.username or not args.password:
            print("ERROR: Provide --token or both --username and --password (or OSS_TOKEN / OSS_USERNAME / OSS_PASSWORD).", file=sys.stderr)
            return 2
        token = login(api_url, args.username, args.password)

    run_tag = uuid.uuid4().hex[:6].upper()
    print(f"==> Submitting {args.count} orders (tag={run_tag}, concurrency={args.concurrency}) to {api_url}")
    started = time.monotonic()

    results: list[dict] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool:
        futures = [
            pool.submit(submit_one, api_url, token, args.partner_id, run_tag, i)
            for i in range(1, args.count + 1)
        ]
        for done_count, fut in enumerate(concurrent.futures.as_completed(futures), start=1):
            results.append(fut.result())
            if done_count % 100 == 0 or done_count == args.count:
                print(f"    submitted {done_count}/{args.count}")

    total_sec = time.monotonic() - started
    latencies = [r["elapsed_ms"] for r in results]
    status_counts = Counter(r["status"] for r in results)
    order_ids = [r["order_id"] for r in results if r["order_id"]]
    errors = [r for r in results if r["error"]]

    print("\n=== Submission Summary ===")
    print(f"  Orders attempted: {args.count}")
    print(f"  Accepted (IDs):   {len(order_ids)}")
    print(f"  HTTP statuses:    {dict(sorted(status_counts.items()))}")
    print(f"  Elapsed:          {total_sec:.2f}s ({args.count / max(total_sec, 0.001):.1f} req/s)")
    print(f"  API Latency ms:   p50={percentile(latencies, 50):.1f}  p95={percentile(latencies, 95):.1f}  p99={percentile(latencies, 99):.1f}")
    if errors:
        print(f"  Sample error:     {errors[0]['error']}")

    if args.wait and order_ids:
        outcomes = poll_outcomes(api_url, token, order_ids, args.timeout, args.concurrency)
        total = len(order_ids)
        completed = outcomes.get("completed", 0)
        manual_review = outcomes.get("manual_review", 0) + outcomes.get("failed", 0)
        print("\n=== Orchestrator Outcome Summary ===")
        for state, count in sorted(outcomes.items()):
            print(f"  {state:18s}: {count:5d} ({count / total * 100:.2f}%)")
        print(f"\n  Success rate:        {completed / total * 100:.2f}%")
        print(f"  Manual review / DLQ: {manual_review / total * 100:.2f}%")
        print("  Tip: Check Prometheus (http://localhost:9090) for activation_attempts_total")
        print("       and order_dlq_messages to verify ~10% stub failure/timeout handling.")

    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
