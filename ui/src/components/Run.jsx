import React, { useEffect, useState } from 'react';
import { ArrowLeft, CheckCircle2, Download, GitPullRequest, Loader2, MessageSquare, MinusCircle, RotateCw, Square, XCircle } from 'lucide-react';
import { cancelRun, createPullRequest, followRun, patchUrl, resumeRun } from '../api';
import FileDiff from './Diff';
import { Approval, Conversation, PullRequest } from './Reply';
import Review from './Review';
import Trace, { describe, STEP_NAMES } from './Trace';
import { Alert, Button, Card, count, duration, List, RunBadge, useAction } from './ui';

const ICONS = {
  passed: [CheckCircle2, 'text-emerald-400'],
  completed: [CheckCircle2, 'text-emerald-400'],
  failed: [XCircle, 'text-red-400'],
  skipped: [MinusCircle, 'text-yellow-400'],
  running: [Loader2, 'text-orange-400 animate-spin'],
};

const StateIcon = ({ state }) => {
  const [Icon, style] = ICONS[state];
  return <Icon size={17} aria-label={state} className={`shrink-0 ${style}`} />;
};

const ONE = { problems: 'problem', files: 'file', requirements: 'requirement', tests: 'test', symbols: 'symbol', files_changed: 'file changed' };

const outcome = (result) => {
  if (!result || result.error) return '';
  return Object.entries(result).map(([k, v]) => (k === 'verdict' ? v : `${v} ${v === 1 ? ONE[k] || k : k.replace('_', ' ')}`)).join(', ');
};

function Steps({ run, spans }) {
  return (
    <Card title="Progress">
      <ol>
        {run.agents.map((step, i) => {
          const rejected = step.result?.verdict === 'failed' || step.result?.error;
          const unsure = step.result?.verdict === 'unverified';
          const recent = step.status === 'running' ? spans.filter((s) => s.step === i).slice(-4) : [];
          return (
            <li key={i} className="relative flex gap-3 pb-5 last:pb-0">
              {i < run.agents.length - 1 && <span className="absolute left-2 top-6 bottom-1 w-px bg-zinc-800" />}
              <StateIcon state={rejected ? 'failed' : unsure ? 'skipped' : step.status} />
              <div className="min-w-0 flex-1 -mt-0.5">
                <p className="flex justify-between gap-3 text-sm text-zinc-200">
                  {STEP_NAMES[step.name]} <span className="text-xs text-zinc-500 tabular-nums">{duration(step.duration_ms)}</span>
                </p>
                <p className="text-xs text-zinc-500">{outcome(step.result)}</p>
                {step.status === 'running' && (
                  <ul className="mt-1.5 space-y-1 text-xs text-zinc-400" aria-live="polite">
                    {recent.map((s) => <li key={s.id} className="truncate">{describe(s)}</li>)}
                    <li className="text-orange-300/80 animate-pulse">Working…</li>
                  </ul>
                )}
              </div>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

function Usage({ run, spans }) {
  const sum = (key) => spans.reduce((total, s) => total + (s[key] || 0), 0);
  const input = sum('input_tokens');
  const spent = run.agents.reduce((total, step) => total + (step.duration_ms || 0), 0);
  const facts = [
    ['Time', duration(spent)],
    ['Model turns', spans.filter((s) => s.kind === 'model').length],
    ['Tool calls', spans.filter((s) => s.kind === 'tool').length],
    ['Input tokens', input ? `${count(input)}${sum('cached_tokens') ? ` (${Math.round((100 * sum('cached_tokens')) / input)}% cached)` : ''}` : '0'],
    ['Output tokens', count(sum('output_tokens'))],
    run.context?.graph && ['Code graph', `${count(run.context.graph.symbols)} symbols`],
    ...Object.entries(run.context?.connectors || {}).map(([name, state]) => [name, typeof state === 'number' ? `${state} ${state === 1 ? 'tool' : 'tools'}` : state]),
  ].filter(Boolean);
  return (
    <Card>
      <dl className="grid grid-cols-2 gap-4">
        {facts.map(([label, value]) => (
          <div key={label}>
            <dt className="text-xs text-zinc-500">{label}</dt>
            <dd className="text-sm text-zinc-200 tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </Card>
  );
}

function Requirements({ run }) {
  return (
    <div className="space-y-4">
      <p className="text-zinc-300">{run.context_summary}</p>
      {run.requirements.map((r) => {
        const files = run.files.filter((f) => f.implements_requirements.includes(r.id));
        const tests = run.tests.filter((t) => t.covers_requirements.includes(r.id));
        return (
          <Card key={r.id}>
            <div className="flex flex-wrap items-center gap-2 text-xs text-zinc-400">
              <span className="font-mono text-sm text-orange-400">{r.id}</span>
              <span>{r.type}</span>·<span>{r.priority} priority</span>
            </div>
            <p className="mt-1.5 mb-3 text-zinc-100">{r.description}</p>
            {r.acceptance_criteria.length > 0 && <List items={r.acceptance_criteria} />}
            {[['Edge cases', r.edge_cases], ['Open questions', r.ambiguities]].map(([label, items]) =>
              items.length > 0 && (
                <div key={label} className="mt-3">
                  <h4 className="text-xs text-zinc-500 mb-1">{label}</h4>
                  <List items={items} />
                </div>
              ))}
            {(files.length > 0 || tests.length > 0) && (
              <p className="mt-3 pt-3 border-t border-zinc-800 font-mono text-xs text-zinc-400 break-words">
                {[...files.map((f) => f.filepath), ...tests.map((t) => t.name)].join(' · ')}
              </p>
            )}
          </Card>
        );
      })}
      {run.assumptions.length > 0 && <Card title="Assumptions"><List items={run.assumptions} /></Card>}
    </div>
  );
}

function Changes({ run }) {
  return (
    <div className="space-y-4">
      {run.other_files.length > 0 && <Card title="Also changed"><p className="font-mono text-xs text-zinc-400 break-all">{run.other_files.join(', ')}</p></Card>}
      {run.files.map((f, i) => <FileDiff key={f.filepath} file={f} open={i < 3} />)}
      {[['Integration steps', run.integration_steps], ['New dependencies', run.dependencies_required]].map(([title, items]) =>
        items.length > 0 && <Card key={title} title={title}><List items={items} /></Card>)}
    </div>
  );
}

const CHECK_NAMES = {
  syntax: 'Syntax',
  requirement_coverage: 'Every requirement has a test',
  secrets: 'No credentials in the code',
  types: 'Types and names',
  tests: 'New tests',
  existing_tests: 'Existing tests',
};

function Verification({ run }) {
  return (
    <div className="space-y-4">
      {run.verification?.checks.map((check) => (
        <Card key={check.name}>
          <div className="flex items-start gap-3">
            <StateIcon state={check.status} />
            <div className="min-w-0 flex-1">
              <h3 className="text-sm font-medium text-zinc-200">{CHECK_NAMES[check.name] || check.name}</h3>
              <p className="text-sm text-zinc-400">{check.summary}</p>
              {check.output && (
                <pre className="mt-3 p-3 bg-zinc-950 rounded-lg text-xs text-zinc-400 overflow-auto max-h-80">{check.output}</pre>
              )}
            </div>
          </div>
        </Card>
      ))}
      {run.verification?.impact && <Impact impact={run.verification.impact} />}
      {run.repair_error && <Alert>Repair gave up: {run.repair_error}</Alert>}
      {run.repairs.map((repair, i) => (
        <Card key={i} title={`Repair ${i + 1}`}>
          <p className="text-sm text-zinc-300">{repair.diagnosis}</p>
          <p className="mt-2 text-xs text-zinc-500">
            After: {repair.failures.join('; ')}. Changed: <span className="font-mono">{repair.files_changed.join(', ')}</span>
          </p>
        </Card>
      ))}
    </div>
  );
}

function Impact({ impact }) {
  const groups = [['Changed', impact.changed], ['May be affected', impact.dependents], ['Tests that reach it', impact.tests]];
  if (!groups.some(([, items]) => items?.length)) return null;
  return (
    <Card title="Impact">
      <div className="space-y-4">
        {groups.map(([label, items]) => items?.length > 0 && (
          <div key={label}>
            <h3 className="text-xs text-zinc-500 mb-1.5">{label}</h3>
            <ul className="flex flex-wrap gap-1.5">
              {items.slice(0, 30).map((item) => <li key={item} className="font-mono text-xs bg-zinc-800/80 rounded px-2 py-1 break-all">{item}</li>)}
              {items.length > 30 && <li className="text-xs text-zinc-500 py-1">and {items.length - 30} more</li>}
            </ul>
          </div>
        ))}
      </div>
    </Card>
  );
}

export default function Run({ runId, user }) {
  const [run, setRun] = useState(null);
  const [spans, setSpans] = useState([]);
  const [loadError, setLoadError] = useState(null);
  const [follow, setFollow] = useState(0);
  const [tab, setTab] = useState(null);
  const { busy, error, run: act } = useAction();

  useEffect(() => followRun(runId, setRun, setSpans, (e) => setLoadError(e.message)), [runId, follow]);

  const change = (action) => act(async () => {
    await action(runId);
    setFollow((n) => n + 1);
  });

  const publish = () => {
    const warning = run.verdict === 'verified' ? '' : ' This change is NOT verified.';
    const question = run.pull_request_url ? 'Push these changes to the pull request' : `Open a draft pull request on ${run.context.repo}`;
    if (window.confirm(`${question}?${warning}`)) {
      change(createPullRequest);
    }
  };

  const back = (
    <a href="#/tickets" className="inline-flex items-center gap-2 text-sm text-zinc-400 hover:text-zinc-200 lg:hidden">
      <ArrowLeft size={15} /> Runs
    </a>
  );
  if (!run) {
    return <div className="space-y-4">{back}{loadError ? <Alert>{loadError}</Alert> : <p className="text-zinc-500">Loading…</p>}</div>;
  }

  const reviewing = run.action === 'review_pull_request';
  const tabs = [
    run.review && ['Review', Review],
    run.requirements.length > 0 && ['Requirements', Requirements],
    run.files.length > 0 && ['Changes', Changes],
    run.verification && [reviewing ? 'Checks' : 'Verification', Verification],
    run.agents.length > 0 && ['Trace', Trace],
  ].filter(Boolean);
  const [active, Panel] = tabs.find(([name]) => name === tab) || tabs[0] || [];
  const canPublish =
    user.can_create_pull_requests && run.status === 'completed' && run.files.length > 0 && !reviewing && run.context?.base_branch &&
    run.verdict !== 'failed' && (!run.pull_request_url || run.pull_request_outdated);
  const refresh = () => setFollow((n) => n + 1);

  return (
    <div className="space-y-6">
      {back}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold text-white break-words">{run.ticket.title}</h1>
          <p className="mt-1 text-sm text-zinc-500">
            {run.ticket.url ? <a className="link" href={run.ticket.url} target="_blank" rel="noreferrer">{run.ticket_id}</a> : run.ticket_id} · {run.model}{run.context?.repo && ` · ${run.context.repo}@${run.context.base_sha.slice(0, 7)}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <RunBadge run={run} />
          {run.status === 'running' && <Button disabled={busy} onClick={() => change(cancelRun)}><Square size={13} /> Stop</Button>}
          {['failed', 'interrupted', 'cancelled'].includes(run.status) && (
            <Button primary disabled={busy} onClick={() => change(resumeRun)}><RotateCw size={15} /> Resume</Button>
          )}
          {run.files.length > 0 && !reviewing && run.status !== 'running' && (
            <a href={patchUrl(runId)} className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium bg-zinc-800 hover:bg-zinc-700">
              <Download size={15} /> Patch
            </a>
          )}
          {run.status === 'completed' && !reviewing && run.provider !== 'demo' && (
            <Button onClick={() => document.getElementById('reply')?.querySelector('textarea')?.focus()}><MessageSquare size={15} /> Reply</Button>
          )}
          {canPublish && <Button primary disabled={busy} onClick={publish}><GitPullRequest size={15} /> {run.pull_request_url ? 'Push changes to PR' : 'Open draft PR'}</Button>}
          {run.pull_request_url && <a href={run.pull_request_url} target="_blank" rel="noreferrer" className="text-sm text-orange-400 underline">View pull request</a>}
        </div>
      </div>

      {(error || loadError) && <Alert>{error || loadError}</Alert>}
      {run.error && <Alert>{run.error}</Alert>}

      <div className="grid grid-cols-1 xl:grid-cols-[20rem_minmax(0,1fr)] gap-6 items-start">
        <div className="space-y-6 min-w-0"><Steps run={run} spans={spans} /><Usage run={run} spans={spans} /></div>
        <div className="min-w-0 space-y-4">
          {run.status === 'waiting' && <Approval run={run} onChange={refresh} />}
          {tabs.length > 0 && (
            <div className="flex flex-wrap gap-1 border-b border-zinc-800" role="tablist">
              {tabs.map(([name]) => (
                <button key={name} type="button" role="tab" aria-selected={name === active} onClick={() => setTab(name)}
                  className={`px-4 py-2.5 text-sm border-b-2 -mb-px ${name === active ? 'border-orange-500 text-white' : 'border-transparent text-zinc-400 hover:text-zinc-200'}`}>
                  {name}
                </button>
              ))}
            </div>
          )}
          {Panel ? <Panel run={run} spans={spans} user={user} onChange={refresh} onOpen={(id) => { window.location.hash = `/runs/${id}`; }} /> : run.status === 'running' && <p className="text-zinc-500 text-sm">Results appear here as each step finishes.</p>}
          {run.pull_request_url && user.can_create_pull_requests && <PullRequest run={run} onChange={refresh} />}
          <div id="reply"><Conversation run={run} onChange={refresh} /></div>
        </div>
      </div>
    </div>
  );
}
