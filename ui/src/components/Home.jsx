import React, { useEffect, useState } from 'react';
import { ArrowRight, Play } from 'lucide-react';
import { listRuns, startRun } from '../api';
import { Alert, Button, Card, Field, RunBadge } from './ui';

const ACTIONS = [
  ['full_pipeline', 'Full pipeline', 'Requirements, code and tests, then verify and repair'],
  ['analyze_requirements', 'Requirements only', 'Turn the ticket into testable requirements'],
  ['generate_code', 'Requirements and code', 'No tests, so the result stays unverified'],
  ['generate_tests', 'Requirements and tests', 'Tests for code that is already in the repository'],
];

export default function Home({ user, onOpen }) {
  const [typed, setTyped] = useState(false);
  const [form, setForm] = useState({ action: 'full_pipeline' });
  const [runs, setRuns] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);

  useEffect(() => {
    listRuns().then(setRuns).catch((e) => setError(e.message));
  }, []);

  const providers = Object.entries(user.providers);
  const isDemo = !providers.length;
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
    <div className="grid lg:grid-cols-[minmax(0,1fr)_22rem] gap-8 items-start">
      <div className="space-y-6 min-w-0">
      <div>
        <h1 className="text-3xl sm:text-4xl font-bold tracking-tight">From ticket to checked change</h1>
        <p className="mt-3 text-zinc-400 max-w-xl">
          The agent reads your repository, writes the code and its tests, runs them, and fixes what fails. You review the result.
        </p>
      </div>

      {isDemo && (
        <Card className="border-orange-900/70 bg-gradient-to-br from-orange-950/50 to-zinc-900/60">
          <div className="flex flex-wrap items-center gap-4">
            <div className="flex-1 min-w-[15rem]">
              <h2 className="font-semibold">Connect a model to work on your own tickets</h2>
              <p className="mt-1 text-sm text-zinc-400">
                Until then, the demo plays a bundled answer for sample ticket {user.demo_ticket}. Its tests really run.
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <a href="#/welcome" className="inline-flex items-center gap-2 px-4 py-2.5 rounded-lg text-sm font-medium bg-orange-700 hover:bg-orange-600">Connect a model <ArrowRight size={15} /></a>
              <Button disabled={busy} onClick={() => start({ ticket_id: user.demo_ticket })}><Play size={15} /> Run the demo</Button>
            </div>
          </div>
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
                <input className="input" required value={form.title || ''} onChange={set('title')} />
              </Field>
              <Field label="Description">
                <textarea className="input" required rows={5} value={form.description || ''} onChange={set('description')} />
              </Field>
              <Field label="Acceptance criteria" hint="(optional)">
                <textarea className="input" rows={3} value={form.acceptance_criteria || ''} onChange={set('acceptance_criteria')} />
              </Field>
            </>
          ) : (
            <Field label="Ticket" hint={user.jira ? '(Jira key or GitHub issue)' : '(GitHub issue, or a sample: PROJ-123 to PROJ-127)'}>
              <input className="input" required={!form.github_pr} placeholder="PROJ-125 or owner/repo#12" value={form.ticket_id || ''} onChange={set('ticket_id')} />
            </Field>
          )}

          <div className="grid sm:grid-cols-2 gap-5">
            <Field label="GitHub repository" hint="(optional)">
              <input className="input" placeholder="owner/repo" value={form.github_repo || ''} onChange={set('github_repo')} />
            </Field>
            <Field label="Related pull request" hint="(optional)">
              <input className="input" placeholder="owner/repo#42 or URL" value={form.github_pr || ''} onChange={set('github_pr')} />
            </Field>
          </div>

          <fieldset>
            <legend className="text-sm font-medium text-zinc-300 mb-2">What to do</legend>
            <div className="grid sm:grid-cols-2 gap-2">
              {ACTIONS.map(([value, label, hint]) => (
                <label key={value} className={`flex gap-3 p-3 rounded-xl border cursor-pointer transition-colors ${form.action === value ? 'border-orange-600 bg-orange-950/30' : 'border-zinc-800 hover:border-zinc-600'}`}>
                  <input type="radio" name="action" value={value} checked={form.action === value} onChange={set('action')} className="mt-1 accent-orange-600" />
                  <span>
                    <span className="block text-sm text-zinc-200">{label}</span>
                    <span className="block text-xs text-zinc-500 mt-0.5">{hint}</span>
                  </span>
                </label>
              ))}
            </div>
          </fieldset>

          {form.action !== 'analyze_requirements' && (
            <label className="flex items-center gap-3 text-sm text-zinc-300 cursor-pointer">
              <input type="checkbox" className="accent-orange-600" checked={Boolean(form.review_requirements)}
                onChange={(e) => setForm({ ...form, review_requirements: e.target.checked })} />
              Let me approve the requirements before any code is written
            </label>
          )}

          <div className="flex flex-wrap items-end gap-3">
            {!isDemo && (
              <div className="flex-1 min-w-[12rem]">
                <Field label="Model">
                  <select className="input" value={form.provider || user.default_provider} onChange={set('provider')}>
                    {providers.map(([id, p]) => <option key={id} value={id}>{p.name}: {p.model}</option>)}
                  </select>
                </Field>
              </div>
            )}
            <Button primary type="submit" disabled={busy}>
              <Play size={15} /> {busy ? 'Starting…' : 'Start run'}
            </Button>
          </div>
        </Card>
      </form>

      </div>
      <Card title="Recent runs">
        {runs?.length === 0 && <p className="text-sm text-zinc-500">Your runs will appear here.</p>}
        <ul className="-mx-2 space-y-1">
          {runs?.map((run) => (
            <li key={run.request_id}>
              <a href={`#/runs/${run.request_id}`} className="block rounded-lg px-2 py-2.5 hover:bg-zinc-800/60">
                <span className="flex items-start justify-between gap-3">
                  <span className="text-sm text-zinc-200 line-clamp-2">{run.ticket.title}</span>
                  <RunBadge run={run} />
                </span>
                <span className="block mt-1 text-xs text-zinc-500 truncate">
                  {run.ticket_id} · {run.model} · {new Date(run.started_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}
                </span>
              </a>
            </li>
          ))}
        </ul>
      </Card>
    </div>
  );
}
