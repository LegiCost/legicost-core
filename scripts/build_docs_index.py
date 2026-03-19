#!/usr/bin/env python3
"""
build_docs_index.py — LegiCost Docs Index Builder
===================================================
Scans the scores/ directory recursively for all v*.json score files,
picks the latest version for each bill, and writes a unified
docs/index.json manifest for the frontend to consume.

Usage:
    python scripts/build_docs_index.py
    python scripts/build_docs_index.py --scores-dir scores --out docs/index.json

Design:
    - Zero external deps (stdlib only)
    - Deterministic JSON output (sort_keys, indent=2, trailing newline)
    - Safe: if a score file is malformed, it is skipped with a warning
    - Sorted by timestamp_utc descending (newest scored bills first)
"""

import argparse
import json
import pathlib
import re
import sys
from datetime import datetime, timezone


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def find_all_score_files(scores_root: pathlib.Path) -> list[pathlib.Path]:
    """
    Recursively find all files matching the vN.json pattern under scores_root.
    Returns a sorted list of paths for deterministic processing.
    """
    if not scores_root.exists():
        print(f"[build-index] Scores directory does not exist: {scores_root}", file=sys.stderr)
        return []

    # Pattern: scores/ny/{year}/{bill_id}/vN.json
    # We match any v*.json under the scores root to be forward-compatible
    found = sorted(scores_root.rglob("v*.json"))
    print(f"[build-index] Found {len(found)} score file(s)", file=sys.stderr)
    return found


def parse_version_number(path: pathlib.Path) -> int:
    """
    Extract the integer N from a filename like v3.json.
    Returns 0 if the filename doesn't match, so it sorts last.
    """
    m = re.match(r'^v(\d+)\.json$', path.name)
    return int(m.group(1)) if m else 0


def load_score_file(path: pathlib.Path) -> dict | None:
    """
    Load and validate a score JSON file.
    Returns the parsed dict on success, None on any error.
    """
    try:
        content = path.read_text(encoding="utf-8")
        data = json.loads(content)
        # Minimal validation: must have bill_id and rating
        if not isinstance(data, dict):
            raise ValueError("Root is not a JSON object")
        if "bill_id" not in data:
            raise ValueError("Missing 'bill_id' field")
        if "rating" not in data:
            raise ValueError("Missing 'rating' field")
        return data
    except (json.JSONDecodeError, UnicodeDecodeError, FileNotFoundError, ValueError, OSError) as exc:
        print(f"[build-index] Skipping malformed score file {path}: {exc}", file=sys.stderr)
        return None


def group_by_bill(score_files: list[pathlib.Path]) -> dict[str, list[pathlib.Path]]:
    """
    Group score file paths by their canonical bill key: "{session}/{bill_id}".
    This handles the directory structure scores/ny/{session}/{bill_id}/vN.json.
    Falls back to using the parent directory name as the key.
    """
    groups: dict[str, list[pathlib.Path]] = {}
    for path in score_files:
        # Expected layout: .../ny/{session}/{bill_id}/vN.json
        # bill_dir = the directory containing the vN.json files
        bill_dir = path.parent
        # Use the last two path components as the key: session/bill_id
        parts = bill_dir.parts
        if len(parts) >= 2:
            key = f"{parts[-2]}/{parts[-1]}"  # e.g. "2025/S1464"
        else:
            key = str(bill_dir)
        groups.setdefault(key, []).append(path)
    return groups


def select_latest_version(paths: list[pathlib.Path]) -> pathlib.Path:
    """
    Given a list of vN.json paths for the same bill, return the one with the
    highest version number.
    """
    return max(paths, key=parse_version_number)


def make_bill_entry(score: dict, score_path: pathlib.Path, scores_root: pathlib.Path) -> dict:
    """
    Build the summary dict for docs/index.json from a full score dict.
    Computes a relative score_path from the scores_root parent.
    """
    # Compute a clean relative path (e.g. "scores/ny/2025/S1464/v1.json")
    # that is relative to the repo root (parent of scores_root)
    try:
        rel = score_path.relative_to(scores_root.parent)
        score_path_str = str(rel)
    except ValueError:
        # If path is not relative to parent, fall back to str
        score_path_str = str(score_path)

    # Determine latest version number from filename
    latest_version = parse_version_number(score_path)

    return {
        "bill_id": score.get("bill_id", "UNKNOWN"),
        "session_year": score.get("session_year", 0),
        "latest_version": latest_version,
        "rating": score.get("rating", "MIXED"),
        "impact_summary": score.get("impact_summary", ""),
        "source_url": score.get("source_url", ""),
        "timestamp_utc": score.get("timestamp_utc", ""),
        "score_path": score_path_str,
    }


# ---------------------------------------------------------------------------
# Main build logic
# ---------------------------------------------------------------------------

def build_index(scores_root: pathlib.Path) -> dict:
    """
    Scan scores_root, find all scored bills, pick the latest version of each,
    and build the full index structure.
    Returns the index dict (not yet written to disk).
    """
    score_files = find_all_score_files(scores_root)

    if not score_files:
        print("[build-index] No score files found. Writing empty index.", file=sys.stderr)
        return {
            "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bills": [],
        }

    # Group by bill identifier
    groups = group_by_bill(score_files)
    print(f"[build-index] Processing {len(groups)} unique bill(s)", file=sys.stderr)

    bill_entries = []
    for bill_key, paths in groups.items():
        # Pick the highest-versioned file for this bill
        latest_path = select_latest_version(paths)
        score = load_score_file(latest_path)
        if score is None:
            # Malformed — try the next-latest version
            remaining = sorted(paths, key=parse_version_number, reverse=True)
            for fallback_path in remaining[1:]:
                score = load_score_file(fallback_path)
                if score is not None:
                    latest_path = fallback_path
                    break
        if score is None:
            print(f"[build-index] No valid score file for {bill_key}, skipping.", file=sys.stderr)
            continue

        entry = make_bill_entry(score, latest_path, scores_root)
        bill_entries.append(entry)
        print(f"[build-index]   {bill_key} → {latest_path.name} ({entry['rating']})", file=sys.stderr)

    # Sort by timestamp_utc descending (newest scored bills first)
    # Bills without a timestamp go to the end
    bill_entries.sort(
        key=lambda e: e.get("timestamp_utc") or "",
        reverse=True,
    )

    return {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "bills": bill_entries,
    }


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="LegiCost: Build docs/index.json from scored bills.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--scores-dir", metavar="PATH", default="scores",
        help="Root directory containing scored bill JSON files (default: scores/)",
    )
    parser.add_argument(
        "--out", metavar="PATH", default="docs/index.json",
        help="Output path for the index JSON (default: docs/index.json)",
    )
    args = parser.parse_args()

    scores_root = pathlib.Path(args.scores_dir)
    out_path = pathlib.Path(args.out)

    # Build the index
    index = build_index(scores_root)

    # Ensure the output directory exists
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # Write deterministic JSON (sort_keys, indent=2, trailing newline)
    json_str = json.dumps(index, indent=2, sort_keys=True) + "\n"
    out_path.write_text(json_str, encoding="utf-8")

    bill_count = len(index["bills"])
    print(f"[build-index] Wrote {out_path} ({bill_count} bill(s))")


if __name__ == "__main__":
    main()
