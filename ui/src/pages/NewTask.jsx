import React, { useEffect, useRef, useState } from 'react';
import { ArrowRight, ChevronDown, Play } from 'lucide-react';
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
  const [source, setSource] = useState(saved.source || '');
  const [url, setUrl] = useState(saved.url || '');
  const [ref, setRef] = useState('');
  const [path, setPath] = useState(saved.path || '');
  const [mode, setMode] = useState('build');
  const [permission, setPermission] = useState(saved.permission || 'auto');
  const [inPlace, setInPlace] = useState(!!saved.inPlace);
  const [requirements, setRequirements] = useState(false);
  const [keyId, setKeyId] = useState(llm.some((k) => k.id === saved.keyId) ? saved.keyId : llm[0]?.id || '');
  const [model, setModel] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const key = llm.find((k) => k.id === keyId);
  const chosen = model || key?.meta.model || '';

  useEffect(() => { api.capabilities().then(setCaps).catch(() => {}); }, []);
  const local = !!caps?.local_folders.length;
  const effectiveSource = !source ? (local ? 'local' : 'git') : source === 'local' && caps && !local ? 'git' : source;
  const direct = effectiveSource === 'local' && inPlace;
  const issue = /^https:\/\/github\.com\/[\w.-]+\/[\w.-]+\/(issues|pull)\/\d+|^[\w.-]+\/[\w.-]+#\d+$/.test(ticket.trim());

  const start = async (e) => {
    e?.preventDefault();
    setBusy(true);
    setError('');
    try {
      const run = await api.startRun({
        task, ticket_id: ticket.trim(), mode, requirements: requirements && mode === 'build', permission,
        credential_id: keyId || null, model: chosen || null, source: { type: effectiveSource, url: url.trim(), ref: ref.trim(), path: path.trim(), in_place: direct },
      });
      localStorage.setItem('last-task', JSON.stringify({ source: effectiveSource, url, path, permission, inPlace, keyId }));
      go(`run/${run.id}`);
    } catch (err) {
      setError(err.message);
      setBusy(false);
    }
  };
  const ready = (task.trim() || ticket.trim()) && chosen && (effectiveSource === 'git' ? url.trim() || issue : effectiveSource === 'local' ? path.trim() : true);

  return (
    <main className="h-full overflow-y-auto">
      <form onSubmit={start} className="mx-auto max-w-2xl px-4 py-8 sm:py-14">
        <h1 className="text-2xl font-semibold tracking-tight">What should we build?</h1>
        <p className="mt-1 text-sm text-soft">{direct ? 'The agent edits your folder directly and runs the tests. You can undo each request.' : 'The agent writes the code in its own copy, runs the tests, and shows you the diff.'}</p>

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
                { value: 'git', label: 'Repository' }, ...(local ? [{ value: 'local', label: 'Local folder' }] : []), { value: 'empty', label: 'Start empty' }]} />
            </div>
            {effectiveSource === 'git' && (
              <div className="flex flex-col gap-2 sm:flex-row">
                <Input aria-label="Repository" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="github.com/owner/name" spellCheck={false} className="sm:flex-[2]" onBlur={() => setUrl((u) => u.replace(/^(www\.)?(?=[\w-]+\.\w+\/)/, 'https://'))} />
                <Input aria-label="Branch" value={ref} onChange={(e) => setRef(e.target.value)} placeholder="Default branch" spellCheck={false} className="sm:flex-1" />
              </div>
            )}
            {effectiveSource === 'git' && caps && !caps.github && <p className="mt-1.5 text-xs text-faint">Public repositories work now. For private ones, <a className="text-brand-ink underline" href="#/settings">add a GitHub token</a>.</p>}
            {effectiveSource === 'local' && <Input aria-label="Folder" value={path} onChange={(e) => setPath(e.target.value)} placeholder={`${caps?.local_folders[0] || '/path/to'}/my-project`} spellCheck={false} />}
            {effectiveSource === 'local' && <div className="mt-3"><Toggle checked={inPlace} onChange={setInPlace} label="Edit this folder directly" hint={inPlace ? 'Changes appear in your editor as they are made. Your commits and branches are not touched.' : 'Off: the agent works on a copy and your folder stays as it is.'} /></div>}
          </div>

          <ModelChoice llm={llm} keyId={keyId} setKeyId={(k) => { setKeyId(k); setModel(''); }} model={chosen} setModel={setModel} />

          <details className="group">
            <summary className="flex cursor-pointer list-none items-center gap-1.5 text-sm font-medium"><ChevronDown size={16} className="-rotate-90 transition-transform group-open:rotate-0" aria-hidden />More options</summary>
            <div className="mt-4 space-y-4 pl-5">
              <Field label="Start from a ticket" hint={caps?.jira ? 'A GitHub issue or a Jira ticket. Its text is added to the task.' : <>A GitHub issue. To use Jira tickets, <a className="text-brand-ink underline" href="#/settings">connect Jira</a>.</>}>
                <Input value={ticket} onChange={(e) => setTicket(e.target.value)} placeholder={caps?.jira ? 'owner/name#12 or PROJ-123' : 'owner/name#12'} spellCheck={false} /></Field>
              <Toggle checked={requirements} onChange={setRequirements} label="List requirements first" hint="Turns a long ticket into numbered requirements the agent must meet. One extra model call." />
              <Field label="Ask me first" hint={caps ? sandboxText(caps) : ''}>
                <Select value={permission} onChange={(e) => setPermission(e.target.value)}>
                  <option value="auto">Never, work on its own</option><option value="edits">Before running commands</option><option value="ask">Before every edit and command</option>
                </Select></Field>
            </div>
          </details>
        </div>
        <p className="mt-10 border-t border-line pt-4 text-sm text-soft">New here? <DemoButton /> It fixes two bugs in a small project and needs no key.</p>
      </form>
    </main>
  );
}

export function DemoButton() {
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  return (
    <button type="button" disabled={busy} className="inline-flex items-center gap-1 text-brand-ink underline disabled:opacity-50" onClick={async () => {
      setBusy(true);
      try { go(`run/${(await api.startRun({ source: { type: 'demo' } })).id}`); } catch (e) { toast(e.message, 'error'); setBusy(false); }
    }}><Play size={14} aria-hidden />Watch the demo.</button>
  );
}

function sandboxText(caps) {
  if (caps.sandbox === 'off') return 'This server has no sandbox, so commands are turned off and results cannot be tested.';
  if (caps.sandbox === 'none') return 'This server runs commands without a sandbox, so it always asks.';
  return `Commands always run in a sandbox. ${{ on: 'It has network access.', ask: 'If one needs the network, for example to install packages, you are asked.', off: 'It has no network access.' }[caps.network]}`;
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
