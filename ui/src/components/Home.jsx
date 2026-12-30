import React, { useEffect, useRef, useState } from 'react';
import { ArrowRight, ChevronDown, ChevronRight, GitPullRequest, Loader2, PenLine, Play, Ticket } from 'lucide-react';
import { listRepositories, listRuns, openWork, resolveInput, startRun } from '../api';
import { HowItGoes } from '../coding/ui';
import { Alert, Button, Card, Field, RunBadge } from './ui';

const ACTIONS = [
  ['full_pipeline', 'Do all of it', 'Requirements, code and tests, then verify and repair'],
  ['analyze_requirements', 'Requirements only', 'Turn it into testable requirements'],
  ['generate_code', 'Requirements and code', 'No tests, so the result stays unverified'],
  ['generate_tests', 'Requirements and tests', 'Tests for code that is already in the repository'],
];
const REVIEW = ['review_pull_request', 'Review it', 'Find what will go wrong, and check each finding'];
const SOURCES = { github: 'GitHub', jira: 'Jira', clickup: 'ClickUp', sample: 'Sample ticket' };

// Anything that may be a link or an id is looked up; other text is the task itself.
const mayBeReference = (text) =>
  /https?:\/\/|[\w.-]+\/[\w.-]+#\d+|\bCU-[a-z0-9]+/i.test(text) || /^\s*([A-Za-z][A-Za-z0-9_]+-\d+|(?=.*\d)(?=.*[a-z])[a-z0-9]{7,12})\s*$/.test(text);

/** Looks up what was typed, a moment after typing stops. */
function useResolved(text) {
  const [state, setState] = useState({});
  useEffect(() => {
    if (!mayBeReference(text)) {
      setState({});
      return undefined;
    }
    setState({ loading: true });
    let current = true;
    const timer = setTimeout(() => {
      resolveInput(text).then((found) => current && setState({ found })).catch((e) => current && setState({ error: e.message }));
    }, 500);
    return () => {
      current = false;
      clearTimeout(timer);
    };
  }, [text]);
  return state;
}

function Found({ found }) {
  const isPull = found.kind === 'pull_request';
  const Icon = isPull ? GitPullRequest : found.kind === 'ticket' ? Ticket : PenLine;
  const pull = found.pull_request;
  return (
    <div className="flex gap-3 rounded-xl border border-zinc-700 bg-zinc-950/60 p-3.5">
      <Icon size={17} className="mt-0.5 shrink-0 text-orange-400" />
      <div className="min-w-0">
        <p className="text-sm text-zinc-100 break-words">{found.ticket.title}</p>
        <p className="mt-0.5 text-xs text-zinc-500 break-all">
          {isPull ? `Pull request ${pull.repo}#${pull.number} · ${pull.author} · ${pull.state}`
            : found.kind === 'ticket' ? `${SOURCES[found.ticket.source]} ${found.ticket.ticket_id} · ${found.ticket.status}` : 'Your own words'}
        </p>
      </div>
    </div>
  );
}

function OpenWork({ user, onPick }) {
  const [work, setWork] = useState(null);
  const connected = user.github || user.jira || user.clickup;
  useEffect(() => {
    if (connected) openWork().then(setWork).catch((e) => setWork({ items: [], errors: [e.message] }));
  }, []);
  const missing = ['github', 'jira', 'clickup'].filter((name) => !user[name]);
  return (
    <Card title="Your open work" aside={missing.length > 0 && (
      <a className="link text-xs" href="#/settings">Connect {missing.map((m) => SOURCES[m]).join(', ')}</a>
    )}>
      {!connected && <p className="text-sm text-zinc-500">Connect GitHub, Jira or ClickUp and your open tickets and pull requests appear here, one click from a run.</p>}
      {connected && !work && <p className="text-sm text-zinc-500">Loading…</p>}
      {work && !work.items.length && !work.errors.length && <p className="text-sm text-zinc-500">Nothing is assigned to you.</p>}
      {work?.errors.map((error) => <p key={error} className="text-sm text-red-300 mb-2">{error}</p>)}
      <ul className="-mx-2 max-h-80 overflow-auto">
        {work?.items.map((item) => (
          <li key={item.input}>
            <button type="button" onClick={() => onPick(item.input)} className="w-full text-left rounded-lg px-2 py-2 hover:bg-zinc-800/60">
              <span className="block text-sm text-zinc-200 line-clamp-1">{item.title}</span>
              <span className="block text-xs text-zinc-500 truncate">{SOURCES[item.source]} · {item.id} · {item.status}</span>
            </button>
          </li>
        ))}
      </ul>
    </Card>
  );
}

const AGENTS = { claude: 'Claude Code', codex: 'Codex', antigravity: 'Antigravity', grok: 'Grok Build' };

export default function Home({ user, onOpen }) {
  const [input, setInput] = useState('');
  const [form, setForm] = useState({});
  const [repo, setRepo] = useState(null); // null: not touched, so the suggestion applies
  const [more, setMore] = useState(false);
  const [repositories, setRepositories] = useState([]);
  const [runs, setRuns] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(null);
  const box = useRef(null);
  const { found, loading, error: lookupError } = useResolved(input);

  useEffect(() => {
    listRuns().then(setRuns).catch((e) => setError(e.message));
    if (user.github) listRepositories().then(setRepositories).catch(() => {});
  }, []);

  const providers = Object.entries(user.providers);
  if (user.agent) providers.push([`agent:${user.agent}`, { name: AGENTS[user.agent], model: 'on your own plan' }]);
  const isDemo = !providers.length;
  const chosenModel = form.provider || (Object.keys(user.providers).length ? user.default_provider : providers[0]?.[0]);
  const isPull = found?.kind === 'pull_request';
  const knowsRepo = isPull || found?.ticket.source === 'github';
  const repoValue = repo ?? found?.repo ?? runs?.find((r) => r.repo)?.repo ?? '';
  const actions = isPull ? [REVIEW, ...ACTIONS] : ACTIONS;
  const action = actions.some(([value]) => value === form.action) ? form.action : actions[0][0];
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
    start({
      input, action, provider: isDemo ? undefined : chosenModel, review_requirements: Boolean(form.review_requirements),
      ...(!knowsRepo && { github_repo: repoValue }),
    });
  };

  const pick = (text) => {
    setInput(text);
    setRepo(null);
    box.current?.focus();
    box.current?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  };

  const Chevron = more ? ChevronDown : ChevronRight;
  return (
    <div className="grid xl:grid-cols-[minmax(0,1fr)_24rem] gap-8 items-start">
      <div className="space-y-6 min-w-0">
        <div>
          <h1 className="text-3xl sm:text-4xl font-bold tracking-tight">Paste a ticket or a pull request</h1>
          <p className="mt-3 text-zinc-400 max-w-xl">
            A ticket becomes a tested change. A pull request gets a review that finds what will go wrong, and can fix it.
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
                <Button disabled={busy} onClick={() => start({ ticket_id: user.demo_ticket, provider: 'demo' })}><Play size={15} /> Run the demo</Button>
              </div>
            </div>
          </Card>
        )}

        {!isDemo && <p className="-mt-2 text-sm text-zinc-500">New here? <button type="button" className="link" disabled={busy} onClick={() => start({ ticket_id: user.demo_ticket, provider: 'demo' })}>Run the demo</button> to watch a ticket about API rate limits go from requirements to tested code. It uses no tokens.</p>}
        {error && <Alert>{error}</Alert>}

        <form onSubmit={submit}>
          <Card className="space-y-4">
            <textarea ref={box} className="input text-base" rows={input.includes('\n') || input.length > 160 ? 7 : 3} required aria-label="What should be done?"
              placeholder={'A Jira, ClickUp or GitHub link, a pull request, or just describe what you need'}
              value={input} onChange={(e) => setInput(e.target.value)} />

            {loading && <p className="flex items-center gap-2 text-sm text-zinc-500"><Loader2 size={14} className="animate-spin" /> Looking it up…</p>}
            {lookupError && <Alert>{lookupError}</Alert>}
            {found && <Found found={found} />}

            {!knowsRepo && (
              <Field label="GitHub repository" hint={repo === null && repoValue ? '(suggested, change it if it is another one)' : '(empty starts a new project)'}>
                <input className="input" list="repositories" placeholder="owner/repo" value={repoValue} onChange={(e) => setRepo(e.target.value)} />
                <datalist id="repositories">{repositories.map((r) => <option key={r.name} value={r.name} />)}</datalist>
              </Field>
            )}

            {isPull && (
              <div className="flex flex-wrap gap-2" role="group" aria-label="What to do with the pull request">
                {[REVIEW, ['full_pipeline', 'Change it', '']].map(([value, label]) => (
                  <button key={value} type="button" aria-pressed={action === value} onClick={() => setForm({ ...form, action: value })}
                    className={`px-3 py-1.5 rounded-lg text-sm ${action === value ? 'bg-zinc-700 text-white' : 'text-zinc-400 hover:text-zinc-200'}`}>{label}</button>
                ))}
                {action !== 'review_pull_request' && <p className="w-full text-xs text-zinc-500">Say above, next to the link, what should change. The result becomes a pull request into this one.</p>}
              </div>
            )}

            {more && (
              <div className="space-y-4 border-t border-zinc-800 pt-4">
                <fieldset>
                  <legend className="text-sm font-medium text-zinc-300 mb-2">What to do</legend>
                  <div className="grid sm:grid-cols-2 gap-2">
                    {actions.map(([value, label, hint]) => (
                      <label key={value} className={`flex gap-3 p-3 rounded-xl border cursor-pointer transition-colors ${action === value ? 'border-orange-600 bg-orange-950/30' : 'border-zinc-800 hover:border-zinc-600'}`}>
                        <input type="radio" name="action" value={value} checked={action === value} onChange={set('action')} className="mt-1 accent-orange-600" />
                        <span>
                          <span className="block text-sm text-zinc-200">{label}</span>
                          <span className="block text-xs text-zinc-500 mt-0.5">{hint}</span>
                        </span>
                      </label>
                    ))}
                  </div>
                </fieldset>
                {!isDemo && (
                  <Field label="Model">
                    <select className="input" value={chosenModel} onChange={set('provider')}>
                      {providers.map(([id, p]) => <option key={id} value={id}>{p.name}: {p.model}</option>)}
                    </select>
                  </Field>
                )}
                {!['analyze_requirements', 'review_pull_request'].includes(action) && (
                  <label className="flex items-center gap-3 text-sm text-zinc-300 cursor-pointer">
                    <input type="checkbox" className="accent-orange-600" checked={Boolean(form.review_requirements)}
                      onChange={(e) => setForm({ ...form, review_requirements: e.target.checked })} />
                    Let me approve the requirements before any code is written
                  </label>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-3">
              <Button primary type="submit" disabled={busy || loading || !input.trim()}>
                <Play size={15} /> {busy ? 'Starting…' : action === 'review_pull_request' ? 'Review' : 'Start'}
              </Button>
              <button type="button" aria-expanded={more} onClick={() => setMore(!more)} className="inline-flex items-center gap-1 text-sm text-zinc-400 hover:text-zinc-200">
                <Chevron size={15} /> Options
              </button>
            </div>
          </Card>
        </form>
        <HowItGoes steps={[['Say what you need', 'Paste a ticket link or a pull request, or describe it. Leave the repository empty for a new project.'], ['The agent works in steps', 'Requirements, code, tests. The tests really run, and what fails is repaired.'], ['You decide', 'Read the changes and the proof. Then download the patch or open a pull request.']]} />
      </div>

      <div className="space-y-6 min-w-0">
        <OpenWork user={user} onPick={pick} />
        <Card title="Recent runs" className="lg:hidden">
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
    </div>
  );
}
