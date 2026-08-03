#!/usr/bin/env python3
"""Report Claude Code token usage from local session transcripts.

WHAT
    Parses ``~/.claude/projects/**/*.jsonl`` (the transcripts Claude Code already
    writes locally — no API key, no network) and reports token totals split by
    model and by main-session vs sub-agent context.

WHY
    This is the before/after instrument for token-optimization work. The
    2026-08-02 baseline it produced: 14 days, 1209 requests, sub-agents were
    ~50% of all tokens and 60% of cache-creation, average ~166k context per
    request. Any claim that an optimization helped has to move these numbers.

CORRECTNESS
    Usage blocks repeat across transcript lines for a single API call, so rows
    are deduped by ``requestId`` (falling back to the message id). Counting
    without deduping inflates totals several-fold.

USAGE
    python3 usage-report.py [--days N] [--json]

Self-check: ``python3 usage-report.py --selfcheck``
Co-authored: David Everett · Sōren Vale
"""

from __future__ import annotations

import argparse
import collections
import glob
import json
import os
import sys
import time

ROOT = os.path.expanduser("~/.claude/projects")


def collect(days: int, root: str = ROOT) -> tuple[dict, int, int]:
    """Return ({(model, ctx): [in, cache_write, cache_read, out, reqs]}, files, reqs)."""
    cutoff = time.time() - days * 86400
    rows: dict = collections.defaultdict(lambda: [0, 0, 0, 0, 0])
    seen: set = set()
    files = [
        f
        for f in glob.glob(os.path.join(root, "**", "*.jsonl"), recursive=True)
        if os.path.getmtime(f) > cutoff
    ]
    for path in files:
        try:
            fh = open(path, errors="ignore")
        except OSError:
            continue
        with fh:
            for line in fh:
                if '"usage"' not in line:
                    continue
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                msg = rec.get("message") or {}
                usage = msg.get("usage")
                if not isinstance(usage, dict):
                    continue
                rid = rec.get("requestId") or msg.get("id")
                if rid in seen:  # one API call spans many transcript lines
                    continue
                seen.add(rid)
                key = (
                    msg.get("model", "?"),
                    "subagent" if rec.get("isSidechain") else "main",
                )
                row = rows[key]
                row[0] += usage.get("input_tokens", 0)
                row[1] += usage.get("cache_creation_input_tokens", 0)
                row[2] += usage.get("cache_read_input_tokens", 0)
                row[3] += usage.get("output_tokens", 0)
                row[4] += 1
    return rows, len(files), len(seen)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--selfcheck", action="store_true")
    args = ap.parse_args()
    if args.selfcheck:
        selfcheck()
        return

    rows, nfiles, nreqs = collect(args.days)
    if args.json:
        print(
            json.dumps(
                {
                    "days": args.days,
                    "files": nfiles,
                    "requests": nreqs,
                    "rows": [
                        {"model": k[0], "ctx": k[1], "input": v[0], "cache_write": v[1],
                         "cache_read": v[2], "output": v[3], "requests": v[4]}
                        for k, v in rows.items()
                    ],
                },
                indent=2,
            )
        )
        return

    print(f"last {args.days}d — {nfiles} sessions, {nreqs} requests (deduped)")
    print(f"{'model':<22}{'ctx':<10}{'reqs':>7}{'in':>12}{'cache-wr':>12}{'cache-rd':>14}{'out':>10}")
    total = [0, 0, 0, 0]
    sub = 0
    for key, val in sorted(rows.items(), key=lambda x: -sum(x[1][:4])):
        print(f"{key[0]:<22}{key[1]:<10}{val[4]:>7}{val[0]:>12,}{val[1]:>12,}{val[2]:>14,}{val[3]:>10,}")
        for i in range(4):
            total[i] += val[i]
        if key[1] == "subagent":
            sub += sum(val[:4])
    grand = sum(total)
    print(f"{'TOTAL':<32}{'':>7}{total[0]:>12,}{total[1]:>12,}{total[2]:>14,}{total[3]:>10,}")
    if grand and nreqs:
        print(f"\nsub-agent share : {sub * 100 / grand:.1f}% of all tokens")
        print(f"avg context/req : {total[2] // nreqs:,} cache-read tokens")


def selfcheck() -> None:
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "s.jsonl")
        call = {
            "requestId": "r1",
            "isSidechain": True,
            "message": {"model": "m", "usage": {"input_tokens": 5, "output_tokens": 7,
                                                "cache_read_input_tokens": 100}},
        }
        with open(p, "w") as fh:
            fh.write(json.dumps(call) + "\n")
            fh.write(json.dumps(call) + "\n")  # same requestId repeated
            fh.write("not json\n")             # malformed line tolerated
            fh.write(json.dumps({"message": {"usage": None}}) + "\n")
        rows, nfiles, nreqs = collect(1, root=d)
        assert nfiles == 1, nfiles
        assert nreqs == 1, f"dedupe failed: counted {nreqs} requests, expected 1"
        (key, val), = rows.items()
        assert key == ("m", "subagent"), key
        assert val[0] == 5 and val[3] == 7 and val[2] == 100, val
        assert collect(1, root=os.path.join(d, "nope"))[2] == 0, "empty root must be 0"
    print("selfcheck OK — dedupe by requestId, malformed lines skipped, empty root safe")


if __name__ == "__main__":
    sys.exit(main())
