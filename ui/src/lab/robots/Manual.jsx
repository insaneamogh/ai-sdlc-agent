import React, { useEffect, useRef, useState } from 'react';
import { ArrowDown, ArrowLeft, ArrowRight, ArrowUp, CircleDot } from 'lucide-react';
import { Button } from '../../coding/ui';
import { Slider } from '../common';

/** Works while it is held down, with a finger, a mouse or the keyboard. */
function Hold({ label, icon: Icon, onHold, onRelease, className }) {
  const on = useRef(false);
  const start = () => { if (!on.current) { on.current = true; onHold(); } };
  const release = useRef(onRelease);
  release.current = onRelease;
  const end = () => { if (on.current) { on.current = false; release.current(); } };
  useEffect(() => () => { if (on.current) release.current(); }, []);
  return (
    <button type="button" aria-label={label} title={label} onPointerDown={(e) => { e.currentTarget.setPointerCapture?.(e.pointerId); start(); }} onPointerUp={end} onPointerCancel={end} onLostPointerCapture={end}
      onKeyDown={(e) => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); start(); } }} onKeyUp={end} onBlur={end} onContextMenu={(e) => e.preventDefault()}
      className={`grid h-11 w-11 touch-none select-none place-items-center rounded-lg border border-line bg-card hover:bg-sunk active:bg-zinc-700 ${className || ''}`}><Icon size={18} aria-hidden /></button>);
}

const Pad = ({ up, down, left, right, stop, names }) => (
  <div className="grid w-max grid-cols-3 gap-1.5">
    <span /><Hold label={names[0]} icon={ArrowUp} onHold={up} onRelease={stop} /><span />
    <Hold label={names[2]} icon={ArrowLeft} onHold={left} onRelease={stop} /><span className="grid place-items-center text-faint"><CircleDot size={16} aria-hidden /></span><Hold label={names[3]} icon={ArrowRight} onHold={right} onRelease={stop} />
    <span /><Hold label={names[1]} icon={ArrowDown} onHold={down} onRelease={stop} /><span />
  </div>);

/** Moving a robot by hand, before writing a program for it. */
export default function Manual({ runner, onNote }) {
  const [, again] = useState(0);
  const m = runner.machine;
  const can = m.members();
  const act = (f) => () => { if (runner.gone) return; try { f(); } catch (e) { onNote(e.message); } again((n) => n + 1); };
  if (runner.id === 'rover') {
    const go = (l, r) => act(() => { can.drive(l, r); });
    return <div className="flex flex-wrap items-center gap-5"><Pad names={['Forward', 'Back', 'Turn left', 'Turn right']} up={go(0.3, 0.3)} down={go(-0.3, -0.3)} left={go(-0.1, 0.1)} right={go(0.1, -0.1)} stop={act(() => { can.stop(); })} /><p className="max-w-56 text-sm text-soft">Hold a button to drive. Watch the speed and volts of the two wheels while you do.</p></div>;
  }
  if (runner.id === 'dog') {
    const go = (...a) => act(() => { can.walk(...a); });
    return <div className="flex flex-wrap items-center gap-5"><Pad names={['Walk forward', 'Walk back', 'Turn left', 'Turn right']} up={go(0.35)} down={go(-0.25)} left={go(0, 0, 45)} right={go(0, 0, -45)} stop={act(() => { can.stop(); })} /><div className="flex flex-wrap gap-2"><Button onClick={act(can.sit)}>Sit</Button><Button onClick={act(can.stand)}>Stand</Button></div></div>;
  }
  if (runner.id === 'drone') {
    const by = (x, y, z) => act(() => { can.move(x, y, z); });
    return (
      <div className="flex flex-wrap items-center gap-2">
        {m.on ? <Button onClick={act(can.land)}>Land</Button> : <Button kind="primary" onClick={act(can.take_off)}>Take off</Button>}
        {[['Forward', 0.25, 0, 0], ['Back', -0.25, 0, 0], ['Left', 0, 0.25, 0], ['Right', 0, -0.25, 0], ['Up', 0, 0, 0.2], ['Down', 0, 0, -0.2]].map(([t, ...d]) => <Button key={t} disabled={!m.on} onClick={by(...d)}>{t}</Button>)}
      </div>);
  }
  if (runner.id === 'balancer') return <p className="text-sm text-soft">Nobody can balance this by hand: it falls in half a second. It needs a program that reacts faster than you. Press Run.</p>;
  return (
    <div className="grid gap-x-6 gap-y-3 sm:grid-cols-2">
      {m.parts.map((p) => <Slider key={p.name} label={p.name[0].toUpperCase() + p.name.slice(1)} unit="°" min={Math.ceil(p.from)} max={Math.floor(p.to)} value={Math.round(m.goal[p.name])} onChange={(v) => { m.goal[p.name] = v; again((n) => n + 1); }} />)}
    </div>);
}
