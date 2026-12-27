import React, { useMemo, useState } from 'react';
import { Cpu, Lightbulb, MapPin } from 'lucide-react';
import { cx } from '../coding/ui';
import { Panel, Place } from './parts';

/** The ideas behind this project, each tied to the file where it is used. */
export default function Learn({ data, onOpen }) {
  const { concepts, map } = data;
  const [at, setAt] = useState(concepts[0]?.id);
  const groups = useMemo(() => concepts.reduce((g, c) => ({ ...g, [c.group]: [...(g[c.group] || []), c] }), {}), [concepts]);
  const c = concepts.find((x) => x.id === at);
  return (
    <div className="space-y-8">
      {c && (
        <div className="grid grid-cols-1 items-start gap-6 lg:grid-cols-[17rem_minmax(0,1fr)]">
          <nav aria-label="Ideas" className="panel max-h-64 space-y-4 overflow-y-auto p-3 lg:sticky lg:top-4 lg:max-h-[calc(100dvh-10rem)]">
            {Object.entries(groups).map(([name, items]) => (
              <div key={name}><h3 className="px-2.5 pb-1 text-xs text-faint">{name}</h3>
                {items.map((x) => <button key={x.id} type="button" aria-current={x.id === at || undefined} onClick={() => setAt(x.id)} className={cx('block w-full rounded-lg px-2.5 py-1.5 text-left text-sm', x.id === at ? 'bg-zinc-800 text-ink' : 'text-soft hover:bg-sunk hover:text-ink')}>{x.title}</button>)}
              </div>))}
          </nav>
          <article key={c.id} className="panel arrive min-w-0 p-6">
            <h2 className="text-xl font-semibold">{c.title}</h2>
            <p className="mt-3 max-w-2xl leading-relaxed">{c.what}</p>
            <div className="mt-6 grid gap-6 md:grid-cols-2">
              <div><h3 className="flex items-center gap-2 text-sm font-medium"><Lightbulb size={15} className="text-warn" aria-hidden />Why it is needed</h3><p className="mt-1.5 text-sm leading-relaxed text-soft">{c.why}</p></div>
              <div><h3 className="flex items-center gap-2 text-sm font-medium"><Cpu size={15} className="text-brand-ink" aria-hidden />What the machine does</h3><p className="mt-1.5 text-sm leading-relaxed text-soft">{c.machine}</p></div>
            </div>
            <div className="mt-6 border-t border-line pt-5"><h3 className="flex items-center gap-2 text-sm font-medium"><MapPin size={15} className="text-good" aria-hidden />In this project</h3>
              <ul className="mt-2 space-y-1.5">{c.places.map((p) => <li key={p.file}><Place file={p.file} line={p.line} onOpen={onOpen} /></li>)}</ul>
              {c.count > c.places.length && <p className="mt-2 text-xs text-faint">and {c.count - c.places.length} more files</p>}</div>
          </article>
        </div>)}
      {map.packages.length > 0 && (
        <Panel title="Built with the work of others" note="Packages this project imports, and what each is for.">
          <ul className="grid gap-x-8 gap-y-3 text-sm sm:grid-cols-2 xl:grid-cols-3">
            {map.packages.slice(0, 45).map((p) => <li key={p.name} className="min-w-0"><span className="break-all font-mono text-[13px]">{p.name}</span> <span className="text-xs text-faint">{p.files} {p.files === 1 ? 'file' : 'files'}</span>{p.what && <p className="text-xs leading-relaxed text-soft">{p.what}</p>}</li>)}
          </ul>
        </Panel>)}
    </div>
  );
}
