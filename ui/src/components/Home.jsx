import React, { useEffect, useState } from 'react';
import { Play } from 'lucide-react';
import { listRuns, startRun } from '../api';
import { Alert, Button, Card, RunBadge } from './ui';

const ACTIONS = [
  ['full_pipeline', 'Full pipeline', 'Requirements, code and tests, then verify and repair'],
  ['analyze_requirements', 'Requirements only', 'Turn the ticket into testable requirements'],
  ['generate_code', 'Requirements and code', 'No tests, so the result stays unverified'],
  ['generate_tests', 'Requirements and tests', 'Tests for code that is already in the repository'],
];

const INPUT =
  'w-full bg-zinc-950 border border-zinc-700 rounded-lg px-3 py-2.5 text-sm text-zinc-100 placeholder:text-zinc-500 focus:border-orange-500';

const Field = ({ label, hint, children }) => (
  <label className="block">
    <span className="block text-sm font-medium text-zinc-300 mb-1.5">
      {label} {hint && <span className="font-normal text-zinc-500">{hint}</span>}
    </span>
    {children}
  </label>
);

export default function Home({ config, onOpen }) {
  const [typed, setTyped] = useState(false);
  const [form, setForm] = useState({ action: 'full_pipeline' });
  const [runs, setRuns] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    listRuns().then(setRuns).catch((e) => setError(e.message));
  }, []);

  const set = (key) => (event) => setForm({ ...form, [key]: event.target.value });

  const start = async (body) => {
    setBusy(true);
    setError(null);
    try {
      onOpen((await startRun(body)).request_id);
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };

  const submit = (event) => {
    event.preventDefault();
    const { ticket_id, title, description, acceptance_criteria, ...rest } = form;
    start({ ...rest, ...(typed ? { title, description, acceptance_criteria } : { ticket_id }) });
  };

  return (
    <div className="max-w-2xl mx-auto space-y-6">
      <div>
        <h1 className="text-3xl font-bold text-white">From ticket to checked change</h1>
        <p className="mt-2 text-zinc-400">
          The agent works out the requirements, writes code and tests, and verifies the result before you review it.
        </p>
      </div>

      {config?.provider === 'demo' && (
        <Card title="Demo mode" aside={
          <Button primary disabled={busy} onClick={() => start({ ticket_id: config.demo_ticket })}>
            <Play size={15} /> Run the demo
          </Button>
        }>
          <p className="text-sm text-zinc-400">
            No model is configured. The demo plays a bundled answer for sample ticket {config.demo_ticket}; its tests
            really run. Set OPENAI_API_KEY in .env and restart to work on your own tickets.
          </p>
        </Card>
      )}

      {error && <Alert>{error}</Alert>}

      <form onSubmit={submit}>
        <Card className="space-y-5">
          <div className="flex gap-2" role="group" aria-label="Ticket source">
            {[[false, 'Look up a ticket'], [true, 'Write a ticket']].map(([value, label]) => (
              <button
                key={label}
                type="button"
                aria-pressed={typed === value}
                onClick={() => setTyped(value)}
                className={`px-3 py-1.5 rounded-lg text-sm ${typed === value ? 'bg-zinc-700 text-white' : 'text-zinc-400 hover:text-zinc-200'}`}
              >
                {label}
              </button>
            ))}
          </div>

          {typed ? (
            <>
              <Field label="Title">
                <input className={INPUT} required value={form.title || ''} onChange={set('title')} />
              </Field>
              <Field label="Description">
                <textarea className={INPUT} required rows={5} value={form.description || ''} onChange={set('description')} />
              </Field>
              <Field label="Acceptance criteria" hint="(optional)">
                <textarea className={INPUT} rows={3} value={form.acceptance_criteria || ''} onChange={set('acceptance_criteria')} />
              </Field>
            </>
          ) : (
            <Field label="Ticket" hint={config?.jira_configured ? '(Jira key or GitHub issue)' : '(GitHub issue, or a sample: PROJ-123 to PROJ-127)'}>
              <input className={INPUT} required={!form.github_pr} placeholder="PROJ-125 or owner/repo#12" value={form.ticket_id || ''} onChange={set('ticket_id')} />
            </Field>
          )}

          <div className="grid sm:grid-cols-2 gap-5">
            <Field label="GitHub repository" hint="(optional)">
              <input className={INPUT} placeholder="owner/repo" value={form.github_repo || ''} onChange={set('github_repo')} />
            </Field>
            <Field label="Related pull request" hint="(optional)">
              <input className={INPUT} placeholder="owner/repo#42 or URL" value={form.github_pr || ''} onChange={set('github_pr')} />
            </Field>
          </div>

          <fieldset>
            <legend className="text-sm font-medium text-zinc-300 mb-2">What to do</legend>
            <div className="grid sm:grid-cols-2 gap-2">
              {ACTIONS.map(([value, label, hint]) => (
                <label key={value} className={`flex gap-3 p-3 rounded-lg border cursor-pointer ${form.action === value ? 'border-orange-600 bg-orange-950/30' : 'border-zinc-800 hover:border-zinc-600'}`}>
                  <input type="radio" name="action" value={value} checked={form.action === value} onChange={set('action')} className="mt-1 accent-orange-600" />
                  <span>
                    <span className="block text-sm text-zinc-200">{label}</span>
                    <span className="block text-xs text-zinc-500 mt-0.5">{hint}</span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>

          <div className="flex flex-wrap items-end gap-3">
            {config?.provider !== 'demo' && (
              <div className="flex-1 min-w-[12rem]">
                <Field label="Model" hint="(optional)">
                  <input className={INPUT} placeholder={config?.model} value={form.model || ''} onChange={set('model')} />
                </Field>
              </div>
            )}
            <Button primary type="submit" disabled={busy}>
              <Play size={15} /> {busy ? 'Starting…' : 'Start run'}
            </Button>
          </div>
        </Card>
      </form>

      {runs.length > 0 && (
        <Card title="Recent runs">
          <ul className="divide-y divide-zinc-800">
            {runs.map((run) => (
              <li key={run.request_id}>
                <a href={`#/runs/${run.request_id}`} className="flex items-center gap-4 py-3 hover:bg-zinc-800/40">
                  <span className="min-w-0 flex-1">
                    <span className="block text-sm text-zinc-200 truncate">{run.ticket.title}</span>
                    <span className="block text-xs text-zinc-500">
                      {run.ticket_id} · {run.model} · {new Date(run.started_at).toLocaleString()}
                    </span>
                  </span>
                  <RunBadge run={run} />
                </a>
              </li>
            ))}
          </ul>
        </Card>
      )}
    </div>
  );
}
