import React, { useEffect, useState } from 'react';
import { Check, Plug, Plus, Trash2 } from 'lucide-react';
import { connectMcp, disconnect, listMcpPresets, listMcpTools } from '../api';
import { Alert, Button, Card, Field, useAction } from './ui';

/** Name, address and key of an MCP server, then a choice of its tools. */
function ConnectorForm({ start, stored, onChange, onDone }) {
  const [form, setForm] = useState({ name: '', url: '', ...start, token: '' });
  const [tools, setTools] = useState(null);
  const [chosen, setChosen] = useState([]);
  const { busy, error, run } = useAction();
  const set = (key) => (event) => {
    setForm({ ...form, [key]: event.target.value });
    setTools(null);
  };
  const body = () => ({ name: form.name, url: form.url, ...((form.token || !stored) && { token: form.token }) });

  const load = () => run(async () => {
    const found = await listMcpTools(body());
    const before = stored?.tools.filter((t) => t.enabled).map((t) => t.name);
    setTools(found);
    setChosen(found.filter((t) => (before ? before.includes(t.name) : t.reads_only)).map((t) => t.name));
  });
  const submit = (event) => {
    event.preventDefault();
    if (!tools) return load();
    return run(async () => {
      onChange(await connectMcp({ ...body(), tools: chosen }));
      onDone();
    });
  };
  const toggle = (name) => setChosen(chosen.includes(name) ? chosen.filter((n) => n !== name) : [...chosen, name]);

  return (
    <form onSubmit={submit} className="space-y-4">
      {!start && (
        <>
          <Field label="Name"><input className="input" required maxLength={40} placeholder="Team docs" value={form.name} onChange={set('name')} /></Field>
          <Field label="Address" hint="(Streamable HTTP)"><input className="input" type="url" required placeholder="https://mcp.example.com/mcp" value={form.url} onChange={set('url')} /></Field>
        </>
      )}
      <Field label="Key" hint={stored ? '(empty keeps the current one)' : start?.needs_key ? '' : '(if it needs one)'}>
        <input className="input font-mono" type="password" autoComplete="off" required={Boolean(start?.needs_key && !stored)} value={form.token} onChange={set('token')} />
      </Field>
      {start?.key_url && !tools && <a className="link text-sm" href={start.key_url} target="_blank" rel="noreferrer">Get a key</a>}
      {tools && (
        <fieldset>
          <legend className="text-sm font-medium text-zinc-300">Tools agents may use</legend>
          <p className="text-xs text-zinc-500 mt-1 mb-2">
            Tools the server marks as read-only are chosen for you. Agents read tickets and code written by others, so only add tools you would let a stranger trigger.
          </p>
          <ul className="max-h-72 overflow-auto space-y-1">
            {tools.map((t) => (
              <li key={t.name}>
                <label className="flex gap-3 rounded-lg p-2 hover:bg-zinc-800/50 cursor-pointer">
                  <input type="checkbox" className="mt-1 accent-orange-600" checked={chosen.includes(t.name)} onChange={() => toggle(t.name)} />
                  <span className="min-w-0 text-sm">
                    <span className="font-mono text-zinc-200 break-all">{t.name}</span>
                    {!t.reads_only && <span className="ml-2 text-xs text-yellow-300">not marked read-only</span>}
                    <span className="block text-xs text-zinc-500 line-clamp-2">{t.description}</span>
                  </span>
                </label>
              </li>
            ))}
          </ul>
        </fieldset>
      )}
      {error && <Alert>{error}</Alert>}
      <div className="flex gap-3">
        <Button primary type="submit" disabled={busy || (tools && !chosen.length)}>{busy ? 'Checking…' : tools ? <><Check size={15} /> Use {chosen.length} {chosen.length === 1 ? 'tool' : 'tools'}</> : 'Show its tools'}</Button>
        <Button onClick={onDone}>Cancel</Button>
      </div>
    </form>
  );
}

export default function Connectors({ user, onChange }) {
  const [presets, setPresets] = useState([]);
  const [open, setOpen] = useState(null); // a preset id, a connected slug or 'new'
  const { busy, error, run } = useAction();
  useEffect(() => { listMcpPresets().then(setPresets).catch(() => {}); }, []);
  const connected = Object.entries(user.mcp);
  const available = presets.filter((p) => !user.mcp[p.id]);
  const done = () => setOpen(null);

  return (
    <Card title="Connectors (MCP)" aside={open !== 'new' && <Button className="!py-1.5" onClick={() => setOpen('new')}><Plus size={15} /> Add a server</Button>}>
      <p className="text-sm text-zinc-400 mb-4">Give agents more to look things up with: library documentation, your wiki, error tracking, or any MCP server.</p>
      {error && <div className="mb-3"><Alert>{error}</Alert></div>}
      {open === 'new' && <div className="mb-5 pb-5 border-b border-zinc-800"><ConnectorForm onChange={onChange} onDone={done} /></div>}
      <ul className="divide-y divide-zinc-800">
        {connected.map(([slug, c]) => (
          <li key={slug} className="py-3 first:pt-0">
            <div className="flex flex-wrap items-center gap-3">
              <span className="min-w-0 flex-1">
                <span className="flex items-center gap-2 text-sm font-medium"><Check size={15} className="text-emerald-400 shrink-0" /> {c.name}</span>
                <span className="block text-xs text-zinc-500 truncate">{c.tools.filter((t) => t.enabled).length} of {c.tools.length} tools · {c.url}</span>
              </span>
              <Button className="!py-1.5" onClick={() => setOpen(open === slug ? null : slug)}>Change</Button>
              <button type="button" disabled={busy} title="Remove" aria-label={`Remove ${c.name}`} className="p-2 rounded-lg text-zinc-400 hover:bg-red-950 hover:text-red-300"
                onClick={() => window.confirm(`Remove ${c.name} and delete its key?`) && run(async () => onChange(await disconnect(`mcp:${slug}`)))}><Trash2 size={16} /></button>
            </div>
            {open === slug && <div className="mt-4"><ConnectorForm start={{ name: c.name, url: c.url }} stored={c} onChange={onChange} onDone={done} /></div>}
          </li>
        ))}
        {available.map((p) => (
          <li key={p.id} className="py-3">
            <div className="flex flex-wrap items-center gap-3">
              <span className="min-w-0 flex-1">
                <span className="text-sm text-zinc-300">{p.name}</span>
                <span className="block text-xs text-zinc-500">{p.about}</span>
              </span>
              {open !== p.id && <Button className="!py-1.5" onClick={() => setOpen(p.id)}><Plug size={14} /> Connect</Button>}
            </div>
            {open === p.id && <div className="mt-4"><ConnectorForm start={p} onChange={onChange} onDone={done} /></div>}
          </li>
        ))}
      </ul>
    </Card>
  );
}
