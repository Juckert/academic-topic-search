import { useState } from "react";
import { commonWords, wordBase } from "../text";
import { errorMessage, formatDay, formatScore, levelLabel, scoreLabel, verdictLabel } from "../format";
import { limits, verdicts } from "../models";
import type { Decision, Hit, Query } from "../models";

export type Decide = (hit: Hit, verdict: Decision["verdict"], comment: string) => Promise<void>;

function Highlight({ text, words }: { text: string; words: Set<string> }) {
  return <>{text.split(/([\p{L}\p{N}]+)/u).map((part, index) =>
    words.has(wordBase(part)) ? <mark key={index}>{part}</mark> : part,
  )}</>;
}

const origins = {
  original: "Описание из архива",
  generated: "Описание · составлено автоматически",
  unknown: "Описание · происхождение не указано",
  missing: "Описания в архиве нет",
};

function DecisionForm({ hit, onDecide }: { hit: Hit; onDecide: Decide }) {
  const [verdict, setVerdict] = useState(hit.decision?.verdict ?? null);
  const [comment, setComment] = useState(hit.decision?.comment ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  return <form className="decision-form" onSubmit={(event) => {
    event.preventDefault();
    if (!verdict) return;
    setBusy(true);
    setError("");
    onDecide(hit, verdict, comment).catch((failure) => setError(errorMessage(failure))).finally(() => setBusy(false));
  }}>
    <fieldset>
      <legend>Решение руководителя</legend>
      <div className="choices">{verdicts.map((value) => <label key={value} className="choice">
        <input type="radio" name={"verdict-" + hit.id} checked={verdict === value} onChange={() => setVerdict(value)} />
        <span>{verdictLabel[value]}</span>
      </label>)}</div>
    </fieldset>
    <label>Комментарий <span className="optional">· необязательно</span>
      <input value={comment} maxLength={limits.comment} onChange={(event) => setComment(event.target.value)} /></label>
    <button type="submit" className="secondary" disabled={busy || !verdict}>{busy ? "Сохраняем…" : "Сохранить решение"}</button>
    {error && <p className="error" role="alert">{error}</p>}
  </form>;
}

export function ResultCard({ hit, rank, query, yearText, onAttach, onDecide }: {
  hit: Hit; rank: number; query: Query; yearText: (year: number) => string; onAttach: (hit: Hit) => void; onDecide: Decide | null;
}) {
  const words = commonWords(query.title + " " + (query.annotation ?? ""), hit.title + " " + (hit.annotation ?? ""));
  return <li className="result">
    <span className="rank" aria-hidden="true">{String(rank).padStart(2, "0")}</span>
    <div className="result-top">
      <div>
        <h3>{hit.title}</h3>
        <p className="metadata">{[hit.metadata.year && yearText(hit.metadata.year), hit.metadata.department, hit.metadata.program].filter(Boolean).join(" · ") || "Метаданные не указаны"}</p>
      </div>
      {hit.similarity ? <span className={"level level-" + hit.similarity}>{levelLabel[hit.similarity]}</span> : <div className="score">
        <strong>{formatScore(hit.score, hit.score_type)}</strong>
        <small>{scoreLabel[hit.score_type]}</small>
      </div>}
    </div>
    {hit.decision && <p className="decision-note">Решение руководителя: <strong>{verdictLabel[hit.decision.verdict].toLocaleLowerCase("ru")}</strong>
      {" · " + formatDay(hit.decision.decided_at)}{hit.decision.comment && " · " + hit.decision.comment}</p>}
    <details className="comparison">
      <summary>
        <span className="when-closed">Сравнить</span>
        <span className="when-open">Свернуть сравнение</span>
        <span className="sr-only"> — {hit.title}</span>
      </summary>
      <div className="compare-body">
        <div className="parallel">
          <section>
            <h4>Ваша тема</h4>
            <p className="pair-title"><Highlight text={query.title} words={words} /></p>
            <p className="annotation-note">{query.annotation ? "Описание темы" : "Описание не добавлено"}</p>
            {query.annotation && <p className="pair-annotation"><Highlight text={query.annotation} words={words} /></p>}
          </section>
          <section>
            <h4>Проект из архива</h4>
            <p className="pair-title"><Highlight text={hit.title} words={words} /></p>
            <p className="annotation-note">{origins[hit.annotation_origin]}</p>
            {hit.annotation && <p className="pair-annotation"><Highlight text={hit.annotation} words={words} /></p>}
            {hit.metadata.source_url && <a className="source-link" href={hit.metadata.source_url}
              target="_blank" rel="noopener noreferrer" referrerPolicy="no-referrer">Открыть источник</a>}
          </section>
        </div>
        <p className="explanation hint">{words.size ? "Выделены общие слова, в том числе в разных формах."
          : "Общих слов нет: проект найден по смыслу."}</p>
        {onDecide && <DecisionForm hit={hit} onDecide={onDecide} />}
        <button type="button" className="text-button" onClick={() => onAttach(hit)}>Прикрепить к моей работе</button>
      </div>
    </details>
  </li>;
}
