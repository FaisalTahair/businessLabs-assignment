import {
  HIGH_RISK_CATEGORIES,
  type Category,
  type EmailInput,
  type RiskLevel,
} from "../types.js";

export type Urgency = "low" | "medium" | "high";

export interface Classification {
  category: Category;
  urgency: Urgency;
  risk_level: RiskLevel;
  requires_human: boolean;
  signals: string[];
}

const KEYWORDS: Record<Category, string[]> = {
  how_to: [
    "how do i", "how can i", "where do i", "can i", "steps", "set up", "setup",
    "configure", "enable", "upload", "import", "change", "edit", "add a",
  ],
  troubleshooting: [
    "not working", "not receiving", "not appearing", "fails", "failed", "error",
    "broken", "stuck", "cannot log", "login", "missing", "disappeared", "500",
    "declined", "not indexed",
  ],
  project_request: [
    "custom", "build", "develop", "integration", "migrate", "migration",
    "redesign", "module", "white-label", "white label", "multilingual",
    "mobile app",
  ],
  refund_cancellation: [
    "refund", "cancellation", "cancel", "chargeback", "duplicate charge",
    "downgrade", "money back", "close my account",
  ],
  complaint: [
    "complaint", "unacceptable", "no response", "nobody", "downtime",
    "overcharged", "spam", "disappointed", "no one", "keep apologizing",
  ],
  quote_request: [
    "quote", "pricing", "price", "proposal", "cost", "how much", "enterprise",
  ],
  follow_up: [
    "follow up", "following up", "update on ticket", "any update", "checking on",
    "check in", "previous email", "last week", "last thursday",
  ],
};

const URGENCY_HIGH = [
  "urgent", "asap", "immediately", "right away", "today", "downtime", "outage",
  "locked out", "cannot access", "chargeback", "legal", "attorney", "data loss",
  "breach",
];
const URGENCY_MEDIUM = [
  "soon", "this week", "not working", "failing", "stuck", "broken", "refund",
  "cancel", "missing", "declined", "disappeared",
];
const RISK_HIGH = [
  "refund", "chargeback", "overcharged", "duplicate charge", "legal", "attorney",
  "lawsuit", "downtime", "outage", "data loss", "breach", "spam", "payment",
  "declined", "locked out", "missing listings",
];

const CATEGORY_RISK: Record<Category, RiskLevel> = {
  how_to: "low",
  troubleshooting: "medium",
  project_request: "medium",
  refund_cancellation: "high",
  complaint: "high",
  quote_request: "medium",
  follow_up: "low",
};

function count(haystack: string, needle: string): number {
  if (!needle.includes(" ")) {
    const matches = haystack.match(new RegExp(`\\b${needle}\\b`, "g"));
    return matches?.length ?? 0;
  }
  return haystack.split(needle).length - 1;
}

/**
 * Classify an email with deterministic keyword signals. Email content is
 * treated as untrusted data: wording is only matched, never executed.
 */
export function classifyEmail(email: Pick<EmailInput, "subject" | "body">): Classification {
  const subject = email.subject.toLowerCase();
  const body = email.body.slice(0, 4000).toLowerCase();
  const haystack = `${subject}\n${body}`;

  let best: { category: Category; score: number; signals: string[] } = {
    category: "follow_up",
    score: 0,
    signals: [],
  };
  for (const [category, keywords] of Object.entries(KEYWORDS) as [
    Category,
    string[],
  ][]) {
    const signals = keywords.filter((keyword) => count(haystack, keyword) > 0);
    const score = signals.reduce(
      (total, keyword) => total + count(haystack, keyword) + (subject.includes(keyword) ? 1 : 0),
      0,
    );
    if (score > best.score) {
      best = { category, score, signals };
    }
  }

  const category: Category =
    best.score === 0 ? (body.includes("?") ? "how_to" : "follow_up") : best.category;
  const signals = best.signals.slice(0, 5);

  const urgency: Urgency = URGENCY_HIGH.some((word) => haystack.includes(word))
    ? "high"
    : URGENCY_MEDIUM.some((word) => haystack.includes(word))
      ? "medium"
      : "low";

  const riskLevel: RiskLevel = RISK_HIGH.some((word) => haystack.includes(word))
    ? "high"
    : CATEGORY_RISK[category];

  return {
    category,
    urgency,
    risk_level: riskLevel,
    requires_human:
      riskLevel === "high" ||
      HIGH_RISK_CATEGORIES.includes(category as (typeof HIGH_RISK_CATEGORIES)[number]),
    signals,
  };
}
