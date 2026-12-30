import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Map as MapIcon, Pause, Play, Search } from 'lucide-react';
import { Button, cx, ErrorNote, Input } from '../coding/ui';
import api from './api';
import { base, Code, Dot, LAYERS, Place } from './parts';

const SAYS = {
  call: ['calls', 'text-sky-300'], gives: ['gives back', 'text-good'], raises: ['raises', 'text-bad'], caught: ['catches', 'text-warn'], asks: ['asks outside', 'text-violet-300'],
};
const FATE = {
  returned: ['Lives on', 'It is part of the result, so whoever called keeps it.'], given: ['Lives on', 'It came from the caller, who still has it.'], kept: ['Lives on', 'It is stored in the object.'],
  gone: ['Let go', 'Nobody can reach it after the function ends.'], simple: ['Copied', 'A plain value. There is nothing to clean up.'],
};
const FROM = { here: 'this project', language: 'the language itself', package: 'a package' };

/** One function on one input, step by step. `onTrail` lights the way so far on the map beside it. */
export default function Trace({ id, target, onOpen, onTrail, onMap, narrow, onPick }) {
  const [found, setFound] = useState(null);
  const [error, setError] = useState('');
  const [typed, setTyped] = useState('');
  const [busy, setBusy] = useState(false);
  const [at, setAt] = useState(0);
  const [old, setOld] = useState(false); // the version before the change
  const [playing, setPlaying] = useState(false);
  const code = useRef(null);

  const load = useCallback(async (args = '', number = 0) => {
    setBusy(true);
    setError('');
    setPlaying(false);
    try { setFound(await api.trace(id, { target, arguments: args, case: number })); setAt(0); setOld(false); } catch (e) { setError(e.message); }
    setBusy(false);
  }, [id, target]);
  useEffect(() => { setFound(null); setTyped(''); load(); }, [load]);

  const run = old && found?.before ? found.before : found;
  const steps = run?.steps || [];
  const step = steps[Math.min(at, steps.length - 1)];
  useEffect(() => {
    if (!playing) return undefined;
    if (at >= steps.length - 1) { setPlaying(false); return undefined; }
    const timer = setTimeout(() => setAt(at + 1), 700);
    return () => clearTimeout(timer);
  }, [playing, at, steps.length]);
  useEffect(() => {
    const line = code.current?.querySelector(`[data-line="${step?.line}"]`);
    const pane = line?.closest('pre');
    if (pane) pane.scrollTop = line.offsetTop - pane.clientHeight / 2;
  }, [step]);
  const way = useMemo(() => {
    if (!found) return null;
    const files = [];
    steps.slice(0, at + 1).forEach((s) => { if (files[files.length - 1]?.file !== s.file) files.push({ kind: 'function', name: s.function, file: s.file, line: s.line }); });
    return { title: found.name, steps: files };
  }, [found, steps, at]);
  useEffect(() => { onTrail?.(way); }, [way, onTrail]);
  useEffect(() => () => onTrail?.(null), [onTrail]);

  // What the values were one step earlier in the same function, to mark the new ones.
  const was = useMemo(() => {
    for (let i = Math.min(at, steps.length) - 1; i >= 0; i -= 1) if (steps[i].values && steps[i].level === step?.level) return steps[i].values;
    return {};
  }, [steps, at, step]);
  const values = useMemo(() => {
    for (let i = Math.min(at, steps.length - 1); i >= 0; i -= 1) if (steps[i].values && steps[i].level === step?.level && steps[i].function === step?.function) return steps[i].values;
    return {};
  }, [steps, at, step]);

  if (!found) return error ? <ErrorNote>{error}</ErrorNote> : <p className="text-sm text-faint">Following the code</p>;
  const errors = steps.map((s, i) => [s, i]).filter(([s]) => ['raises', 'caught'].includes(s.kind));
  const shown = found.code[step.file];
  const jump = (i) => { setPlaying(false); setAt(i); };
  return (
    <div className="space-y-6 text-sm">
      <div>
        {!narrow && <h2 className="break-all font-mono text-lg font-semibold">{found.name}</h2>}
        <p className="mt-1 break-words text-soft">With <code className="text-ink">{found.arguments}</code></p>
        <p className={cx('mt-1 break-words', run.ends === 'gives' ? 'text-good' : run.ends === 'raises' ? 'text-bad' : 'text-warn')}>{run.ends === 'gives' ? 'Gives ' : run.ends === 'raises' ? 'Stops with ' : ''}<code>{run.text}</code></p>
        {found.before && (
          <div className="mt-3 flex flex-wrap items-center gap-2">
            {[[true, 'Before the change'], [false, 'After it']].map(([value, label]) => <button key={label} type="button" aria-pressed={old === value} onClick={() => { setOld(value); setPlaying(false); setAt(Math.max(0, Math.min(at, (value ? found.before : found).steps.length - 1))); }} className={cx('rounded-lg border px-3 py-1.5', old === value ? 'border-brand bg-brand/10' : 'border-line text-soft hover:text-ink')}>{label}</button>)}
            {found.parts !== null && <button type="button" className="link" onClick={() => jump(found.parts)}>They part at step {found.parts + 1}</button>}
          </div>)}
      </div>

      <div className="space-y-2">
        {found.cases.length > 1 && (
          <div className="flex flex-wrap gap-2" role="group" aria-label="Inputs">{found.cases.map((c, i) => (
            <button key={i} type="button" aria-pressed={i === found.case} disabled={busy} title={c.arguments} onClick={() => load('', i)} className={cx('max-w-full truncate rounded-lg border px-2.5 py-1 font-mono text-xs', i === found.case ? 'border-brand bg-brand/10' : 'border-line text-soft hover:text-ink')}>{c.arguments}{c.error && <span className="text-bad"> stops</span>}</button>))}</div>)}
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); load(typed); }}>
          <Input aria-label="Your own arguments" value={typed} onChange={(e) => setTyped(e.target.value)} placeholder='Your own input: 3, "text", [1, 2], {"age": 40}' spellCheck={false} className="!py-2 font-mono !text-xs" />
          <Button type="submit" busy={busy} disabled={!typed.trim() || busy}>Follow</Button>
        </form>
        <ErrorNote>{error}</ErrorNote>
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Button icon={playing ? Pause : Play} onClick={() => { if (at >= steps.length - 1) setAt(0); setPlaying(!playing); }}>{playing ? 'Pause' : 'Play'}</Button>
        <Button kind="quiet" aria-label="Step back" onClick={() => jump(Math.max(0, at - 1))}><ArrowLeft size={16} /></Button>
        <input type="range" aria-label="Step" min={0} max={steps.length - 1} value={at} onChange={(e) => jump(Number(e.target.value))} className="min-w-0 flex-1 basis-24 accent-orange-600" />
        <Button kind="quiet" aria-label="Step forward" onClick={() => jump(Math.min(steps.length - 1, at + 1))}><ArrowRight size={16} /></Button>
        <span className="tabular-nums text-faint">{at + 1} of {steps.length}</span>
        {onMap && <Button icon={MapIcon} onClick={() => onMap({ title: found.name, steps: way.steps })}>On the map</Button>}
      </div>

      <div className={cx('grid gap-4', !narrow && 'lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]')}>
        <div ref={code} className="min-w-0">
          <p className="mb-1.5 flex flex-wrap items-center gap-x-2">{found.layers[step.file] && <Dot layer={found.layers[step.file]} size={8} />}<Place file={step.file} line={step.line} onOpen={onOpen} />{found.layers[step.file] && <span className="text-xs text-faint">{LAYERS[found.layers[step.file]]?.title}</span>}</p>
          {old && step.file === found.file ? <p className="mb-1.5 text-xs text-faint">Line numbers are those of the old version.</p> : null}
          {shown && <Code text={shown.text} path={step.file} start={shown.start} focus={old && step.file === found.file ? undefined : step.line} className="max-h-[26rem]" />}
        </div>
        <div className="min-w-0 space-y-4">
          <p aria-live="polite" className="min-h-[2.5rem] break-words rounded-lg bg-sunk px-3 py-2">
            {SAYS[step.kind] ? <><b className={cx('font-medium', SAYS[step.kind][1])}>{step.function} {SAYS[step.kind][0]}</b> <code className="text-xs">{[step.error, step.text].filter(Boolean).join(': ')}</code>{step.kind === 'asks' && <span className="block text-xs text-faint">A library, database or service. Its answer is {step.answer}.</span>}</>
              : step.took !== undefined ? <>The question is <b className={step.took ? 'text-good' : 'text-bad'}>{step.took ? 'true' : 'false'}</b></> : <span className="text-soft">Runs line {step.line} of {step.function}</span>}
          </p>
          <div>
            <h3 className="mb-1.5 font-medium">Values in {step.function}</h3>
            {!Object.keys(values).length && <p className="text-faint">None yet</p>}
            <dl className="divide-y divide-line">{Object.entries(values).map(([name, value]) => { const isNew = was[name] !== value; return (
              <div key={name} className={cx('flex items-baseline justify-between gap-3 py-1.5', isNew && 'text-brand-ink')}><dt className="shrink-0 font-mono text-xs">{name}</dt><dd className="min-w-0 break-all text-right font-mono text-xs">{value}</dd></div>); })}</dl>
          </div>
        </div>
      </div>

      <section>
        <h3 className="mb-2 font-medium">Every step</h3>
        <ol className="max-h-72 overflow-y-auto rounded-lg border border-line py-1 font-mono text-xs">{steps.map((s, i) => (
          <li key={i}><button type="button" aria-current={i === at || undefined} onClick={() => jump(i)} style={{ paddingLeft: 12 + s.level * 16 }} className={cx('flex w-full gap-3 py-1 pr-3 text-left', i === at ? 'bg-brand/20' : 'hover:bg-sunk', !old && i === found.parts && 'border-l-2 border-warn')}>
            <span className="w-28 shrink-0 truncate text-faint">{base(s.file)}:{s.line}</span>
            <span className="min-w-0 truncate">{SAYS[s.kind] ? <><span className={SAYS[s.kind][1]}>{SAYS[s.kind][0]}</span> {[s.error, s.text].filter(Boolean).join(' ')}</> : s.took !== undefined ? <span className="text-soft">{s.kind} is {String(s.took)}</span> : <span className="text-soft">{(found.code[s.file] && !(old && s.file === found.file) && found.code[s.file].text.split('\n')[s.line - found.code[s.file].start]?.trim()) || 'line'}</span>}</span></button></li>))}</ol>
      </section>

      <div className={cx('grid gap-x-8 gap-y-6', !narrow && 'md:grid-cols-2')}>
        <Facts title="Errors on the way" none="None with this input.">{errors.map(([s, i]) => <li key={i}><button type="button" onClick={() => jump(i)} className="text-left hover:text-brand-ink"><b className={cx('font-medium', SAYS[s.kind][1])}>{s.error}</b> {s.text && <code className="text-xs">{s.text} </code>}<span className="text-soft">{s.kind === 'caught' ? `caught by ${s.function}` : `leaves ${s.function}`}</span></button></li>)}
          {found.cases.filter((c, i) => c.error && i !== found.case).map((c) => <li key={c.arguments}><span className="text-soft">With other input:</span> <b className="font-medium text-bad">{c.error}</b> <code className="break-all text-xs">{c.arguments}</code></li>)}</Facts>
        <Facts title="Where its imports come from" none="It uses none.">{found.imports.map((i) => <li key={`${i.module}${i.line}`}><code className="break-all text-xs">{i.names.join(', ')}</code> <span className="text-soft">from {i.files.length ? i.files.map((f) => <Place key={f} file={f} onOpen={onOpen} className="align-bottom" />) : <code className="text-xs">{i.module}</code>}, {i.files.length ? FROM.here : i.what || FROM[i.from]}</span></li>)}</Facts>
        <Facts title="Who calls it" none="Nobody in this project. It may be called from outside.">{found.callers.map((c) => <li key={`${c.file}${c.at}${c.name}`}><code className="break-all text-xs">{c.name}</code> <Place file={c.file} line={c.at} onOpen={onOpen} className="align-bottom" /></li>)}</Facts>
        <Facts title="The way to it" none="No click, request or start of the program was traced to it.">{found.ways.map((w) => (
          <li key={w.title}><p>{w.start === 'request' ? 'Request' : w.start === 'run' ? 'Program' : 'Click'} <b className="font-medium">{w.title}</b></p>
            <p className="mt-1 flex flex-wrap items-center gap-x-1.5 gap-y-1 text-xs text-soft">{w.steps.map((s, i) => <React.Fragment key={i}>{i > 0 && <span aria-hidden>→</span>}<span title={s.detail} className={cx('rounded border px-1.5 py-0.5 font-mono', i === w.at ? 'border-brand text-ink' : 'border-line')}>{s.name}</span></React.Fragment>)}</p>
            {w.steps.filter((s) => /Runs first/.test(s.detail || '')).map((s) => <p key={s.name} className="mt-1 text-xs text-warn">{s.detail.match(/Runs first: [^.]*\./)[0]} That is the layer in between (middleware).</p>)}</li>))}</Facts>
      </div>

      {run.memory.length > 0 && (
        <section>
          <h3 className="font-medium">What stays in memory when it returns</h3>
          <p className="mt-1 max-w-2xl leading-relaxed text-soft">{found.cleans}</p>
          <ul className="mt-3 divide-y divide-line">{run.memory.map((m) => <li key={m.name} className="grid gap-x-4 gap-y-0.5 py-2 sm:grid-cols-[8rem_5rem_minmax(0,1fr)]"><code className="break-all text-xs">{m.name}</code><b className={cx('font-medium', m.fate === 'gone' ? 'text-warn' : m.fate === 'simple' ? 'text-faint' : 'text-good')}>{FATE[m.fate][0]}</b><span className="text-soft">{FATE[m.fate][1]}</span></li>)}</ul>
        </section>)}
      <p className="text-xs text-faint">Computed from the code. Nothing was executed.{run.guessed.length > 0 && ` Assumed, because it cannot be seen from here: ${run.guessed.slice(0, 6).join(', ')}.`}</p>
    </div>
  );
}

function Facts({ title, none, children }) {
  const rows = React.Children.toArray(children);
  return <section className="min-w-0"><h3 className="mb-2 font-medium">{title}</h3>{rows.length ? <ul className="space-y-2">{rows}</ul> : <p className="text-soft">{none}</p>}</section>;
}

/** The page: choose a function, then follow it. */
export function TracePage({ id, data, target, onTarget, onOpen, onMap }) {
  const [text, setText] = useState('');
  const [hits, setHits] = useState([]);
  const good = useMemo(() => {
    const changed = (data.change?.checks?.functions || []).filter((f) => f.status === 'changed').map((f) => ({ file: f.file, name: f.name, note: 'changed' }));
    const steps = data.flows.flatMap((f) => f.steps).filter((s) => s.kind === 'function' && s.sure).map((s) => ({ file: s.file, name: s.name, note: '' }));
    const seen = new Set();
    return [...changed, ...steps].filter((x) => { const key = `${x.file}::${x.name}`; if (seen.has(key)) return false; seen.add(key); return true; }).slice(0, 12);
  }, [data]);
  useEffect(() => {
    if (text.trim().length < 2) { setHits([]); return undefined; }
    const timer = setTimeout(() => api.search(id, text.trim()).then((r) => setHits(r.filter((s) => ['function', 'method'].includes(s.kind)).slice(0, 12))).catch(() => {}), 200);
    return () => clearTimeout(timer);
  }, [id, text]);
  const choose = (x) => { onTarget(`${x.file}::${x.name}`); setText(''); setHits([]); };
  const list = hits.length ? hits : good;
  return (
    <div className="grid grid-cols-1 items-start gap-8 lg:grid-cols-[17rem_minmax(0,1fr)]">
      <section className="panel min-w-0 p-3 lg:sticky lg:top-4" aria-label="Functions">
        <div className="relative"><Search size={14} className="pointer-events-none absolute left-2.5 top-3 text-faint" aria-hidden /><Input aria-label="Find a function" placeholder="Find a function" value={text} onChange={(e) => setText(e.target.value)} className="!py-2 !pl-8" /></div>
        <p className="px-2 pb-1 pt-3 text-xs text-faint">{hits.length ? 'Found' : 'Good ones to start with'}</p>
        <ul className="max-h-56 overflow-y-auto lg:max-h-[calc(100dvh-16rem)]">{list.map((x) => { const key = `${x.file}::${x.name}`; return (
          <li key={key}><button type="button" aria-current={key === target || undefined} onClick={() => choose(x)} className={cx('block w-full rounded-lg px-2.5 py-1.5 text-left', key === target ? 'bg-zinc-800 text-ink' : 'text-soft hover:bg-sunk hover:text-ink')}><span className="block break-all font-mono text-xs">{x.name}</span><span className="block truncate text-xs text-faint">{base(x.file)}{x.note && `, ${x.note}`}</span></button></li>); })}
          {!list.length && <li className="px-2 py-1 text-sm text-faint">Type the name of a function</li>}</ul>
      </section>
      <div className="min-w-0">{target ? <Trace key={target} id={id} target={target} onOpen={onOpen} onMap={onMap} />
        : <div className="panel p-8 text-center"><p className="font-medium">Watch a function work, one line at a time</p><p className="mx-auto mt-1.5 max-w-md text-sm leading-relaxed text-soft">Choose one on the left. You see what goes in, every value on the way, which other files it calls, what goes wrong, and what comes out.</p></div>}</div>
    </div>
  );
}
