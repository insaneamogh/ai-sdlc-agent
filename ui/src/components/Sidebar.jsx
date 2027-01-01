import React, { useEffect, useState } from 'react';
import { ArrowLeftRight, Bot, CircuitBoard, Code2, FileSearch, Footprints, GraduationCap, Home as HomeIcon, Layers, Loader2, Menu, LogOut, Play, Plug, Plus, Ruler, Settings as SettingsIcon, Settings2, Ticket, Usb } from 'lucide-react';
import { listRuns } from '../api';
import api from '../coding/api';
import { ago, cx, isActive, Status } from '../coding/ui';
import understand from '../understand/api';
import { RunBadge } from './ui';

const item = (on) => cx('flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm', on ? 'bg-zinc-800 text-zinc-100' : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100');

const under = (place) => (path) => path.split('?')[0].startsWith(place);
// Address, icon, name, short name for phones, and when it is the current page (default: when the address is the same).
export const SOFTWARE = [['/', Footprints, 'Explain', 'Explain'], ['/code', Code2, 'Build with an agent', 'Build'], ['/tickets', Ticket, 'Tickets and reviews', 'Tickets'], ['/agents', Plug, 'My agents', 'Agents'], ['/settings', SettingsIcon, 'Settings']];
export const LAB = [
  ['/lab', HomeIcon, 'Start', 'Start', (p) => p.split('?')[0] === '/lab'], ['/lab/learn', GraduationCap, 'Learning path', 'Learn', under('/lab/learn')], ['/lab/robots/rover', Bot, 'Robots', 'Robots', under('/lab/robots')], ['/lab/run', Play, 'Run a real program', 'Run', under('/lab/run')], ['/lab/bench', CircuitBoard, 'Electronics bench', 'Bench', under('/lab/bench')],
  ['/lab/how', Settings2, 'How parts work', 'Parts', under('/lab/how')], ['/lab/design', Ruler, 'Design a robot', 'Design', under('/lab/design')], ['/lab/repos', FileSearch, 'Hardware projects', 'Projects', (p) => /^\/(lab\/repos|explain\/)/.test(p)], ['/lab/connect', Usb, 'Real devices', 'Devices', under('/lab/connect')],
];

/** Projects that were opened from the lab stay in the lab. */
export const labProjects = () => { try { return JSON.parse(localStorage.getItem('lab.projects') || '[]'); } catch { return []; } };
export const isLab = (path) => /^\/lab([/?]|$)/.test(path) || labProjects().includes(path.match(/^\/explain\/(\w+)/)?.[1]);
const last = { software: '/', lab: '/lab' }; // where each half was left, so that switching does not lose the place
/** The name of the app switches between its two halves, software and robots. */
export function Logo({ path, compact }) {
  const lab = isLab(path);
  useEffect(() => { if (path !== '/welcome') last[lab ? 'lab' : 'software'] = path; }, [path, lab]);
  const Icon = lab ? Bot : Layers;
  const other = lab ? 'AI SDLC Agent, for software' : 'AI Robotics Lab';
  return (
    <button type="button" onClick={() => { window.location.hash = last[lab ? 'software' : 'lab']; }} aria-label={`${lab ? 'AI Robotics Lab' : 'AI SDLC Agent'}. Switch to ${other}`} title={`Switch to ${other}`}
      className={cx('group flex shrink-0 items-center gap-2.5 text-left font-semibold', !compact && 'h-16 w-full px-4 hover:bg-zinc-900')}>
      <span className="rounded-lg bg-gradient-to-br from-orange-500 to-orange-700 p-1.5"><Icon size={17} aria-hidden /></span>
      {!compact && <><span className="flex-1">{lab ? 'AI Robotics Lab' : 'AI SDLC Agent'}</span><ArrowLeftRight size={15} className="text-faint group-hover:text-ink" aria-hidden /></>}
    </button>);
}

export function PageMenu({ path, tab }) {
  const pages = isLab(path) ? LAB : SOFTWARE;
  const active = pages.find(([to, , , , is]) => is ? is(path) : (tab || path) === to);
  return (
    <nav aria-label="Main" className="mr-auto text-sm">
      <details onKeyDown={e => { if (e.key === 'Escape') e.currentTarget.open = false; }}>
        <summary className="flex cursor-pointer items-center gap-2 rounded-lg bg-zinc-800 px-3 py-2 text-zinc-100">
          <Menu size={16} aria-hidden />{active?.[3] || active?.[2] || 'Menu'}
        </summary>
        <div className="absolute inset-x-0 top-full max-h-[calc(100dvh-3.5rem)] overflow-y-auto border-b border-line bg-zinc-950 p-3">
          {pages.map(([to, Icon, name]) => <a key={to} href={`#${to}`} className={item(active?.[0] === to)}
            aria-current={active?.[0] === to ? 'page' : undefined} onClick={e => { e.currentTarget.closest('details').open = false; }}>
            <Icon size={16} aria-hidden />{name}
          </a>)}
        </div>
      </details>
    </nav>);
}

const KINDS = {
  '/code': { name: 'sessions', add: 'New session', list: () => api.recent(), busy: (r) => isActive(r.status), to: (r) => `/sessions/${r.id}`, title: (r) => r.title, state: (r) => <Status run={r} />, at: (r) => r.created_at },
  '/': { name: 'explanations', add: 'Explain something', list: () => understand.recent(), busy: (r) => r.status === 'working', to: (r) => `/explain/${r.id}`, title: (r) => r.name, state: (r) => <Found r={r} />, at: (r) => r.created_at },
  '/tickets': { name: 'runs', add: 'New ticket or review', list: () => listRuns(), busy: (r) => r.status === 'running', to: (r) => `/runs/${r.request_id}`, title: (r) => r.ticket.title, state: (r) => <RunBadge run={r} plain />, at: (r) => Date.parse(r.started_at) },
};

function Found({ r }) {
  if (r.status === 'working') return <span className="inline-flex items-center gap-1.5 text-brand-ink"><Loader2 size={13} className="animate-spin" />Reading</span>;
  if (r.status === 'failed') return <span className="text-bad">Failed</span>;
  const n = r.found ? r.found.high + r.found.medium : 0;
  return <span className={n ? 'text-warn' : 'text-good'}>{n ? `${n} to look at` : 'Nothing serious'}</span>;
}

/** Navigation and recent work, for screens with room for it. Smaller ones have the bar at the top. */
export default function Sidebar({ user, path, tab, onLeave }) {
  const lab = isLab(path);
  const kind = KINDS[tab] || KINDS['/'];
  const [rows, setRows] = useState(null);
  useEffect(() => {
    let current = true;
    let timer;
    const load = async () => {
      const wide = window.matchMedia('(min-width: 1024px)').matches;
      const found = wide && !lab && !document.hidden ? await kind.list().catch(() => null) : null;
      if (!current) return;
      if (found) setRows({ kind, found });
      const busy = found?.some(kind.busy);
      timer = setTimeout(load, busy ? 4000 : 20_000);
    };
    const now = () => { clearTimeout(timer); load(); };
    load();
    window.addEventListener('work-changed', now);
    return () => { current = false; clearTimeout(timer); window.removeEventListener('work-changed', now); };
  }, [kind, path, lab]);
  const shown = rows?.kind === kind ? rows.found : null;

  return (
    <aside className="fixed inset-y-0 left-0 z-10 hidden w-64 flex-col border-r border-line bg-zinc-950 lg:flex">
      <Logo path={path} />
      <nav aria-label="Main" className="space-y-0.5 px-3">
        {!lab && <a href={`#${KINDS[tab] ? tab : '/'}`} className="mb-3 flex items-center justify-center gap-2 rounded-lg bg-brand px-3 py-2 text-sm font-medium text-on-brand hover:opacity-90"><Plus size={16} />{kind.add}</a>}
        {(lab ? LAB : SOFTWARE).map(([to, Icon, name, , is]) => { const on = is ? is(path) : (tab || path) === to; return <a key={to} href={`#${to}`} aria-current={on ? 'page' : undefined} className={item(on)}><Icon size={16} aria-hidden />{name}</a>; })}
      </nav>
      {lab ? <div className="flex-1" /> : <section aria-label={`Recent ${kind.name}`} className="mt-5 flex min-h-0 flex-1 flex-col">
        <h2 className="px-5 pb-1.5 text-xs font-medium text-faint">Recent {kind.name}</h2>
        <ul className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-3 pb-3">
          {shown?.length === 0 && <li className="px-2.5 py-1 text-xs text-faint">Nothing yet</li>}
          {shown?.map((r) => {
            const to = kind.to(r);
            return (
              <li key={to}><a href={`#${to}`} aria-current={path.startsWith(to) ? 'page' : undefined} className={cx('block rounded-lg px-2.5 py-2', path.startsWith(to) ? 'bg-zinc-800' : 'hover:bg-zinc-900')}>
                <span className="block truncate text-sm text-zinc-200">{kind.title(r)}</span>
                <span className="mt-1 flex items-center justify-between gap-2 text-xs text-faint">{kind.state(r)}<span className="shrink-0">{ago(kind.at(r))}</span></span>
              </a></li>);
          })}
        </ul>
      </section>}
      <div className="flex shrink-0 items-center gap-2 border-t border-line px-4 py-3">
        <span className="min-w-0 flex-1 truncate text-xs text-faint" title={user.email}>{user.email}</span>
        <button type="button" onClick={onLeave} aria-label="Sign out" title="Sign out" className="rounded-lg p-2 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"><LogOut size={16} /></button>
      </div>
    </aside>
  );
}
