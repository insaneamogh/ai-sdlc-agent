import React, { useMemo } from 'react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { AlertOctagon, AlertTriangle, Info } from 'lucide-react';
import { cx } from '../coding/ui';

// One colour per layer, checked for colour-blind separation on the panel background. Documents stay grey.
export const LAYERS = {
  ui: { color: '#3987e5', title: 'What people see', hint: 'Pages, buttons and styles that run in the browser or on a screen' },
  api: { color: '#d95926', title: 'Ways in', hint: 'Where requests and commands arrive' },
  logic: { color: '#199e70', title: 'The work', hint: 'The rules and calculations of the program' },
  data: { color: '#c98500', title: 'Data', hint: 'What is stored, and the code that stores it' },
  tests: { color: '#d55181', title: 'Tests', hint: 'Code that checks the other code' },
  setup: { color: '#9085e9', title: 'Setup and shipping', hint: 'Settings, packages, containers and scripts' },
  docs: { color: '#8b8b95', title: 'Documents', hint: 'Text for people' },
};

export const base = (path) => path.split('/').pop();
export const folderOf = (path) => path.split('/').slice(0, -1).join('/');

export const Dot = ({ layer, size = 10 }) => <span aria-hidden className="inline-block shrink-0 rounded-[3px]" style={{ width: size, height: size, background: LAYERS[layer]?.color }} />;

export const Place = ({ file, line, onOpen, className }) => (
  <button type="button" onClick={() => onOpen(file, line)} title={`Open ${file}`} className={cx('max-w-full truncate text-left font-mono text-xs text-brand-ink underline-offset-2 hover:underline', className)}>
    {file}{line ? `:${line}` : ''}
  </button>
);

const SEVERITY = { high: ['High', AlertOctagon, 'text-bad'], medium: ['Medium', AlertTriangle, 'text-warn'], low: ['Low', Info, 'text-soft'] };
export function Severity({ value }) {
  const [label, Icon, color] = SEVERITY[value];
  return <span className={cx('inline-flex shrink-0 items-center gap-1 text-xs font-medium', color)}><Icon size={13} aria-hidden />{label}</span>;
}

const LEVEL = { proven: ['Proven', 'Computed from the code, with nothing assumed', 'border-emerald-500/50 text-good'], likely: ['Likely', 'Computed or recognised, but something had to be assumed', 'border-line text-soft'], opinion: ['Opinion', 'A judgement. It may be wrong', 'border-line text-faint'] };
/** How sure a statement is. */
export function Level({ value }) {
  const [label, hint, look] = LEVEL[value] || LEVEL.likely;
  return <span title={hint} className={cx('inline-flex shrink-0 items-center rounded-md border px-1.5 text-xs font-medium leading-5', look)}>{label}</span>;
}

export const Panel = ({ title, note, aside, children, className }) => (
  <section className={cx('panel min-w-0 p-5', className)}>
    {title && <div className="mb-4 flex flex-wrap items-start justify-between gap-x-4 gap-y-1"><div className="min-w-0"><h2 className="font-semibold">{title}</h2>{note && <p className="mt-1 text-sm text-soft">{note}</p>}</div>{aside}</div>}
    {children}
  </section>
);

/** Cards of different heights in two columns that end at the same line: each goes where there is room, and the last ones stretch. */
export function Cards({ children }) {
  const items = React.Children.toArray(children).filter(Boolean);
  const box = React.useRef(null);
  const [columns, setColumns] = React.useState(null); // which cards are left and right, once their heights are known
  const [wide, setWide] = React.useState(false);
  React.useLayoutEffect(() => {
    const seen = new ResizeObserver(([e]) => { setWide(e.contentRect.width >= 900); });
    seen.observe(box.current);
    return () => seen.disconnect();
  }, []);
  React.useLayoutEffect(() => { setColumns(null); }, [wide, items.length]);
  React.useLayoutEffect(() => {
    if (columns || !wide) return;
    const heights = [];
    box.current.querySelectorAll('[data-card]').forEach((el) => { heights[Number(el.dataset.card)] = el.offsetHeight; });
    let best = null;
    for (let pick = 0; pick < 2 ** Math.min(items.length, 10); pick += 2) { // the first card stays on the left
      const sums = heights.reduce((s, h, i) => { s[(pick >> i) & 1] += h + 24; return s; }, [0, 0]);
      if (!best || Math.abs(sums[0] - sums[1]) < best.gap) best = { gap: Math.abs(sums[0] - sums[1]), pick };
    }
    setColumns([0, 1].map((side) => items.map((_, i) => i).filter((i) => ((best.pick >> i) & 1) === side)));
  }, [columns, wide, items.length]);
  const split = wide ? columns || [items.map((_, i) => i).filter((i) => i % 2 === 0), items.map((_, i) => i).filter((i) => i % 2)] : [items.map((_, i) => i)];
  return (
    <div ref={box} className="flex gap-6">
      {split.filter((c) => c.length).map((column, side) => (
        <div key={side} className="flex min-w-0 flex-1 flex-col gap-6">{column.map((i, at) => <div key={i} data-card={i} className={cx('grid min-w-0', columns && wide && at === column.length - 1 && 'flex-1')}>{items[i]}</div>)}</div>))}
    </div>
  );
}

export function Markdown({ children }) {
  return (
    <div className="prose-md doc">
      <ReactMarkdown remarkPlugins={[remarkGfm]} components={{
        a: ({ node, ...props }) => <a {...props} target="_blank" rel="noreferrer" />,
        img: () => null, // pictures from a stranger's project would call out to their server
      }}>{children}</ReactMarkdown>
    </div>
  );
}

// ---- code ------------------------------------------------------------------------

const WORDS = new Set(('def class return if elif else for while in not and or is None True False import from as with try except finally raise lambda yield async await pass break continue global nonlocal del assert '
  + 'function const let var new this typeof instanceof export default extends switch case throw catch null undefined true false interface type enum implements public private protected static void '
  + 'func package struct map chan go defer range fn impl trait pub use mod match mut let self Self where move fun val object override open data when int string bool float double char long final abstract '
  + 'end do then module require begin rescue ensure unless FROM RUN COPY CMD EXPOSE WORKDIR ENV USER ENTRYPOINT SELECT INSERT UPDATE DELETE CREATE TABLE WHERE INTO VALUES').split(' '));
const HASH = /\.(py|pyi|rb|sh|bash|ya?ml|toml|r|R|cfg|ini|env|conf|tf|mk)$|(^|\/)(Dockerfile|Makefile|Procfile|\.\w+)$/;

/** Splits code into lines of [text, kind]. Small on purpose: it colours, it does not understand. */
function colour(text, path) {
  const hash = HASH.test(path);
  const pattern = new RegExp(`(${hash ? '#[^\\n]*|"""[\\s\\S]*?"""|\'\'\'[\\s\\S]*?\'\'\'' : '\\/\\/[^\\n]*|\\/\\*[\\s\\S]*?\\*\\/|<!--[\\s\\S]*?-->'})|("(?:\\\\.|[^"\\\\\\n])*"|'(?:\\\\.|[^'\\\\\\n])*'|\`(?:\\\\.|[^\`\\\\])*\`)|(\\b\\d[\\w.]*\\b)|([A-Za-z_$][\\w$]*)`, 'g');
  const lines = [[]];
  const put = (piece, kind) => piece.split('\n').forEach((part, i) => {
    if (i) lines.push([]);
    if (part) lines[lines.length - 1].push([part, kind]);
  });
  let at = 0;
  for (const m of text.matchAll(pattern)) {
    if (m.index > at) put(text.slice(at, m.index), '');
    put(m[0], m[1] ? 'comment' : m[2] ? 'text' : m[3] ? 'number' : WORDS.has(m[4]) ? 'word' : text[m.index + m[0].length] === '(' ? 'call' : '');
    at = m.index + m[0].length;
  }
  put(text.slice(at), '');
  return lines;
}
const LOOK = { comment: 'text-faint italic', text: 'text-emerald-300/90', number: 'text-amber-300/90', word: 'text-sky-300', call: 'text-orange-200' };
const WAVE = { high: 'wave-high', medium: 'wave-medium', low: 'wave-low' };

/** Code with line numbers. `marks` are findings: their lines get a wavy underline. */
export const Code = React.memo(function Code({ text, path = '', start = 1, marks = [], focus, onMark, className }) {
  const lines = useMemo(() => colour(text, path), [text, path]);
  const at = useMemo(() => {
    const found = new Map();
    const rank = { high: 0, medium: 1, low: 2 };
    marks.forEach((m) => { for (let n = m.line; n <= Math.min(m.end, m.line + 40); n += 1) if (!found.has(n) || rank[m.severity] < rank[found.get(n).severity]) found.set(n, m); });
    return found;
  }, [marks]);
  const wide = String(start + lines.length).length;
  return (
    <pre className={cx('overflow-auto rounded-lg bg-sunk py-2 font-mono text-xs leading-5', className)}>
      <code className="block w-max min-w-full">
        {lines.map((parts, i) => {
          const n = start + i;
          const mark = at.get(n);
          const lead = parts[0]?.[0].match(/^\s*/)[0] || '';
          return (
            <span key={n} data-line={n} onClick={mark && onMark ? () => onMark(mark) : undefined} title={mark ? `${mark.title}. ${mark.note || ''}` : undefined}
              className={cx('flex pr-4', n === focus && 'bg-brand/20', mark && onMark && 'cursor-pointer hover:bg-white/5')}>
              <span className="mr-3 select-none border-r border-line pl-3 pr-2 text-right text-faint" style={{ minWidth: `${wide + 3}ch` }}>{n}</span>
              <span className="whitespace-pre">{lead}<span className={mark ? WAVE[mark.severity] : undefined}>{parts.map(([piece, kind], k) => <span key={k} className={LOOK[kind]}>{k ? piece : piece.slice(lead.length)}</span>)}{!parts.length && ' '}</span></span>
            </span>);
        })}
      </code>
    </pre>
  );
});
