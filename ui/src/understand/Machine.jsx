import React, { useState } from 'react';
import { AlertTriangle, ArrowRight, CornerDownRight, Eye, Hand, Megaphone, MessageSquare, Move, Repeat, Split, Timer } from 'lucide-react';
import { cx } from '../coding/ui';

const cap = (s) => s && s[0].toUpperCase() + s.slice(1);
const where = { left: 'left', right: 'right', turned: 'on a servo', front: 'ahead' };
/** What people call a part. */
export function partName(p, all = []) {
  if (p.kind === 'motor') return p.side ? `${cap(p.side)} motor` : `Motor ${p.name}`;
  if (p.kind === 'sonar') return `Distance sensor${p.side && p.side !== 'front' ? `, ${where[p.side]}` : ''}`;
  if (p.kind === 'eye') { const eyes = all.filter((x) => x.kind === 'eye'); return `Floor sensor${p.side ? `, ${p.far ? 'far ' : ''}${p.side}` : eyes.length > 1 ? ` ${eyes.indexOf(p) + 1}` : ''}`; }
  if (p.kind === 'servo') return `Servo ${p.name}`;
  return p.name && !p.what.toLowerCase().includes(p.name.toLowerCase()) ? `${p.what} (${p.name})` : p.what;
}
const ROLE = { a: 'direction', b: 'direction', speed: 'speed', brake: 'brake', trig: 'trigger', echo: 'echo', signal: '', port: 'socket' };
const pinsOf = (p) => Object.entries(p.pins).filter(([, v]) => v !== null && v !== undefined);
const pinText = (p) => (p.how === 'port' ? `socket M${p.pins.port}` : `${pinsOf(p).length > 1 ? 'pins' : 'pin'} ${pinsOf(p).map(([, v]) => v).join(', ')}`);
export const FEELS = new Set(['sonar', 'eye', 'button', 'joystick', 'knob', 'light', 'soil', 'water', 'flame', 'gas', 'motion', 'battery', 'temperature', 'analog', 'input']);
const feels = (p) => FEELS.has(p.kind) || (p.kind === 'library' && /sensor|receiver|reader|encoder|serial|bus/i.test(p.what));

/** Sensors on the left, the board in the middle, motors and lights on the right, each with its wires. */
export function Wiring({ machine, board, onOpen, isNew }) {
  const [lit, setLit] = useState(null);
  const sides = [machine.parts.filter(feels), machine.parts.filter((p) => !feels(p))];
  const rows = Math.max(1, ...sides.map((s) => s.length));
  const [W, step, top] = [640, 50, 34];
  const H = top + rows * step + 6;
  const y = (list, i) => top + ((rows - list.length) * step) / 2 + i * step + step / 2;
  const middle = Math.min(H - top, Math.max(96, rows * step * 0.8));
  const box = top + (H - top - middle) / 2;
  const on = lit !== null && machine.parts[lit];
  const draw = (list, left) => list.map((p, i) => {
    const at = y(list, i);
    const k = machine.parts.indexOf(p);
    const colour = left ? '#3987e5' : '#d95926';
    const [x1, x2] = left ? [198, 258] : [442, 382];
    const to = box + 14 + ((middle - 28) * (i + 0.5)) / list.length;
    return (
      <g key={k} className="cursor-pointer" opacity={lit === null || lit === k ? 1 : 0.35} onMouseEnter={() => setLit(k)} onMouseLeave={() => setLit(null)} onClick={() => onOpen(p.file, p.line)}>
        <path d={`M${x1},${at} C${(x1 + x2) / 2},${at} ${(x1 + x2) / 2},${to} ${x2},${to}`} fill="none" stroke={colour} strokeWidth={lit === k ? 2.6 : 1.7} />
        <rect x={left ? 2 : 442} y={at - 20} width="196" height="40" rx="8" fill="#1f1f23" stroke={lit === k ? colour : '#3f3f46'} />
        <text x={left ? 13 : 453} y={at - 3} fontSize="13.5" fill="#fafafa">{partName(p, machine.parts).slice(0, 27)}</text>
        <text x={left ? 13 : 453} y={at + 13} fontSize="12" fill="#a1a1aa">{pinText(p)}</text>
        <title>{`${partName(p, machine.parts)}, ${p.file}:${p.line}`}</title>
      </g>);
  });
  return (
    <div>
      <div className="overflow-x-auto"><svg viewBox={`0 0 ${W} ${H}`} style={{ minWidth: 520 }} className="block w-full" role="img" aria-label={`What is connected: ${machine.parts.map((p) => `${partName(p, machine.parts)} on ${pinText(p)}`).join('; ')}`}>
        {[[100, 'What it feels'], [320, 'The board'], [540, 'What it moves and shows']].map(([x, t]) => <text key={t} x={x} y="16" textAnchor="middle" fontSize="12.5" fill="#a1a1aa">{t}</text>)}
        <rect x="258" y={box} width="124" height={middle} rx="12" fill="#0f3d34" stroke="#199e70" />
        <text x="320" y={box + middle / 2 + 1} textAnchor="middle" fontSize="13.5" fill="#fafafa">{board}</text>
        <text x="320" y={box + middle / 2 + 19} textAnchor="middle" fontSize="11.5" fill="#a7f3d0">runs the program</text>
        {draw(sides[0], true)}{draw(sides[1], false)}
        {!sides[0].length && <text x="100" y={H / 2 + 14} textAnchor="middle" fontSize="12.5" fill="#71717a">Nothing. It drives blind.</text>}
      </svg></div>
      <p className="mt-3 min-h-[2.6rem] text-sm text-soft" aria-live="polite">{on ? <><span className="text-ink">{partName(on, machine.parts)}: </span>{on.how === 'port' ? `socket M${on.pins.port} of the motor board` : pinsOf(on).map(([k, v]) => `pin ${v}${ROLE[k] ? ` is ${ROLE[k]}` : ''}${on.kind === 'library' && k !== 'signal' && !/^\d/.test(k) ? ` (${k})` : ''}`).join(', ')}.{on.why ? ` ${on.side ? `We know that it is the ${on.side} one ${on.why}.` : ''}` : ''}</>
        : isNew ? 'Point at a part to see its wires. Select it to see the line that names it.' : 'Pins grouped by how the code drives them: complementary pins are an H-bridge channel, trigger and echo a sonar.'}</p>
    </div>
  );
}

const ICONS = { sense: Eye, move: Move, act: Hand, wait: Timer, say: MessageSquare, choice: Split, repeat: Repeat, call: CornerDownRight };
const TONE = { sense: 'text-sky-400', move: 'text-orange-400', act: 'text-violet-400', wait: 'text-faint', say: 'text-faint', choice: 'text-emerald-400', repeat: 'text-emerald-400', call: 'text-soft' };
export const linesIn = (steps) => new Set(steps.flatMap(function walk(s) { return [s.line, ...(s.do || []).flatMap(walk), ...(s.options || []).flatMap((o) => [o.line, ...o.do.flatMap(walk)])]; }));
const holds = (s, line) => s.line === line || (s.do || []).some((x) => holds(x, line)) || (s.options || []).some((o) => o.line === line || o.do.some((x) => holds(x, line)));

/** One round of the loop as a list of steps. `line` is where a running program is. */
export function Rounds({ steps, line, onOpen, deep = 0 }) {
  return (
    <ol className={cx('space-y-0.5', deep > 0 && 'ml-2 border-l border-line pl-3')}>
      {steps.map((s, i) => <Step key={i} s={s} line={line} onOpen={onOpen} deep={deep} />)}
    </ol>
  );
}
function Step({ s, line, onOpen, deep }) {
  const Icon = ICONS[s.kind] || Megaphone;
  const here = line > 0 && s.line === line;
  const open = () => onOpen(s.file, s.line);
  if (s.kind === 'choice') return (
    <li><ul className="space-y-1">{s.options.map((o, i) => { const now = line > 0 && (o.line === line || o.do.some((x) => holds(x, line))); return (
      <li key={i}><button type="button" onClick={() => onOpen(s.file, o.line)} className={cx('flex w-full items-start gap-2 rounded-md px-1.5 py-1 text-left text-sm hover:bg-sunk', now && 'bg-emerald-500/10')}><Split size={14} className={cx('mt-1 shrink-0', TONE.choice)} aria-hidden /><span className="min-w-0 break-words"><span className="text-soft">{o.when ? (i ? 'or if ' : 'if ') : 'otherwise'}</span>{o.when}</span></button>
        {o.do.length ? <Rounds steps={o.do} line={line} onOpen={onOpen} deep={deep + 1} /> : <p className="ml-8 text-xs text-faint">nothing that you can see</p>}</li>); })}</ul></li>);
  return (
    <li>
      <button type="button" onClick={open} aria-current={here || undefined} className={cx('flex w-full items-start gap-2 rounded-md px-1.5 py-1 text-left text-sm hover:bg-sunk', here && 'bg-brand/20', ['wait', 'say'].includes(s.kind) && !here && 'text-soft')}>
        <Icon size={14} className={cx('mt-1 shrink-0', TONE[s.kind])} aria-hidden />
        <span className="min-w-0 break-words">{s.text}{s.name && s.kind !== 'call' && <span className="ml-1.5 font-mono text-xs text-faint">{s.name}()</span>}{s.odd && <span className="mt-0.5 flex items-start gap-1.5 text-xs text-warn"><AlertTriangle size={13} className="mt-0.5 shrink-0" aria-hidden />{s.odd}</span>}</span>
      </button>
      {s.do?.length > 0 && <Rounds steps={s.do} line={line} onOpen={onOpen} deep={deep + 1} />}
    </li>);
}

export const canRun = (p) => p.kind === 'arduino' && !!p.main;
export const RunLink = ({ id, program, children = 'Run it in the lab', className }) => <a href={`#/lab/run/${id}${program.root ? `?program=${encodeURIComponent(program.root)}` : ''}`} className={cx('inline-flex shrink-0 items-center gap-2 rounded-lg bg-brand px-3.5 py-2 text-sm font-medium text-on-brand hover:opacity-90', className)}>{children}<ArrowRight size={15} aria-hidden /></a>;
