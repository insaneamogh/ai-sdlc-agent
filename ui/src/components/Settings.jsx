import React, { useEffect, useState } from 'react';
import { ArrowRight, Check, ExternalLink, KeyRound, Lock, Plus, Star, Trash2 } from 'lucide-react';
import Connectors from './Connectors';
import GitHubConnect from './GitHubConnect';
import {
  changePassword, connectClickUp, connectHost, connectJira, connectProvider, disconnect, listModels, listProviders, setDefaultProvider,
} from '../api';
import { Alert, Button, Card, Field, useAction } from './ui';

/** Pick a provider, paste a key, choose a model. The key is checked before anything is stored. */
function ProviderForm({ user, provider: fixed, onChange, onDone }) {
  const [catalog, setCatalog] = useState([]);
  const [provider, setProvider] = useState(fixed || null);
  const [key, setKey] = useState('');
  const [url, setUrl] = useState(user.providers[fixed]?.base_url || '');
  const [models, setModels] = useState(null);
  const [model, setModel] = useState('');
  const { busy, error, setError, run } = useAction();
  const spec = catalog.find((p) => p.id === provider);

  // Without a typed key, the server uses the stored one.
  const body = () => ({ ...(key.trim() && { api_key: key.trim() }), ...(url.trim() && { base_url: url.trim() }) });

  const check = () => run(async () => {
    const found = await listModels(provider, body());
    const current = user.providers[provider]?.model;
    setModels(found.models);
    setModel(fixed && current ? current : found.suggested || '');
  });

  useEffect(() => {
    listProviders().then(setCatalog).catch((e) => setError(e.message));
    if (fixed) check();
  }, []);

  const choose = (id) => {
    setProvider(id);
    setModels(null);
    setError(null);
  };

  const submit = (event) => {
    event.preventDefault();
    if (!models) return check();
    return run(async () => {
      onChange(await connectProvider(provider, { ...body(), model }));
      onDone();
    });
  };

  return (
    <div className="space-y-5">
      {!fixed && (
        <div className="grid grid-cols-2 sm:grid-cols-5 gap-2" role="group" aria-label="Model provider">
          {catalog.map((p) => (
            <button key={p.id} type="button" aria-pressed={provider === p.id} onClick={() => choose(p.id)}
              className={`px-3 py-2.5 rounded-lg border text-sm transition-colors ${provider === p.id ? 'border-orange-500 bg-orange-950/40 text-white' : 'border-zinc-700 text-zinc-300 hover:border-zinc-500'}`}>
              {p.name}
            </button>
          ))}
        </div>
      )}
      {spec && (
        <form onSubmit={submit} className="space-y-4">
          {spec.needs_url && (
            <Field label="Server address" hint={user.is_owner ? '(any OpenAI-compatible server: Ollama, vLLM, LM Studio, a gateway…)' : '(any public OpenAI-compatible server)'}>
              <input className="input" type="url" required placeholder={user.is_owner ? 'http://localhost:11434/v1' : 'https://llm.example.com/v1'}
                value={url} onChange={(e) => { setUrl(e.target.value); setModels(null); }} />
            </Field>
          )}
          <Field label={`${spec.name} API key`} hint={fixed ? '(empty keeps the current one)' : spec.needs_key ? '' : '(if it needs one)'}>
            <input className="input font-mono" type="password" autoComplete="off" spellCheck={false} required={spec.needs_key && !fixed}
              placeholder={spec.key_example} value={key} onChange={(e) => { setKey(e.target.value); setModels(null); }} />
          </Field>
          {spec.key_url && !models && (
            <a className="link text-sm inline-flex items-center gap-1.5" href={spec.key_url} target="_blank" rel="noreferrer">
              Get a key from {spec.name} <ExternalLink size={13} />
            </a>
          )}
          {models && (
            <Field label="Model" hint={models.length ? `(${models.length} available with this key)` : '(this server has no list; type its name)'}>
              {models.length ? (
                <select className="input" required value={model} onChange={(e) => setModel(e.target.value)}>
                  {!models.includes(model) && <option>{model}</option>}
                  {models.map((m) => <option key={m}>{m}</option>)}
                </select>
              ) : (
                <input className="input font-mono" required autoFocus value={model} onChange={(e) => setModel(e.target.value)} />
              )}
            </Field>
          )}
          {error && <Alert>{error}</Alert>}
          <div className="flex flex-wrap items-center gap-3">
            <Button primary type="submit" disabled={busy}>
              {busy ? 'Checking…' : models ? <><Check size={15} /> Use this model</> : 'Check key'}
            </Button>
            {fixed && <Button onClick={onDone}>Cancel</Button>}
          </div>
          <p className="flex items-center gap-2 text-xs text-zinc-500">
            <Lock size={12} className="shrink-0" /> Stored encrypted on this server, sent only to {spec.needs_url ? 'the address above' : spec.name}, and never shown again.
          </p>
        </form>
      )}
      {!spec && error && <Alert>{error}</Alert>}
    </div>
  );
}

export function Welcome({ user, onChange, onDone }) {
  return (
    <div className="max-w-2xl mx-auto space-y-6">
      <div>
        <h1 className="text-3xl font-bold">Bring your own model</h1>
        <p className="mt-2 text-zinc-400">
          Paste a key from any provider. Every step of the workflow then runs on your model and your account.
        </p>
      </div>
      <Card><ProviderForm user={user} onChange={onChange} onDone={onDone} /></Card>
      <button type="button" onClick={onDone} className="text-sm text-zinc-400 hover:text-zinc-200 inline-flex items-center gap-1.5">
        Skip, and try the demo first <ArrowRight size={14} />
      </button>
    </div>
  );
}

function Models({ user, onChange }) {
  const [editing, setEditing] = useState(null); // a provider id, or 'new'
  const { busy, error, run } = useAction();
  const connected = Object.entries(user.providers);

  return (
    <Card title="Models" aside={editing !== 'new' && <Button onClick={() => setEditing('new')}><Plus size={15} /> Connect a provider</Button>}>
      {error && <div className="mb-4"><Alert>{error}</Alert></div>}
      {!connected.length && editing !== 'new' && <p className="text-sm text-zinc-400">No model is connected, so only the demo can run.</p>}
      <ul className="divide-y divide-zinc-800">
        {connected.map(([id, p]) => (
          <li key={id} className="py-3.5 first:pt-0">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              <div className="min-w-0 flex-1">
                <p className="text-sm font-medium flex items-center gap-2">
                  {p.name}
                  {id === user.default_provider && <span className="text-xs font-normal text-orange-300 bg-orange-950 border border-orange-900 rounded-full px-2">default</span>}
                </p>
                <p className="text-xs text-zinc-500 truncate"><span className="font-mono text-zinc-400">{p.model}</span> · {p.hint.startsWith('…') ? `key ${p.hint}` : p.hint}</p>
              </div>
              {id !== user.default_provider && (
                <button type="button" disabled={busy} title="Make default" aria-label={`Make ${p.name} the default`} className="p-2 rounded-lg text-zinc-400 hover:bg-zinc-800 hover:text-zinc-100"
                  onClick={() => run(async () => onChange(await setDefaultProvider(id)))}><Star size={16} /></button>
              )}
              {id !== 'server' && (
                <>
                  <Button className="!py-1.5" onClick={() => setEditing(editing === id ? null : id)}>Change</Button>
                  <button type="button" disabled={busy} title="Remove" aria-label={`Remove ${p.name}`} className="p-2 rounded-lg text-zinc-400 hover:bg-red-950 hover:text-red-300"
                    onClick={() => window.confirm(`Remove ${p.name} and delete its key from this server?`) && run(async () => onChange(await disconnect(id)))}><Trash2 size={16} /></button>
                </>
              )}
            </div>
            {editing === id && <div className="mt-4"><ProviderForm user={user} provider={id} onChange={onChange} onDone={() => setEditing(null)} /></div>}
          </li>
        ))}
      </ul>
      {editing === 'new' && (
        <div className="pt-4 mt-2 border-t border-zinc-800">
          <ProviderForm user={user} onChange={onChange} onDone={() => setEditing(null)} />
        </div>
      )}
    </Card>
  );
}

/** A card for a connection that is either set up or shows its form. */
function Connection({ title, name, about, connected, summary, own, onChange, children, onSubmit }) {
  const { busy, error, run } = useAction();
  const [open, setOpen] = useState(false);
  return (
    <Card title={title} aside={!own ? <Button className="!py-1.5" aria-expanded={open} onClick={() => setOpen(!open)}>{open ? 'Cancel' : 'Set up'}</Button> : (
      <Button className="!py-1.5" disabled={busy} onClick={() => window.confirm(`Disconnect ${title} and delete the stored token?`) && run(async () => onChange(await disconnect(name)))}>
        Disconnect
      </Button>
    )}>
      {!connected && !open && <p className="text-sm text-zinc-400">{about}</p>}
      {connected && <p className="text-sm text-zinc-300 flex items-center gap-2 break-all"><Check size={15} className="text-emerald-400 shrink-0" /> {summary}</p>}
      {!own && open && (
        <form className="mt-4 space-y-4" onSubmit={(e) => { e.preventDefault(); run(async () => onChange(await onSubmit())); }}>
          {children}
          {error && <Alert>{error}</Alert>}
          <Button primary type="submit" disabled={busy} className="!flex">{busy ? 'Checking…' : 'Connect'}</Button>
        </form>
      )}
    </Card>
  );
}

function Password() {
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [done, setDone] = useState(false);
  const { busy, error, run } = useAction();
  const submit = (event) => {
    event.preventDefault();
    setDone(false);
    run(async () => {
      await changePassword({ current, new: next });
      setCurrent('');
      setNext('');
      setDone(true);
    });
  };
  return (
    <Card title="Password">
      <form onSubmit={submit} className="space-y-4">
        <div className="grid sm:grid-cols-2 gap-4">
          <Field label="Current password"><input className="input" type="password" autoComplete="current-password" required value={current} onChange={(e) => setCurrent(e.target.value)} /></Field>
          <Field label="New password"><input className="input" type="password" autoComplete="new-password" required minLength={10} value={next} onChange={(e) => setNext(e.target.value)} /></Field>
        </div>
        {error && <Alert>{error}</Alert>}
        <div className="flex items-center gap-3">
          <Button type="submit" disabled={busy}><KeyRound size={15} /> Change password</Button>
          {done && <span role="status" className="text-sm text-emerald-400">Changed. Other devices are signed out.</span>}
        </div>
      </form>
    </Card>
  );
}

const EXECUTION = {
  sandbox: 'Tests run in a sandbox with no network and no access to this server’s files.',
  docker: 'Tests run in throwaway containers with no network and no access to this server’s files.',
  host: 'Tests run directly on this server, without a sandbox. Only you, the owner, can do that.',
  off: 'Tests cannot run on this server, so changes stay unverified.',
};

function GitHub({ user, onChange }) {
  const { busy, error, run } = useAction();
  const [replacing, setReplacing] = useState(false);
  const mine = user.github?.hint;
  const done = (me) => { setReplacing(false); onChange(me); };
  return (
    <Card title="GitHub" aside={mine && (
      <div className="flex gap-2">
        <Button className="!py-1.5" onClick={() => setReplacing(!replacing)}>{replacing ? 'Cancel' : 'Use another token'}</Button>
        <Button className="!py-1.5" disabled={busy} onClick={() => window.confirm('Disconnect GitHub and delete the stored token?') && run(async () => onChange(await disconnect('github')))}>Disconnect</Button>
      </div>)}>
      {user.github
        ? <p className="flex items-center gap-2 break-all text-sm text-zinc-300"><Check size={15} className="shrink-0 text-emerald-400" /> {mine ? `Signed in as ${user.github.login} · token ${mine}` : 'Using the token from .env'}</p>
        : <p className="mb-5 text-sm text-zinc-400">Opens your private repositories, lists your open work, and lets the agent open pull requests and post reviews. Public repositories work without it.</p>}
      {user.github?.private === false && <div className="mt-3"><Alert>This token can only read public repositories. For private ones, connect a token that includes them.</Alert></div>}
      {error && <div className="mt-3"><Alert>{error}</Alert></div>}
      {(!mine || replacing) && <div className={user.github ? 'mt-5' : ''}><GitHubConnect onChange={done} /></div>}
    </Card>
  );
}

const HOSTS = {
  'gitlab.com': { title: 'GitLab', about: 'Opens private projects and merge requests.', hint: '(on GitLab: Preferences, Access tokens, with read_api and read_repository)' },
  'dev.azure.com': { title: 'Azure DevOps', about: 'Opens repositories and pull requests of one organisation.', hint: '(in Azure DevOps: User settings, Personal access tokens, with Code: Read)' },
};

function Host({ host, user, onChange }) {
  const spec = HOSTS[host];
  const mine = user.hosts?.[host];
  const [token, setToken] = useState('');
  const [organisation, setOrganisation] = useState('');
  const { busy, error, run } = useAction();
  const submit = (event) => { event.preventDefault(); run(async () => { onChange(await connectHost(host, { token, organisation })); setToken(''); }); };
  return (
    <Card title={spec.title} aside={mine && <Button className="!py-1.5" disabled={busy} onClick={() => window.confirm(`Disconnect ${spec.title} and delete the stored token?`) && run(async () => onChange(await disconnect(`git:${host}`)))}>Disconnect</Button>}>
      {mine ? <p className="flex items-center gap-2 break-all text-sm text-zinc-300"><Check size={15} className="shrink-0 text-emerald-400" /> Connected to {mine.login} · token {mine.hint}</p> : (
        <form onSubmit={submit} className="space-y-3">
          <p className="text-sm text-zinc-400">{spec.about}</p>
          {host === 'dev.azure.com' && <Field label="Organisation" hint="(the name after dev.azure.com/)"><input className="input" required value={organisation} onChange={(e) => setOrganisation(e.target.value)} /></Field>}
          <Field label="Access token" hint={spec.hint}><input className="input font-mono" type="password" autoComplete="off" required value={token} onChange={(e) => setToken(e.target.value)} /></Field>
          <Button primary type="submit" disabled={busy}>{busy ? 'Checking…' : 'Connect'}</Button>
        </form>)}
      {error && <div className="mt-3"><Alert>{error}</Alert></div>}
    </Card>
  );
}

const SECTIONS = [['models', 'Models'], ['github', 'Code hosts'], ['tickets', 'Jira and ClickUp'], ['connectors', 'Connectors'], ['account', 'Account']];

export default function Settings({ user, onChange }) {
  const [clickup, setClickup] = useState('');
  const [jira, setJira] = useState({ url: '', email: '', token: '' });
  const set = (key) => (event) => setJira({ ...jira, [key]: event.target.value });
  const jump = (id) => document.getElementById(id)?.scrollIntoView({ behavior: 'smooth' });

  return (
    <div className="mx-auto max-w-5xl">
      <h1 className="mb-8 text-3xl font-bold">Settings</h1>
      <div className="grid items-start gap-10 lg:grid-cols-[11rem_minmax(0,1fr)]">
        <nav aria-label="Settings" className="sticky top-8 hidden space-y-0.5 lg:block">
          {SECTIONS.map(([id, label]) => <button key={id} type="button" onClick={() => jump(id)} className="block w-full rounded-lg px-3 py-2 text-left text-sm text-zinc-400 hover:bg-zinc-900 hover:text-zinc-100">{label}</button>)}
        </nav>
        <div className="min-w-0 space-y-6 [&>*]:scroll-mt-20">
          <div id="models"><Models user={user} onChange={onChange} /></div>
          <div id="github" className="space-y-6"><GitHub user={user} onChange={onChange} />{Object.keys(HOSTS).map((h) => <Host key={h} host={h} user={user} onChange={onChange} />)}</div>
          <div id="tickets" className="space-y-6">
            <Connection title="Jira" name="jira" about="Start from Jira tickets, Cloud or Data Center." connected={user.jira} own={user.jira?.hint} onChange={onChange}
              summary={`${user.jira?.url}${user.jira?.email ? ` as ${user.jira.email}` : ''}`}
              onSubmit={() => connectJira(jira).then((me) => { setJira({ url: '', email: '', token: '' }); return me; })}>
              <Field label="Address"><input className="input" type="url" required placeholder="https://your-team.atlassian.net" value={jira.url} onChange={set('url')} /></Field>
              <div className="grid sm:grid-cols-2 gap-4">
                <Field label="Email" hint="(Cloud only)"><input className="input" type="email" value={jira.email} onChange={set('email')} /></Field>
                <Field label="API token"><input className="input font-mono" type="password" autoComplete="off" required value={jira.token} onChange={set('token')} /></Field>
              </div>
              <a className="link text-sm" href="https://id.atlassian.com/manage-profile/security/api-tokens" target="_blank" rel="noreferrer">Create a Jira Cloud token</a>
            </Connection>
            <Connection title="ClickUp" name="clickup" about="Start from ClickUp tasks." connected={user.clickup} own={user.clickup?.hint} onChange={onChange}
              summary={user.clickup?.hint ? `Signed in as ${user.clickup.user} · token ${user.clickup.hint}` : 'Using the token from .env'}
              onSubmit={() => connectClickUp(clickup).then((me) => { setClickup(''); return me; })}>
              <Field label="Personal API token" hint="(in ClickUp: Settings, then Apps)">
                <input className="input font-mono" type="password" autoComplete="off" required placeholder="pk_…" value={clickup} onChange={(e) => setClickup(e.target.value)} />
              </Field>
            </Connection>
          </div>
          <div id="connectors"><Connectors user={user} onChange={onChange} /></div>
          <div id="account" className="space-y-4">
            <Password />
            <p className="text-sm text-zinc-500">{EXECUTION[user.test_execution]}</p>
          </div>
        </div>
      </div>
    </div>
  );
}
