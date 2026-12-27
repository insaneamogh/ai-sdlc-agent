import React, { useEffect, useState } from 'react';
import { Download } from 'lucide-react';
import { Button, CopyButton, cx, ErrorNote } from '../coding/ui';
import api from './api';
import { save } from './Findings';
import { Markdown } from './parts';

const DOCUMENTS = [
  ['audit', 'Audit', 'AUDIT.md', 'What goes right, what goes wrong, and what is missing'],
  ['runbook', 'Run it on a server', 'RUNBOOK.md', 'Steps an agent or a person can follow, with a check after each'],
  ['standards', 'Coding standards', 'CODING_STANDARDS.md', 'How this code is written, measured. Save it as CLAUDE.md'],
  ['overview', 'How it works', 'HOW_IT_WORKS.md', 'The parts, the paths through them, and every file'],
];

export default function Documents({ id, data, onTab }) {
  const list = data.change ? [['change', 'This change, explained', 'EXPLAINED.md', 'To keep with the change, or to send to whoever reviews it'], ...DOCUMENTS] : DOCUMENTS;
  const [at, setAt] = useState(list[0][0]);
  const [texts, setTexts] = useState({});
  const [error, setError] = useState('');
  const text = texts[at];
  useEffect(() => { if (texts[at] === undefined) api.document(id, at).then((t) => setTexts((x) => ({ ...x, [at]: t }))).catch((e) => setError(e.message)); }, [id, at]);
  const [, , file] = list.find(([key]) => key === at);
  const { history } = data.standards;
  return (
    <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[17rem_minmax(0,1fr)]">
      <nav aria-label="Documents" className="space-y-1.5 lg:sticky lg:top-4">
        {list.map(([key, title, , about]) => <button key={key} type="button" aria-current={at === key || undefined} onClick={() => { setAt(key); setError(''); }} className={cx('block w-full rounded-xl border p-3.5 text-left', at === key ? 'border-brand/60 bg-card' : 'border-transparent hover:bg-card')}><span className="block text-sm font-medium">{title}</span><span className="mt-0.5 block text-xs leading-relaxed text-faint">{about}</span></button>)}
        <button type="button" onClick={() => onTab('review')} className="block w-full rounded-xl p-3.5 text-left hover:bg-card"><span className="block text-sm font-medium">Fix list</span><span className="mt-0.5 block text-xs leading-relaxed text-faint">Choose findings on the review page and take them along as FIXES.md</span></button>
      </nav>
      <div className="min-w-0 space-y-6">
        {at === 'standards' && history && <Years history={history} />}
        <article className="panel min-w-0 p-5 sm:p-7">
          <div className="mb-6 flex flex-wrap items-center justify-between gap-2 border-b border-line pb-4"><span className="font-mono text-sm text-soft">{file}</span><span className="flex gap-2">{text && <><CopyButton text={text} /><Button icon={Download} onClick={() => save(file, text)}>Download</Button></>}</span></div>
          <ErrorNote>{error}</ErrorNote>
          {text ? <Markdown>{text.replace(/```mermaid[\s\S]*?```/, '_The downloaded file has a diagram here, which GitHub draws. On this page, open the map._')}</Markdown> : !error && <p className="text-sm text-faint">Writing</p>}
        </article>
      </div>
    </div>
  );
}

/** Commits per year, with those that name an AI assistant. */
function Years({ history }) {
  const [on, setOn] = useState(null);
  const top = Math.max(...history.years.map((y) => y.commits));
  const year = history.years[on ?? history.years.length - 1];
  return (
    <section className="panel p-5" aria-label="Commits per year">
      <div className="flex flex-wrap items-baseline justify-between gap-2"><h2 className="font-semibold">Commits per year</h2>
        <p className="text-sm text-soft">{year.year}: {year.commits.toLocaleString()} commits{history.assisted > 0 && `, ${year.assisted.toLocaleString()} name an AI assistant`}</p></div>
      <div className="mt-5 flex h-36 items-end gap-[2px]" onMouseLeave={() => setOn(null)}>
        {history.years.map((y, i) => (
          <button key={y.year} type="button" onMouseEnter={() => setOn(i)} onFocus={() => setOn(i)} aria-label={`${y.year}: ${y.commits} commits, ${y.assisted} name an AI assistant`} className="group flex h-full min-w-0 flex-1 flex-col items-center justify-end">
            <span className={cx('flex w-full max-w-[2.5rem] flex-col justify-end gap-[2px]', on !== null && on !== i && 'opacity-50')} style={{ height: `${Math.max(2, (y.commits / top) * 100)}%` }}>
              {y.assisted > 0 && <span className="block w-full rounded-t bg-[#d95926]" style={{ height: `${(y.assisted / y.commits) * 100}%`, minHeight: 2 }} />}
              <span className={cx('block w-full flex-1 bg-[#3987e5]', !y.assisted && 'rounded-t')} />
            </span>
          </button>))}
      </div>
      <div className="mt-1.5 flex gap-[2px] text-center text-[11px] text-faint">{history.years.map((y, i) => <span key={y.year} className="min-w-0 flex-1">{history.years.length < 12 || i % 2 === 0 ? `’${y.year.slice(2)}` : ''}</span>)}</div>
      {history.assisted > 0 && <p className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-soft"><span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-[#3987e5]" />Commits</span><span className="inline-flex items-center gap-1.5"><span className="h-2.5 w-2.5 rounded-sm bg-[#d95926]" />Name an AI assistant</span></p>}
    </section>
  );
}
