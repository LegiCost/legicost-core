# LegiCost — Crowdsourced Bill Affordability Scoring

**LegiCost** is an open-source platform that makes legislative costs transparent and accessible. Users search federal or state bills → the first sponsor pays a small credit-pack fee → an auditable affordability score is generated (AFFORDABLE / NOT AFFORDABLE / MIXED + household impacts) with full citations and uncertainty flags → the score + version history becomes permanently free for everyone.

Launch focus: **Federal** (Congress.gov) + **New York** (OpenStates + fiscal notes). MIT licensed. Community-driven refinements via paid v2+ versions.

## Why This Matters
NY lawmakers often leave fiscal impacts as "TBD" or "unknown" → hiding real costs to households, businesses, energy bills, taxes, housing, jobs. LegiCost fills the gap with transparent, evidence-based scoring — no black boxes.

## Core Principles
- **Evidence-first**: Every score cites exact bill sections + attaches official fiscal notes/CBO estimates when available.
- **Uncertainty transparent**: Flags like "U2: Official impact undetermined" or "U3: Modeled estimate only".
- **Public-good unlock**: First sponsor pays → artifact free forever.
- **Firewall**: Payments trigger computation only — never influence methodology or outputs.
- **Open & auditable**: Full version history, community forks of models.

## Current Status
- MVP in early bootstrap
- Ingestion: Targeting OpenStates bulk NY dumps + Congress.gov API
- Scoring: v1 lever extraction + transparent multipliers
- Payments: Stripe credit packs (internal 25¢ triggers)
- Scope: Federal + NY only

## Roadmap (short-term)
- Week 1–2: Ingestion pipelines (OpenStates NY + Congress.gov caching)
- Week 3: v1 scoring stub + PDF output
- Week 4: Basic frontend search + sponsor flow (test mode)
- Beta: Seed 10–15 NY bills + federal examples

## Contributing
Star/watch the repo. Issues/PRs welcome — start with ingestion or scoring ideas. See CONTRIBUTING.md (coming soon).

## License
MIT — see [LICENSE](LICENSE)

Questions? Open an issue or reach out.
