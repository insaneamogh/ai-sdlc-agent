import React, { useCallback, useEffect, useState } from 'react';
import { BookMarked, Check, FolderOpen, Plug, Trash2 } from 'lucide-react';
import { getMe } from '../api';
import { request } from '../coding/api';
import { ago, Button, CopyButton, cx, ErrorNote, Input } from '../coding/ui';
import { Severity } from './parts';

const call = (method, path = '', body) => request('/api/v1/my-agents', method, path, body);
const WHAT = [
  ['It checks while the agent works', 'After each edit and before "done", the old and new code are computed side by side. If something broke, the agent gets the exact input and fixes it.'],
  ['All agents share one memory', 'Plan used up in one? Open the next. It knows what was asked, what is done and what is left.'],
  ['Your plan does the thinking', 'Your agent reviews with our facts, on the account you already pay for. We never see your sign-in.'],
];

/** Claude Code, Codex, Antigravity and Grok Build: connect them to a project, and see what they did there. */
export default function Agents({ user, onChange }) {
  const [home, setHome] = useState(null);
  const [folder, setFolder] = useState(localStorage.getItem('agents-folder') || '');
  const [project, setProject] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState('');
  const [after, setAfter] = useState(null);

  const act = useCallback(async (name, work) => {
    setBusy(name);
    setError('');
    try { await work(); } catch (e) { setError(e.message); }
    setBusy('');
  }, []);
  const open = useCallback((path) => act('open', async () => {
    setProject(null);
    const found = await call('POST', '/project', { folder: path });
    setProject(found);
    setFolder(found.folder);
    localStorage.setItem('agents-folder', found.folder);
  }), [act]);
  useEffect(() => {
    call('GET').then((h) => { setHome(h); const last = localStorage.getItem('agents-folder'); if (h.here && last) open(last); }).catch((e) => setError(e.message));
  }, [open]);
  const refresh = async () => setProject(await call('POST', '/project', { folder: project.folder }));
  const plug = (agent, on) => act(agent.id, async () => {
    const done = await call('POST', on ? '/connect' : '/disconnect', { folder: project.folder, agent: agent.id });
    setAfter(on ? { ...done, on } : null);
    await refresh();
  });
  const think = (agent) => act(`think-${agent}`, async () => { await call('PUT', '/thinker', { agent }); onChange(await getMe()); });

  if (!home) return error ? <ErrorNote>{error}</ErrorNote> : null;
  return (
    <div className="mx-auto max-w-4xl space-y-10">
      <header>
        <h1 className="text-3xl font-bold tracking-tight">Keep your own coding agent. We watch its back.</h1>
        <p className="mt-3 text-lg text-soft">Work in Claude Code, Codex, Cursor, Antigravity, Kiro or any other app that speaks MCP, on the account you already have. Connect it once per project.</p>
        <dl className="mt-8 grid gap-px overflow-hidden rounded-xl border border-line bg-line md:grid-cols-3">
          {WHAT.map(([title, text]) => <div key={title} className="bg-card p-5"><dt className="font-medium">{title}</dt><dd className="mt-1.5 text-sm leading-relaxed text-soft">{text}</dd></div>)}
        </dl>
      </header>

      {!home.here ? <Elsewhere agents={home.agents} /> : (
        <>
          <Step number="1" title="Choose the project">
            <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); setAfter(null); open(folder.trim()); }}>
              <Input className="min-w-0 flex-1 basis-64 font-mono" aria-label="Project folder" value={folder} onChange={(e) => setFolder(e.target.value)} placeholder={`${home.folders[0]}/my-project`} spellCheck={false} />
              <Button type="submit" icon={FolderOpen} busy={busy === 'open'} disabled={!folder.trim() || !!busy}>Open</Button>
            </form>
            <p className="mt-2 text-sm text-faint">A folder with a git repository, inside {home.folders.join(' or ')}.</p>
          </Step>
          <ErrorNote>{error}</ErrorNote>

          {project && (
            <Step number="2" title="Connect your agents">
              <ul className="grid gap-3 sm:grid-cols-2">{home.agents.map((a) => {
                const on = project.agents[a.id] === 'connected';
                return (
                  <li key={a.id} className={cx('panel flex items-center gap-3 p-4', on && 'border-good/40')}>
                    <span className="min-w-0 flex-1"><span className="flex items-center gap-2 font-medium">{a.name}{on && <Check size={15} className="text-good" aria-hidden />}</span>
                      <span className="block text-sm text-faint">{on ? 'Connected' : a.installed ? `Installed, uses your ${a.plan}` : `Not found: no "${a.program}" command`}</span></span>
                    <Button kind={on || !a.installed ? 'plain' : 'primary'} icon={on ? undefined : Plug} busy={busy === a.id} disabled={!!busy} onClick={() => plug(a, !on)}>{on ? 'Disconnect' : 'Connect'}</Button>
                  </li>);
              })}</ul>
              {after?.on && <div className="panel arrive mt-3 border-brand/50 p-4 text-sm leading-relaxed"><p className="font-medium">{after.name} is connected. One last thing:</p><p className="mt-1 text-soft">{after.after}</p>
                <p className="mt-2 text-xs text-faint">Added {after.files.join(', ')}. {after.shared.length ? `Your team's repository already had ${after.shared.join(', ')}, so git shows a change there.` : 'Git does not offer these files, so they stay on this computer.'}</p></div>}
              <details className="mt-3 text-sm"><summary className="cursor-pointer text-soft hover:text-ink">Another app? Paste this into its MCP settings</summary>
                <div className="mt-2 flex items-start gap-2 rounded-lg bg-sunk py-2 pl-3 pr-1"><pre className="min-w-0 flex-1 overflow-x-auto text-xs">{project.by_hand}</pre><CopyButton text={project.by_hand} label="" /></div>
                <p className="mt-2 text-xs text-faint">It gets all tools and the shared memory. Only the automatic checks need hooks, so ask it to check its changes with sdlc.</p></details>
            </Step>)}

          {project && (
            <Step number="3" title="What they did here" aside={project.sessions.length > 0 && <button type="button" className="inline-flex items-center gap-1.5 text-sm text-faint hover:text-ink" onClick={() => window.confirm('Delete the shared notes of this project?') && act('forget', async () => { await call('POST', '/forget', { folder: project.folder }); await refresh(); })}><Trash2 size={14} aria-hidden />Delete notes</button>}>
              {!project.sessions.length && <p className="text-sm text-soft">Nothing yet. After your first request in a connected agent it shows up here, and in every other agent.</p>}
              <ol className="space-y-3">{project.sessions.map((s, i) => <Session key={`${s.agent}${s.session}${i}`} s={s} />)}</ol>
              {project.review?.findings?.length > 0 && (
                <div className="panel mt-6 p-4"><h3 className="font-medium">Latest review <span className="text-sm font-normal text-faint">by {project.review.findings[0].by}, {ago(project.review.at * 1000)}</span></h3><p className="mt-1 text-sm text-soft">{project.review.text}</p>
                  <ul className="mt-3 divide-y divide-line">{project.review.findings.map((f, k) => <li key={k} className="py-3 text-sm"><p className="flex flex-wrap items-baseline gap-x-3"><b className="font-medium">{f.title}</b><Severity value={f.severity} /><code className="text-xs text-faint">{f.file}:{f.line}</code></p><p className="mt-1 leading-relaxed text-soft">{f.why}</p></li>)}</ul></div>)}
              <p className="mt-3 text-xs text-faint">Kept in .git/sdlc of the project, on this computer, and never committed. The agents you connect read it, so it reaches the companies behind them.</p>
            </Step>)}

          {project && <Facts project={project} busy={busy} act={act} onChange={(facts) => setProject({ ...project, facts })} />}

          <Step title="Who thinks for this app?">
            <p className="mb-3 text-sm text-soft">Explanations and deeper reviews here can be written by an agent on this computer, on your own plan. It starts by itself for each new explanation, and only reads.</p>
            <div className="flex flex-wrap gap-2" role="group" aria-label="Who thinks for this app">
              {[{ id: '', name: Object.keys(user.providers).length ? 'My model key' : 'Nobody, only computed facts', installed: true, thinks: true }, ...home.agents].filter((a) => a.installed && a.thinks).map((a) => (
                <button key={a.id} type="button" aria-pressed={user.agent === a.id} disabled={!!busy} onClick={() => think(a.id)} className={cx('rounded-lg border px-3.5 py-2 text-sm', user.agent === a.id ? 'border-brand bg-brand/10 text-ink' : 'border-line text-soft hover:border-zinc-600 hover:text-ink')}>{a.name}</button>))}
            </div>
          </Step>
        </>)}
    </div>
  );
}

/** What the agents learned, and what the user wants them to know. */
function Facts({ project, busy, act, onChange }) {
  const [text, setText] = useState('');
  const [about, setAbout] = useState('');
  const send = (body, name) => act(name, async () => { onChange(await call('POST', '/facts', { folder: project.folder, ...body })); if (body.text) { setText(''); setAbout(''); } });
  return (
    <Step title="What everyone should remember">
      <p className="mb-3 text-sm text-soft">Rules, decisions and traps that the code does not show. Each agent gets one when it works on something it is about, and is told when that code has changed since.</p>
      <form className="flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); send({ text, about }, 'fact'); }}>
        <Input aria-label="Something to remember" className="min-w-0 flex-1 basis-72" value={text} onChange={(e) => setText(e.target.value)} placeholder="Guests can buy without an account, so user may be missing" />
        <Input aria-label="File or function it is about" className="min-w-0 basis-48 font-mono sm:max-w-[14rem]" value={about} onChange={(e) => setAbout(e.target.value)} placeholder="shop.py::price" spellCheck={false} />
        <Button type="submit" icon={BookMarked} busy={busy === 'fact'} disabled={!text.trim() || !!busy}>Remember</Button>
      </form>
      <ul className="mt-3 divide-y divide-line text-sm">{project.facts.map((f) => (
        <li key={f.id} className="flex items-start gap-3 py-2.5"><span className="min-w-0 flex-1 break-words">{f.text}<span className="block text-xs text-faint">{f.about && <code>{f.about}</code>}{f.about && ', '}from {f.name}, {ago(f.at * 1000)}{f.stale && <span className="text-warn">, that code has changed since</span>}</span></span>
          <button type="button" aria-label={`Forget: ${f.text}`} title="Forget" disabled={!!busy} onClick={() => send({ forget: f.id }, 'fact')} className="rounded p-1 text-faint hover:text-bad"><Trash2 size={14} /></button></li>))}</ul>
    </Step>);
}

const Step = ({ number, title, aside, children }) => (
  <section><div className="mb-3 flex items-center gap-3"><h2 className="flex items-center gap-3 text-lg font-semibold">{number && <span aria-hidden className="grid h-6 w-6 place-items-center rounded-full bg-zinc-800 text-xs text-soft">{number}</span>}{title}</h2><span className="ml-auto">{aside}</span></div>{children}</section>);

function Session({ s }) {
  const [said, after] = s.answer.split('\nAfter the checks: ');
  return (
    <li className="panel p-4 text-sm">
      <p className="flex items-baseline justify-between gap-3"><b className="font-medium">{s.name}</b><span className="text-xs text-faint">{s.branch && `${s.branch}, `}{ago(s.at * 1000)}</span></p>
      {s.requests.length > 0 && <p className="mt-1.5 line-clamp-3 break-words">{s.requests[s.requests.length - 1]}</p>}
      {s.progress && <p className="mt-2 whitespace-pre-line break-words border-l-2 border-brand/50 pl-3 leading-relaxed text-soft">{s.progress}</p>}
      {said ? <details className="mt-2 text-soft"><summary className="cursor-pointer text-faint">Its answer</summary><p className="mt-1.5 whitespace-pre-line break-words leading-relaxed">{said}{after && `\n\nAfter the checks: ${after}`}</p></details>
        : s.requests.length > 0 && <p className="mt-2 text-warn">Stopped before it answered. Another agent can carry on.</p>}
    </li>);
}

/** On a server there are no agents of the visitor. Say how to get this at home. */
function Elsewhere({ agents }) {
  const lines = [['Get the app on your computer', 'git clone https://github.com/insaneamogh/ai-sdlc-agent.git && cd ai-sdlc-agent && make install link'], ['In your project, connect every agent you have', 'sdlc connect'], ['See this page with your projects', 'sdlc web']];
  return (
    <section>
      <h2 className="text-lg font-semibold">Two sign-ins, for two different things</h2>
      <dl className="mb-10 mt-3 grid gap-px overflow-hidden rounded-xl border border-line bg-line sm:grid-cols-2">
        <div className="bg-card p-5"><dt className="font-medium">Your account on this site</dt><dd className="mt-1.5 text-sm leading-relaxed text-soft">Keeps your explanations and settings. It does not matter which company vouches for you: this site cannot use your plan with them.</dd></div>
        <div className="bg-card p-5"><dt className="font-medium">Your plan with Claude, ChatGPT or Google</dt><dd className="mt-1.5 text-sm leading-relaxed text-soft">Stays in the maker's own program on your computer. Our app there starts that program and reads its answer. No password or token ever leaves it.</dd></div>
      </dl>
      <h2 className="text-lg font-semibold">Your agents are on your computer, so this part runs there</h2>
      <p className="mt-2 text-sm leading-relaxed text-soft">Three commands. No key and no account needed: {agents.map((a) => a.name).join(', ')} keep their own sign-in, and nothing of it comes to this site.</p>
      <ol className="mt-5 space-y-4">{lines.map(([title, line], i) => (
        <li key={line}><p className="mb-1.5 text-sm font-medium">{i + 1}. {title}</p><div className="flex items-center gap-2 rounded-lg bg-sunk py-1 pl-3 pr-1"><code className="min-w-0 flex-1 break-words py-1 font-mono text-xs">{line}</code><CopyButton text={line} label="" /></div></li>))}</ol>
      <p className="mt-5 text-sm text-faint">Then keep working in your agent. Undo it any time with <code>sdlc disconnect</code>.</p>
    </section>);
}
