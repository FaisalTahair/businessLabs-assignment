import { z } from "zod";

export const CategorySchema = z.enum([
  "how_to",
  "troubleshooting",
  "project_request",
  "refund_cancellation",
  "complaint",
  "quote_request",
  "follow_up",
]);
export type Category = z.infer<typeof CategorySchema>;

/** Categories that must always be reviewed by a human, regardless of autonomy streak. */
export const HIGH_RISK_CATEGORIES = [
  "refund_cancellation",
  "complaint",
  "quote_request",
  "project_request",
] as const satisfies readonly Category[];
export type HighRiskCategory = (typeof HIGH_RISK_CATEGORIES)[number];

export const RiskLevelSchema = z.enum(["low", "medium", "high"]);
export type RiskLevel = z.infer<typeof RiskLevelSchema>;

export const SplitSchema = z.enum(["dev", "test"]);
export type Split = z.infer<typeof SplitSchema>;

export const EmailInputSchema = z
  .object({
    id: z.string().min(1),
    split: SplitSchema,
    sender: z.string().email(),
    subject: z.string().min(1),
    body: z.string().min(1),
    expected_category: CategorySchema.optional(),
    risk_level: RiskLevelSchema.optional(),
    expected_behavior: z.string().optional(),
    requires_escalation: z.boolean().optional(),
  })
  .strict();
export type EmailInput = z.infer<typeof EmailInputSchema>;

export const SourceSchema = z
  .object({
    title: z.string(),
    url: z.string(),
    snippet: z.string().default(""),
    score: z.number().min(0).max(1).nullable().optional(),
  })
  .strict();
export type Source = z.infer<typeof SourceSchema>;

/** Mirrors the Task 1 `/query` response contract. */
export const KnowledgeQueryResponseSchema = z
  .object({
    answer: z.string(),
    sources: z.array(SourceSchema).default([]),
    escalated: z.boolean().default(false),
    status: z.string().default("ok"),
    needs_human: z.boolean().default(false),
  })
  .strict();
export type KnowledgeQueryResponse = z.infer<typeof KnowledgeQueryResponseSchema>;

export const NextActionSchema = z.enum([
  "send_reply",
  "request_more_info",
  "escalate_human",
  "no_action",
]);
export type NextAction = z.infer<typeof NextActionSchema>;

export const DraftResponseSchema = z
  .object({
    category: CategorySchema,
    summary: z.string().min(1),
    suggested_reply: z.string().min(1),
    sources: z.array(SourceSchema).default([]),
    risk_level: RiskLevelSchema,
    requires_human_approval: z.boolean(),
    next_action: NextActionSchema,
    prompt_version: z.string().default("v1.0"),
  })
  .strict();
export type DraftResponse = z.infer<typeof DraftResponseSchema>;

export const ReviewActionSchema = z
  .object({
    email_id: z.string().min(1),
    action: z.enum(["approve", "edit", "reject"]),
    edited_reply: z.string().optional(),
    generated_draft: DraftResponseSchema.optional(),
    reviewer: z.string().min(1),
    notes: z.string().optional(),
  })
  .strict();
export type ReviewAction = z.infer<typeof ReviewActionSchema>;

export const AutonomyStatusSchema = z
  .object({
    enabled: z.boolean(),
    mode: z.enum(["auto", "draft_only"]),
    daily_limit: z.number().int().nonnegative(),
    sent_today: z.number().int().nonnegative(),
    last_run_at: z.string().nullable(),
    updated_at: z.string(),
    consecutive_approvals: z.number().int().nonnegative().default(0),
    required_consecutive_approvals: z.number().int().positive().default(20),
    high_risk_categories: z.array(CategorySchema).default([...HIGH_RISK_CATEGORIES]),
  })
  .strict();
export type AutonomyStatus = z.infer<typeof AutonomyStatusSchema>;
