import { readFileSync } from "node:fs";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { summarize } from "./format";
import { emptyLibrary, hitSchema, librarySchema } from "./models";
import type { Level, Query, SearchResult } from "./models";
import { commonWords } from "./text";

const spec = JSON.parse(readFileSync(new URL("../../docs/openapi.json", import.meta.url), "utf8"));
const base = spec.paths["/search"].post.responses["200"].content["application/json"].examples.results.value;
const query: Query = base.query;

function rated(...levels: Level[]) {
  const value = structuredClone(base);
  Object.assign(value, { method: "hybrid", score_type: "similarity", candidate_count: levels.length, eligible_documents: 34 });
  value.hits = levels.map((similarity, index) => ({
    ...base.hits[0], id: "topic-" + index, similarity, score: 0.95 - index / 100, score_type: "similarity",
    retrieval_score: 0.2, retrieval_score_type: "rrf",
  }));
  return value;
}

let api: typeof import("./api");
beforeEach(async () => {
  vi.resetModules();
  vi.stubEnv("VITE_SEARCH_MODE", "api");
  vi.stubEnv("VITE_API_BASE_URL", "/api/v1");
  vi.stubGlobal("location", { origin: "http://localhost" });
  api = await import("./api");
});
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });

describe("similarity levels", () => {
  it("accepts rated results and rejects half-rated ones", () => {
    expect(api.validateResult(rated("high", "low"), query).hits[0].similarity).toBe("high");
    const unrated = rated("high", "low");
    unrated.hits[1].similarity = null;
    expect(() => api.validateResult(unrated, query)).toThrow();
    const impossible = rated("high");
    impossible.hits[0].score = 1.5;
    expect(() => api.validateResult(impossible, query)).toThrow();
  });
  it.each<[Level[], Level, string]>([
    [["exact", "high"], "exact", "уже есть"], [["high", "high", "review"], "high", "2 очень похожих проекта и\u00a0ещё\u00a01, который"],
    [["review", "low"], "review", "1 проект стоит сравнить"], [Array<Level>(5).fill("review"), "review", "5 проектов стоит сравнить"], [["low", "low"], "low", "нет"],
  ])("summarizes %j as %s", (levels, level, text) => {
    const summary = summarize(rated(...levels) as SearchResult);
    expect(summary?.level).toBe(level);
    expect(summary?.title).toContain(text);
  });
  it("has no summary for results without levels", () => {
    expect(summarize(api.validateResult(structuredClone(base), query))).toBeNull();
  });
});

describe("decisions", () => {
  const decision = { verdict: "analog", comment: null, decided_at: "2026-01-01T10:00:00+00:00" };
  const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
  it("sends the documented fields and returns the saved decision", async () => {
    const fetch = vi.fn().mockResolvedValue(json({ api_version: "1.0", project_id: "P1", decision }));
    vi.stubGlobal("fetch", fetch);
    expect(await api.saveDecision("check", "P1", "analog", "  ")).toEqual(decision);
    expect(String(fetch.mock.calls[0][0])).toBe("http://localhost/api/v1/decisions");
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ search_id: "check", project_id: "P1", verdict: "analog", comment: null });
  });
  it("explains an outdated check and rejects a foreign answer", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({}, 404)));
    await expect(api.saveDecision("old", "P1", "analog", "")).rejects.toThrow("Проверка устарела");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(json({ project_id: "P2", decision })));
    await expect(api.saveDecision("check", "P1", "analog", "")).rejects.toMatchObject({ code: "invalid_response" });
  });
});

describe("data saved by earlier versions", () => {
  it("opens hits without levels and settings without a role", () => {
    const hit = hitSchema.parse(base.hits[0]);
    expect([hit.similarity, hit.decision]).toEqual([null, null]);
    const old = { ...emptyLibrary(), settings: { department: null, keepHistory: false } };
    expect(librarySchema.parse(old).settings).toEqual({ department: null, keepHistory: false, expert: false });
  });
});

describe("highlighting", () => {
  it("finds the same word in another form", () => {
    expect([...commonWords("Имитационная модель процесса", "Анализ имитационных моделей и процессов")]).toHaveLength(3);
    expect(commonWords("Очистка рельсов", "Сайт для поликлиники").size).toBe(0);
    expect(commonWords("Система на основе", "Игра на ладони").size).toBe(0);
  });
});
