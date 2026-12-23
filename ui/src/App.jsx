import React, { useCallback, useEffect, useState } from 'react';
import { Layers, LogOut, Menu, Moon, Plus, Settings as Cog, Sun, X } from 'lucide-react';
import api from './api';
import NewTask from './pages/NewTask';
import Run from './pages/Run';
import Settings from './pages/Settings';
import { FirstModel, SignIn } from './pages/Welcome';
import { ago, Button, cx, isActive, Status, ToastProvider } from './ui';

const useRoute = () => {
  const read = () => window.location.hash.replace(/^#\/?/, '');
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const on = () => setRoute(read());
    window.addEventListener('hashchange', on);
    return () => window.removeEventListener('hashchange', on);
  }, []);
  return route;
};
export const go = (to) => { window.location.hash = `#/${to}`; };

export default function App() {
  const [user, setUser] = useState(undefined); // undefined while loading, null when signed out
  const [keys, setKeys] = useState(null);
  const [skipped, setSkipped] = useState(false);

  const loadKeys = useCallback(() => api.keys().then(setKeys), []);
  useEffect(() => {
    api.me().then(setUser).catch(() => setUser(null));
    const out = () => { setUser(null); setKeys(null); };
    window.addEventListener('signed-out', out);
    return () => window.removeEventListener('signed-out', out);
  }, []);
  useEffect(() => { if (user) loadKeys().catch(() => setKeys([])); }, [user, loadKeys]);

  if (user === undefined || (user && keys === null)) return <p className="p-8 text-sm text-faint">Loading</p>;
  if (!user) return <SignIn onDone={(u) => { setSkipped(false); setUser(u); }} />;
  if (!skipped && !keys.some((k) => k.kind === 'llm')) return <FirstModel onDone={loadKeys} onSkip={() => setSkipped(true)} />;
  return <ToastProvider><Shell user={user} keys={keys} reloadKeys={loadKeys} onSignOut={() => api.logout().finally(() => { setKeys(null); setUser(null); })} /></ToastProvider>;
}

function Shell({ user, keys, reloadKeys, onSignOut }) {
  const route = useRoute();
  const [runs, setRuns] = useState([]);
  const [open, setOpen] = useState(false);
  const [theme, setTheme] = useState(document.documentElement.dataset.theme);
  const loadRuns = useCallback(() => api.runs().then(setRuns).catch(() => {}), []);
  const anyActive = runs.some((r) => isActive(r.status));

  useEffect(() => { loadRuns(); setOpen(false); }, [route, loadRuns]);
  useEffect(() => {
    if (!anyActive) return undefined;
    const t = setInterval(loadRuns, 4000);
    return () => clearInterval(t);
  }, [anyActive, loadRuns]);
  const flip = () => {
    const next = theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
    localStorage.setItem('theme', next);
    setTheme(next);
  };
  const runId = route.startsWith('run/') ? route.slice(4) : null;

  return (
    <div className="flex h-full">
      <aside className={cx('fixed inset-y-0 left-0 z-40 flex w-72 flex-col border-r border-line bg-card md:static md:flex', open ? 'flex' : 'hidden')}>
        <div className="flex items-center justify-between px-4 py-4">
          <span className="flex items-center gap-2.5 font-semibold"><span className="rounded-lg bg-brand p-1.5 text-on-brand"><Layers size={16} aria-hidden /></span>AI SDLC Agent</span>
          <button type="button" className="p-1 text-soft md:hidden" aria-label="Close menu" onClick={() => setOpen(false)}><X size={18} /></button>
        </div>
        <div className="px-3"><Button kind="primary" icon={Plus} className="w-full" onClick={() => go('')}>New task</Button></div>
        <nav aria-label="Tasks" className="mt-4 min-h-0 flex-1 overflow-y-auto px-2 pb-2">
          {runs.length === 0 && <p className="px-2 py-1 text-sm text-faint">Your tasks will appear here</p>}
          {runs.map((r) => (
            <a key={r.id} href={`#/run/${r.id}`} aria-current={r.id === runId ? 'page' : undefined}
              className={cx('block rounded-lg px-2.5 py-2', r.id === runId ? 'bg-sunk' : 'hover:bg-sunk/60')}>
              <span className="line-clamp-2 text-sm leading-snug">{r.title}</span>
              <span className="mt-1 flex items-center justify-between text-xs text-faint"><Status run={r} /><span>{ago(r.created_at)}</span></span>
            </a>
          ))}
        </nav>
        <div className="flex items-center gap-1 border-t border-line p-2">
          <Button kind="quiet" icon={Cog} className="flex-1 !justify-start" onClick={() => go('settings')}>Settings</Button>
          <Button kind="quiet" icon={theme === 'dark' ? Sun : Moon} aria-label={theme === 'dark' ? 'Use light theme' : 'Use dark theme'} onClick={flip} />
          <Button kind="quiet" icon={LogOut} aria-label={`Sign out ${user.email}`} title={`Sign out ${user.email}`} onClick={onSignOut} />
        </div>
      </aside>
      {open && <div className="fixed inset-0 z-30 bg-black/40 md:hidden" onClick={() => setOpen(false)} aria-hidden />}
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex items-center gap-2 border-b border-line bg-card px-3 py-2 md:hidden">
          <button type="button" className="p-2" aria-label="Open menu" onClick={() => setOpen(true)}><Menu size={18} /></button><span className="text-sm font-semibold">AI SDLC Agent</span>
        </div>
        <div className="min-h-0 flex-1">
          {runId ? <Run key={runId} id={runId} onChange={loadRuns} />
            : route === 'settings' ? <Settings user={user} keys={keys} reload={reloadKeys} />
              : <NewTask keys={keys} />}
        </div>
      </div>
    </div>
  );
}
