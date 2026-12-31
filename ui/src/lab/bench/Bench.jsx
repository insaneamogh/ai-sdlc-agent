import React, { useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, Circle, Download, Pause, Play, Plus, RotateCcw, SkipForward, Trash2, X } from 'lucide-react';
import { nextStep } from '../path';
import Stage from '../Stage';
import { Reading, Slider, useLevel } from '../common';
import { Button, CopyButton, Select, cx } from '../../coding/ui';
import { Code, Panel } from '../../understand/parts';
import { boards } from './boards';
import { boardPins, catalog, createCircuit, endpoint, part, terminals } from './circuit';
import { checkTasks, loadProject, projects } from './projects';
import { createSketch } from './sketch';
import { finish } from '../progress';
import { buildBench, wireColor } from './scene';

const key = 'lab.bench';
const units = {
  resistor: p => p.ohms + ' Ω', capacitor: p => +(p.farads * 1e6).toFixed(2) + ' µF',
  supply: p => p.volts + ' V', pot: () => '10 kΩ', ldr: p => p.lux + ' lux',
  led: () => '20 mA max', motor: () => '10 Ω', servo: () => '180°',
};
const name = p => catalog[p.type][0] + (p.id === p.type ? '' : ' · ' + p.id);
const fmt = n => Number(n.toFixed(3)).toLocaleString('en', { maximumFractionDigits: 3 });
const small = 'text-xs leading-5 text-soft';
const hints = {
  led: ['Current enters the anode and leaves the cathode. Put a resistor in the same path.', 'Piecewise model with a 1.9 V knee, 5 Ω slope and a 20 mA peak limit.'],
  resistor: ['More resistance lets less current through.', 'I = V / R. Power dissipated is V² / R.'],
  capacitor: ['This part stores charge. The minus leg goes to the lower voltage.', 'I = C ΔV / Δt. Backward Euler integration omits leakage and ESR.'],
  button: ['Press to join the two legs. Press again to release.', 'Contact resistance is 50 mΩ when closed. Switch bounce is manual.'],
  pot: ['Turn the knob to change the voltage on the middle leg, called the wiper.', 'Linear 10 kΩ track. With no load, the wiper voltage is the supply times the position.'],
  ldr: ['Lux measures light. This part resists current less as light gets brighter.', 'R = 10 kΩ × (10 lux / illuminance)⁰·⁷. This is a sample response curve.'],
  servo: ['The white arm turns to the angle set by the code.', 'Position command only. A 250 Ω load represents idle draw. No torque or stall model.'],
  buzzer: ['A yellow ring shows when the buzzer is on. Enable sound to hear it.', 'A 500 Ω load represents the buzzer. Tone is a 50% duty signal. Sound starts muted.'],
  motor: ['Lock the shaft to see how much current a stuck motor draws.', 'Kₑ = Kₜ = 0.02 in SI units. J = 10⁻⁵ kg m², viscous friction = 2 × 10⁻⁵ N m s/rad.'],
  bridge: ['Two control pins set the direction. Connect the motor across OUT1 and OUT2.', 'Always enabled. Each leg adds 1 Ω. Flyback spikes and driver heating are omitted.'],
  sonar: ['The blue plate represents the obstacle. Its distance on screen is compressed to fit.', 'A trigger of at least 10 µs starts an echo after 200 µs. Pulse width is 2d / 343 m/s. Display distance is compressed.'],
  supply: ['Join the minus leg to board GND so both share a zero point.', 'A voltage source with 0.2 Ω internal resistance.'],
  diode: ['Current flows from anode to cathode.', 'Forward knee at 0.65 V with 1 Ω dynamic resistance. Reverse breakdown is omitted.'],
};

/** `wanted` is a project someone followed a link to. Otherwise the bench is as it was left. */
function initial(wanted) {
  const asked = projects.find(p => p.id === wanted);
  try {
    if (typeof window === 'undefined') return loadProject(projects[0]);
    const c = JSON.parse(localStorage.getItem(key));
    if (asked && c?.id !== asked.id) return loadProject(asked);
    if (c && Array.isArray(c.parts) && Array.isArray(c.burnt) && projects.some(p => p.id === c.id) && boards[c.board] && Array.isArray(c.wires) &&
      c.parts.every(p => catalog[p.type]) && typeof c.code === 'string') return c;
  } catch { /* Storage may be disabled. */ }
  return loadProject(asked || projects[0]);
}

function Editor({ code, change, line, id }) {
  const box = useRef(null);
  const [scroll, setScroll] = useState([0, 0]);
  const width = String(code.split('\n').length).length;
  useEffect(() => {
    const input = box.current;
    if (!line || input === document.activeElement || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
    const y = 8 + (line - 1) * 20;
    if (y < input.scrollTop || y + 20 > input.scrollTop + input.clientHeight) input.scrollTop = Math.max(0, y - 60);
  }, [line]);
  return (
    <div className="panel flex min-w-0 flex-col overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-1 px-4 py-2">
        <h2 className="font-mono text-sm">{id}.ino</h2>
        <div className="flex items-center">
          <CopyButton text={code} />
          <a download={id + '.ino'} href={'data:text/plain;charset=utf-8,' + encodeURIComponent(code)}
            className="inline-flex items-center gap-2 rounded-lg px-2 py-2 text-sm text-soft hover:bg-sunk hover:text-ink">
            <Download size={15} aria-hidden />Save .ino
          </a>
        </div>
      </div>
      <div className="relative min-h-[19rem] flex-1 overflow-hidden bg-sunk focus-within:ring-1 focus-within:ring-inset focus-within:ring-brand-ink">
        <div aria-hidden className="pointer-events-none absolute left-0 top-0 min-w-full" style={{ transform: 'translate(' + -scroll[0] + 'px,' + -scroll[1] + 'px)' }}>
          <Code text={code} focus={line} className="!overflow-visible !rounded-none" />
        </div>
        <textarea ref={box} aria-label="Arduino sketch" autoCapitalize="off" autoCorrect="off" spellCheck={false} wrap="off" value={code}
          className="absolute inset-0 h-full w-full resize-none bg-transparent py-2 pr-4 font-mono text-xs leading-5 text-transparent caret-white selection:bg-sky-400/30 focus-visible:outline-none"
          style={{ paddingLeft: 'max(calc(' + width + 'ch + 33px), calc(' + (width + 3) + 'ch + 12px))' }}
          onScroll={e => setScroll([e.target.scrollLeft, e.target.scrollTop])} onChange={e => change(e.target.value)} />
      </div>
      <div className="flex justify-between gap-2 px-4 py-2 text-xs text-faint"><span>Editing resets the sketch.</span><span>{line ? 'Line ' + line : 'Ready'}</span></div>
    </div>
  );
}

function Buzzer({ hz }) {
  const audio = useRef(null);
  const [enabled, setEnabled] = useState(false);
  useEffect(() => () => { audio.current?.context.close(); }, []);
  useEffect(() => {
    if (!audio.current) return;
    const { context, wave, gain } = audio.current;
    wave.frequency.value = Math.min(hz || 0, context.sampleRate / 2);
    gain.gain.setTargetAtTime(enabled && hz ? .025 : 0, context.currentTime, .005);
  }, [enabled, hz]);
  function toggle() {
    if (!audio.current) {
      const context = new AudioContext(), wave = context.createOscillator(), gain = context.createGain();
      gain.gain.value = 0;
      wave.type = 'square';
      wave.connect(gain).connect(context.destination);
      wave.start();
      audio.current = { context, wave, gain };
    }
    audio.current.context.resume();
    setEnabled(!enabled);
  }
  return <Button aria-pressed={enabled} disabled={typeof AudioContext === 'undefined'} onClick={toggle}>{enabled ? 'Mute buzzer' : 'Enable sound'}</Button>;
}

function Inspector({ config, circuit, select, update, remove, replace, deep, pick, from }) {
  const p = config.parts.find(x => x.id === config.focus);
  if (!p) return <p className="p-4 text-sm text-soft">Add a part below to inspect it.</p>;
  const r = circuit.readings[p.id];
  const set = changes => update(p.id, changes);
  const extra = {
    motor: ['Shaft speed', r.speed * 30 / Math.PI, 'rpm'], servo: ['Angle', r.angle, '°'],
    buzzer: ['Tone', r.hz, 'Hz'], pot: ['Wiper', (circuit.voltage[p.id + '.wiper'] || 0) - circuit.voltage[p.id + '.GND'], 'V'],
    resistor: ['Power', r.power * 1000, 'mW'], sonar: ['Echo', r.width || 0, 'µs'],
  }[p.type];
  return (
    <div className="space-y-3 p-4">
      <div className="flex flex-wrap items-center gap-2">
        <Select aria-label="Inspect part" className="min-w-0 flex-1" value={p.id} onChange={e => select(e.target.value)}>
          {config.parts.map(x => <option key={x.id} value={x.id}>{name(x)} {units[x.type]?.(x)}</option>)}
        </Select>
        <Button icon={Trash2} kind="quiet" aria-label={'Remove ' + name(p)} onClick={() => remove(p.id)} />
        {r.dead && <Button onClick={() => replace(p.id)}>Replace LED</Button>}
        {p.type === 'button' && <Button aria-pressed={p.pressed} kind={p.pressed ? 'primary' : 'plain'} onClick={() => set({ pressed: !p.pressed })}>{p.pressed ? 'Release' : 'Press button'}</Button>}
        {p.type === 'motor' && <Button aria-pressed={p.locked} onClick={() => set({ locked: !p.locked })}>{p.locked ? 'Free shaft' : 'Lock shaft'}</Button>}
      </div>
      <dl className="grid grid-cols-3 gap-2">
        <Reading label="Voltage" value={fmt(r.voltage)} unit="V" />
        <Reading label="Current" value={fmt(1000 * r.current)} unit="mA" />
        {extra && <Reading label={extra[0]} value={fmt(extra[1])} unit={extra[2]} />}
      </dl>
      {p.type === 'pot' && <Slider label="Knob position" unit="%" value={Math.round(p.position * 100)} min={0} max={100} onChange={v => set({ position: v / 100 })} />}
      {p.type === 'ldr' && <Slider label="Light level" unit="lux" value={p.lux} min={1} max={500} onChange={lux => set({ lux })} />}
      {p.type === 'sonar' && <Slider label="Obstacle distance" unit="cm" value={Math.round(p.distance * 100)} min={2} max={400} onChange={v => set({ distance: v / 100 })} />}
      {p.type === 'supply' && <Slider label="Supply voltage" unit="V" value={p.volts} min={1} max={12} step={.1} onChange={volts => set({ volts })} />}
      {p.type === 'capacitor' && <Slider label="Capacitance" unit="µF" value={Math.round(p.farads * 1e6)} min={1} max={1000} onChange={v => set({ farads: v / 1e6 })} />}
      {p.type === 'resistor' && <label className="flex items-center gap-3 text-sm text-soft">Resistance
        <Select value={p.ohms} onChange={e => set({ ohms: +e.target.value })}>
          {[10, 47, 100, 150, 220, 330, 470, 680, 1000, 2200, 4700, 10000, 47000, 100000, 1000000].map(n => <option key={n} value={n}>{n.toLocaleString('en')} Ω</option>)}
        </Select></label>}
      <div className="flex flex-wrap items-center gap-1.5">
        {terminals(p.type).map(pin => {
          const k = p.id + '.' + pin;
          return <button key={pin} aria-pressed={from === k} aria-label={'Choose pin ' + endpoint(circuit.model, k)}
            className={cx('rounded-md border px-2 py-1.5 text-xs', from === k ? 'border-brand-ink' : 'border-line hover:bg-sunk')}
            onClick={() => pick(k)}>{pin} <span className="ml-1 tabular-nums text-soft">{fmt(circuit.voltage[k])} V</span></button>;
        })}
      </div>
      <p className={small}>{hints[p.type][+deep]}</p>
    </div>
  );
}

function Wiring({ config, circuit, add, from, to, setFrom, setTo, wire, highlight, connect, cut }) {
  const [type, setType] = useState('resistor');
  const board = boards[config.board];
  const pins = [...boardPins(board).map(n => 'board.' + n), ...config.parts.flatMap(p => terminals(p.type).map(t => p.id + '.' + t))];
  const chooser = (label, value, set) => (
    <Select aria-label={label} value={value} onChange={e => set(e.target.value)} className="min-w-0">
      <option value="">{label}</option>
      {pins.map(k => <option key={k} value={k}>{endpoint(board, k)}</option>)}
    </Select>
  );
  return (
    <Panel title="Parts and wiring" className="space-y-3">
      <div className="flex gap-2">
        <Select aria-label="Parts tray" value={type} onChange={e => setType(e.target.value)} className="min-w-0 flex-1">
          {Object.entries(catalog).map(([k, [text]]) => <option key={k} value={k}>{text}</option>)}
        </Select>
        <Button icon={Plus} onClick={() => add(type)}>Add part</Button>
      </div>
      <p className={small}>Choose two pins here or tap their ends in the scene. Only the listed wires make connections. A wire can share a pin.</p>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {chooser('From pin', from, setFrom)}{chooser('To pin', to, setTo)}
      </div>
      <div className="flex flex-wrap gap-2">
        <Button icon={Plus} disabled={!from || !to || from === to || circuit.connected(from, to)} onClick={() => connect(from, to)}>Add wire</Button>
        {(from || to) && <Button kind="quiet" onClick={() => { setFrom(''); setTo(''); }}>Clear pins</Button>}
        {from && to && circuit.connected(from, to) && <span className={small}>Already connected.</span>}
      </div>
      <div className="max-h-64 overflow-auto">
        <table className="w-full table-fixed text-left text-xs">
          <thead className="text-faint"><tr><th className="w-4" /><th className="font-normal">From</th><th className="font-normal">To</th><th className="w-16 text-right font-normal">mA</th><th className="w-9" /></tr></thead>
          <tbody>{config.wires.map(([a, b], i) => (
            <tr key={i} className={cx('border-b border-line', i === wire && 'bg-sunk')}>
              <td><span className="block h-2 w-2 rounded-full" style={{ background: wireColor([a, b], i) }} /></td>
              <td className="break-words pr-1"><button className="text-left hover:underline" onClick={() => highlight(i === wire ? null : i)}>{endpoint(board, a)}</button></td>
              <td className="break-words">{endpoint(board, b)}</td>
              <td className="break-all text-right tabular-nums">{fmt(circuit.flows[i] * 1000)}</td>
              <td><Button className="!px-2" icon={X} kind="quiet" aria-label={'Remove wire ' + endpoint(board, a) + ' to ' + endpoint(board, b)} onClick={() => cut(i)} /></td>
            </tr>
          ))}</tbody>
        </table>
      </div>
      <p className={small}>A minus sign means current flows toward the first pin.</p>
      <details className="text-sm">
        <summary className="cursor-pointer">Parts list · {config.parts.length + 1}</summary>
        <table className="mt-2 w-full text-left text-xs leading-6">
          <tbody><tr><td>board</td><td>{board.name}</td><td>{board.volts} V</td></tr>
            {config.parts.map(p => <tr key={p.id}><td>{p.id}</td><td>{catalog[p.type][0]}</td><td>{units[p.type]?.(p)}</td></tr>)}
          </tbody>
        </table>
      </details>
    </Panel>
  );
}

function Monitor({ runtime, refresh }) {
  const [message, setMessage] = useState('');
  const serial = useRef(null);
  const values = runtime?.plot || [], low = Math.min(...values), high = Math.max(...values);
  useEffect(() => { serial.current.scrollTop = serial.current.scrollHeight; }, [runtime?.serial]);
  return (
    <Panel title="Serial monitor" aside={runtime?.baud ? <span className={small}>{runtime.baud} baud</span> : null}>
      <pre ref={serial} className="h-28 overflow-auto whitespace-pre-wrap break-all rounded-lg bg-sunk p-3 font-mono text-xs leading-5">{runtime?.serial || <span className="text-faint">Serial.println() writes here.</span>}</pre>
      <form className="mt-2 flex gap-2" onSubmit={e => {
        e.preventDefault();
        if (runtime) { runtime.input += message + '\n'; setMessage(''); refresh(); }
      }}>
        <input className="input min-w-0 flex-1" aria-label="Serial input" placeholder="Send a line" value={message} onChange={e => setMessage(e.target.value)} />
        <Button type="submit" disabled={!runtime}>Send</Button>
        <Button kind="quiet" disabled={!runtime} onClick={() => { runtime.serial = ''; runtime.plot = []; refresh(); }}>Clear</Button>
      </form>
      <h3 className="mb-2 mt-5 text-sm font-medium">Serial plotter</h3>
      <div className="relative h-32 overflow-hidden rounded-lg bg-sunk">
        <svg viewBox="0 0 300 120" preserveAspectRatio="none" className="h-full w-full" role="img" aria-label="Last 120 numeric serial lines">
          {[15, 45, 75, 105].map(y => <path key={y} d={'M0 ' + y + 'h300'} className="stroke-zinc-700" />)}
          <polyline fill="none" strokeWidth="2" vectorEffect="non-scaling-stroke" className="stroke-brand-ink"
            points={values.map((v, i) => [40 + 250 * i / Math.max(1, values.length - 1), high === low ? 60 : 105 - 90 * (v - low) / (high - low)].join(',')).join(' ')} />
        </svg>
        {values.length ? <div className="absolute inset-y-2 left-2 flex flex-col justify-between text-[11px] tabular-nums text-soft"><span>{fmt(high)}</span><span>{fmt(low)}</span></div>
          : <span className="absolute inset-0 grid place-items-center p-4 text-center text-xs text-soft">Print one number per line to plot it.</span>}
      </div>
    </Panel>
  );
}

export default function Bench({ start: wanted }) {
  const level = useLevel(), deep = level === 'experienced';
  const [config, setConfig] = useState(() => initial(wanted));
  const [idle, setIdle] = useState(() => createCircuit(config));
  const [runtime, setRuntime] = useState(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [speed, setSpeed] = useState(1);
  const [from, setFrom] = useState(''), [to, setTo] = useState('');
  const [view, setView] = useState('All');
  const [wire, highlight] = useState(null);
  const [done, setDone] = useState([]);
  const [, redraw] = useState(0);
  const [saved, setSaved] = useState(true);
  const project = projects.find(p => p.id === config.id), board = boards[config.board];
  const circuit = runtime?.circuit || idle;
  const live = useRef();
  live.current = { config, circuit, from, wire, running, view };
  const refresh = () => redraw(n => n + 1);
  const dead = c => c.parts.filter(p => c.memory[p.id].dead).map(p => p.id);
  const sceneKey = JSON.stringify([config.board, config.parts.map(p => [p.id, p.ohms]), config.wires]);

  useEffect(() => {
    try { localStorage.setItem(key, JSON.stringify(config)); setSaved(true); }
    catch { setSaved(false); }
  }, [config]);
  useEffect(() => {
    const burnt = dead(circuit);
    if (burnt.join() !== config.burnt.join()) setConfig(c => ({ ...c, burnt }));
  });
  function reset(next = config) {
    const c = createCircuit(next);
    setRunning(false); setError(''); setRuntime(null); setIdle(c);
    setConfig({ ...next, burnt: dead(c) }); setDone([]);
    setFrom(''); setTo(''); highlight(null);
    if (next.id !== config.id) setView('All');
  }
  function start(single) {
    try {
      const s = runtime || createSketch(config);
      setRuntime(s);
      if (single) {
        s.step();
        setDone(old => checkTasks(project, s, old));
        refresh();
      } else setRunning(true);
    } catch (e) { setError(e.message); setRunning(false); }
  }
  useEffect(() => {
    if (!running || !runtime) return;
    let last = performance.now(), frame;
    function tick(now) {
      if (now - last >= 30) {
        try {
          runtime.advance(Math.round(Math.min(100, now - last) * speed * 1000), 4000, performance.now() + 12);
          setDone(old => checkTasks(project, runtime, old));
          last = now;
        } catch (e) { setError(e.message); setRunning(false); return; }
      }
      frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [running, runtime, speed, project]);

  const next = nextStep(`bench:${project.id}`);
  const complete = project.tasks.every((_, i) => done[i]);
  useEffect(() => { if (complete) finish('bench:' + project.id); }, [complete, project]);

  const select = focus => setConfig(c => ({ ...c, focus }));
  function update(id, changes) {
    const parts = config.parts.map(p => p.id === id ? { ...p, ...changes } : p);
    const i = parts.findIndex(p => p.id === id);
    circuit.parts[i] = parts[i];
    if (runtime) runtime.refresh(); else circuit.step();
    setConfig({ ...config, parts, burnt: dead(circuit) });
  }
  function add(type) {
    let n = 1, id = type;
    while (config.parts.some(p => p.id === id)) id = type + ++n;
    reset({ ...config, focus: id, parts: [...config.parts, part(type, id)] });
  }
  function remove(id) {
    const parts = config.parts.filter(p => p.id !== id);
    reset({ ...config, parts, focus: parts[0]?.id, wires: config.wires.filter(w => !w.some(k => k.startsWith(id + '.'))) });
  }
  function connect(a, b) {
    if (circuit.connected(a, b)) { setTo(b); return; }
    reset({ ...config, wires: [...config.wires, [a, b]] });
  }
  function pick(k) {
    if (k.startsWith('wire:')) { highlight(+k.slice(5)); setFrom(''); return; }
    if (k.includes('.')) {
      highlight(null);
      if (from === k) setFrom('');
      else if (from) connect(from, k);
      else setFrom(k);
    } else {
      const p = config.parts.find(x => x.id === k);
      if (p?.type === 'button') update(k, { pressed: !p.pressed });
      select(k);
    }
  }
  function changeBoard(value) {
    const valid = boardPins(boards[value]);
    reset({ ...config, board: value, wires: config.wires.filter(w => w.every(k => !k.startsWith('board.') || valid.includes(k.slice(6)))) });
  }
  const issues = [error, ...circuit.faults].filter(Boolean);
  return (
    <div className="min-w-0 space-y-4">
      <div className="panel space-y-3 p-4">
        <div className="flex flex-wrap items-center gap-2">
          <Select className="min-w-0 flex-[2_1_14rem]" aria-label="Bench project" value={project.id} onChange={e => reset(loadProject(projects.find(p => p.id === e.target.value)))}>
            {projects.map((p, i) => <option key={p.id} value={p.id}>{String(i + 1).padStart(2, '0')} · {p.title}</option>)}
          </Select>
          <Select className="min-w-0 flex-[1_1_12rem]" aria-label="Microcontroller board" value={config.board} onChange={e => changeBoard(e.target.value)}>
            {Object.entries(boards).map(([k, b]) => <option key={k} value={k}>{b.name} · {b.volts} V</option>)}
          </Select>
          <Button kind="quiet" onClick={() => reset(loadProject(project))}>Restore project</Button>
        </div>
        <p className="text-sm leading-relaxed text-soft">{project.goal[level]}</p>
        <ul className="flex flex-wrap gap-x-5 gap-y-1.5 text-sm">
          {project.tasks.map((task, i) => {
            const Icon = done[i] ? CheckCircle2 : Circle;
            return <li className="flex items-start gap-2" key={i}><Icon size={15} className={cx('mt-0.5 shrink-0', done[i] ? 'text-good' : 'text-faint')} aria-label={done[i] ? 'Done' : 'To do'} />{task.text}</li>;
          })}
        </ul>
        {complete && next && <a className="link" href={next.to}>Next · {next.title}</a>}
        {!saved && <p className="text-xs text-warn">Browser storage is unavailable. Save your sketch before leaving.</p>}
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <Button kind="primary" icon={running ? Pause : Play} disabled={!!error} onClick={() => running ? setRunning(false) : start(false)}>{running ? 'Pause' : 'Run'}</Button>
        <Button icon={SkipForward} disabled={running || !!error} onClick={() => start(true)}>Step</Button>
        <Button icon={RotateCcw} onClick={() => reset()}>Reset</Button>
        <Select className="!w-auto !py-2" aria-label="Simulation speed" value={speed} onChange={e => setSpeed(+e.target.value)}>
          {[.1, .5, 1, 2, 5].map(n => <option key={n} value={n}>{n}×</option>)}
        </Select>
        {config.parts.some(p => p.type === 'buzzer') && <Buzzer hz={running ? Math.max(...Object.values(circuit.readings).map(r => r.hz || 0)) : 0} />}
        <span className="ml-auto font-mono text-xs tabular-nums text-soft">{running ? 'Running' : runtime ? 'Paused' : 'Ready'} · {((runtime?.us || 0) / 1e6).toFixed(3)} s</span>
      </div>
      {issues.length > 0 && <ul role="alert" className="space-y-1.5 rounded-xl border border-warn/30 bg-warn/5 p-3 text-sm">
        {issues.map(issue => <li key={issue} className="flex gap-2"><AlertTriangle size={15} className="mt-0.5 shrink-0 text-warn" aria-hidden />{issue}</li>)}
      </ul>}
      <div className="grid min-w-0 grid-cols-1 gap-4 lg:grid-cols-[minmax(0,1.35fr)_minmax(0,1fr)]">
        <section className="panel min-w-0 overflow-hidden">
          <Stage build={stage => buildBench(stage, live)} again={sceneKey} label="Electronics bench with selectable parts and jumper connections" eye={[1.15, 8.6, 6.8]} target={[0, .55, 0]} onPick={pick}
            className="h-[clamp(16rem,32vw,31rem)] !rounded-none !border-0">
            <div role="group" aria-label="Camera view" className="absolute left-2 top-2 flex rounded-lg border border-line bg-card/90 p-0.5">
              {['All', 'Board', 'Parts'].map(v => <button key={v} aria-pressed={v === view} onClick={() => setView(v)}
                className={cx('rounded-md px-2.5 py-1.5 text-xs', v === view ? 'bg-zinc-700 text-ink' : 'text-soft hover:text-ink')}>{v}</button>)}
            </div>
            <div className="pointer-events-none absolute inset-x-2 bottom-2 flex flex-wrap items-center justify-between gap-1 text-[11px]">
              <span className="rounded-md bg-card/90 px-2 py-1 text-soft">{from ? 'From ' + endpoint(board, from) + ' · Choose another pin' : 'Drag to orbit · Pinch or scroll to zoom'}</span>
              {(from || wire != null) && <button className="pointer-events-auto rounded-md bg-card px-2 py-1" onClick={() => { setFrom(''); highlight(null); }}>Clear selection</button>}
            </div>
          </Stage>
          <Inspector config={config} circuit={circuit} select={select} update={update} deep={deep} remove={remove} pick={pick} from={from}
            replace={id => reset({ ...config, burnt: config.burnt.filter(x => x !== id) })} />
        </section>
        <Editor key={config.id} id={config.id} code={config.code} line={Number(error.match(/^Line (\d+)/)?.[1]) || runtime?.line} change={code => reset({ ...config, code })} />
        <Wiring {...{ config, circuit, add, from, to, setFrom, setTo, wire, highlight, connect }}
          cut={i => reset({ ...config, wires: config.wires.filter((_, j) => i !== j) })} />
        <Monitor runtime={runtime} refresh={refresh} />
      </div>
      <details className="panel space-y-3 p-4 text-sm leading-relaxed text-soft">
        <summary className="cursor-pointer font-medium text-ink">Board limits and simulation notes</summary>
        {deep ? <>
          <p>{board.chip} · {board.bits}-bit int · {board.adc}-bit ADC, 0 to {2 ** board.adc - 1} counts. Inputs use half the supply as a digital threshold.
            {board.pwm ? ' PWM on D3, D5, D6, D9, D10 and D11. External interrupts on D2 and D3. Design for 20 mA per pin. Absolute maximum is 40 mA.' :
              ' GPIO34 to 39 are input only without pulls. GPIO6 to 11 serve flash. Boot straps are 0, 2, 5, 12 and 15. This model uses an ideal linear ADC.'}</p>
          <p>Modified nodal analysis uses a 0.1 Ω rail, 25 Ω outputs, 30 kΩ pull-ups and a 40 mA simulation clamp. A real pin can fail under overload. PWM readings average the high and low solutions. Pulse timing uses 490 Hz, or 980 Hz on Uno pins 5 and 6. Wire dots show direction. Current is measured at the first terminal of each part.</p>
          <p>Mechanical and capacitor steps are at most 5 ms. The interpreter budgets 100 µs per statement boundary. It models edge interrupts and echo timing, without instruction timing, competing timers or serial buffering delays.</p>
        </> : <>
          <p>{board.name} uses {board.volts} V. {config.board === 'uno' ? 'Keep each pin at or below 20 mA. Use pins 3, 5, 6, 9, 10 or 11 to fade a light.' : 'Keep 5 V away from the pins. Some pins can only read signals. The starter projects use Uno pin numbers.'}</p>
          <p>Dots show which way current flows. The holes help place parts. Add wires for every connection. The readings average fast pulses. Current is measured in milliamps (mA). The clock and motors are simplified, so a real board can behave differently.</p>
        </>}
        <p>Reset restarts the clock and sketch. A burned LED stays broken until replaced. Changing projects loads the starter circuit. Switching boards drops wires to missing pins. The bench saves only your current setup.</p>
        <p>The editor supports a subset of Arduino C++. It skips known library headers. Pointers, classes beyond Servo and extra libraries are unavailable. Buzzer audio is optional.</p>
      </details>
      <details className="panel space-y-3 p-4 text-sm leading-relaxed text-soft">
        <summary className="cursor-pointer font-medium text-ink">Upload to a real board</summary>
        <p>Save the .ino file and open it in Arduino IDE. Install the board package in Boards Manager. Choose {board.name} and its USB port. For a servo, install the matching Servo library. Check pin numbers and voltage limits first.</p>
        <p>Disconnect power before wiring. Follow the table above. Use a suitable driver and separate supply for motors. Join grounds. Fix any faults before connecting USB. Click Verify, then Upload. Open Serial Monitor at the rate used in Serial.begin().</p>
      </details>
    </div>
  );
}
