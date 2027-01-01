import React, { createContext, useCallback, useContext, useId, useState } from 'react';
import { AlertTriangle, Check, CheckCircle2, CircleDashed, Copy, Loader2, PauseCircle, StopCircle, Undo2, X, XCircle } from 'lucide-react';

export const cx = (...c) => c.filter(Boolean).join(' ');

export function Button({ kind = 'plain', busy, icon: Icon, children, className, ...props }) {
  const look = {
    primary: 'bg-brand text-on-brand hover:opacity-90 font-medium',
    plain: 'border border-line bg-card text-ink hover:bg-sunk',
    quiet: 'text-soft hover:text-ink hover:bg-sunk',
    danger: 'border border-line bg-card text-bad hover:bg-bad/10',
  }[kind];
  return (
    <button type="button" {...props} disabled={busy || props.disabled}
      className={cx('inline-flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50', look, className)}>
      {busy ? <Loader2 size={16} className="animate-spin" aria-hidden /> : Icon && <Icon size={16} aria-hidden />}
      {children}
    </button>
  );
}

export function Field({ label, hint, error, children }) {
  const id = useId();
  return (
    <div>
      <label htmlFor={id} className="mb-1.5 block text-sm font-medium">{label}</label>
      {React.cloneElement(children, { id, 'aria-describedby': hint || error ? `${id}-note` : undefined, 'aria-invalid': !!error || undefined })}
      {(error || hint) && <p id={`${id}-note`} className={cx('mt-1.5 text-xs', error ? 'text-bad' : 'text-faint')}>{error || hint}</p>}
    </div>
  );
}

export const Input = React.forwardRef((props, ref) => <input ref={ref} {...props} className={cx('input', props.className)} />);
export const Select = (props) => <select {...props} className={cx('input', props.className)} />;

export function ErrorNote({ children }) {
  if (!children) return null;
  return (
    <div role="alert" className="flex items-start gap-2 rounded-lg border border-bad/40 bg-bad/10 px-3 py-2 text-sm">
      <AlertTriangle size={16} className="mt-0.5 shrink-0 text-bad" aria-hidden /><span>{children}</span>
    </div>
  );
}

export function Toggle({ checked, onChange, label, hint }) {
  return (
    <label className="flex cursor-pointer items-start gap-3">
      <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} className="mt-0.5 h-4 w-4 accent-orange-600" />
      <span><span className="block text-sm">{label}</span>{hint && <span className="block text-xs text-faint">{hint}</span>}</span>
    </label>
  );
}

export function Segmented({ value, onChange, options, label }) {
  const name = useId();
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex rounded-lg border border-line bg-sunk p-0.5">
      {options.map((o) => (
        <label key={o.value} className="relative cursor-pointer">
          <input type="radio" name={name} className="peer sr-only" checked={value === o.value} onChange={() => onChange(o.value)} />
          <span className={cx('block rounded-md px-3 py-1.5 text-sm transition-colors peer-focus-visible:outline peer-focus-visible:outline-orange-400', value === o.value ? 'bg-card text-ink shadow-sm' : 'text-soft hover:text-ink')}>
            {o.label}
          </span>
        </label>
      ))}
    </div>
  );
}

const STATUS = {
  queued: ['Waiting to start', CircleDashed, 'text-soft'],
  running: ['Working', Loader2, 'text-brand-ink'],
  waiting: ['Needs your OK', PauseCircle, 'text-warn'],
  verified: ['Done, checks passed', CheckCircle2, 'text-good'],
  unverified: ['Done, not verified', AlertTriangle, 'text-warn'],
  answered: ['Done, no changes', CheckCircle2, 'text-soft'],
  planned: ['Plan ready', CheckCircle2, 'text-good'],
  undone: ['Last changes undone', Undo2, 'text-soft'],
  stopped: ['Stopped early', StopCircle, 'text-warn'],
  cancelled: ['Cancelled', StopCircle, 'text-soft'],
  failed: ['Failed', XCircle, 'text-bad'],
};
export const isActive = (status) => ['queued', 'running', 'waiting'].includes(status);
export const outcomeOf = (run) => (run.status === 'completed' ? run.result?.outcome || 'answered' : run.status);

export function Status({ run, compact }) {
  const [label, Icon, color] = STATUS[outcomeOf(run)] || STATUS.queued;
  return (
    <span className={cx('inline-flex items-center gap-1.5 text-xs font-medium', color)} title={label}>
      <Icon size={14} className={Icon === Loader2 ? 'animate-spin' : ''} aria-hidden />
      <span className={compact ? 'sr-only' : ''}>{label}</span>
    </span>
  );
}

export function CopyButton({ text, label = 'Copy' }) {
  const [done, setDone] = useState(false);
  return (
    <Button kind="quiet" icon={done ? Check : Copy} onClick={async () => {
      await navigator.clipboard.writeText(typeof text === 'function' ? await text() : text);
      setDone(true);
      setTimeout(() => setDone(false), 1500);
    }}>{done ? 'Copied' : label}</Button>
  );
}

const ToastContext = createContext(() => {});
export const useToast = () => useContext(ToastContext);

export function ToastProvider({ children }) {
  const [items, setItems] = useState([]);
  const push = useCallback((text, kind = 'info') => {
    const id = Math.random();
    setItems((x) => [...x, { id, text, kind }]);
    setTimeout(() => setItems((x) => x.filter((i) => i.id !== id)), kind === 'error' ? 8000 : 4000);
  }, []);
  return (
    <ToastContext.Provider value={push}>
      {children}
      <div aria-live="polite" className="pointer-events-none fixed inset-x-4 bottom-4 z-50 flex flex-col items-end gap-2">
        {items.map((t) => (
          <div key={t.id} className="panel pointer-events-auto flex max-w-md items-start gap-2 px-4 py-3 text-sm shadow-lg">
            {t.kind === 'error' ? <AlertTriangle size={16} className="mt-0.5 shrink-0 text-bad" /> : <Check size={16} className="mt-0.5 shrink-0 text-good" />}
            <span>{t.text}</span>
            <button type="button" aria-label="Dismiss" className="text-faint hover:text-ink" onClick={() => setItems((x) => x.filter((i) => i.id !== t.id))}><X size={14} /></button>
          </div>
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export const tokens = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1000 ? `${(n / 1000).toFixed(n >= 1e5 ? 0 : 1)}k` : `${n || 0}`);
export const duration = (ms) => (ms < 1000 ? `${Math.round(ms)} ms` : ms < 60_000 ? `${(ms / 1000).toFixed(1)} s` : `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`);
export function ago(ts) {
  const m = Math.round((Date.now() - ts) / 60_000);
  if (m < 1) return 'just now';
  if (m < 60) return `${m} min ago`;
  if (m < 1440) return `${Math.round(m / 60)} h ago`;
  return new Date(ts).toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
}

/** What to do on this page and what comes out, in three steps. */
export const HowItGoes = ({ steps, className }) => (
  <ol aria-label="How it goes" className={cx('grid gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-3', className)}>
    {steps.map(([title, text], i) => (
      <li key={title} className="bg-card p-4 text-sm"><p className="flex items-center gap-2.5 font-medium"><span aria-hidden className="grid h-5 w-5 shrink-0 place-items-center rounded-full bg-zinc-800 text-xs text-soft">{i + 1}</span>{title}</p><p className="mt-1.5 leading-relaxed text-soft">{text}</p></li>))}
  </ol>);
