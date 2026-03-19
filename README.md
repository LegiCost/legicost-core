# LegiCost — Open Bill Affordability Intelligence

> **Quiet, evidence-first affordability signals for NY legislation.**

[![Score NY Bill](https://github.com/legicost-core/legicost-core/actions/workflows/sponsor-score-ny.yml/badge.svg)](https://github.com/legicost-core/legicost-core/actions/workflows/sponsor-score-ny.yml)

Inspired by the work of [New Yorkers for Affordability](https://www.nysenate.gov), the [Business Council of New York State](https://www.bcnys.org), and journalism from the NY Post on cost-of-living legislation. MuckRock-style provenance: every score is traceable to a specific workflow run, commit SHA, and timestamp.

---

## Overview

LegiCost fetches NY Senate bill text, applies a layered regex-based fiscal signal detector, and produces a structured JSON "score" rating each bill as **AFFORDABLE**, **MIXED**, or **NOT AFFORDABLE**. Scores are published to GitHub Pages automatically — zero infrastructure, no servers, no database.

The system is deliberately minimal: the entire scoring pipeline is a single Python stdlib script, the CI is a single GitHub Actions workflow, and the frontend is two static HTML files.

---

## How It Works

```
[GitHub Actions workflow_dispatch]
         │
         ▼
 score_ny_bill.py
   ├── Fetches bill from nysenate.gov
   ├── Strips HTML → plain text
   ├── Detects fiscal signals (levers, dollar values, fiscal notes)
   ├── Applies scoring rules (AFFORDABLE / MIXED / NOT AFFORDABLE)
   └── Writes scores/ny/{year}/{bill}/vN.json
         │
         ▼
 build_docs_index.py
   └── Writes docs/index.json (bill catalog)
         │
         ▼
 git commit + push
         │
         ▼
 GitHub Pages deployment
   └── docs/ + scores/ → https://legicost-core.github.io/legicost-core/
```

**Uncertainty flags** are attached to every score:
| Flag | Meaning |
|------|---------|
| `U1` | No fiscal note found in bill text |
| `U2` | Fiscal impact language is ambiguous or "TBD" |
| `U3` | Bill text fetch failed — score based on limited data |
| `U4` | Policy levers detected but no dollar figures found |

---

## Getting Started

### Prerequisites
- Python 3.11+ (no external packages required — stdlib only)
- A GitHub repository with Actions enabled

### Clone
```bash
git clone https://github.com/legicost-core/legicost-core.git
cd legicost-core
```

---

## Enable GitHub Pages

1. Go to **Settings → Pages**
2. Under **Build and deployment**, set source to **GitHub Actions**
3. That's it — the workflow deploys automatically after each score

---

## First Score (workflow_dispatch)

1. Go to **Actions → Sponsor: Score NY Bill**
2. Click **Run workflow**
3. Enter bill ID: `S1464`, session year: `2025`
4. Click the green **Run workflow** button
5. In ~2 minutes, the score appears at your Pages URL

---

## Local Testing

Score a bill locally (fetches live from nysenate.gov):

```bash
python scripts/score_ny_bill.py --bill S1464 --session 2025
```

Run the self-test (no network required):

```bash
python scripts/score_ny_bill.py --self-test
```

Build the docs index from existing scores:

```bash
python scripts/build_docs_index.py --scores-dir scores --out docs/index.json
```

Validate Python syntax:

```bash
python -m py_compile scripts/score_ny_bill.py && echo "OK"
python -m py_compile scripts/build_docs_index.py && echo "OK"
```

---

## Inter Font (Optional)

The frontend uses [Inter Variable](https://rsms.me/inter/) if available:

```bash
mkdir -p docs/assets/fonts
curl -L "https://github.com/rsms/inter/raw/master/docs/font-files/Inter-VariableFont_slnt,wght.ttf" \
  -o docs/assets/fonts/Inter-Variable.woff2
```

The workflow downloads it automatically during deployment.

---

## JSON Schema

Each score file at `scores/ny/{year}/{bill_id}/vN.json`:

```json
{
  "bill_id": "S1464",
  "session_year": 2025,
  "source_url": "https://www.nysenate.gov/legislation/bills/2025/S1464",
  "rating": "AFFORDABLE",
  "uncertainty_flags": ["U1"],
  "citations": [
    { "label": "Fiscal Note / Impact Header", "excerpt": "..." }
  ],
  "impact_summary": "One sentence summarizing affordability impact.",
  "signals": {
    "fiscal_note_present": false,
    "fiscal_note_identified": false,
    "fiscal_implications_class": "none",
    "detected_levers": ["fees"],
    "dollar_values_found": []
  },
  "provenance": {
    "workflow_run_url": "https://github.com/.../actions/runs/123",
    "commit_sha": "abc123...",
    "generated_at_utc": "2025-01-01T00:00:00Z"
  },
  "version": 1,
  "timestamp_utc": "2025-01-01T00:00:00Z"
}
```

The `docs/index.json` catalog:

```json
{
  "generated_at_utc": "2025-01-01T00:00:00Z",
  "bills": [
    {
      "bill_id": "S1464",
      "session_year": 2025,
      "latest_version": 1,
      "rating": "AFFORDABLE",
      "impact_summary": "...",
      "source_url": "...",
      "timestamp_utc": "...",
      "score_path": "scores/ny/2025/S1464/v1.json"
    }
  ]
}
```

---

## Roadmap

### Phase 2: Federal / Congress.gov
- Integrate [Congress.gov API](https://api.congress.gov/) for federal bill scoring
- Add `scripts/score_federal_bill.py` and a corresponding workflow
- Expand rating taxonomy (state/federal budget impact dimensions)
- CBO score cross-reference

### Phase 3: Coverage expansion
- NY Assembly bills (A-prefix)
- Multi-session trend tracking
- Automated weekly digest

---

## Contributing

Pull requests welcome. Please:
1. Run `python scripts/score_ny_bill.py --self-test` before submitting
2. Keep all scripts stdlib-only (no pip dependencies)
3. Follow the JSON schema version (`"version": 1`) — bump if breaking

---

## License

[MIT](LICENSE) — Open source. Free forever.
