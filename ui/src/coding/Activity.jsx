import React, { useEffect, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { AlertTriangle, Check, ChevronRight, Circle, CircleDot, Compass, FileEdit, FileText, FileX, Info, ListChecks, Loader2, Network, Plug, Search, Terminal, Undo2, Users, X } from 'lucide-react';
import { Button, cx, duration } from './ui';
import { DiffLines } from './DiffView';

export const Markdown = ({ children }) => (
  <div className="prose-md"><ReactMarkdown remarkPlugins={[remarkGfm]} components={{ a: (p) => <a href={p.href} target="_blank" rel="noreferrer">{p.children}</a>, img: () => null }}>{children}</ReactMarkdown></div>
);

// Folds the event log into what a person wants to read: one row per tool call, the latest plan, answered approvals.
export function buildFeed(events) {
  const feed = [];
  const tools = {};
  const approvals = {};
  for (const e of events) {
    const { type, data, ts } = e;
    if (type === 'tool_start') {
      const row = { type: 'tool', key: e.seq, ts, ...data };
      tools[data.id] = row;
      if (data.name !== 'update_plan') feed.push(row);
    } else if (type === 'tool_end') {
      const row = tools[data.id];
      if (row) Object.assign(row, { done: true, ok: data.ok, output: data.output, meta: data.meta, ms: ts - row.ts - (data.meta?.waited_ms || 0) });
    } else if (type === 'approval') {
      approvals[data.id] = { type, key: e.seq, ...data };
      feed.push(approvals[data.id]);
    } else if (type === 'approval_done') {
      if (approvals[data.id]) approvals[data.id].allowed = data.allowed;
    } else if (type === 'plan') {
      const old = feed.findIndex((r) => r.type === 'plan');
      if (old >= 0) feed.splice(old, 1);
      feed.push({ type, key: e.seq, ...data });
    } else if (['user', 'assistant', 'notice', 'requirements', 'result', 'setup', 'undo'].includes(type)) {
      feed.push({ type, key: e.seq, ts, ...data });
    } else if (type === 'status' && data.error) {
      feed.push({ type: 'notice', key: e.seq, level: 'error', text: data.error });
    }
  }
  return feed;
}

export default function Activity({ feed, draft, run, active, canAnswer, onApprove, onOpenChanges }) {
  const box = useRef(null);
  const pinned = useRef(true);
  useEffect(() => { if (pinned.current && box.current) box.current.scrollTop = box.current.scrollHeight; }, [feed, draft]);
  return (
    <div ref={box} className="h-full overflow-y-auto" onScroll={(e) => { const t = e.currentTarget; pinned.current = t.scrollHeight - t.scrollTop - t.clientHeight < 80; }}>
      <div className="mx-auto max-w-3xl space-y-3 px-4 py-6 sm:px-6">
        {feed.map((row) => <Row key={row.key} row={row} active={active} canAnswer={canAnswer} onApprove={onApprove} onOpenChanges={onOpenChanges} />)}
        {active && (draft.text
          ? <p className="whitespace-pre-wrap text-sm leading-relaxed">{draft.text}</p>
          : run.status !== 'waiting' && <p className="flex items-center gap-2 text-sm text-faint" aria-live="polite"><Loader2 size={14} className="animate-spin" aria-hidden />{draft.reasoning ? 'Thinking' : 'Working'}</p>)}
      </div>
    </div>
  );
}

function Row({ row, active, canAnswer, onApprove, onOpenChanges }) {
  switch (row.type) {
    case 'user': return <div className="flex justify-end"><p className="max-w-[85%] whitespace-pre-wrap break-words rounded-xl bg-sunk px-4 py-2.5 text-sm">{row.text}</p></div>;
    case 'assistant': return (
      <div>
        {row.reasoning && <details className="mb-1 text-xs text-faint"><summary className="cursor-pointer">Reasoning</summary><p className="mt-1 whitespace-pre-wrap border-l-2 border-line pl-3">{row.reasoning}</p></details>}
        {row.text && <Markdown>{row.text}</Markdown>}
      </div>
    );
    case 'tool': return <Tool row={row} active={active} />;
    case 'setup': return <p className="flex items-center gap-2 text-xs text-faint"><Check size={14} aria-hidden />{row.text}</p>;
    case 'notice': {
      const bad = row.level !== 'info';
      return <p className={cx('flex items-start gap-2 rounded-lg border px-3 py-2 text-sm', bad ? 'border-warn/40 bg-warn/10' : 'border-line text-soft')}>{bad ? <AlertTriangle size={16} className="mt-0.5 shrink-0 text-warn" aria-hidden /> : <Info size={16} className="mt-0.5 shrink-0" aria-hidden />}{row.text}</p>;
    }
    case 'plan': return (
      <section className="panel p-4" aria-label="Plan">
        <h2 className="mb-2 flex items-center gap-2 text-sm font-medium"><ListChecks size={16} aria-hidden />Plan</h2>
        <ol className="space-y-1.5">{row.steps.map((s, i) => (
          <li key={i} className={cx('flex items-start gap-2 text-sm', s.status === 'done' && 'text-faint')}>
            {s.status === 'done' ? <Check size={16} className="mt-0.5 shrink-0 text-good" aria-label="Done" /> : s.status === 'in_progress' ? <CircleDot size={16} className="mt-0.5 shrink-0 text-brand" aria-label="In progress" /> : <Circle size={16} className="mt-0.5 shrink-0 text-faint" aria-label="To do" />}{s.step}
          </li>))}</ol>
      </section>
    );
    case 'requirements': return (
      <section className="panel p-4" aria-label="Requirements">
        <h2 className="mb-2 text-sm font-medium">Requirements found in the task</h2>
        <ul className="space-y-2">{row.items.map((r) => <li key={r.id} className="text-sm"><span className="mr-2 font-mono text-xs text-faint">{r.id}</span>{r.description}</li>)}</ul>
      </section>
    );
    case 'undo': return <p className="flex items-start gap-2 text-sm text-soft"><Undo2 size={16} className="mt-0.5 shrink-0" aria-hidden /><span>You took back the changes to {row.restored.join(', ') || 'no files'}{row.kept.length > 0 && `. Left alone because they changed since: ${row.kept.join(', ')}`}</span></p>;
    case 'approval': return row.allowed !== undefined || !active ? (
      <p className="flex items-start gap-2 text-xs text-faint">{row.allowed ? <Check size={14} className="mt-px shrink-0" aria-hidden /> : <X size={14} className="mt-px shrink-0" aria-hidden />}<span className="min-w-0 break-words">{row.allowed ? 'You allowed' : row.allowed === false ? 'You did not allow' : 'Never answered'}: <code className="font-mono">{row.text.length > 160 ? `${row.text.slice(0, 160)}…` : row.text}</code></span></p>
    ) : (
      <section className="panel border-warn p-4" aria-label="Permission">
        <p className="text-sm">{`The agent wants to ${ASKS[row.kind]}:`}</p>
        {row.kind === 'edit'
          ? <div className="mt-2 max-h-80 overflow-auto rounded-lg border border-line"><p className="border-b border-line bg-sunk px-3 py-1.5 font-mono text-xs">{row.text}</p>{row.diff && <DiffLines lines={row.diff.split('\n')} />}</div>
          : <pre className="mt-2 overflow-x-auto rounded-lg bg-sunk p-3 text-xs">{row.text}</pre>}
        {!canAnswer && <p className="mt-3 text-sm text-soft">Answer this in the terminal.</p>}
        {canAnswer && (
          <div className="mt-3 flex flex-wrap gap-2">
            <Button kind="primary" onClick={() => onApprove(row.id, true, false)}>Allow once</Button>
            <Button onClick={() => onApprove(row.id, true, true)}>{{ edit: 'Allow all edits', command: 'Allow all commands', network: 'Always allow network', connector: 'Allow all connectors' }[row.kind]}</Button>
            <Button kind="danger" onClick={() => onApprove(row.id, false, false)}>No</Button>
          </div>)}
      </section>
    );
    case 'result': return <Result row={row} onOpenChanges={onOpenChanges} />;
    default: return null;
  }
}

const ASKS = { edit: 'make this change', command: 'run this command', network: 'run this command with network access', connector: 'use this connector' };

const TOOLS = {
  explore_code: [Compass, 'Explored', (a) => a.query], read_file: [FileText, 'Read', (a) => a.path + (a.offset ? ` from line ${a.offset}` : '')],
  list_files: [FileText, 'Listed files', (a) => a.pattern || ''], search_text: [Search, 'Searched for', (a) => a.pattern],
  code_intel: [Network, 'Looked up', (a) => `${a.action} of ${a.symbol}`], edit_file: [FileEdit, 'Edited', (a) => a.path],
  write_file: [FileEdit, 'Wrote', (a) => a.path], delete_file: [FileX, 'Deleted', (a) => a.path], run_command: [Terminal, 'Ran', (a) => a.command],
  team_graph: [Network, 'Asked the shared graph', (a) => a.query], delegate: [Users, 'Asked a helper', (a) => a.question],
};

const NOW = { explore_code: 'Exploring', read_file: 'Reading', list_files: 'Listing files', search_text: 'Searching for', code_intel: 'Looking up', edit_file: 'Editing', write_file: 'Writing', delete_file: 'Deleting', run_command: 'Running', delegate: 'Asking a helper' };

function Tool({ row, active }) {
  const [open, setOpen] = useState(false);
  const [Icon, verb, detail] = TOOLS[row.name] || [Plug, row.name.replace('__', ': '), (a) => Object.values(a).filter((v) => typeof v === 'string').join(' ')];
  const meta = row.meta || {};
  return (
    <div className="rounded-lg border border-line bg-card">
      <button type="button" aria-expanded={open} disabled={!row.done} onClick={() => setOpen(!open)} className="flex w-full items-center gap-2.5 px-3 py-2 text-left text-sm">
        {row.done || !active ? <Icon size={15} className="shrink-0 text-faint" aria-hidden /> : <Loader2 size={15} className="shrink-0 animate-spin text-brand" aria-hidden />}
        <span className="shrink-0 text-soft">{!row.done && active ? NOW[row.name] || verb : verb}</span>
        <span className="min-w-0 flex-1 truncate font-mono text-[13px]">{detail(row.args || {})}</span>
        {meta.added !== undefined && <span className="shrink-0 font-mono text-xs"><span className="text-good">+{meta.added}</span> <span className="text-bad">-{meta.removed}</span></span>}
        {meta.errors > 0 && <span className="shrink-0 text-xs text-warn">{meta.errors} {meta.errors === 1 ? 'problem' : 'problems'}</span>}
        {row.done && (row.ok ? null : <span className="flex shrink-0 items-center gap-1 text-xs text-bad"><X size={14} aria-hidden />{meta.exit !== undefined ? `exit ${meta.exit}` : 'did not work'}</span>)}
        {row.ok && meta.check && <span className="flex shrink-0 items-center gap-1 text-xs text-good"><Check size={14} aria-hidden />passed</span>}
        {row.done && row.ms > 1000 && <span className="hidden shrink-0 text-xs text-faint sm:inline">{duration(row.ms)}</span>}
        <ChevronRight size={14} className={cx('shrink-0 text-faint transition-transform', open && 'rotate-90', !row.done && 'invisible')} aria-hidden />
      </button>
      {open && <div className="max-h-96 overflow-auto border-t border-line">
        {meta.diff ? <><DiffLines lines={meta.diff.split('\n')} />{meta.errors > 0 && <pre className="whitespace-pre-wrap border-t border-line p-3 text-xs">{row.output}</pre>}</> : <pre className="whitespace-pre-wrap break-words p-3 text-xs">{row.output}</pre>}
      </div>}
    </div>
  );
}

const HEAD = { verified: ['Done, and checked', 'text-good'], unverified: ['Done, but not verified', 'text-warn'], stopped: ['Stopped before finishing', 'text-warn'] };

function Result({ row, onOpenChanges }) {
  const head = HEAD[row.outcome];
  const files = row.files || [];
  return (
    <section className="panel space-y-3 p-4" aria-label="Result">
      {head && <h2 className={cx('flex items-center gap-2 text-sm font-semibold', head[1])}>{row.outcome === 'verified' ? <Check size={16} aria-hidden /> : <AlertTriangle size={16} aria-hidden />}{head[0]}</h2>}
      {row.summary && <Markdown>{row.summary}</Markdown>}
      {row.evidence && <p className="text-sm text-soft">This passed on the final code: <code className="rounded bg-sunk px-1.5 py-0.5 font-mono text-xs">{row.evidence}</code></p>}
      {row.reason && <p className="text-sm text-soft">Why: {row.reason}</p>}
      {row.caution && <p className="flex items-start gap-2 rounded-lg border border-warn/40 bg-warn/10 px-3 py-2 text-sm"><AlertTriangle size={16} className="mt-0.5 shrink-0 text-warn" aria-hidden />{row.caution}</p>}
      {files.length > 0 && (
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line pt-3">
          <span className="text-sm text-soft">{files.length} {files.length === 1 ? 'file' : 'files'} changed <span className="font-mono text-xs"><span className="text-good">+{files.reduce((n, f) => n + f.added, 0)}</span> <span className="text-bad">-{files.reduce((n, f) => n + f.removed, 0)}</span></span></span>
          <Button onClick={onOpenChanges}>Review changes</Button>
        </div>)}
    </section>
  );
}
