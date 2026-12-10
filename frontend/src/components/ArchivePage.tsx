import { useEffect, useMemo, useRef, useState } from "react";
import { addProject, importExcel, loadArchive, removeProject, templateUrl } from "../api";
import { counted, errorMessage, isAbort, studyYear } from "../format";
import { limits } from "../models";
import type { ImportReport, NewProject, Project } from "../models";
import { normalize, terms } from "../text";

const pageSize = 20;
const currentYear = () => { const now = new Date(); return now.getFullYear() - (now.getMonth() < 7 ? 1 : 0); };
const sameTitle = (a: string, b: string) => [...terms(a)].join(" ") === [...terms(b)].join(" ");
const projectsWord = (value: number) => counted(value, "проект", "проекта", "проектов");

/** Work in progress survives a failed save, so a form reports errors itself. */
function useTask() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return { busy, error, setError, run: (task: () => Promise<void>) => {
    setBusy(true);
    setError("");
    void task().catch((failure) => setError(errorMessage(failure))).finally(() => setBusy(false));
  } };
}

function AddForm({ initial, projects, onAdded, onClose }: {
  initial: Partial<NewProject>; projects: Project[]; onAdded: (message: string) => Promise<void>; onClose: () => void;
}) {
  const [value, setValue] = useState<NewProject>({ title: "", year: currentYear(), goal: "", result: "", description: "", program: "", ...initial });
  const { busy, error, run } = useTask();
  const known = value.title.trim() ? projects.find((project) => sameTitle(project.title, value.title)) : undefined;
  const years = Array.from({ length: 5 }, (_, index) => currentYear() + 1 - index);
  const text = (name: "goal" | "result" | "description", label: string) => <label>{label} <span className="optional">· необязательно</span>
    <textarea value={value[name]} maxLength={limits.text} onChange={(event) => setValue({ ...value, [name]: event.target.value })} /></label>;
  return <form className="panel archive-form" aria-labelledby="add-title" onSubmit={(event) => {
    event.preventDefault();
    run(async () => {
      const added = await addProject(value);
      await onAdded(added.new_project ? "Проект добавлен в архив." : "Карточка добавлена к известному проекту.");
    });
  }}>
    <h2 id="add-title">Новый проект</h2>
    <label>Название
      <input value={value.title} maxLength={limits.title} required autoFocus onChange={(event) => setValue({ ...value, title: event.target.value })} /></label>
    {known && <p className="notice" role="status">Проект с таким названием уже есть за {known.years.map(studyYear).join(", ")}.
      {known.years.includes(value.year) ? " Выберите другой год или название." : " К нему добавится карточка за выбранный год."}</p>}
    <div className="filters-grid">
      <label>Учебный год<select value={value.year} onChange={(event) => setValue({ ...value, year: Number(event.target.value) })}>
        {years.map((year) => <option key={year} value={year}>{studyYear(year)}</option>)}
      </select></label>
      <label>Программа <span className="optional">· необязательно</span>
        <input value={value.program} maxLength={limits.program} onChange={(event) => setValue({ ...value, program: event.target.value })} /></label>
    </div>
    {text("goal", "Цель")}{text("result", "Планируемый результат")}{text("description", "Описание")}
    {error && <p className="error" role="alert">{error}</p>}
    <div className="actions">
      <button type="submit" className="primary" disabled={busy || known?.years.includes(value.year)}>{busy ? "Добавляем…" : "Добавить в архив"}</button>
      <button type="button" className="text-button" onClick={onClose}>Отмена</button>
    </div>
  </form>;
}

function ImportForm({ onAdded, onClose }: { onAdded: (message: string) => Promise<void>; onClose: () => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [report, setReport] = useState<ImportReport | null>(null);
  const { busy, error, setError, run } = useTask();
  const useful = report ? report.new_projects + report.new_cards + report.fuller_texts : 0;
  return <section className="panel archive-form" aria-labelledby="import-title">
    <h2 id="import-title">Загрузка из Excel</h2>
    <p>Нужны столбцы «Учебный год» и «Название проекта», остальные по желанию. <a href={templateUrl} download="projects.xlsx">Скачать шаблон</a></p>
    <label>Файл .xlsx
      <input type="file" accept=".xlsx" disabled={busy} onChange={(event) => {
        const chosen = event.target.files?.[0] ?? null;
        setFile(chosen);
        setReport(null);
        setError("");
        if (chosen) run(async () => setReport(await importExcel(chosen, false)));
      }} /></label>
    {busy && <p role="status">{report ? "Загружаем…" : "Читаем таблицу…"}</p>}
    {error && <p className="error" role="alert">{error}</p>}
    {report && <div role="status">
      <p><strong>{report.new_projects ? "Будет добавлено: " + projectsWord(report.new_projects) : useful ? "Новых проектов нет" : "Нового в таблице нет"}</strong></p>
      <ul className="plain-list">
        {report.new_cards > 0 && <li>Известных проектов за новый год: {report.new_cards}</li>}
        {report.fuller_texts > 0 && <li>Повторов с более полным текстом, дополнят карточку: {report.fuller_texts}</li>}
        {report.repeats > report.fuller_texts && <li>Уже в архиве, будут пропущены: {report.repeats - report.fuller_texts}</li>}
        {report.problems > 0 && <li>Строк с ошибками, будут пропущены: {report.problems}</li>}
      </ul>
      {report.new_titles.length > 0 && <details><summary>Новые проекты</summary>
        <ul>{report.new_titles.map((title, index) => <li key={index}>{title}</li>)}</ul>
        {report.new_projects > report.new_titles.length && <p className="hint">И ещё {report.new_projects - report.new_titles.length}.</p>}
      </details>}
      {report.problem_rows.length > 0 && <details><summary>Ошибки</summary>
        <ul>{report.problem_rows.map(({ row, message }) => <li key={row}>Строка {row}. {message}</li>)}</ul>
      </details>}
    </div>}
    <div className="actions">
      <button type="button" className="primary" disabled={busy || !file || !useful} onClick={() => file && run(async () => {
        const done = await importExcel(file, true);
        await onAdded("Загружено: " + projectsWord(done.new_projects) + (done.new_cards ? " и карточек: " + done.new_cards : "")
          + (done.fuller_texts ? ", дополнено описаний: " + done.fuller_texts : "") + ".");
      })}>Загрузить в архив</button>
      <button type="button" className="text-button" onClick={onClose}>Отмена</button>
    </div>
  </section>;
}

function ProjectRow({ project, onRemove }: { project: Project; onRemove: (() => void) | null }) {
  const texts = [["Цель", project.goal], ["Планируемый результат", project.result], ["Описание", project.description], ["Критерии", project.criteria]]
    .filter(([, text]) => text);
  return <li className="library-row">
    <h2>{project.title}</h2>
    <p className="metadata">{[project.years.map(studyYear).join(", "), project.program, project.work_type].filter(Boolean).join(" · ")}</p>
    <details>
      <summary>Подробнее<span className="sr-only"> — {project.title}</span></summary>
      {texts.length ? <dl className="project-texts">{texts.map(([label, text]) => <div key={label}><dt>{label}</dt><dd>{text}</dd></div>)}</dl>
        : <p className="hint">Описания в архиве нет.</p>}
      {project.sources.length > 0 && <p className="hint">Источник: {project.sources.join(", ")}</p>}
      {onRemove && <button type="button" className="text-button quiet-danger" onClick={onRemove}>
        {project.removable === "cards" ? "Удалить добавленные карточки" : "Удалить из архива"}</button>}
    </details>
  </li>;
}

export function ArchivePage({ expert, draft, onDraftUsed, onChanged }: {
  expert: boolean; draft: Partial<NewProject> | null; onDraftUsed: () => void; onChanged: (message: string) => Promise<void>;
}) {
  const [projects, setProjects] = useState<Project[] | null>(null);
  const [error, setError] = useState("");
  const [text, setText] = useState("");
  const [year, setYear] = useState<number | null>(null);
  const [limit, setLimit] = useState(pageSize);
  const [form, setForm] = useState<"add" | "import" | null>(expert && draft ? "add" : null);
  const list = useRef<HTMLDivElement>(null);
  const load = (signal?: AbortSignal) => loadArchive(signal).then((value) => { setProjects(value); setError(""); })
    .catch((failure) => { if (!isAbort(failure)) setError(errorMessage(failure)); });
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, []);
  const found = useMemo(() => {
    const words = normalize(text).split(/\s+/).filter(Boolean);
    return (projects ?? []).filter((project) => {
      if (year !== null && !project.years.includes(year)) return false;
      const content = normalize([project.title, project.goal, project.result, project.description, project.program].filter(Boolean).join(" "));
      return words.every((word) => content.includes(word));
    });
  }, [projects, text, year]);
  const years = [...new Set((projects ?? []).flatMap((project) => project.years))].sort((a, b) => b - a);
  const close = () => { setForm(null); onDraftUsed(); };
  const changed = async (message: string) => {
    close();
    await Promise.all([load(), onChanged(message)]);
  };
  return <>
    <div className="page-heading">
      <h1 id="archive-heading" tabIndex={-1}>Архив{projects && <span className="total"> {projects.length}</span>}</h1>
      {expert && !form && <div className="actions">
        <button type="button" className="secondary" onClick={() => setForm("add")}>Добавить проект</button>
        <button type="button" className="secondary" onClick={() => setForm("import")}>Загрузить из Excel</button>
      </div>}
    </div>
    <p className="intro">Все проекты, с которыми сравниваются новые темы.</p>
    {form === "add" && <AddForm initial={draft ?? {}} projects={projects ?? []} onAdded={changed} onClose={close} />}
    {form === "import" && <ImportForm onAdded={changed} onClose={close} />}
    {error && <p className="error" role="alert">{error}{" "}
      <button type="button" className="text-button" onClick={() => void load()}>Повторить</button></p>}
    {!projects && !error && <p role="status" className="hint">Загружаем архив…</p>}
    {projects && <>
      <div className="archive-search">
        <label>Слова из названия или описания
          <input type="search" value={text} onChange={(event) => { setText(event.target.value); setLimit(pageSize); }} /></label>
        <label>Учебный год<select value={year ?? ""} onChange={(event) => { setYear(event.target.value ? Number(event.target.value) : null); setLimit(pageSize); }}>
          <option value="">Все годы</option>
          {years.map((value) => <option key={value} value={value}>{studyYear(value)}</option>)}
        </select></label>
      </div>
      <p className="count" role="status">{found.length < projects.length && "Найдено " + found.length + " из " + projects.length}</p>
      <div className="collection" ref={list}>
        {found.length ? <ul className="result-list">{found.slice(0, limit).map((project) => <ProjectRow key={project.id} project={project}
          onRemove={expert && project.removable ? () => {
            const cards = project.removable === "cards";
            if (confirm(cards ? "Удалить карточки, добавленные к проекту «" + project.title + "»? Исходные останутся."
              : "Удалить проект «" + project.title + "» из архива?")) {
              removeProject(project.id).then(() => changed(cards ? "Добавленные карточки удалены." : "Проект удалён из архива.")).catch((failure) => setError(errorMessage(failure)));
            }
          } : null} />)}</ul> : <p className="empty">{projects.length ? "Таких проектов нет. Измените слова или год." : "В архиве пока нет проектов."}</p>}
        {found.length > limit && <button type="button" className="secondary more" onClick={() => setLimit(limit + pageSize)}>Показать ещё</button>}
      </div>
    </>}
  </>;
}
