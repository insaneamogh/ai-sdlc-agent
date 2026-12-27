import React, { useEffect, useState } from 'react';
import { ArrowRight, FileText, GraduationCap, Map as MapIcon, MousePointerClick, Play, Radar, FileSearch } from 'lucide-react';
import Source, { useSource } from '../coding/Source';
import { ago, Button, ErrorNote, Input } from '../coding/ui';
import api from './api';

const saved = (() => { try { return JSON.parse(localStorage.getItem('last-insight')) || {}; } catch { return {}; } })();
const GETS = [
  [MapIcon, 'A map of every file', 'What each file is for, and what it is connected to'],
  [MousePointerClick, 'From click to data', 'The way of a button press through screen, server and database'],
  [Radar, 'What breaks', 'Everything that depends on a file or function, before you change it'],
  [FileSearch, 'A review with exact lines', 'Bugs, risks and slop, as a fix list for Claude Code'],
  [GraduationCap, 'The ideas behind it', 'Docker, YAML, ports, load balancing: explained where they are used'],
  [FileText, 'Documents to keep', 'Audit, coding standards, and steps to run it on a server'],
];

export default function Understand({ user, onChange }) {
  const source = useSource(user, saved);
  const [code, setCode] = useState('');
  const [name, setName] = useState('');
  const [recent, setRecent] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { api.recent().then(setRecent).catch(() => {}); }, []);
  const snippet = source.where === 'snippet';
  const missing = snippet ? (code.trim() ? '' : 'Paste some code') : source.missing;

  const start = async (body) => {
    setBusy(true);
    setError('');
    try { window.location.hash = `/understand/${(await api.start(body)).id}`; } catch (e) {
      setError(e.message);
      setBusy(false);
      source.onError(e);
    }
  };
  const submit = () => {
    if (missing || busy) return;
    localStorage.setItem('last-insight', JSON.stringify(source.remember));
    start(snippet ? { type: 'snippet', code, name } : source.body);
  };

  return (
    <div>
      <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">Understand any code</h1>
      <p className="mt-3 max-w-2xl text-soft">Point it at a repository, a folder or a few lines. You get a map, the way data travels, an honest review and the documents. No model needed.</p>
      <div className="mt-8 grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="min-w-0 space-y-6">
          <section className="panel" aria-label="What to analyse">
            <div className="p-5">
              <Source s={source} onChange={(me) => { onChange(me); setError(''); }} extra={[{ value: 'snippet', label: 'Paste code' }]} uploadNote="It is only read, never run.">
                {snippet && (
                  <>
                    <textarea aria-label="Code" value={code} onChange={(e) => setCode(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit(); }} rows={12} spellCheck={false} placeholder="Paste a function, a file or a config" className="input resize-y font-mono !text-xs leading-5" />
                    <Input aria-label="File name" value={name} onChange={(e) => setName(e.target.value)} placeholder="File name, if you know it: cart.py" spellCheck={false} className="mt-2" />
                  </>)}
              </Source>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-3">
              <Button icon={Play} disabled={busy} onClick={() => start({ type: 'demo' })}>Look at a sample project</Button>
              <div className="flex items-center gap-3">{missing && <span className="text-xs text-faint">{missing}</span>}<Button kind="primary" busy={busy} disabled={!!missing} onClick={submit}>{snippet ? 'Review it' : 'Explain it to me'} {!busy && <ArrowRight size={16} aria-hidden />}</Button></div>
            </div>
          </section>
          <ErrorNote>{error || source.error}</ErrorNote>
          {recent.length > 0 && (
            <section className="panel p-5 lg:hidden" aria-label="Recent analyses"><h2 className="mb-3 font-semibold">Recent</h2>
              <ul className="-mx-2">{recent.slice(0, 8).map((r) => <li key={r.id}><a href={`#/understand/${r.id}`} className="flex justify-between gap-3 rounded-lg px-2 py-2 text-sm hover:bg-sunk"><span className="truncate">{r.name}</span><span className="shrink-0 text-xs text-faint">{ago(r.created_at)}</span></a></li>)}</ul></section>)}
        </div>
        <ul className="space-y-5 xl:pt-1">{GETS.map(([Icon, title, about]) => <li key={title} className="flex gap-3.5"><Icon size={18} className="mt-0.5 shrink-0 text-brand-ink" aria-hidden /><div><p className="text-sm font-medium">{title}</p><p className="text-sm leading-snug text-soft">{about}</p></div></li>)}</ul>
      </div>
    </div>
  );
}
