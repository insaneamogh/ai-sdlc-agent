import React, { useMemo, useState } from 'react';
import { AlertOctagon, AlertTriangle, CheckCircle2, Play } from 'lucide-react';
import { Button, CopyButton, Field, Segmented, Select } from '../../coding/ui';
import { Panel } from '../../understand/parts';
import { Reading, Slider, useLevel } from '../common';
import { keep, kept } from '../progress';
import { ARM_START, armModel, BATTERIES, DRIVERS, MOTORS, SERVOS, sizeArm, sizeRover, START } from './sizing';

const LOOK = { bad: [AlertOctagon, 'text-bad'], warn: [AlertTriangle, 'text-warn'], good: [CheckCircle2, 'text-good'] };
const Notes = ({ notes }) => <ul className="space-y-3 text-sm">{notes.map((n) => { const [Icon, tone] = LOOK[n.kind]; return <li key={n.title} className="flex items-start gap-2.5"><Icon size={17} className={`mt-0.5 shrink-0 ${tone}`} aria-hidden /><div><p className="font-medium">{n.title}</p><p className="mt-0.5 leading-relaxed text-soft">{n.why}</p></div></li>; })}</ul>;
const Pick = ({ label, from, value, onChange }) => <Field label={label}><Select value={value} onChange={(e) => onChange(e.target.value)}>{Object.entries(from).map(([k, x]) => <option key={k} value={k}>{x.name}</option>)}</Select></Field>;
const start = (key, other) => { try { return { ...other, ...JSON.parse(kept(key) || '{}') }; } catch { return other; } };

function Summary({ result, children }) {
  const note = result.notes.find(n => n.kind === 'bad') || result.notes[0];
  return <div className="panel sticky top-16 z-[1] p-3 text-sm lg:hidden">
    <strong>{children}</strong> · {note.title}
  </div>;
}

export default function Design() {
  const [kind, setKind] = useState('rover');
  const level = useLevel();
  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-3xl"><h1 className="text-2xl font-bold tracking-tight">Design a robot</h1><p className="mt-2 leading-relaxed text-soft">{level === 'new' ? 'Choose parts and see at once whether they fit together. Most first robots fail here: a motor too weak, a battery too small. When it looks right, drive it.' : 'Sizing from the motor line, battery limits and tyre grip, before anything is ordered. Then the same numbers go into the physics simulation.'}</p></div>
        <Segmented label="What to design" value={kind} onChange={setKind} options={[{ value: 'rover', label: 'Rover' }, { value: 'arm', label: 'Arm' }]} />
      </header>
      {kind === 'rover' ? <Rover /> : <Arm />}
    </div>);
}

function Rover() {
  const expert = useLevel() === 'experienced';
  const [o, setO] = useState(() => start('lab.rover', START));
  const set = (key) => (v) => setO((x) => { const next = { ...x, [key]: v }; keep('lab.rover', JSON.stringify(next)); return next; });
  const r = useMemo(() => sizeRover(o), [o]);
  const drive = () => { keep('lab.design', JSON.stringify(r.model)); window.location.hash = `/lab/robots/rover?design=${Date.now().toString(36)}`; };
  const wiring = `Battery +  ->  switch  ->  fuse (${Math.max(2, Math.ceil(r.jam * 0.7))} A)  ->  ${DRIVERS[o.driver].name} motor supply (VM)\nBattery +  ->  5 V regulator  ->  ESP32 VIN\nESP32 3V3  ->  driver logic supply (VCC)\nBattery -  ->  driver GND, regulator GND and ESP32 GND together\nESP32 PWM and direction pins  ->  driver inputs\nDriver outputs  ->  motors (left, right${o.driven === 4 ? ', two on each side' : ''})\nEncoders  ->  ESP32 input pins, 3.3 V supply\n100 uF or more across VM and GND, close to the driver`;
  return (
    <div className="grid gap-5 lg:grid-cols-[20rem_minmax(0,1fr)]">
      <Summary result={r}>Climbs up to {r.climbs.toFixed(0)}°</Summary>
      <Panel title="Parts" className="space-y-5">
        <Pick label="Motor" from={MOTORS} value={o.motor} onChange={set('motor')} />
        <Pick label="Battery" from={BATTERIES} value={o.battery} onChange={set('battery')} />
        <Pick label="Motor driver" from={DRIVERS} value={o.driver} onChange={set('driver')} />
        <Field label="Driven wheels"><Select value={o.driven} onChange={(e) => set('driven')(Number(e.target.value))}><option value={2}>2, and a ball</option><option value={4}>4</option></Select></Field>
        <Slider label="Wheel diameter" unit="mm" min={40} max={140} step={2} value={Math.round(o.wheel * 2000)} onChange={(v) => set('wheel')(v / 2000)} />
        <Slider label="Body length" unit="cm" min={12} max={45} value={Math.round(o.length * 100)} onChange={(v) => set('length')(v / 100)} />
        <Slider label="Body width" unit="cm" min={8} max={30} value={Math.round(o.width * 100)} onChange={(v) => set('width')(v / 100)} />
        <Slider label="Frame and electronics" unit="g" min={100} max={3000} step={50} value={Math.round(o.frame * 1000)} onChange={(v) => set('frame')(v / 1000)} />
        <Slider label="Load to carry" unit="g" min={0} max={5000} step={50} value={Math.round(o.load * 1000)} onChange={(v) => set('load')(v / 1000)} />
        <Slider label="Steepest hill" unit="°" min={0} max={35} value={o.slope} onChange={set('slope')} />
        {expert && <Slider label="Tyre grip μ" min={0.3} max={1.2} step={0.05} value={o.grip} onChange={set('grip')} />}
      </Panel>
      <div className="min-w-0 space-y-5">
        <Panel title="What it will do" aside={<Button kind="primary" icon={Play} onClick={drive}>Drive it</Button>}>
          <dl className="grid grid-cols-2 gap-x-6 gap-y-4 sm:grid-cols-3 xl:grid-cols-4">
            <Reading label="Top speed" value={r.flat.speed.toFixed(2)} unit="m/s" /><Reading label={`Speed up ${o.slope}°`} value={r.hill.slips ? 'Wheels slip' : r.hill.speed.toFixed(2)} unit={r.hill.slips ? '' : 'm/s'} tone={r.hill.speed ? '' : 'text-bad'} /><Reading label="Climbs up to" value={r.climbs.toFixed(0)} unit={`°, then ${r.limit === 'grip' ? 'it slips' : 'it stalls'}`} /><Reading label="Drives for" value={r.minutes > 600 ? 'over 10' : r.minutes > 90 ? (r.minutes / 60).toFixed(1) : r.minutes.toFixed(0)} unit={r.minutes > 90 ? 'hours' : 'min'} />
            <Reading label="Weight" value={r.mass.toFixed(2)} unit="kg" /><Reading label="Current on flat ground" value={(r.flat.amps * o.driven).toFixed(2)} unit="A" /><Reading label="If all wheels block" value={r.jam.toFixed(1)} unit="A" /><Reading label="Parts, roughly" value={`${r.price}`} unit="USD" />
          </dl>
          {expert && <div className="mt-5 space-y-1 border-t border-line pt-4 font-mono text-xs leading-6 text-soft"><p>T = m·g·(sin θ + c·cos θ)·r / n = {r.mass.toFixed(2)}·9.81·(sin {o.slope}° + 0.03·cos {o.slope}°)·{o.wheel} / {o.driven} = <span className="text-ink">{(r.hill.torque * 1000).toFixed(1)} mNm</span></p><p>ω = ω₀·(1 − T / T_stall) = {r.free.toFixed(1)}·(1 − {(r.hill.torque * 1000).toFixed(1)} / {(r.stall * 1000).toFixed(0)}) = <span className="text-ink">{(r.free * Math.max(0, 1 - r.hill.torque / r.stall)).toFixed(1)} rad/s</span></p></div>}
        </Panel>
        <Panel title="Does it fit together?"><Notes notes={r.notes} /></Panel>
        <Panel title="Wiring" note="Everything shares one ground. That is the mistake people search for longest." aside={<CopyButton text={wiring} />}><pre className="overflow-x-auto rounded-lg bg-sunk p-3 font-mono text-xs leading-6">{wiring}</pre></Panel>
        <p className="text-xs text-faint">Motor, battery and driver values are typical for each kind of part. Check the datasheet of what you buy.</p>
      </div>
    </div>);
}

function Arm() {
  const expert = useLevel() === 'experienced';
  const [o, setO] = useState(() => start('lab.arm', ARM_START));
  const set = (key) => (v) => setO((x) => { const next = { ...x, [key]: v }; keep('lab.arm', JSON.stringify(next)); return next; });
  const r = useMemo(() => sizeArm(o), [o]);
  const look = () => { keep('lab.own', JSON.stringify({ file: 'your-arm.xml', xml: armModel(o) })); window.location.hash = '/lab/robots/own?mine=1'; };
  return (
    <div className="grid gap-5 lg:grid-cols-[20rem_minmax(0,1fr)]">
      <Summary result={r}>Lifts with reserve: {(r.payload * 1000).toFixed(0)} g</Summary>
      <Panel title="Parts" className="space-y-5">
        <Pick label="Servos" from={SERVOS} value={o.servo} onChange={set('servo')} />
        <Slider label="Upper arm" unit="cm" min={4} max={40} value={Math.round(o.upper * 100)} onChange={(v) => set('upper')(v / 100)} />
        <Slider label="Forearm" unit="cm" min={4} max={40} value={Math.round(o.fore * 100)} onChange={(v) => set('fore')(v / 100)} />
        <Slider label="Hand" unit="cm" min={3} max={20} value={Math.round(o.hand * 100)} onChange={(v) => set('hand')(v / 100)} />
        <Slider label="Weight to lift" unit="g" min={0} max={1500} step={10} value={Math.round(o.payload * 1000)} onChange={(v) => set('payload')(v / 1000)} />
        {expert && <Slider label="Weight of the links" unit="g/m" min={50} max={800} step={10} value={Math.round(o.beam * 1000)} onChange={(v) => set('beam')(v / 1000)} />}
      </Panel>
      <div className="min-w-0 space-y-5">
        <Panel title="How hard each joint works" note="Stretched out level, the worst pose there is." aside={<Button kind="primary" icon={Play} onClick={look}>Try it in physics</Button>}>
          <ul className="space-y-3">{r.joints.map((j) => <li key={j.name} className="text-sm"><div className="flex justify-between gap-3"><span>{j.name}</span><span className="tabular-nums text-soft">{j.torque.toFixed(2)} Nm, {Math.round(j.share * 100)} % of what the servo can do</span></div><div className="relative mt-1.5 h-2 rounded-full bg-zinc-800"><div className="h-2 rounded-full" style={{ width: `${Math.min(100, j.share * 100)}%`, background: j.share >= 1 ? '#f87171' : j.share > 0.5 ? '#fbbf24' : '#34d399' }} /><span className="absolute -top-0.5 left-1/2 h-3 w-px bg-zinc-400" title="Half of the stall torque" /></div></li>)}</ul>
          <dl className="mt-5 grid grid-cols-2 gap-6 border-t border-line pt-4 sm:grid-cols-3"><Reading label="Reach" value={(r.reach * 100).toFixed(0)} unit="cm" /><Reading label="Can lift, with reserve" value={(r.payload * 1000).toFixed(0)} unit="g" tone={r.payload < o.payload ? 'text-bad' : ''} /><Reading label="Five servos, roughly" value={r.price} unit="USD" /></dl>
        </Panel>
        <Panel title="Does it hold?"><Notes notes={r.notes} /></Panel>
        <p className="text-xs text-faint">Stall torques as makers print them. Real servos often reach less, and only for seconds.</p>
      </div>
    </div>);
}
