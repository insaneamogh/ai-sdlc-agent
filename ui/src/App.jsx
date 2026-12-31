import React, { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import { LogOut, Settings as SettingsIcon } from 'lucide-react';
import { getMe, logOut } from './api';
import ErrorBoundary from './ErrorBoundary';
import Auth from './components/Auth';
import Home from './components/Home';
import Run from './components/Run';
import Settings, { Welcome } from './components/Settings';
import Sidebar, { isLab, LAB, Logo, SOFTWARE } from './components/Sidebar';
import { Alert } from './components/ui';
import Session from './coding/Session';
import Start from './coding/Start';
import { ToastProvider } from './coding/ui';
import Insight from './understand/Insight';
import ExplainHome from './understand/Home';
import Scoreboard from './understand/Scoreboard';
import Agents from './understand/Agents';

// The lab brings a 3D and a physics engine, which nobody should have to load to read code.
const Lab = lazy(() => import('./lab/Lab'));

const go = (path) => { window.location.hash = path; };

export default function App() {
  const [path, setPath] = useState(window.location.hash.slice(1) || '/');
  const [user, setUser] = useState(undefined); // undefined: not known yet, null: signed out
  const [error, setError] = useState(null);

  useEffect(() => {
    const navigate = () => {
      setPath(window.location.hash.slice(1) || '/');
      window.scrollTo(0, 0);
    };
    const signedOut = () => setUser(null);
    window.addEventListener('hashchange', navigate);
    window.addEventListener('signed-out', signedOut);
    getMe().then(setUser).catch((e) => e.status !== 401 && setError(e.message));
    return () => {
      window.removeEventListener('hashchange', navigate);
      window.removeEventListener('signed-out', signedOut);
    };
  }, []);

  const signedIn = useCallback((me, isNew) => {
    setError(null);
    setUser(me);
    if (isNew && !Object.keys(me.providers).length) go('/welcome');
  }, []);

  const leave = async () => {
    await logOut().catch(() => {});
    setUser(null);
    go('/');
  };

  useEffect(() => { document.title = isLab(path) ? 'AI Robotics Lab' : 'AI SDLC Agent'; }, [path]);

  if (user === undefined && !error) return null;
  if (!user && !error && path === '/scoreboard') return <main className="px-4 py-10 sm:px-6"><p className="mx-auto mb-10 max-w-3xl"><a href="#/" className="link text-sm">Sign in</a></p><Scoreboard /></main>;
  if (!user && !error) return <Auth onDone={signedIn} problem={new URLSearchParams(path.split('?')[1]).get('problem')} />;
  if (!user) return <main className="max-w-md mx-auto p-6 pt-24"><Alert>{error}</Alert></main>;

  const runId = path.match(/^\/runs\/([\w-]+)$/)?.[1];
  const sessionId = path.match(/^\/sessions\/(\w+)$/)?.[1];
  const [, insightId, insightTab] = path.match(/^\/(?:explain|understand)\/(\w+)(?:\/(\w+))?$/) || [];
  const tab = runId || path === '/tickets' ? '/tickets' : sessionId || path === '/code' ? '/code' : insightId || path === '/' ? '/' : '';
  const lab = path === '/lab' || /^\/lab[/?]/.test(path);
  let page = <ExplainHome user={user} onChange={setUser} />;
  if (path === '/code') page = <Start user={user} onChange={setUser} onOpen={(id) => go(`/sessions/${id}`)} />;
  if (path === '/tickets') page = <Home user={user} onOpen={(id) => go(`/runs/${id}`)} />;
  if (runId) page = <Run key={runId} runId={runId} user={user} />;
  if (path === '/agents') page = <Agents user={user} onChange={setUser} />;
  if (path === '/scoreboard') page = <Scoreboard />;
  if (path === '/settings') page = <Settings user={user} onChange={setUser} />;
  if (path === '/welcome') page = <Welcome user={user} onChange={setUser} onDone={() => go('/')} />;

  if (lab) page = <ErrorBoundary place={path}><Suspense fallback={null}><Lab path={path.slice(4)} /></Suspense></ErrorBoundary>;

  const wide = path === '/settings' || path === '/welcome' ? '' : 'mx-auto max-w-7xl';
  return (
    <ToastProvider>
    <div className="min-h-screen lg:pl-64">
      <Sidebar user={user} path={path} tab={tab} onLeave={leave} />
      <header className="sticky top-0 z-10 border-b border-zinc-800/80 bg-zinc-950/80 backdrop-blur lg:hidden">
        <div className="px-4 sm:px-6 h-14 flex items-center gap-2 sm:gap-6">
          <Logo path={path} compact />
          <nav aria-label="Main" className="mr-auto flex gap-1 overflow-x-auto text-sm">
            {(isLab(path) ? LAB : SOFTWARE).filter(([, , , short]) => short).map(([to, , , label, is]) => {
              const on = is ? is(path) : (tab || path) === to;
              return <a key={to} href={`#${to}`} aria-current={on ? 'page' : undefined} className={`whitespace-nowrap rounded-lg px-2 py-1.5 sm:px-3 ${on ? 'bg-zinc-800 text-zinc-100' : 'text-zinc-400 hover:text-zinc-100'}`}>{label}</a>;
            })}
          </nav>
          <nav aria-label="Account" className="flex items-center gap-1 text-zinc-400">
            <a href="#/settings" aria-label="Settings" title="Settings" className="p-2 rounded-lg hover:bg-zinc-800 hover:text-zinc-100"><SettingsIcon size={17} /></a>
            <button type="button" onClick={leave} aria-label="Sign out" title="Sign out" className="p-2 rounded-lg hover:bg-zinc-800 hover:text-zinc-100"><LogOut size={17} /></button>
          </nav>
        </div>
      </header>
      {sessionId || insightId
        ? <div className="h-[calc(100dvh-3.5rem-1px)] lg:h-dvh">{sessionId ? <Session key={sessionId} id={sessionId} /> : <Insight key={insightId} id={insightId} tab={insightTab} user={user} />}</div>
        : <main className={`${wide} px-4 py-8 sm:px-6 lg:px-10 lg:py-10`}>{page}</main>}
    </div>
    </ToastProvider>
  );
}
