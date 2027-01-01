import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, ArrowRight, Check, CheckCircle2, Circle, Eye, Lightbulb, Loader2, Pause, Play, RotateCcw, SkipForward, Square } from 'lucide-react';
import { Button, cx, ErrorNote, Segmented, Select } from '../../coding/ui';
import { Panel } from '../../understand/parts';
import { Reading, Jump, Readings, useLevel } from '../common';
import Editor from '../Editor';
import Plot from '../Plot';
import { finish, keep, kept, useDone } from '../progress';
import Stage, { Controls } from '../Stage';
import { loadEngine } from './engine';
import Export from './Export';
import { nextStep, steps } from '../path';
import { CASES, LESSONS } from './lessons';
import { MACHINES } from './machines';
import Manual from './Manual';
import { PLACES } from './models';
import { fetchRobot, Runner } from './runner';
import { draw } from './view';
import { COMMON, ROBOTS } from './words';

export const FREE = {
  rover: '# Your own program.\n# All commands are in the list below.\nwhile time() < 20:\n    d = robot.distance()\n    if d is not None and d < 0.3:\n        robot.stop()\n        robot.turn(100)\n    robot.drive(0.3, 0.3)\n    wait(0.05)\nrobot.stop()\n',
  arm: 'robot.open()\nfor angle in [-40, 40, 0]:\n    robot.move(base=angle)\nrobot.move_to(0.2, 0, 0.15)\nprint(robot.position())\n',
  balancer: LESSONS.find((l) => l.id === 'balance').solution, drone: 'import math\nrobot.take_off(0.6)\nfor i in range(13):\n    a = i / 12 * 2 * math.pi\n    robot.go_to(0.5 - 0.5 * math.cos(a), 0.5 * math.sin(a), 0.6 + i * 0.03)\nrobot.land()\n',
  dog: 'for i in range(4):\n    robot.forward(0.6)\n    robot.turn(90)\nrobot.sit()\n',
};
const fmt = (v, d = 2) => (v === null || v === undefined ? 'none' : (Math.abs(v) < 0.5 * 10 ** -d ? 0 : v).toFixed(d));

/** The numbers worth watching, from the state of the machine. */
function numbers(id, s, expert) {
  if (id === 'rover') return [['Left wheel', fmt(s.left), 'm/s'], ['Right wheel', fmt(s.right), 'm/s'], ['Motor volts', s.volts.map((v) => fmt(v, 1)).join(' / '), 'V'], ['Heading', fmt(s.heading, 0), '°'], ['Position', `${fmt(s.x)}, ${fmt(s.y)}`, 'm'], ...(expert ? [['Torque', s.torque.map((v) => fmt(v * 1000, 0)).join(' / '), 'mNm']] : [])];
  if (id === 'arm') return [['Fingertips', s.tip.map((v) => fmt(v)).join(', '), 'm'], ['Holding', s.holding || 'nothing', '']];
  if (id === 'balancer') return [['Tilt', fmt(s.tilt, 1), '°'], ['Motor push', fmt(s.torque * 1000, 0), 'mNm'], ['From the start', fmt(s.position), 'm'], ['State', s.fell ? 'fallen' : 'up', '']];
  if (id === 'drone') return [['Height', fmt(s.z), 'm'], ['Place', `${fmt(s.x)}, ${fmt(s.y)}`, 'm'], ['Leaning', fmt(s.tilt, 1), '°'], ['Motors', s.motors.map((v) => fmt(v, 0)).join(' '), '%'], ...(expert ? [['Off target', fmt(Math.hypot(s.aim[0] - s.x, s.aim[1] - s.y, s.aim[2] - s.z) * 100, 1), 'cm']] : [])];
  return [['Place', `${fmt(s.x)}, ${fmt(s.y)}`, 'm'], ['Body height', fmt(s.z), 'm'], ['Heading', fmt(s.heading, 0), '°'], ['Feet on the ground', s.feet.length, 'of 4'], ...(expert ? [['Roll, pitch', `${fmt(s.roll, 1)}, ${fmt(s.pitch, 1)}`, '°']] : [])];
}

export default function Robots({ id = 'rover', query = {} }) {
  const lesson = LESSONS.find((l) => l.id === query.lesson);
  const test = CASES.find((c) => c.id === query.case);
  const robot = lesson?.robot || test?.robot || (MACHINES[id] ? id : 'rover');
  return <Lab key={`${robot}:${lesson?.id || test?.id || query.design || ''}`} id={robot} lesson={lesson} test={test} design={query.design ? JSON.parse(kept('lab.design') || 'null') : null} />;
}

export function startProgram(runner, source) {
  runner.source = source;
  runner.start(source);
}

export function programView(runner, code, snap) {
  const edited = runner?.source !== undefined && runner.source !== code;
  const status = edited ? 'edited' : snap?.status || 'ready';
  const active = status === 'running' || status === 'paused';
  return { edited, status, line: active ? snap.line : 0, error: edited ? null : snap?.error };
}

export function result(lesson, runner) {
  if (!runner?.end) return '';
  const { state, seconds, stopped } = runner.end;
  if (runner.error) return runner.error.line ? `Run failed on line ${runner.error.line}.` : 'The program could not run.';
  if (stopped) return `You stopped after ${seconds.toFixed(2)} s.`;
  if (!lesson) return `Program ended after ${seconds.toFixed(2)} s.`;
  if (lesson.id === 'first-drive') {
    if (runner.met.has(1)) return runner.met.has(0) ? 'You turned and stopped on the disc.' : 'You stopped on the disc.';
    const distance = Math.hypot(state.x - 2.05, state.y).toFixed(2);
    return runner.met.has(0) ? `You turned and ended ${distance} m from the disc.` : `You ended ${distance} m from the disc.`;
  }
  if (lesson.robot === 'balancer') {
    const up = state.fell ? runner.machine.fellAt - runner.started : seconds;
    return `You stayed up for ${up.toFixed(2)} s.`;
  }
  return `You met ${runner.met.size} of ${lesson.tasks.length} goals in ${seconds.toFixed(2)} s.`;
}

function Lab({ id, lesson, test, design }) {
  const [ready, setReady] = useState(false);
  const level = useLevel();
  const expert = level === 'experienced';
  const done = useDone();
  const spec = MACHINES[id];
  const words = ROBOTS[id];
  const slot = `lab.code.${lesson?.id || test?.id || id}`;
  const first = lesson?.code || test?.code || FREE[id];
  const [code, setCode] = useState(() => kept(slot) || first);
  const [place, setPlace] = useState(lesson?.place || test?.place || spec.places[0]);
  const [round, setRound] = useState(0);
  const [runner, setRunner] = useState(null);
  const [snap, setSnap] = useState(null);
  const [error, setError] = useState('');
  const [speed, setSpeed] = useState(1);
  const [show, setShow] = useState({ follow: !lesson?.camera, senses: true, trail: true, forces: false, inside: false });
  const [part, setPart] = useState(null);
  const [below, setBelow] = useState('hand');
  const [help, setHelp] = useState('');
  const live = useRef({});
  live.current = { speed, show };
  const queued = useRef(false); // Run was pressed on a used robot: start as soon as the fresh one stands

  useEffect(() => { const t = setTimeout(() => keep(slot, code), 400); return () => clearTimeout(t); }, [slot, code]);

  useEffect(() => {
    let mine = null;
    let gone = false;
    (async () => {
      try {
        const [mj, source] = await Promise.all([loadEngine(), fetchRobot(spec.folder)]);
        if (gone) return;
        mine = new Runner(mj, id, source, { place, fault: test?.fault, model: design || undefined, ...(design ? { wheel: design.wheel, volts: design.volts, topSpeed: design.motor.speed * design.wheel } : {}) });
        mine.tasks = lesson?.tasks || [];
        if (queued.current !== false) { startProgram(mine, queued.current); queued.current = false; }
        setRunner(mine);
        setError('');
      } catch (e) { if (!gone) setError(e.message); }
    })();
    // The stage must let go of the world before it is freed, and it does that when it is taken down.
    return () => { gone = true; if (mine) { mine.gone = true; setTimeout(() => mine.free(), 0); } };
  }, [id, place, round, spec, test, lesson, design]);

  const build = useCallback((stage) => {
    if (!runner) return {};
    const view = draw(stage, runner, { follow: spec.follow, about: words.parts });
    let since = 1;
    return {
      background: true, // on a phone the program is below the picture, and goes on when the picture is out of sight
      tick(dt) {
        if (runner.gone) return;
        runner.advance(dt, live.current.speed);
        view.update(live.current.show);
        stage.light(live.current.part || null);
        since += dt;
        if (since > 0.12) { since = 0; setSnap({ runner, canStop: runner.canStop, state: runner.machine.state(), status: runner.status, line: runner.line, vars: runner.vars, error: runner.error, said: [...runner.said], curves: new Map(runner.curves), met: new Set(runner.met), log: [...runner.machine.log], time: runner.time - (runner.started || 0), force: runner.machine.parts?.map((p) => ({ name: p.name, from: p.from, to: p.to, now: runner.machine.angle(p), goal: runner.machine.goal[p.name], load: runner.world.force(p.joint) })) }); }
      },
    };
  }, [runner, spec, words]);
  live.current.part = part;

  const now = snap?.runner === runner ? snap : null;
  const { edited, status, line, error: programError } = programView(runner, code, now);
  const start = () => { setPart(null); if (runner.status === 'ready') { startProgram(runner, code); } else { queued.current = code; setRound((r) => r + 1); } setBelow('numbers'); };
  const reset = () => { queued.current = false; setRound((r) => r + 1); };
  const met = now?.met || new Set();
  const complete = lesson && met.size === lesson.tasks.length;
  useEffect(() => { if (complete) finish(`robot:${lesson.id}`); }, [complete, lesson]);

  const at = lesson && steps.findIndex((s) => s.id === `robot:${lesson.id}`);
  const next = lesson && nextStep(`robot:${lesson.id}`);
  const seen = useMemo(() => (now ? numbers(id, now.state, expert) : []), [now, id, expert]);
  const warnings = now?.log.length > 0 && <ul className="space-y-1.5 text-sm">{now.log.slice(-3).map((l) => <li key={l.text} className="flex items-start gap-2 text-warn"><AlertTriangle size={15} className="mt-0.5 shrink-0" aria-hidden /><span>{l.text}{l.count > 1 && ` (×${l.count})`}</span></li>)}</ul>;
  // Standing on a target needs 0.2 seconds of rest after the last command.
  const settled = runner?.end && (runner.error || runner.end.stopped || now?.time - runner.end.seconds >= 0.3);
  const outcome = settled ? result(lesson, runner) : '';
  const about = part && words.parts[part];
  const toggle = (key, text) => <button key={key} type="button" aria-pressed={show[key]} onClick={() => setShow((s) => ({ ...s, [key]: !s[key] }))} className={cx('rounded-md px-2 py-1 text-xs', show[key] ? 'bg-zinc-700 text-ink' : 'bg-card/80 text-soft hover:text-ink')}>{text}</button>;

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 max-w-3xl">
          <p className="text-sm text-faint">{lesson ? <a className="link" href="#/lab/learn">Step {at + 1} of {steps.length}</a> : test ? <a className="link" href="#/lab/learn">Find the fault</a> : design ? <a className="link" href="#/lab/design">Your own design</a> : 'Robot simulator'}</p>
          <h1 className="mt-1 text-2xl font-bold tracking-tight">{lesson?.title || test?.title || (design ? 'Your rover' : spec.title)}</h1>
          <p className="mt-2 leading-relaxed text-soft">{lesson ? lesson.idea[level] : test ? `${test.report} Run the test program, change it if you like, and find out what is broken.` : words[level]}</p>
        </div>
        {!lesson && !test && !design && <Segmented label="Robot" value={id} onChange={(v) => { window.location.hash = `/lab/robots/${v}`; }} options={Object.keys(MACHINES).map((value) => ({ value, label: value[0].toUpperCase() + value.slice(1) }))} />}
      </header>

      <div className="grid gap-5 xl:grid-cols-[minmax(0,1.35fr)_minmax(22rem,1fr)]">
        <div className="min-w-0 space-y-4">
          {error && <ErrorNote>{error}</ErrorNote>}
          <Controls ready={ready}>
            {status === 'running' ? <Button kind="primary" icon={Pause} onClick={() => { runner.status = 'paused'; }}>Pause</Button> : status === 'paused' ? <Button kind="primary" icon={Play} onClick={() => { runner.status = 'running'; }}>Go on</Button> : <Button kind="primary" icon={Play} disabled={!runner} onClick={start}>Run</Button>}
            {status === 'paused' && <Button icon={SkipForward} onClick={() => runner.step()}>Next line</Button>}
            {now?.canStop && <Button icon={Square} onClick={() => runner.stop()}>Stop</Button>}
            <Button icon={RotateCcw} disabled={!runner} onClick={reset}>Start over</Button>
            <div className="ml-auto flex items-center gap-2">
              {!lesson && !test && spec.places.length > 1 && <Select aria-label="Place" className="!w-auto !py-1.5" value={place} onChange={(e) => setPlace(e.target.value)}>{spec.places.map((p) => <option key={p} value={p}>{PLACES[p].title}</option>)}</Select>}
              <Select aria-label="Speed" className="!w-auto !py-1.5" value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>{[[0.1, 'Slow motion'], [0.5, 'Half speed'], [1, 'Real time'], [3, '3 x faster']].map(([v, t]) => <option key={v} value={v}>{t}</option>)}</Select>
            </div>
          </Controls>
          <Jump code />
          <div className="relative">
            <Stage onReady={setReady} key={runner ? 'on' : 'off'} build={build} again={runner} onPick={setPart} eye={lesson?.camera?.eye || spec.eye} target={lesson?.camera?.target || spec.target} label={`${spec.title} in 3D`} className="h-[44vh] min-h-[16rem] max-h-[34rem]">
              {!runner && !error && <p className="absolute inset-0 grid place-items-center text-sm text-soft"><span className="inline-flex items-center gap-2"><Loader2 size={16} className="animate-spin" aria-hidden />Loading the robot and its physics</span></p>}
            </Stage>
            <fieldset disabled={!ready} className="absolute left-3 top-3 flex flex-wrap gap-1.5 pr-3">{toggle('follow', 'Follow')}{toggle('trail', 'Trail')}{['rover', 'drone'].includes(id) && toggle('senses', id === 'rover' ? 'Sensor beam' : 'Target')}{toggle('forces', 'Contact forces')}{expert && toggle('inside', 'Physics shapes')}</fieldset>
            {about && (
              <div className="panel arrive absolute inset-x-3 bottom-3 p-3 text-sm sm:left-3 sm:right-auto sm:max-w-sm"><div className="flex items-baseline justify-between gap-3"><h2 className="font-medium">{about[0]}</h2><button type="button" className="text-xs text-faint hover:text-ink" onClick={() => setPart(null)}>Close</button></div><p className="mt-1 leading-relaxed text-soft">{about[1]}</p><p className="mt-1.5"><a className="link text-xs" href={`#/lab/how/${about[2]}`}>See how it works inside</a></p></div>)}
          </div>
          {now && <Readings values={seen.slice(0, 3)} />}
          <Panel>
            <div className="mb-4 flex gap-1 overflow-x-auto border-b border-line text-sm" role="tablist">{[['hand', 'By hand'], ['numbers', 'Numbers'], ['parts', 'Commands'], ['real', 'On a real robot']].map(([k, t]) => <button key={k} type="button" role="tab" aria-selected={below === k} onClick={() => setBelow(k)} className={cx('-mb-px whitespace-nowrap border-b-2 px-3 pb-2.5', below === k ? 'border-brand-ink text-ink' : 'border-transparent text-soft hover:text-ink')}>{t}</button>)}</div>
            {below === 'hand' && ready && runner && (['running', 'paused'].includes(now?.status) ? <p className="text-sm text-soft">The program is driving. Stop it to take over.</p> : <Manual key={runner.serial} runner={runner} onNote={(text) => runner.machine.note(text)} />)}
            {below === 'numbers' && <Numbers seen={seen.slice(3)} now={now} expert={expert} />}
            {below === 'parts' && <dl className="grid gap-x-8 gap-y-2.5 text-sm md:grid-cols-2">{[...words.commands.map(([c, t]) => [c.split('  ').map((x) => `robot.${x}`).join('  '), t]), ...COMMON].map(([c, t]) => <div key={c}><dt className="font-mono text-[13px] text-orange-200">{c}</dt><dd className="text-soft">{t}</dd></div>)}</dl>}
            {below === 'real' && <Export id={id} code={code} />}
          </Panel>
        </div>

        <div className="flex min-w-0 flex-col gap-4">
          {lesson && (
            <Panel title="Your task" aside={done[`robot:${lesson.id}`] && !complete && <span className="text-xs text-good">Done before</span>}>
              <ul className="space-y-2 text-sm">{lesson.tasks.map((t, i) => <li key={t.text} className="flex items-start gap-2.5">{met.has(i) ? <CheckCircle2 size={17} className="mt-0.5 shrink-0 text-good" aria-label="Done" /> : <Circle size={17} className="mt-0.5 shrink-0 text-faint" aria-label="Open" />}<span className={met.has(i) ? 'text-soft' : ''}>{t.text}</span></li>)}</ul>
              <p aria-live="polite" className="text-sm [&:not(:empty)]:mt-3">{outcome}</p>
              {warnings}
              {outcome && !complete && <p className="mt-2 text-sm text-soft">Next: {runner.error ? 'Fix the highlighted line' : lesson.tasks.find((_, i) => !met.has(i)).text}</p>}
              {complete ? <div className="mt-4 flex flex-wrap items-center gap-3 border-t border-line pt-4"><p className="mr-auto inline-flex items-center gap-2 text-sm text-good"><Check size={16} aria-hidden />All done</p>{next && <a className="inline-flex items-center gap-2 rounded-lg bg-brand px-3 py-2 text-sm font-medium text-on-brand hover:opacity-90" href={next.to}>{next.title}<ArrowRight size={15} aria-hidden /></a>}</div>
                : <div className="mt-3 flex flex-wrap gap-1"><Button kind="quiet" icon={Lightbulb} aria-expanded={help === 'hint'} onClick={() => setHelp(help === 'hint' ? '' : 'hint')}>Hint</Button><Button kind="quiet" icon={Eye} aria-expanded={help === 'solution'} onClick={() => setHelp(help === 'solution' ? '' : 'solution')}>Solution</Button></div>}
              {help === 'hint' && !complete && <p className="mt-1 text-sm leading-relaxed text-soft">{lesson.hint}</p>}
              {help === 'solution' && !complete && <div className="mt-1"><p className="text-sm text-soft">One of many ways. Your program is replaced.</p><Button className="mt-2" onClick={() => { setCode(lesson.solution); setHelp(''); }}>Put it into the editor</Button></div>}
            </Panel>)}
          {test && <Diagnosis observed={Boolean(now?.said.length && runner.used.size)} test={test} done={done[`case:${test.id}`]} />}
          <div id="lab-code" tabIndex={-1} className="min-w-0 scroll-mt-16 focus:outline-none">
            <Jump />
            <div className="mb-2 flex items-center justify-between gap-2"><h2 className="text-sm font-medium">Program</h2>{code !== first && <button type="button" className="text-xs text-faint hover:text-ink" onClick={() => setCode(first)}>Back to the first version</button>}</div>
            <Editor value={code} onChange={setCode} line={line} error={programError?.line} className="max-h-72 xl:max-h-[34rem]" />
          </div>
          {edited && <p className="text-sm text-warn">Edited since this run</p>}
          {programError && <div className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-sm"><span className="font-medium">Line {programError.line}: </span>{programError.message}</div>}
          {!lesson && id === 'balancer' && now?.status === 'done' && !runner.now?.fell && <p className="text-sm text-soft">The program has ended, so nothing holds the robot up now.</p>}
          {!lesson && <p className="sr-only" aria-live="polite">{outcome}</p>}
          {!lesson && warnings}
          {now?.said.length > 0 && <div><h2 className="mb-1.5 text-sm font-medium">What it printed</h2><pre className="max-h-44 overflow-auto rounded-lg bg-sunk p-3 font-mono text-xs leading-5" ref={(el) => { if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 80) el.scrollTop = el.scrollHeight; }}>{now.said.map((s) => s.text).join('\n')}</pre></div>}
          {now?.curves.size > 0 && <Plot curves={now.curves} />}
          {status === 'paused' && now?.vars instanceof Map && <Values vars={now.vars} />}
        </div>
      </div>
    </div>
  );
}

const HIDDEN = new Set(['robot', 'print', 'wait', 'time', 'plot']);
function Values({ vars }) {
  const own = [...vars].filter(([k, v]) => !HIDDEN.has(k) && typeof v !== 'function' && (v === null || typeof v !== 'object' || Array.isArray(v)));
  if (!own.length) return null;
  return <div><h2 className="mb-1.5 text-sm font-medium">Values now</h2><dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-1 rounded-lg bg-sunk p-3 font-mono text-xs">{own.slice(-14).map(([k, v]) => <React.Fragment key={k}><dt className="text-sky-300">{k}</dt><dd className="truncate">{Array.isArray(v) ? `(${v.map((x) => (typeof x === 'number' ? Number(x.toPrecision(4)) : String(x))).join(', ')})` : typeof v === 'number' ? Number(v.toPrecision(5)) : String(v)}</dd></React.Fragment>)}</dl></div>;
}

function Numbers({ seen, now, expert }) {
  if (!now) return null;
  return (
    <div className="space-y-5">
      <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3">{seen.map(([label, value, unit]) => <Reading key={label} label={label} value={value} unit={unit} />)}</dl>
      {now.force && (
        <div className="overflow-x-auto"><table className="w-full min-w-[26rem] text-sm"><thead><tr className="text-left text-xs text-faint"><th className="pb-1.5 font-normal">Joint</th><th className="pb-1.5 font-normal">Angle within its limits</th><th className="pb-1.5 text-right font-normal">Now</th><th className="pb-1.5 text-right font-normal">{expert ? 'Torque of 3.5 Nm' : 'Effort'}</th></tr></thead>
          <tbody>{now.force.map((p) => { const share = (v) => `${Math.min(100, Math.max(0, ((v - p.from) / (p.to - p.from)) * 100))}%`; return (
            <tr key={p.name} className="border-t border-line"><td className="py-1.5 pr-3">{p.name}</td><td className="w-1/2 py-1.5"><span className="relative block h-1.5 rounded-full bg-zinc-800"><span className="absolute top-1/2 h-3 w-0.5 -translate-y-1/2 bg-zinc-400" style={{ left: share(p.goal) }} title={`Asked: ${p.goal.toFixed(0)}°`} /><span className="absolute top-1/2 h-2.5 w-2.5 -translate-x-1/2 -translate-y-1/2 rounded-full bg-orange-500" style={{ left: share(p.now) }} /></span></td><td className="py-1.5 pl-3 text-right tabular-nums">{p.now.toFixed(1)}°</td><td className={cx('py-1.5 pl-3 text-right tabular-nums', Math.abs(p.load) > 2.6 ? 'text-bad' : 'text-soft')}>{expert ? `${p.load.toFixed(2)} Nm` : `${Math.round((Math.abs(p.load) / 3.5) * 100)} %`}</td></tr>); })}</tbody></table></div>)}
      <p className="text-xs text-faint">Time in the simulation: {now.time.toFixed(1)} s</p>
    </div>);
}

export function Diagnosis({ test, done, observed }) {
  const level = useLevel();
  const [guess, setGuess] = useState('');
  const right = observed && guess === test.fault.kind;
  const next = nextStep(`case:${test.id}`);
  useEffect(() => { if (right) finish(`case:${test.id}`); }, [right, test]);
  return (
    <Panel title="What is broken?" aside={done && !right && <span className="text-xs text-good">Solved before</span>}>
      {!observed && <p className="mb-2 text-sm text-soft">Run the program and print a reading first.</p>}
      <div className="space-y-1.5">{Object.entries(test.choices).map(([key, text]) => <button key={key} type="button" aria-pressed={guess === key} disabled={!observed || right} onClick={() => setGuess(key)} className={cx('flex w-full items-center gap-2.5 rounded-lg border px-3 py-2 text-left text-sm', guess !== key ? 'border-line hover:bg-sunk' : right ? 'border-emerald-500/50 bg-emerald-500/10' : 'border-bad/40 bg-bad/10')}>{text}</button>)}</div>
      <div aria-live="polite" className="text-sm leading-relaxed">
        {guess && !right && <p className="mt-3 text-soft">The numbers do not fit that. {level === 'new' ? 'Compare what two different sensors say about the same movement.' : 'What would that fault do to the redundant signals: encoder against gyro, command against effort?'}</p>}
        {right && <div className="mt-4 space-y-3 border-t border-line pt-4"><p><span className="font-medium text-good">Right. </span>{test.answer}</p><p className="text-soft"><span className="font-medium text-ink">In the workshop: </span>{test.real}</p>{next && <a className="link inline-block" href={next.to}>Next: {next.title}</a>}</div>}
      </div>
    </Panel>);
}
