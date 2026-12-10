import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { counted, studyYear } from "./format";

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status, headers: { "Content-Type": "application/json" } });
const project = {
  id: "P001", title: "Робот", years: [2024], goal: null, result: null, description: null, criteria: null,
  program: null, work_type: null, complexity: null, sources: ["карточки.docx"], removable: null,
};
const report = { api_version: "1.0", applied: false, new_projects: 1, new_cards: 0, repeats: 2, fuller_texts: 1, problems: 1, new_titles: ["Дрон"], problem_rows: [{ row: 5, message: "Нет названия." }] };
let api: typeof import("./api");
let fetch: ReturnType<typeof vi.fn>;

function answer(response: Response) {
  fetch = vi.fn().mockResolvedValue(response);
  vi.stubGlobal("fetch", fetch);
}
beforeEach(async () => {
  vi.resetModules();
  vi.stubEnv("VITE_SEARCH_MODE", "api");
  vi.stubEnv("VITE_API_BASE_URL", "/api/v1");
  vi.stubGlobal("location", { origin: "http://localhost" });
  api = await import("./api");
});
afterEach(() => { vi.unstubAllEnvs(); vi.unstubAllGlobals(); });

describe("archive", () => {
  it("reads projects and rejects a wrong answer", async () => {
    answer(json({ projects: [project] }));
    expect(await api.loadArchive()).toEqual([project]);
    answer(json({ projects: [{ id: "P001" }] }));
    await expect(api.loadArchive()).rejects.toMatchObject({ code: "invalid_response" });
  });
  it("sends a new project without empty texts", async () => {
    answer(json({ project_id: "P242", new_project: true }));
    await api.addProject({ title: " Дрон ", year: 2026, goal: "Летать", result: " ", description: "", program: "" });
    expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ title: "Дрон", year: 2026, goal: "Летать", result: null, description: null, program: null });
  });
  it("shows the explanation of the server", async () => {
    answer(json({ error: { message: "Проект уже есть в архиве." } }, 409));
    await expect(api.addProject({ title: "Дрон", year: 2026, goal: "", result: "", description: "", program: "" })).rejects.toThrow("Проект уже есть в архиве.");
    answer(new Response("oops", { status: 500 }));
    await expect(api.removeProject("P1")).rejects.toThrow("Сервер не выполнил запрос");
  });
  it("removes a project by its encoded ID", async () => {
    answer(json({ project_id: "P/1" }));
    await api.removeProject("P/1");
    expect([String(fetch.mock.calls[0][0]), fetch.mock.calls[0][1].method]).toEqual(["http://localhost/api/v1/projects/P%2F1", "DELETE"]);
  });
  it("sends the table itself and asks for a preview first", async () => {
    answer(json(report));
    const file = new File(["data"], "новые проекты.xlsx");
    expect((await api.importExcel(file, false)).new_titles).toEqual(["Дрон"]);
    const [url, init] = fetch.mock.calls[0];
    expect(new URL(url).searchParams.get("apply")).toBe("false");
    expect(new URL(url).searchParams.get("name")).toBe("новые проекты.xlsx");
    expect([init.method, init.body, init.headers["Content-Type"]]).toEqual(["POST", file, api.excelType]);
  });
});

describe("formats", () => {
  it("writes study years and counts", () => {
    expect([studyYear(2024), studyYear(2099)]).toEqual(["2024/25", "2099/00"]);
    expect([1, 3, 11, 241].map((n) => counted(n, "проект", "проекта", "проектов"))).toEqual(["1 проект", "3 проекта", "11 проектов", "241 проект"]);
  });
});
