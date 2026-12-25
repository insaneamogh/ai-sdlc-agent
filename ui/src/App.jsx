import React, { useCallback, useEffect, useState } from 'react';
import { Layers, LogOut, Settings as SettingsIcon } from 'lucide-react';
import { getMe, logOut } from './api';
import Auth from './components/Auth';
import Home from './components/Home';
import Run from './components/Run';
import Settings, { Welcome } from './components/Settings';
import { Alert } from './components/ui';
import Session from './coding/Session';
import Start from './coding/Start';
import { ToastProvider } from './coding/ui';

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

  if (user === undefined && !error) return null;
  if (!user && !error) return <Auth onDone={signedIn} />;
  if (!user) return <main className="max-w-md mx-auto p-6 pt-24"><Alert>{error}</Alert></main>;

  const runId = path.match(/^\/runs\/([\w-]+)$/)?.[1];
  const sessionId = path.match(/^\/sessions\/(\w+)$/)?.[1];
  const tab = runId || path === '/tickets' ? '/tickets' : sessionId || path === '/' ? '/' : '';
  let page = <Start user={user} onOpen={(id) => go(`/sessions/${id}`)} />;
  if (path === '/tickets') page = <Home user={user} onOpen={(id) => go(`/runs/${id}`)} />;
  if (runId) page = <Run key={runId} runId={runId} user={user} />;
  if (path === '/settings') page = <Settings user={user} onChange={setUser} />;
  if (path === '/welcome') page = <Welcome user={user} onChange={setUser} onDone={() => go('/')} />;

  return (
    <ToastProvider>
    <div className="min-h-screen">
      <header className="sticky top-0 z-10 border-b border-zinc-800/80 bg-zinc-950/80 backdrop-blur">
        <div className={`${sessionId ? '' : 'max-w-6xl'} mx-auto px-4 sm:px-6 h-14 flex items-center gap-3 sm:gap-6`}>
          <a href="#/" className="inline-flex items-center gap-2.5 font-semibold whitespace-nowrap">
            <span className="bg-gradient-to-br from-orange-500 to-orange-700 rounded-lg p-1.5"><Layers size={17} /></span>
            <span className="hidden sm:inline">AI SDLC Agent</span>
          </a>
          <nav aria-label="Main" className="mr-auto flex gap-1 text-sm">
            {[['/', 'Code'], ['/tickets', 'Tickets and reviews']].map(([to, label]) => (
              <a key={to} href={`#${to}`} aria-current={tab === to ? 'page' : undefined}
                className={`whitespace-nowrap rounded-lg px-3 py-1.5 ${tab === to ? 'bg-zinc-800 text-zinc-100' : 'text-zinc-400 hover:text-zinc-100'}`}>{label}</a>
            ))}
          </nav>
          <nav aria-label="Account" className="flex items-center gap-1 text-sm text-zinc-400 min-w-0">
            <span className="hidden md:block px-2 truncate">{user.email}</span>
            <a href="#/settings" aria-label="Settings" title="Settings" className="p-2 rounded-lg hover:bg-zinc-800 hover:text-zinc-100"><SettingsIcon size={17} /></a>
            <button type="button" onClick={leave} aria-label="Sign out" title="Sign out" className="p-2 rounded-lg hover:bg-zinc-800 hover:text-zinc-100"><LogOut size={17} /></button>
          </nav>
        </div>
      </header>
      {sessionId
        ? <div className="h-[calc(100dvh-3.5rem-1px)]"><Session key={sessionId} id={sessionId} /></div>
        : <main className="max-w-6xl mx-auto px-4 sm:px-6 py-8 sm:py-10">{page}</main>}
    </div>
    </ToastProvider>
  );
}
