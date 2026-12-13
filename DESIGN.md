# Design — Three Task Agents on a Shared Knowledge Service

## 1. Business problem

A small support/solutions organisation loses time in three places at once:

1. **Answering the same product questions.** Knowledge lives in support docs and
   sitemaps; people re-read them, and answers arrive without citations.
2. **Triaging a support inbox.** Every message needs a category, a risk call, a
   decision about whether a human must touch it, and a safe draft reply.
3. **Turning sales calls into delivery commitments.** Transcripts become scope
   and estimates, but scope creep and unapproved promises reach customers.

The three tasks are one business loop: *what do we know* (Task 1), *what did the
customer ask* (Task 2), *what did we promise* (Task 3). The design therefore
makes Task 1 a shared service instead of three separate RAG stacks, and puts
explicit human gates in front of anything that spends money or commits the
company.

## 2. Architecture

```mermaid
flowchart LR
    subgraph UI["Ops console :8000"]
        C[Static UI]
    end

    subgraph T1["Task 1 — Knowledge Brain :8001"]
        KAPI[FastAPI /ask /ingest]
        RET[Crawl · chunk · index · retrieve]
        KDB[(knowledge_brain.db)]
        KAPI --> RET --> KDB
    end

    subgraph T2["Task 2 — Inbox Agent :8002"]
        IAPI[Node/TS draft API]
        IENG[Classify · risk · route · draft]
        IDB[(inbox.db)]
        IAPI --> IENG --> IDB
    end

    subgraph T3["Task 3 — Meeting-to-Scope :8003"]
        SAPI[FastAPI /transcript /scope /proposal /diff /send]
        SENG[Extract · scope · estimate · diff · gate]
        SDB[(scopes.db)]
        SAPI --> SENG --> SDB
    end

    C -->|HTTP| KAPI
    C -->|HTTP| IAPI
    C -->|HTTP| SAPI
    IENG -->|citations| KAPI
    SENG -->|citations| KAPI
    EXT[Anthropic API\noptional, key-gated] -.-> KAPI
    EXT -.-> IENG
    EXT -.-> SENG
```

The only cross-task dependency is **Task 1 over HTTP**. Tasks 2 and 3 receive
citations, not a second index, so a fix to retrieval improves all three tasks
and no task can silently disagree about "the truth".

All three processes are started side by side by `run_all.py`, which also serves
the static `ui/` directory on `8000` and terminates every child on `Ctrl+C`.

## 3. Agent roles

| Agent | Responsibility | Deterministic fallback |
| --- | --- | --- |
| **Knowledge agent** (T1) | Crawl sitemap within limits, chunk, index, retrieve `top_k`, answer only with sources, else `insufficient_evidence` | Lexical/keyword retrieval and extractive answers |
| **Inbox agent** (T2) | Category, risk level, `needs_human`, draft reply that avoids money/refund/commitment language | Rule-based classifier + template reply |
| **Scope agent** (T3) | Extract requirements, build scope, estimate, proposal, diff against baseline, require approval before send | Deterministic transcript parsing (`use_claude=false`) |

Each agent is a service with a narrow API. The UI and the eval runner are the
only clients; neither embeds task logic.

## 4. SQLite schemas (logical)

SQLite is used because the workload is single-node, the data fits on disk, and a
file database keeps the demo reproducible and inspectable. One database per
service (git-ignored as `*.db`).

**Task 1 — `knowledge_brain.db`**

| Table | Purpose | Key fields |
| --- | --- | --- |
| `articles` | Crawled source pages | source_url, title, content, content_hash, lastmod, is_active |
| `chunks` | Retrieval units | article_id, chunk_index, content, token_count, embedding_json, is_active |
| `article_images` | Screenshot memory | article_id, image_url, local_path, alt_text, description, labels, vision_model, error |
| `escalations` | Human-expert queue | question, reason, status, resolution, resolved_at |
| `ingestion_manifest` | Resumable crawl ledger | source_url, status, lastmod, content_hash, run_id, pages_fetched, error |

**Task 2 — `inbox.db`**

| Table | Purpose | Key fields |
| --- | --- | --- |
| `reviews` | Human feedback on drafts | email_id, action, generated_draft, final_sent_reply, prompt_version, category, risk_level, reviewer |
| `sent_emails` | Auto-send ledger | email_id, sent_at |
| `prompt_versions` | Prompt history | version, notes, created_at |

The 50-email data pack lives in `data/emails.json`; the database stores only outcomes and learning state.

**Task 3 — `scopes.db`**

| Table | Purpose | Key fields |
| --- | --- | --- |
| `projects` | Client/project registry | project_id, client_name, created_at, updated_at |
| `scopes` | Versioned scope documents | project_id, version, document_json, created_at |
| `proposals` | Client-facing proposal | project_id, version, document_json, created_at |
| `approvals` | Human approval record | project_id, version, reviewer, decision, comments, created_at |
| `sends` | Send audit | project_id, version, recipient, sent_at |

Ids are stable integers, timestamps are UTC, and JSON is used only for
structured documents that are written and read as a unit.

## 5. Safety guardrails

**Untrusted input isolation.** Web pages, emails and transcripts are data, never
instructions. They are parsed into fields/snippets, quoted in prompts, and never
executed or allowed to alter tool routing. Task 1 answers only from retrieved
chunks and returns `insufficient_evidence` rather than free-form knowledge.

**20-approval autonomy gate (Task 2).** A category becomes eligible for
auto-send only after 20 consecutive human approvals without edits. A rejection,
an edit, or a high-risk classification keeps the category behind the human gate.
This streak is stored in `reviews` and exposed by `/autonomy`.

**Baseline diff & approval lock (Task 3).** Every revision is diffed against the
last approved baseline. A revision cannot be sent until a named reviewer
approves that exact version; edits after approval require a fresh approval.
`risk_level=high` in Task 2 always forces `needs_human=true`.

**Fail-closed defaults.** Missing API keys, empty indexes and thin evidence
degrade to escalation, not invention. Eval rows that cannot run are marked
`pending`, never scored.

## 6. Model and storage choices

- **Models:** `claude-sonnet-4-5` as `DEFAULT_MODEL` for drafting and query
  steps, invoked only when `ANTHROPIC_API_KEY` is present. The prompt experiment
  compares `v1.0` vs `v1.1` at fixed rates (`EVAL_INPUT_USD_PER_MTOK=3`,
  `EVAL_OUTPUT_USD_PER_MTOK=15`); those are assumptions, not billing.
- **Storage:** SQLite for state, plain files for media under `MEDIA_DIR`
  (git-ignored), no external vector store. Retrieval is `top_k` over a local
  index, configured per profile (`config-A=5`, `config-B=3`).
- **Transport:** HTTP/JSON on loopback only; no auth layer because nothing is
  exposed beyond `127.0.0.1`. Adding remote exposure would require auth and
  request signing first.

## 7. Deferred features

- Auth, multi-tenant isolation and remote deployment.
- A real vector database and embedding refresh pipeline.
- Streaming responses and background ingestion jobs.
- Connectors for live email (IMAP/Gmail) and calendar/meeting sources.
- Human UI for approval workflows beyond the minimal console.
- Cost dashboards based on provider billing exports.

## 8. Current limitations (honest)

- **Offline deterministic fallbacks.** With no `ANTHROPIC_API_KEY`, all services
  run on rules and extraction. This keeps the demo reproducible but does not
  measure model quality; the prompt comparison is entirely `pending`.
- **Task 1 retrieval readiness.** The recorded run passes 35% (7/20) in both
  profiles because the local index returned `insufficient_evidence` for most
  answerable questions. That is a real index-state result, not a scoring bug.
- **Task 2 decision calibration.** 45% pass; failures are dominated by
  `needs_human` mismatches, and the safety check is a regex over a small
  money/commitment vocabulary.
- **Task 3 is structural, not semantic.** 100% reflects deterministic
  assertions over one transcript per profile, not 20 independent model runs.
- **Scoring is rubric-based**, lexically checked and not human-graded.
- **No metered cost.** Local services report zero spend; real provider usage is
  not visible through these APIs.
- **Loopback-only, single-user.** Concurrency, persistence across machines and
  crash recovery are untested at load.

## 9. Next steps

1. Ingest a versioned knowledge snapshot and make index freshness a first-class
   metric before judging answer quality.
2. Add human-scored samples and paraphrase-aware term checks to the eval runner.
3. Run the `v1.0` vs `v1.1` prompt experiment in CI with a scoped key, and track
   `evals_results.csv` over time.
4. Add an approval UI that shows the diff and approval count, then records the
   lock.
5. Load-test the shared Task 1 service, since it is the single dependency of
   Tasks 2 and 3.
