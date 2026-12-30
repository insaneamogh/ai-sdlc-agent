import React, { useState } from 'react';
import { GitCommit, Search } from 'lucide-react';
import { Button, cx, ErrorNote, Input } from '../coding/ui';
import api, { canThink } from './api';
import { Explain } from './FilePanel';
import Flows from './Flows';
import { base, Code, Dot, Panel, Place } from './parts';
import { Telling } from './Walk';
import Words from './Words';

/** A whole project: what it is, how something travels through it, where to start reading, and what was changed lately. */
export default function Overview({ id, data, record, onOpen, onMap, user, level, onStory }) {
  const { map, flows, story, languages, totals, start_here: start } = data;
  const files = new Map(map.files.map((f) => [f.path, f]));
  const recent = data.standards.history?.recent || [];
  const reading = story ? story.steps : start.slice(0, 6).map((file) => ({ file, what: files.get(file).purpose }));
  return (
    <div className="space-y-12">
      <section className="max-w-3xl">
        <p className="text-sm text-faint">{totals.lines.toLocaleString()} lines{languages.length > 0 && `, mostly ${languages.slice(0, 2).map((l) => l.name).join(' and ')}`}</p>
        <h2 className="mt-2 text-2xl font-semibold leading-snug"><Words>{story?.headline || `This is ${data.kind}.`}</Words></h2>
        {!story && data.about && <p className="mt-4 text-[17px] leading-relaxed text-zinc-300">{data.about}</p>}
        <Telling {...{ record, story, user, id, level, onStory }} />
        <Ask id={id} user={user} level={level} onOpen={onOpen} />
      </section>

      {flows.length > 0 && <section><h2 className="mb-4 text-xl font-semibold">Follow what happens</h2><Flows id={id} data={data} onOpen={onOpen} onMap={onMap} /></section>}

      <div className={cx('grid grid-cols-1 gap-6', recent.length > 0 && 'xl:grid-cols-2')}>
        <Panel title="Read these first">
          <ol className="space-y-3.5">{reading.map((r, i) => { const f = files.get(r.file); return (
            <li key={r.file}><button type="button" onClick={() => onOpen(r.file)} className="group flex w-full gap-3 text-left"><span className="mt-0.5 w-4 shrink-0 text-right text-sm text-faint">{i + 1}</span><span className="min-w-0"><span className="flex items-center gap-2">{f && <Dot layer={f.layer} size={8} />}<span className="truncate font-mono text-[13px] group-hover:text-brand-ink">{base(r.file)}</span></span><span className="mt-0.5 block text-sm leading-relaxed text-soft"><Words>{r.what}</Words></span></span></button></li>); })}</ol>
        </Panel>
        {recent.length > 0 && <Recent record={record} commits={recent} level={level} />}
      </div>
      {story?.watch.length > 0 && <Panel title="What surprises newcomers"><ul className="space-y-3 text-sm leading-relaxed text-soft">{story.watch.map((w) => <li key={w}><Words>{w}</Words></li>)}</ul></Panel>}
    </div>
  );
}

function Recent({ record, commits, level }) {
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const { source } = record;
  const explain = async (c) => {
    setBusy(c.id);
    setError('');
    const slug = source.type === 'git' && source.url.replace(/^(https:\/\/)?(www\.)?/, '').replace(/^git@([^:]+):/, '$1/').replace(/\.git$/, '').replace(/\/(tree|blob)\/.*$/, '');
    const home = slug && (/^(github|gitlab|bitbucket)\./.test(slug) ? `https://${slug}` : `https://github.com/${slug}`);
    try { window.location.hash = `/explain/${(await api.start(slug ? { type: 'change', url: `${home}/commit/${c.id}`, name: c.subject.slice(0, 200) } : { type: 'edits', path: source.path, ref: c.id }, level)).id}`; } catch (e) { setError(e.message); setBusy(''); }
  };
  return (
    <Panel title="What changed lately" note="Pick a change to have it explained.">
      <ErrorNote>{error}</ErrorNote>
      <ul className="-mx-2 max-h-[26rem] overflow-y-auto">{commits.map((c) => (
        <li key={c.id}><button type="button" disabled={!!busy} onClick={() => explain(c)} className="flex w-full items-start gap-3 rounded-lg px-2 py-2 text-left text-sm hover:bg-sunk disabled:opacity-60"><GitCommit size={15} className="mt-0.5 shrink-0 text-faint" aria-hidden /><span className="min-w-0 flex-1"><span className="block break-words">{c.subject}</span><span className="text-xs text-faint">{busy === c.id ? 'Opening' : c.date}{c.with && <span className="text-brand-ink">, with {c.with}</span>}</span></span></button></li>))}</ul>
    </Panel>
  );
}

/** One question, one answer. With a model it is written out; without one it is the code that matters. */
export function Ask({ id, user, level, onOpen }) {
  const [text, setText] = useState('');
  const [asked, setAsked] = useState('');
  const [found, setFound] = useState(null);
  const [error, setError] = useState('');
  const connected = canThink(user);
  const ask = async (question) => {
    if (!question.trim()) return;
    setAsked(question.trim());
    setFound(null);
    setError('');
    try { setFound(await api.context(id, question.trim())); } catch (e) { setError(e.message); }
  };
  const parts = found ? [...found.matchAll(/--- (.+?):(\d+)-(\d+) ---\n([\s\S]*?)(?=\n\n--- |$)/g)] : [];
  return (
    <div className="mt-6">
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); ask(text); }}>
        <Input aria-label="Ask about this code" placeholder="Ask about this code, for example: how is a user signed in" value={text} onChange={(e) => setText(e.target.value)} />
        <Button type="submit" icon={Search} disabled={!text.trim()}>Ask</Button>
      </form>
      {error && <div className="mt-3"><ErrorNote>{error}</ErrorNote></div>}
      {found !== null && (
        <div key={asked} className="arrive mt-5 space-y-4">
          {connected && <Explain id={id} question={asked} user={user} level={level} auto />}
          {!parts.length && <p className="text-sm text-soft">{found}</p>}
          {parts.length > 0 && <p className="text-sm text-soft">The code that fits best:</p>}
          {parts.slice(0, 3).map(([, file, from, , body]) => {
            const [code, notes] = [body.replace(/\n\[(Called by|Calls): [\s\S]*$/, ''), body.match(/\n\[(?:Called by|Calls): [\s\S]*$/)?.[0]];
            return <div key={file + from}><Place file={file} line={Number(from)} onOpen={onOpen} /><Code text={code} path={file} start={Number(from)} className="mt-1.5 max-h-64" />{notes && <p className="mt-1.5 break-words text-xs text-faint">{notes.replace(/[[\]]/g, '').trim().replace(/\n/g, '. ')}</p>}</div>;
          })}
        </div>)}
    </div>
  );
}
