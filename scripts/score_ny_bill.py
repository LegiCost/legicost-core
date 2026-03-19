#!/usr/bin/env python3
"""
score_ny_bill.py — LegiCost NY Bill Affordability Scorer
=========================================================
Fetches a NY Senate bill page, extracts fiscal signals, and writes a
structured JSON score file with versioning and provenance metadata.

Usage:
    python scripts/score_ny_bill.py --bill S1464 --session 2025
    python scripts/score_ny_bill.py --bill S1464 --session 2025 \
        --out-dir scores/ny/2025/S1464 \
        --run-url https://github.com/org/repo/actions/runs/123 \
        --commit-sha abc123
    python scripts/score_ny_bill.py --self-test

Design philosophy:
    - Zero external deps (stdlib only)
    - Graceful degradation: always writes a score even if fetch fails
    - Deterministic, versioned JSON output
    - MuckRock-style provenance: every score traceable to a workflow run + commit
"""

import argparse
import html
import json
import pathlib
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

# Base URL for NY Senate bill pages
NY_SENATE_BASE = "https://www.nysenate.gov/legislation/bills/{session}/{bill_id}"
NY_SENATE_PRINT = "https://www.nysenate.gov/legislation/bills/{session}/{bill_id}/amendment/original/print"

# Output schema version — bump when schema breaks backward compat
SCHEMA_VERSION = 1

# Max fetch retries
MAX_FETCH_RETRIES = 3

# Max versioning retries (guard against races)
MAX_VERSION_RETRIES = 10

# Request timeout in seconds
FETCH_TIMEOUT = 30

# ---------------------------------------------------------------------------
# Regex patterns — layered fiscal signal detection
# ---------------------------------------------------------------------------

# Matches "fiscal note", "fiscal impact", "fiscal implications"
FISCAL_HEAD_RE = re.compile(r'fiscal\s+(?:note|impact|implications?)', re.I)

# Matches dollar values like $1,234,567.89 million / billion / thousand
FISCAL_VALUE_RE = re.compile(
    r'\$[\d,]+(?:\.\d+)?(?:\s*(?:million|billion|thousand))?', re.I
)

# Matches sentences containing cost/spending language (up to 120 chars after keyword)
FISCAL_NARRATIVE_RE = re.compile(
    r'(?:cost|expend|appropriat|revenue|savings?|offset)[^.]{0,120}\.', re.I | re.S
)

# Simple "fiscal note" presence check
FISCAL_NOTE_RE = re.compile(r'fiscal\s+note', re.I)

# "Fiscal note by/from/prepared/required" — indicates an official fiscal note is attached
FISCAL_NOTE_IDENT_RE = re.compile(
    r'fiscal\s+note\s+(?:by|from|prepared|required)', re.I
)

# "None" fiscal implications — strong signal for affordability
FISCAL_NONE_RE = re.compile(
    r'fiscal\s+(?:note|impact|implications?)[^.]{0,80}none[^.]{0,40}\.', re.I | re.S
)

# Uncertainty language patterns
FISCAL_UNCERTAIN_RE = re.compile(
    r'(?:to\s+be\s+determined|undetermined|unknown|cannot\s+be\s+determined|'
    r'indeterminate|fiscal\s+impact\s+is\s+(?:unknown|unclear|uncertain))',
    re.I
)

# ---------------------------------------------------------------------------
# Lever patterns — identify policy mechanisms that drive cost
# ---------------------------------------------------------------------------

LEVER_FEES = re.compile(r'\bfee[s]?\b', re.I)
LEVER_TAXES = re.compile(r'\btax(?:es|ation)?\b', re.I)
LEVER_MANDATES = re.compile(r'\bmandat(?:e[sd]?|ing|ory)\b', re.I)
LEVER_APPROPRIATIONS = re.compile(r'\bappropriat(?:e[sd]?|ion[s]?|ing)\b', re.I)

# Map lever name → compiled regex
LEVERS = {
    "fees": LEVER_FEES,
    "taxes": LEVER_TAXES,
    "mandates": LEVER_MANDATES,
    "appropriations": LEVER_APPROPRIATIONS,
}

# "Heavy" levers that alone suggest NOT AFFORDABLE or at least MIXED
HEAVY_LEVERS = {"taxes", "appropriations"}


# ---------------------------------------------------------------------------
# HTML utilities
# ---------------------------------------------------------------------------

def strip_html_tags(raw_html: str) -> str:
    """
    Remove all HTML tags and decode HTML entities, returning plain text.
    Also normalizes excessive whitespace.
    """
    # Remove <script> and <style> blocks entirely (with their content)
    text = re.sub(r'<(script|style)[^>]*>.*?</\1>', ' ', raw_html, flags=re.S | re.I)
    # Remove remaining tags
    text = re.sub(r'<[^>]+>', ' ', text)
    # Decode HTML entities (e.g. &amp; → &, &#8217; → ')
    text = html.unescape(text)
    # Collapse whitespace runs
    text = re.sub(r'[ \t]+', ' ', text)
    text = re.sub(r'\n{3,}', '\n\n', text)
    return text.strip()


# ---------------------------------------------------------------------------
# Fetch helpers
# ---------------------------------------------------------------------------

def fetch_url(url: str, retries: int = MAX_FETCH_RETRIES) -> tuple[str, bool]:
    """
    Fetch a URL and return (text_content, success_bool).
    On failure returns ('', False) — caller must handle gracefully.
    """
    headers = {
        # Identify as a bot scraper; some sites block empty user-agents
        "User-Agent": (
            "LegiCostBot/1.0 (+https://github.com/legicost-core; "
            "open-source affordability research)"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=FETCH_TIMEOUT) as resp:
                raw = resp.read()
                # Try UTF-8 first, fall back to latin-1 (NY Senate uses both)
                try:
                    return raw.decode("utf-8"), True
                except UnicodeDecodeError:
                    return raw.decode("latin-1", errors="replace"), True
        except urllib.error.HTTPError as exc:
            print(f"[fetch] HTTP {exc.code} on attempt {attempt}/{retries}: {url}",
                  file=sys.stderr)
            if exc.code in (404, 410):
                # Permanent error — no point retrying
                return "", False
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            print(f"[fetch] Error on attempt {attempt}/{retries}: {exc}", file=sys.stderr)
        if attempt < retries:
            time.sleep(2 ** attempt)  # Exponential back-off: 2s, 4s
    return "", False


def fetch_bill_text(bill_id: str, session: str) -> tuple[str, str, bool]:
    """
    Try multiple URL patterns for a NY Senate bill.
    Returns (plain_text, source_url, success_bool).
    """
    urls = [
        # Primary: bill landing page
        NY_SENATE_BASE.format(session=session, bill_id=bill_id),
        # Secondary: print/text view (often has cleaner fiscal note)
        NY_SENATE_PRINT.format(session=session, bill_id=bill_id),
    ]
    for url in urls:
        print(f"[fetch] Trying: {url}", file=sys.stderr)
        raw_html, ok = fetch_url(url)
        if ok and raw_html:
            return strip_html_tags(raw_html), url, True
    # Return the primary URL as source even on failure (for provenance)
    return "", urls[0], False


# ---------------------------------------------------------------------------
# Scoring engine
# ---------------------------------------------------------------------------

def detect_levers(text: str) -> list[str]:
    """Return list of lever names detected in text."""
    found = []
    for name, pattern in LEVERS.items():
        if pattern.search(text):
            found.append(name)
    return found


def extract_citations(text: str) -> list[dict]:
    """
    Extract short citation excerpts for the fiscal note section.
    Returns list of {label, excerpt} dicts.
    """
    citations = []

    # Try to find the fiscal note section header and grab the next 400 chars
    m = FISCAL_HEAD_RE.search(text)
    if m:
        excerpt = text[m.start(): m.start() + 400].strip()
        # Truncate at sentence boundary if possible
        period_idx = excerpt.find('.', 60)
        if period_idx != -1:
            excerpt = excerpt[:period_idx + 1]
        citations.append({
            "label": "Fiscal Note / Impact Header",
            "excerpt": excerpt[:300],
        })

    # Extract dollar-value sentences
    for mv in FISCAL_VALUE_RE.finditer(text):
        # Find the sentence containing this value
        start = max(0, mv.start() - 120)
        end = min(len(text), mv.end() + 120)
        snippet = text[start:end].strip()
        citations.append({
            "label": "Dollar Figure",
            "excerpt": snippet[:300],
        })
        if len(citations) >= 5:
            break

    # Extract narrative cost sentences
    for mn in FISCAL_NARRATIVE_RE.finditer(text):
        excerpt = mn.group(0).strip()
        if excerpt not in [c["excerpt"] for c in citations]:
            citations.append({
                "label": "Fiscal Narrative",
                "excerpt": excerpt[:300],
            })
        if len(citations) >= 8:
            break

    return citations


def classify_fiscal_implications(text: str) -> str:
    """
    Classify the fiscal implications as one of:
      "none"         — explicit statement of no cost
      "uncertain"    — TBD / unknown language found
      "cost"         — dollar figures or spending language found
      "unclassified" — no clear signal
    """
    # Check for explicit "none" fiscal impact
    if FISCAL_NONE_RE.search(text):
        return "none"
    # Check for uncertainty language
    if FISCAL_UNCERTAIN_RE.search(text):
        return "uncertain"
    # Check for dollar amounts
    if FISCAL_VALUE_RE.search(text):
        return "cost"
    # Check for fiscal narrative (cost language in sentences)
    if FISCAL_NARRATIVE_RE.search(text):
        return "cost"
    return "unclassified"


def score_text(text: str, bill_id: str, session: str, source_url: str) -> dict:
    """
    Core scoring logic. Returns a complete score dict (minus provenance/path fields).

    Rating values:
        AFFORDABLE     — strong evidence of no significant fiscal burden
        NOT AFFORDABLE — evidence of significant cost/tax/mandate
        MIXED          — signals conflict or are inconclusive
    """
    # --- Detect signals ---
    fiscal_note_present = bool(FISCAL_NOTE_RE.search(text))
    fiscal_note_ident = bool(FISCAL_NOTE_IDENT_RE.search(text))
    fiscal_implications_class = classify_fiscal_implications(text)
    detected_levers = detect_levers(text)
    dollar_values = FISCAL_VALUE_RE.findall(text)
    has_heavy_levers = bool(set(detected_levers) & HEAVY_LEVERS)

    # --- Compute uncertainty flags ---
    # U1: No fiscal note found at all
    # U2: Fiscal implications section exists but language is unclear
    # U3: Bill text fetch failed or partial (set by caller)
    # U4: Levers detected but no dollar amounts — cost size unknown
    uncertainty_flags = []
    if not fiscal_note_present:
        uncertainty_flags.append("U1")  # No fiscal note
    if fiscal_implications_class == "uncertain":
        uncertainty_flags.append("U2")  # Indeterminate language
    if detected_levers and not dollar_values:
        uncertainty_flags.append("U4")  # Levers without figures

    # --- Determine rating ---
    # Tier 1: Strongest AFFORDABLE signal
    # Explicit "none" fiscal impact AND no heavy levers → AFFORDABLE
    if fiscal_implications_class == "none" and not has_heavy_levers:
        rating = "AFFORDABLE"
        impact_summary = (
            "Bill language indicates no significant fiscal impact on taxpayers "
            "and no heavy spending levers (taxes/appropriations) were detected."
        )

    # Tier 2: Clear cost signals → NOT AFFORDABLE
    elif (
        fiscal_implications_class == "cost"
        and (dollar_values or has_heavy_levers)
        and not uncertainty_flags
    ):
        rating = "NOT AFFORDABLE"
        top_val = dollar_values[0] if dollar_values else "unspecified amount"
        impact_summary = (
            f"Bill references fiscal costs ({top_val}) with active spending levers "
            f"({', '.join(detected_levers or ['unspecified'])}). "
            "Affordability impact is negative."
        )

    # Tier 3: Uncertainty language → MIXED
    elif fiscal_implications_class == "uncertain":
        rating = "MIXED"
        impact_summary = (
            "Fiscal impact is explicitly marked as undetermined or unknown. "
            "Affordability cannot be assessed without further fiscal analysis."
        )

    # Tier 4: Heavy levers present but cost size unclear → MIXED
    elif has_heavy_levers and not dollar_values:
        rating = "MIXED"
        impact_summary = (
            f"Spending levers detected ({', '.join(detected_levers)}) but no "
            "dollar figures found. Fiscal impact size is unclear."
        )

    # Tier 5: Some levers, some cost narrative, no official fiscal note → MIXED
    elif detected_levers or fiscal_implications_class == "cost":
        rating = "MIXED"
        impact_summary = (
            f"Bill contains potential cost signals ({', '.join(detected_levers or ['narrative'])}) "
            "but overall fiscal picture is inconclusive."
        )

    # Tier 6: No signals at all → AFFORDABLE with uncertainty
    else:
        rating = "AFFORDABLE"
        if "U1" not in uncertainty_flags:
            uncertainty_flags.append("U1")
        impact_summary = (
            "No fiscal note or significant spending levers detected. "
            "Absence of evidence is not evidence of absence; independent review advised."
        )

    # --- Extract citations ---
    citations = extract_citations(text)
    if not citations:
        citations = [{
            "label": "No excerpts found",
            "excerpt": "No fiscal note language was identified in the fetched bill text.",
        }]

    now_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    return {
        "bill_id": bill_id,
        "session_year": int(session),
        "source_url": source_url,
        "rating": rating,
        "uncertainty_flags": sorted(set(uncertainty_flags)),
        "citations": citations[:8],  # Cap at 8 citations
        "impact_summary": impact_summary,
        "signals": {
            "fiscal_note_present": fiscal_note_present,
            "fiscal_note_identified": fiscal_note_ident,
            "fiscal_implications_class": fiscal_implications_class,
            "detected_levers": detected_levers,
            "dollar_values_found": dollar_values[:5],
        },
        "provenance": {
            "workflow_run_url": "",   # Filled in by caller via --run-url
            "commit_sha": "",         # Filled in by caller via --commit-sha
            "generated_at_utc": now_utc,
        },
        "version": SCHEMA_VERSION,
        "timestamp_utc": now_utc,
    }


# ---------------------------------------------------------------------------
# Versioned output
# ---------------------------------------------------------------------------

def resolve_next_version(out_dir: pathlib.Path) -> int:
    """
    Scan out_dir for existing vN.json files and return the next version number.
    E.g. if v1.json and v2.json exist, returns 3.
    """
    if not out_dir.exists():
        return 1
    existing = list(out_dir.glob("v*.json"))
    if not existing:
        return 1
    versions = []
    for p in existing:
        m = re.match(r'^v(\d+)\.json$', p.name)
        if m:
            versions.append(int(m.group(1)))
    return max(versions) + 1 if versions else 1


def write_score(score: dict, out_dir: pathlib.Path) -> pathlib.Path:
    """
    Write score JSON to out_dir/vN.json with atomic versioning.
    Returns the path written.
    Retries up to MAX_VERSION_RETRIES times on race conditions.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    for attempt in range(MAX_VERSION_RETRIES):
        version = resolve_next_version(out_dir)
        out_path = out_dir / f"v{version}.json"

        # Use exclusive creation (O_EXCL semantics via mode 'x') so that if
        # another process writes the same version file between our glob scan
        # and our write, we get FileExistsError rather than silently clobbering.
        json_str = json.dumps(score, indent=2, sort_keys=True) + "\n"
        try:
            with open(out_path, "x", encoding="utf-8") as fh:
                fh.write(json_str)
            print(f"[write] Score written to {out_path}", file=sys.stderr)
            return out_path
        except FileExistsError:
            print(f"[write] Race detected on {out_path.name}, retrying...", file=sys.stderr)
            continue

    raise RuntimeError(f"Could not write score after {MAX_VERSION_RETRIES} attempts (race condition?)")


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------

MOCK_BILL_TEXT_AFFORDABLE = """
FISCAL NOTE — Not required. This legislation has no fiscal impact on
the state or local governments. The bill directs the Department of
Health to issue informational guidance at no additional cost.
Fiscal implications: None.
"""

MOCK_BILL_TEXT_NOT_AFFORDABLE = """
FISCAL NOTE — Prepared by the Division of Budget.
This bill would appropriate $4,200,000 from the General Fund for
the expansion of broadband infrastructure across rural counties.
The legislation imposes a new tax on telecommunications providers
and mandates matching appropriations from county governments.
"""

MOCK_BILL_TEXT_MIXED = """
FISCAL NOTE — Required. The fiscal impact of this legislation is
to be determined. The bill may create new fee structures but the
revenue potential is unknown at this time.
"""


def run_self_test() -> None:
    """
    Validate the scoring engine against known mock texts.
    Prints 'SELF TEST PASSED' and exits 0 on success.
    Exits 1 with error details on failure.
    """
    print("[self-test] Running scoring self-test...", file=sys.stderr)

    REQUIRED_KEYS = {
        "bill_id", "session_year", "source_url", "rating",
        "uncertainty_flags", "citations", "impact_summary",
        "signals", "provenance", "version", "timestamp_utc",
    }
    REQUIRED_SIGNAL_KEYS = {
        "fiscal_note_present", "fiscal_implications_class",
        "detected_levers", "dollar_values_found",
    }
    REQUIRED_PROVENANCE_KEYS = {
        "workflow_run_url", "commit_sha", "generated_at_utc",
    }

    failures = []

    # --- Test 1: Affordable bill ---
    score1 = score_text(MOCK_BILL_TEXT_AFFORDABLE, "S0001", "2025",
                        "https://example.com/S0001")
    if score1["rating"] != "AFFORDABLE":
        failures.append(
            f"Test1 AFFORDABLE: expected AFFORDABLE, got {score1['rating']}"
        )
    missing = REQUIRED_KEYS - score1.keys()
    if missing:
        failures.append(f"Test1: missing keys {missing}")
    missing_sig = REQUIRED_SIGNAL_KEYS - score1["signals"].keys()
    if missing_sig:
        failures.append(f"Test1: missing signal keys {missing_sig}")
    missing_prov = REQUIRED_PROVENANCE_KEYS - score1["provenance"].keys()
    if missing_prov:
        failures.append(f"Test1: missing provenance keys {missing_prov}")

    # --- Test 2: Not Affordable bill ---
    score2 = score_text(MOCK_BILL_TEXT_NOT_AFFORDABLE, "S0002", "2025",
                        "https://example.com/S0002")
    if score2["rating"] not in ("NOT AFFORDABLE", "MIXED"):
        failures.append(
            f"Test2 NOT_AFFORDABLE: expected NOT AFFORDABLE or MIXED, got {score2['rating']}"
        )

    # --- Test 3: Mixed / uncertain bill ---
    score3 = score_text(MOCK_BILL_TEXT_MIXED, "S0003", "2025",
                        "https://example.com/S0003")
    if score3["rating"] != "MIXED":
        failures.append(
            f"Test3 MIXED: expected MIXED, got {score3['rating']}"
        )
    if "U2" not in score3["uncertainty_flags"]:
        failures.append(
            f"Test3 MIXED: expected U2 flag, got {score3['uncertainty_flags']}"
        )

    # --- Test 4: JSON serialization round-trip ---
    for i, sc in enumerate([score1, score2, score3], 1):
        try:
            serialized = json.dumps(sc, indent=2, sort_keys=True)
            parsed = json.loads(serialized)
            if parsed["bill_id"] != sc["bill_id"]:
                failures.append(f"Test{i} JSON round-trip: bill_id mismatch")
        except (TypeError, ValueError, json.JSONDecodeError) as exc:
            failures.append(f"Test{i} JSON serialization failed: {exc}")

    # --- Test 5: Lever detection ---
    lever_text = "This bill imposes a new tax and mandates additional fees on residents."
    levers = detect_levers(lever_text)
    for expected in ["fees", "taxes", "mandates"]:
        if expected not in levers:
            failures.append(f"Test5 lever detection: '{expected}' not found in {levers}")

    if failures:
        print("[self-test] FAILED:", file=sys.stderr)
        for f in failures:
            print(f"  ✗ {f}", file=sys.stderr)
        sys.exit(1)

    print("SELF TEST PASSED")
    sys.exit(0)


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        description="LegiCost: Score a NY Senate bill for affordability impact.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument(
        "--bill", metavar="BILL_ID",
        help="NY Senate bill ID (e.g. S1464)",
    )
    parser.add_argument(
        "--session", metavar="YEAR", default="2025",
        help="Legislative session year (default: 2025)",
    )
    parser.add_argument(
        "--out-dir", metavar="PATH", default=None,
        help=(
            "Output directory for score JSON (default: scores/ny/{session}/{bill_id}). "
            "Score is written as vN.json (next available version)."
        ),
    )
    parser.add_argument(
        "--run-url", metavar="URL", default="",
        help="GitHub Actions workflow run URL for provenance",
    )
    parser.add_argument(
        "--commit-sha", metavar="SHA", default="",
        help="Git commit SHA for provenance",
    )
    parser.add_argument(
        "--self-test", action="store_true",
        help="Run internal scoring self-test and exit",
    )
    args = parser.parse_args()

    # Handle self-test mode early (no bill ID required)
    if args.self_test:
        run_self_test()
        return  # run_self_test calls sys.exit() directly

    # Validate required arguments for normal scoring mode
    if not args.bill:
        parser.error("--bill is required (e.g. --bill S1464)")

    bill_id = args.bill.upper().strip()
    session = args.session.strip()

    # Validate bill ID format (letters + digits only, like S1464 or A12345)
    if not re.match(r'^[A-Z]\d+[A-Z]?$', bill_id):
        print(f"[error] Invalid bill ID format: {bill_id!r}. "
              "Expected format like S1464 or A12345.", file=sys.stderr)
        sys.exit(1)

    # Validate session year
    if not re.match(r'^\d{4}$', session):
        print(f"[error] Invalid session year: {session!r}. Expected 4-digit year.", file=sys.stderr)
        sys.exit(1)

    # Resolve output directory
    if args.out_dir:
        out_dir = pathlib.Path(args.out_dir)
    else:
        out_dir = pathlib.Path("scores") / "ny" / session / bill_id

    print(f"[score] Scoring {bill_id} (session {session})", file=sys.stderr)

    # --- Fetch bill text ---
    text, source_url, fetch_ok = fetch_bill_text(bill_id, session)

    # --- Score ---
    score = score_text(
        text if fetch_ok else "",
        bill_id,
        session,
        source_url,
    )

    # Inject U3 flag if fetch failed
    if not fetch_ok:
        flags = score["uncertainty_flags"]
        if "U3" not in flags:
            flags.append("U3")
            score["uncertainty_flags"] = sorted(set(flags))
        score["impact_summary"] = (
            "Bill text could not be fetched. Score is based on absence of data. "
            "All ratings under U3 should be treated as provisional."
        )

    # Inject provenance from CLI args
    score["provenance"]["workflow_run_url"] = args.run_url
    score["provenance"]["commit_sha"] = args.commit_sha

    # --- Write versioned output ---
    written_path = write_score(score, out_dir)

    # Print the path so the calling shell/workflow can reference it
    print(written_path)


if __name__ == "__main__":
    main()
