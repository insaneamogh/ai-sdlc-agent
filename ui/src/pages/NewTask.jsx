import React, { useEffect, useRef, useState } from 'react';
import { ArrowRight, ChevronDown } from 'lucide-react';
import api from '../api';
import { go } from '../App';
import { ModelList } from '../components/ConnectModel';
import { Button, cx, ErrorNote, Field, Input, Segmented, Select, Toggle, useToast } from '../ui';

const saved = (() => { try { return JSON.parse(localStorage.getItem('last-task')) || {}; } catch { return {}; } })();

export default function NewTask({ keys }) {
  const llm = keys.filter((k) => k.kind === 'llm');
  const [caps, setCaps] = useState(null);
  const [task, setTask] = useState('');
  const [ticket, setTicket] = useState('');
  const [source, setSource] = useState(saved.source || 'git');
  const [url, setUrl] = useState(saved.url || '');
  const [ref, setRef] = useState('');
  const [path, setPath] = useState(saved.path || '');
  const [mode, setMode] = useState('build');
  const [ask, setAsk] = useState(!!saved.ask);
  const [requirements, setRequirements] = useState(false);
  const [keyId, setKeyId] = useState(llm.some((k) => k.id === saved.keyId) ? saved.keyId : llm[0]?.id || '');
  const [model, setModel] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const key = llm.find((k) => k.id === keyId);
  const chosen = model || key?.meta.model || '';

  useEffect(() => { api.capabilities().then(setCaps).catch(() => {}); }, []);
  const effectiveSource = source === 'local' && caps && !caps.local_folders ? 'git' : source;

  const start = async (e) => {
    e?.preventDefault();
    setBusy(true);
    setError('');
    try {
      const run = await api.startRun({
        task, ticket_id: ticket.trim(), mode, requirements: requirements && mode === 'build', permission: ask ? 'ask' : 'auto',
        credential_id: keyId || null, model: chosen || null, source: { type: effectiveSource, url: url.trim(), ref: ref.trim(), path: path.trim() },
      });
      localStorage.setItem('last-task', JSON.stringify({ source: effectiveSource, url, path, ask, keyId }));
      go(`run/${run.id}`);
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };
  const ready = (task.trim() || ticket.trim()) && chosen && (effectiveSource === 'git' ? url.trim() : effectiveSource === 'local' ? path.trim() : true);

  return (
    <main className="h-full overflow-y-auto">
      <form onSubmit={start} className="mx-auto max-w-2xl px-4 py-8 sm:py-14">
        <h1 className="text-2xl font-semibold tracking-tight">What should change?</h1>
        <p className="mt-1 text-sm text-soft">The agent works on its own copy of the code, runs the tests, and shows you the diff.</p>

        <div className="panel mt-6 focus-within:border-brand">
          <textarea aria-label="Task" value={task} onChange={(e) => setTask(e.target.value)} rows={6} autoFocus
            onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey) && ready && !busy) start(); }}
            placeholder={mode === 'plan' ? 'Describe the change you want a plan for' : 'Describe a bug, a feature or a question about the code'}
            className="block w-full resize-y rounded-t-xl bg-transparent px-4 py-3 text-[15px] leading-relaxed placeholder:text-faint focus:outline-none" />
          <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line p-3">
            <Segmented label="Mode" value={mode} onChange={setMode} options={[{ value: 'build', label: 'Build' }, { value: 'plan', label: 'Plan only' }]} />
            <Button kind="primary" type="submit" busy={busy} disabled={!ready}>{mode === 'plan' ? 'Make a plan' : 'Start'} {!busy && <ArrowRight size={16} aria-hidden />}</Button>
          </div>
        </div>
        <div className="mt-3"><ErrorNote>{error}</ErrorNote></div>

        <div className="mt-6 space-y-6">
          <div>
            <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
              <span className="text-sm font-medium">Code</span>
              <Segmented label="Where the code is" value={effectiveSource} onChange={setSource} options={[
                { value: 'git', label: 'Repository' }, ...(caps?.local_folders ? [{ value: 'local', label: 'Local folder' }] : []), { value: 'empty', label: 'Start empty' }]} />
            </div>
            {effectiveSource === 'git' && (
              <div className="flex flex-col gap-2 sm:flex-row">
                <Input aria-label="Repository" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="github.com/owner/name" spellCheck={false} className="sm:flex-[2]" onBlur={() => setUrl((u) => u.replace(/^(www\.)?(?=[\w-]+\.\w+\/)/, 'https://'))} />
                <Input aria-label="Branch" value={ref} onChange={(e) => setRef(e.target.value)} placeholder="Default branch" spellCheck={false} className="sm:flex-1" />
              </div>
            )}
            {effectiveSource === 'git' && caps && !caps.github && <p className="mt-1.5 text-xs text-faint">Public repositories work now. For private ones, <a className="text-brand-ink underline" href="#/settings">add a GitHub token</a>.</p>}
            {effectiveSource === 'local' && <Input aria-label="Folder" value={path} onChange={(e) => setPath(e.target.value)} placeholder="/Users/me/projects/app" spellCheck={false} />}
            {effectiveSource === 'local' && <p className="mt-1.5 text-xs text-faint">Your folder is copied. The original is never changed.</p>}
          </div>

          <ModelChoice llm={llm} keyId={keyId} setKeyId={(k) => { setKeyId(k); setModel(''); }} model={chosen} setModel={setModel} />

          <details className="group">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 text-sm font-medium"><ChevronDown size={16} className="-rotate-90 transition-transform group-open:rotate-0" aria-hidden />More options</summary>
            <div className="mt-4 space-y-4 pl-5">
              {caps?.jira
                ? <Field label="Jira ticket" hint="Its title, description and acceptance criteria are added to the task"><Input value={ticket} onChange={(e) => setTicket(e.target.value)} placeholder="PROJ-123" /></Field>
                : <p className="text-sm text-soft">To start from a Jira ticket, <a className="text-brand-ink underline" href="#/settings">connect Jira</a>.</p>}
              <Toggle checked={requirements} onChange={setRequirements} label="List requirements first" hint="Turns a long ticket into numbered requirements the agent must meet. One extra model call." />
              <Toggle checked={ask} onChange={setAsk} label="Ask me before running commands" hint={caps ? sandboxText(caps) : ''} />
            </div>
          </details>
        </div>
      </form>
    </main>
  );
}

function sandboxText(caps) {
  if (caps.sandbox === 'off') return 'This server has no sandbox, so commands are turned off and results cannot be tested.';
  if (caps.sandbox === 'none') return 'This server runs commands without a sandbox, so it always asks.';
  return `Commands run in a sandbox ${caps.network ? 'with' : 'without'} network access either way.`;
}

function ModelChoice({ llm, keyId, setKeyId, model, setModel }) {
  const [open, setOpen] = useState(false);
  const [models, setModels] = useState(null);
  const toast = useToast();
  const box = useRef(null);
  useEffect(() => { setModels(null); setOpen(false); }, [keyId]);
  useEffect(() => {
    if (!open) return undefined;
    const close = (e) => { if (e.key === 'Escape' || (e.type === 'mousedown' && !box.current?.contains(e.target))) setOpen(false); };
    document.addEventListener('mousedown', close);
    document.addEventListener('keydown', close);
    return () => { document.removeEventListener('mousedown', close); document.removeEventListener('keydown', close); };
  }, [open]);
  const toggle = async () => {
    setOpen(!open);
    if (!open && !models) {
      try { setModels(await api.models(keyId)); } catch (e) { toast(e.message, 'error'); setOpen(false); }
    }
  };
  if (!llm.length) return <p className="text-sm">Before you start, <a className="text-brand-ink underline" href="#/settings">connect a model</a>.</p>;
  return (
    <div ref={box}>
      <span className="mb-2 block text-sm font-medium">Model</span>
      <div className="flex flex-col gap-2 sm:flex-row">
        <Select aria-label="Key" value={keyId} onChange={(e) => setKeyId(e.target.value)} className="sm:flex-1">
          {llm.map((k) => <option key={k.id} value={k.id}>{k.label}</option>)}
        </Select>
        <button type="button" aria-expanded={open} onClick={toggle} className={cx('input flex items-center justify-between gap-2 text-left sm:flex-[2]', !model && 'text-faint')}>
          <span className="truncate font-mono text-[13px]">{model || 'Choose a model'}</span><ChevronDown size={16} className="shrink-0 text-faint" aria-hidden />
        </button>
      </div>
      {open && <div className="mt-2">{models ? <ModelList models={models} value={model} onChange={(m) => { setModel(m); if (models.length) setOpen(false); }} /> : <p className="text-sm text-faint">Loading models</p>}</div>}
    </div>
  );
}
