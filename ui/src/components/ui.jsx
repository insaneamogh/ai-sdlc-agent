import React from 'react';
import { AlertTriangle, CheckCircle2, HelpCircle, Loader2, PauseCircle, XCircle } from 'lucide-react';

export const Card = ({ title, aside, children, className = '' }) => (
  <section className={`bg-zinc-900/50 border border-zinc-800 rounded-xl p-5 ${className}`}>
    {title && (
      <div className="flex items-center justify-between gap-4 mb-4">
        <h3 className="font-semibold text-zinc-200">{title}</h3>
        {aside}
      </div>
    )}
    {children}
  </section>
);

const STATES = {
  running: ['Running', Loader2, 'bg-orange-950 text-orange-300 border-orange-800'],
  verified: ['Verified', CheckCircle2, 'bg-emerald-950 text-emerald-300 border-emerald-800'],
  unverified: ['Unverified', HelpCircle, 'bg-yellow-950 text-yellow-300 border-yellow-800'],
  rejected: ['Verification failed', XCircle, 'bg-red-950 text-red-300 border-red-800'],
  failed: ['Failed', XCircle, 'bg-red-950 text-red-300 border-red-800'],
  interrupted: ['Interrupted', PauseCircle, 'bg-zinc-800 text-zinc-300 border-zinc-700'],
  completed: ['Completed', CheckCircle2, 'bg-zinc-800 text-zinc-300 border-zinc-700'],
};

/** What happened to a run. A finished run shows its verdict, never just "completed". */
export const RunBadge = ({ run }) => {
  const key =
    run.status === 'completed' && run.verdict ? (run.verdict === 'failed' ? 'rejected' : run.verdict) : run.status;
  const [label, Icon, style] = STATES[key];
  return (
    <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border text-xs font-medium whitespace-nowrap ${style}`}>
      <Icon size={13} className={key === 'running' ? 'animate-spin' : ''} />
      {label}
    </span>
  );
};

export const Alert = ({ children }) => (
  <div role="alert" className="flex items-start gap-3 bg-red-950/40 border border-red-800 rounded-xl p-4 text-sm text-red-200">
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
