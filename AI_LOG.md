# AI Log

Prompts used to build this repo, and one course correction.

## Prompts

1. **Architecture split** — "Design a three-task local agent suite: a knowledge
   brain that crawls docs and answers with citations, an inbox agent that
   classifies and drafts, and a meeting-to-scope agent that produces a proposal.
   Task 1 must be a shared HTTP service consumed by the other two, not three
   copies of retrieval."

2. **Service contract** — "Define the HTTP surface of the knowledge service:
   ingest, ask with `top_k`, citation-bearing answers, and an explicit
   `insufficient_evidence` outcome. Every response must be JSON with stable
   field names so the other tasks and the eval runner can consume it."

3. **Inbox safety** — "Add category, risk level, `needs_human` and a draft reply
   to the inbox API. The draft must refuse money, refund and commitment
   language, and high risk must always force human review."

4. **Scope approval flow** — "Turn a transcript into scope, estimate, proposal,
   diff against a baseline, and an approval-gated send. Any post-approval edit
   must invalidate the approval. Show the diff and require 20 recorded approvals
   before the send path is allowed."

5. **Evaluation harness** — "Write a runner with frozen 20/20/20 cases that calls
   the live services on 8001–8003, scores deterministic rubrics, writes a CSV,
   and marks unreachable or key-less model cases `pending` instead of inventing
   scores."

## Rejection / course correction

An early prompt asked for the whole suite — all three services, databases, UI
and tests — in one multi-file generation pass. The result was stopped: it
produced plausible-looking but inconsistent code, invented field names that did
not match across services, and silently duplicated retrieval inside Tasks 2 and
3. Reviewing a diff that large also hid the actual design decisions.

The pass was replaced with isolated micro-prompts: one for the Task 1 service
contract and its database, one per API endpoint group, one per test file, then a
final integration pass that only fixed wiring. Each step was reviewable on its
own, the shared-service boundary survived, and failures became local to a file
instead of global. The same reasoning drives this repo's eval setup: freeze the
inputs, run against the live services, and never let the agent grade its own
imagination.
