import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

import { draftEmail } from "./drafting/drafter.js";
import {
  DuplicateSendError,
  getAutonomyStatus,
  recordReview,
  requiresHumanApproval,
} from "./feedback/store.js";
import { KnowledgeClient } from "./knowledge-client/client.js";
import {
  DraftResponseSchema,
  EmailInputSchema,
  type Category,
  type EmailInput,
  type RiskLevel,
} from "./types.js";

const dbPath = join(mkdtempSync(join(tmpdir(), "inbox-smoke-")), "smoke.db");

const email: EmailInput = EmailInputSchema.parse({
  id: "smoke-001",
  split: "dev",
  sender: "smoke@example.com",
  subject: "How do I add a listing?",
  body: "I cannot find where to add my first listing. Can you help?",
});

const client = new KnowledgeClient({
  fetchImpl: async () =>
    new Response(
      JSON.stringify({
        answer: "Open Dashboard > Listings and choose Add Listing.",
        sources: [
          { title: "Adding listings", url: "https://example.com/listings", snippet: "Steps", score: 0.9 },
        ],
        escalated: false,
        status: "ok",
        needs_human: false,
      }),
      { status: 200, headers: { "content-type": "application/json" } },
    ),
});

const draft = await draftEmail(email, { client });
DraftResponseSchema.parse(draft);
assert.equal(draft.prompt_version, "v1.0");
assert.equal(draft.sources.length, 1);
assert.equal(draft.requires_human_approval, false);
console.log("PASS draft generation");

const approve = (
  id: string,
  finalReply = "Answer",
  category: Category = "how_to",
  riskLevel: RiskLevel = "low",
) =>
  recordReview(
    {
      emailId: id,
      action: "approve",
      generatedDraft: "Answer",
      finalSentReply: finalReply,
      category,
      riskLevel,
      reviewer: "smoke",
    },
    dbPath,
  );

for (let index = 0; index < 3; index += 1) approve(`reset-${index}`);
assert.equal(getAutonomyStatus(dbPath).consecutive_approvals, 3);
recordReview(
  {
    emailId: "reset-edit",
    action: "edit",
    generatedDraft: "Answer",
    finalSentReply: "Answer with a human edit",
    category: "how_to",
    riskLevel: "low",
    reviewer: "smoke",
  },
  dbPath,
);
assert.equal(getAutonomyStatus(dbPath).consecutive_approvals, 0);
console.log("PASS edit resets streak");

for (let index = 0; index < 20; index += 1) approve(`streak-${index}`);
const autonomy = getAutonomyStatus(dbPath);
assert.equal(autonomy.consecutive_approvals, 20);
assert.equal(autonomy.enabled, true);
assert.equal(autonomy.mode, "auto");
console.log("PASS 20 consecutive approvals unlock autonomy");

approve("high-risk", "Answer", "refund_cancellation", "high");
assert.equal(getAutonomyStatus(dbPath).consecutive_approvals, 20);
assert.equal(requiresHumanApproval("refund_cancellation"), true);
console.log("PASS high-risk categories stay gated");

assert.throws(() => approve("streak-0"), DuplicateSendError);
console.log("PASS duplicate send blocked");

const offline = await draftEmail(email, {
  client: new KnowledgeClient({
    fetchImpl: async () => {
      throw new Error("connection refused");
    },
    retries: 0,
  }),
});
assert.equal(offline.requires_human_approval, true);
assert.equal(offline.next_action, "escalate_human");
assert.deepEqual(offline.sources, []);
console.log("PASS safe fallback when knowledge service is unavailable");
