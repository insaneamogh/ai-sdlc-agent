import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, ArrowRight, Check, CheckCircle2, ChevronDown, Lightbulb, Loader2, Map as MapIcon, Shuffle, AlertTriangle, XCircle } from 'lucide-react';
import { Button, cx, useToast } from '../coding/ui';
import api, { canThink } from './api';
import Behaviour, { isDifferent } from './Behaviour';
import { base, Dot, Level, Place, Severity } from './parts';
import Words from './Words';

const store = (id) => `walked-${id}`;
const NEWS = { address: 'New web address', gone: 'Web address removed', data: 'New data', package: 'New package' };

/** A change, told one part at a time, in the order in which the parts build on each other. */
export default function Walk({ id, data, record, onOpen, onMap, user, level, onStory, onTrace }) {
  const { change, story, findings } = data;
  const stops = useMemo(() => [{ key: 'idea', title: 'The idea' }, ...(change.checks?.totals.changed ? [{ key: 'differently', title: 'What it does differently' }] : []), ...change.steps.map((s) => ({ key: s.file, title: base(s.file), step: s })), { key: 'before', title: 'Before you accept it' }, ...(change.questions.length || story?.questions.length ? [{ key: 'quiz', title: 'Did it stick?' }] : [])], [change, story]);
  const [at, setAt] = useState(0);
  const [done, setDone] = useState(() => { try { return new Set(JSON.parse(localStorage.getItem(store(id))) || []); } catch { return new Set(); } });
  const top = useRef(null);
  const stop = stops[Math.min(at, stops.length - 1)];
  const go = (i) => { setAt(i); top.current?.scrollIntoView({ block: 'start' }); };
  const next = () => {
    const all = new Set([...done, stop.key]);
    setDone(all);
    localStorage.setItem(store(id), JSON.stringify([...all]));
    if (at < stops.length - 1) go(at + 1);
  };
  const told = story ? Object.fromEntries(story.steps.map((s) => [s.file, s])) : {};
  const fresh = findings.filter((f) => f.new);
  const finished = done.size >= stops.length && stops.every((s) => done.has(s.key));

  return (
    <div ref={top} className="grid scroll-mt-4 grid-cols-1 items-start gap-6 lg:grid-cols-[15.5rem_minmax(0,1fr)] lg:gap-10">
      <nav aria-label="Steps" className="min-w-0 lg:sticky lg:top-6">
        <div className="mb-3 flex items-center gap-3 text-xs text-faint"><span className="h-1 flex-1 overflow-hidden rounded-full bg-zinc-800"><span className="block h-full bg-brand-ink transition-all duration-500" style={{ width: `${(stops.filter((s) => done.has(s.key)).length / stops.length) * 100}%` }} /></span>{at + 1} of {stops.length}</div>
        <ol className="-mx-1 flex gap-1 overflow-x-auto px-1 lg:block lg:max-h-[calc(100dvh-13rem)] lg:space-y-0.5 lg:overflow-y-auto">
          {stops.map((s, i) => (
            <li key={s.key} className="shrink-0"><button type="button" aria-current={i === at ? 'step' : undefined} onClick={() => go(i)} title={s.step?.file} className={cx('flex w-full items-center gap-2.5 rounded-lg px-2.5 py-2 text-left text-sm', i === at ? 'bg-zinc-800 text-ink' : 'text-soft hover:bg-sunk hover:text-ink')}>
              <span className={cx('grid h-4 w-4 shrink-0 place-items-center rounded-full border', done.has(s.key) ? 'border-good bg-good/15 text-good' : 'border-zinc-600')}>{done.has(s.key) && <Check size={11} strokeWidth={3} />}</span>
              <span className="min-w-0 max-w-[11rem] truncate lg:max-w-none">{s.title}</span></button></li>))}
        </ol>
        {change.more.length > 0 && <p className="mt-3 text-xs text-faint">{change.more.length} more files are not told one by one.</p>}
      </nav>

      <article key={stop.key} className="arrive min-w-0 max-w-3xl pb-10">
        {stop.key === 'idea' && <Idea {...{ data, record, story, user, id, level, onStory, onOpen, onMap }} />}
        {stop.key === 'differently' && <Behaviour checks={change.checks} onOpen={onOpen} onTrace={onTrace} />}
        {stop.step && <Part checks={change.checks} step={stop.step} told={told[stop.step.file]} findings={fresh.filter((f) => stop.step.findings.includes(f.id))} onOpen={onOpen} />}
        {stop.key === 'before' && <Before {...{ change, story, fresh, onOpen }} />}
        {stop.key === 'quiz' && <Quiz questions={change.questions} open={story?.questions || []} onOpen={onOpen} />}
        <div className="mt-10 flex items-center justify-between gap-3 border-t border-line pt-5">
          <Button kind="quiet" icon={ArrowLeft} disabled={at === 0} onClick={() => go(at - 1)}>Back</Button>
          {at === stops.length - 1 ? (finished ? <span className="inline-flex items-center gap-2 text-sm text-good"><CheckCircle2 size={17} aria-hidden />You have been through all of it</span> : <Button kind="primary" icon={Check} onClick={next}>Done</Button>)
            : <Button kind="primary" onClick={next}>{at === 0 ? 'Walk me through it' : 'Got it, next'} <ArrowRight size={16} aria-hidden /></Button>}
        </div>
      </article>
    </div>
  );
}

const Label = ({ children }) => <h3 className="mb-2 mt-7 text-sm font-medium text-soft">{children}</h3>;

function Idea({ data, record, story, user, id, level, onStory, onOpen, onMap }) {
  const { change, flows } = data;
  const way = change.flows.length ? flows[change.flows[0]] : null;
  return (
    <>
      <p className="text-sm text-faint">{change.totals.files} {change.totals.files === 1 ? 'file' : 'files'}, <span className="text-good">+{change.totals.added}</span> <span className="text-bad">-{change.totals.removed}</span>{record.made_with && `, made with ${record.made_with}`}</p>
      <h2 className="mt-2 text-2xl font-semibold leading-snug"><Words>{story?.headline || change.summary}</Words></h2>
      <Telling {...{ record, story, user, id, level, onStory }} />
      {change.news.length > 0 && (
        <><Label>New to the project</Label><ul className="space-y-2.5">{change.news.map((n) => <li key={n.kind + n.name} className="flex flex-wrap items-baseline gap-x-3 text-sm"><span className="w-36 shrink-0 text-xs text-faint">{NEWS[n.kind]}</span><span className="min-w-0"><Words>{`\`${n.name}\``}</Words> <span className="text-soft">{n.kind === 'package' ? n.what : ''}</span></span></li>)}</ul></>)}
      {way && (
        <><Label>Where it sits: {way.start === 'request' || way.start === 'run' ? way.title : `someone clicks “${way.title}”`}</Label>
          <ol className="flex flex-wrap items-center gap-x-1.5 gap-y-2">{way.steps.map((s, i) => { const mine = change.steps.some((x) => x.file === s.file && (s.kind === 'table' || s.kind === 'request' || x.parts.some((p) => p.name === s.name))); return <React.Fragment key={i}>{i > 0 && <ArrowRight size={12} className="text-faint" aria-hidden />}<li><button type="button" onClick={() => onOpen(s.file, s.line)} className={cx('rounded-lg border px-2.5 py-1.5 font-mono text-xs', mine ? 'border-brand/60 bg-brand/10 text-ink' : 'border-line text-soft hover:text-ink')}>{s.name}</button></li></React.Fragment>; })}</ol>
          <p className="mt-2 flex flex-wrap items-center gap-x-3 text-xs text-faint">Orange is new or changed. <button type="button" className="link inline-flex items-center gap-1" onClick={() => onMap(way)}><MapIcon size={12} aria-hidden />See it on the map</button></p></>)}
      {change.others.length > 0 && <p className="mt-6 text-xs text-faint">Also changed, but not code to read: {change.others.slice(0, 5).map(base).join(', ')}{change.others.length > 5 && ` and ${change.others.length - 5} more`}</p>}
    </>
  );
}

/** The model's own words, or how to get them. */
export function Telling({ record, story, user, id, level, onStory }) {
  const toast = useToast();
  const connected = canThink(user);
  const again = () => api.story(id, level).then(onStory).catch((e) => toast(e.message, 'error'));
  if (record.telling) return <p className="mt-4 flex items-center gap-2.5 text-soft"><Loader2 size={16} className="animate-spin text-brand-ink" aria-hidden />Your model is writing the explanation. You can start already.</p>;
  if (story) {
    return (
      <><p className="mt-4 whitespace-pre-line text-[17px] leading-relaxed text-zinc-300"><Words>{story.story}</Words></p>
        <p className="mt-3 text-xs text-faint">Told by {story.model}. It can be wrong; the facts in each step come from the code itself.{story.level !== level && <> <button type="button" className="link" onClick={again}>{level === 'new' ? 'Tell it for a beginner' : 'Tell it for an expert'}</button></>}</p></>);
  }
  if (!connected) return <p className="mt-4 text-sm text-soft">What follows is worked out from the code. <a className="link" href="#/settings">Connect a model</a> to have the reasons told in full sentences too.</p>;
  return <p className="mt-4 text-sm text-soft">{record.untold ? `Your model could not explain it: ${record.untold} ` : ''}<button type="button" className="link" onClick={again}>Let my model explain it</button></p>;
}

/** Functions that changed in the same way are told once. */
function grouped(parts) {
  const same = new Map();
  parts.forEach((p) => {
    const key = p.status === 'changed' && p.said.length === 1 ? p.said[0] : p.name + p.status;
    const was = same.get(key);
    if (was) same.set(key, { ...was, name: `${was.name}, ${p.name}`, about: '', users: [] });
    else same.set(key, p);
  });
  return [...same.values()];
}

const STATE = { added: ['New', 'text-good'], changed: ['Changed', 'text-warn'], removed: ['Removed', 'text-bad'] };

function Part({ step, told, findings, checks, onOpen }) {
  const inside = (checks?.functions || []).filter((f) => f.file === step.file && isDifferent(f)).slice(0, 4);
  const outside = step.reaches.filter((r) => !r.changed);
  return (
    <>
      <p className="flex items-center gap-2 text-sm text-faint"><Dot layer={step.layer} /><button type="button" onClick={() => onOpen(step.file)} className="truncate hover:text-ink" title="Show it on the map">{step.file}</button><span className="shrink-0"><span className="text-good">+{step.added}</span> <span className="text-bad">-{step.removed}</span></span></p>
      <h2 className="mt-2 text-xl font-semibold leading-snug">{base(step.file)}</h2>
      <p className="mt-1 text-soft"><Words>{step.purpose}</Words></p>
      {told && <div className="mt-5 space-y-3 text-[17px] leading-relaxed text-zinc-300"><p><Words>{told.what}</Words></p><p><b className="font-medium text-ink">Why: </b><Words>{told.why}</Words></p></div>}
      {(step.parts.length > 0 || step.notes.length > 0) && (
        <><Label>What is different</Label>
          <ul className="space-y-4">
            {step.notes.map((n) => <li key={n}><Words>{n}</Words></li>)}
            {grouped(step.parts).map((p) => { const [word, color] = STATE[p.status]; return (
              <li key={p.name + p.status}><p className="flex flex-wrap items-baseline gap-x-2.5"><span className={cx('text-xs font-medium', color)}>{word}</span><span className="min-w-0 break-words font-mono text-[15px] font-medium">{p.name}</span></p>
                <p className="mt-0.5 leading-relaxed text-soft">{p.about && <><Words>{p.about}</Words> </>}<Words>{p.said.join(' ')}</Words>{p.users.length > 0 && p.status !== 'removed' && <> Used by <Words>{p.users.slice(0, 3).map((u) => `\`${u}\``).join(', ')}</Words>.</>}</p></li>); })}
          </ul></>)}
      {inside.length > 0 && <><Label>What that means for an input</Label><ul className="space-y-2.5 text-sm leading-relaxed">{inside.map((f) => <li key={f.name}><code className="text-ink">{f.name}</code> <Level value={f.level} /><p className="break-words text-soft">{f.given || f.assumed.length ? `With ${[f.given, ...f.assumed.slice(0, 2)].filter(Boolean).join(', ')}: before, it ${f.before}. Now it ${f.after}.` : `Before, it ${f.before}. Now it ${f.after}.`}</p></li>)}</ul></>}
      <Label>The lines</Label>
      <Diff step={step} findings={findings} />
      {step.left_behind.map((b) => <p key={b.file + b.name} className="mt-4 flex gap-2.5 rounded-lg border border-bad/40 bg-bad/10 p-3.5 text-sm"><AlertTriangle size={16} className="mt-0.5 shrink-0 text-bad" aria-hidden /><span><Words>{`\`${b.name}\` is gone, but it is still used here: `}</Words><Place file={b.file} line={b.line} onOpen={onOpen} className="align-bottom" /></span></p>)}
      {told?.instead && <div className="mt-7 flex gap-3 border-l-2 border-zinc-700 pl-4"><div><p className="flex items-center gap-2 text-sm font-medium"><Shuffle size={14} className="text-faint" aria-hidden />Another way to do it</p><p className="mt-1 leading-relaxed text-soft"><Words>{told.instead}</Words></p></div></div>}
      {step.ideas.map((i) => <Lesson key={i.id} idea={i} />)}
      {(step.reaches.length > 0 || step.tests.length > 0) && (
        <><Label>Who notices</Label>
          <ul className="space-y-1.5 text-sm">
            {outside.map((r) => <li key={r.file}><Place file={r.file} onOpen={onOpen} className="align-bottom" /><span className="text-soft"> was not changed, but uses it</span></li>)}
            {step.reaches.filter((r) => r.changed).map((r) => <li key={r.file}><Place file={r.file} onOpen={onOpen} className="align-bottom" /><span className="text-soft"> changed along with it</span></li>)}
            {step.tests.length > 0 && <li className="text-soft">Checked by {step.tests.slice(0, 3).map((t, i) => <React.Fragment key={t}>{i > 0 && ', '}<Place file={t} onOpen={onOpen} className="align-bottom" /></React.Fragment>)}</li>}
          </ul></>)}
    </>
  );
}

function Lesson({ idea }) {
  return (
    <details className="group mt-7 rounded-xl border border-line bg-card">
      <summary className="flex cursor-pointer list-none items-center gap-3 p-4 [&::-webkit-details-marker]:hidden"><Lightbulb size={17} className="shrink-0 text-warn" aria-hidden /><span className="min-w-0 flex-1"><span className="block text-xs text-faint">Used here, worth knowing</span><span className="font-medium">{idea.title}</span></span><ChevronDown size={16} className="text-faint transition-transform group-open:rotate-180" aria-hidden /></summary>
      <div className="space-y-3 px-4 pb-4 pl-12 text-sm leading-relaxed text-soft"><p className="text-ink">{idea.what}</p><p>{idea.why}</p><p>{idea.machine}</p></div>
    </details>
  );
}

const LOOK = { '+': 'bg-emerald-500/10', '-': 'bg-red-500/10', ' ': '' };
const WAVE = { high: 'wave-high', medium: 'wave-medium', low: 'wave-low' };

function Diff({ step, findings }) {
  const [all, setAll] = useState(false);
  const count = step.hunks.reduce((n, h) => n + h.length, 0);
  let left = all ? Infinity : 70;
  const mark = (n) => findings.find((f) => n >= f.line && n <= f.end);
  const told = new Set();
  return (
    <div className="overflow-hidden rounded-xl border border-line bg-sunk">
      <div className="overflow-x-auto py-1.5 font-mono text-xs leading-5">
        <div className="w-max min-w-full">
          {step.hunks.map((hunk, h) => {
            const lines = hunk.slice(0, Math.max(0, left));
            left -= lines.length;
            return lines.length > 0 && (
              <div key={h} className={h ? 'mt-1.5 border-t border-line pt-1.5' : ''}>
                {lines.map(([sign, , n, text], i) => {
                  const f = n !== null && sign === '+' ? mark(n) : null;
                  const say = f && !told.has(f.id) && n === Math.min(f.end, Math.max(f.line, n));
                  if (say) told.add(f.id);
                  const lead = text.match(/^\s*/)[0];
                  return (
                    <React.Fragment key={i}>
                      <div className={cx('flex pr-4', LOOK[sign])}><span className="w-12 shrink-0 select-none pr-3 text-right text-faint">{n ?? ''}</span><span className={cx('w-4 shrink-0 select-none', sign === '+' ? 'text-good' : 'text-bad')}>{sign}</span><span className={cx('whitespace-pre', sign === ' ' && 'text-soft', sign === '-' && 'text-soft line-through decoration-red-400/40')}>{lead}<span className={f ? WAVE[f.severity] : ''}>{text.slice(lead.length) || ' '}</span></span></div>
                      {say && <div className="sticky left-0 my-1 ml-16 mr-4 flex max-w-xl flex-wrap items-baseline gap-x-2 whitespace-normal rounded-lg border border-line bg-card px-3 py-2 font-sans text-[13px] leading-snug"><Severity value={f.severity} /><b className="font-medium">{f.title}.</b><span className="text-soft">{f.why}</span></div>}
                    </React.Fragment>);
                })}
              </div>);
          })}
        </div>
      </div>
      {!all && count > 70 && <button type="button" onClick={() => setAll(true)} className="block w-full border-t border-line py-2 text-center text-sm text-soft hover:text-ink">Show all {count} lines</button>}
      {all && step.cut && <p className="border-t border-line px-4 py-2 text-xs text-faint">Only the first part is shown. The change in this file is longer.</p>}
    </div>
  );
}

function Before({ change, story, fresh, onOpen }) {
  const gone = change.steps.flatMap((s) => s.left_behind);
  const nothing = !fresh.length && !story?.watch.length && !gone.length && !change.untested;
  return (
    <>
      <h2 className="text-2xl font-semibold">Before you accept it</h2>
      <p className="mt-2 text-soft">{nothing ? 'Nothing stood out. That means no known mistake was found, not that there is none.' : 'What is still open, and why it matters.'}</p>
      <ul className="mt-6 space-y-6">
        {gone.map((b) => <li key={b.file + b.name}><p className="flex items-center gap-3 font-medium">Something removed is still used<Severity value="high" /></p><p className="mt-1 text-soft"><Words>{`\`${b.name}\` no longer exists. `}</Words><Place file={b.file} line={b.line} onOpen={onOpen} className="align-bottom" /> would fail.</p></li>)}
        {fresh.map((f) => <li key={f.id}><p className="flex flex-wrap items-center gap-x-3 font-medium">{f.title}<Severity value={f.severity} /><Level value={f.level} /></p><Place file={f.file} line={f.line} onOpen={onOpen} />{f.note && <p className="mt-1.5 break-words leading-relaxed"><Words>{f.note}</Words></p>}<p className="mt-1.5 leading-relaxed text-soft">{f.why}</p><p className="mt-1.5 leading-relaxed"><Words>{f.instead}</Words></p></li>)}
        {change.untested && <li><p className="font-medium">No test covers this change</p><p className="mt-1 text-soft">Nobody would notice if it breaks. Ask for a test that fails without the change and passes with it.</p></li>}
        {story?.watch.map((w) => <li key={w}><p className="leading-relaxed"><Words>{w}</Words></p><p className="text-xs text-faint">from your model</p></li>)}
      </ul>
    </>
  );
}

function Quiz({ questions, open, onOpen }) {
  const [picked, setPicked] = useState({});
  const [shown, setShown] = useState({});
  return (
    <>
      <h2 className="text-2xl font-semibold">Did it stick?</h2>
      <p className="mt-2 text-soft">If you can answer these, you can answer for the change.</p>
      <ol className="mt-7 space-y-9">
        {questions.map((q, i) => {
          const mine = picked[i];
          return (
            <li key={q.question}><p className="text-[17px] font-medium leading-snug"><Words>{q.question}</Words></p>
              <div className="mt-3 space-y-2">{q.options.map((o, k) => { const right = mine !== undefined && k === q.right; const wrong = mine === k && k !== q.right; return (
                <button key={o} type="button" disabled={mine !== undefined} onClick={() => setPicked({ ...picked, [i]: k })} className={cx('flex w-full items-center justify-between gap-3 rounded-lg border px-4 py-3 text-left', right ? 'border-good/60 bg-good/10' : wrong ? 'border-bad/60 bg-bad/10' : 'border-line bg-card enabled:hover:border-zinc-600', mine !== undefined && !right && !wrong && 'opacity-50')}>
                  <span className={cx('min-w-0 break-words', !/\s/.test(o) && 'font-mono text-sm')}>{o}</span>{right && <CheckCircle2 size={17} className="shrink-0 text-good" aria-label="Right" />}{wrong && <XCircle size={17} className="shrink-0 text-bad" aria-label="Wrong" />}</button>); })}</div>
              {mine !== undefined && <p className="arrive mt-3 leading-relaxed text-soft" aria-live="polite"><Words>{q.why}</Words> <Place file={q.file} line={q.line} onOpen={onOpen} className="align-bottom" /></p>}
            </li>);
        })}
        {open.map((q, i) => (
          <li key={q.question}><p className="text-[17px] font-medium leading-snug"><Words>{q.question}</Words></p>
            {shown[i] ? <p className="arrive mt-3 leading-relaxed text-soft"><Words>{q.answer}</Words></p> : <Button className="mt-3" onClick={() => setShown({ ...shown, [i]: true })}>I have an answer, show me yours</Button>}</li>))}
      </ol>
    </>
  );
}
