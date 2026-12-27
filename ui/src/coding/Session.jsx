import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { ArrowUp, Download, ExternalLink, FileArchive, Footprints, GitPullRequest, Hammer, PanelRight, Square, Trash2, Undo2 } from 'lucide-react';
import api from './api';
import Activity, { buildFeed } from './Activity';
import DiffView from './DiffView';
import insights from '../understand/api';
import GraphView from './GraphView';
import TraceView from './TraceView';
import { Button, cx, duration, ErrorNote, isActive, Status, tokens, useToast } from './ui';

const TABS = [['activity', 'Activity'], ['changes', 'Changes'], ['trace', 'Trace'], ['map', 'Code map']];

const go = (path) => { window.location.hash = path; };

/** Whether the conversation and the details fit side by side. */
function useSideBySide() {
  const [query] = useState(() => window.matchMedia('(min-width: 1280px)'));
  const [wide, setWide] = useState(query.matches);
  useEffect(() => {
    const update = () => setWide(query.matches);
    query.addEventListener('change', update);
    return () => query.removeEventListener('change', update);
  }, [query]);
  return wide;
}

export default function Session({ id }) {
  const [run, setRun] = useState(null);
  const [events, setEvents] = useState([]);
  const [draft, setDraft] = useState({ text: '', reasoning: '' });
  const [tab, setTab] = useState('activity');
  const [details, setDetails] = useState(() => localStorage.getItem('session-details') !== 'off');
  const wide = useSideBySide();
  const [caps, setCaps] = useState(null);
  const [error, setError] = useState('');
  const [stream, setStream] = useState(0); // bumped to reconnect after a follow-up
  const [symbol, setSymbol] = useState('');
  const last = useRef(0);
  const toast = useToast();

  const refresh = useCallback(() => api.read(id).then((r) => { setRun(r); return r; }).catch((e) => setError(e.message)), [id]);

  useEffect(() => {
    let gone = false;
    let source;
    let retry;
    const open = () => {
      source = new EventSource(api.eventsUrl(id, last.current));
      source.onmessage = (m) => {
        const e = JSON.parse(m.data);
        if (e.type === 'delta') {
          setDraft((d) => ({ ...d, [e.data.channel]: d[e.data.channel] + e.data.text }));
          return;
        }
        if (e.type === 'usage') {
          setRun((r) => r && { ...r, live: e.data });
          return;
        }
        if (e.seq <= last.current) return;
        last.current = e.seq;
        if (['assistant', 'tool_start', 'status', 'notice'].includes(e.type)) setDraft({ text: '', reasoning: '' });
        setEvents((all) => [...all, e]);
        if (e.type === 'status') refresh().then(() => window.dispatchEvent(new Event('work-changed')));
      };
      source.addEventListener('end', () => { source.close(); refresh(); });
      source.onerror = () => {
        source.close();
        if (!gone) retry = setTimeout(open, 2000);
      };
    };
    refresh().then(() => { if (!gone) open(); });
    return () => { gone = true; clearTimeout(retry); source?.close(); };
  }, [id, stream, refresh]);

  useEffect(() => { api.capabilities().then(setCaps).catch(() => {}); }, []);

  const feed = useMemo(() => buildFeed(events), [events]);
  if (!run) return <div className="p-6">{error ? <ErrorNote>{error}</ErrorNote> : <p className="text-sm text-faint">Loading</p>}</div>;

  const active = isActive(run.status);
  const files = run.result?.files || [];
  const usage = run.live && active ? run.live : run;
  const planned = !active && run.options.mode === 'plan';
  const undoable = !active && canUndo(events);
  const send = async (text, mode) => {
    await api.message(id, text, mode);
    if (!active) setStream((s) => s + 1);
    if (!split) setTab('activity');
  };
  const split = wide && details;
  // Beside the conversation there is always something open: the changes once there are any, until then the steps.
  const side = tab !== 'activity' ? tab : files.length || feed.some((r) => r.meta?.diff) ? 'changes' : 'trace';
  const shown = split ? side : tab;
  const toggle = () => { localStorage.setItem('session-details', details ? 'off' : 'on'); setDetails(!details); setTab('activity'); };
  const open = (key) => { if (wide && !details && key !== 'activity') { setDetails(true); localStorage.setItem('session-details', 'on'); } setTab(key); };
  const result = run.result || {};
  const act = (fn, done) => async () => { try { await fn(); if (done) toast(done); refresh(); } catch (e) { toast(e.message, 'error'); } };

  return (
    <main className="flex h-full flex-col">
      <header className="border-b border-line bg-card px-4 pt-3 sm:px-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0 flex-1 basis-64">
            <h1 className="line-clamp-2 font-semibold leading-snug">{run.title}</h1>
            <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-faint">
              <Status run={run} />
              <span>{sourceName(run.source)}</span>
              <span className="font-mono">{run.model}</span>
              {run.finished_at && !active && <span>{duration(run.finished_at - run.created_at)}</span>}
              {usage.input_tokens > 0 && <span title={`${tokens(usage.cached_tokens)} of the input came from the provider's cache`}>{tokens(usage.input_tokens)} in, {tokens(usage.output_tokens)} out</span>}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {active && run.elsewhere ? <span className="self-center text-xs text-faint">Running in a terminal</span> : active ? <Button icon={Square} kind="danger" onClick={act(() => api.cancel(id))}>Stop</Button> : (
              <>
                {planned && run.result?.outcome === 'planned' && <Button kind="primary" icon={Hammer} onClick={act(() => send('Carry out the plan.', 'build'))}>Build this</Button>}
                {files.length > 0 && <Button kind="primary" icon={Footprints} onClick={async () => { try { go(`/explain/${(await insights.start({ type: 'session', id })).id}`); } catch (e) { toast(e.message, 'error'); } }}>Explain it to me</Button>}
                {undoable && <Button icon={Undo2} onClick={act(async () => { const r = await api.undo(id); setStream((s) => s + 1); toast(r.kept.length ? `Undone, except ${r.kept.join(', ')}, which changed since` : `Undone in ${r.restored.length} ${r.restored.length === 1 ? 'file' : 'files'}`); })}>Undo last</Button>}
                {files.length > 0 && <Button icon={Download} title="Only the changes, for git apply" onClick={act(async () => save(`${run.id.slice(0, 8)}.patch`, await api.diff(id)))}>Patch</Button>}
                {files.length > 0 && !run.source.in_place && <a className="inline-flex items-center gap-2 rounded-lg border border-line bg-card px-3 py-2 text-sm hover:bg-sunk" title="The whole project with the changes" href={api.codeUrl(id)} download><FileArchive size={16} aria-hidden />Download</a>}
                {result.pull_request && result.unpushed && <PullRequest id={id} title="Address feedback" update onDone={refresh} />}
                {result.pull_request ? <a className="inline-flex items-center gap-2 rounded-lg border border-line px-3 py-2 text-sm hover:bg-sunk" href={result.pull_request} target="_blank" rel="noreferrer">View pull request <ExternalLink size={14} aria-hidden /></a>
                  : files.length > 0 && run.source.type === 'git' && <PullRequest id={id} title={run.title} onDone={refresh} />}
                <Button kind="quiet" icon={Trash2} aria-label="Delete session" onClick={async () => {
                  if (!window.confirm(run.source.in_place ? 'Delete this session, its trace and its undo history? Your folder stays as it is. This cannot be undone.' : 'Delete this session, its trace and its copy of the code? This cannot be undone.')) return;
                  try { await api.remove(id); window.dispatchEvent(new Event('work-changed')); go('/code'); } catch (e) { toast(e.message, 'error'); }
                }} />
              </>
            )}
            {wide && <Button kind="quiet" icon={PanelRight} aria-label={details ? 'Hide the side panel' : 'Show the side panel'} title={details ? 'Hide the side panel' : 'Show the side panel'} aria-pressed={details} onClick={toggle} />}
          </div>
        </div>
        <div role="tablist" className={cx('-mb-px mt-3 flex gap-5 overflow-x-auto', split && 'ml-[44%] pl-6')}>
          {TABS.filter(([key]) => !split || key !== 'activity').map(([key, label]) => (
            <button key={key} type="button" role="tab" aria-selected={shown === key} onClick={() => open(key)}
              className={cx('whitespace-nowrap border-b-2 pb-2.5 text-sm', shown === key ? 'border-brand font-medium' : 'border-transparent text-soft hover:text-ink')}>
              {label}{key === 'changes' && files.length > 0 && <span className="ml-1.5 text-xs text-faint">{files.length}</span>}
            </button>
          ))}
        </div>
      </header>
      <div className="flex min-h-0 flex-1">
      {(split || shown === 'activity') && (
      <div className={cx('flex min-h-0 flex-col', split ? 'w-[44%] shrink-0 border-r border-line' : 'min-w-0 flex-1')}>
        <div className="min-h-0 flex-1"><Activity feed={feed} draft={draft} run={run} active={active} canAnswer={!run.elsewhere} onApprove={(a, ok, always) => act(() => api.approve(id, a, ok, always))()} onOpenChanges={() => open('changes')} /></div>
        {run.source.type !== 'demo' && !(active && run.elsewhere) && <Composer active={active} planning={planned} bare={caps?.sandbox === 'none'} permission={run.options.permission} onPermission={(permission) => act(() => api.change(id, { permission }))()} onSend={send} />}
      </div>)}
      {shown !== 'activity' && (
      <div className="min-h-0 min-w-0 flex-1">
        {shown === 'changes' && <DiffView id={id} files={files} active={active} feed={feed} version={run.finished_at} />}
        {shown === 'trace' && <TraceView id={id} active={active} />}
        {shown === 'map' && <GraphView id={id} symbol={symbol} setSymbol={setSymbol} />}
      </div>)}
      </div>
    </main>
  );
}

// The event log says which requests changed files and which of those were already taken back.
const canUndo = (events) => events.reduce((n, e) => (e.type === 'checkpoint' ? n + 1 : e.type === 'undo' ? n - 1 : n), 0) > 0;

function Composer({ active, planning, bare, permission, onPermission, onSend }) {
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const send = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError('');
    try { await onSend(text.trim()); setText(''); } catch (e) { setError(e.message); }
    setBusy(false);
  };
  return (
    <div className="border-t border-line bg-card px-4 py-3 sm:px-6">
      <div className="mx-auto max-w-3xl">
        {error && <div className="mb-2"><ErrorNote>{error}</ErrorNote></div>}
        <div className="flex items-end gap-2">
          <textarea rows={1} aria-label="Message" value={text} onChange={(e) => setText(e.target.value)} className="input max-h-40 min-h-[40px] resize-y"
            placeholder={active ? 'Add a detail or change direction' : planning ? 'Say what to change in the plan' : 'Ask for the next change'}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); send(); } }} />
          <Button kind="primary" icon={ArrowUp} busy={busy} disabled={!text.trim()} onClick={send} aria-label="Send" className="h-10" />
        </div>
        <label className="mt-2 flex items-center gap-2 text-xs text-faint">Ask me first
          <select value={bare && (permission || 'auto') === 'auto' ? 'edits' : permission || 'auto'} onChange={(e) => onPermission(e.target.value)} className="rounded border border-line bg-card px-1.5 py-0.5 text-soft">
            {!bare && <option value="auto">never</option>}<option value="edits">before commands</option><option value="ask">before edits and commands</option>
          </select></label>
      </div>
    </div>
  );
}

function PullRequest({ id, title, update, onDone }) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState(title);
  const [busy, setBusy] = useState(false);
  const toast = useToast();
  const make = async (e) => {
    e.preventDefault();
    setBusy(true);
    try { await api.pullRequest(id, name); toast(update ? 'Pushed to the pull request' : 'Pull request opened'); setOpen(false); onDone(); } catch (err) { toast(err.message, 'error'); }
    setBusy(false);
  };
  return (
    <div className="relative">
      <Button icon={GitPullRequest} aria-expanded={open} onClick={() => setOpen(!open)}>{update ? 'Push new changes' : 'Open pull request'}</Button>
      {open && (
        <form onSubmit={make} className="panel absolute right-0 top-full z-20 mt-2 w-80 max-w-[calc(100vw-2rem)] space-y-3 p-4 shadow-lg">
          <label className="block text-sm font-medium">{update ? 'What changed' : 'Title'}<input className="input mt-1.5 font-normal" value={name} onChange={(e) => setName(e.target.value)} maxLength={200} autoFocus /></label>
          <p className="text-xs text-faint">{update ? 'Adds a commit to the branch of your pull request.' : 'Pushes a new branch to the repository with your GitHub token.'}</p>
          <div className="flex justify-end gap-2"><Button kind="quiet" onClick={() => setOpen(false)}>Not now</Button><Button kind="primary" type="submit" busy={busy}>{update ? 'Push' : 'Open'}</Button></div>
        </form>
      )}
    </div>
  );
}

const sourceName = (s) => (s.type === 'git' ? s.url.replace(/^https:\/\/(github\.com\/)?|\.git$/g, '') : s.type === 'local' ? s.path.split('/').slice(-2).join('/') + (s.in_place ? ' (edited directly)' : '') : s.type === 'upload' ? s.name : s.type === 'demo' ? 'Demo project' : 'New project');

function save(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/x-patch' }));
  Object.assign(document.createElement('a'), { href: url, download: name }).click();
  URL.revokeObjectURL(url);
}
