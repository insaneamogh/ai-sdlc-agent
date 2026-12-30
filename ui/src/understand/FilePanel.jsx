import React, { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowDownLeft, ArrowUpRight, Box, Cpu, FileCode2, ListTree, Package, Radar, Sparkles, X } from 'lucide-react';
import { Button, cx, ErrorNote } from '../coding/ui';
import api, { canThink } from './api';
import Trace from './Trace';
import { base, Code, Dot, folderOf, LAYERS, Markdown, Place, Severity } from './parts';

const FROM = { here: [FileCode2, 'this project'], language: [Cpu, 'the language'], package: [Package, 'an outside package'] };

/** Everything about one file: what it is for, where its imports come from, who needs it, its code, and what breaks. */
export default function FilePanel({ id, path, line, meta, findings, impact, onImpact, onOpen, onClose, onTrail, user, level }) {
  const [target, setTarget] = useState('');
  const [file, setFile] = useState(null);
  const [error, setError] = useState('');
  const [tab, setTab] = useState(line ? 'code' : 'about');
  const [focus, setFocus] = useState(line);
  const box = useRef(null);
  const marks = useMemo(() => findings.filter((f) => f.file === path), [findings, path]);
  useEffect(() => { api.file(id, path).then(setFile).catch((e) => setError(e.message)); }, [id, path]);
  useEffect(() => { if (line) { setFocus(line); setTab('code'); } }, [line]);
  useEffect(() => { if (tab === 'code' && focus) box.current?.querySelector(`[data-line="${focus}"]`)?.scrollIntoView({ block: 'center' }); }, [tab, focus, file]);
  useEffect(() => { if (impact) setTab('impact'); }, [impact]);
  const go = (n) => { setFocus(n); setTab('code'); };
  const follow = (name) => { setTarget(`${path}::${name}`); setTab('trace'); };
  const change = (what) => { setTab('impact'); onImpact(what); };

  return (
    <aside aria-label={path} className="arrive flex max-h-[62dvh] min-h-0 w-full shrink-0 flex-col border-t border-line bg-card lg:max-h-none lg:w-[26rem] lg:border-l lg:border-t-0 2xl:w-[32rem]">
      <div className="flex items-start gap-3 px-5 pt-4">
        <div className="min-w-0 flex-1">
          {meta && <p className="flex items-center gap-2 text-xs text-soft"><Dot layer={meta.layer} />{LAYERS[meta.layer].title}</p>}
          <h2 className="mt-1 break-all font-mono text-[15px] font-semibold">{base(path)}</h2>
          <p className="truncate text-xs text-faint" title={path}>{folderOf(path) || 'in the root folder'}{meta && `, ${meta.language}, ${meta.lines} lines`}</p>
        </div>
        <button type="button" aria-label="Close" onClick={onClose} className="rounded-lg p-1.5 text-soft hover:bg-sunk hover:text-ink"><X size={17} /></button>
      </div>
      <div role="tablist" className="mt-3 flex gap-1 border-b border-line px-4 text-sm">
        {[['about', 'About'], ['code', marks.length ? `Code, ${marks.length} marked` : 'Code'], ['impact', 'What breaks?'], ...(target ? [['trace', 'Trace']] : [])].map(([key, label]) => (
          <button key={key} type="button" role="tab" aria-selected={tab === key} onClick={() => (key === 'impact' && !impact ? change(path) : setTab(key))}
            className={cx('-mb-px border-b-2 px-2 py-2', tab === key ? 'border-brand-ink text-ink' : 'border-transparent text-soft hover:text-ink')}>{label}</button>))}
      </div>
      <div ref={box} className="min-h-0 flex-1 overflow-y-auto p-5">
        <ErrorNote>{error}</ErrorNote>
        {!file && !error && <p className="text-sm text-faint">Loading</p>}
        {file && tab === 'about' && <About {...{ id, path, meta, file, marks, go, onOpen, change, follow, user, level }} />}
        {file && tab === 'code' && (file.code === null ? <p className="text-sm text-faint">This file is too large to show, or it may hold keys.</p> : <Code text={file.code} path={path} marks={marks} focus={focus} className="-mx-2" />)}
        {tab === 'trace' && target && <Trace key={target} id={id} target={target} onOpen={onOpen} onTrail={onTrail} narrow />}
        {tab === 'impact' && <Impact impact={impact} onOpen={onOpen} onPick={change} />}
      </div>
    </aside>
  );
}

function About({ id, path, meta, file, marks, go, onOpen, change, follow, user, level }) {
  const [all, setAll] = useState(false);
  const symbols = all ? file.symbols : file.symbols.slice(0, 12);
  return (
    <div className="space-y-6 text-sm">
      {meta && <div><p className="leading-relaxed">{meta.purpose}</p><p className="mt-1 text-xs text-faint">{meta.stated ? 'In the words of its author.' : 'Worked out from its name and content.'}</p></div>}
      <Explain id={id} target={path} user={user} level={level} />
      {marks.length > 0 && (
        <Part title="Worth a look" count={marks.length}>
          {marks.slice(0, 6).map((f) => <li key={f.id}><button type="button" onClick={() => go(f.line)} className="flex w-full items-baseline gap-2 text-left hover:text-brand-ink"><Severity value={f.severity} /><span className="min-w-0 flex-1">{f.title}</span><span className="font-mono text-xs text-faint">{f.line}</span></button></li>)}
        </Part>)}
      {file.imports.length > 0 && (
        <Part title="Where its imports come from" count={file.imports.length}>
          {file.imports.map((i) => {
            const [Icon, from] = FROM[i.from] || FROM.package;
            return (
              <li key={`${i.module}${i.line}`} className="flex gap-2.5">
                <Icon size={15} className="mt-0.5 shrink-0 text-faint" aria-hidden />
                <span className="min-w-0">
                  <button type="button" onClick={() => go(i.line)} className="break-all font-mono text-[13px] hover:text-brand-ink">{i.module}</button>
                  {i.names.length > 0 && <span className="break-words text-xs text-faint"> {i.names.slice(0, 5).join(', ')}</span>}
                  <span className="block text-xs text-soft">{i.from === 'here' ? <>From this project{i.files.map((f) => <span key={f}>, <Place file={f} onOpen={onOpen} className="align-bottom" /></span>)}</> : i.what || `From ${from}`}</span>
                </span>
              </li>);
          })}
        </Part>)}
      {file.used_by.length > 0 && (
        <Part title="Who needs it" count={file.used_by.length}>
          {file.used_by.map((u) => <li key={u.file} className="flex gap-2.5"><ArrowDownLeft size={15} className="mt-0.5 shrink-0 text-faint" aria-hidden /><span className="min-w-0"><Place file={u.file} onOpen={onOpen} />{u.names.length > 0 && <span className="block break-words text-xs text-faint">uses {u.names.join(', ')}</span>}</span></li>)}
        </Part>)}
      {file.symbols.length > 0 && (
        <Part title="What is inside" count={file.symbols.length}>
          {symbols.map((s) => (
            <li key={s.id} className="group flex gap-2.5" style={{ paddingLeft: s.depth * 14 }}>
              <Box size={14} className="mt-0.5 shrink-0 text-faint" aria-hidden />
              <span className="min-w-0 flex-1">
                <button type="button" onClick={() => go(s.line)} title={s.signature} className="break-all text-left font-mono text-[13px] hover:text-brand-ink">{s.name.split('.').pop()}</button>
                <span className="ml-1.5 text-xs text-faint">{s.kind}{s.users ? `, used in ${s.users} ${s.users === 1 ? 'place' : 'places'}` : ''}</span>
                {s.about && <span className="block text-xs leading-relaxed text-soft">{s.about}</span>}
              </span>
              {['function', 'method'].includes(s.kind) && <button type="button" title={`Follow ${s.name} step by step`} aria-label={`Follow ${s.name} step by step`} onClick={() => follow(s.name)} className="self-start rounded p-1 text-faint hover:bg-sunk hover:text-brand-ink"><ListTree size={14} /></button>}
              <button type="button" title={`What breaks if ${s.name} changes?`} aria-label={`What breaks if ${s.name} changes?`} onClick={() => change(`${path}::${s.name}`)} className="self-start rounded p-1 text-faint hover:bg-sunk hover:text-brand-ink"><Radar size={14} /></button>
            </li>))}
          {file.symbols.length > 12 && !all && <li><button type="button" className="link text-xs" onClick={() => setAll(true)}>Show all {file.symbols.length}</button></li>}
        </Part>)}
    </div>
  );
}

const Part = ({ title, count, children }) => <section><h3 className="mb-2.5 font-medium">{title} <span className="font-normal text-faint">{count}</span></h3><ul className="space-y-2.5">{children}</ul></section>;

/** Lets the connected model explain something, at the reader's level. */
export function Explain({ id, target, question, user, level, auto }) {
  const [state, setState] = useState({});
  const connected = canThink(user);
  const ask = async () => {
    setState({ busy: true });
    try { setState({ found: await api.explain(id, { target, question, level }) }); } catch (e) { setState({ error: e.message }); }
  };
  useEffect(() => { if (auto && connected) ask(); }, []);
  if (state.found) return <div className="arrive rounded-lg border border-line bg-page p-4"><Markdown>{state.found.text}</Markdown><p className="mt-3 text-xs text-faint">Written by {state.found.model} from this code. It can be wrong.</p></div>;
  return (
    <div>
      {connected ? <Button icon={Sparkles} busy={state.busy} onClick={ask}>{state.busy ? 'Reading the code' : level === 'new' ? 'Explain it to me simply' : 'Explain it in depth'}</Button>
        : <p className="text-xs text-faint"><a className="link" href="#/settings">Connect a model</a> for a longer explanation. Everything else here works without one.</p>}
      {state.error && <div className="mt-2"><ErrorNote>{state.error}</ErrorNote></div>}
    </div>
  );
}

const RISK = { none: ['Nothing here depends on it', 'text-good'], low: ['Small: few places depend on it', 'text-good'], medium: ['Medium: check each place below', 'text-warn'], high: ['Large: many places depend on it', 'text-bad'] };

function Impact({ impact, onOpen, onPick }) {
  if (!impact) return <p className="text-sm text-faint">Following the connections</p>;
  const [text, color] = RISK[impact.risk];
  const groups = [1, 2, 3, 4].map((d) => [d, impact.users.filter((u) => u.distance === d && !u.test)]).filter(([, u]) => u.length);
  return (
    <div className="space-y-6 text-sm">
      <div>
        <p className="text-soft">If <b className="break-all font-mono text-[13px] text-ink">{impact.target.name}</b> changes:</p>
        <p className={cx('mt-1 font-medium', color)}>{text}</p>
        {impact.same_name > 1 && <p className="mt-1 text-xs text-faint">{impact.same_name} things have this name. All are counted.</p>}
      </div>
      {groups.map(([d, users]) => (
        <Part key={d} title={d === 1 ? 'Uses it directly' : `${d} steps away`} count={users.length}>
          {users.slice(0, 25).map((u) => (
            <li key={u.id} className="flex gap-2.5"><ArrowUpRight size={15} className="mt-0.5 shrink-0 text-faint" aria-hidden />
              <span className="min-w-0"><button type="button" onClick={() => onPick(`${u.file}::${u.name}`)} disabled={u.kind === 'file'} className="break-all text-left font-mono text-[13px] enabled:hover:text-brand-ink">{u.name}</button>
                <span className="block text-xs text-faint">{u.how} {u.through}{u.sure ? '' : ', likely'} in <Place file={u.file} line={u.at} onOpen={onOpen} className="align-bottom" /></span></span></li>))}
          {users.length > 25 && <li className="text-xs text-faint">and {users.length - 25} more</li>}
        </Part>))}
      <Part title="Tests that reach it" count={impact.tests.length}>
        {impact.tests.length ? impact.tests.slice(0, 20).map((t) => <li key={t}><Place file={t} onOpen={onOpen} /></li>) : <li className="text-soft">None. Write one before you change this.</li>}
      </Part>
      {impact.maybe_count > 0 && (
        <Part title="Could not be told" count={impact.maybe_count}>
          <li className="text-xs text-soft">Calls to something of the same name, where the code does not show which one is meant.</li>
          {impact.maybe.map((m) => <li key={`${m.file}${m.line}`}><Place file={m.file} line={m.line} onOpen={onOpen} /></li>)}
        </Part>)}
    </div>
  );
}
