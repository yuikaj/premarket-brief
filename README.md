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

## Measured: the confidence label is informative, the direction call is not

The calibration loop had been recording stances for two months without ever scoring them, so
`scripts/score_calibration.py` closes it: it pulls daily opens/closes from Nasdaq's public
historical endpoint and grades every stance deterministically. **414 stances, 41 trading days,
an 11-name watchlist.** Entry is the *open* of the day the call was made, not the prior close —
so nothing the model could already see counts toward its record.

**First, the model rarely commits.** It took a directional stance 158 times out of 414 (38%),
and when it did, 94% of the time the direction was "up" (148 long vs 10 short). Across all 414
calls it graded its own confidence as "high" exactly three times, and **all three were
"neutral / wait and see" — it never once expressed high confidence in a direction.**
That is the price of the anti-hallucination scaffolding, made numeric: the structure that
stops the model inventing also stops it committing.

**Second, the two labels behave completely differently.** At the project's own five-day review
horizon (±1% flat band):

| | hit rate | n | 95% CI |
|---|---:|---:|---|
| confidence "medium" | **48.9%** | 92 | [38.9%, 59.0%] |
| confidence "low" | **22.7%** | 22 | [10.1%, 43.4%] |
| the model's directional calls | 43.9% | 114 | [35.1%, 53.0%] |
| "always long", *same rows* | 47.4% | 114 | [38.4%, 56.5%] |

The self-reported confidence separates outcomes by **+26 pp (one-sided Fisher p = 0.022)**, and
the sign of that gap holds in all twelve horizon × flat-band specifications tested (T+1/3/5/10 ×
±0%/1%/2%), significant at T+1, T+3 and T+5 and fading by T+10. The direction call, meanwhile,
**never beats "always long" in any specification** — the gap is within noise everywhere.

> **The one-liner:** the model knows when it is guessing, but not which way.

**Limits, stated plainly.** There is no high-confidence bucket to compare against, because no
high-confidence directional call exists — the curve has two points, not three. The low bucket is
n=22 at the primary spec and its interval is wide. Because 94% of the directional calls are long,
the direction test is close to a test of "always long" by construction. Absolute hit rates swing
with the horizon (the market fell over the T+5 window and rose over T+3), so only the *ordering*
between confidence buckets, not the level, should be read as a property of the model. One
watchlist, one two-month window, one regime.

```bash
python3.9 scripts/score_calibration.py --horizon 5            # grade, don't write
python3.9 scripts/score_calibration.py --horizon 5 --write    # write outcomes back
python3.9 src/calibration.py --summary                        # the loop's own report
```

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
