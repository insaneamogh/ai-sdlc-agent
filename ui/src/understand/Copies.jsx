import React, { useRef, useState } from 'react';
import { Database, Minus, PenLine, Plus, Power, RotateCcw, Search, Split } from 'lucide-react';
import { Button, cx, Segmented } from '../coding/ui';

const fresh = (n, old = []) => Array.from({ length: n }, (_, i) => old[i] || { up: true, notes: 0, served: 0 });

/** A small model of a load balancer: write something, then look for it, and see why state must not live in one copy. */
export default function Copies({ copies = 3, shared: startsShared, name }) {
  const [pods, setPods] = useState(() => fresh(Math.min(6, Math.max(2, copies))));
  const [shared, setShared] = useState(startsShared);
  const [stored, setStored] = useState(0);
  const [log, setLog] = useState({ text: 'Send a few requests and watch where they go.', tone: '' });
  const [last, setLast] = useState(null);
  const turn = useRef(0);

  const resize = (n) => { if (n >= 1 && n <= 6) { setPods((p) => fresh(n, p)); setLast(null); } };
  const reset = (nowShared = shared) => { setPods((p) => fresh(p.length)); setStored(0); setLast(null); turn.current = 0; setShared(nowShared); setLog({ text: 'Send a few requests and watch where they go.', tone: '' }); };
  const send = (write) => {
    const alive = pods.map((p, i) => i).filter((i) => pods[i].up);
    if (!alive.length) { setLog({ text: 'No copy is running, so the visitor sees an error. In Kubernetes, new copies would start by now.', tone: 'bad' }); return; }
    const i = alive[turn.current % alive.length];
    turn.current += 1;
    const has = shared ? stored : pods[i].notes;
    const total = shared ? stored : pods.reduce((s, p) => s + p.notes, 0);
    setLast(i);
    setPods((all) => all.map((p, k) => (k === i ? { ...p, served: p.served + 1, notes: p.notes + (write && !shared ? 1 : 0) } : p)));
    if (write) {
      if (shared) setStored(stored + 1);
      setLog({ text: shared ? `Copy ${i + 1} took the request and wrote to the shared database.` : `Copy ${i + 1} took the request and kept the data to itself.`, tone: '' });
    } else if (!total) setLog({ text: `Copy ${i + 1} answered: there is nothing yet. Save something first.`, tone: '' });
    else if (has === total) setLog({ text: `Copy ${i + 1} answered and found everything, ${has} of ${total}.`, tone: 'good' });
    else setLog({ text: `Copy ${i + 1} answered and found ${has} of ${total}. The rest is inside other copies. To the visitor, their data is gone.`, tone: 'bad' });
  };
  const power = (i) => {
    setPods((all) => all.map((p, k) => (k === i ? { up: !p.up, notes: 0, served: p.up ? p.served : 0 } : p)));
    setLast(null);
    setLog(pods[i].up ? { text: shared || !pods[i].notes ? `Copy ${i + 1} is down. The load balancer sends visitors to the others, and nothing is lost.` : `Copy ${i + 1} is down, and ${pods[i].notes} saved ${pods[i].notes === 1 ? 'item' : 'items'} went with it.`, tone: shared || !pods[i].notes ? 'good' : 'bad' } : { text: `Copy ${i + 1} is back, and starts empty.`, tone: '' });
  };

  return (
    <div>
      <div className="flex flex-wrap items-center gap-3">
        <div className="inline-flex items-center gap-1 rounded-lg border border-line bg-sunk p-0.5 text-sm" role="group" aria-label="Number of copies">
          <button type="button" aria-label="One copy less" onClick={() => resize(pods.length - 1)} className="rounded p-1.5 text-soft hover:text-ink"><Minus size={14} /></button>
          <span className="w-16 text-center">{pods.length} {pods.length === 1 ? 'copy' : 'copies'}</span>
          <button type="button" aria-label="One copy more" onClick={() => resize(pods.length + 1)} className="rounded p-1.5 text-soft hover:text-ink"><Plus size={14} /></button>
        </div>
        <Segmented label="Where the data is" value={shared ? 'shared' : 'own'} onChange={(v) => reset(v === 'shared')} options={[{ value: 'own', label: 'Data in each copy' }, { value: 'shared', label: 'Shared database' }]} />
      </div>
      <div className="mt-5 rounded-xl border border-line bg-page p-4 sm:p-6">
        <div className="flex flex-wrap justify-center gap-2"><Button icon={PenLine} onClick={() => send(true)}>Save something</Button><Button icon={Search} onClick={() => send(false)}>Look for it</Button><Button kind="quiet" icon={RotateCcw} onClick={() => reset()}>Start over</Button></div>
        <Lines count={pods.length} last={last} />
        <div className="grid gap-2" style={{ gridTemplateColumns: `repeat(${pods.length}, minmax(0, 1fr))` }}>
          {pods.map((p, i) => (
            <div key={i} className={cx('rounded-lg border p-2 text-center text-xs transition-colors sm:p-3', !p.up ? 'border-dashed border-line opacity-50' : last === i ? 'border-brand-ink bg-brand/10' : 'border-line bg-card')}>
              <p className="truncate font-medium text-ink">{name} {i + 1}</p>
              <p className="mt-1 text-faint">{p.up ? `${p.served} served` : 'down'}</p>
              {!shared && <p className="mt-1.5 inline-flex items-center gap-1 text-soft"><Database size={11} aria-hidden />{p.notes}</p>}
              <button type="button" onClick={() => power(i)} aria-label={p.up ? `Stop copy ${i + 1}` : `Start copy ${i + 1}`} title={p.up ? 'Stop this copy' : 'Start it again'} className="mx-auto mt-2 block rounded p-1 text-faint hover:bg-sunk hover:text-ink"><Power size={13} /></button>
            </div>))}
        </div>
        {shared && <div className="mx-auto mt-1 flex w-full max-w-xs flex-col items-center"><span className="h-6 w-px bg-zinc-600" /><p className="inline-flex items-center gap-2 rounded-lg border border-line bg-card px-4 py-2 text-xs"><Database size={13} className="text-warn" aria-hidden />One database, {stored} saved</p></div>}
        <p aria-live="polite" className={cx('mt-5 min-h-[2.5rem] text-center text-sm', { good: 'text-good', bad: 'text-bad' }[log.tone] || 'text-soft')}>{log.text}</p>
      </div>
      <p className="mt-2 text-xs text-faint">A model to play with, not your running app.</p>
    </div>
  );
}

function Lines({ count, last }) {
  const x = (i) => ((i + 0.5) / count) * 100;
  return (
    <div className="my-3 flex flex-col items-center">
      <span className="h-4 w-px bg-zinc-600" />
      <p className="inline-flex items-center gap-2 rounded-lg border border-line bg-card px-4 py-2 text-xs"><Split size={13} className="rotate-180 text-brand-ink" aria-hidden />Load balancer: takes turns</p>
      <svg aria-hidden className="h-8 w-full" viewBox="0 0 100 32" preserveAspectRatio="none">{Array.from({ length: count }, (_, i) => <path key={i} d={`M50,0 C50,18 ${x(i)},14 ${x(i)},32`} fill="none" vectorEffect="non-scaling-stroke" stroke={i === last ? '#fb923c' : '#3f3f46'} strokeWidth={i === last ? 2.5 : 1.5} />)}</svg>
    </div>
  );
}
