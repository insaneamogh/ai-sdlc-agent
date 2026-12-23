import React, { useEffect, useMemo, useState } from 'react';
import api from '../api';
import { CopyButton, cx, ErrorNote } from '../ui';

function parse(diff) {
  return diff.split(/^(?=diff --git )/m).filter((p) => p.startsWith('diff --git')).map((part) => {
    const lines = part.replace(/\n$/, '').split('\n');
    const start = lines.findIndex((l) => l.startsWith('@@'));
    const name = (lines.find((l) => l.startsWith('+++ b/')) || lines.find((l) => l.startsWith('--- a/')) || lines[0].replace(/^diff --git a\/(.*) b\/.*$/, '+++ b/$1')).slice(6);
    return { name, lines: start < 0 ? [] : lines.slice(start), note: start < 0 ? lines.slice(1).find((l) => /Binary|mode|rename/.test(l)) || 'No text changes' : '' };
  });
}

export function DiffLines({ lines }) {
  let a = 0;
  let b = 0;
  return (
    <div className="min-w-max font-mono text-xs leading-5">
      {lines.map((l, i) => {
        const hunk = l.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@(.*)/);
        if (hunk) {
          a = +hunk[1]; b = +hunk[2];
          return <div key={i} className="bg-sunk px-3 py-0.5 text-faint">{hunk[3].trim() || `Line ${b}`}</div>;
        }
        const add = l[0] === '+';
        const del = l[0] === '-';
        if (l[0] === '\\') return null;
        const left = add ? '' : a++;
        const right = del ? '' : b++;
        return (
          <div key={i} className={cx('flex', add && 'bg-good/10', del && 'bg-bad/10')}>
            <span className="w-10 shrink-0 select-none pr-2 text-right text-faint" aria-hidden>{left}</span>
            <span className="w-10 shrink-0 select-none pr-2 text-right text-faint" aria-hidden>{right}</span>
            <span className={cx('w-4 shrink-0 select-none text-center', add && 'text-good', del && 'text-bad')}>{add ? '+' : del ? '-' : ''}</span>
            <span className="whitespace-pre pr-4">{l.slice(1) || ' '}</span>
          </div>
        );
      })}
    </div>
  );
}

export default function DiffView({ id, files, active, version }) {
  const [diff, setDiff] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => { if (!active) api.diff(id).then((d) => setDiff(d || '')).catch((e) => setError(e.message)); }, [id, active, version]);
  const parts = useMemo(() => parse(diff || ''), [diff]);
  if (error) return <div className="p-6"><ErrorNote>{error}</ErrorNote></div>;
  if (active) return <p className="p-6 text-sm text-faint">The full diff appears when the agent finishes. Until then, open any edit in Activity.</p>;
  if (diff === null) return <p className="p-6 text-sm text-faint">Loading</p>;
  if (!parts.length) return <p className="p-6 text-sm text-faint">No files were changed</p>;
  const jump = (name) => document.getElementById(`file-${name}`)?.scrollIntoView({ behavior: 'smooth' });
  return (
    <div className="flex h-full">
      <nav aria-label="Changed files" className={cx('hidden w-64 shrink-0 overflow-y-auto border-r border-line p-3', files.length > 1 && 'lg:block')}>
        {files.map((f) => (
          <button key={f.path} type="button" onClick={() => jump(f.path)} title={f.path} className="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left text-xs hover:bg-sunk">
            <span className="min-w-0 truncate font-mono" dir="rtl"><bdi>{f.path}</bdi></span>
            <span className="shrink-0 font-mono"><span className="text-good">+{f.added}</span> <span className="text-bad">-{f.removed}</span></span>
          </button>))}
      </nav>
      <div className="min-w-0 flex-1 space-y-4 overflow-y-auto p-4 sm:p-6">
        <div className="flex justify-end"><CopyButton text={diff} label="Copy patch" /></div>
        {parts.map((p) => (
          <section key={p.name} id={`file-${p.name}`} className="panel scroll-mt-4 overflow-hidden">
            <h2 className="border-b border-line px-4 py-2 font-mono text-xs font-medium">{p.name}</h2>
            <div className="overflow-x-auto">{p.note ? <p className="p-4 text-xs text-faint">{p.note}</p> : <DiffLines lines={p.lines} />}</div>
          </section>))}
      </div>
    </div>
  );
}
