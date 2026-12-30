import React, { useEffect, useState } from 'react';
import { Code2, Footprints, Layers, Loader2, LogOut, Plug, Plus, Settings as SettingsIcon, Ticket } from 'lucide-react';
import { listRuns } from '../api';
import api from '../coding/api';
import { ago, cx, isActive, Status } from '../coding/ui';
import understand from '../understand/api';
import { RunBadge } from './ui';

const item = (on) => cx('flex items-center gap-2.5 rounded-lg px-2.5 py-2 text-sm', on ? 'bg-zinc-800 text-zinc-100' : 'text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100');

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
  const kind = KINDS[tab] || KINDS['/'];
  const [rows, setRows] = useState(null);
  useEffect(() => {
    let current = true;
    let timer;
    const load = async () => {
      const wide = window.matchMedia('(min-width: 1024px)').matches;
      const found = wide && !document.hidden ? await kind.list().catch(() => null) : null;
      if (!current) return;
      if (found) setRows({ kind, found });
      const busy = found?.some(kind.busy);
      timer = setTimeout(load, busy ? 4000 : 20_000);
    };
    const now = () => { clearTimeout(timer); load(); };
    load();
    window.addEventListener('work-changed', now);
    return () => { current = false; clearTimeout(timer); window.removeEventListener('work-changed', now); };
  }, [kind, path]);
  const shown = rows?.kind === kind ? rows.found : null;

  return (
    <aside className="fixed inset-y-0 left-0 z-10 hidden w-64 flex-col border-r border-line bg-zinc-950 lg:flex">
      <a href="#/" className="flex h-16 shrink-0 items-center gap-2.5 px-4 font-semibold">
        <span className="rounded-lg bg-gradient-to-br from-orange-500 to-orange-700 p-1.5"><Layers size={17} /></span>AI SDLC Agent
      </a>
      <nav aria-label="Main" className="space-y-0.5 px-3">
        <a href={`#${KINDS[tab] ? tab : '/'}`} className="mb-3 flex items-center justify-center gap-2 rounded-lg bg-brand px-3 py-2 text-sm font-medium text-on-brand hover:opacity-90"><Plus size={16} />{kind.add}</a>
        <a href="#/" aria-current={tab === '/' ? 'page' : undefined} className={item(tab === '/')}><Footprints size={16} />Explain</a>
        <a href="#/code" aria-current={tab === '/code' ? 'page' : undefined} className={item(tab === '/code')}><Code2 size={16} />Build with an agent</a>
        <a href="#/tickets" aria-current={tab === '/tickets' ? 'page' : undefined} className={item(tab === '/tickets')}><Ticket size={16} />Tickets and reviews</a>
        <a href="#/agents" aria-current={path === '/agents' ? 'page' : undefined} className={item(path === '/agents')}><Plug size={16} />My agents</a>
        <a href="#/settings" aria-current={path === '/settings' ? 'page' : undefined} className={item(path === '/settings')}><SettingsIcon size={16} />Settings</a>
      </nav>
      <section aria-label={`Recent ${kind.name}`} className="mt-5 flex min-h-0 flex-1 flex-col">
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
      </section>
      <div className="flex shrink-0 items-center gap-2 border-t border-line px-4 py-3">
        <span className="min-w-0 flex-1 truncate text-xs text-faint" title={user.email}>{user.email}</span>
        <button type="button" onClick={onLeave} aria-label="Sign out" title="Sign out" className="rounded-lg p-2 text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"><LogOut size={16} /></button>
      </div>
    </aside>
  );
}
