import React, { useEffect, useMemo, useState } from 'react';
import { ArrowRight, FolderUp, GitCommit, GitPullRequest, Github, Folder, Play } from 'lucide-react';
import { listRepositories } from '../api';
import GitHubConnect from '../components/GitHubConnect';
import codeApi from '../coding/api';
import Upload from '../coding/Upload';
import { ago, Button, cx, ErrorNote, HowItGoes, Input } from '../coding/ui';
import api, { canThink } from './api';

/** What is in the box, so people see that it was understood. The server decides for real. */
function recognise(text) {
  const t = text.trim();
  if (!t) return '';
  if (/^@@+ -\d+(,\d+)? \+\d+/m.test(t)) return 'A diff';
  const links = t.split(/\s+/);
  if (links.length > 1 && links.length <= 5 && links.every((l) => /^(https:\/\/|git@)\S+$|^[\w.-]+\/[\w.-]+(#\d+)?$/.test(l))) return `${links.length} repositories, as one system`;
  if (!t.includes('\n')) {
    if (/\/pull\/\d+|\/-\/merge_requests\/\d+|\/pullrequest\/\d+|^[\w.-]+\/[\w.-]+#\d+$/.test(t)) return 'A pull request';
    if (/\/commits?\/[0-9a-f]{7,40}/i.test(t)) return 'A commit';
    if (/\/compare\/.+\.\.\.?.+/.test(t)) return 'A comparison';
    if (/^https:\/\/|^git@|^[\w.-]+\/[\w.-]+$/.test(t)) return 'A repository';
    if (!/[(){}=;<>]/.test(t)) return '';
  }
  return 'Code';
}

export default function Home({ user, onChange }) {
  const [text, setText] = useState('');
  const [open, setOpen] = useState(''); // which other way in is shown
  const [repositories, setRepositories] = useState(null);
  const [filter, setFilter] = useState('');
  const [roots, setRoots] = useState([]);
  const [path, setPath] = useState('');
  const [recent, setRecent] = useState([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const what = recognise(text);
  const connected = canThink(user);

  useEffect(() => {
    api.recent().then(setRecent).catch(() => {});
    codeApi.capabilities().then((c) => setRoots(c.local_folders)).catch(() => {});
  }, []);
  useEffect(() => { if (open === 'github' && user.github) listRepositories().then(setRepositories).catch((e) => setError(e.message)); }, [open, user.github]);
  const shown = useMemo(() => (repositories || []).filter((r) => r.name.toLowerCase().includes(filter.toLowerCase())).slice(0, 40), [repositories, filter]);

  const start = async (source, name = 'main') => {
    setBusy(name);
    setError('');
    try {
      window.location.hash = `/explain/${(await api.start(source)).id}`;
    } catch (e) {
      setError(e.message);
      setBusy('');
      if (/connect (GitHub|another)|token/i.test(e.message)) setOpen('github');
    }
  };
  const submit = () => { if (text.trim() && !busy) start({ type: 'auto', text }); };
  const other = (key, Icon, label) => (
    <button key={key} type="button" aria-expanded={open === key} onClick={() => setOpen(open === key ? '' : key)} className={cx('inline-flex items-center gap-2 rounded-lg px-3 py-2 text-sm', open === key ? 'bg-zinc-800 text-ink' : 'text-soft hover:bg-zinc-900 hover:text-ink')}><Icon size={16} aria-hidden />{label}</button>);

  return (
    <div className="mx-auto max-w-3xl pt-2 sm:pt-12">
      <h1 className="text-3xl font-bold tracking-tight sm:text-[2.6rem] sm:leading-tight">Understand the code before you accept it</h1>
      <p className="mt-3 text-lg text-soft">Paste what the AI changed. You get it explained step by step: what it does, why, and what else it touches.</p>

      <div className="panel mt-8 focus-within:border-zinc-600">
        <textarea aria-label="A link or code" autoFocus rows={text.includes('\n') && !/ system$/.test(what) ? 12 : 3} value={text} spellCheck={false} onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey || (!text.includes('\n') && !e.shiftKey && what && what !== 'Code'))) { e.preventDefault(); submit(); } }}
          placeholder="Link to a pull request, a commit or a repository. Several links for a system of up to 5. Or paste a diff, or some code."
          className={cx('block w-full resize-none rounded-t-xl bg-transparent px-5 py-4 leading-relaxed placeholder:text-faint focus:outline-none', text.includes('\n') ? 'font-mono text-xs' : 'text-base')} />
        <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-3">
          <span className="text-sm text-soft" aria-live="polite">{what}</span>
          <Button kind="primary" busy={busy === 'main'} disabled={!text.trim() || !!busy} onClick={submit}>Explain it {busy !== 'main' && <ArrowRight size={16} aria-hidden />}</Button>
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-1">
        {other('github', Github, user.github ? 'My repositories' : 'Private repository')}
        {other('upload', FolderUp, 'Upload a folder')}
        {roots.length > 0 && other('local', Folder, 'Folder on this computer')}
        <button type="button" disabled={!!busy} onClick={() => start({ type: 'example' }, 'example')} className="inline-flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-brand-ink hover:bg-zinc-900 sm:ml-auto"><Play size={15} aria-hidden />{busy === 'example' ? 'Opening' : 'See an example'}</button>
      </div>

      {open && (
        <section className="panel arrive mt-3 p-5" aria-label="Another way in">
          {open === 'github' && !user.github && <GitHubConnect onChange={(me) => { onChange(me); setError(''); }} />}
          {open === 'github' && user.github && (
            <>
              <Input aria-label="Filter repositories" placeholder="Filter" value={filter} onChange={(e) => setFilter(e.target.value)} />
              {!repositories && !error && <p className="mt-3 text-sm text-faint">Loading</p>}
              <ul className="-mx-2 mt-2 max-h-72 overflow-y-auto">{shown.map((r) => <li key={r.name}><button type="button" disabled={!!busy} onClick={() => start({ type: 'git', url: r.name }, r.name)} className="flex w-full items-center justify-between gap-3 rounded-lg px-2 py-2 text-left text-sm hover:bg-sunk"><span className="truncate">{r.name}</span><span className="shrink-0 text-xs text-faint">{busy === r.name ? 'Opening' : r.private ? 'Private' : ''}</span></button></li>)}</ul>
            </>)}
          {open === 'upload' && <Upload value={null} note="It is only read, never run." onChange={(u) => u && start({ type: 'upload', id: u.id, name: u.name }, 'upload')} />}
          {open === 'local' && (
            <div className="space-y-3">
              <Input aria-label="Folder" value={path} onChange={(e) => setPath(e.target.value)} placeholder={`${roots[0]}/my-project`} spellCheck={false} />
              <div className="flex flex-wrap gap-2"><Button kind="primary" busy={busy === 'edits'} disabled={!path.trim() || !!busy} onClick={() => start({ type: 'edits', path: path.trim() }, 'edits')}>Explain what I have not committed</Button><Button busy={busy === 'local'} disabled={!path.trim() || !!busy} onClick={() => start({ type: 'local', path: path.trim() }, 'local')}>Explain the whole project</Button></div>
            </div>)}
        </section>)}
      <div className="mt-4"><ErrorNote>{error}</ErrorNote></div>
      <HowItGoes className="mt-8" steps={[['Give us the code', 'A link, a diff, a folder or an upload. It is read, never run.'], ['We compute what changed', 'Old and new code side by side, on the same inputs. Takes seconds, uses no tokens.'], ['Walk through it', 'An explanation in order, a map, a review and documents. Hand the fixes to your agent.']]} />
      {!connected && <p className="mt-4 text-sm text-faint">Works without a model. <a className="link" href="#/welcome">Connect a key</a>, or <a className="link" href="#/agents">your Claude Code, Codex or Antigravity</a>, to have it told in full sentences.</p>}
      <p className="mt-2 text-sm text-faint">How good are the checks? <a className="link" href="#/scoreboard">See them measured on known bugs</a>.</p>

      {recent.length > 0 && (
        <section className="mt-12 lg:hidden" aria-label="Recent">
          <h2 className="mb-2 text-sm font-medium text-soft">Recent</h2>
          <ul className="-mx-2">{recent.slice(0, 6).map((r) => { const Icon = r.is_change ? GitPullRequest : GitCommit; return <li key={r.id}><a href={`#/explain/${r.id}`} className="flex items-center gap-3 rounded-lg px-2 py-2 text-sm hover:bg-sunk"><Icon size={15} className="shrink-0 text-faint" aria-hidden /><span className="min-w-0 flex-1 truncate">{r.name}</span><span className="shrink-0 text-xs text-faint">{ago(r.created_at)}</span></a></li>; })}</ul>
        </section>)}
    </div>
  );
}
