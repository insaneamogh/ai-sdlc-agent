import React, { useEffect, useState } from 'react';
import { ArrowLeft, ArrowRight, Check, ExternalLink, Github, KeyRound, Lock, Plus, Star, Trash2 } from 'lucide-react';
import Connectors from './Connectors';
import {
  changePassword, connectClickUp, connectGitHub, connectJira, connectProvider, disconnect, listModels, listProviders, setDefaultProvider,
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
function Connection({ title, name, connected, summary, own, onChange, children, onSubmit }) {
  const { busy, error, run } = useAction();
  return (
    <Card title={title} aside={own && (
      <Button className="!py-1.5" disabled={busy} onClick={() => window.confirm(`Disconnect ${title} and delete the stored token?`) && run(async () => onChange(await disconnect(name)))}>
        Disconnect
      </Button>
    )}>
      {connected && <p className="text-sm text-zinc-300 mb-4 flex items-center gap-2 break-all"><Check size={15} className="text-emerald-400 shrink-0" /> {summary}</p>}
      {!own && (
        <form className="space-y-4" onSubmit={(e) => { e.preventDefault(); run(async () => onChange(await onSubmit())); }}>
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

export default function Settings({ user, onChange }) {
  const [token, setToken] = useState('');
  const [clickup, setClickup] = useState('');
  const [jira, setJira] = useState({ url: '', email: '', token: '' });
  const set = (key) => (event) => setJira({ ...jira, [key]: event.target.value });

  return (
    <div className="max-w-2xl mx-auto space-y-6">
      <a href="#/" className="inline-flex items-center gap-2 text-sm text-zinc-400 hover:text-zinc-200"><ArrowLeft size={15} /> Runs</a>
      <h1 className="text-3xl font-bold">Settings</h1>
      <Models user={user} onChange={onChange} />
      <Connection title="GitHub" name="github" connected={user.github} own={user.github?.hint} onChange={onChange}
        summary={user.github?.hint ? `Signed in as ${user.github.login} · token ${user.github.hint}` : 'Using the token from .env'}
        onSubmit={() => connectGitHub(token).then((me) => { setToken(''); return me; })}>
        <p className="text-sm text-zinc-400">
          Public repositories work without this. A token adds your private ones, lists your open work, and lets you open pull requests and post reviews.
        </p>
        <Field label="Token" hint="(fine-grained: Contents and Pull requests read and write; Issues, Checks and Actions read)">
          <input className="input font-mono" type="password" autoComplete="off" required placeholder="github_pat_…" value={token} onChange={(e) => setToken(e.target.value)} />
        </Field>
        <a className="link text-sm inline-flex items-center gap-1.5" href="https://github.com/settings/personal-access-tokens/new" target="_blank" rel="noreferrer">
          <Github size={14} /> Create a token
        </a>
      </Connection>
      <Connection title="Jira" name="jira" connected={user.jira} own={user.jira?.hint} onChange={onChange}
        summary={`${user.jira?.url}${user.jira?.email ? ` as ${user.jira.email}` : ''}`}
        onSubmit={() => connectJira(jira).then((me) => { setJira({ url: '', email: '', token: '' }); return me; })}>
        <Field label="Address"><input className="input" type="url" required placeholder="https://your-team.atlassian.net" value={jira.url} onChange={set('url')} /></Field>
        <div className="grid sm:grid-cols-2 gap-4">
          <Field label="Email" hint="(Cloud only)"><input className="input" type="email" value={jira.email} onChange={set('email')} /></Field>
          <Field label="API token"><input className="input font-mono" type="password" autoComplete="off" required value={jira.token} onChange={set('token')} /></Field>
        </div>
        <a className="link text-sm" href="https://id.atlassian.com/manage-profile/security/api-tokens" target="_blank" rel="noreferrer">Create a Jira Cloud token</a>
      </Connection>
      <Connection title="ClickUp" name="clickup" connected={user.clickup} own={user.clickup?.hint} onChange={onChange}
        summary={user.clickup?.hint ? `Signed in as ${user.clickup.user} · token ${user.clickup.hint}` : 'Using the token from .env'}
        onSubmit={() => connectClickUp(clickup).then((me) => { setClickup(''); return me; })}>
        <Field label="Personal API token" hint="(in ClickUp: Settings, then Apps)">
          <input className="input font-mono" type="password" autoComplete="off" required placeholder="pk_…" value={clickup} onChange={(e) => setClickup(e.target.value)} />
        </Field>
      </Connection>
      <Connectors user={user} onChange={onChange} />
      <Password />
      <p className="text-sm text-zinc-500">{EXECUTION[user.test_execution]}</p>
    </div>
  );
}
