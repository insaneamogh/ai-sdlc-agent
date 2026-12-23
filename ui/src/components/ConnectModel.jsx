import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ExternalLink, Lock } from 'lucide-react';
import api from '../api';
import { Button, cx, ErrorNote, Field, Input } from '../ui';

// Two steps: check the key with its provider, then pick from the models that key can really use.
export default function ConnectModel({ onDone }) {
  const [providers, setProviders] = useState([]);
  const [id, setId] = useState('');
  const [secret, setSecret] = useState('');
  const [url, setUrl] = useState('');
  const [saved, setSaved] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const keyRef = useRef(null);

  useEffect(() => { api.providers().then(setProviders).catch((e) => setError(e.message)); }, []);
  const provider = providers.find((p) => p.id === id);

  const paste = (value) => {
    setSecret(value);
    const match = providers.flatMap((p) => p.key_prefixes.map((x) => [x, p.id])).sort((a, b) => b[0].length - a[0].length)
      .find(([prefix]) => value.trim().startsWith(prefix));
    if (match) setId(match[1]);
  };
  const choose = (p) => {
    setId(p.id);
    setUrl(p.custom_url ? p.base_url : '');
    setError('');
    keyRef.current?.focus();
  };

  const check = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      setSaved(await api.addKey({ kind: 'llm', provider: id, secret, base_url: provider.custom_url ? url : '' }));
      setSecret('');
    } catch (err) {
      setError(err.message);
    } finally {
      setBusy(false);
    }
  };

  if (saved) return <PickDefault saved={saved} onDone={onDone} />;

  return (
    <form onSubmit={check} className="space-y-5">
      <Field label="API key" hint="Paste a key and the provider is recognised where possible.">
        <Input ref={keyRef} type="password" autoComplete="off" spellCheck={false} value={secret} onChange={(e) => paste(e.target.value)}
          placeholder={provider && !provider.key_required ? 'Not needed' : 'Paste your key'} />
      </Field>
      <fieldset>
        <legend className="mb-1.5 text-sm font-medium">Provider</legend>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {providers.map((p) => (
            <button key={p.id} type="button" aria-pressed={id === p.id} onClick={() => choose(p)}
              className={cx('rounded-lg border px-3 py-2 text-left text-sm transition-colors', id === p.id ? 'border-brand bg-brand/10' : 'border-line hover:bg-sunk')}>
              {p.name}
            </button>
          ))}
        </div>
        {provider && (
          <p className="mt-2 text-xs text-faint">
            {provider.note}{provider.note && provider.key_url && '. '}
            {provider.key_url && <a className="inline-flex items-center gap-1 text-brand-ink underline" href={provider.key_url} target="_blank" rel="noreferrer">Get a {provider.name} key <ExternalLink size={12} aria-hidden /></a>}
          </p>
        )}
      </fieldset>
      {provider?.custom_url && (
        <Field label="Address" hint="The base URL, usually ending in /v1">
          <Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://my-gateway.example.com/v1" spellCheck={false} />
        </Field>
      )}
      <ErrorNote>{error}</ErrorNote>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="flex items-center gap-1.5 text-xs text-faint"><Lock size={12} aria-hidden /> Encrypted on this server and only sent to the provider</p>
        <Button kind="primary" type="submit" busy={busy} disabled={!provider || (provider.key_required && !secret.trim()) || (provider.custom_url && !url.trim())}>
          {busy ? 'Checking' : 'Check and save'}
        </Button>
      </div>
    </form>
  );
}

function PickDefault({ saved, onDone }) {
  const [model, setModel] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const finish = async () => {
    setBusy(true);
    try {
      await api.changeKey(saved.id, { model: model.trim() });
      onDone();
    } catch (e) {
      setError(e.message);
      setBusy(false);
    }
  };
  return (
    <div className="space-y-4">
      <p className="text-sm">{saved.label} is connected. Choose the model to use by default. You can switch for any task.</p>
      <ModelList models={saved.models} value={model} onChange={setModel} />
      <ErrorNote>{error}</ErrorNote>
      <div className="flex justify-end"><Button kind="primary" busy={busy} disabled={!model.trim()} onClick={finish}>Use this model</Button></div>
    </div>
  );
}

export function ModelList({ models, value, onChange }) {
  const [search, setSearch] = useState('');
  const shown = useMemo(() => models.filter((m) => `${m.id} ${m.name}`.toLowerCase().includes(search.toLowerCase())).slice(0, 200), [models, search]);
  if (!models.length) {
    return (
      <Field label="Model name" hint="This provider does not list its models, so type the name exactly.">
        <Input value={value} onChange={(e) => onChange(e.target.value)} spellCheck={false} />
      </Field>
    );
  }
  return (
    <div>
      {models.length > 8 && <Input aria-label="Search models" placeholder={`Search ${models.length} models`} value={search} onChange={(e) => setSearch(e.target.value)} className="mb-2" />}
      <div role="radiogroup" aria-label="Model" className="panel max-h-64 divide-y divide-line overflow-y-auto">
        {shown.map((m) => (
          <button key={m.id} type="button" role="radio" aria-checked={value === m.id} onClick={() => onChange(m.id)}
            className={cx('flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm', value === m.id ? 'bg-brand/10' : 'hover:bg-sunk')}>
            <span className="min-w-0 truncate font-mono text-[13px]">{m.id}</span>
            {m.context && <span className="shrink-0 text-xs text-faint">{Math.round(m.context / 1000)}k context</span>}
          </button>
        ))}
        {!shown.length && <p className="px-3 py-4 text-sm text-faint">No model matches “{search}”</p>}
      </div>
    </div>
  );
}
