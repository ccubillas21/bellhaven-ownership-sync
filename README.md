# Bellhaven ownership sync

Keeps the CRM's parent-company links in step with Bellhaven Senior Living's website.
Every day it reads the website and the CRM, proposes each fix with its evidence, and writes a fix only after a person approves it.

## How it works

```mermaid
graph TD
  A[Website pages] --> C[Match and score<br/>each location]
  B[CRM accounts and contacts] --> C
  C --> D[Proposals with evidence]
  D --> E{Decided before?}
  E -- yes --> F[Skipped]
  E -- no --> G[Review queue]
  G --> H{Reviewer}
  H -- reject --> I[Remembered,<br/>nothing written]
  H -- approve --> J[Guards, write,<br/>read back, audit log]
```

1. **Scrape** (`src/pull.py`, `src/scrape.py`). Every community page, including the one linked only from the home page. The run checks its own count against the number the website states about itself (35) and stops if they differ.
2. **Match** (`src/match.py`). A match needs the exact full address (cleaned street + zip) plus one more exact signal: name, administrator or phone. Nothing fuzzy decides. Every card shows a score out of 100 with its breakdown. When the rule is not met, the card still shows the suggested fix, flagged for the reviewer's call.
3. **Billing rule** (`src/rules.py`). An account with revenue history AND money owed never changes parent. It is left exactly as it is, a new account is created under Bellhaven, and the old one gets `chow_current_account`.
4. **Review** (`src/app.py`). Approve, reject, or set Needs Review. An approval re-fetches the account (a changed account makes the proposal stale), runs the guards, writes, reads the account back and compares every field, and logs before and after.
5. **Re-runs** (`src/store.py`). Every decision is saved with a fingerprint of the proposal and its evidence. A later run skips anything decided, approved or rejected, and skips accounts already flagged as a duplicate or a change of ownership. A rejected proposal comes back only if the evidence changes.

The guards run on every write, whoever clicks approve: no re-parenting an account with revenue history and money owed, no second account for the same facility, nothing but the link on a change-of-ownership account, and revenue or money owed are never copied to a new account.

## Run it

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                     # then add your CRM token
.venv/bin/python -m pytest -q            # tests run on a made-up website and a fake CRM
.venv/bin/python src/run.py --print      # read the website and the CRM, print the proposals, touch nothing
.venv/bin/python src/app.py              # rehearsal: the review app on an in-memory copy of the CRM
.venv/bin/python src/run.py              # the daily job: update the real review queue (still read-only on the CRM)
.venv/bin/python src/app.py --live       # the review app; approving writes to the CRM
.venv/bin/python src/final_check.py      # after the queue is worked
```

Open the app at `http://127.0.0.1:5057`. Rehearsal is the default, so nothing reaches the real CRM unless the app is started with `--live`.

## Decisions and checks

- `docs/SPEC.md`: the spec the build followed.
- `docs/DECISIONS.md`: every decision, with the reason and what was not chosen.
- `docs/QA.md`: what was checked, and every mistake the AI made with how it was caught.

## Change a rule

Every rule, weight and mapping is in `config.toml`: the score weights, which signals count as the second signal, which website fields are proposed as fixes, the care-type wording, street abbreviations, and the answer to a tie. Change a line and run `src/run.py --print` to see the proposals change.

## Schedule

`schedule/crontab.txt` holds the cron line (daily, 6:00 AM). The scheduled run only proposes.

## What is left out on purpose

- Moving contacts when two accounts are deduplicated, and updating administrators from the website.
- Syncing phone numbers (one line in `config.toml` turns it on).
- Waiting several days before flagging a location that left the website.
- Any AI call inside the pipeline. AI was used to build it and to check it.

## Layout

| Path | What it is |
|---|---|
| `config.toml` | Every rule, weight and mapping |
| `src/pull.py`, `src/scrape.py` | Fetch the website pages; parse them into locations |
| `src/match.py` | Matching, scoring, proposals (pure functions) |
| `src/rules.py` | The billing rule and the guards (pure functions) |
| `src/apply.py` | The only code that writes to the CRM |
| `src/store.py` | Local SQLite: runs, proposals and decisions, audit log |
| `src/run.py`, `src/final_check.py` | The daily job; the final check |
| `src/app.py`, `src/templates/` | The review app |
| `src/crm.py` | The API client (read-only unless live) and the fake CRM for tests |
| `tests/` | Made-up website and CRM, one case per trap |
| `tools/explore.py` | Read-only evidence explorer used during analysis |
