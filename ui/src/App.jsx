import React, { useEffect, useState } from 'react';
import { Layers } from 'lucide-react';
import { getConfig } from './api';
import Home from './components/Home';
import Run from './components/Run';

/** The run id in the address, so a reload or a shared link opens the same run. */
const currentRun = () => window.location.hash.match(/^#\/runs\/([\w-]+)$/)?.[1] ?? null;

export default function App() {
  const [runId, setRunId] = useState(currentRun);
  const [config, setConfig] = useState(null);

  useEffect(() => {
    const update = () => {
      setRunId(currentRun());
      window.scrollTo(0, 0);
    };
    window.addEventListener('hashchange', update);
    getConfig().then(setConfig).catch(() => {}); // the page itself reports an unreachable API
    return () => window.removeEventListener('hashchange', update);
  }, []);

  return (
    <div className="min-h-screen">
      <header className="border-b border-zinc-800 px-6 py-3">
        <a href="#/" className="inline-flex items-center gap-3 font-semibold">
          <span className="bg-orange-700 rounded-lg p-1.5"><Layers size={18} /></span>
          AI SDLC Agent
        </a>
      </header>
      <main className="max-w-6xl mx-auto px-6 py-10">
        {runId ? (
          <Run key={runId} runId={runId} config={config} />
        ) : (
          <Home config={config} onOpen={(id) => { window.location.hash = `/runs/${id}`; }} />
        )}
      </main>
    </div>
  );
}
