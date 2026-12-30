import React, { useEffect, useMemo, useState } from 'react';
import { Check, ClipboardCopy, Download, Hammer, FileSearch } from 'lucide-react';
import { Button, cx, ErrorNote, useToast } from '../coding/ui';
import api, { canThink } from './api';
import { Code, Level, Place, Severity } from './parts';

const KINDS = { all: 'All', bug: 'Bugs', risk: 'Risks', slop: 'Slop' };

export function save(name, text) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([text], { type: 'text/markdown' }));
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export default function Findings({ id, data, onOpen, onChange, user, whole }) {
  const [wide, setWide] = useState(!data.change);
  const findings = useMemo(() => data.findings.filter((f) => wide || f.new || f.by !== 'rules'), [data, wide]);
  const [kind, setKind] = useState('all');
  const [chosen, setChosen] = useState(() => new Set(findings.filter((f) => f.severity !== 'low').map((f) => f.id)));
  const [most, setMost] = useState(30);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [summary, setSummary] = useState(null);
  const [depth, setDepth] = useState('balanced');
  const [reading, setReading] = useState(null);
  useEffect(() => { if (data.change) api.reading(id).then(setReading).catch(() => {}); }, [id, data.change]);
  const toast = useToast();
  const connected = canThink(user);
  const keyed = Object.keys(user.providers).length > 0; // sessions here need a key of their own
  const counts = useMemo(() => findings.reduce((c, f) => ({ ...c, [f.kind]: (c[f.kind] || 0) + 1, all: c.all + 1 }), { all: 0 }), [findings]);
  const shown = findings.filter((f) => kind === 'all' || f.kind === kind);
  const allIn = shown.length > 0 && shown.every((f) => chosen.has(f.id));
  const flip = (ids, on) => setChosen((s) => { const next = new Set(s); ids.forEach((i) => (on ? next.add(i) : next.delete(i))); return next; });
  const act = async (name, work) => {
    setBusy(name);
    setError('');
    try { await work(); } catch (e) { setError(e.message); }
    setBusy('');
  };
  const list = () => api.fixes(id, findings.filter((f) => chosen.has(f.id)).map((f) => f.id));
  const deeper = () => act('review', async () => {
    const found = await api.review(id, depth);
    setSummary(found);
    setChosen((s) => new Set([...s, ...found.findings.filter((f) => f.by !== 'rules').map((f) => f.id)]));
    onChange(found.findings);
  });

  return (
    <div className="space-y-5">
      <div className="panel p-4">
        <div className="flex flex-wrap items-center gap-2">
          {Object.entries(KINDS).filter(([key]) => counts[key] || key === 'all').map(([key, label]) => (
            <button key={key} type="button" aria-pressed={kind === key} onClick={() => { setKind(key); setMost(30); }} className={cx('rounded-lg px-3 py-1.5 text-sm', kind === key ? 'bg-zinc-700 text-ink' : 'text-soft hover:text-ink')}>{label} <span className="text-faint">{counts[key] || 0}</span></button>))}
          <span className="ml-auto">{connected && <Button icon={FileSearch} busy={busy === 'review'} disabled={!!busy} onClick={deeper}>{busy === 'review' ? 'Reading the code, this takes a minute' : 'Deeper review with my model'}</Button>}</span>
        </div>
        {findings.length > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-2 border-t border-line pt-3">
            <label className="mr-auto flex cursor-pointer items-center gap-2.5 text-sm"><input type="checkbox" checked={allIn} onChange={(e) => flip(shown.map((f) => f.id), e.target.checked)} className="h-4 w-4 accent-orange-600" />{chosen.size} of {findings.length} chosen</label>
            <Button icon={ClipboardCopy} disabled={!chosen.size || !!busy} onClick={() => act('copy', async () => { await navigator.clipboard.writeText(await list()); toast('Copied. Paste it into your coding agent, in your project folder.'); })}>Copy for my agent</Button>
            <Button icon={Download} disabled={!chosen.size || !!busy} onClick={() => act('save', async () => save('FIXES.md', await list()))}>FIXES.md</Button>
            <Button kind="primary" icon={Hammer} busy={busy === 'fix'} disabled={!chosen.size || !!busy || !keyed} title={keyed ? undefined : 'Connect a model key in Settings first. Or copy the list into your own agent.'}
              onClick={() => act('fix', async () => { window.location.hash = `/sessions/${(await api.fix(id, findings.filter((f) => chosen.has(f.id)).map((f) => f.id))).id}`; })}>Fix them here</Button>
          </div>)}
        {connected && reading?.whole > 0 && (
          <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 border-t border-line pt-3 text-sm text-soft">
            <label className="flex items-center gap-2">How much your model reads
              <select value={depth} onChange={(e) => setDepth(e.target.value)} className="rounded-lg border border-line bg-sunk px-2 py-1 text-ink"><option value="lean">Only what changed</option><option value="balanced">What changed, and it may look things up</option><option value="full">Whole files</option></select></label>
            <span>{depth === 'full' ? `About ${reading.whole.toLocaleString()} tokens to start with` : `About ${reading.lean.toLocaleString()} tokens to start with${reading.lean < reading.whole ? `, instead of ${reading.whole.toLocaleString()} for the whole files` : ''}`}{reading.settled > 0 && depth !== 'full' && `. ${reading.settled} proven unchanged, left out`}{reading.more > 0 && depth !== 'full' && `. This change is big: the ${reading.functions} functions that matter most fit, ${reading.more} more are only listed. Smaller changes get a better review`}</span>
          </div>)}
        {error && <div className="mt-3"><ErrorNote>{error}</ErrorNote></div>}
      </div>
      {summary && <div className="panel arrive border-brand/50 p-4 text-sm"><p className="leading-relaxed">{summary.summary}</p><p className="mt-2 text-xs text-faint">{summary.model} read {summary.files.length} {summary.files.length === 1 ? 'file' : 'files'}. Its findings are marked with its name.{summary.reading && ` It used ${summary.reading.used.toLocaleString()} tokens of yours${summary.reading.looked.length ? ` and looked up ${summary.reading.looked.slice(0, 5).join(', ')}` : ''}. The whole files alone would have been about ${summary.reading.whole.toLocaleString()}.`}</p></div>}
      {!findings.length && (
        <div className="panel p-8 text-center"><Check className="mx-auto text-good" aria-hidden /><p className="mt-2 font-medium">The rules found nothing</p>
          <p className="mx-auto mt-1 max-w-md text-sm text-soft">They know common mistakes and habits, not whether the code does the right thing.{connected ? ' A deeper review with your model reads the logic too.' : ''}</p></div>)}
      {data.change && <p className="text-sm text-soft">{wide ? 'Everything found in the project. ' : 'Only what this change brought in. '}<button type="button" className="link" onClick={() => setWide(!wide)}>{wide ? 'Only this change' : `Show the whole project, ${data.findings.length}`}</button></p>}
      {whole && <Whole id={id} data={data} path={whole} />}
      <ul className="space-y-4">
        {shown.slice(0, most).map((f) => (
          <li key={f.id} id={f.id} className={cx('panel p-4', chosen.has(f.id) && 'border-zinc-600')}>
            <div className="flex items-start gap-3">
              <input type="checkbox" aria-label={`Choose ${f.title} in ${f.file}`} checked={chosen.has(f.id)} onChange={(e) => flip([f.id], e.target.checked)} className="mt-1 h-4 w-4 shrink-0 accent-orange-600" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1"><h3 className="font-medium">{f.title}</h3><Severity value={f.severity} /><Level value={f.level} />{f.by !== 'rules' && <span className="text-xs text-faint">found by {f.by}</span>}</div>
                <div className="mt-0.5 flex flex-wrap gap-x-3 text-xs text-faint"><Place file={f.file} line={f.line} onOpen={onOpen} />{f.where && f.where !== f.file && <span>in {f.where}</span>}</div>
                {f.path ? <ol className="mt-3 space-y-1 border-l-2 border-zinc-700 pl-4 text-sm">{f.path.map((s, i) => <li key={i} className="break-words">{i ? 'then it ' : ''}{s.what.replace(/`/g, '')} <Place file={s.file} line={s.line} onOpen={onOpen} className="align-bottom" /></li>)}</ol>
                  : f.note && <p className="mt-2 break-words text-sm">{f.note}</p>}
                <Code text={f.code.lines.join('\n')} path={f.file} start={f.code.start} marks={[f]} className="mt-3" />
                <dl className="mt-3 grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
                  <div><dt className="text-xs text-faint">Why it matters</dt><dd className="mt-0.5 leading-relaxed text-soft">{f.why}</dd></div>
                  <div><dt className="text-xs text-faint">What a careful person would do</dt><dd className="mt-0.5 whitespace-pre-wrap break-words leading-relaxed">{f.instead}</dd></div>
                </dl>
                {f.also.length > 0 && <p className="mt-3 text-xs text-faint">Also at {f.also.slice(0, 8).map((a, i) => { const [file, line] = [a.slice(0, a.lastIndexOf(':')), Number(a.slice(a.lastIndexOf(':') + 1))]; return <span key={a}>{i ? ', ' : ''}<Place file={file} line={line} onOpen={onOpen} className="align-bottom" /></span>; })}{f.also.length > 8 && ` and ${f.also.length - 8} more`}</p>}
              </div>
            </div>
          </li>))}
      </ul>
      {shown.length > most && <div className="text-center"><Button onClick={() => setMost(most + 40)}>Show more, {shown.length - most} left</Button></div>}
      <p className="text-xs text-faint">Slop means code that costs a reader time and gives nothing back. The rules find the habit. They cannot tell who, or what, wrote it.</p>
    </div>
  );
}

/** For a pasted snippet: all of it, with everything underlined at once. */
function Whole({ id, data, path }) {
  const [code, setCode] = useState('');
  React.useEffect(() => { api.file(id, path).then((f) => setCode(f.code || '')).catch(() => {}); }, [id, path]);
  if (!code) return null;
  return <section className="panel p-4"><h2 className="mb-3 text-sm font-medium">{path} <span className="font-normal text-faint">Select an underlined line to jump to its explanation</span></h2><Code text={code} path={path} marks={data.findings} onMark={(m) => document.getElementById(m.id)?.scrollIntoView({ behavior: 'smooth', block: 'center' })} className="max-h-[34rem]" /></section>;
}
