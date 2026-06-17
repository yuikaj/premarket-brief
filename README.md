# premarket-brief

A semi-automated **LLM agent** that produces a daily pre-market research brief for a personal
US-equity watchlist. Each trading day before the open, it gathers overnight news and SEC
filings, then generates a plain-language brief with **explicit confidence levels, counter-views,
and a hard fact-vs-speculation split** — built so the model assists judgment instead of
replacing it.

> **Design philosophy:** *assist the decision, don't make it.* Every take ships with its
> evidence, a opposing view, and a confidence grade. All output is labeled "not investment advice."

## Why it's interesting (engineering)

This is a personal project, but it's structured around the problems that matter in applied LLM
systems — grounding, calibration, and hallucination control:

| Component | What it does | Concept |
|-----------|--------------|---------|
| `src/verify.py` | Pre-render structural guard: every claim must be tagged `fact` or `opinion`, and every fact must back-link to a source, or the brief is rejected | Grounding / hallucination control |
| `src/calibration.py` | Snapshots each call's stance (lean / confidence / evidence / counter-view), then scores it against later outcomes so the system gets better-calibrated over time | Calibration loop |
| `src/edgar.py` | Deterministic data layer — `ticker → CIK`, fetch recent 10-Q/10-K/8-K filings with source links (the LLM only *interprets*, never invents the data) | Deterministic-vs-generative separation |
| `src/news_cache.py` | `sha256(title\|url)` dedup so already-covered news is skipped across days | Idempotent ingestion |
| `src/trading_calendar.py` | Computes NYSE/Nasdaq holidays algorithmically (no hard-coded yearly tables) | Maintainability |

The split between a **deterministic data layer** (filings, calendar, dedup) and a **generative
interpretation layer** (the LLM's plain-language take) is deliberate — it keeps the facts
verifiable and confines the model to the part it's actually good at.

## How it runs

Semi-automated, three steps (LLM analysis runs through a Claude subscription — no API key, no
unattended batch jobs):

```bash
# 1. Build today's empty draft from your watchlist
python3.9 daily_brief.py --plan

# 2. The LLM searches overnight news per holding and fills the draft

# 3. Render → dedup → MD + HTML report on disk
python3.9 daily_brief.py --render
```

## Setup

```bash
pip3.9 install -r requirements.txt          # (stdlib-heavy; minimal deps)
cp .env.example .env                        # add keys only if you enable optional features
cp config/watchlist.example.json config/watchlist.json   # your holdings stay local (gitignored)
python3.9 src/db.py                         # init SQLite schema
```

Your real `watchlist.json` (shares + cost basis), `.env`, the SQLite DB, drafts, and reports are
all gitignored — nothing personal leaves your machine.

## Stack

Python 3.9 (standard-library-first) · SQLite · SEC EDGAR · LLM analysis via Claude · launchd
scheduling. See `premarket-brief-PRD.md` for the full design.

---

*Personal project. Not investment advice — outputs are labeled as such and always pair a view
with its counter-view and confidence level.*
