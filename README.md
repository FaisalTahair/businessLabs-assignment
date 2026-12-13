# AI Project — Three Task Agents + Ops Console

A local, end-to-end demo of three production-shaped AI tasks that share one
knowledge service:

| Port | Service | What it does |
| --- | --- | --- |
| `8000` | UI console | Static console that exercises all three APIs |
| `8001` | Task 1 — Knowledge Brain | Crawls/indexes support docs, answers with citations, escalates when evidence is thin; exposed as a **shared HTTP service** |
| `8002` | Task 2 — Inbox Agent | Classifies inbound email, assigns risk, decides human review, drafts replies |
| `8003` | Task 3 — Meeting-to-Scope | Turns a call transcript into scope, estimate, proposal, diff and approval-gated send |

Task 2 and Task 3 do not keep their own copy of the docs: they call Task 1 on
`8001` (see `KNOWLEDGE_BRAIN_URL`). Every LLM step has a deterministic local
fallback, so the whole stack runs without API keys.

## Prerequisites

- Python 3.11+ (Task 1 and Task 3)
- Node.js 24+ (Task 2 runs TypeScript through `tsx`)
- Dependencies installed per service: a virtualenv +
  `pip install -r requirements.txt` in `task1-knowledge-brain` and
  `task3-meeting-to-scope`, and `npm install` in `task2-inbox-agent`

## Environment

```bash
cp .env.example .env
```

`.env` is git-ignored and never committed. Fill in `ANTHROPIC_API_KEY` only if
you want live model calls; leave it empty for offline/deterministic behaviour.
Other settings (crawl delay, page cap, sitemap URL, media dir, model id) are
documented inline in `.env.example`.

## Run everything

```bash
python run_all.py
```

Then open <http://127.0.0.1:8000>. `Ctrl+C` stops the UI and all three
services. Ports `8001`–`8003` must be free.

## Evaluate

```bash
python shared-docs/run_evals.py
```

Runs the frozen 20+20+20 case set against the live services, writes
`shared-docs/evals_results.csv`, and regenerates `EVALS.md`. Missing API keys
produce `pending` rows rather than invented scores.

## Test

```bash
python -m pytest
```

Run from a service directory, or from the repo root to collect every service's
suite.

Build chat history is exported under `shared-docs/opencode-sessions/`.
