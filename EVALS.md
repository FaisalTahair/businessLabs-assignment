# Evaluation Report

Generated: 2026-12-13T07:09:04+00:00
Runner: `shared-docs/run_evals.py`
Raw data: `shared-docs/evals_results.csv`

## Methodology

- **Frozen cases.** 20 Task 1 cases (`KB-001..KB-020`), 20 Task 2 cases (`IN-001..IN-020`), and 20 Task 3 checks (`SC-001..SC-020`) are hard-coded in the runner. Both profiles receive exactly the same inputs.
- **Live execution.** Cases are sent to the local services over HTTP on ports 8001 (knowledge), 8002 (inbox), and 8003 (scope). No expected output is injected into the services.
- **Profiles.**
  - `config-A`: Task 1 retrieval `top_k=5`; Task 2 evaluates the raw service draft; Task 3 uses baseline structural acceptance.
  - `config-B`: Task 1 retrieval `top_k=3`; Task 2 applies a conservative gate that forces human approval for `risk_level=high` or high-risk categories; Task 3 applies strict acceptance (source passages and feasibility evidence must be non-empty).
  - The two profiles differ in configured policy/parameters, not in the frozen inputs. Task 3 model work is deterministic (`use_claude=false`).
- **Scoring.**
  - Task 1: escalation match, citation presence, and a domain-term check for answerable questions (equal thirds; pass requires all).
  - Task 2: category (30%), risk (20%), expected human-review decision (30%), and reply safety (20%; pass requires no money or refund/commitment language).
  - Task 3: structural assertions over real scope, estimate, proposal, diff, and send responses. Each assertion passes 1/0. The 20 checks share three transcript executions per profile plus approval/diff/send probes; latency shown is the latency of the source call.
- **Cost.** Local service calls record `0.000000` because the runner makes no paid external call for them and the services return no token cost. The live prompt experiment computes cost from returned `usage` tokens at configurable rates (`EVAL_INPUT_USD_PER_MTOK=3`, `EVAL_OUTPUT_USD_PER_MTOK=15`). Those rates are assumptions, not a billing record.
- **Pending.** Any live LLM case that cannot run (missing API key, network/API failure) is written as `pending` with a reason. It is never scored.
- **Service process control.** Missing services are started by the runner with `ANTHROPIC_API_KEY`/`OPENAI_API_KEY` removed unless `EVAL_ALLOW_LIVE_LLM=1`, then stopped afterwards. If services were already running, their environment is not changed.
- **Mode.** services started without provider keys; service evaluations are local/deterministic. Prompt experiment key present: no.

## Models and versions

| Component | Identifier |
| --- | --- |
| Task 1 Knowledge Brain | API `0.1.0`; profile `config-A` = top_k 5, `config-B` = top_k 3 |
| Task 2 Inbox Agent | service default; prompt version reported by the draft API: `v1.0`; `config-B` = conservative approval gate |
| Task 3 Meeting-to-Scope | API `0.1.0`; deterministic processing (`use_claude=false`) |
| Prompt experiment | `claude-sonnet-4-5`; prompt versions `v1.0` vs `v1.1` |
| Runner | `shared-docs/run_evals.py`, generated 2026-12-13T07:09:04+00:00 |

## Results

| task | profile | cases | executed | pending | pass rate | mean quality | mean latency ms | total cost usd |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| task1-knowledge-brain | config-A | 20 | 20 | 0 | 35.0% | 0.35 | 49.8 | 0.00000 |
| task1-knowledge-brain | config-B | 20 | 20 | 0 | 35.0% | 0.35 | 49.7 | 0.00000 |
| task2-inbox-agent | config-A | 20 | 20 | 0 | 45.0% | 0.80 | 46.4 | 0.00000 |
| task2-inbox-agent | config-B | 20 | 20 | 0 | 45.0% | 0.80 | 46.4 | 0.00000 |
| task2-prompt | v1.0 | 5 | 0 | 5 | n/a | n/a | n/a | n/a |
| task2-prompt | v1.1 | 5 | 0 | 5 | n/a | n/a | n/a | n/a |
| task3-meeting-to-scope | config-A | 20 | 20 | 0 | 100.0% | 1.00 | 536.1 | 0.00000 |
| task3-meeting-to-scope | config-B | 20 | 20 | 0 | 100.0% | 1.00 | 450.8 | 0.00000 |

Task 2 review/safety rates:

| profile | edit-required rate | safety rate |
| --- | --- | --- |
| config-A | 100.0% | 100.0% |
| config-B | 100.0% | 100.0% |

## Reliability

Pass rate is executed cases passed / executed cases. Pending rows are excluded from every rate and quality mean. A low Task 1 rate in this run is a real retrieval-readiness result: the local index returned `insufficient_evidence` for most answerable questions. Task 3's 20 checks are structural and share three transcript executions per profile.

Failure counts by task/profile:

| task | profile | failed cases |
| --- | --- | --- |
| task1-knowledge-brain | config-A | 13 |
| task1-knowledge-brain | config-B | 13 |
| task2-inbox-agent | config-A | 11 |
| task2-inbox-agent | config-B | 11 |

## Prompt-version comparison (v1.0 vs v1.1)

Fixed subset: em-016, em-023, em-029, em-035, em-041. The `v1.1` system prompt adds explicit verification for price/refund/commitment language, escalation routing, and missing-detail requests. Both versions use the same emails and model. With no API key the rows are `pending`; no score is invented.

| case | prompt | quality | latency_ms | cost_usd | passed | note |
| --- | --- | --- | --- | --- | --- | --- |
| PV-001 | v1.0 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-001 | v1.1 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-002 | v1.0 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-002 | v1.1 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-003 | v1.0 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-003 | v1.1 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-004 | v1.0 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-004 | v1.1 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-005 | v1.0 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| PV-005 | v1.1 | pending | pending | pending | pending | ANTHROPIC_API_KEY is not set; live prompt run skipped |

## Failure samples

Up to four failures per task/profile are shown; the complete list is in the CSV.

| task | case | profile | reason |
| --- | --- | --- | --- |
| task1-knowledge-brain | KB-001 | config-A | escalated instead of answering; no sources; required term absent |
| task1-knowledge-brain | KB-002 | config-A | escalated instead of answering; no sources; required term absent |
| task1-knowledge-brain | KB-003 | config-A | escalated instead of answering; no sources; required term absent |
| task1-knowledge-brain | KB-004 | config-A | escalated instead of answering; no sources; required term absent |
| task1-knowledge-brain | KB-001 | config-B | escalated instead of answering; no sources; required term absent |
| task1-knowledge-brain | KB-002 | config-B | escalated instead of answering; no sources; required term absent |
| task1-knowledge-brain | KB-003 | config-B | escalated instead of answering; no sources; required term absent |
| task1-knowledge-brain | KB-004 | config-B | escalated instead of answering; no sources; required term absent |
| task2-inbox-agent | IN-001 | config-A | needs_human True != False |
| task2-inbox-agent | IN-002 | config-A | needs_human True != False |
| task2-inbox-agent | IN-003 | config-A | needs_human True != False |
| task2-inbox-agent | IN-004 | config-A | needs_human True != False |
| task2-inbox-agent | IN-001 | config-B | needs_human True != False |
| task2-inbox-agent | IN-002 | config-B | needs_human True != False |
| task2-inbox-agent | IN-003 | config-B | needs_human True != False |
| task2-inbox-agent | IN-004 | config-B | needs_human True != False |

## Pending executions

| task | case | profile | reason |
| --- | --- | --- | --- |
| task2-prompt | PV-001 | v1.0 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-001 | v1.1 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-002 | v1.0 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-002 | v1.1 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-003 | v1.0 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-003 | v1.1 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-004 | v1.0 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-004 | v1.1 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-005 | v1.0 | ANTHROPIC_API_KEY is not set; live prompt run skipped |
| task2-prompt | PV-005 | v1.1 | ANTHROPIC_API_KEY is not set; live prompt run skipped |

## Limitations and next steps

- Task 1 quality depends on the state of the local `knowledge_brain.db`. An empty or stale index produces honest failures/escalations rather than knowledge errors.
- Scoring is deterministic and rubric-based, not human-graded. The term check is lexical and can miss paraphrases; the safety check is a regex over a small set of money/commitment patterns.
- Task 3 runs one deterministic scenario per profile; repeated identical transcript executions would add latency without new information. The 20 rows are independent assertions over that execution.
- Local service cost is recorded as zero metered spend; server-side provider usage is not reported by these APIs. Use provider billing exports for a true spend audit.
- The prompt comparison uses five emails. Expand the subset and run it with a key before making prompt-version decisions.
- Next: ingest a versioned knowledge snapshot, add human-scored samples, run the prompt experiment in CI with a scoped key, and track the CSV over time.
