import React, { useEffect, useState } from 'react';
import { ArrowLeft, Search } from 'lucide-react';
import api from '../api';
import { Button, ErrorNote, Input } from '../ui';

// Who uses a symbol on the left, what it uses on the right. Columns stay readable where a force layout would not.
export default function GraphView({ id, symbol, setSymbol }) {
  const [home, setHome] = useState(null);
  const [near, setNear] = useState(null);
  const [text, setText] = useState('');
  const [error, setError] = useState('');
  useEffect(() => { api.graph(id).then(setHome).catch((e) => setError(e.message)); }, [id]);
  useEffect(() => {
    setNear(null);
    if (symbol) api.graph(id, symbol).then(setNear).catch((e) => setError(e.message));
  }, [id, symbol]);

  if (error) return <div className="p-6"><ErrorNote>{error}</ErrorNote></div>;
  if (!home) return <p className="p-6 text-sm text-faint">Loading</p>;
  const node = Object.fromEntries((near?.nodes || []).map((n) => [n.id, n]));
  const root = node[near?.root];
  const pick = (n) => setSymbol(n.kind === 'file' ? n.path : `${n.path}::${n.name}`);

  return (
    <div className="h-full overflow-y-auto p-4 sm:p-6">
      <div className="mx-auto max-w-5xl">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (text.trim()) setSymbol(text.trim()); }}>
          {symbol && <Button icon={ArrowLeft} onClick={() => setSymbol('')}>All</Button>}
          <Input aria-label="Symbol" placeholder="Find a function or class" value={text} onChange={(e) => setText(e.target.value)} spellCheck={false} />
          <Button type="submit" icon={Search}>Find</Button>
        </form>
        <p className="mt-3 text-xs text-faint">{home.stats.files} files, {home.stats.symbols} symbols and {home.stats.references} references{home.shared ? '. The agent also uses the shared SpannerCG graph for this repository' : ''}</p>

        {!symbol && (
          <section className="mt-6">
            <h2 className="mb-3 text-sm font-medium">Used from the most places</h2>
            {!home.top.length && <p className="text-sm text-faint">No supported source files yet</p>}
            <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3">
              {home.top.map((n) => <li key={`${n.path}${n.name}`}><Card node={n} note={`${n.users} ${n.users === 1 ? 'place' : 'places'}`} onClick={() => pick(n)} /></li>)}
            </ul>
          </section>)}
        {symbol && near && !root && <p className="mt-6 text-sm text-faint">Nothing matches “{symbol}”</p>}
        {root && (
          <div className="mt-6 grid gap-4 md:grid-cols-[1fr_1.1fr_1fr]">
            <Side title="Used by" empty="Nothing in this repository" edges={near.edges.filter((e) => e.to === root.id)} end="from" node={node} pick={pick} />
            <section aria-label="Selected symbol" className="self-start rounded-xl border-2 border-brand bg-card p-4">
              <p className="text-xs text-faint">{root.kind}</p>
              <h2 className="break-all font-mono text-sm font-semibold">{root.name}</h2>
              <p className="mt-1 break-all font-mono text-xs text-faint">{root.path}:{root.line}</p>
              {root.signature && <pre className="mt-3 whitespace-pre-wrap break-words rounded-lg bg-sunk p-2 text-xs">{root.signature}</pre>}
            </section>
            <Side title="Uses" empty="Nothing else in this repository" edges={near.edges.filter((e) => e.from === root.id)} end="to" node={node} pick={pick} />
          </div>)}
      </div>
    </div>
  );
}

function Side({ title, empty, edges, end, node, pick }) {
  return (
    <section>
      <h2 className="mb-2 text-sm font-medium">{title} <span className="text-faint">{edges.length || ''}</span></h2>
      {!edges.length && <p className="text-sm text-faint">{empty}</p>}
      <ul className="space-y-2">{edges.map((e) => <li key={e[end]}><Card node={node[e[end]]} note={[e.kind === 'calls' ? '' : e.kind, e.sure ? '' : 'by name'].filter(Boolean).join(', ')} onClick={() => pick(node[e[end]])} /></li>)}</ul>
    </section>
  );
}

function Card({ node, note, onClick }) {
  return (
    <button type="button" onClick={onClick} className="panel w-full px-3 py-2 text-left hover:border-brand">
      <span className="flex items-baseline justify-between gap-2"><span className="truncate font-mono text-[13px]">{node.name}</span><span className="shrink-0 text-xs text-faint">{note}</span></span>
      <span className="block truncate text-xs text-faint">{node.path}</span>
    </button>
  );
}
