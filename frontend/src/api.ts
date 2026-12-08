import { z } from "zod";
import { backendScoreSchema, decisionSchema, filterOptionsSchema, importReportSchema, projectSchema, querySchema, resultSchema } from "./models";
import type { Decision, FilterOptions, ImportReport, NewProject, Project, Query, SearchResult } from "./models";

export class ApiError extends Error {
  constructor(message: string, readonly code: string) {
    super(message);
    this.name = "ApiError";
  }
}

const mode = import.meta.env.VITE_SEARCH_MODE || "demo";
if (mode !== "demo" && mode !== "api") throw new Error("VITE_SEARCH_MODE должен быть demo или api.");
export const searchMode = mode;
const base = import.meta.env.VITE_API_BASE_URL || "/api/v1";
const baseUrl = new URL(base.endsWith("/") ? base : base + "/", globalThis.location?.origin ?? "http://localhost");
if (!["http:", "https:"].includes(baseUrl.protocol) || baseUrl.username || baseUrl.password ||
    baseUrl.search || baseUrl.hash) throw new Error("Некорректный адрес API.");

const apiResultSchema = resultSchema.extend({
  query: querySchema,
  method: z.enum(["bm25", "dense", "hybrid"]),
  score_type: backendScoreSchema,
  candidate_limit: z.number().int().min(1).max(50),
  candidate_count: z.number().int().nonnegative().max(50),
  hits: resultSchema.shape.hits.max(50),
});
const apiFiltersSchema = filterOptionsSchema.extend({ score_type: backendScoreSchema });

export function validateResult(value: unknown, query: Query): SearchResult {
  const result = apiResultSchema.parse(value);
  const retrievalType = { bm25: "bm25", dense: "cosine", hybrid: "rrf" }[result.method];
  const expectedTypes = result.reranker_enabled ? ["reranker_logit"] : [retrievalType, "similarity"];
  const ids = new Set(result.hits.map((hit) => hit.id));
  if (!expectedTypes.includes(result.score_type) || ids.size !== result.hits.length ||
      result.hits.length !== result.candidate_count ||
      result.candidate_count > result.candidate_limit ||
      result.candidate_count > result.eligible_documents ||
      result.eligible_documents > result.corpus_size ||
      (result.status === "results") !== Boolean(result.hits.length) ||
      (result.empty_reason === null) !== Boolean(result.hits.length)) {
    throw new ApiError("Структура поискового ответа противоречит контракту.", "invalid_response");
  }
  for (const [index, hit] of result.hits.entries()) {
    if (hit.score_type !== result.score_type || hit.retrieval_score_type !== retrievalType ||
        (index > 0 && hit.score > result.hits[index - 1].score) ||
        !validScore(hit.score, hit.score_type) || !validScore(hit.retrieval_score, hit.retrieval_score_type) ||
        (hit.similarity !== null) !== (result.score_type === "similarity") ||
        (hit.annotation === null) !== (hit.annotation_origin === "missing")) {
      throw new ApiError("Оценки или порядок результатов противоречат контракту.", "invalid_response");
    }
  }
  if (result.query.title !== query.title || result.query.annotation !== query.annotation ||
      result.query.filters.department !== query.filters.department ||
      result.query.filters.year !== query.filters.year) {
    throw new ApiError("Ответ относится к другому запросу.", "invalid_response");
  }
  return result;
}

function validScore(score: number, type: string): boolean {
  if (type === "bm25" || type === "rrf") return score >= 0;
  if (type === "cosine" || type === "similarity") return score >= -1.000001 && score <= 1.000001;
  return Number.isFinite(score);
}

async function readJson(response: Response): Promise<unknown> {
  if (!response.headers.get("content-type")?.toLowerCase().includes("application/json")) {
    throw new ApiError("Сервер вернул ответ в неожиданном формате.", "invalid_response");
  }
  if (!response.body) throw new ApiError("Сервер вернул пустой ответ.", "invalid_response");
  const reader = response.body.getReader();
  const chunks: Uint8Array[] = [];
  let bytes = 0;
  try {
    while (true) {
      const part = await reader.read();
      if (part.done) break;
      bytes += part.value.byteLength;
      if (bytes > 3 * 1024 * 1024) {
        await reader.cancel();
        throw new ApiError("Ответ превышает допустимый размер.", "invalid_response");
      }
      chunks.push(part.value);
    }
  } finally {
    reader.releaseLock();
  }
  const combined = new Uint8Array(bytes);
  let position = 0;
  for (const chunk of chunks) { combined.set(chunk, position); position += chunk.byteLength; }
  return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(combined));
}

interface Options { method?: string; type?: string; seconds?: number }
const serverError = z.object({ error: z.object({ message: z.string().min(1).max(300) }) });

/** The archive explains in the answer what is wrong; the search keeps its own short messages. */
async function explained(response: Response): Promise<string | null> {
  try { return serverError.parse(await readJson(response)).error.message; } catch { return null; }
}

async function request(path: string, body?: unknown, signal?: AbortSignal, { method, type, seconds = 30 }: Options = {}): Promise<unknown> {
  const controller = new AbortController();
  const cancel = () => controller.abort(signal?.reason);
  if (signal?.aborted) cancel();
  signal?.addEventListener("abort", cancel, { once: true });
  const timeout = setTimeout(() => controller.abort(new DOMException("Timeout", "TimeoutError")), seconds * 1000);
  try {
    const response = await fetch(new URL(path, baseUrl), {
      method: method ?? (body ? "POST" : "GET"),
      headers: body ? { "Content-Type": type ?? "application/json", Accept: "application/json" } : { Accept: "application/json" },
      body: body instanceof Blob ? body : body ? JSON.stringify(body) : undefined,
      signal: controller.signal,
      credentials: "omit",
      redirect: "error",
      cache: "no-store",
    });
    if (!response.ok) {
      const message = /^(?:projects|import)/.test(path) && await explained(response) || (response.status === 422 ? "Проверьте длину текста и значения фильтров."
        : response.status === 404 && path === "decisions" ? "Проверка устарела. Повторите поиск и примите решение снова."
        : response.status === 503 ? "Поиск временно недоступен. Повторите попытку позже."
        : "Сервер не выполнил запрос. Повторите попытку.");
      throw new ApiError(message, "http_" + response.status);
    }
    return await readJson(response);
  } catch (error) {
    if (controller.signal.aborted) {
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      throw new ApiError("Время ожидания истекло. Повторите попытку.", "timeout");
    }
    if (error instanceof ApiError) throw error;
    if (error instanceof SyntaxError || error instanceof TypeError && !(error.message.includes("fetch"))) {
      throw new ApiError("Не удалось прочитать ответ сервера.", "invalid_response");
    }
    throw new ApiError("Не удалось связаться с сервером поиска.", "network");
  } finally {
    clearTimeout(timeout);
    signal?.removeEventListener("abort", cancel);
  }
}

export async function loadFilters(signal?: AbortSignal): Promise<FilterOptions> {
  if (searchMode === "demo") return (await import("./demo")).demoFilters;
  try {
    const options = apiFiltersSchema.parse(await request("filters", undefined, signal));
    if (new Set(options.departments).size !== options.departments.length ||
        new Set(options.years).size !== options.years.length) {
      throw new ApiError("Справочники содержат повторяющиеся значения.", "invalid_response");
    }
    return options;
  } catch (error) {
    if (error instanceof z.ZodError) throw new ApiError("Справочники не соответствуют контракту API.", "invalid_response");
    throw error;
  }
}

export async function searchTopics(input: Query, signal: AbortSignal): Promise<SearchResult> {
  const query = querySchema.parse(input);
  if (searchMode === "demo") {
    const { demoSearch } = await import("./demo");
    if (signal.aborted) throw new DOMException("Aborted", "AbortError");
    return demoSearch(query);
  }
  try {
    return validateResult(await request("search", query, signal), query);
  } catch (error) {
    if (error instanceof z.ZodError) throw new ApiError("Поисковый ответ не соответствует контракту API.", "invalid_response");
    throw error;
  }
}

const savedDecisionSchema = z.object({ project_id: z.string(), decision: decisionSchema });

export async function saveDecision(searchId: string, projectId: string, verdict: Decision["verdict"], comment: string): Promise<Decision> {
  try {
    const saved = savedDecisionSchema.parse(await request("decisions", {
      search_id: searchId, project_id: projectId, verdict, comment: comment.trim() || null,
    }));
    if (saved.project_id !== projectId) throw new ApiError("Ответ относится к другой работе.", "invalid_response");
    return saved.decision;
  } catch (error) {
    if (error instanceof z.ZodError) throw new ApiError("Ответ о решении не соответствует контракту API.", "invalid_response");
    throw error;
  }
}

async function checked<T>(schema: z.ZodType<T>, answer: Promise<unknown>): Promise<T> {
  try {
    return schema.parse(await answer);
  } catch (error) {
    if (error instanceof z.ZodError) throw new ApiError("Ответ архива не соответствует контракту API.", "invalid_response");
    throw error;
  }
}

export async function loadArchive(signal?: AbortSignal): Promise<Project[]> {
  return (await checked(z.object({ projects: z.array(projectSchema) }), request("projects", undefined, signal))).projects;
}

export async function addProject({ title, year, ...texts }: NewProject): Promise<{ project_id: string; new_project: boolean }> {
  const filled = Object.fromEntries(Object.entries(texts).map(([name, value]) => [name, value.trim() || null]));
  return checked(z.object({ project_id: z.string(), new_project: z.boolean() }), request("projects", { title: title.trim(), year, ...filled }));
}

export async function removeProject(id: string): Promise<void> {
  await request("projects/" + encodeURIComponent(id), undefined, undefined, { method: "DELETE" });
}

export const excelType = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
export const templateUrl = String(new URL("import/template", baseUrl));

/** Without apply the server only says what the table would add. */
export async function importExcel(file: File, apply: boolean): Promise<ImportReport> {
  const params = new URLSearchParams({ name: file.name.slice(0, 200) || "Таблица Excel", apply: String(apply) });
  return checked(importReportSchema, request("import?" + params, file, undefined, { type: excelType, seconds: 180 }));
}
