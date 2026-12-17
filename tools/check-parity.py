#!/usr/bin/env python3
"""Check stable Studio parity rows and fail release mode on open obligations."""
import argparse
import collections
import json
from pathlib import Path
import re
import sys

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--release", action="store_true")
    parser.add_argument("--ledger", type=Path, default=Path(__file__).resolve().parents[1] / "docs/parity-gaps.json")
    args = parser.parse_args()
    rows = json.loads(args.ledger.read_text(encoding="utf-8"))
    seen = set()
    counts = collections.Counter()
    if not isinstance(rows, list) or not rows:
        raise ValueError("empty or invalid gap registry")
    for row in rows:
        ident = row["id"]
        if not re.fullmatch(r"ST-\d{3}", ident) or ident in seen:
            raise ValueError(f"duplicate or invalid ID: {ident}")
        seen.add(ident)
        if row["phase"] not in {"P0", "P1", "P2", "P3"}:
            raise ValueError(f"{ident}: invalid phase")
        for field in ("area", "benchmark", "capability", "acceptance", "owner"):
            if not isinstance(row[field], str) or not row[field].strip():
                raise ValueError(f"{ident}: missing {field}")
        state = row["status"]
        if state not in {"open", "partial", "blocked", "verified"}:
            raise ValueError(f"{ident}: invalid status")
        if state == "verified":
            proof = row.get("verification")
            if not isinstance(proof, dict) or not re.fullmatch(r"[a-f0-9]{40}", proof.get("commit", "")):
                raise ValueError(f"{ident}: verified without a pinned code commit")
            if not all(isinstance(proof.get(k), str) and proof[k].strip() for k in ("test", "reviewer", "artifact")):
                raise ValueError(f"{ident}: verified without proof, test and reviewer")
            if not proof["artifact"].startswith("https://"):
                raise ValueError(f"{ident}: expected a retained HTTPS evidence link")
        counts[state] += 1
    mandatory = {f"ST-{i:03d}" for i in range(1, 47)}
    if not mandatory.issubset(seen):
        raise ValueError(f"baseline IDs removed: {sorted(mandatory - seen)}")
    print(f"{len(rows)} parity gaps: " + ", ".join(f"{counts[k]} {k}" for k in ("verified", "partial", "blocked", "open")))
    return int(args.release and counts["verified"] != len(rows))

if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError) as exc:
        sys.exit(f"Invalid parity ledger: {exc}")
