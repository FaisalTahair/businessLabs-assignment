import { readFileSync } from "node:fs";
import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { fileURLToPath, pathToFileURL } from "node:url";

import { draftEmail } from "./drafting/drafter.js";
import {
  DuplicateSendError,
  getAutonomyStatus,
  getFeedback,
  recordReview,
} from "./feedback/store.js";
import {
  DraftResponseSchema,
  EmailInputSchema,
  ReviewActionSchema,
  type EmailInput,
} from "./types.js";

const PORT = Number(process.env.PORT ?? 8002);
const emails: EmailInput[] = EmailInputSchema.array().parse(
  JSON.parse(
    readFileSync(fileURLToPath(new URL("../data/emails.json", import.meta.url)), "utf8"),
  ),
);

function sendJson(response: ServerResponse, status: number, payload: unknown): void {
  const body = JSON.stringify(payload);
  response.writeHead(status, {
    "content-type": "application/json; charset=utf-8",
    "content-length": Buffer.byteLength(body),
    "access-control-allow-origin": "*",
  });
  response.end(body);
}

async function readJson(request: IncomingMessage): Promise<unknown> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > 1_000_000) throw new Error("request body too large");
    chunks.push(chunk as Buffer);
  }
  if (chunks.length === 0) return {};
  return JSON.parse(Buffer.concat(chunks).toString("utf8"));
}

function findEmail(id: string): EmailInput | undefined {
  return emails.find((email) => email.id === id);
}

async function handle(
  request: IncomingMessage,
  response: ServerResponse,
): Promise<void> {
  const url = new URL(request.url ?? "/", `http://127.0.0.1:${PORT}`);
  const path = url.pathname;

  if (request.method === "OPTIONS") {
    response.writeHead(204, {
      "access-control-allow-origin": "*",
      "access-control-allow-methods": "GET, POST, OPTIONS",
      "access-control-allow-headers": "content-type",
    });
    response.end();
    return;
  }

  if (request.method === "GET" && path === "/health") {
    sendJson(response, 200, { status: "ok", service: "inbox-agent", emails: emails.length });
    return;
  }

  if (request.method === "GET" && path === "/emails") {
    const split = url.searchParams.get("split");
    const filtered = split ? emails.filter((email) => email.split === split) : emails;
    sendJson(response, 200, { emails: filtered, count: filtered.length });
    return;
  }

  if (request.method === "GET" && path === "/autonomy") {
    sendJson(response, 200, getAutonomyStatus());
    return;
  }

  if (request.method === "GET" && path === "/feedback") {
    const limit = Number(url.searchParams.get("limit") ?? 100);
    sendJson(response, 200, { reviews: getFeedback(Number.isFinite(limit) ? limit : 100) });
    return;
  }

  const draftMatch = path.match(/^\/emails\/([^/]+)\/draft$/);
  if (request.method === "POST" && draftMatch) {
    const email = findEmail(decodeURIComponent(draftMatch[1] ?? ""));
    if (!email) {
      sendJson(response, 404, { error: "email not found" });
      return;
    }
    sendJson(response, 200, await draftEmail(email));
    return;
  }

  const reviewMatch = path.match(/^\/emails\/([^/]+)\/review$/);
  if (request.method === "POST" && reviewMatch) {
    const emailId = decodeURIComponent(reviewMatch[1] ?? "");
    const email = findEmail(emailId);
    if (!email) {
      sendJson(response, 404, { error: "email not found" });
      return;
    }
    const body = ReviewActionSchema.parse(await readJson(request));
    const draft = body.generated_draft
      ? DraftResponseSchema.parse(body.generated_draft)
      : await draftEmail(email);
    const generatedDraft = draft.suggested_reply;
    const outcome = recordReview({
      emailId,
      action: body.action,
      generatedDraft,
      finalSentReply:
        body.action === "edit" ? (body.edited_reply ?? generatedDraft) : generatedDraft,
      category: draft.category,
      riskLevel: draft.risk_level,
      reviewer: body.reviewer,
      notes: body.notes,
      promptVersion: draft.prompt_version,
    });
    sendJson(response, 200, outcome);
    return;
  }

  sendJson(response, 404, { error: "not found" });
}

export function createInboxServer() {
  return createServer((request, response) => {
    handle(request, response).catch((error: unknown) => {
      if (error instanceof DuplicateSendError) {
        sendJson(response, 409, { error: error.message });
        return;
      }
      const message = error instanceof Error ? error.message : "unexpected error";
      sendJson(response, 400, { error: message });
    });
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const server = createInboxServer();
  server.on("error", (error: NodeJS.ErrnoException) => {
    const reason =
      error.code === "EADDRINUSE" ? `port ${PORT} is already in use` : error.message;
    console.error(`inbox-agent failed to start: ${reason}`);
    process.exit(1);
  });
  server.listen(PORT, "127.0.0.1", () => {
    console.log(`inbox-agent listening on http://127.0.0.1:${PORT}`);
  });
}
