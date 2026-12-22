import React, { useEffect, useState } from 'react';
import { ArrowLeft, CheckCircle2, Download, GitPullRequest, Loader2, MinusCircle, RotateCw, XCircle } from 'lucide-react';
import { createPullRequest, followRun, patchUrl, resumeRun } from '../api';
import FileDiff from './Diff';
import { Alert, Button, Card, List, RunBadge } from './ui';

const STEP_NAMES = {
  ContextLoader: 'Load repository',
  RequirementAnalyzer: 'Analyze requirements',
  CodeGenerator: 'Generate code',
  TestGenerator: 'Generate tests',
  Verifier: 'Verify',
  Repair: 'Repair',
};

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

const seconds = (ms) => (ms == null ? '' : ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`);

function Steps({ run }) {
  return (
    <Card title="Steps">
      <ol className="space-y-3">
        {run.agents.map((step, i) => {
          const rejected = step.result?.verdict === 'failed' || step.result?.error;
          const unsure = step.result?.verdict === 'unverified';
          return (
            <li key={i} className="flex items-center gap-3 text-sm">
              <StateIcon state={rejected ? 'failed' : unsure ? 'skipped' : step.status} />
              <span className="text-zinc-200 flex-1">{STEP_NAMES[step.name]}</span>
              <span className="text-zinc-500 text-xs text-right">
                {step.result && !step.result.error &&
                  Object.entries(step.result).map(([k, v]) => (k === 'verdict' ? v : `${v} ${k.replace('_', ' ')}`)).join(', ')}
                {step.duration_ms != null && ` · ${seconds(step.duration_ms)}`}
              </span>
            </li>
          );
        })}
      </ol>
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
      {run.files.map((f, i) => <FileDiff key={f.filepath} file={f} open={i < 3} />)}
      {[['Integration steps', run.integration_steps], ['New dependencies', run.dependencies_required]].map(([title, items]) =>
        items.length > 0 && <Card key={title} title={title}><List items={items} /></Card>)}
    </div>
  );
}

function Verification({ run }) {
  return (
    <div className="space-y-4">
      {run.verification?.checks.map((check) => (
        <Card key={check.name}>
          <div className="flex items-start gap-3">
            <StateIcon state={check.status} />
            <div className="min-w-0 flex-1">
              <h3 className="text-sm font-medium text-zinc-200">{check.name.replace('_', ' ')}</h3>
              <p className="text-sm text-zinc-400">{check.summary}</p>
              {check.output && (
                <pre className="mt-3 p-3 bg-zinc-950 rounded-lg text-xs text-zinc-400 overflow-auto max-h-80">{check.output}</pre>
              )}
            </div>
          </div>
        </Card>
      ))}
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

function ModelCalls({ run }) {
  return (
    <Card>
      <div className="overflow-x-auto">
        <table className="w-full text-sm text-left">
          <thead className="text-xs text-zinc-500">
            <tr>{['Step', 'Attempt', 'Model', 'Input tokens', 'Output tokens', 'Time'].map((h) => <th key={h} className="pb-2 pr-4 font-medium">{h}</th>)}</tr>
          </thead>
          <tbody className="text-zinc-300">
            {run.model_calls.map((c, i) => (
              <tr key={i} className="border-t border-zinc-800">
                {[STEP_NAMES[c.agent], c.attempt, c.model, c.input_tokens ?? 'unknown', c.output_tokens ?? 'unknown', seconds(c.latency_ms)].map((v, j) => (
                  <td key={j} className="py-2 pr-4">{v}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Card>
  );
}

export default function Run({ runId, config }) {
  const [run, setRun] = useState(null);
  const [error, setError] = useState(null);
  const [follow, setFollow] = useState(0);
  const [tab, setTab] = useState(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => followRun(runId, setRun, (e) => setError(e.message)), [runId, follow]);

  const act = async (action) => {
    setBusy(true);
    setError(null);
    try {
      await action();
      setFollow((n) => n + 1);
    } catch (e) {
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const publish = () => {
    const warning = run.verdict === 'verified' ? '' : ' This change is NOT verified.';
    if (window.confirm(`Open a draft pull request on ${run.context.repo}?${warning}`)) {
      act(() => createPullRequest(runId));
    }
  };

  const back = (
    <a href="#/" className="inline-flex items-center gap-2 text-sm text-zinc-400 hover:text-zinc-200">
      <ArrowLeft size={15} /> All runs
    </a>
  );
  if (!run) {
    return <div className="space-y-4">{back}{error ? <Alert>{error}</Alert> : <p className="text-zinc-500">Loading…</p>}</div>;
  }

  const tabs = [
    run.requirements.length > 0 && ['Requirements', Requirements],
    run.files.length > 0 && ['Changes', Changes],
    run.verification && ['Verification', Verification],
    run.model_calls.length > 0 && ['Model calls', ModelCalls],
  ].filter(Boolean);
  const [active, Panel] = tabs.find(([name]) => name === tab) || tabs[0] || [];
  const canPublish =
    config?.pr_creation_enabled && run.status === 'completed' && run.files.length > 0 && run.context?.repo &&
    run.verdict !== 'failed' && !run.pull_request_url;

  return (
    <div className="space-y-6">
      {back}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold text-white break-words">{run.ticket.title}</h1>
          <p className="mt-1 text-sm text-zinc-500">
            {run.ticket_id} · {run.model}{run.context?.repo && ` · ${run.context.repo}@${run.context.base_sha.slice(0, 7)}`}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <RunBadge run={run} />
          {['failed', 'interrupted'].includes(run.status) && (
            <Button primary disabled={busy} onClick={() => act(() => resumeRun(runId))}><RotateCw size={15} /> Resume</Button>
          )}
          {run.files.length > 0 && run.status !== 'running' && (
            <a href={patchUrl(runId)} className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium bg-zinc-800 hover:bg-zinc-700">
              <Download size={15} /> Patch
            </a>
          )}
          {canPublish && <Button primary disabled={busy} onClick={publish}><GitPullRequest size={15} /> Open draft PR</Button>}
          {run.pull_request_url && <a href={run.pull_request_url} target="_blank" rel="noreferrer" className="text-sm text-orange-400 underline">View pull request</a>}
        </div>
      </div>

      {error && <Alert>{error}</Alert>}
      {run.error && <Alert>{run.error}</Alert>}

      <div className="grid lg:grid-cols-3 gap-6 items-start">
        <Steps run={run} />
        <div className="lg:col-span-2 min-w-0 space-y-4">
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
          {Panel ? <Panel run={run} /> : run.status === 'running' && <p className="text-zinc-500 text-sm">Results appear here as each step finishes.</p>}
        </div>
      </div>
    </div>
  );
}
