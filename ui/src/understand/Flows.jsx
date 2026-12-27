import React, { useEffect, useMemo, useState } from 'react';
import { AppWindow, Database, Map as MapIcon, MousePointerClick, Pause, Play, Send, Server, Terminal, Workflow } from 'lucide-react';
import { Button, cx, Input } from '../coding/ui';
import api from './api';
import { Code, Place } from './parts';

const KIND = {
  click: [MousePointerClick, 'A person does this'], start: [Terminal, 'The program begins'], function: [Workflow, 'Function'], request: [Send, 'Over the network'],
  route: [Server, 'The server answers'], table: [Database, 'Database'],
};
const LANES = [['screen', 'In the browser', AppWindow], ['server', 'On the server', Server], ['data', 'In the database', Database]];

/** Which of the three places each step happens in. */
function lanes(flow) {
  let at = flow.start === 'request' || flow.start === 'run' ? 'server' : 'screen';
  return flow.steps.map((s) => {
    if (s.kind === 'table') return 'data';
    if (s.kind === 'route') at = 'server';
    return at;
  });
}

export default function Flows({ id, data, onOpen, onMap }) {
  const { flows } = data;
  const [text, setText] = useState('');
  const [at, setAt] = useState(0);
  const [step, setStep] = useState(0);
  const [playing, setPlaying] = useState(false);
  const shown = useMemo(() => flows.map((f, i) => [f, i]).filter(([f]) => `${f.title} ${f.steps.map((s) => s.name).join(' ')}`.toLowerCase().includes(text.toLowerCase())), [flows, text]);
  const flow = flows[at];
  useEffect(() => {
    if (!playing) return undefined;
    if (step >= flow.steps.length - 1) { setPlaying(false); return undefined; }
    const timer = setTimeout(() => setStep(step + 1), 1300);
    return () => clearTimeout(timer);
  }, [playing, step, flow]);

  if (!flows.length) return <Empty />;
  const lane = lanes(flow);
  const used = LANES.filter(([key]) => lane.includes(key));
  const here = flow.steps[step];
  const choose = (i) => { setAt(i); setStep(0); setPlaying(false); };
  return (
    <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[17rem_minmax(0,1fr)]">
      <section className="panel min-w-0 p-3 lg:sticky lg:top-4" aria-label="Things that happen">
        {flows.length > 8 && <Input aria-label="Filter" placeholder="Filter" value={text} onChange={(e) => setText(e.target.value)} className="mb-2 !py-2" />}
        <ul className="max-h-56 space-y-0.5 overflow-y-auto lg:max-h-[calc(100dvh-14rem)]">
          {shown.map(([f, i]) => {
            const [Icon] = KIND[{ request: 'route', run: 'start' }[f.start] || 'click'];
            return (
              <li key={i}><button type="button" aria-current={i === at || undefined} onClick={() => choose(i)} className={cx('flex w-full items-start gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm', i === at ? 'bg-zinc-800 text-ink' : 'text-soft hover:bg-sunk hover:text-ink')}>
                <Icon size={15} className="mt-0.5 shrink-0" aria-hidden /><span className="min-w-0"><span className="block break-words">{f.title}</span><span className="block text-xs text-faint">{f.steps.length} steps{f.complete ? ', from screen to database' : ''}</span></span></button></li>);
          })}
          {!shown.length && <li className="px-2 py-1 text-sm text-faint">Nothing matches</li>}
        </ul>
      </section>

      <section className="min-w-0" aria-label={flow.title}>
        <div className="mb-5 flex flex-wrap items-center justify-between gap-3">
          <div className="min-w-0"><h2 className="break-words text-lg font-semibold">{flow.start === 'click' ? `Someone clicks “${flow.title}”` : flow.start === 'submit' ? `Someone sends “${flow.title}”` : flow.title}</h2>
            <p className="text-sm text-soft">{flow.start === 'run' ? 'What the program calls first, in order.' : 'What happens next, step by step. Select a step to see its code.'}</p></div>
          <div className="flex gap-2">
            <Button icon={playing ? Pause : Play} onClick={() => { if (!playing && step >= flow.steps.length - 1) setStep(0); setPlaying(!playing); }}>{playing ? 'Pause' : 'Play'}</Button>
            <Button icon={MapIcon} onClick={() => onMap(flow)}>Show on the map</Button>
          </div>
        </div>
        <div className="grid gap-x-4" style={{ gridTemplateColumns: `repeat(${used.length}, minmax(0, 1fr))` }}>
          {used.map(([key, title, Icon]) => <p key={key} className="mb-3 flex items-center gap-2 border-b border-line pb-2 text-xs font-medium text-soft"><Icon size={14} aria-hidden /><span className="truncate">{title}</span></p>)}
          {flow.steps.map((s, i) => {
            const [Icon, what] = KIND[s.kind];
            const column = used.findIndex(([key]) => key === lane[i]);
            const next = i + 1 < flow.steps.length ? used.findIndex(([key]) => key === lane[i + 1]) : column;
            return (
              <React.Fragment key={i}>
                <button type="button" onClick={() => { setStep(i); setPlaying(false); }} aria-current={i === step ? 'step' : undefined} style={{ gridColumn: column + 1, gridRow: i * 2 + 2 }}
                  className={cx('panel min-w-0 p-3 text-left transition-all duration-300', i === step ? 'border-brand-ink shadow-[0_0_0_1px_#fb923c,0_8px_30px_-12px_#f97316]' : i < step && playing ? 'border-brand/50' : 'hover:border-zinc-600')}>
                  <span className="flex items-center gap-2 text-xs text-faint"><Icon size={14} className={i === step ? 'text-brand-ink' : ''} aria-hidden />{i + 1}. {what}{!s.sure && <span className="text-warn">likely</span>}</span>
                  <span className="mt-1 block break-words font-mono text-[13px] font-medium">{s.kind === 'click' ? `“${s.name}”` : s.name}</span>
                  {s.detail && s.kind !== 'click' && <span className="mt-1 block text-xs leading-relaxed text-soft">{s.detail}</span>}
                </button>
                {i + 1 < flow.steps.length && <Arrow row={i * 2 + 3} from={column} to={next} count={used.length} lit={i < step} />}
              </React.Fragment>);
          })}
        </div>
        <Look key={`${at}-${step}`} id={id} step={here} onOpen={onOpen} />
      </section>
    </div>
  );
}

/** The line between two steps, across to another column when the work moves to another place. */
function Arrow({ row, from, to, count, lit }) {
  const x = (i) => ((i + 0.5) / count) * 100;
  return (
    <svg aria-hidden className="h-8 w-full" style={{ gridColumn: '1 / -1', gridRow: row }} viewBox="0 0 100 32" preserveAspectRatio="none">
      <path d={from === to ? `M${x(from)},0 V32` : `M${x(from)},0 C${x(from)},22 ${x(to)},10 ${x(to)},32`} fill="none" vectorEffect="non-scaling-stroke" stroke={lit ? '#fb923c' : '#52525b'} strokeWidth={2} strokeDasharray={from === to ? undefined : '5 4'} />
    </svg>
  );
}

const files = new Map(); // what was fetched while going through the steps
function Look({ id, step, onOpen }) {
  const [code, setCode] = useState(null);
  useEffect(() => {
    let current = true;
    const key = `${id}:${step.file}`;
    if (!files.has(key)) files.set(key, api.file(id, step.file));
    files.get(key).then((f) => current && setCode(f.code)).catch(() => files.delete(key));
    return () => { current = false; };
  }, [id, step]);
  const first = Math.max(1, step.line - 3);
  return (
    <div className="panel mt-6 p-4">
      <p className="mb-3 flex flex-wrap items-center justify-between gap-2 text-sm"><span className="text-soft">The code of this step</span><Place file={step.file} line={step.line} onOpen={onOpen} /></p>
      {code !== null && <Code text={code.split('\n').slice(first - 1, first + 19).join('\n')} path={step.file} start={first} focus={step.line} />}
    </div>
  );
}

const Empty = () => (
  <div className="panel p-8 text-center"><p className="font-medium">No path from a click or a request was found</p>
    <p className="mx-auto mt-2 max-w-md text-sm text-soft">That is normal for libraries, notebooks and collections of scripts. The map shows how the files depend on each other.</p></div>
);
