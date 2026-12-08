import { limits, sameText } from "../models";
import type { Draft, FilterOptions, Hit, Query, SearchResult, View } from "../models";
import { counted, formatDate, scoreLabel, scopeText, studyYear, summarize } from "../format";
import { ResultCard } from "./ResultCard";
import type { Decide } from "./ResultCard";
import { GlassShape } from "./GlassShape";
import { ArrowIcon } from "./Icons";

const examples = ["Сервис бронирования аудиторий", "Робот для склада", "Прогноз поломок оборудования"];

export interface SearchSession {
  query: Query; view: View; draftId: string | null; result: SearchResult | null;
  busy: boolean; snapshotAt: number | null;
}

export function SearchPage({ session, options, drafts, ready, saving, mode, filterError,
  onQuery, onView, onSearch, onSave, onNew, onExample, onAttach, onDecide, onArchive, onRetryFilters }: {
  session: SearchSession; options: FilterOptions | null; drafts: Draft[]; ready: boolean;
  saving: boolean; mode: "demo" | "api"; filterError: string;
  onQuery: (query: Query) => void; onView: (view: View) => void; onSearch: () => void;
  onSave: () => void; onNew: () => void; onExample: (title: string) => void; onAttach: (hit: Hit) => void;
  onDecide: Decide | null; onArchive: (() => void) | null; onRetryFilters: () => void;
}) {
  const { query, view, result } = session;
  const active = drafts.find((draft) => draft.id === session.draftId);
  const matching = active ?? drafts.find((draft) => sameText(draft.query, query));
  const saved = matching && sameText(matching.query, query) &&
    matching.query.filters.department === query.filters.department && matching.query.filters.year === query.filters.year;
  const type = result?.score_type ?? options?.score_type;
  const isPercentage = type === "word_overlap";
  const visible = result?.hits.filter((hit) => view.minimumScore === null ||
    (isPercentage ? Math.round(hit.score * 100) / 100 : hit.score) >= view.minimumScore) ?? [];
  const shown = visible.slice(0, view.limit);
  const summary = result && summarize(result);
  const yearText = options?.decisions_enabled ? studyYear : String;
  const close = shown.filter((hit) => hit.similarity !== "low");
  const distant = shown.filter((hit) => hit.similarity === "low");
  const cards = (hits: Hit[], first: number) => <ol className="result-list" start={first}>{hits.map((hit, index) =>
    <ResultCard key={hit.id} hit={hit} rank={first + index} query={result!.query} yearText={yearText} onAttach={onAttach} onDecide={onDecide} />,
  )}</ol>;
  const filtered = Boolean(result?.hits.length && !visible.length);
  const displayedMinimum = view.minimumScore === null ? "" : isPercentage ? Math.round(view.minimumScore * 100) : view.minimumScore;
  const selectedScope = [query.filters.department, query.filters.year && (options?.decisions_enabled ? studyYear : String)(query.filters.year)].filter(Boolean).join(" · ");
  const departments = [...new Set([...(options?.departments ?? []), ...(query.filters.department ? [query.filters.department] : [])])];
  const years = [...new Set([...(options?.years ?? []), ...(query.filters.year ? [query.filters.year] : [])])];
  const compact = Boolean(result || session.busy);
  return <>
    <section className={"hero" + (compact ? " hero-compact" : "")}>
      {!compact && <GlassShape />}
      <h1 id="search-heading" tabIndex={-1}>Такая тема <br />уже была?</h1>
      {!compact && <p className="intro">{options ? "Сравним её с " + counted(options.corpus_size, "проектом", "проектами", "проектами") + " из архива"
        : "Сравним её с проектами из архива"} по словам и по смыслу.</p>}
    </section>
    <form className="panel check" onSubmit={(event) => { event.preventDefault(); onSearch(); }} aria-busy={session.busy}>
      <div className="label-row">
        <label htmlFor="topic">Название темы</label>
        {mode === "demo" && <button type="button" className="text-button" onClick={() => onExample("Эффект налоговой нагрузки на финансовую устойчивость российских банков")} disabled={!ready}>Подставить пример</button>}
      </div>
      <div className="search-row">
        <input id="topic" value={query.title} maxLength={limits.title} required disabled={!ready}
          placeholder="Введите название темы" onChange={(event) => onQuery({ ...query, title: event.target.value })} />
        <button type="submit" className="primary" disabled={!ready || session.busy}>{session.busy ? "Ищем…" : "Проверить"}<ArrowIcon /></button>
      </div>
      <div className="tools-row">
        <details className="annotation-entry" key={"annotation-" + session.draftId} open={query.annotation ? true : undefined}>
          <summary>{query.annotation ? "Описание темы" : "Добавить описание"}</summary>
          <label className="sr-only" htmlFor="annotation">Описание темы</label>
          <textarea id="annotation" value={query.annotation ?? ""} maxLength={limits.annotation} disabled={!ready}
            placeholder="Цель, задача и ожидаемый результат"
            onChange={(event) => onQuery({ ...query, annotation: event.target.value || null })} />
        </details>
        <details>
          <summary>Где искать <span className="optional">{selectedScope && "· " + selectedScope}</span></summary>
          <div className="filters-grid">
            {departments.length > 0 && <label>Подразделение<select value={query.filters.department ?? ""} disabled={!ready || !options}
              onChange={(event) => onQuery({ ...query, filters: { ...query.filters, department: event.target.value || null } })}>
              <option value="">Все подразделения</option>
              {departments.map((department) => <option key={department}>{department}</option>)}
            </select></label>}
            <label>{options?.decisions_enabled ? "Учебный год" : "Год"}<select value={query.filters.year ?? ""} disabled={!ready || !options}
              onChange={(event) => onQuery({ ...query, filters: { ...query.filters, year: event.target.value ? Number(event.target.value) : null } })}>
              <option value="">Все годы</option>
              {years.map((year) => <option key={year} value={year}>{yearText(year)}</option>)}
            </select></label>
          </div>
        </details>
      </div>
      {(query.title || active) && <div className="actions query-actions">
        <span className="hint">{active ? "Черновик из раздела «Мои работы»" : ""}</span>
        <button type="button" className="text-button" disabled={saving || saved} onClick={onSave}>
          {saved ? "Тема сохранена" : active ? "Сохранить изменения" : "Сохранить мою тему"}
        </button>
        {onArchive && result && <button type="button" className="text-button" onClick={onArchive}>Добавить в архив</button>}
        <button type="button" className="text-button" onClick={onNew}>Новая тема</button>
      </div>}
    </form>
    {mode === "api" && !compact && !query.title && <div className="examples"><span>Попробуйте:</span>
      {examples.map((title) => <button key={title} type="button" disabled={!ready} onClick={() => onExample(title)}>{title}</button>)}
    </div>}
    {mode === "demo" && <p className="demo-notice">Демонстрационный поиск по словам. {options?.dataset_id === "demo-synthetic"
      ? "Записи синтетические." : "Используется локальный каталог."}</p>}
    {filterError && <div className="notice" role="status">{filterError} Можно искать без ограничения области.{" "}
      <button type="button" className="text-button" onClick={onRetryFilters}>Повторить загрузку фильтров</button>
    </div>}
    {result && <section className="results" aria-labelledby="results-title">
      <div className="results-heading">
        <h2 id="results-title" tabIndex={-1}>{summary ? "Результат проверки" : "Похожие темы"}</h2>
        {summary ? <label className="show-count">Показывать <select value={view.limit}
          onChange={(event) => onView({ ...view, limit: Number(event.target.value) as View["limit"] })}>
          <option>5</option><option>10</option><option>20</option>
        </select></label> : <span className="count" role="status">Показано {shown.length} из {visible.length}
          {visible.length < result.hits.length && " · до фильтра " + result.hits.length}</span>}
      </div>
      <p className="hint">{session.snapshotAt && "Проверка от " + formatDate(session.snapshotAt) + " · "}
        {scopeText(result.query, yearText)}{!summary && " · " + scoreLabel[result.score_type]}
        {!summary && result.candidate_count === result.candidate_limit && " · выдача ограничена " + result.candidate_limit + " кандидатами"}</p>
      {summary && <div className={"verdict verdict-" + summary.level} role="status">
        <p><strong>{summary.title}</strong></p><p>{summary.hint}</p>
      </div>}
      {!summary && <details className="view-filters">
        <summary>Фильтры выдачи <span className="optional">{displayedMinimum !== "" && "от " + displayedMinimum + (isPercentage ? "%" : "")}</span></summary>
        <div className="filters-grid">
          <label>{isPercentage ? "Минимальное сходство по словам, %" : "Минимальная оценка " + scoreLabel[result.score_type]}
            <input type="number" value={displayedMinimum} min={isPercentage || result.score_type === "bm25" || result.score_type === "rrf" ? 0 : undefined}
              max={isPercentage ? 100 : undefined} step={isPercentage ? 1 : "any"} placeholder="Без порога"
              onChange={(event) => {
                const value = event.target.valueAsNumber;
                if (Number.isFinite(value)) onView({ ...view, minimumScore: isPercentage ? Math.max(0, Math.min(100, value)) / 100 : value });
                else if (!event.target.value) onView({ ...view, minimumScore: null });
              }} />
          </label>
          <label>Показывать работ<select value={view.limit} onChange={(event) => onView({ ...view, limit: Number(event.target.value) as View["limit"] })}>
            <option>5</option><option>10</option><option>20</option>
          </select></label>
        </div>
      </details>}
      {shown.length ? <>
        {close.length > 0 && cards(close, 1)}
        {distant.length > 0 && <>
          <h3 className="distant-heading">{close.length ? "Остальные ближайшие темы" : "Ближайшие темы"}</h3>
          {cards(distant, close.length + 1)}
        </>}
      </> : <div className="empty">
        <p><strong>{filtered ? "При таком пороге подходящих работ нет."
          : result.empty_reason === "filters_or_exclusions" ? "В выбранной области нет работ."
          : "Поиск не нашёл подходящих кандидатов."}</strong></p>
        <p className="hint">{filtered ? "Уменьшите минимальную оценку." : "Измените формулировку или расширьте область поиска."}</p>
        {filtered && <button type="button" className="text-button" onClick={() => onView({ ...view, minimumScore: null })}>Сбросить порог</button>}
      </div>}
    </section>}
    <details className="about">
      <summary>О данных и оценке сходства</summary>
      {mode === "demo" ? <p>Процент отражает общие слова двух текстов.</p> : <>
        <p>Поиск отбирает проекты по словам и по смыслу, затем оценивает смысловое сходство с названием и описанием каждого. «Высокое сходство», «Стоит сравнить» и «Слабое сходство» — это границы такой оценки.</p>
        <p>Границы подобраны на небольшом наборе тем и могут ошибаться в обе стороны.</p>
      </>}
      <p>Решает человек: поиск только подсказывает, какие работы сравнить. Часть карточек распознана с изображений, поэтому в текстах бывают ошибки.</p>
    </details>
  </>;
}
