import React, { useState } from 'react';
import { ArrowRight, CheckCircle2, CircleDashed, Lightbulb, Search, XCircle } from 'lucide-react';
import { Button, cx, ErrorNote, Input } from '../coding/ui';
import api from './api';
import { Explain } from './FilePanel';
import { base, Code, Dot, LAYERS, Panel, Place } from './parts';

const STATUS = { bad: ['Going wrong', XCircle, 'text-bad'], missing: ['Missing', CircleDashed, 'text-warn'], idea: ['Could be better', Lightbulb, 'text-soft'], good: ['Going right', CheckCircle2, 'text-good'] };
const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? '' : 's'}`;

export default function Overview({ id, name, data, onOpen, onTab, user, level }) {
  const { map, flows, findings, checks, totals, languages, start_here: start } = data;
  const files = new Map(map.files.map((f) => [f.path, f]));
  const serious = findings.filter((f) => f.severity !== 'low').length;
  const lines = languages.reduce((s, l) => s + l.lines, 0) || 1;
  const facts = [[totals.lines, 'line', 'map'], [totals.read, 'file', 'map'], [map.routes.length, 'web address', 'flows'], [map.tables.length, 'table', 'map'], [serious, 'finding', 'review']].filter(([n, , tab]) => n || tab === 'review');
  return (
    <div className="space-y-6">
      <section className="panel overflow-hidden">
        <div className="p-6">
          <p className="max-w-3xl text-lg leading-relaxed">{name} is <b>{data.kind}</b>.{data.about && <span className="text-soft"> {data.about}</span>}</p>
          <div className="mt-5 flex flex-wrap gap-x-8 gap-y-3">{facts.map(([n, word, tab]) => <button key={word} type="button" onClick={() => onTab(tab)} className="text-left hover:text-brand-ink"><span className="block text-2xl font-semibold tabular-nums">{n.toLocaleString()}</span><span className="text-xs text-soft">{word === 'web address' ? (n === 1 ? word : 'web addresses') : n === 1 ? word : `${word}s`}{word === 'finding' && ' to look at'}</span></button>)}</div>
          {languages.length > 0 && (
            <div className="mt-6"><div className="flex h-2 gap-[2px] overflow-hidden rounded-full" aria-hidden>{languages.slice(0, 5).map((l, i) => <span key={l.name} style={{ width: `${(l.lines / lines) * 100}%`, background: ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181'][i] }} />)}</div>
              <ul className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-soft">{languages.slice(0, 5).map((l, i) => <li key={l.name} className="inline-flex items-center gap-1.5"><span className="h-2 w-2 rounded-sm" style={{ background: ['#3987e5', '#d95926', '#199e70', '#c98500', '#d55181'][i] }} />{l.name} {Math.max(1, Math.round((l.lines / lines) * 100))}%</li>)}</ul></div>)}
        </div>
      </section>

      <Ask id={id} user={user} level={level} onOpen={onOpen} />

      <div className="grid items-start gap-6 xl:grid-cols-2">
        <Panel title="Read these first" note="The best connected files, in an order that explains the rest.">
          <ol className="space-y-3">{start.map((p, i) => { const f = files.get(p); return (
            <li key={p}><button type="button" onClick={() => onOpen(p)} className="group flex w-full gap-3 text-left"><span className="mt-0.5 w-4 shrink-0 text-right text-sm text-faint">{i + 1}</span><span className="min-w-0"><span className="flex items-center gap-2"><Dot layer={f.layer} size={8} /><span className="truncate font-mono text-[13px] group-hover:text-brand-ink">{base(p)}</span><span className="hidden truncate text-xs text-faint sm:inline">{LAYERS[f.layer].title}</span></span><span className="mt-0.5 block text-sm leading-snug text-soft">{f.purpose}</span></span></button></li>); })}</ol>
        </Panel>
        <Panel title="What happens when" note="Real paths through the code, from a click or a request to the data." aside={flows.length > 0 && <button type="button" className="link text-sm" onClick={() => onTab('flows')}>All {flows.length}</button>}>
          {!flows.length && <p className="text-sm text-soft">No clicks, requests or start of a program were found. This looks like code that others import.</p>}
          <ul className="space-y-2.5">{flows.slice(0, 7).map((f, i) => (
            <li key={i}><button type="button" onClick={() => onTab('flows')} className="w-full rounded-lg bg-sunk px-3.5 py-2.5 text-left text-sm hover:bg-zinc-800"><span className="font-medium">{f.title}</span>
              <span className="mt-1 flex flex-wrap items-center gap-x-1.5 text-xs text-faint">{f.steps.filter((s) => ['click', 'request', 'route', 'table', 'start'].includes(s.kind) || f.steps.length < 4).slice(0, 5).map((s, k) => <React.Fragment key={k}>{k > 0 && <ArrowRight size={11} aria-hidden />}<span className="max-w-[14rem] truncate">{s.kind === 'click' ? 'click' : s.name}</span></React.Fragment>)}</span></button></li>))}</ul>
        </Panel>
      </div>

      <Panel title="How it stands" aside={<button type="button" className="link text-sm" onClick={() => onTab('documents')}>Full audit</button>}>
        <div className="grid gap-x-8 gap-y-6 md:grid-cols-2">
          {Object.entries(STATUS).map(([key, [title, Icon, color]]) => {
            const found = checks.filter((c) => c.status === key);
            return found.length > 0 && (
              <div key={key}><h3 className="mb-3 flex items-center gap-2 text-sm font-medium"><Icon size={16} className={color} aria-hidden />{title} <span className="font-normal text-faint">{found.length}</span></h3>
                <ul className="space-y-3 text-sm">{found.map((c) => <li key={c.title}><p>{c.title}</p>{c.detail && <p className="mt-0.5 leading-relaxed text-soft">{c.detail}</p>}{c.file && <Place file={c.file} line={c.line || undefined} onOpen={onOpen} />}</li>)}</ul></div>);
          })}
        </div>
        <p className="mt-6 border-t border-line pt-4 text-xs text-faint">Worked out from the code alone. Nothing was started. {totals.files > totals.read && `${plural(totals.files - totals.read, 'file')} could not be read as text or ${totals.files - totals.read === 1 ? 'was' : 'were'} left out.`}</p>
      </Panel>
    </div>
  );
}

/** One question, one answer. With a model it is written out; without one it is the code that matters. */
function Ask({ id, user, level, onOpen }) {
  const [text, setText] = useState('');
  const [asked, setAsked] = useState('');
  const [found, setFound] = useState(null);
  const [error, setError] = useState('');
  const connected = Object.keys(user.providers).length > 0;
  const ask = async (question) => {
    if (!question.trim()) return;
    setAsked(question.trim());
    setFound(null);
    setError('');
    try { setFound(await api.context(id, question.trim())); } catch (e) { setError(e.message); }
  };
  const parts = found ? [...found.matchAll(/--- (.+?):(\d+)-(\d+) ---\n([\s\S]*?)(?=\n\n--- |$)/g)] : [];
  return (
    <section className="panel p-5" aria-label="Ask about the code">
      <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); ask(text); }}>
        <Input aria-label="Ask about the code" placeholder="Ask about this code: how is a user signed in, where are orders saved" value={text} onChange={(e) => setText(e.target.value)} />
        <Button type="submit" icon={Search} disabled={!text.trim()}>Ask</Button>
      </form>
      {error && <div className="mt-3"><ErrorNote>{error}</ErrorNote></div>}
      {found !== null && (
        <div key={asked} className="arrive mt-5 space-y-4">
          {connected && <Explain id={id} question={asked} user={user} level={level} auto />}
          {!parts.length && <p className="text-sm text-soft">{found}</p>}
          {parts.length > 0 && <p className="text-sm text-soft">The code that fits best:</p>}
          {parts.slice(0, 4).map(([, file, from, , body]) => {
            const [code, notes] = [body.replace(/\n\[(Called by|Calls): [\s\S]*$/, ''), body.match(/\n\[(?:Called by|Calls): [\s\S]*$/)?.[0]];
            return <div key={file + from}><Place file={file} line={Number(from)} onOpen={onOpen} /><Code text={code} path={file} start={Number(from)} className="mt-1.5 max-h-64" />{notes && <p className="mt-1.5 break-words text-xs text-faint">{notes.replace(/[[\]]/g, '').trim().replace(/\n/g, '. ')}</p>}</div>;
          })}
        </div>)}
    </section>
  );
}
