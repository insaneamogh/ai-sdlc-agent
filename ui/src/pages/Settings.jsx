import React, { useEffect, useState } from 'react';
import { Check, Github, Plus, Ticket, Trash2, X } from 'lucide-react';
import api from '../api';
import ConnectModel, { ModelList } from '../components/ConnectModel';
import { Button, ErrorNote, Field, Input, useToast } from '../ui';

export default function Settings({ user, keys, reload }) {
  const [adding, setAdding] = useState(false);
  const [caps, setCaps] = useState(null);
  const loadCaps = () => api.capabilities().then(setCaps).catch(() => {});
  useEffect(() => { loadCaps(); }, []);
  const llm = keys.filter((k) => k.kind === 'llm');
  const one = (kind) => keys.find((k) => k.kind === kind);
  const changed = async () => { await reload(); loadCaps(); };
  return (
    <main className="h-full overflow-y-auto">
      <div className="mx-auto max-w-2xl space-y-10 px-4 py-8 sm:py-12">
        <header><h1 className="text-2xl font-semibold tracking-tight">Settings</h1><p className="mt-1 text-sm text-soft">Signed in as {user.email}</p></header>

        <Section title="Models" text="Your own keys. Nobody else on this server can use them." action={!adding && <Button icon={Plus} onClick={() => setAdding(true)}>Add a model key</Button>}>
          {adding && <div className="panel mb-3 p-5"><ConnectModel onDone={() => { setAdding(false); changed(); }} /><div className="mt-3 border-t border-line pt-3"><Button kind="quiet" onClick={() => { setAdding(false); changed(); }}>Close</Button></div></div>}
          {!llm.length && !adding && <p className="text-sm text-faint">No model connected yet</p>}
          <ul className="space-y-2">{llm.map((k) => <ModelKey key={k.id} item={k} reload={changed} />)}</ul>
        </Section>

        <Section title="GitHub" text="For private repositories and pull requests. Use a fine-grained token with read and write access to contents and pull requests.">
          <Connection kind="github" item={one('github')} icon={Github} reload={changed} />
        </Section>
        <Section title="Jira" text="Start a task from a ticket. Works with Jira Cloud and Data Center.">
          <Connection kind="jira" item={one('jira')} icon={Ticket} reload={changed} />
        </Section>

        {caps && (
          <Section title="This server" text="Set by whoever runs it.">
            <ul className="panel divide-y divide-line text-sm">
              <Fact ok={!['off', 'none'].includes(caps.sandbox)} label="Sandbox for commands" note={{ off: 'none available, so commands are turned off', none: 'turned off, so every command needs your OK' }[caps.sandbox] || `${caps.sandbox}, ${{ on: 'with network', ask: 'network only with your OK', off: 'no network' }[caps.network]}`} />
              {caps.language_servers.map((s) => <Fact key={s.name} ok={s.available} label={s.name} note={s.available ? s.suffixes.join(' ') : s.install} mono={!s.available} />)}
              <Fact ok={caps.spannercg} label="SpannerCG shared graph" note={caps.spannercg ? 'on for listed repositories' : 'not set up, using the built-in graph'} />
              <Fact ok={caps.otlp} label="Trace export" note={caps.otlp ? 'OpenTelemetry' : 'not set up, traces stay here'} />
            </ul>
          </Section>)}
      </div>
    </main>
  );
}

const Section = ({ title, text, action, children }) => (
  <section><div className="mb-3 flex flex-wrap items-end justify-between gap-3"><div className="min-w-0 flex-1 basis-60"><h2 className="font-semibold">{title}</h2><p className="text-sm text-soft">{text}</p></div>{action}</div>{children}</section>
);

const Fact = ({ ok, label, note, mono }) => (
  <li className="flex items-center gap-3 px-4 py-2.5">{ok ? <Check size={16} className="shrink-0 text-good" aria-label="On" /> : <X size={16} className="shrink-0 text-faint" aria-label="Off" />}<span className="shrink-0">{label}</span><span className={`ml-auto min-w-0 truncate text-right text-xs text-faint ${mono ? 'font-mono' : ''}`} title={note}>{note}</span></li>
);

function useRemove(item, reload) {
  const toast = useToast();
  return async () => {
    if (!window.confirm(`Remove ${item.label}? You would need to paste the key again to use it.`)) return;
    try { await api.removeKey(item.id); toast(`${item.label} removed`); reload(); } catch (e) { toast(e.message, 'error'); }
  };
}

function ModelKey({ item, reload }) {
  const [models, setModels] = useState(null);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const remove = useRemove(item, reload);
  const change = async () => {
    if (models) { setModels(null); return; }
    setBusy(true);
    try { setModels(await api.models(item.id)); } catch (e) { toast(e.message, 'error'); }
    setBusy(false);
  };
  const shared = item.id === 'server';
  return (
    <li className="panel p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0"><p className="text-sm font-medium">{item.label} <span className="ml-1 font-mono text-xs font-normal text-faint">{item.hint}</span></p>
          <p className="truncate font-mono text-xs text-soft">{item.meta.model || 'No default model'}{item.base_url && <span className="text-faint"> at {item.base_url}</span>}</p></div>
        {!shared && <div className="flex gap-2"><Button busy={busy} onClick={change}>{models ? 'Close' : 'Change model'}</Button><Button kind="quiet" icon={Trash2} aria-label={`Remove ${item.label}`} onClick={remove} /></div>}
      </div>
      {models && <div className="mt-3"><ModelList models={models} value={item.meta.model || ''} onChange={async (model) => {
        try { await api.changeKey(item.id, { model }); if (models.length) setModels(null); reload(); } catch (e) { toast(e.message, 'error'); }
      }} /></div>}
    </li>
  );
}

function Connection({ kind, item, icon: Icon, reload }) {
  const [form, setForm] = useState({ secret: '', base_url: '', email: '' });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const remove = useRemove(item || { label: kind }, reload);
  const set = (k) => (e) => setForm({ ...form, [k]: e.target.value });
  if (item) {
    return <div className="panel flex items-center justify-between gap-3 p-4"><p className="flex min-w-0 items-center gap-2 text-sm"><Icon size={16} aria-hidden />{item.label} <span className="truncate font-mono text-xs text-faint">{item.base_url || item.hint}</span></p><Button kind="quiet" icon={Trash2} aria-label={`Remove ${item.label}`} onClick={remove} /></div>;
  }
  const save = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try { await api.addKey({ kind, ...form }); setForm({ secret: '', base_url: '', email: '' }); await reload(); } catch (err) { setError(err.message); }
    setBusy(false);
  };
  return (
    <form onSubmit={save} className="panel space-y-4 p-5">
      {kind === 'jira' && <>
        <Field label="Jira address"><Input required value={form.base_url} onChange={set('base_url')} placeholder="https://your-team.atlassian.net" spellCheck={false} /></Field>
        <Field label="Account email" hint="Leave empty for a Data Center personal access token"><Input required={/atlassian\.net/.test(form.base_url)} type="email" value={form.email} onChange={set('email')} /></Field></>}
      <Field label={kind === 'jira' ? 'API token' : 'Token'}><Input required type="password" autoComplete="off" value={form.secret} onChange={set('secret')} /></Field>
      <ErrorNote>{error}</ErrorNote>
      <div className="flex justify-end"><Button kind="primary" type="submit" busy={busy}>Check and save</Button></div>
    </form>
  );
}
