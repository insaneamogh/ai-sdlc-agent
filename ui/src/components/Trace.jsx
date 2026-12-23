import React, { useState } from 'react';
import { Bot, ChevronDown, ChevronRight, Wrench } from 'lucide-react';
import { getSpan } from '../api';
import { Alert, Card, count, duration } from './ui';

export const STEP_NAMES = {
  ContextLoader: 'Load repository',
  RequirementAnalyzer: 'Analyze requirements',
  CodeGenerator: 'Write code',
  TestGenerator: 'Write tests',
  Verifier: 'Verify',
  Repair: 'Repair',
  Reviser: 'Revise',
  Examiner: 'Run checks',
  Reviewer: 'Review',
};

const TOOLS = {
  explore: 'Explored', impact: 'Checked the impact of', search: 'Searched for', list_files: 'Listed files', read_file: 'Read',
  team_graph: 'Asked the team graph', edit_file: 'Edited', replace_symbol: 'Rewrote part of', write_file: 'Created',
  delete_file: 'Deleted', check_code: 'Checked the code', run_tests: 'Ran tests',
};

/** What a model or tool call did, in a few words. */
export const describe = (span) =>
  span.kind === 'model' ? `Model turn ${span.attempt}` : `${TOOLS[span.name] || `Used ${span.name.replace('__', ': ')}`}${span.detail && span.detail !== '*' ? ` ${span.detail}` : ''}`;

const time = (iso) => new Date(iso).getTime();

function Row({ runId, span, offset, total }) {
  const [detail, setDetail] = useState(null);
  const [error, setError] = useState(null);
  const [open, setOpen] = useState(false);
  const Icon = span.kind === 'model' ? Bot : Wrench;
  const Chevron = open ? ChevronDown : ChevronRight;

  const toggle = () => {
    setOpen(!open);
    if (!open && !detail) getSpan(runId, span.id).then(setDetail).catch((e) => setError(e.message));
  };

  return (
    <li className="border-t border-zinc-800/70">
      <button type="button" aria-expanded={open} onClick={toggle} className="w-full text-left grid grid-cols-[1fr_auto] sm:grid-cols-[minmax(0,1fr)_12rem_4.5rem] items-center gap-x-4 px-3 py-2 text-sm hover:bg-zinc-800/40">
        <span className="flex items-center gap-2 min-w-0">
          <Chevron size={14} className="text-zinc-600 shrink-0" />
          <Icon size={14} className={`shrink-0 ${span.failed ? 'text-red-400' : span.kind === 'model' ? 'text-orange-400' : 'text-sky-400'}`} />
          <span className={`truncate ${span.failed ? 'text-red-300' : 'text-zinc-300'}`}>{describe(span)}</span>
          {span.input_tokens > 0 && <span className="hidden md:inline text-xs text-zinc-500 whitespace-nowrap">{count(span.input_tokens)} in, {count(span.output_tokens)} out</span>}
        </span>
        <span className="hidden sm:block relative h-2 rounded bg-zinc-800/60" aria-hidden="true">
          <span className={`absolute inset-y-0 rounded ${span.failed ? 'bg-red-500' : span.kind === 'model' ? 'bg-orange-500' : 'bg-sky-500'}`}
            style={{ left: `${Math.min(99, (100 * offset) / total)}%`, width: `${Math.max(1, Math.min(100, (100 * span.latency_ms) / total))}%` }} />
        </span>
        <span className="text-xs text-zinc-500 text-right tabular-nums">{duration(span.latency_ms)}</span>
      </button>
      {open && (
        <div className="px-3 pb-3 space-y-3">
          {error && <Alert>{error}</Alert>}
          {span.kind === 'model' && (
            <p className="text-xs text-zinc-500">
              {span.model}{span.input_tokens != null && ` · ${span.input_tokens.toLocaleString()} input tokens`}
              {span.cached_tokens > 0 && ` (${Math.round((100 * span.cached_tokens) / span.input_tokens)}% from cache)`}
              {span.output_tokens != null && ` · ${span.output_tokens.toLocaleString()} output tokens`}
            </p>
          )}
          {detail && [[span.kind === 'model' ? 'Sent' : 'Arguments', detail.input], [span.kind === 'model' ? 'Reply' : 'Result', detail.output]].map(([label, text]) => (
            <div key={label}>
              <h4 className="text-xs font-medium text-zinc-400 mb-1">{label}</h4>
              <pre className="p-3 bg-zinc-950 border border-zinc-800 rounded-lg text-xs text-zinc-300 overflow-auto max-h-96 whitespace-pre-wrap break-words">{text || '(empty)'}</pre>
            </div>
          ))}
        </div>
      )}
    </li>
  );
}

export default function Trace({ run, spans }) {
  return (
    <div className="space-y-4">
      {run.agents.map((step, index) => {
        const own = spans.filter((s) => s.step === index);
        const start = time(step.started_at);
        const total = Math.max(1, step.duration_ms ?? Math.max(0, ...own.map((s) => time(s.ended_at) - start)));
        return (
          <Card key={index} className="!p-0 overflow-hidden">
            <div className="flex items-center justify-between gap-4 px-4 py-3">
              <h3 className="text-sm font-medium">{STEP_NAMES[step.name]}</h3>
              <span className="text-xs text-zinc-500">
                {own.length > 0 && `${own.length} ${own.length === 1 ? 'call' : 'calls'} · `}{step.status === 'running' ? 'running' : duration(step.duration_ms)}
              </span>
            </div>
            {own.length > 0 && (
              <ol>{own.map((s) => <Row key={s.id} runId={run.request_id} span={s} total={total} offset={Math.max(0, time(s.ended_at) - s.latency_ms - start)} />)}</ol>
            )}
          </Card>
        );
      })}
    </div>
  );
}
