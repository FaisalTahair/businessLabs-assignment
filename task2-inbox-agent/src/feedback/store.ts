import { mkdirSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import {
  HIGH_RISK_CATEGORIES,
  type AutonomyStatus,
  type Category,
  type RiskLevel,
} from "../types.js";

export const REQUIRED_CONSECUTIVE_APPROVALS = 20;
export const DEFAULT_PROMPT_VERSION = "v1.0";

const DEFAULT_DB_PATH = resolve(
  fileURLToPath(new URL("../../", import.meta.url)),
  "data/inbox.db",
);

export interface ReviewInput {
  emailId: string;
  action: "approve" | "edit" | "reject";
  generatedDraft: string;
  finalSentReply?: string | null;
  category: Category;
  riskLevel: RiskLevel;
  reviewer: string;
  notes?: string;
  promptVersion?: string;
}

export interface ReviewOutcome {
  email_id: string;
  action: ReviewInput["action"];
  sent: boolean;
  duplicate_blocked: boolean;
  consecutive_approvals: number;
  autonomy: AutonomyStatus;
}

export class DuplicateSendError extends Error {
  constructor(emailId: string) {
    super(`A reply was already sent for ${emailId}`);
    this.name = "DuplicateSendError";
  }
}

const connections = new Map<string, DatabaseSync>();

function now(): string {
  return new Date().toISOString();
}

function resolvePath(dbPath?: string): string {
  return dbPath ?? process.env.INBOX_DB_PATH ?? DEFAULT_DB_PATH;
}

function open(dbPath?: string): DatabaseSync {
  const path = resolvePath(dbPath);
  const cached = connections.get(path);
  if (cached) return cached;
  if (path !== ":memory:") {
    mkdirSync(dirname(path), { recursive: true });
  }
  const connection = new DatabaseSync(path);
  connection.exec(`
    CREATE TABLE IF NOT EXISTS prompt_versions (
      version TEXT PRIMARY KEY,
      created_at TEXT NOT NULL,
      notes TEXT
    );
    CREATE TABLE IF NOT EXISTS reviews (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      email_id TEXT NOT NULL,
      action TEXT NOT NULL CHECK (action IN ('approve', 'edit', 'reject')),
      generated_draft TEXT NOT NULL,
      final_sent_reply TEXT,
      prompt_version TEXT NOT NULL,
      category TEXT NOT NULL,
      risk_level TEXT NOT NULL,
      reviewer TEXT NOT NULL,
      notes TEXT,
      created_at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_reviews_email_id ON reviews (email_id);
    CREATE TABLE IF NOT EXISTS sent_emails (
      email_id TEXT PRIMARY KEY,
      sent_at TEXT NOT NULL
    );
  `);
  connection
    .prepare(
      "INSERT OR IGNORE INTO prompt_versions (version, created_at, notes) VALUES (?, ?, ?)",
    )
    .run(DEFAULT_PROMPT_VERSION, now(), "grounded drafting, no prices/refunds/commitments");
  connections.set(path, connection);
  return connection;
}

export function closeStore(dbPath?: string): void {
  const path = resolvePath(dbPath);
  connections.get(path)?.close();
  connections.delete(path);
}

export function isSent(emailId: string, dbPath?: string): boolean {
  const row = open(dbPath)
    .prepare("SELECT 1 AS found FROM sent_emails WHERE email_id = ?")
    .get(emailId) as { found: number } | undefined;
  return row !== undefined;
}

export function requiresHumanApproval(category: Category): boolean {
  return HIGH_RISK_CATEGORIES.includes(
    category as (typeof HIGH_RISK_CATEGORIES)[number],
  );
}

function computeStreak(connection: DatabaseSync): number {
  const rows = connection
    .prepare(
      "SELECT action, generated_draft, final_sent_reply, category FROM reviews ORDER BY id DESC",
    )
    .all() as Array<{
    action: string;
    generated_draft: string;
    final_sent_reply: string | null;
    category: string;
  }>;
  let streak = 0;
  for (const row of rows) {
    // High-risk categories are permanently gated and never count toward autonomy.
    if (requiresHumanApproval(row.category as Category)) continue;
    if (row.action === "reject") break;
    if (
      row.final_sent_reply === null ||
      row.final_sent_reply !== row.generated_draft
    ) {
      break;
    }
    streak += 1;
  }
  return streak;
}

function statusFor(connection: DatabaseSync): AutonomyStatus {
  const streak = computeStreak(connection);
  const today = now().slice(0, 10);
  const sentToday = connection
    .prepare("SELECT COUNT(*) AS total FROM sent_emails WHERE substr(sent_at, 1, 10) = ?")
    .get(today) as { total: number };
  const last = connection
    .prepare("SELECT created_at FROM reviews ORDER BY id DESC LIMIT 1")
    .get() as { created_at: string } | undefined;
  const enabled = streak >= REQUIRED_CONSECUTIVE_APPROVALS;
  return {
    enabled,
    mode: enabled ? "auto" : "draft_only",
    daily_limit: Number(process.env.AUTONOMY_DAILY_LIMIT ?? 20),
    sent_today: Number(sentToday.total),
    last_run_at: last?.created_at ?? null,
    updated_at: now(),
    consecutive_approvals: streak,
    required_consecutive_approvals: REQUIRED_CONSECUTIVE_APPROVALS,
    high_risk_categories: [...HIGH_RISK_CATEGORIES],
  };
}

export function getAutonomyStatus(dbPath?: string): AutonomyStatus {
  return statusFor(open(dbPath));
}

/** Persist a human review, enforce duplicate-send protection, return autonomy. */
export function recordReview(input: ReviewInput, dbPath?: string): ReviewOutcome {
  const connection = open(dbPath);
  const finalReply =
    input.action === "reject"
      ? null
      : (input.finalSentReply ?? input.generatedDraft);
  const willSend = input.action !== "reject";

  if (willSend && isSent(input.emailId, dbPath)) {
    throw new DuplicateSendError(input.emailId);
  }

  connection.exec("BEGIN");
  try {
    connection
      .prepare(
        `INSERT INTO reviews (
          email_id, action, generated_draft, final_sent_reply, prompt_version,
          category, risk_level, reviewer, notes, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)`,
      )
      .run(
        input.emailId,
        input.action,
        input.generatedDraft,
        finalReply,
        input.promptVersion ?? DEFAULT_PROMPT_VERSION,
        input.category,
        input.riskLevel,
        input.reviewer,
        input.notes ?? null,
        now(),
      );
    if (willSend) {
      connection
        .prepare("INSERT INTO sent_emails (email_id, sent_at) VALUES (?, ?)")
        .run(input.emailId, now());
    }
    connection.exec("COMMIT");
  } catch (error) {
    connection.exec("ROLLBACK");
    throw error;
  }

  return {
    email_id: input.emailId,
    action: input.action,
    sent: willSend,
    duplicate_blocked: false,
    consecutive_approvals: computeStreak(connection),
    autonomy: statusFor(connection),
  };
}

export interface FeedbackRow {
  id: number;
  email_id: string;
  action: string;
  generated_draft: string;
  final_sent_reply: string | null;
  prompt_version: string;
  category: string;
  risk_level: string;
  reviewer: string;
  notes: string | null;
  created_at: string;
}

export function getFeedback(limit = 100, dbPath?: string): FeedbackRow[] {
  return open(dbPath)
    .prepare("SELECT * FROM reviews ORDER BY id DESC LIMIT ?")
    .all(limit) as unknown as FeedbackRow[];
}
