import React, { useEffect, useRef } from 'react';
import { cx } from '../coding/ui';
import { Code } from '../understand/parts';

/** A small code editor: the coloured text lies under a transparent text box, so nothing has to be loaded. */
export default function Editor({ value, onChange, file = 'robot.py', line, follow, error, label = 'Program', className }) {
  const box = useRef(null);
  const leave = useRef(false);
  const rows = value.split('\n').length;
  useEffect(() => { // the text has 20 px per line
    const n = error || (follow && line);
    const el = box.current;
    if (el.contains(document.activeElement) || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    if (n && (n * 20 < el.scrollTop + 20 || n * 20 > el.scrollTop + el.clientHeight - 30)) el.scrollTop = n * 20 - el.clientHeight * 0.4;
  }, [line, follow, error]);
  const edit = (el, from, to, text, at) => { el.setRangeText(text, from, to, 'end'); if (at !== undefined) el.setSelectionRange(at, at); onChange(el.value); };
  const press = (e) => {
    if (e.key === 'Shift') return;
    const tabOut = leave.current && e.key === 'Tab';
    leave.current = e.key === 'Escape';
    if (tabOut) return;
    const el = e.currentTarget;
    const { selectionStart: a, selectionEnd: b } = el;
    const start = value.lastIndexOf('\n', a - 1) + 1;
    if (e.key === 'Tab' && !e.altKey && !e.ctrlKey && !e.metaKey) {
      e.preventDefault();
      const block = value.slice(start, b);
      const moved = e.shiftKey ? block.replace(/^ {1,4}/gm, '') : a === b ? null : block.replace(/^/gm, '    ');
      if (moved === null) edit(el, a, b, '    ');
      else { el.setRangeText(moved, start, b, 'select'); onChange(el.value); }
    } else if (e.key === 'Enter' && !e.metaKey && !e.ctrlKey) {
      e.preventDefault();
      const before = value.slice(start, a);
      edit(el, a, b, `\n${before.match(/^ */)[0]}${/[:{]\s*(#.*)?$/.test(before) ? '    ' : ''}`);
    }
  };
  return (
    <div className="group min-w-0">
      <p className="invisible py-1 text-xs text-soft group-focus-within:visible">Esc, then Tab leaves the editor</p>
      <div ref={box} className={cx('relative overflow-auto rounded-lg border border-line bg-sunk', className)}>
        <div className="relative min-h-full w-max min-w-full">
          <div aria-hidden><Code text={value || ' '} path={file} focus={error || line} marks={error ? [{ line: error, end: error, severity: 'high', title: 'The mistake is here' }] : []} className="!overflow-visible !rounded-none !bg-transparent" /></div>
          <textarea aria-label={`${label}. Escape, then Tab leaves the editor.`} value={value} rows={rows} wrap="off" spellCheck={false} autoCapitalize="off" autoCorrect="off" onChange={(e) => onChange(e.target.value)} onKeyDown={press} onBlur={() => { leave.current = false; }}
            className="absolute inset-0 h-full w-full resize-none overflow-hidden whitespace-pre bg-transparent py-2 pr-4 font-mono text-xs leading-5 text-transparent caret-orange-400 outline-none selection:bg-orange-500/30"
            style={{ paddingLeft: `calc(${String(1 + rows).length + 3}ch + 1.25rem + 1px)` }} />
        </div>
      </div>
    </div>
  );
}
