import type { Decision, Level, Query, ScoreType, SearchResult } from "./models";

const number = new Intl.NumberFormat("ru", { maximumFractionDigits: 3 });
const rankNumber = new Intl.NumberFormat("ru", { maximumFractionDigits: 6 });
const date = new Intl.DateTimeFormat("ru", { dateStyle: "short", timeStyle: "short" });
const plurals = new Intl.PluralRules("ru");
const day = new Intl.DateTimeFormat("ru", { dateStyle: "short" });
export const formatDate = (value: number) => date.format(value);
export const formatDay = (value: string) => Number.isNaN(Date.parse(value)) ? "" : day.format(new Date(value));
export const scoreLabel: Record<ScoreType, string> = {
  bm25: "BM25", cosine: "Косинусное сходство", rrf: "RRF",
  reranker_logit: "Оценка reranker", similarity: "Сходство", word_overlap: "по словам",
};
/** 2024 -> 2024/25: the archive keeps the first year of a study year. */
export const studyYear = (year: number) => year + "/" + String((year + 1) % 100).padStart(2, "0");
export const levelLabel: Record<Level, string> = {
  exact: "Название совпадает", high: "Высокое сходство", review: "Стоит сравнить", low: "Слабое сходство",
};
export const verdictLabel: Record<Decision["verdict"], string> = {
  analog: "Аналог", development: "Развитие", not_analog: "Не аналог",
};
export const formatScore = (value: number, type: ScoreType) =>
  type === "word_overlap" ? Math.round(value * 100) + "%" : type === "rrf" ? rankNumber.format(value) : number.format(value);
export const scopeText = (query: Query, yearText: (year: number) => string = String) =>
  [query.filters.department, query.filters.year && yearText(query.filters.year)].filter(Boolean).join(" · ") || "Весь архив";

/** Russian counting: 1 проект, 2 проекта, 5 проектов. */
export function counted(value: number, one: string, few: string, many: string): string {
  const form = plurals.select(value);
  return value + " " + (form === "one" ? one : form === "few" ? few : many);
}

export interface Summary { level: Level; title: string; hint: string }

/** What the check means for the author of the topic. Null when the service does not rate similarity. */
export function summarize(result: SearchResult): Summary | null {
  if (!result.hits.some((hit) => hit.similarity)) return null;
  const count = (level: Level) => result.hits.filter((hit) => hit.similarity === level).length;
  const high = count("high"), review = count("review");
  const more = review ? " и\u00a0ещё\u00a0" + review + (review === 1 ? ", который" : ", которые") + " стоит сравнить" : "";
  if (count("exact")) return {
    level: "exact", title: "Проект с таким названием уже есть",
    hint: "Сравните цель и результат. Повтор допустим, если новая работа развивает прежнюю.",
  };
  if (high) return {
    level: "high", title: counted(high, "очень похожий проект", "очень похожих проекта", "очень похожих проектов") + more,
    hint: "Сравните со своей темой и обсудите с руководителем до утверждения.",
  };
  if (review) return {
    level: "review", title: counted(review, "проект стоит", "проекта стоит", "проектов стоит") + " сравнить",
    hint: "Близость по смыслу ещё не значит, что задача та же.",
  };
  return {
    level: "low", title: "Явно похожих проектов нет",
    hint: "Поиск может пропустить работу, описанную другими словами. Просмотрите ближайшие темы.",
  };
}
export const isAbort = (error: unknown) => error instanceof DOMException && error.name === "AbortError";
export const errorMessage = (error: unknown) => error instanceof Error ? error.message : "Не удалось выполнить действие.";
