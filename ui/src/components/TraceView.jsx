import React, { useEffect, useMemo, useState } from 'react';
import { ChevronRight, Download, X, XCircle } from 'lucide-react';
import api from '../api';
import { Button, CopyButton, cx, duration, ErrorNote, tokens } from '../ui';

// Three hues for three jobs; setup and checks share a neutral. Every row also names its kind in words.
const KINDS = { llm: ['Model', 'bg-k1'], tool: ['Tool', 'bg-k2'], check: ['Check', 'bg-k3'], index: ['Setup', 'bg-faint'], run: ['Request', 'bg-line'] };
const NAMES = {
  explore_code: 'Explore code', read_file: 'Read file', list_files: 'List files', search_text: 'Search text', code_intel: 'Language server',
  edit_file: 'Edit file', write_file: 'Write file', delete_file: 'Delete file', run_command: 'Run command', update_plan: 'Update plan', verify: 'Verify result', workspace: 'Prepare workspace', 'code graph': 'Build code graph',
};
const describe = (s) => {
  if (s.kind === 'llm') return s.attrs.purpose === 'condense' ? 'Condense the conversation' : s.name === 'requirements' ? 'List requirements' : `Step ${s.attrs.step ?? ''}`;
  return NAMES[s.name] || s.name;
};
const detail = (s) => (s.attrs.waited_ms > 500 ? `waited ${duration(s.attrs.waited_ms)} for you, ` : '') + (s.attrs.command || s.attrs.path || (s.kind === 'llm' && s.attrs['gen_ai.usage.input_tokens'] !== undefined
  ? `${tokens(s.attrs['gen_ai.usage.input_tokens'])} in, ${tokens(s.attrs['gen_ai.usage.output_tokens'])} out` : ''));

export default function TraceView({ id, active }) {
  const [spans, setSpans] = useState(null);
  const [error, setError] = useState('');
  const [kind, setKind] = useState('');
  const [picked, setPicked] = useState(null);

  useEffect(() => {
    const load = () => api.trace(id).then(setSpans).catch((e) => setError(e.message));
    load();
    if (!active) return undefined;
    const t = setInterval(load, 2000);
    return () => clearInterval(t);
  }, [id, active]);

  const view = useMemo(() => {
    if (!spans?.length) return null;
    const now = Date.now();
    const end = (s) => s.end_ms || now;
    // A follow-up may start hours later, so each request gets its own time axis.
    return spans.filter((s) => s.kind === 'run').map((root) => {
      const rows = spans.filter((s) => s.parent_id === root.id);
      const total = Math.max(end(root) - root.start_ms, 1);
      const sum = (k) => rows.filter((s) => s.kind === k).reduce((n, s) => n + end(s) - s.start_ms, 0);
      const llm = rows.filter((s) => s.kind === 'llm');
      const add = (key) => llm.reduce((n, s) => n + (s.attrs[key] || 0), 0);
      return { root, rows, total, end, stats: { model: sum('llm'), tools: sum('tool'), calls: llm.length, toolCalls: rows.filter((s) => s.kind === 'tool').length,
        failed: rows.filter((s) => s.status === 'error' && s.kind === 'tool').length, input: add('gen_ai.usage.input_tokens'), cached: add('cached_tokens'), output: add('gen_ai.usage.output_tokens') } };
    });
  }, [spans]);

  if (error) return <div className="p-6"><ErrorNote>{error}</ErrorNote></div>;
  if (!spans) return <p className="p-6 text-sm text-faint">Loading</p>;
  if (!view) return <p className="p-6 text-sm text-faint">Nothing has been recorded yet</p>;

  return (
    <div className="flex h-full">
      <div className="timeline min-w-0 flex-1 overflow-y-auto p-4 sm:p-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <div role="group" aria-label="Show" className="flex flex-wrap gap-1.5">
            {[['', 'All'], ...['llm', 'tool', 'check', 'index'].map((k) => [k, KINDS[k][0]])].map(([k, label]) => (
              <button key={k} type="button" aria-pressed={kind === k} onClick={() => setKind(k)}
                className={cx('flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs', kind === k ? 'border-ink' : 'border-line text-soft hover:text-ink')}>
                {k && <span className={cx('h-2 w-2 rounded-full', KINDS[k][1])} aria-hidden />}{label}
              </button>))}
          </div>
          <Button kind="quiet" icon={Download} onClick={() => {
            const url = URL.createObjectURL(new Blob([JSON.stringify({ trace_id: id, spans }, null, 2)], { type: 'application/json' }));
            Object.assign(document.createElement('a'), { href: url, download: `trace-${id.slice(0, 8)}.json` }).click();
            URL.revokeObjectURL(url);
          }}>Download</Button>
        </div>
        {view.map(({ root, rows, total, end, stats }) => (
          <section key={root.id} className="mb-8" aria-label={root.name}>
            {view.length > 1 && <h2 className="mb-2 text-sm font-medium">{new Date(root.start_ms).toLocaleString()}</h2>}
            <dl className="timeline-stats panel mb-4 overflow-hidden bg-line">
              {[['Total time', duration(total), `${duration(stats.model)} in the model`], ['Model calls', stats.calls, `${tokens(stats.output)} tokens written`],
                ['Tool calls', stats.toolCalls, stats.failed ? `${stats.failed} did not work` : 'all worked'],
                ['Tokens read', tokens(stats.input), stats.cached ? `${Math.round((stats.cached / stats.input) * 100)}% from cache` : 'none from cache']].map(([k, v, sub]) => (
                <div key={k} className="bg-card px-4 py-3"><dt className="text-xs text-faint">{k}</dt><dd className="whitespace-nowrap text-lg font-semibold tabular-nums">{v}</dd><dd className="text-xs text-faint">{sub}</dd></div>))}
            </dl>
            <ol className="panel divide-y divide-line overflow-hidden">
              {rows.filter((s) => !kind || s.kind === kind).map((s) => {
                const ms = end(s) - s.start_ms;
                return (
                  <li key={s.id}>
                    <button type="button" onClick={() => setPicked(s)} aria-pressed={picked?.id === s.id} title={`${describe(s)}: ${duration(ms)}`}
                      className={cx('timeline-row w-full px-3 py-1.5 text-left text-xs', picked?.id === s.id ? 'bg-sunk' : 'hover:bg-sunk/60')}>
                      <span className="flex min-w-0 items-center gap-2 overflow-hidden">
                        <span className={cx('h-2 w-2 shrink-0 rounded-full', KINDS[s.kind][1])} aria-hidden /><span className="sr-only">{KINDS[s.kind][0]}</span>
                        <span className="shrink-0">{describe(s)}</span>
                        {s.status === 'error' && <XCircle size={13} className="shrink-0 text-bad" aria-label="Did not work" />}
                        <span className="min-w-0 truncate font-mono text-faint">{detail(s)}</span>
                      </span>
                      <span className="timeline-bar relative h-3" aria-hidden>
                        <span className={cx('absolute h-3 rounded-[4px]', KINDS[s.kind][1], s.status === 'running' && 'animate-pulse')}
                          style={{ left: `${((s.start_ms - root.start_ms) / total) * 100}%`, width: `max(3px, ${(ms / total) * 100}%)` }} />
                      </span>
                      <span className="whitespace-nowrap text-right tabular-nums text-soft">{duration(ms)}</span>
                    </button>
                  </li>);
              })}
            </ol>
          </section>))}
      </div>
      {picked && <Details id={id} span={picked} onClose={() => setPicked(null)} />}
    </div>
  );
}

function Details({ id, span, onClose }) {
  const [full, setFull] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let gone = false;
    setFull(null);
    api.span(id, span.id).then((s) => { if (!gone) setFull(s); }).catch((e) => setError(e.message));
    return () => { gone = true; };
  }, [id, span.id, span.end_ms]);
  const attrs = Object.entries(span.attrs).filter(([, v]) => v !== '' && v !== null && typeof v !== 'object');
  return (
    <aside aria-label="Step details" className="fixed inset-0 z-30 flex flex-col overflow-y-auto border-l border-line bg-card md:static md:w-[26rem] md:shrink-0">
      <div className="sticky top-0 flex items-center justify-between border-b border-line bg-card px-4 py-3">
        <h2 className="flex items-center gap-2 text-sm font-medium"><span className={cx('h-2 w-2 rounded-full', KINDS[span.kind][1])} aria-hidden />{describe(span)}</h2>
        <button type="button" aria-label="Close details" className="p-1 text-soft hover:text-ink" onClick={onClose}><X size={16} /></button>
      </div>
      <div className="space-y-4 p-4">
        <ErrorNote>{error}</ErrorNote>
        {attrs.length > 0 && <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-xs">{attrs.map(([k, v]) => <React.Fragment key={k}><dt className="text-faint">{k.replace(/^gen_ai\.(usage\.|request\.)?/, '').replaceAll('_', ' ')}</dt><dd className="break-all font-mono">{String(v)}</dd></React.Fragment>)}</dl>}
        {full && <>
          <Block title={span.kind === 'llm' ? 'Sent to the model' : 'Input'} text={full.input} closed={span.kind === 'llm'} />
          <Block title={span.kind === 'llm' ? 'Reply' : 'Output'} text={full.output} />
        </>}
      </div>
    </aside>
  );
}

function Block({ title, text, closed }) {
  if (!text) return null;
  return (
    <details open={!closed} className="group">
      <summary className="flex cursor-pointer list-none items-center gap-1 text-sm font-medium"><ChevronRight size={14} className="transition-transform group-open:rotate-90" aria-hidden />{title}</summary>
      <div className="mt-1 flex justify-end"><CopyButton text={text} /></div>
      <pre className="max-h-[32rem] overflow-auto whitespace-pre-wrap break-words rounded-lg bg-sunk p-3 text-xs">{text}</pre>
    </details>
  );
}
