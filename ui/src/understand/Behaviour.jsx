import React, { useState } from 'react';
import { ArrowRight, Check, ShieldCheck } from 'lucide-react';
import { cx } from '../coding/ui';
import { Level, Place } from './parts';

const DIFFERENT = ['endless', 'crash', 'answer', 'effect', 'asks'];
export const isDifferent = (f) => f.status === 'changed' && DIFFERENT.includes(f.kind);

/** Both versions of the changed functions, computed with the same input. */
export default function Behaviour({ checks, onOpen }) {
  const [all, setAll] = useState(false);
  const { functions, callers, totals } = checks;
  const different = functions.filter(isDifferent);
  const fails = functions.filter((f) => f.status === 'new' && ['crash', 'endless'].includes(f.kind));
  const drawn = functions.filter((f) => f.kind === 'page');
  const proven = functions.filter((f) => f.status === 'changed' && f.kind === 'same' && f.level === 'proven');
  const same = functions.filter((f) => f.status === 'changed' && f.kind === 'same' && f.level !== 'proven');
  const unclear = functions.filter((f) => f.kind === 'unclear');
  const shown = all ? different : different.slice(0, 8);
  const names = (list) => list.slice(0, 8).map((f, i) => <React.Fragment key={f.file + f.name}>{i > 0 && ', '}<button type="button" onClick={() => onOpen(f.file, f.line)} className="font-mono text-[13px] text-ink hover:underline">{f.name}</button></React.Fragment>);
  const more = (list) => (list.length > 8 ? ` and ${list.length - 8} more` : '');
  return (
    <>
      <h2 className="text-2xl font-semibold">What it does differently</h2>
      <p className="mt-2 leading-relaxed text-soft">The old and the new version of each function were worked out with the same inputs, {totals.inputs.toLocaleString()} in all. No model was asked, and none of the code was run on this server.</p>
      {callers.map((c) => (
        <div key={c.file + c.line + c.name} className="mt-6 rounded-xl border border-bad/50 bg-bad/10 p-4"><p className="font-medium">This call no longer fits</p><p className="mt-1 text-sm text-soft"><code className="text-ink">{c.name}</code> gets {c.given} here, but it {c.takes}.</p><code className="mt-2 block overflow-x-auto whitespace-pre text-xs">{c.text}</code><Place file={c.file} line={c.line} onOpen={onOpen} className="mt-2" /></div>))}
      <ul className="mt-6 space-y-4">{shown.map((f) => <Difference key={f.file + f.name} f={f} onOpen={onOpen} />)}</ul>
      {different.length > 8 && !all && <button type="button" className="link mt-4 text-sm" onClick={() => setAll(true)}>Show {different.length - 8} more</button>}
      {!different.length && !callers.length && totals.changed > 0 && !drawn.length && <p className="mt-6 flex items-center gap-2.5"><Check size={18} className="text-good" aria-hidden />No input was found that gives another result.</p>}
      <dl className="mt-8 space-y-4 text-sm leading-relaxed">
        {proven.length > 0 && <div><dt className="flex items-center gap-2 font-medium"><ShieldCheck size={16} className="text-good" aria-hidden />Proven to do the same for every input</dt><dd className="mt-1 text-soft">{names(proven)}{more(proven)}. A solver looked at all inputs at once. Whole numbers were treated as having no size limit.</dd></div>}
        {same.length > 0 && <div><dt className="font-medium">The same on everything that was tried</dt><dd className="mt-1 text-soft">{names(same)}{more(same)}. That is a good sign, not a proof.</dd></div>}
        {drawn.length > 0 && <div><dt className="font-medium">Draws something else</dt><dd className="mt-1 text-soft">{names(drawn)}{more(drawn)}. Look at these on the screen.</dd></div>}
        {fails.length > 0 && <div><dt className="font-medium">New, and fails on some inputs</dt><dd className="mt-1 space-y-1 text-soft">{fails.slice(0, 6).map((f) => <p key={f.file + f.name}><code className="text-ink">{f.name}</code> {f.after} with <code>{f.given || 'no arguments'}</code>. <Place file={f.file} line={f.at} onOpen={onOpen} className="align-bottom" /></p>)}</dd></div>}
        {unclear.length > 0 && <div><dt className="font-medium">Could not be checked this way</dt><dd className="mt-1 text-soft">{names(unclear)}{more(unclear)}. Read these yourself, or cover them with a test.</dd></div>}
        {checks.not_checked > 0 && <div><dt className="font-medium">Not reached in time</dt><dd className="mt-1 text-soft">{checks.not_checked} functions.</dd></div>}
      </dl>
    </>
  );
}

function Difference({ f, onOpen }) {
  const few = f.assumed.slice(0, 3);
  return (
    <li className={cx('rounded-xl border bg-card p-4', f.blocks ? 'border-bad/50' : 'border-line')}>
      <p className="flex flex-wrap items-baseline gap-x-3 gap-y-1"><b className="break-all font-mono text-[15px] font-medium">{f.name}</b><Level value={f.level} /><Place file={f.file} line={f.at} onOpen={onOpen} className="align-bottom" /></p>
      {(f.given || few.length > 0) && <p className="mt-2 break-words text-sm text-soft">With {f.given && <code className="text-ink">{f.given}</code>}{f.given && few.length > 0 && ', when '}{few.map((a, i) => <React.Fragment key={a}>{i > 0 && ' and '}<code className="text-ink">{a}</code></React.Fragment>)}{f.assumed.length > 3 && ` and ${f.assumed.length - 3} more conditions hold`}</p>}
      <div className="mt-3 grid gap-2 text-sm sm:grid-cols-[1fr_auto_1fr] sm:items-stretch">
        <div className="min-w-0 rounded-lg bg-sunk px-3 py-2"><span className="block text-xs text-faint">Before</span><span className="break-words">It {f.before}</span></div>
        <ArrowRight size={16} className="hidden self-center text-faint sm:block" aria-hidden />
        <div className={cx('min-w-0 rounded-lg px-3 py-2', ['crash', 'endless'].includes(f.kind) ? 'bg-bad/10' : 'bg-sunk')}><span className="block text-xs text-faint">Now</span><span className="break-words">It {f.after}</span></div>
      </div>
      <p className="mt-3 text-sm text-soft">{f.blocks ? 'This worked before. Fix it before you accept the change.' : 'Is this what you asked for? Only you can tell.'}</p>
    </li>
  );
}
