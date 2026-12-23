import React, { useState } from 'react';
import { Check, ChevronDown, ChevronRight, Copy } from 'lucide-react';

/** Lines of a unified diff with their line numbers, without the file header. */
function parse(diff) {
  const lines = diff.replace(/\n$/, '').split('\n');
  const start = lines.findIndex((line) => line.startsWith('@@'));
  if (start < 0) return [];
  let before = 0;
  let after = 0;
  return lines.slice(start).map((text) => {
    const hunk = text.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)/);
    if (hunk) {
      before = Number(hunk[1]);
      after = Number(hunk[2]);
      return { kind: 'hunk', text };
    }
    if (text.startsWith('+')) return { kind: 'add', text, number: after++ };
    if (text.startsWith('-')) return { kind: 'remove', text, number: before++ };
    if (text.startsWith('\\')) return { kind: 'hunk', text };
    before++;
    return { kind: 'same', text, number: after++ };
  });
}

const STYLES = {
  hunk: 'bg-blue-950/40 text-blue-300',
  add: 'bg-emerald-950/50 text-emerald-300',
  remove: 'bg-red-950/50 text-red-300',
  same: 'text-zinc-400',
};

export default function FileDiff({ file, open: initiallyOpen }) {
  const [open, setOpen] = useState(initiallyOpen);
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    await navigator.clipboard.writeText(file.content ?? '');
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
  const Chevron = open ? ChevronDown : ChevronRight;

  return (
    <div className="border border-zinc-800 rounded-2xl overflow-hidden">
      <div className="flex items-center gap-3 bg-zinc-900 px-4 py-2.5">
        <button type="button" aria-expanded={open} onClick={() => setOpen(!open)} className="flex items-center gap-2 min-w-0 flex-1 text-left">
          <Chevron size={16} className="text-zinc-500 shrink-0" />
          <span className="font-mono text-sm text-zinc-200 truncate">{file.filepath}</span>
          <span className="text-xs text-zinc-500">{file.action}</span>
        </button>
        <span className="font-mono text-xs text-emerald-400">+{file.additions}</span>
        <span className="font-mono text-xs text-red-400">-{file.deletions}</span>
        {file.content != null && (
          <button type="button" onClick={copy} aria-label={`Copy ${file.filepath}`} className="text-zinc-400 hover:text-zinc-200">
            {copied ? <Check size={15} /> : <Copy size={15} />}
          </button>
        )}
      </div>
      {open && (
        <>
          {file.kind === 'code' && (
            <p className="px-4 py-2 text-xs text-zinc-400 border-t border-zinc-800">
              {file.purpose} · {file.implements_requirements.join(', ')}
            </p>
          )}
          <div className="overflow-x-auto bg-zinc-950 border-t border-zinc-800">
            <div className="min-w-max font-mono text-xs leading-5">
              {parse(file.diff).map((line, i) => (
                <div key={i} className={`flex ${STYLES[line.kind]}`}>
                  <span className="w-12 shrink-0 pr-3 text-right text-zinc-600 select-none">{line.number}</span>
                  <pre className="pr-4">{line.text || ' '}</pre>
                </div>
              ))}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
