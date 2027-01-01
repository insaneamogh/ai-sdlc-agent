import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, FolderUp, Loader2, Pause, Play, RotateCcw, SkipForward } from 'lucide-react';
import lineCode from './line.ino?raw';
import Upload from '../../coding/Upload';
import { Button, cx, ErrorNote, Input, Select } from '../../coding/ui';
import { labProjects } from '../../components/Sidebar';
import api from '../../understand/api';
import { canRun, FEELS, linesIn, partName, Rounds } from '../../understand/Machine';
import { Code, Panel } from '../../understand/parts';
import { Jump, Readings, useLevel } from '../common';
import { where } from '../bench/cpp';
import Editor from '../Editor';
import { keep } from '../progress';
import { loadEngine } from '../robots/engine';
import { PLACES } from '../robots/models';
import { fetchRobot } from '../robots/runner';
import { draw } from '../robots/view';
import Stage, { Controls } from '../Stage';
import { entryLine, placesOf, Session, settle } from './session';


/** Small projects from GitHub that were tried here. They are fetched from their authors when somebody opens one. */
const TRIED = [
  ['Ani579/Obstacle_avoid_bot', 'Obstacle avoider', 'Drives, stops, looks left and right, takes the freer side.'],
  ['JoeVogel/Arduino-LineFollowerRobot', 'Line follower', 'Five floor sensors keep it on a black line.'],
  ['Mazen-Mahmoud-Mohamed/Arduino-Line-Follower-Robot', 'Line follower with a puzzle', 'It loses the line in a bend. Find out why, and mend it.'],
  ['maker101io/Arduino-Obstacle-Avoiding-Robot-Car-4WD', 'Four-wheel drive', 'Motor board, NewPing and a turning head.'],
  ['C4st3ll4n/BluetoothCarArduino', 'Bluetooth car', 'You are the phone: send it letters and it drives.'],
  ['bramor25/Arduino-robotic-arm-servo-control-', 'Robot arm', 'Five servos, two joysticks.'],
];

export default function Run({ id, query = {} }) {
  return id ? <Loaded key={`${id}${query.program || ''}`} id={id} root={query.program || ''} /> : <Bring />;
}

const exampleSource = { type: 'snippet', name: 'line.ino', code: lineCode };

async function openProgram(source) {
  const { id } = await api.start(source);
  keep('lab.projects', JSON.stringify([id, ...labProjects()].slice(0, 50)));
  window.location.hash = `/lab/run/${id}`;
}

function Bring() {
  const level = useLevel();
  const [text, setText] = useState('');
  const [upload, setUpload] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const example = () => start(exampleSource, 'line');
  const start = async (source, name) => {
    setBusy(name);
    setError('');
    try { await openProgram(source); } catch (e) { setError(e.message); setBusy(''); }
  };
  return (
    <div className="space-y-8">
      <header className="max-w-3xl"><h1 className="text-2xl font-bold tracking-tight">Run a real program</h1><p className="mt-2 leading-relaxed text-soft">{level === 'new' ? 'Take an Arduino program that somebody wrote for a real robot, or your own. The lab works out what is connected to which pin and lets it drive a robot in 3D. Nothing can break.' : 'Arduino C++ on simulated pins: motor drivers, HC-SR04, reflectance sensors and servos on a rover or arm with real physics. The program is not changed. What the lab cannot simulate is listed.'}</p></header>
      <Panel title="Bring a program">
        <form onSubmit={(e) => { e.preventDefault(); if (text.trim() && !busy) start({ type: 'auto', text: text.trim() }, 'main'); }} className="space-y-3">
          <textarea aria-label="A link or the code of an Arduino program" className="input min-h-[6.5rem] resize-y font-mono text-[13px]" spellCheck={false} placeholder="github.com/someone/my-robot, or paste the .ino code" value={text} onChange={(e) => setText(e.target.value)} />
          <div className="flex flex-wrap items-center gap-2"><Button type="submit" kind="primary" icon={Play} busy={busy === 'main'} disabled={!text.trim() || !!busy}>Open it</Button><Button kind="quiet" icon={FolderUp} aria-expanded={upload} onClick={() => setUpload(!upload)}>Upload a folder</Button></div>
        </form>
        {upload && <div className="mt-3"><Upload value={null} onChange={(u) => u && start({ type: 'upload', id: u.id, name: u.name }, 'upload')} /></div>}
        <div className="mt-3"><ErrorNote>{error}</ErrorNote>{error && <Button onClick={example}>Open the offline line follower</Button>}</div>
      </Panel>
      <section aria-label="Example programs"><h2 className="text-lg font-semibold">Try a program</h2>
        <ul className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          <li className="flex"><button type="button" disabled={!!busy} onClick={example} className="panel flex w-full flex-col p-4 text-left hover:border-zinc-600 disabled:opacity-60">
            <span className="font-medium">Simple line follower</span>
            <span className="mt-1.5 flex-1 text-sm leading-relaxed text-soft">Follow the black line. Swap motor pins 2 and 3 in the code and watch the left wheel.</span>
            <span className="mt-3 text-xs text-faint">Works without internet</span>
          </button></li>
          {TRIED.map(([repo, title, about]) => (
          <li key={repo} className="flex"><button type="button" disabled={!!busy} onClick={() => start({ type: 'git', url: repo }, repo)} className="panel flex w-full flex-col p-4 text-left hover:border-zinc-600 disabled:opacity-60"><span className="flex items-center gap-2 font-medium">{title}{busy === repo && <Loader2 size={14} className="animate-spin" aria-hidden />}</span><span className="mt-1.5 flex-1 text-sm leading-relaxed text-soft">{about}</span><span className="mt-3 break-all text-xs text-faint">{repo}</span></button></li>))}</ul></section>
    </div>);
}

/** The finished analysis, with the code of the chosen program. */
function Loaded({ id, root }) {
  const [state, setState] = useState({ step: 'Opening' });
  useEffect(() => {
    let gone = false;
    let timer;
    const load = async () => {
      try {
        const record = await api.read(id);
        if (gone) return;
        if (record.status === 'failed') throw new Error(record.error || 'This project could not be read.');
        if (record.status === 'working') { setState({ name: record.name, step: record.step || 'Reading the code' }); timer = setTimeout(load, 600); return; }
        const h = (await api.result(id)).hardware;
        const all = (h?.programs || []).filter(canRun);
        if (!all.length) throw new Error(h ? 'There is no Arduino program with setup() and loop() here. MicroPython and ESP-IDF programs are explained, but cannot run in this lab yet.' : 'There is no program for a board in this project.');
        const p = all.find((x) => x.root === root) || all.find((x) => x.machine?.form === 'rover') || all[0];
        const inos = p.files.filter((f) => /\.(ino|pde)$/.test(f) && f !== p.main);
        const texts = Object.fromEntries(await Promise.all([...new Set([p.main, ...p.files])].slice(0, 41).map(async (f) => [f, (await api.file(id, f)).code || ''])));
        if (gone) return;
        setState({ name: record.name, all, program: { root: p.root, story: p.story, main: p.main, texts, machine: p.machine || { form: 'board', parts: [], moves: [], follows: '' }, chip: p.chip, code: [p.main, ...inos].map((f) => texts[f]).join('\n'), files: Object.fromEntries(Object.entries(texts).filter(([f]) => f !== p.main && !inos.includes(f))) } });
      } catch (e) { if (!gone) setState({ error: e.message }); }
    };
    load();
    return () => { gone = true; clearTimeout(timer); };
  }, [id, root]);
  const example = async () => {
    setState({ step: 'Opening' });
    try { await openProgram(exampleSource); } catch (e) { setState({ error: e.message }); }
  };
  if (state.error) return <div className="mx-auto max-w-xl pt-16"><ErrorNote>{state.error}</ErrorNote><Button onClick={example}>Open the offline line follower</Button><p className="mt-4 flex gap-4 text-sm"><a className="link" href="#/lab/run">Run another program</a><a className="link" href={`#/explain/${id}/hardware`}>See what was found</a></p></div>;
  if (!state.program) return <div className="py-24 text-center"><Loader2 size={26} className="mx-auto animate-spin text-brand-ink" aria-hidden /><p className="mt-3 text-sm text-soft" aria-live="polite">{state.name && <span className="block font-medium text-ink">{state.name}</span>}{state.step}</p></div>;
  return <Drive key={state.program.root} id={id} {...state} />;
}

/** Keeps the lit line in view inside its own box, without moving the page. */
function useKeepInView(what, on = true) {
  const box = useRef(null);
  useEffect(() => {
    const el = on && box.current?.querySelector('[aria-current="true"], [data-lit="true"]');
    if (!el) return;
    const [a, b] = [el.getBoundingClientRect(), box.current.getBoundingClientRect()];
    if (a.top < b.top + 8 || a.bottom > b.bottom - 8) box.current.scrollTop += a.top - b.top - b.height * 0.4;
  }, [what, on]);
  return box;
}

const pct = (v) => `${Math.round(v * 100)} %`;
/** Letters the program waits for, found in its conditions: `if (command == 'F')`. */
const lettersOf = (steps) => [...new Set(steps.flatMap(function walk(s) { return [...(s.options || []).flatMap((o) => [...[...o.when.matchAll(/ is (?:'(.)'|"([^"]{1,12})")/g)].map((m) => m[1] || m[2]), ...o.do.flatMap(walk)]), ...(s.do || []).flatMap(walk)]; }))].slice(0, 14);

export function Notices({ notes, skipped, files }) {
  if (!notes.length && !skipped.length) return null;
  const lines = skipped.map(([text, line]) => {
    const at = where(line, files);
    return (line >= 1e6 ? at.file + ', line ' : 'Line ') + at.line + '. ' + text;
  });
  return (
    <Panel title={skipped.length ? 'Incomplete simulation' : 'What is different here'}>
      {skipped.length > 0 && <p className="mb-2 text-sm text-soft">The lab skipped these libraries or commands.</p>}
      <ul className="space-y-1.5 text-sm">{[...lines, ...notes].map(n => <li key={n} className="flex items-start gap-2 text-warn">
        <AlertTriangle size={14} className="mt-0.5 shrink-0" aria-hidden /><span className="min-w-0 break-words">{n}</span>
      </li>)}</ul>
    </Panel>);
}

export function Source({ program, code, changeCode, jump, back, at, status, stale, error }) {
  const editor = useRef(null);
  const entry = useMemo(() => entryLine(program), [program]);
  const edited = code !== program.code;
  const other = jump?.file && jump.file !== program.main && program.texts[jump.file] != null;
  useEffect(() => {
    if (jump) editor.current?.querySelector('[data-line="' + jump.line + '"]')?.scrollIntoView({ block: 'center' });
  }, [jump]);
  return (
    <div ref={editor} className="flex min-h-0 flex-col">
      <div className="mb-2 flex items-center justify-between gap-2">
        <h2 className="min-w-0 truncate text-sm font-medium">{(other ? jump.file : program.main).split('/').pop()}</h2>
        {jump && <Button onClick={back}>Back to program</Button>}
        {edited && <button type="button" className="shrink-0 text-xs text-faint hover:text-ink" onClick={() => changeCode(program.code)}>Back to the first version</button>}
      </div>
      {other ? <Code text={program.texts[jump.file]} path={jump.file} focus={jump.line} className="max-h-80 xl:max-h-[27rem]" /> :
        <Editor value={code} onChange={changeCode} file="robot.ino" line={jump?.line || at || (status === 'ready' && !stale ? entry : 0)}
          follow={!!jump || status === 'paused' || status === 'ready'} error={!stale && !jump && error} className="max-h-80 xl:max-h-[27rem]" />}
      {stale && status !== 'ready' && <p className="mt-2 text-xs text-soft">Press {status === 'running' ? 'Pause, then Run edited program' : 'Run edited program'} to start the changed program.</p>}
    </div>);
}

function Drive({ id, name, all, program }) {
  const [ready, setReady] = useState(false);
  const level = useLevel();
  const isNew = level === 'new';
  const { machine } = program;
  const places = placesOf(machine);
  const [code, setCode] = useState(program.code);
  const [place, setPlace] = useState(places[0]);
  const [wiring, setWiring] = useState(null);
  const [trying, setTrying] = useState('');
  const [found, setFound] = useState(null);
  const [trial, setTrial] = useState({ code: program.code });
  const [jump, setJump] = useState(null);
  function changeCode(value) {
    setJump(null);
    setCode(value);
    setFound(null);
    if (wiring) { setTrial(null); setTrying(''); }
  }
  const [round, setRound] = useState(0);
  const [session, setSession] = useState(null);
  const [snap, setSnap] = useState(null);
  const [error, setError] = useState('');
  const [speed, setSpeed] = useState(1);
  const [show, setShow] = useState({ follow: true, senses: true, trail: true });
  const [message, setMessage] = useState('');
  const live = useRef({});
  live.current = { speed, show };
  const queued = useRef(false);
  const words = useMemo(() => [...new Set([...lettersOf(program.story), ...[...program.code.matchAll(/==\s*['"](\w{1,12})['"]|case\s+'(\w)'|\.(?:indexOf|equals|equalsIgnoreCase|startsWith)\(\s*['"](\w{1,12})['"]/g)].map((m) => m[1] || m[2] || m[3])])].slice(0, 18), [program]);

  // Only the first search may change the user's wiring.
  useEffect(() => {
    if (!trial) return;
    let gone = false;
    (async () => {
      try {
        const [mj, source] = await Promise.all([loadEngine(), fetchRobot(machine.form === 'arm' ? 'arm' : null)]);
        if (gone) return;
        const best = await settle(mj, { ...program, code: trial.code }, source, { wiring: trial.wiring, gone: () => gone, onTry: (n) => setTrying(`Trying how the wires are connected, way ${n}`) });
        if (!gone) {
          if (!trial.wiring) setWiring(best.wiring);
          if (latest.current === trial.code) setFound({ ...best, code: trial.code });
          setTrying('');
        }
      } catch (e) { if (!gone) { setTrying(''); setError(e.message); } }
    })();
    return () => { gone = true; };
  }, [program, machine, trial]);

  const latest = useRef(code);
  latest.current = code;
  useEffect(() => {
    if (!wiring) return undefined;
    let mine = null;
    let gone = false;
    (async () => {
      try {
        const [mj, source] = await Promise.all([loadEngine(), fetchRobot(machine.form === 'arm' ? 'arm' : null)]);
        if (gone) return;
        mine = new Session(mj, { ...program, code: latest.current }, source, { place, wiring, paused: queued.current === 'paused' });
        if (queued.current === true) mine.start();
        queued.current = false;
        setSession(mine);
      } catch (e) { if (!gone) setError(e.message); }
    })();
    return () => { gone = true; if (mine) { mine.gone = true; setTimeout(() => mine.free(), 0); } };
  }, [program, machine, wiring, place, round]);

  const look = useCallback((s) => {
    const { wires, sketch } = s;
    setSnap({
      s, status: s.status, line: sketch?.line || 0, error: s.error, time: s.time, serial: sketch?.serial || '', screens: (sketch?.screens || []).map((x) => x.rows.join('\n')), notes: [...wires.told],
      motors: s.machine?.duty ? [...s.machine.duty] : wires.motors.map((m) => wires.duty(m)), sonars: wires.sonars.map((x) => x.seen), eyes: wires.strip(), servos: wires.servos.map((x) => wires.pins[x.pin]?.servo),
      pins: Object.fromEntries(Object.entries(wires.pins).map(([k, p]) => [k, { ...p }])), levels: new Map(wires.levels), skipped: sketch ? [...sketch.program.missing, ...sketch.notes] : [],
    });
  }, []);

  const build = useCallback((stage) => {
    if (!session?.world) return {};
    const view = draw(stage, session, { follow: session.id === 'rover' ? 'robot' : undefined });
    let since = 1;
    return { background: true, tick(dt) { if (session.gone) return; session.advance(dt, live.current.speed); view.update(live.current.show); since += dt; if (since > 0.1) { since = 0; look(session); } } };
  }, [session, look]);

  // A program without a robot has no picture, so the clock has to come from here.
  useEffect(() => {
    if (!session || session.world) return undefined;
    let last = performance.now();
    let since = 1;
    let frame;
    const go = (now) => { const dt = Math.min(0.1, (now - last) / 1000); last = now; session.advance(dt, live.current.speed); since += dt; if (since > 0.1) { since = 0; look(session); } frame = requestAnimationFrame(go); };
    frame = requestAnimationFrame(go);
    return () => cancelAnimationFrame(frame);
  }, [session, look]);

  const now = snap?.s === session ? snap : null;
  const status = now?.status || 'ready';
  const start = () => { if (session.status === 'ready' && session.sketch && code === session.ran) session.start(); else { queued.current = true; setRound((r) => r + 1); } };
  const rewire = (change) => {
    queued.current = status === 'paused' ? 'paused' : status === 'running';
    setFound(null); setTrial(null); setTrying('');
    setWiring(w => ({ ...w, ...change }));
  };
  const send = (text) => { if (session?.sketch) session.sketch.input += text; };
  const set = (pin, value) => { session.wires.levels.set(pin, value); session.sketch?.refresh(); look(session); };
  const edited = code !== program.code;
  const stale = session ? code !== session.ran : edited;
  const spot = !stale && session?.sketch && now ? now.line : 0;
  const at = ['running', 'paused'].includes(status) && spot < 1e6 ? spot : 0;
  const stage = machine.form !== 'board';
  const spec = machine.form === 'arm' ? { eye: [0.42, 0.36, 0.5], target: [0, 0.1, 0.13] } : { eye: [-0.62, 0.72, 0.8], target: [0.2, 0.02, 0] };
  const still = now && status === 'running' && now.time > 6 && machine.form === 'rover' && now.motors.every((d) => Math.abs(d) < 0.02);
  const told = useMemo(() => linesIn(program.story), [program]);
  const lit = useRef(0); // while a helper function runs, the step that called it stays lit
  if (!at) lit.current = 0; else if (told.has(at)) lit.current = at;
  const story = useKeepInView(lit.current);
  const others = machine.parts.filter((p) => !['motor', 'sonar', 'eye', 'servo'].includes(p.kind) && !FEELS.has(p.kind));

  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="min-w-0 max-w-3xl"><p className="break-words text-sm text-faint"><a className="link" href="#/lab/run">Run a real program</a>, {name}</p><h1 className="mt-1 text-2xl font-bold tracking-tight">{machine.title || 'A program for a board'}</h1>
          <p className="mt-2 text-soft">{stage ? (isNew ? 'This is the program as its author wrote it. It only sees pins, as on the real board, and does not know that the robot is simulated.' : 'Unmodified source on simulated pins. Statement time is averaged, so tight timing loops run slower than on the chip.') : 'The lab has no body for this one, so you see its pins at work.'}</p></div>
        <div className="flex flex-wrap items-center gap-3 text-sm">{all.length > 1 && <Select aria-label="Program" className="!w-auto max-w-[16rem] !py-1.5" value={program.root} onChange={(e) => { window.location.hash = `/lab/run/${id}?program=${encodeURIComponent(e.target.value)}`; }}>{all.map((p) => <option key={p.root} value={p.root}>{p.root || 'the whole project'}</option>)}</Select>}<a className="link" href={`#/explain/${id}/hardware`}>The whole explanation</a></div>
      </header>
      <ErrorNote>{error}</ErrorNote>
      <div className="grid gap-5 xl:grid-cols-[minmax(0,1.25fr)_minmax(24rem,1fr)]">
        <div className="min-w-0 space-y-4">
          <Controls ready={!stage || ready}>
            {status === 'running' ? <Button kind="primary" icon={Pause} onClick={() => { if (session.status === 'running') session.status = 'paused'; look(session); }}>Pause</Button> : status === 'paused' && !stale ? <Button kind="primary" icon={Play} onClick={() => { setJump(null); session.start(); look(session); }}>Go on</Button> : <Button kind="primary" icon={Play} disabled={!session} onClick={() => { setJump(null); start(); }}>{stale ? 'Run edited program' : 'Run'}</Button>}
            {status === 'paused' && !stale && <Button icon={SkipForward} onClick={() => { setJump(null); session.step(code); look(session); }}>Next line</Button>}
            <Button icon={RotateCcw} disabled={!session} onClick={() => { setJump(null); queued.current = false; setRound((r) => r + 1); }}>Start over</Button>
            <div className="ml-auto flex flex-wrap items-center gap-2">
              {places.length > 1 && <Select aria-label="Place" className="!w-auto !py-1.5" value={place} onChange={(e) => { queued.current = status === 'running'; setPlace(e.target.value); }}>{places.map((p) => <option key={p} value={p}>{PLACES[p].title}</option>)}</Select>}
              <Select aria-label="Speed" className="!w-auto !py-1.5" value={speed} onChange={(e) => setSpeed(Number(e.target.value))}>{[[0.1, 'Slow motion'], [0.5, 'Half speed'], [1, 'Real time'], [3, '3 x faster']].map(([v, t]) => <option key={v} value={v}>{t}</option>)}</Select>
            </div>
          </Controls>
          <Jump code />
          {stage && (
            <div className="relative">
              <Stage onReady={setReady} key={session ? 'on' : 'off'} build={build} again={session} eye={spec.eye} target={spec.target} label="The robot in 3D" className="h-[44vh] min-h-[16rem] max-h-[30rem]">
                {!session && !error && <p className="absolute inset-0 grid place-items-center text-sm text-soft"><span className="inline-flex items-center gap-2"><Loader2 size={16} className="animate-spin" aria-hidden />{trying || 'Loading the robot and its physics'}</span></p>}
              </Stage>
              <fieldset disabled={!ready} className="absolute left-3 top-3 flex flex-wrap gap-1.5">{[['follow', 'Follow'], ['trail', 'Trail'], ['senses', 'Sensor beam']].filter(([k]) => machine.form === 'rover' ? k !== 'senses' || machine.parts.some((p) => p.kind === 'sonar') : k === 'trail').map(([k, t]) => <button key={k} type="button" aria-pressed={show[k]} onClick={() => setShow((s) => ({ ...s, [k]: !s[k] }))} className={cx('rounded-md px-2 py-1 text-xs', show[k] ? 'bg-zinc-700 text-ink' : 'bg-card/80 text-soft hover:text-ink')}>{t}</button>)}</fieldset>
            </div>)}
          {stage && now && <LiveReadings now={now} servos={session.wires.servos} />}
          {machine.listens && words.length > 0 && <div className="flex flex-wrap items-center gap-1.5" role="group" aria-label="Commands found in the code"><span className="mr-1 text-sm text-soft">Send</span>{words.map((w) => <button key={w} type="button" disabled={status !== 'running'} onClick={() => send(w)} className="min-w-[2.25rem] rounded-md border border-line px-2.5 py-1 font-mono text-sm hover:border-zinc-500 hover:bg-sunk disabled:opacity-50">{w}</button>)}</div>}
          {still && <p className="rounded-lg border border-line bg-sunk px-3 py-2 text-sm text-soft">{machine.listens ? 'The motors are off. It waits for a command: send it one.' : machine.parts.some((p) => p.kind === 'button') ? 'The motors are off. It may wait for its button: press it below.' : 'The motors are off. "What it does" on the right shows the condition it waits for.'}</p>}
          <Panel title="On the wires" note={isNew ? 'What the program switches, and what it feels. You can press and turn things here.' : undefined}>
            <dl className="grid gap-x-8 gap-y-4 sm:grid-cols-2">
              {session?.id === 'rover' && session.wires.motors.length > 0 ? ['Left wheels', 'Right wheels'].map((name, i) => <Bar key={name} name={name} value={now?.motors[i] || 0} />) : session?.wires.motors.map((m, i) => <Bar key={m.id} name={partName(m)} value={now?.motors[i] || 0} />)}
              {session?.wires.sonars.map((x, i) => <Row key={x.line + String(x.trig)} name={partName(x)} value={now?.sonars[i] === undefined || x.start < 0 ? 'not asked yet' : now.sonars[i] === null ? 'nothing in reach' : `${Math.round(now.sonars[i] * 100)} cm`}>{!stage && <input type="range" aria-label="Distance" min="0.02" max="2" step="0.01" defaultValue="0.6" onChange={(e) => { x.set = Number(e.target.value); }} className="mt-1 w-full accent-orange-600" />}</Row>)}
              {now?.eyes.length > 0 && <Row name="Floor sensors, left to right" value="">
                <span className="mt-1.5 flex gap-1.5">{now.eyes.map((e, i) => <span key={i} className="min-w-0 flex-1 break-all text-center text-xs">
                  <span className={cx('mb-1 block h-5 rounded border', e.seen > 0.5 ? 'border-orange-500 bg-zinc-950' : 'border-zinc-500 bg-zinc-200')} />
                  {e.name}<br />Pin {e.pin}
                </span>)}</span>
              </Row>}
              {session?.wires.servos.map((x, i) => <Row key={x.name + x.pin} name={x.name} value={now?.servos[i] === undefined ? 'no signal' : `${Math.round(now.servos[i])}°`} />)}
              {others.map((p) => { const pin = session?.wires.number(p.pins.signal); const v = now?.pins[pin]; return p.kind === 'library' ? <Row key={p.file + p.line + p.what} name={p.what} value={/display/i.test(p.what) ? '' : 'not simulated'} /> : <Row key={String(pin)} name={partName(p)} value={<span className="inline-flex items-center gap-2"><span className="h-2.5 w-2.5 rounded-full" style={{ background: v?.value > 0 ? `rgba(251,146,60,${0.35 + 0.65 * v.value})` : '#3f3f46' }} aria-hidden />{v?.value > 0 ? (v.tone ? `${v.tone} Hz` : v.value < 1 ? pct(v.value) : 'on') : 'off'}</span>} />; })}
              {session?.wires.controls.map((c) => <Control key={String(c.pin)} c={c} value={now?.levels.get(c.pin)} onSet={(v) => set(c.pin, v)} />)}
            </dl>
            {session && !machine.parts.length && <p className="text-sm text-soft">No pins with a known job. What it prints appears below.</p>}
            {now?.screens.map((s, i) => <pre key={i} className="mt-4 w-max max-w-full overflow-x-auto rounded-lg border border-emerald-900 bg-emerald-950 px-3 py-2 font-mono text-sm text-emerald-200" aria-label="Text display">{s}</pre>)}
          </Panel>
          <Panel title="Messages" note={machine.listens && isNew ? 'You are the phone or computer it listens to.' : undefined}>
            <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); send(`${message}\n`); setMessage(''); }}><Input aria-label="Send to the program" placeholder="Send to the program" value={message} onChange={(e) => setMessage(e.target.value)} /><Button type="submit" disabled={!session || !message}>Send</Button></form>
            <pre className="mt-3 max-h-40 min-h-[3rem] overflow-auto rounded-lg bg-sunk p-3 font-mono text-xs leading-5" aria-label="What the program prints" ref={(el) => { if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 90) el.scrollTop = el.scrollHeight; }}>{now?.serial || <span className="text-faint">What it prints appears here.</span>}</pre>
          </Panel>
        </div>
        <div id="lab-code" tabIndex={-1} className="flex min-w-0 scroll-mt-16 focus:outline-none flex-col gap-4">
          <Jump />
          <Source program={program} code={code} changeCode={changeCode} jump={jump} back={() => setJump(null)}
            at={at} status={status} stale={stale} error={now?.error?.line} />
          {program.story.length > 0 && <Panel title="What it does" note={edited ? 'These steps describe the original program.' : at ? 'The highlighted step is running.' : undefined}><div ref={story} className="max-h-[21rem] overflow-y-auto pr-1"><Rounds steps={program.story} line={edited ? 0 : lit.current} onOpen={(file, line) => setJump({ file, line })} /></div></Panel>}
          <div aria-live="polite">{!stale && now?.error && <div className="rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-sm">{now.error.message}</div>}</div>
          {now && <Notices notes={now.notes} skipped={now.skipped} files={session.sketch?.program.titles} />}
          {machine.form === 'rover' && wiring && <Loose machine={machine} wiring={wiring} found={found} code={code} testing={trying} test={() => setTrial({ code, wiring })} onChange={rewire} isNew={isNew} />}
        </div>
      </div>
    </div>);
}

const Row = ({ name, value, children }) => <div className="min-w-0"><div className="flex items-baseline justify-between gap-3 text-sm"><dt className="min-w-0 truncate text-soft">{name}</dt><dd className="shrink-0 tabular-nums">{value}</dd></div>{children}</div>;
const Bar = ({ name, value }) => (
  <Row name={name} value={Math.abs(value) < 0.005 ? 'off' : `${value < 0 ? 'back' : 'forward'}, ${pct(Math.abs(value))}`}><span className="relative mt-1.5 block h-1.5 rounded-full bg-zinc-800" aria-hidden><span className="absolute inset-y-0 rounded-full bg-orange-500" style={value < 0 ? { right: '50%', width: `${-value * 50}%` } : { left: '50%', width: `${value * 50}%` }} /><span className="absolute left-1/2 top-1/2 h-3 w-px -translate-y-1/2 bg-zinc-500" /></span></Row>);
export function LiveReadings({ now, servos }) {
  return <Readings values={[
    ['Time', now.time.toFixed(2), 's'],
    ...now.motors.slice(0, 2).map((v, i) => [i ? 'Right motor' : 'Left motor', pct(v)]),
    ...now.servos.slice(0, 3).map((v, i) => [servos[i].name, v == null ? '—' : Math.round(v), '°']),
  ].slice(0, 4)} />;
}

function Control({ c, value, onSet }) {
  if (c.kind === 'button') return <Row name={partName(c)} value={<button type="button" aria-pressed={!!value} onClick={() => onSet(value ? null : 1)} className={cx('rounded-md border px-2.5 py-0.5 text-sm', value ? 'border-orange-500 bg-orange-500/15' : 'border-line hover:bg-sunk')}>{value ? 'Pressed' : 'Press'}</button>} />;
  if (['input', 'motion', 'flame', 'gas', 'water'].includes(c.kind) && !/^A/.test(String(c.pins.signal))) return <Row name={partName(c)} value={<button type="button" aria-pressed={!!value} onClick={() => onSet(value ? 0 : 1)} className={cx('rounded-md border px-2.5 py-0.5 font-mono text-sm', value ? 'border-orange-500 bg-orange-500/15' : 'border-line hover:bg-sunk')}>{value ? 'HIGH' : 'LOW'}</button>} />;
  return <Row name={partName(c)} value={pct(value ?? 0)}><input type="range" aria-label={partName(c)} min="0" max="1" step="0.01" value={value ?? 0} onChange={(e) => onSet(Number(e.target.value))} className="mt-1 w-full accent-orange-600" /></Row>;
}

/** What only the person with the screwdriver knows. */
export function Loose({ machine, wiring, found: result, code, testing, test, onChange, isNew }) {
  const found = result?.code === code && result?.wiring === wiring ? result : null;
  const eyes = machine.parts.filter((p) => p.kind === 'eye');
  const motors = machine.parts.filter((p) => p.kind === 'motor');
  const pick = (text, on, change) => <button key={text} type="button" aria-pressed={on} onClick={change} className={cx('rounded-md border px-2.5 py-1 text-left text-sm', on ? 'border-orange-500 bg-orange-500/15' : 'border-line text-soft hover:bg-sunk')}>{text}</button>;
  return (
    <Panel title="How it is wired" note={isNew ? 'A program does not say which way round a motor is soldered. On a real robot you would swap two wires. Here you press a button.' : 'Facts the source leaves open.'}>
      {!found && ['line', 'edge'].includes(machine.follows) && <div className="mb-3 flex items-center gap-2 text-sm">
        {testing || 'This wiring has not been tested with this program.'}
        <Button disabled={!!testing} onClick={test}>Test this wiring</Button>
      </div>}
      <div aria-live="polite">{found?.tried > 0 && <p className="mb-3 flex items-start gap-2 text-sm text-soft">{found.works ? <CheckCircle2 size={15} className="mt-0.5 shrink-0 text-good" aria-hidden /> : <AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" aria-hidden />}<span>{found.works === undefined ? 'The test ran out of time. We do not know whether this wiring works.' : found.still ? 'It did not move by itself, so nobody knows yet whether it is wired the right way.' : found.works ? (found.tried === 1 ? 'This wiring passed the course test.' : `Tried ${found.tried} ways to connect it. This one does the job.`) : `This wiring did not pass the full test. Check the program and the connections.`}{found.works === false && !found.still && machine.moves.filter((m) => m.odd).slice(0, 2).map((m) => <span key={m.name} className="mt-1 block"><span className="font-mono text-ink">{m.name}()</span>: {m.odd}</span>)}</span></p>}</div>
      <div className="flex flex-wrap gap-1.5">
        {motors.map((m) => pick(`Swap the wires of the ${partName(m).toLowerCase()}${motors.filter((x) => x.side === m.side).length > 1 ? ` ${m.name}` : ''}`, !!wiring.flip[m.id], () => onChange({ flip: { ...wiring.flip, [m.id]: !wiring.flip[m.id] } }))).slice(0, 4)}
        {pick('Swap left and right motor', wiring.cross, () => onChange({ cross: !wiring.cross }))}
        {eyes.length === 2 && machine.follows === 'line' && pick('Both sensors sit on the line', wiring.close, () => onChange({ close: !wiring.close }))}
        {eyes.length > 1 && pick('Turn the sensor strip round', wiring.mirror, () => onChange({ mirror: !wiring.mirror }))}
        {eyes.length > 0 && machine.follows !== 'things' && pick(eyes[0].analog ? 'Sensors read high on black' : 'Sensors say HIGH on black', wiring.dark === 1, () => onChange({ dark: 1 - wiring.dark }))}
        {eyes.length > 0 && machine.follows === 'things' && pick('Sensors say HIGH when something is near', wiring.near === 1, () => onChange({ near: 1 - wiring.near }))}
      </div>
      {motors.some((m) => /^assumed/.test(m.why)) && <p className="mt-3 text-xs text-faint">The code does not name its motors left and right. The first one is taken as the left one.</p>}
    </Panel>);
}

