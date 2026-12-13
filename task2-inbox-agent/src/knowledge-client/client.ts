import {
  KnowledgeQueryResponseSchema,
  type KnowledgeQueryResponse,
} from "../types.js";

export type KnowledgeResult =
  | { status: "ok"; response: KnowledgeQueryResponse }
  | { status: "service_unavailable"; reason: string };

export interface KnowledgeClientOptions {
  baseUrl?: string;
  timeoutMs?: number;
  retries?: number;
  fetchImpl?: typeof fetch;
}

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));

/** Typed client for the Knowledge Brain; never invents answers on failure. */
export class KnowledgeClient {
  private readonly baseUrl: string;
  private readonly timeoutMs: number;
  private readonly retries: number;
  private readonly fetchImpl: typeof fetch;

  constructor(options: KnowledgeClientOptions = {}) {
    this.baseUrl = (
      options.baseUrl ??
      process.env.KNOWLEDGE_BRAIN_URL ??
      "http://127.0.0.1:8001"
    ).replace(/\/+$/, "");
    this.timeoutMs = options.timeoutMs ?? 10_000;
    this.retries = options.retries ?? 2;
    this.fetchImpl = options.fetchImpl ?? fetch;
  }

  async query(question: string, topK = 5): Promise<KnowledgeResult> {
    const payload = JSON.stringify({ question, top_k: topK });
    let lastReason = "knowledge brain request failed";

    for (let attempt = 0; attempt <= this.retries; attempt += 1) {
      if (attempt > 0) {
        await sleep(Math.min(250 * 2 ** attempt, 2_000));
      }
      try {
        const response = await this.fetchImpl(
          `${this.baseUrl}/query`,
          {
            method: "POST",
            headers: { "content-type": "application/json" },
            body: payload,
            signal: AbortSignal.timeout(this.timeoutMs),
          },
        );
        if (response.status >= 500) {
          lastReason = `knowledge brain returned ${response.status}`;
          continue;
        }
        if (!response.ok) {
          return {
            status: "service_unavailable",
            reason: `knowledge brain rejected the query (${response.status})`,
          };
        }
        const parsed = KnowledgeQueryResponseSchema.safeParse(
          await response.json(),
        );
        if (!parsed.success) {
          return {
            status: "service_unavailable",
            reason: "knowledge brain returned an unexpected response shape",
          };
        }
        return { status: "ok", response: parsed.data };
      } catch (error) {
        lastReason = error instanceof Error ? error.message : String(error);
      }
    }

    return { status: "service_unavailable", reason: lastReason };
  }
}
