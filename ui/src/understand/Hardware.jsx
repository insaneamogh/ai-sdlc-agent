import React, { useMemo, useState } from 'react';
import { AlertTriangle, ArrowRight, Box, Cable, CircuitBoard, Cpu, Radio, Timer, Zap } from 'lucide-react';
import { cx } from '../coding/ui';
import { canRun, Rounds, RunLink, Wiring } from './Machine';
import { Level, Panel, Place, Severity } from './parts';

const RIM = { output: '#d95926', input: '#3987e5', bus: '#9085e9', other: '#199e70' };
const WHAT = { output: 'Sends', input: 'Listens', bus: 'Part of a bus', other: 'Used by a library' };
const side = (p) => (p.direction.startsWith('input') ? 'input' : p.direction === 'output' ? 'output' : p.uses.some((u) => /I2C|SPI|serial|i2c|sda|scl|mosi|miso/.test(u.what)) ? 'bus' : 'other');
const short = (path) => path.split('/').pop();
const PROGRAMS = { arduino: 'Arduino', espidf: 'ESP-IDF', library: 'Library', micropython: 'MicroPython', circuitpython: 'CircuitPython', raspberrypi: 'Python on a Raspberry Pi' };
const Stat = ({ label, children }) => <div className="min-w-0"><dt className="text-xs text-faint">{label}</dt><dd className="mt-0.5 break-words text-sm">{children}</dd></div>;
const Pick = ({ label, value, onChange, options }) => (
  <label className="flex min-w-0 items-center gap-2 text-sm text-soft">{label}
    <select value={value} onChange={(e) => onChange(Number(e.target.value))} className="min-w-0 max-w-full rounded-lg border border-line bg-sunk px-2 py-1 text-ink">{options.map((o, i) => <option key={i} value={i}>{o}</option>)}</select></label>);

/** What this code does with real things: pins, joints, messages and parts. */
export default function Hardware({ id, data, onOpen, level }) {
  const h = data.hardware;
  const isNew = level === 'new';
  const ours = useMemo(() => { const own = new Set(h.findings); return data.findings.filter((f) => own.has(f.id) && (!data.change || f.new)); }, [data, h]);
  return (
    <div className="space-y-8">
      {ours.length > 0 && <Wrong {...{ id, ours, onOpen }} />}
      {h.programs.length > 0 && <Firmware {...{ id, h, onOpen, isNew }} />}
      {(h.robots.length > 0 || h.unreadable.length > 0) && <Robots {...{ id, h, onOpen, isNew }} />}
      {h.ros && <Messages {...{ ros: h.ros, onOpen, isNew }} />}
      {h.circuits.length > 0 && <Circuits {...{ circuits: h.circuits, isNew }} />}
    </div>
  );
}

function Wrong({ id, ours, onOpen }) {
  return (
    <Panel title={`${ours.length} ${ours.length === 1 ? 'thing' : 'things'} to look at`} aside={<a className="link text-sm" href={`#/explain/${id}/review`}>Why, and how to fix them</a>}>
      <ul className="divide-y divide-line text-sm">
        {ours.slice(0, 8).map((f) => (
          <li key={f.id} className="flex flex-wrap items-baseline gap-x-3 gap-y-0.5 py-2 first:pt-0 last:pb-0">
            <Severity value={f.severity} /><span className="font-medium">{f.title}</span><Level value={f.level} /><Place file={f.file} line={f.line} onOpen={onOpen} />
            {f.note && <span className="w-full break-words text-soft">{f.note.replace(/`/g, '')}</span>}
          </li>))}
      </ul>
      {ours.length > 8 && <p className="mt-3 text-xs text-faint">and {ours.length - 8} more in the review</p>}
    </Panel>
  );
}

// ---- boards ------------------------------------------------------------------------------------

function Firmware({ id, h, onOpen, isNew }) {
  const [at, setAt] = useState(0);
  const [lit, setLit] = useState(null); // the pin that is pointed at
  const p = h.programs[Math.min(at, h.programs.length - 1)];
  const mine = (list) => list.filter((x) => x.program === p.root);
  const pins = mine(h.pins);
  const boards = mine(h.boards);
  const board = boards[0];
  const buses = mine(h.buses);
  const interrupts = mine(h.interrupts);
  const rows = p.loop;
  const machine = p.machine?.parts.length ? p.machine : null;
  return (
    <section aria-label="Firmware" className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div><h2 className="flex items-center gap-2 text-xl font-semibold"><Cpu size={19} className="text-brand-ink" aria-hidden />On the board</h2>
          <p className="mt-1 max-w-3xl text-sm text-soft">{isNew ? 'Firmware is a program that runs alone on a small chip. It has no screen and no files: it feels and acts through pins, each one a wire that can be on, off or somewhere between.' : 'Pins, buses, interrupts and loop timing, read from the source. Constants are followed across files, values under different #if branches are not mixed.'}</p></div>
        {h.programs.length > 1 && <Pick label="Program" value={at} onChange={(i) => { setAt(i); setLit(null); }} options={h.programs.map((x) => x.root || 'the whole project')} />}
      </div>
      {(machine || canRun(p)) && (
        <Panel title={machine?.title || 'What is connected'} note={p.says && !board ? `The readme says ${p.says}. Nothing in the code says it.` : undefined} aside={canRun(p) && <RunLink id={id} program={p} />}>
          <div className={cx('grid grid-cols-1 gap-x-8 gap-y-6', p.story.length > 0 && machine && 'xl:grid-cols-[minmax(0,1.15fr)_minmax(0,1fr)]')}>
            {machine && <Wiring machine={machine} board={board?.name || p.says || 'Board'} onOpen={onOpen} isNew={isNew} />}
            {p.story.length > 0 && <div className="min-w-0"><h3 className="mb-2 text-sm font-medium">What it does, round after round</h3><div className="max-h-[30rem] overflow-y-auto pr-1"><Rounds steps={p.story} onOpen={onOpen} /></div></div>}
          </div>
        </Panel>)}
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[23rem_minmax(0,1fr)]">
        <Panel title={board ? board.name : 'Board not written down'} note={board ? (board.stated ? board.id : 'Worked out from its libraries, so the exact model is open') : isNew ? 'The code runs on several boards, or the board is chosen in the editor.' : 'No platformio.ini, sketch.yaml or sdkconfig names one.'} aside={board?.file && <Place file={board.file} line={board.line} onOpen={onOpen} />}>
          {pins.length > 0 ? <Board pins={pins} sides={board?.sides} lit={lit} onLit={setLit} /> : <p className="text-sm text-soft">No pin with a fixed number was found.</p>}
          {boards.length > 1 && <p className="mt-4 text-xs text-faint">Also for {boards.slice(1, 7).map((b) => b.name).filter((n, i, all) => all.indexOf(n) === i).join(', ')}{boards.length > 7 && ' and others'}.</p>}
        </Panel>
        <Panel title="What each pin does" note={isNew ? 'Point at a row to see the pin on the board. Select a place to see the code.' : undefined}>
          {pins.length === 0 && <p className="text-sm text-soft">Pins are chosen while the program runs, or by a library.</p>}
          {pins.length > 0 && (
            <div className="max-h-[34rem] overflow-auto">
              <table className="w-full text-left text-sm">
                <thead className="sticky top-0 bg-card text-xs text-faint"><tr><th className="py-2 pr-4 font-normal">Pin</th><th className="pr-4 font-normal">Name in the code</th><th className="pr-4 font-normal">Direction</th><th className="font-normal">What happens there</th></tr></thead>
                <tbody>
                  {pins.map((x) => (
                    <tr key={x.pin} onMouseEnter={() => setLit(x.pin)} onMouseLeave={() => setLit(null)} className={cx('border-t border-line align-baseline', lit === x.pin && 'bg-sunk')}>
                      <td className="py-2 pr-4 tabular-nums"><span className="mr-2 inline-block h-2.5 w-2.5 rounded-[3px]" style={{ background: RIM[side(x)] }} aria-hidden />{x.pin}</td>
                      <td className="break-all pr-4 font-mono text-[13px]">{x.name || <span className="text-faint">none</span>}</td>
                      <td className="pr-4 text-soft">{x.direction || 'not said'}{x.special && <span className="block text-xs text-warn">{x.special}</span>}</td>
                      <td className="py-2"><ul className="space-y-0.5">{x.uses.map((u, i) => <li key={i} className="flex flex-wrap items-baseline gap-x-2"><span className="text-soft">{u.what}</span><Place file={u.file} line={u.line} onOpen={onOpen} /></li>)}</ul></td>
                    </tr>))}
                </tbody>
              </table>
            </div>)}
        </Panel>
      </div>
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3">
        {rows && (
          <Panel title={<span className="flex items-center gap-2"><Timer size={16} className="text-soft" aria-hidden />One round of the loop</span>} aside={<Place file={short(rows.file)} line={rows.line} onOpen={() => onOpen(rows.file, rows.line)} />}>
            <p className="text-3xl font-semibold tabular-nums">{rows.pause >= 1000 ? rows.pause / 1000 : rows.pause}<span className="ml-1 text-sm font-normal text-soft">{rows.pause >= 1000 ? 's' : 'ms'} of standing still</span></p>
            <p className="mt-2 text-sm leading-relaxed text-soft">{rows.pause === 0 ? 'There is no fixed pause that every round goes through.' : isNew ? `So it looks at its sensors at most ${Math.max(1, Math.round(1000 / rows.pause)).toLocaleString()} ${1000 / rows.pause < 1.5 ? 'time' : 'times'} a second, and does nothing in between.` : `At most ${(1000 / rows.pause).toLocaleString('en', { maximumFractionDigits: 1 })} rounds a second from fixed delays alone. The work itself comes on top.`}{rows.clock && ' It also looks at the clock.'}</p>
            {rows.delays.length > 0 && <ul className="mt-3 space-y-1 text-xs text-faint">{rows.delays.map((d, i) => <li key={i}>{d.ms} ms in line {d.line}{!d.always && ', only sometimes'}</li>)}</ul>}
          </Panel>)}
        <Panel title={<span className="flex items-center gap-2"><Cable size={16} className="text-soft" aria-hidden />Wires that carry data</span>}>
          {!buses.length && !p.serial.length && <p className="text-sm text-soft">No bus and no serial port was found.</p>}
          <ul className="space-y-4 text-sm">
            {p.serial.map((s, i) => <li key={i}><p className="flex flex-wrap items-baseline justify-between gap-2"><span className="font-medium">{s.port}</span><Place file={short(s.file)} line={s.line} onOpen={() => onOpen(s.file, s.line)} /></p><p className="text-soft">{s.baud ? `${s.baud.toLocaleString()} bits a second` : 'Speed is set while running'}{p.monitor && s.port === 'Serial' && `, the monitor listens at ${p.monitor.toLocaleString()}`}</p></li>)}
            {buses.map((b) => <li key={b.kind}><p className="flex flex-wrap items-baseline justify-between gap-2"><span className="font-medium">{b.kind}</span><Place file={short(b.file)} line={b.line} onOpen={() => onOpen(b.file, b.line)} /></p>{isNew && <p className="text-soft">{b.what}</p>}
              {b.devices.map((d) => <p key={d.address} className="mt-1 flex flex-wrap items-baseline gap-x-2"><span className="font-mono text-[13px]">{d.address}</span><span className="text-soft">{d.often ? `often ${d.often}` : 'unknown device'}</span><Place file={short(d.file)} line={d.line} onOpen={() => onOpen(d.file, d.line)} /></p>)}</li>)}
          </ul>
        </Panel>
        <Panel title={<span className="flex items-center gap-2"><Zap size={16} className="text-soft" aria-hidden />Interrupts</span>}>
          {isNew && <p className="mb-3 text-sm text-soft">Something from outside stops the program for a moment and runs a small function first.</p>}
          {!interrupts.length && <p className="text-sm text-soft">None here.</p>}
          <ul className="space-y-2 text-sm">{interrupts.map((x, i) => <li key={i} className="flex flex-wrap items-baseline justify-between gap-x-3"><span><span className="font-mono text-[13px]">{x.handler}</span> <span className="text-soft">{x.trigger}</span></span><Place file={short(x.file)} line={x.line} onOpen={() => onOpen(x.file, x.line)} /></li>)}</ul>
        </Panel>
      </div>
      <p className="text-xs text-faint">{PROGRAMS[p.kind]}{p.libraries.length > 0 && `, built with ${p.libraries.slice(0, 12).map((l) => l.name.replace(/\.h$/, '')).join(', ')}`}.{h.more_programs > 0 && ` ${h.more_programs} more programs are in this project and were checked too.`}</p>
    </section>
  );
}

/** The board from above, with its pins on both long sides. */
function Board({ pins, sides, lit, onLit }) {
  const used = new Map(pins.map((p) => [String(p.pin), p]));
  let [left, right] = sides || [[], []];
  if (!sides) { const all = pins.map((p) => p.pin); left = all.slice(0, Math.ceil(all.length / 2)); right = all.slice(Math.ceil(all.length / 2)); }
  const extra = sides ? pins.filter((p) => ![...left, ...right].some((n) => String(n) === String(p.pin))).map((p) => p.pin) : [];
  if (extra.length) left = [...left, ...extra];
  const rows = Math.max(left.length, right.length);
  const [W, step] = [340, 21];
  const H = rows * step + 26;
  const name = (p) => (p.name.length > 17 ? `${p.name.slice(0, 16)}…` : p.name);
  const pin = (number, i, isLeft) => {
    const p = used.get(String(number));
    const y = 24 + i * step;
    const x = isLeft ? 128 : W - 128;
    const on = lit !== null && String(lit) === String(number);
    return (
      <g key={`${isLeft}${number}`} onMouseEnter={() => p && onLit(p.pin)} onMouseLeave={() => onLit(null)}>
        <rect x={0 + (isLeft ? 0 : W / 2)} y={y - step / 2} width={W / 2} height={step} fill="transparent" />
        {p && <line x1={x} x2={isLeft ? 118 : W - 118} y1={y} y2={y} stroke={RIM[side(p)]} strokeWidth={on ? 3 : 1.5} />}
        <circle cx={x} cy={y} r={on ? 6.5 : p ? 5 : 3} fill={p ? RIM[side(p)] : '#52525b'} stroke={on ? '#fafafa' : 'none'} strokeWidth="1.5" />
        <text x={isLeft ? x + 11 : x - 11} y={y + 3.5} textAnchor={isLeft ? 'start' : 'end'} fontSize="10" fill={p ? '#fafafa' : '#71717a'}>{number}</text>
        {p && <text x={isLeft ? 113 : W - 113} y={y + 3.5} textAnchor={isLeft ? 'end' : 'start'} fontSize="10" fill={on ? '#fafafa' : '#a1a1aa'}>{name(p)}<title>{p.name}</title></text>}
      </g>);
  };
  const kinds = [...new Set(pins.map(side))];
  return (
    <div>
      <svg viewBox={`0 0 ${W} ${H}`} className="mx-auto block w-full max-w-sm" role="img" aria-label={`The board with ${pins.length} pins in use`}>
        <rect x={118} y={4} width={W - 236} height={H - 8} rx="9" fill="#18181b" stroke="#3f3f46" />
        <rect x={W / 2 - 14} y={H - 13} width="28" height="11" rx="2" fill="#3f3f46" />
        {left.map((n, i) => pin(n, i, true))}
        {right.map((n, i) => pin(n, i, false))}
      </svg>
      <ul className="mt-3 flex flex-wrap justify-center gap-x-4 gap-y-1 text-xs text-soft">{kinds.map((k) => <li key={k} className="flex items-center gap-1.5"><span aria-hidden className="h-2.5 w-2.5 rounded-[3px]" style={{ background: RIM[k] }} />{WHAT[k]}</li>)}</ul>
      <p className="mt-2 text-center text-xs text-faint">{sides ? 'A common board with this chip. Yours may have its pins in another order.' : 'Only the pins that are used, not their real places.'}</p>
    </div>
  );
}

// ---- robot models --------------------------------------------------------------------------------

const degrees = (v) => Math.round((v * 180) / Math.PI);
const KIND = { revolute: 'turns', continuous: 'turns without end', hinge: 'turns', prismatic: 'slides', slide: 'slides', fixed: 'fixed', ball: 'turns every way', free: 'moves freely', floating: 'moves freely', planar: 'slides on a plane' };

function Robots({ id, h, onOpen, isNew }) {
  const [at, setAt] = useState(0);
  const [wanted, setFixed] = useState(null);
  const r = h.robots[Math.min(at, h.robots.length - 1)];
  const fixed = wanted ?? !r?.moving; // a model without a single joint that moves would be one line
  return (
    <section aria-label="Robot models" className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div><h2 className="flex items-center gap-2 text-xl font-semibold"><Box size={19} className="text-brand-ink" aria-hidden />The robot</h2>
          <p className="mt-1 max-w-3xl text-sm text-soft">{isNew ? 'A robot model is a tree: one base, and every other part hangs on a joint. The joint says how the part may move and how far. Viewers, simulators and planners all read this file.' : 'Links, joints, limits, masses and meshes as written. Templates are read without expanding them, and say so.'}</p></div>
        {h.robots.length > 1 && <Pick label="Model" value={at} onChange={setAt} options={h.robots.map((x) => (h.robots.filter((y) => y.name === x.name).length > 1 ? x.file : `${x.name}, ${x.format}`))} />}
      </div>
      {h.unreadable.map((b) => <p key={b.file} className="flex flex-wrap items-baseline gap-2 text-sm"><AlertTriangle size={14} className="text-bad" aria-hidden />Could not be read: <Place file={b.file} line={b.line} onOpen={onOpen} /></p>)}
      {r && (
        <Panel title={r.name} note={`${r.format}, ${r.file}`}
          aside={r.format !== 'SDF' && r.expanded && <a href={`#/lab/robots/own?from=${id}&file=${encodeURIComponent(r.file)}`} className="inline-flex items-center gap-2 rounded-lg bg-brand px-3 py-2 text-sm font-medium text-on-brand hover:opacity-90">Open it in the lab<ArrowRight size={15} aria-hidden /></a>}>
          <dl className="grid grid-cols-2 gap-4 border-b border-line pb-5 sm:grid-cols-4">
            <Stat label="Parts">{r.links.filter((l) => l.name !== 'world').length}</Stat>
            <Stat label={isNew ? 'Joints that can move' : 'Degrees of freedom'}>{r.moving}</Stat>
            <Stat label="Weight">{r.mass === null ? 'not written down' : `${r.mass.toLocaleString('en', { maximumFractionDigits: 2 })} kg`}{r.mass !== null && r.weighed < r.links.filter((l) => l.name !== 'world').length && <span className="text-xs text-faint"> from {r.weighed} parts</span>}</Stat>
            <Stat label="Shape files">{!r.meshes.length ? 'none, simple shapes only' : `${r.meshes.filter((m) => m.status === 'here').length} of ${r.meshes.length} here`}</Stat>
          </dl>
          {r.note && <p className="mt-4 rounded-lg border border-line bg-sunk p-3 text-sm text-soft">{r.note.replace(/`/g, '')}</p>}
          <div className="mt-5 flex flex-wrap items-baseline justify-between gap-2"><h3 className="text-sm font-medium">From the base outwards</h3><label className="flex cursor-pointer items-center gap-2 text-sm text-soft"><input type="checkbox" checked={fixed} onChange={(e) => setFixed(e.target.checked)} className="h-4 w-4 accent-orange-600" />Show fixed parts too</label></div>
          <Tree robot={r} fixed={fixed} onOpen={onOpen} isNew={isNew} />
          {(r.actuators.length > 0 || r.sensors.length > 0 || r.meshes.some((m) => m.status !== 'here')) && (
            <div className="mt-6 grid gap-6 border-t border-line pt-5 text-sm md:grid-cols-3">
              {r.actuators.length > 0 && <Few title={isNew ? 'What drives it' : 'Actuators and interfaces'} items={r.actuators} show={(a) => <><span className="font-mono text-[13px]">{a.name || a.joint || a.on}</span> <span className="text-soft">{a.kind}{a.joint && a.name && ` on ${a.joint}`}</span></>} onOpen={onOpen} />}
              {r.sensors.length > 0 && <Few title={isNew ? 'What it senses' : 'Sensors'} items={r.sensors} show={(s) => <><span className="font-mono text-[13px]">{s.name || s.type}</span> <span className="text-soft">{s.name ? s.type : ''}</span></>} onOpen={onOpen} />}
              {r.meshes.some((m) => m.status !== 'here') && <Few title="Shape files that are not here" items={r.meshes.filter((m) => m.status !== 'here').map((m) => ({ ...m, file: r.file }))} show={(m) => <><span className="break-all font-mono text-[13px]">{short(m.name)}</span> <span className="text-soft">{{ missing: 'missing', outside: 'in another package', unknown: 'name is filled in later' }[m.status]}</span></>} onOpen={onOpen} />}
            </div>)}
        </Panel>)}
    </section>
  );
}

function Few({ title, items, show, onOpen }) {
  const [all, setAll] = useState(false);
  return (
    <div className="min-w-0"><h3 className="font-medium">{title}</h3>
      <ul className="mt-2 space-y-1">{items.slice(0, all ? 200 : 8).map((x, i) => <li key={i}><button type="button" onClick={() => onOpen(x.file, x.line)} className="max-w-full break-words text-left hover:text-brand-ink">{show(x)}</button></li>)}</ul>
      {items.length > 8 && !all && <button type="button" className="link mt-2 text-xs" onClick={() => setAll(true)}>{items.length - 8} more</button>}</div>
  );
}

function Tree({ robot, fixed, onOpen, isNew }) {
  const rows = useMemo(() => {
    const below = new Map();
    robot.joints.forEach((j) => below.set(j.parent, [...(below.get(j.parent) || []), j]));
    const mass = new Map(robot.links.map((l) => [l.name, l]));
    const out = [];
    const seen = new Set();
    const visit = (name, depth, joint) => {
      if (seen.has(name) || depth > 60) return;
      seen.add(name);
      const still = joint && KIND[joint.type] === 'fixed';
      const shown = fixed || !still;
      if (shown) out.push({ name, depth, joint, link: mass.get(name) });
      (below.get(name) || []).forEach((j, i, all) => {
        // In MuJoCo one part may have several joints of its own.
        if (all.findIndex((x) => x.child === j.child) !== i) { if (seen.has(j.child)) out.push({ name: j.child, depth: depth + 1, joint: j, link: mass.get(j.child), again: true }); return; }
        visit(j.child, shown ? depth + 1 : depth, j);
      });
    };
    robot.roots.forEach((n) => visit(n, 0, null));
    robot.joints.forEach((j) => { if (!seen.has(j.child)) visit(j.child, 0, j); });
    return out;
  }, [robot, fixed]);
  return (
    <ul className="mt-2 max-h-[36rem] overflow-auto text-sm">
      {rows.map(({ name, depth, joint: j, link, again }, i) => (
        <li key={i} className="flex flex-col gap-1.5 border-t sm:grid sm:grid-cols-[minmax(0,1fr)_minmax(9rem,16rem)] sm:items-center sm:gap-4 border-line py-2 first:border-t-0" style={{ paddingLeft: `clamp(0px, ${Math.min(depth, 14) * 1.6}vw, ${Math.min(depth, 14) * 18}px)` }}>
          <button type="button" onClick={() => onOpen(j ? j.file : link.file, j ? j.line : link.line)} className="min-w-0 text-left hover:text-brand-ink">
            {!again && <span className="block break-all font-mono text-[13px]">{name}{link?.mass != null && <span className="font-sans text-xs text-faint"> {link.mass >= 0.1 ? `${Number(link.mass.toFixed(2))} kg` : `${Number((link.mass * 1000).toPrecision(2))} g`}</span>}</span>}
            {j && <span className="block break-words text-xs text-soft">{j.name && `${j.name}, `}{KIND[j.type] || j.type}{j.mimic && `, follows ${j.mimic}`}</span>}
          </button>
          {j && <Range joint={j} isNew={isNew} />}
        </li>))}
    </ul>
  );
}

/** How far a joint may go, on a scale from minus half a turn to plus half a turn. */
function Range({ joint: j, isNew }) {
  if (j.lower === null || j.upper === null || j.lower > j.upper) return <span className="text-xs text-faint">{['revolute', 'prismatic', 'hinge', 'slide'].includes(j.type) ? (j.lower !== null && j.upper !== null ? 'limits are swapped' : 'no limits') : ''}</span>;
  const turns = j.unit === 'rad';
  const [low, high] = turns ? [degrees(j.lower), degrees(j.upper)] : [j.lower * 1000, j.upper * 1000].map((v) => Number(v.toPrecision(3)));
  const reach = Math.max(turns ? 180 : 0, Math.abs(low), Math.abs(high)) || 1;
  const x = (v) => 50 + (v / reach) * 50;
  return (
    <div>
      <div className="relative h-1.5 rounded-full bg-zinc-800" aria-hidden><div className="absolute inset-y-0 rounded-full bg-orange-600" style={{ left: `${x(low)}%`, width: `${Math.max(1, x(high) - x(low))}%` }} /><div className="absolute -inset-y-0.5 left-1/2 w-px bg-zinc-500" /></div>
      <p className="mt-1 text-xs tabular-nums text-soft">{turns ? `${low}° to ${high}°` : `${low} to ${high} mm`}{!isNew && [turns && `${j.lower.toFixed(2)} to ${j.upper.toFixed(2)} rad`, j.effort !== null && `${j.effort} ${turns ? 'Nm' : 'N'}`, j.velocity !== null && `${j.velocity} ${turns ? 'rad/s' : 'm/s'}`].filter(Boolean).map((t) => `, ${t}`).join('')}</p>
    </div>
  );
}

// ---- ROS --------------------------------------------------------------------------------------------

function Messages({ ros, onOpen, isNew }) {
  const [lit, setLit] = useState(null);
  const known = ros.topics.filter((t) => t.name);
  const open = ros.topics.length - known.length;
  const calls = [...ros.services.map((s) => ({ ...s, kind: 'Service' })), ...ros.actions.map((s) => ({ ...s, kind: 'Action' }))];
  const busy = ros.nodes.filter((n) => n.timers.length || n.settings.length);
  return (
    <section aria-label="ROS" className="space-y-6">
      <div><h2 className="flex items-center gap-2 text-xl font-semibold"><Radio size={19} className="text-brand-ink" aria-hidden />Who talks to whom</h2>
        <p className="mt-1 max-w-3xl text-sm text-soft">{isNew ? 'A robot runs many small programs, called nodes. They send messages to named topics, and whoever is interested listens. Neither side needs to know the other.' : 'The ROS graph as far as names are written in the code. Remappings from launch files are listed, not applied.'}</p></div>
      {known.length > 0 && (
        <Panel title="Topics" note={isNew ? 'On the left who sends, on the right who listens. Select a name to see the code.' : undefined}>
          <Graph topics={known} lit={lit} onLit={setLit} onOpen={onOpen} />
          {open > 0 && <p className="mt-3 text-xs text-faint">{open} more {open === 1 ? 'topic gets its' : 'topics get their'} name while the program runs.</p>}
        </Panel>)}
      <div className="grid grid-cols-1 gap-6 md:grid-cols-2 xl:grid-cols-3">
        {calls.length > 0 && <Panel title="Questions and longer jobs" note={isNew ? 'A service is a question with one answer. An action is a job that takes time, reports on the way and can be stopped.' : undefined}><ul className="max-h-80 space-y-3 overflow-auto text-sm">{calls.map((s, i) => <li key={i}><p><span className="text-xs text-faint">{s.kind} </span><span className="break-all font-mono text-[13px]">{s.name || 'named while running'}</span></p><p className="text-xs text-soft">{s.types.join(', ')}</p>{s.ends.map((e, k) => <p key={k} className="flex flex-wrap items-baseline gap-x-2 text-xs text-soft">{e.node} {e.role}<Place file={short(e.file)} line={e.line} onOpen={() => onOpen(e.file, e.line)} /></p>)}</li>)}</ul></Panel>}
        {busy.length > 0 && <Panel title="Timers and settings"><ul className="max-h-80 space-y-3 overflow-auto text-sm">{busy.map((n, i) => <li key={i}><Place file={n.file} onOpen={() => onOpen(n.file, 1)} className="text-[13px]" /><p className="font-medium">{n.name}</p>{n.timers.map((t, k) => <p key={k} className="text-xs text-soft">every {t.every}{t.calls && <> calls <span className="font-mono">{t.calls}</span></>}, line {t.line}</p>)}{n.settings.map((s, k) => <p key={k} className="break-words text-xs text-soft"><span className="font-mono">{s.name}</span>{s.value && ` = ${s.value}`}</p>)}</li>)}</ul></Panel>}
        {ros.launch.length > 0 && <Panel title="Started together" note={isNew ? 'A launch file starts several programs with their settings.' : undefined}><ul className="max-h-80 space-y-3 overflow-auto text-sm">{ros.launch.map((l) => <li key={l.file}><Place file={l.file} onOpen={onOpen} />{l.nodes.map((n, k) => <p key={k} className="break-words text-xs text-soft">{[n.package, n.program].filter(Boolean).join(' / ') || 'chosen while starting'}{n.changes.map(([a, b]) => `, ${a} becomes ${b}`).join('')}</p>)}</li>)}</ul></Panel>}
        {ros.packages.length > 0 && <Panel title="Packages"><ul className="max-h-80 space-y-1 overflow-auto text-sm">{ros.packages.map((p) => <li key={p.file}><button type="button" onClick={() => onOpen(p.file, 1)} className="break-all text-left font-mono text-[13px] hover:text-brand-ink">{p.name}</button></li>)}</ul></Panel>}
      </div>
    </section>
  );
}

/** Three columns: senders, topics, listeners. Each node sits near the topics it is connected with. */
function Graph({ topics, lit, onLit, onOpen }) {
  const [all, setAll] = useState(false);
  const shown = all ? topics : topics.slice(0, 14);
  const [W, step] = [920, 46];
  const { left, right, H } = useMemo(() => {
    const place = (role) => {
      const nodes = new Map();
      shown.forEach((t, i) => t.ends.filter((e) => e.role === role).forEach((e) => { const key = `${e.node} ${e.file}`; if (!nodes.has(key)) nodes.set(key, { key, name: e.node, file: e.file, rows: [], ends: [] }); nodes.get(key).rows.push(i); nodes.get(key).ends.push([i, e]); }));
      const sorted = [...nodes.values()].map((n) => ({ ...n, y: n.rows.reduce((a, b) => a + b, 0) / n.rows.length })).sort((a, b) => a.y - b.y);
      let last = -1;
      sorted.forEach((n) => { n.y = Math.max(n.y, last + 1); last = n.y; });
      return sorted;
    };
    const [l, r] = [place('sends'), place('listens')];
    const rows = Math.max(shown.length, ...[...l, ...r].map((n) => n.y + 1));
    return { left: l, right: r, H: rows * step + 10 };
  }, [shown]);
  const y = (row) => row * step + step / 2 + 5;
  const cut = (s, n) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
  const dim = (on) => (lit === null || on ? 1 : 0.2);
  const node = (n, x) => (
    <g key={`${x}${n.key}`} opacity={dim(lit === n.name || n.rows.includes(lit))} className="cursor-pointer" onMouseEnter={() => onLit(n.name)} onMouseLeave={() => onLit(null)} onClick={() => onOpen(n.file, n.ends[0][1].line)}>
      <rect x={x} y={y(n.y) - 14} width="210" height="28" rx="7" fill="#1f1f23" stroke="#52525b" /><text x={x + 105} y={y(n.y) + 4} textAnchor="middle" fontSize="12.5" fill="#fafafa">{cut(n.name, 28)}<title>{`${n.name}, ${n.file}`}</title></text></g>);
  const wire = (n, x, to) => n.ends.map(([row, e], k) => { const [a, b] = [y(n.y), y(row)]; return <path key={`${n.key}${k}${x}`} d={`M${x},${a} C${(x + to) / 2},${a} ${(x + to) / 2},${b} ${to},${b}`} fill="none" stroke={e.quality === 'best effort' ? '#c98500' : '#71717a'} strokeWidth={lit !== null && (lit === n.name || lit === row) ? 2.4 : 1.4} strokeDasharray={e.quality === 'best effort' ? '5 4' : undefined} opacity={dim(lit === n.name || lit === row)} />; });
  const loose = shown.some((t) => t.ends.some((e) => e.quality === 'best effort'));
  return (
    <div className="overflow-x-auto">
      <svg viewBox={`0 0 ${W} ${H}`} style={{ minWidth: 640 }} className="block w-full" role="img" aria-label={`${shown.length} topics with their senders and listeners`}>
        {left.map((n) => wire(n, 211, 330))}
        {right.map((n) => wire(n, W - 211, W - 330))}
        {left.map((n) => node(n, 1))}
        {right.map((n) => node(n, W - 211))}
        {shown.map((t, i) => { const near = lit === i || [...left, ...right].some((n) => n.name === lit && n.rows.includes(i)); const lonely = new Set(t.ends.map((e) => e.role)).size < 2; return (
          <g key={t.name} opacity={dim(near)} className="cursor-pointer" onMouseEnter={() => onLit(i)} onMouseLeave={() => onLit(null)} onClick={() => onOpen(t.ends[0].file, t.ends[0].line)}>
            <rect x="330" y={y(i) - 18} width={W - 660} height="36" rx="18" fill="#141416" stroke={lonely ? '#52525b' : '#ea580c'} strokeDasharray={lonely ? '3 3' : undefined} />
            <text x={W / 2} y={y(i) - 1} textAnchor="middle" fontSize="12.5" fill="#fafafa" fontFamily="ui-monospace, monospace">{cut(t.name, 32)}<title>{t.name}</title></text>
            <text x={W / 2} y={y(i) + 12} textAnchor="middle" fontSize="10" fill="#a1a1aa">{cut(t.types.join(' or ') || 'type not clear', 40)}</text></g>); })}
      </svg>
      <p className="mt-2 text-xs text-faint">A dashed frame means that the other side is not in this project.{loose && ' A dashed yellow line sends without a guarantee (best effort).'}</p>
      {topics.length > shown.length && <button type="button" className="link mt-2 text-sm" onClick={() => setAll(true)}>Show {topics.length - shown.length} more</button>}
    </div>
  );
}

// ---- circuits ------------------------------------------------------------------------------------------

function Circuits({ circuits, isNew }) {
  const [at, setAt] = useState(0);
  const c = circuits[Math.min(at, circuits.length - 1)];
  return (
    <section aria-label="Circuits" className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div><h2 className="flex items-center gap-2 text-xl font-semibold"><CircuitBoard size={19} className="text-brand-ink" aria-hidden />The circuit</h2>
          <p className="mt-1 max-w-3xl text-sm text-soft">{isNew ? 'Parts of the drawing. R1 and R2 are the names printed on the board, the value says which part to buy.' : 'Parts from the KiCad files, grouped by value. Connections are not read.'}</p></div>
        {circuits.length > 1 && <Pick label="Drawing" value={at} onChange={setAt} options={circuits.map((x) => x.file)} />}
      </div>
      <Panel title={c.name} note={`${c.count} parts, ${c.file}`}>
        <div className="max-h-[30rem] overflow-auto"><table className="w-full text-left text-sm"><thead className="sticky top-0 bg-card text-xs text-faint"><tr><th className="py-2 pr-4 font-normal">How many</th><th className="pr-4 font-normal">What</th><th className="pr-4 font-normal">Value</th><th className="font-normal">On the board</th></tr></thead>
          <tbody>{c.parts.map((p, i) => <tr key={i} className="border-t border-line align-baseline"><td className="py-1.5 pr-4 tabular-nums">{p.count}</td><td className="pr-4 text-soft">{p.kind}</td><td className="break-all pr-4 font-mono text-[13px]">{p.value}</td><td className="text-xs text-faint">{p.names.join(', ')}</td></tr>)}</tbody></table></div>
      </Panel>
    </section>
  );
}
