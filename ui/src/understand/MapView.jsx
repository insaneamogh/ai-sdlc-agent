import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { ChevronsDownUp, Database, Folder, Maximize2, Minus, Plus, Search, X } from 'lucide-react';
import { Button, cx, ErrorNote, Input, Segmented } from '../coding/ui';
import api from './api';
import FilePanel from './FilePanel';
import { bounds, columns, galaxy, PILL } from './layout';
import { base, Dot, folderOf, LAYERS } from './parts';

const MANY = 130; // more files than this start as closed folders
const HOW = { calls: 'calls', imports: 'imports', extends: 'builds on', requests: 'sends requests to', loads: 'loads', runs: 'runs', stores: 'keeps data in' };
const WAVES = ['#fdba74', '#f97316', '#c2560c', '#8f4310']; // distance from the change, near to far

const cut = (text, n) => (text.length > n ? `${text.slice(0, n - 1)}…` : text);

/** The files, tables and closed folders to draw, and the links between them. */
function useScene(map, shown, open) {
  return useMemo(() => {
    const files = map.files.filter((f) => shown.has(f.layer));
    const closed = files.length > MANY;
    const home = new Map();
    const nodes = new Map();
    files.forEach((f) => {
      const folder = folderOf(f.path);
      const key = `${f.layer}:${folder}`;
      const group = closed && !open.has(key) && files.filter((x) => x.layer === f.layer && folderOf(x.path) === folder).length > 1;
      if (group) {
        const id = `g:${key}`;
        if (!nodes.has(id)) nodes.set(id, { id, group: key, layer: f.layer, path: folder || '/', parent: folderOf(folder) || '/', files: [] });
        nodes.get(id).files.push(f);
        home.set(f.id, id);
      } else {
        nodes.set(f.id, { ...f });
        home.set(f.id, f.id);
      }
    });
    const links = new Map();
    const add = (a, b, kind, sure) => {
      if (a === undefined || b === undefined || a === b) return;
      const key = `${a}>${b}`;
      const was = links.get(key);
      if (was) { was.n += 1; was.sure = was.sure || sure; } else links.set(key, { key, a, b, kind, sure, n: 1 });
    };
    map.links.forEach(([a, b, kind, sure]) => add(home.get(a), home.get(b), kind, sure));
    if (shown.has('data')) {
      const byPath = new Map(files.map((f) => [f.path, f.id]));
      map.tables.forEach((t) => {
        const id = `t:${t.name}`;
        nodes.set(id, { id, table: t, layer: 'data', path: t.name });
        t.users.forEach((u) => add(home.get(byPath.get(u)), id, 'stores', true));
      });
    }
    return { nodes: [...nodes.values()], links: [...links.values()], home, closed };
  }, [map, shown, open]);
}

/** Moves things from where they were to where they should be. */
function useMoving(target) {
  const [now, setNow] = useState(target);
  const last = useRef(target);
  useLayoutEffect(() => {
    const from = last.current;
    if (from === target) return undefined;
    if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) { last.current = target; setNow(target); return undefined; }
    const begin = performance.now();
    let frame;
    const step = (time) => {
      const t = Math.min(1, (time - begin) / 550);
      const e = 1 - (1 - t) ** 3;
      const spot = {};
      Object.entries(target.spot).forEach(([id, p]) => { const o = from.spot[id] || p; spot[id] = { x: o.x + (p.x - o.x) * e, y: o.y + (p.y - o.y) * e, r: p.r }; });
      last.current = t < 1 ? { ...target, spot } : target;
      setNow(last.current);
      if (t < 1) frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, [target]);
  return now;
}

export default function MapView({ id, data, file, line, onOpen, onClose, trail, onTrail, user, level, onTrace }) {
  const { map, findings } = data;
  const [shown, setShown] = useState(() => new Set(['ui', 'api', 'logic', 'data', 'setup'].filter((l) => map.files.some((f) => f.layer === l)).concat(map.files.every((f) => ['tests', 'docs'].includes(f.layer)) ? ['tests', 'docs'] : [])));
  const [open, setOpen] = useState(new Set());
  const [layout, setLayout] = useState('columns');
  const [hover, setHover] = useState(null);
  const [impact, setImpact] = useState(null);
  const [error, setError] = useState('');
  const [text, setText] = useState('');
  const scene = useScene(map, shown, open);
  const target = useMemo(() => (layout === 'columns' ? columns : galaxy)(scene.nodes, scene.links), [scene, layout]);
  const placed = useMoving(target);
  const frame = useRef(null);
  const [view, setView] = useState({ x: 0, y: 0, k: 1 });
  const drag = useRef(null);
  const counts = useMemo(() => map.files.reduce((c, f) => ({ ...c, [f.layer]: (c[f.layer] || 0) + 1 }), {}), [map]);
  const edited = useMemo(() => new Set((data.change?.steps || []).map((s) => s.file)), [data]);
  const wrong = useMemo(() => findings.reduce((c, f) => { if (f.severity !== 'low') c.set(f.file, (c.get(f.file) || 0) + 1); return c; }, new Map()), [findings]);
  const byPath = useMemo(() => new Map(map.files.map((f) => [f.path, f])), [map]);
  const homeOf = useCallback((path) => scene.home.get(byPath.get(path)?.id), [scene, byPath]);

  const fit = useCallback(() => {
    const box = frame.current?.getBoundingClientRect();
    if (!box?.width) return;
    const b = bounds(target.spot, target.boxes, target.regions);
    const k = Math.min(1.25, (box.width - 48) / b.w, (box.height - 110) / b.h);
    const wide = Math.max(k, box.width < 700 ? 0.55 : 0.34); // readable first; the rest is a drag away
    setView({ k: wide, x: wide > k ? 24 - b.x * wide : (box.width - b.w * wide) / 2 - b.x * wide, y: b.h * wide < box.height - 100 ? (box.height - 30 - b.h * wide) / 2 - b.y * wide + 20 : 62 - b.y * wide });
  }, [target]);
  useEffect(() => { fit(); }, [fit]);

  // Bring what was opened from another page into view, and make sure its layer is on.
  useEffect(() => {
    if (!file) return;
    const f = byPath.get(file);
    if (f && !shown.has(f.layer)) setShown((s) => new Set([...s, f.layer]));
  }, [file, byPath]);
  useEffect(() => { setImpact(null); setError(''); }, [file]);

  const zoom = useCallback((by, cx0, cy0) => setView((v) => {
    const box = frame.current.getBoundingClientRect();
    const px = cx0 ?? box.width / 2;
    const py = cy0 ?? box.height / 2;
    const k = Math.min(3, Math.max(0.08, v.k * by));
    return { k, x: px - ((px - v.x) * k) / v.k, y: py - ((py - v.y) * k) / v.k };
  }), []);
  useEffect(() => {
    const el = frame.current;
    const wheel = (e) => {
      e.preventDefault();
      const box = el.getBoundingClientRect();
      if (e.ctrlKey || e.metaKey || Math.abs(e.deltaY) >= 40 && !e.deltaX && !e.shiftKey) zoom(Math.exp(-Math.max(-60, Math.min(60, e.deltaY)) * (e.ctrlKey ? 0.012 : 0.004)), e.clientX - box.left, e.clientY - box.top);
      else setView((v) => ({ ...v, x: v.x - e.deltaX, y: v.y - e.deltaY }));
    };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, [zoom]);

  const fingers = useRef(new Map());
  const down = (e) => {
    fingers.current.set(e.pointerId, [e.clientX, e.clientY]);
    drag.current = { x: e.clientX, y: e.clientY, vx: view.x, vy: view.y, moved: false };
  };
  const move = (e) => {
    if (!fingers.current.has(e.pointerId) || !drag.current) return;
    const spread = () => { const [a, b] = [...fingers.current.values()]; return Math.hypot(a[0] - b[0], a[1] - b[1]); };
    if (fingers.current.size === 2) {
      const before = spread();
      fingers.current.set(e.pointerId, [e.clientX, e.clientY]);
      const box = frame.current.getBoundingClientRect();
      const [a, b] = [...fingers.current.values()];
      zoom(spread() / (before || 1), (a[0] + b[0]) / 2 - box.left, (a[1] + b[1]) / 2 - box.top);
      drag.current.moved = true;
      return;
    }
    const dx = e.clientX - drag.current.x;
    const dy = e.clientY - drag.current.y;
    if (!drag.current.moved && Math.hypot(dx, dy) < 4) return;
    drag.current.moved = true;
    setView((v) => ({ ...v, x: drag.current.vx + dx, y: drag.current.vy + dy }));
  };
  const up = (e) => { fingers.current.delete(e.pointerId); if (fingers.current.size) drag.current = { x: [...fingers.current.values()][0][0], y: [...fingers.current.values()][0][1], vx: view.x, vy: view.y, moved: true }; };

  const showImpact = async (what) => {
    setError('');
    if (!what) { setImpact(null); return; }
    try {
      const found = await api.impact(id, what);
      if (found.tests.length) setShown((s) => new Set([...s, 'tests']));
      setImpact(found);
    } catch (e) { setError(e.message); }
  };

  const selected = file ? homeOf(file) : null;
  const near = useMemo(() => {
    const centre = hover ?? selected;
    if (centre === null || centre === undefined || impact || trail) return null;
    const lit = new Set([centre]);
    scene.links.forEach((l) => { if (l.a === centre) lit.add(l.b); if (l.b === centre) lit.add(l.a); });
    return { centre, lit };
  }, [hover, selected, scene, impact, trail]);
  const waves = useMemo(() => {
    if (!impact) return null;
    const found = new Map([[homeOf(impact.target.file), 0]]);
    Object.entries(impact.files).forEach(([path, d]) => { const h = homeOf(path); if (h !== undefined) found.set(h, Math.min(d, found.get(h) ?? 9)); });
    return found;
  }, [impact, homeOf]);
  const steps = useMemo(() => {
    if (!trail) return null;
    const at = new Map();
    const pairs = new Set();
    let before = null;
    trail.steps.forEach((s) => {
      const h = s.kind === 'table' ? `t:${s.name}` : homeOf(s.file);
      if (h === undefined || h === before) return;
      if (!at.has(h)) at.set(h, at.size + 1);
      if (before !== null) pairs.add(`${before}>${h}`);
      before = h;
    });
    return { at, pairs };
  }, [trail, homeOf]);

  const pick = (n) => {
    if (drag.current?.moved) return;
    if (n.group) { setOpen((o) => new Set([...o, n.group])); setHover(null); } else if (n.table) onOpen(n.table.file, n.table.line); else onOpen(n.path);
  };
  const find = text.trim().toLowerCase();
  const hits = find ? map.files.filter((f) => f.path.toLowerCase().includes(find) || f.purpose.toLowerCase().includes(find)).sort((a, b) => base(b.path).toLowerCase().includes(find) - base(a.path).toLowerCase().includes(find)).slice(0, 8) : [];
  const about = hover !== null ? scene.nodes.find((n) => n.id === hover) : null;
  const spotOf = about && placed.spot[about.id];

  const linkLook = (l) => {
    if (steps) return steps.pairs.has(`${l.a}>${l.b}`) ? 'lit' : 'dim';
    if (waves) return waves.has(l.a) && waves.has(l.b) && waves.get(l.a) === waves.get(l.b) + 1 ? 'lit' : 'dim';
    if (near) return l.a === near.centre || l.b === near.centre ? 'lit' : 'dim';
    return '';
  };
  const layerOf = useMemo(() => new Map(scene.nodes.map((n) => [n.id, n.layer])), [scene]);
  const nodeDim = (n) => (steps ? !steps.at.has(n.id) : waves ? !waves.has(n.id) : near ? !near.lit.has(n.id) : false);

  return (
    <div className="flex h-full min-h-0 flex-col lg:flex-row">
      <div ref={frame} className="relative min-h-[22rem] min-w-0 flex-1 touch-none select-none overflow-hidden bg-[radial-gradient(circle_at_1px_1px,#27272a_1px,transparent_0)] [background-size:22px_22px]"
        onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up} onPointerLeave={(e) => { up(e); setHover(null); }}
        onClick={(e) => { if (!drag.current?.moved && e.target.tagName === 'svg') { onClose(); onTrail(null); setImpact(null); } }}>
        <svg className="h-full w-full cursor-grab active:cursor-grabbing" role="img" aria-label={`Map of ${map.files.length} files. Use the list on this page to go through them with the keyboard.`}>
          <g transform={`translate(${view.x},${view.y}) scale(${view.k})`}>
            {placed.regions.map((r) => (
              <g key={r.layer}>
                <rect x={r.x} y={r.y + 4} width={28} height={4} rx={2} fill={LAYERS[r.layer].color} />
                <text x={r.x} y={r.y + 26} className="fill-zinc-200 text-[15px] font-semibold">{LAYERS[r.layer].title}</text>
              </g>))}
            {placed.boxes.map((b) => (
              <g key={`${b.layer}${b.name}`}>
                <rect x={b.x} y={b.y} width={b.w} height={b.h} rx={10} fill="#131316" fillOpacity={0.88} stroke="#27272a" />
                <text x={b.x + 12} y={b.y + 17} className="fill-zinc-500 text-[11px]">{cut(b.name, 30)}</text>
              </g>))}
            {[...scene.links].sort((a, b) => (linkLook(a) === 'lit') - (linkLook(b) === 'lit')).map((l) => {
              const a = placed.spot[l.a];
              const b = placed.spot[l.b];
              if (!a || !b) return null;
              const look = linkLook(l);
              const from = layerOf.get(l.a);
              return <Link key={l.key} a={a} b={b} color={LAYERS[from]?.color} look={look} sure={l.sure} heavy={Math.min(3, 1 + l.n / 6)} round={layout === 'galaxy'} />;
            })}
            {scene.nodes.map((n) => placed.spot[n.id] && (
              <Node key={n.id} n={n} p={placed.spot[n.id]} dim={nodeDim(n)} picked={n.id === selected} edited={n.group ? n.files.some((f) => edited.has(f.path)) : edited.has(n.path)} wrong={n.group ? 0 : wrong.get(n.path)} wave={waves?.get(n.id)} step={steps?.at.get(n.id)} big={near?.lit.has(n.id)} onHover={setHover} onPick={pick} />))}
          </g>
        </svg>

        <div className="absolute inset-x-3 top-3 flex flex-wrap items-start gap-2" onPointerDown={(e) => e.stopPropagation()}>
          <div className="relative w-56">
            <Search size={14} className="pointer-events-none absolute left-2.5 top-3 text-faint" aria-hidden />
            <Input aria-label="Find a file" placeholder="Find a file" value={text} onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && hits[0]) { onOpen(hits[0].path); setText(''); } }} className="!bg-card !py-2 !pl-8" />
            {hits.length > 0 && (
              <ul className="panel absolute inset-x-0 top-full z-20 mt-1 w-80 max-w-[80vw] p-1 shadow-xl">
                {hits.map((f) => <li key={f.path}><button type="button" onClick={() => { onOpen(f.path); setText(''); }} className="flex w-full items-center gap-2 rounded-lg px-2 py-1.5 text-left hover:bg-sunk"><Dot layer={f.layer} /><span className="min-w-0"><span className="block truncate text-sm">{base(f.path)}</span><span className="block truncate text-xs text-faint">{f.path}</span></span></button></li>)}
              </ul>)}
          </div>
          <div className="flex flex-wrap gap-1" role="group" aria-label="Layers to show">
            {Object.entries(LAYERS).filter(([key]) => counts[key]).map(([key, l]) => (
              <button key={key} type="button" aria-pressed={shown.has(key)} title={l.hint} onClick={() => setShown((s) => { const next = new Set(s); if (next.has(key)) next.delete(key); else next.add(key); return next; })}
                className={cx('inline-flex items-center gap-1.5 rounded-lg border border-line bg-card px-2.5 py-2 text-xs', shown.has(key) ? 'text-ink' : 'text-faint opacity-60')}><Dot layer={key} />{l.title}<span className="text-faint">{counts[key]}</span></button>))}
          </div>
        </div>
        <div className="absolute bottom-3 left-3 flex items-center gap-2" onPointerDown={(e) => e.stopPropagation()}>
          <Segmented label="Arrangement" value={layout} onChange={setLayout} options={[{ value: 'columns', label: 'By layer' }, { value: 'galaxy', label: 'By connection' }]} />
          {edited.size > 0 && <span className="inline-flex items-center gap-1.5 rounded-lg border border-line bg-card px-2.5 py-2 text-xs text-soft"><span className="h-3 w-3 rounded-[3px] border-2 border-orange-400" />In this change</span>}
          {scene.closed && open.size > 0 && <Button icon={ChevronsDownUp} onClick={() => setOpen(new Set())}>Close folders</Button>}
        </div>
        <div className="absolute bottom-3 right-3 flex flex-col overflow-hidden rounded-lg border border-line bg-card" onPointerDown={(e) => e.stopPropagation()}>
          {[[Plus, 'Zoom in', () => zoom(1.3)], [Minus, 'Zoom out', () => zoom(1 / 1.3)], [Maximize2, 'Show everything', fit]].map(([Icon, label, act]) => <button key={label} type="button" aria-label={label} title={label} onClick={act} className="p-2.5 text-soft hover:bg-sunk hover:text-ink"><Icon size={15} /></button>)}
        </div>

        {(trail || impact) && (
          <div className="absolute left-1/2 top-28 z-10 flex max-w-[90%] -translate-x-1/2 items-center gap-3 rounded-full border border-brand/60 bg-card py-1.5 pl-4 pr-2 text-sm shadow-xl sm:top-16" onPointerDown={(e) => e.stopPropagation()}>
            <span className="truncate">{trail ? <>The way of <b>{trail.title}</b></> : <>What may break when <b>{impact.target.name}</b> changes: {Object.keys(impact.files).length} {Object.keys(impact.files).length === 1 ? 'file' : 'files'}</>}</span>
            {impact && Object.keys(impact.files).length > 0 && <span className="hidden items-center gap-1 text-xs text-faint sm:flex">near {WAVES.slice(0, 3).map((c) => <span key={c} className="h-2.5 w-4 rounded-sm" style={{ background: c }} />)} far</span>}
            <button type="button" aria-label="Close" onClick={() => { onTrail(null); setImpact(null); }} className="rounded-full p-1 text-soft hover:bg-sunk hover:text-ink"><X size={15} /></button>
          </div>)}
        {error && <div className="absolute inset-x-3 top-28 z-10 mx-auto max-w-md bg-page"><ErrorNote>{error}</ErrorNote></div>}
        {about && spotOf && <Tip n={about} x={spotOf.x * view.k + view.x} y={spotOf.y * view.k + view.y} k={view.k} r={spotOf.r} box={frame.current} links={scene.links} nodes={scene.nodes} wrong={wrong.get(about.path)} />}
      </div>
      {file && <FilePanel key={file} id={id} path={file} line={line} meta={byPath.get(file)} findings={findings} impact={impact} onImpact={showImpact} onOpen={onOpen} onClose={onClose} onTrail={onTrail} user={user} level={level} />}
    </div>
  );
}

const Link = React.memo(function Link({ a, b, color, look, sure, heavy, round }) {
  let path;
  if (round) {
    const mx = (a.x + b.x) / 2 + (b.y - a.y) * 0.12;
    const my = (a.y + b.y) / 2 - (b.x - a.x) * 0.12;
    path = `M${a.x},${a.y}Q${mx},${my} ${b.x},${b.y}`;
  } else {
    const side = PILL.w / 2;
    const same = Math.abs(a.x - b.x) < PILL.w;
    const right = b.x > a.x;
    const ax = a.x + (same || right ? side : -side);
    const bx = b.x + (same ? side : right ? -side : side);
    const bend = same ? 34 + Math.min(60, Math.abs(a.y - b.y) / 8) : Math.max(36, Math.abs(bx - ax) / 2.2);
    path = `M${ax},${a.y}C${ax + (same || right ? bend : -bend)},${a.y} ${bx + (same ? bend : right ? -bend : bend)},${b.y} ${bx},${b.y}`;
  }
  return <path d={path} className={cx('map-link', look === 'lit' && 'lit')} stroke={look === 'lit' ? color : look === 'dim' ? '#3f3f46' : color} strokeWidth={look === 'lit' ? 2 : heavy} strokeOpacity={look === 'lit' ? 0.95 : look === 'dim' ? 0.12 : 0.3} strokeDasharray={!sure && look !== 'lit' ? '2 4' : undefined} />;
});

const Node = React.memo(function Node({ n, p, dim, picked, edited, wrong, wave, step, big, onHover, onPick }) {
  const color = wave > 0 ? WAVES[Math.min(wave, 4) - 1] : LAYERS[n.layer].color;
  const label = n.table ? n.path : n.group ? n.path : base(n.path);
  const events = { onPointerEnter: () => onHover(n.id), onPointerLeave: () => onHover(null), onClick: () => onPick(n), style: { cursor: 'pointer' }, opacity: dim ? 0.22 : 1 };
  if (p.r) {
    return (
      <g transform={`translate(${p.x},${p.y})`} {...events}>
        <circle r={Math.max(p.r, 12)} fill="transparent" />
        <circle r={p.r} fill={color} stroke={picked || wave === 0 ? '#fafafa' : edited ? '#fb923c' : '#09090b'} strokeWidth={picked || wave === 0 ? 2.5 : 2} strokeDasharray={n.group ? '3 2' : undefined} />
        {(p.r > 12 || big || picked || step || wave !== undefined) && <text y={p.r + 13} textAnchor="middle" className="pointer-events-none fill-zinc-300 text-[11px]" style={{ paintOrder: 'stroke', stroke: '#09090b', strokeWidth: 3 }}>{cut(label, 26)}</text>}
        {step && <Badge x={p.r} y={-p.r} text={step} />}
      </g>);
  }
  return (
    <g transform={`translate(${p.x - PILL.w / 2},${p.y - PILL.h / 2})`} {...events}>
      <rect width={PILL.w} height={PILL.h} rx={7} fill={picked ? '#3f3f46' : '#1f1f23'} stroke={picked || wave === 0 ? '#fafafa' : wave > 0 ? color : edited ? '#fb923c' : '#323238'} strokeWidth={picked || wave === 0 ? 1.8 : wave > 0 ? 1.6 : 1} />
      <rect width={5} height={PILL.h} rx={2.5} fill={color} />
      {n.group && <Folder x={12} y={7} size={14} className="text-zinc-400" />}
      {n.table && <Database x={12} y={7} size={14} className="text-zinc-400" />}
      <text x={n.group || n.table ? 32 : 13} y={18.5} className="fill-zinc-100 text-[12px]">{cut(label, n.group ? 16 : wrong ? 20 : 23)}</text>
      {n.group && <text x={PILL.w - 9} y={18.5} textAnchor="end" className="fill-zinc-500 text-[11px]">{n.files.length} files</text>}
      {wrong > 0 && <><circle cx={PILL.w - 14} cy={14} r={8} fill="#fbbf24" fillOpacity={0.18} /><text x={PILL.w - 14} y={17.5} textAnchor="middle" className="fill-amber-300 text-[10px] font-semibold">{wrong}</text></>}
      {step && <Badge x={PILL.w} y={0} text={step} />}
      {wave > 0 && <Badge x={PILL.w} y={0} text={wave} color={color} />}
    </g>
  );
});

const Badge = ({ x, y, text, color = '#c2410c' }) => <g transform={`translate(${x},${y})`}><circle r={9} fill={color} stroke="#09090b" strokeWidth={2} /><text y={3.5} textAnchor="middle" className="fill-white text-[10px] font-bold">{text}</text></g>;

function Tip({ n, x, y, k, r, box, links, nodes, wrong }) {
  const w = 300;
  const half = (r ? r + 8 : PILL.w / 2) * k;
  const width = box?.clientWidth || 800;
  const height = box?.clientHeight || 600;
  const left = x + half + 12 + w < width ? x + half + 12 : Math.max(8, x - half - 12 - w);
  const name = Object.fromEntries(nodes.map((m) => [m.id, m.group ? `${m.path}/` : base(m.path)]));
  const uses = links.filter((l) => l.a === n.id);
  const users = links.filter((l) => l.b === n.id);
  const words = (list, end) => list.slice(0, 3).map((l) => name[l[end]]).join(', ') + (list.length > 3 ? ` and ${list.length - 3} more` : '');
  return (
    <div role="tooltip" className="panel arrive pointer-events-none absolute z-20 p-3.5 text-sm shadow-2xl" style={{ width: w, left, ...(y > height * 0.55 ? { bottom: Math.max(8, height - y - 30) } : { top: Math.max(8, y - 30) }) }}>
      <p className="flex items-center gap-2 text-xs text-soft"><Dot layer={n.layer} />{n.table ? `A ${n.table.kind} in the database` : LAYERS[n.layer].title}</p>
      <p className="mt-1 break-all font-mono text-[13px] font-semibold">{n.group ? `${n.path}/` : n.table ? n.path : base(n.path)}</p>
      <p className="mt-1.5 leading-snug text-soft">{n.group ? `A folder with ${n.files.length} files: ${n.files.slice(0, 4).map((f) => base(f.path)).join(', ')}${n.files.length > 4 ? ' and more' : ''}. Click to open it.` : n.table ? `Defined in ${n.table.file}, used in ${n.table.users.length} ${n.table.users.length === 1 ? 'file' : 'files'}.` : n.purpose}</p>
      <dl className="mt-2 space-y-1 border-t border-line pt-2 text-xs">
        {uses.length > 0 && <div><dt className="inline text-faint">{new Set(uses.map((l) => l.kind)).size === 1 ? HOW[uses[0].kind].replace(/^\w/, (c) => c.toUpperCase()) : 'Uses'} </dt><dd className="inline break-words">{words(uses, 'b')}</dd></div>}
        {users.length > 0 && <div><dt className="inline text-faint">Used by </dt><dd className="inline break-words">{words(users, 'a')}</dd></div>}
        {!uses.length && !users.length && <div className="text-faint">No connection to the other files shown</div>}
        {!n.group && !n.table && <div className="text-faint">{n.language}, {n.lines} lines{n.symbols ? `, ${n.symbols} functions and classes` : ''}</div>}
        {wrong > 0 && <div className="text-warn">{wrong} {wrong === 1 ? 'finding' : 'findings'} to look at</div>}
      </dl>
    </div>
  );
}
