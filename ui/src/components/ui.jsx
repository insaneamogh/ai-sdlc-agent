import React, { useCallback, useState } from 'react';
import { AlertTriangle, CheckCircle2, HelpCircle, Loader2, PauseCircle, StopCircle, XCircle } from 'lucide-react';

/** Runs one async action at a time and keeps its error for display. */
export function useAction() {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const run = useCallback(async (action) => {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  }, []);
  return { busy, error, setError, run };
}

export const Card = ({ title, aside, children, className = '' }) => (
  <section className={`bg-zinc-900/60 border border-zinc-800 rounded-2xl p-5 shadow-lg shadow-black/20 ${className}`}>
    {title && (
      <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2 mb-4">
        <h2 className="font-semibold text-zinc-100">{title}</h2>
        {aside}
      </div>
    )}
    {children}
  </section>
);

export const Field = ({ label, hint, children }) => (
  <label className="block">
    <span className="block text-sm font-medium text-zinc-300 mb-1.5">
      {label} {hint && <span className="font-normal text-zinc-500">{hint}</span>}
    </span>
    {children}
  </label>
);

const STATES = {
  running: ['Running', Loader2, 'bg-orange-950/70 text-orange-300 border-orange-800'],
  waiting: ['Needs approval', PauseCircle, 'bg-orange-950/70 text-orange-300 border-orange-800'],
  verified: ['Verified', CheckCircle2, 'bg-emerald-950/70 text-emerald-300 border-emerald-800'],
  unverified: ['Unverified', HelpCircle, 'bg-yellow-950/70 text-yellow-300 border-yellow-800'],
  clean: ['No problems found', CheckCircle2, 'bg-emerald-950/70 text-emerald-300 border-emerald-800'],
  comments: ['Minor problems', HelpCircle, 'bg-yellow-950/70 text-yellow-300 border-yellow-800'],
  changes_requested: ['Problems found', XCircle, 'bg-red-950/70 text-red-300 border-red-800'],
  rejected: ['Verification failed', XCircle, 'bg-red-950/70 text-red-300 border-red-800'],
  failed: ['Failed', XCircle, 'bg-red-950/70 text-red-300 border-red-800'],
  interrupted: ['Interrupted', PauseCircle, 'bg-zinc-800 text-zinc-300 border-zinc-700'],
  cancelled: ['Stopped', StopCircle, 'bg-zinc-800 text-zinc-300 border-zinc-700'],
  completed: ['Completed', CheckCircle2, 'bg-zinc-800 text-zinc-300 border-zinc-700'],
};

/** What happened to a run. A finished run shows its verdict, never just "completed". */
export const RunBadge = ({ run, plain }) => {
  const key =
    run.status === 'completed' && run.verdict ? (run.verdict === 'failed' ? 'rejected' : run.verdict) : run.status;
  const [label, Icon, full] = STATES[key];
  const style = plain ? `!border-0 !bg-transparent !p-0 ${full.split(' ')[1]}` : full;
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-xs font-medium whitespace-nowrap ${style}`}>
      <Icon size={13} className={key === 'running' ? 'animate-spin' : ''} />
      {label}
    </span>
  );
};

export const Alert = ({ children }) => (
  <div role="alert" className="flex items-start gap-3 bg-red-950/40 border border-red-900 rounded-xl p-3.5 text-sm text-red-200">
    <AlertTriangle size={16} className="mt-0.5 shrink-0" />
    <div className="min-w-0 break-words">{children}</div>
  </div>
);

export const Button = ({ primary, className = '', ...props }) => (
  <button
    type="button"
    className={`inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium transition-colors disabled:opacity-50 disabled:cursor-not-allowed ${
      primary ? 'bg-orange-700 hover:bg-orange-600 text-white' : 'bg-zinc-800 hover:bg-zinc-700 text-zinc-200'
    } ${className}`}
    {...props}
  />
);

export const List = ({ items }) => (
  <ul className="space-y-1.5 text-sm text-zinc-300 list-disc pl-5">
    {items.map((item, i) => <li key={i}>{item}</li>)}
  </ul>
);

export const duration = (ms) => {
  if (ms == null) return '';
  if (ms < 1000) return `${Math.round(ms)} ms`;
  if (ms < 60_000) return `${(ms / 1000).toFixed(1)} s`;
  return `${Math.floor(ms / 60_000)} min ${Math.round((ms % 60_000) / 1000)} s`;
};

export const count = (n) => (n < 10_000 ? n.toLocaleString() : n < 1e6 ? `${(n / 1000).toFixed(1)}k` : `${(n / 1e6).toFixed(2)}M`);
