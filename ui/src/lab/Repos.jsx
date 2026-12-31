import React, { useEffect, useRef, useState } from 'react';
import { ExternalLink, FolderUp, Play, Search, Star } from 'lucide-react';
import Upload from '../coding/Upload';
import { Button, cx, ErrorNote, Input } from '../coding/ui';
import { labProjects } from '../components/Sidebar';
import api from '../understand/api';
import { Panel } from '../understand/parts';
import { useLevel } from './common';
import { keep } from './progress';

const many = (n) => (n >= 1000 ? `${(n / 1000).toFixed(n >= 10_000 ? 0 : 1)}k` : `${n}`);

/** Bring a hardware project to have it checked, or find one to learn from. */
export default function Repos({ query }) {
  const level = useLevel();
  const [text, setText] = useState('');
  const [upload, setUpload] = useState(false);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const start = async (source, name) => {
    setBusy(name);
    setError('');
    try {
      const { id } = await api.start(source);
      keep('lab.projects', JSON.stringify([id, ...labProjects()].slice(0, 50)));
      window.location.hash = `/explain/${id}/hardware`;
    } catch (e) { setError(e.message); setBusy(''); }
  };
  const [before, setBefore] = useState([]);
  useEffect(() => { const mine = labProjects(); if (mine.length) api.recent().then((all) => setBefore(all.filter((r) => mine.includes(r.id)).slice(0, 6))).catch(() => {}); }, []);
  const submit = (e) => { e.preventDefault(); if (text.trim() && !busy) start({ type: 'auto', text: text.trim() }, 'main'); };
  return (
    <div className="space-y-8">
      <header className="max-w-3xl"><h1 className="text-2xl font-bold tracking-tight">Hardware projects</h1><p className="mt-2 leading-relaxed text-soft">{level === 'new' ? 'Paste a link to a robot project. You see which pin does what, how the robot is built, and what will not work.' : 'Firmware, URDF, MJCF, ROS and KiCad: pin tables, interrupt safety, timing, inertias, topic graph and QoS, computed from the source without running it.'}</p></header>
      <Panel title="Check a project">
        <form onSubmit={submit} className="flex flex-wrap gap-2"><Input aria-label="Link to a project" className="min-w-0 flex-[1_1_16rem]" placeholder="github.com/someone/my-robot" value={text} spellCheck={false} onChange={(e) => setText(e.target.value)} /><Button type="submit" kind="primary" icon={Search} busy={busy === 'main'} disabled={!text.trim() || !!busy}>Check it</Button></form>
        <div className="mt-3 flex flex-wrap gap-1"><Button kind="quiet" icon={FolderUp} aria-expanded={upload} onClick={() => setUpload(!upload)}>Upload a folder</Button><Button kind="quiet" icon={Play} busy={busy === 'example'} disabled={!!busy} onClick={() => start({ type: 'robot_example' }, 'example')}>See an example with mistakes in it</Button></div>
        {upload && <div className="mt-3"><Upload value={null} note="It is only read, never run." onChange={(u) => u && start({ type: 'upload', id: u.id, name: u.name }, 'upload')} /></div>}
        <div className="mt-3"><ErrorNote>{error}</ErrorNote></div>
        {before.length > 0 && <p className="mt-2 text-sm text-faint">Checked before: {before.map((r, i) => <React.Fragment key={r.id}>{i > 0 && ', '}<a className="link" href={`#/explain/${r.id}/hardware`}>{r.name}</a></React.Fragment>)}</p>}
        <p className="mt-2 text-sm text-faint">Only a robot model? <a className="link" href="#/lab/robots/own">Open it in 3D</a>. It stays in your browser.</p>
      </Panel>
      <Catalogue first={query.group || ''} onCheck={(name) => start({ type: 'git', url: name }, name)} busy={busy} />
    </div>);
}

function Catalogue({ first, onCheck, busy }) {
  const level = useLevel();
  const [q, setQ] = useState('');
  const [group, setGroup] = useState(first);
  const [live, setLive] = useState(false);
  const [found, setFound] = useState(null);
  const [error, setError] = useState('');
  const latest = useRef(0);
  useEffect(() => {
    latest.current += 1;
    const mine = latest.current;
    const timer = setTimeout(async () => {
      try {
        const r = await fetch(`/api/v1/lab/repos?${new URLSearchParams({ q, group, live: String(live && !!q.trim()) })}`);
        const data = await r.json();
        if (mine !== latest.current) return;
        if (!r.ok) throw new Error(typeof data.detail === 'string' ? data.detail : 'The list could not be loaded.');
        setFound(data);
        setError('');
      } catch (e) { if (mine === latest.current) setError(e.message); }
    }, q ? 250 : 0);
    return () => clearTimeout(timer);
  }, [q, group, live]);
  const groups = found?.groups || {};
  const card = (r) => (
    <li key={r.name} className="panel flex flex-col p-4">
      <div className="flex items-start justify-between gap-3"><a className="min-w-0 break-words font-medium hover:underline" href={`https://github.com/${r.name}`} target="_blank" rel="noreferrer">{r.name.split('/')[1]}<ExternalLink size={12} className="ml-1.5 inline text-faint" aria-hidden /><span className="block text-xs font-normal text-faint">{r.name.split('/')[0]}</span></a><span className="inline-flex shrink-0 items-center gap-1 text-xs text-soft"><Star size={12} aria-hidden /><span className="sr-only">Stars: </span>{many(r.stars)}</span></div>
      <p className="mt-2 flex-1 text-sm leading-relaxed text-soft">{r[level] || r.description}</p>
      <div className="mt-3 flex items-center justify-between gap-3 text-xs text-faint"><span className="min-w-0 truncate">{[r.licence || 'no licence', groups[r.group], r.archived && 'archived'].filter(Boolean).join(', ')}</span><button type="button" disabled={!!busy} onClick={() => onCheck(r.name)} className="shrink-0 text-brand-ink hover:underline disabled:opacity-50">{busy === r.name ? 'Opening' : 'Look into it'}</button></div>
    </li>);
  return (
    <section aria-label="Open-source projects" className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3"><div><h2 className="text-lg font-semibold">Learn from real projects</h2><p className="mt-1 text-sm text-soft">Picked by hand, checked on GitHub{found?.checked ? ` on ${new Date(found.checked).toLocaleDateString(undefined, { day: 'numeric', month: 'long', year: 'numeric' })}` : ''}.</p></div>
        <div className="w-full sm:w-72"><Input aria-label="Search hardware projects" placeholder="Search: gripper, lidar, stepper" value={q} onChange={(e) => setQ(e.target.value)} /></div></div>
      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Kind of project">{[['', 'All'], ...Object.entries(groups)].map(([k, t]) => <button key={k} type="button" aria-pressed={group === k} onClick={() => setGroup(k)} className={cx('rounded-md border px-2.5 py-1 text-xs', group === k ? 'border-zinc-600 bg-zinc-800 text-ink' : 'border-line text-soft hover:text-ink')}>{t}</button>)}</div>
      <ErrorNote>{error}</ErrorNote>
      {found && <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{found.repos.map(card)}</ul>}
      {found && !found.repos.length && <p className="text-sm text-soft">Nothing in our list for that.</p>}
      {q.trim() && <div className="border-t border-line pt-4">{!live ? <Button icon={Search} onClick={() => setLive(true)}>Search all of GitHub for "{q.trim()}"</Button> : (
        <><h3 className="mb-3 font-medium">From GitHub</h3>{found?.live?.note && <p className="mb-3 text-sm text-soft">{found.live.note}</p>}{!found?.live && <p className="text-sm text-soft">Searching</p>}<ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{found?.live?.repos.map(card)}</ul></>)}</div>}
    </section>);
}
