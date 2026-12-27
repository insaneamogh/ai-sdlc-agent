import React, { useEffect, useState } from 'react';
import { ArrowRight, Check, ChevronDown, Github, Minus, Play } from 'lucide-react';
import { listModels, listRepositories } from '../api';
import GitHubConnect from '../components/GitHubConnect';
import api from './api';
import RepoPicker, { ownerOf } from './RepoPicker';
import Upload from './Upload';
import { ago, Button, ErrorNote, Field, Input, Segmented, Select, Status, Toggle } from './ui';

const saved = (() => { try { return JSON.parse(localStorage.getItem('last-session')) || {}; } catch { return {}; } })();
const IDEAS = ['Explain how this project is put together', 'Find a bug, fix it and add a test for it', 'Add tests for the code that has none'];

export default function Start({ user, onChange, onOpen }) {
  const connected = Object.entries(user.providers);
  const [caps, setCaps] = useState(null);
  const [recent, setRecent] = useState(null);
  const [repositories, setRepositories] = useState([]);
  const [listError, setListError] = useState('');
  const [connecting, setConnecting] = useState(false);
  const [task, setTask] = useState('');
  const [source, setSource] = useState(saved.source || '');
  const [url, setUrl] = useState(saved.url || '');
  const [ref, setRef] = useState('');
  const [path, setPath] = useState(saved.path || '');
  const [upload, setUpload] = useState(null);
  const [inPlace, setInPlace] = useState(!!saved.inPlace);
  const [mode, setMode] = useState('build');
  const [permission, setPermission] = useState(saved.permission || 'auto');
  const [provider, setProvider] = useState(user.default_provider);
  const [model, setModel] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    api.capabilities().then(setCaps).catch((e) => setError(e.message));
    api.recent().then(setRecent).catch(() => setRecent([]));
  }, []);
  useEffect(() => {
    setListError('');
    if (user.github) listRepositories().then(setRepositories).catch((e) => setListError(e.message));
    else setRepositories([]);
  }, [user.github]);

  const local = !!caps?.local_folders.length;
  const where = !source ? (local ? 'local' : 'git') : source === 'local' && caps && !local ? 'git' : source;
  const direct = where === 'local' && inPlace;
  const chosen = model || user.providers[provider]?.model || '';
  const code = { git: url.trim(), local: path.trim(), upload }[where] ?? true;
  const missing = !connected.length ? 'Connect a model first' : !task.trim() ? 'Describe the task' : !code ? { git: 'Choose a repository', local: 'Enter a folder', upload: 'Choose the code to upload' }[where] : '';

  const start = async (body) => {
    setBusy(true);
    setError('');
    try { onOpen((await api.start(body)).id); } catch (e) {
      setError(e.message);
      setBusy(false);
      if (where === 'git' && /connect (GitHub|another)|token/i.test(e.message)) setConnecting(true);
    }
  };
  const submit = () => {
    if (missing || busy) return;
    localStorage.setItem('last-session', JSON.stringify({ source: where, url, path, permission, inPlace }));
    const from = where === 'upload' ? { type: 'upload', id: upload.id, name: upload.name } : { type: where, url: url.trim(), ref: ref.trim(), path: path.trim(), in_place: direct };
    start({ task, mode, permission, provider, model: chosen, source: from });
  };
  const demo = () => start({ source: { type: 'demo' } });

  return (
    <div>
      <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">What should we build?</h1>
      <p className="mt-3 text-soft">{direct ? 'The agent edits your folder directly and runs the tests. You can undo each request.' : 'The agent works in its own copy of your code, runs the tests and shows you every change. Keep talking to it until it is right.'}</p>

      <div className="mt-8 grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="min-w-0 space-y-6">
          {!connected.length && (
            <div className="panel flex flex-wrap items-center justify-between gap-4 border-brand/50 p-5">
              <p className="min-w-0 flex-1 basis-60 text-sm">Connect a model with your own key, or watch the agent fix two bugs in a sample project first.</p>
              <div className="flex gap-2"><Button icon={Play} busy={busy} onClick={demo}>Run the demo</Button><a href="#/welcome" className="inline-flex items-center rounded-lg bg-brand px-3 py-2 text-sm font-medium text-on-brand hover:opacity-90">Connect a model</a></div>
            </div>)}

          <div className="panel">
            <textarea aria-label="Task" value={task} onChange={(e) => setTask(e.target.value)} rows={4} autoFocus
              onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) submit(); }}
              placeholder={mode === 'plan' ? 'Describe the change you want a plan for' : 'Describe a feature, a bug or a question about the code'}
              className="block w-full resize-y rounded-t-xl bg-transparent px-5 py-4 text-base leading-relaxed placeholder:text-faint focus:outline-none" />
            {!task && <div className="flex flex-wrap gap-2 px-5 pb-4">{IDEAS.map((idea) => <button key={idea} type="button" onClick={() => setTask(idea)} className="rounded-full border border-line px-3 py-1 text-xs text-soft hover:border-zinc-600 hover:text-ink">{idea}</button>)}</div>}

            <div className="border-t border-line p-5">
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-medium">Code</span>
                <Segmented label="Where the code is" value={where} onChange={setSource} options={[
                  ...(local ? [{ value: 'local', label: 'Local folder' }] : []), { value: 'git', label: 'Repository' }, { value: 'upload', label: 'Upload' }, { value: 'empty', label: 'New project' }]} />
              </div>
              {where === 'git' && (
                <>
                  <RepoPicker url={url} setUrl={setUrl} branch={ref} setBranch={setRef} repositories={repositories} connected={!!user.github} />
                  <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-faint">
                    <span className="inline-flex items-center gap-1.5"><Github size={13} aria-hidden />{!user.github ? 'Public repositories work now.' : user.github.private === false ? 'Your token only covers public repositories.' : `Connected${user.github.hint ? ` as ${user.github.login}` : ''}, including the private repositories your token covers.`}</span>
                    <button type="button" className="link" aria-expanded={connecting} onClick={() => setConnecting(!connecting)}>{connecting ? 'Close' : user.github ? 'Use another token' : 'Open a private repository'}</button>
                  </div>
                  {listError && <div className="mt-2"><ErrorNote>{`Your repositories could not be listed. ${listError}`}</ErrorNote></div>}
                  {connecting && (
                    <div className="mt-4 rounded-lg border border-line bg-page p-4">
                      <GitHubConnect owner={ownerOf(url)} onChange={(me) => { onChange(me); setConnecting(false); setError(''); }} />
                      <p className="mt-3 border-t border-line pt-3 text-xs text-faint">No token, or the code is somewhere else? <button type="button" className="link" onClick={() => { setSource('upload'); setConnecting(false); }}>Upload the folder</button> instead.</p>
                    </div>)}
                </>)}
              {where === 'upload' && <Upload value={upload} onChange={setUpload} />}
              {where === 'empty' && <p className="text-sm text-faint">Starts in an empty folder. Download the project when it is done.</p>}
              {where === 'local' && <Input aria-label="Folder" value={path} onChange={(e) => setPath(e.target.value)} placeholder={`${caps?.local_folders[0] || '/path/to'}/my-project`} spellCheck={false} />}
              {where === 'local' && <div className="mt-3"><Toggle checked={inPlace} onChange={setInPlace} label="Edit this folder directly" hint={inPlace ? 'Changes appear in your editor as they are made. Your commits and branches are not touched.' : 'Off: the agent works on a copy and your folder stays as it is.'} /></div>}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-line px-5 py-3">
              <Segmented label="Mode" value={mode} onChange={setMode} options={[{ value: 'build', label: 'Build' }, { value: 'plan', label: 'Plan first' }]} />
              <div className="flex items-center gap-3">
                {missing && <span className="text-xs text-faint">{missing}</span>}
                <Button kind="primary" busy={busy} disabled={!!missing} onClick={submit}>{mode === 'plan' ? 'Make a plan' : 'Start'} {!busy && <ArrowRight size={16} aria-hidden />}</Button>
              </div>
            </div>
          </div>
          <ErrorNote>{error}</ErrorNote>
        </div>

        <aside className="space-y-6">
          <section className="panel space-y-5 p-5" aria-label="How the agent works">
            {connected.length > 0 && <Model connected={connected} provider={provider} setProvider={(p) => { setProvider(p); setModel(''); }} model={chosen} setModel={setModel} />}
            <Permission value={permission} onChange={setPermission} sandbox={caps?.sandbox} />
            {caps && <Capabilities caps={caps} />}
            {connected.length > 0 && <p className="border-t border-line pt-4 text-xs text-faint">New here? <button type="button" className="link" disabled={busy} onClick={demo}>Run the demo</button> on a sample project.</p>}
          </section>
          <section className="panel p-5 lg:hidden" aria-label="Recent sessions">
            <h2 className="mb-3 font-semibold">Recent sessions</h2>
            {recent?.length === 0 && <p className="text-sm text-faint">Your sessions will appear here.</p>}
            <ul className="-mx-2 max-h-[28rem] space-y-1 overflow-auto">
              {recent?.map((s) => (
                <li key={s.id}><a href={`#/sessions/${s.id}`} className="block rounded-lg px-2 py-2 hover:bg-sunk">
                  <span className="line-clamp-2 text-sm leading-snug">{s.title}</span>
                  <span className="mt-1 flex items-center justify-between text-xs text-faint"><Status run={s} /><span>{ago(s.created_at)}</span></span></a></li>))}
            </ul>
          </section>
        </aside>
      </div>
    </div>
  );
}

// Without a sandbox every command is asked for, so "never" would be a promise the server does not keep.
function Permission({ value, onChange, sandbox }) {
  const bare = sandbox === 'none';
  return (
    <Field label="Ask me first">
      <Select value={bare && value === 'auto' ? 'edits' : value} onChange={(e) => onChange(e.target.value)}>
        {!bare && <option value="auto">Never, work on its own</option>}<option value="edits">Before running commands</option><option value="ask">Before every edit and command</option>
      </Select>
    </Field>
  );
}

const LANGUAGES = { basedpyright: 'Python', 'typescript-language-server': 'JavaScript and TypeScript', gopls: 'Go', 'rust-analyzer': 'Rust', clangd: 'C and C++' };

function Capabilities({ caps }) {
  const checked = caps.language_servers.filter((s) => s.available).map((s) => LANGUAGES[s.name] || s.name);
  return (
    <ul className="space-y-2 text-xs text-soft">
      {[[caps.sandbox !== 'off', sandboxText(caps)], [checked.length > 0, checked.length ? `Checks types as it edits: ${checked.join(', ')}.` : 'No language servers are installed here.']].map(([ok, text]) => (
        <li key={text} className="flex gap-2">{ok ? <Check size={14} className="mt-px shrink-0 text-good" aria-hidden /> : <Minus size={14} className="mt-px shrink-0 text-warn" aria-hidden />}<span>{text}</span></li>))}
    </ul>
  );
}

function sandboxText(caps) {
  if (caps.sandbox === 'off') return 'Cannot run commands here, so results are not tested.';
  if (caps.sandbox === 'none') return 'Runs tests and commands. There is no sandbox here, so you approve each one.';
  return `Runs tests and commands in a sandbox. ${{ on: 'It has network access.', ask: 'If one needs the network, for example to install packages, you are asked.', off: 'It has no network access.' }[caps.network]}`;
}

function Model({ connected, provider, setProvider, model, setModel }) {
  const [models, setModels] = useState([]);
  const [open, setOpen] = useState(false);
  useEffect(() => {
    setModels([]);
    if (open && provider !== 'server') listModels(provider, {}).then((r) => setModels(r.models)).catch(() => {});
  }, [open, provider]);
  return (
    <div>
      <Field label="Model"><Select value={provider} onChange={(e) => setProvider(e.target.value)}>{connected.map(([id, p]) => <option key={id} value={id}>{p.name}: {p.model}</option>)}</Select></Field>
      {open
        ? <><Input aria-label="Model name" className="mt-2 font-mono" list="models" value={model} onChange={(e) => setModel(e.target.value)} spellCheck={false} /><datalist id="models">{models.map((m) => <option key={m} value={m} />)}</datalist></>
        : <button type="button" className="mt-1.5 inline-flex items-center gap-1 text-xs text-soft hover:text-ink" onClick={() => setOpen(true)}><ChevronDown size={13} aria-hidden />Use another model of this provider</button>}
    </div>
  );
}
