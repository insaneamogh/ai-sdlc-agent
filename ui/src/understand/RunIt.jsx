import React from 'react';
import { KeyRound } from 'lucide-react';
import { CopyButton } from '../coding/ui';
import Copies from './Copies';
import { Panel, Place } from './parts';

const STAGES = { install: 'Get it ready', build: 'Build', start: 'Start', test: 'Test', check: 'Check the style' };

export default function RunIt({ data, onOpen, onTab }) {
  const { run } = data;
  const line = (c) => (c.folder ? `cd ${c.folder} && ${c.command}` : c.command);
  const copies = run.kubernetes.find((k) => k.copies)?.copies;
  return (
    <div className="grid grid-cols-1 items-start gap-6 xl:grid-cols-2">
      <Panel title="How others reach it" className="xl:col-span-2">
        {!run.transports.length && <p className="text-sm text-soft">It does not listen for anything. Other code imports it, or a person opens it.</p>}
        <ul className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
          {run.transports.map((t) => <li key={t.name} className="rounded-lg bg-sunk p-3.5 text-sm"><p className="font-medium">{t.name}</p><p className="mt-1 leading-relaxed text-soft">{t.what}</p><Place file={t.file} line={t.line} onOpen={onOpen} className="mt-1.5" /></li>)}
          {run.ports.map((p) => <li key={p.port} className="rounded-lg bg-sunk p-3.5 text-sm"><p className="font-medium">Port {p.port}</p><p className="mt-1 text-soft">{p.what}</p><Place file={p.file} line={p.line} onOpen={onOpen} className="mt-1.5" /></li>)}
        </ul>
      </Panel>

      <Panel title="What to type" note="Taken from the project's own files." aside={<button type="button" className="link text-sm" onClick={() => onTab('documents')}>Full steps for a server</button>}>
        {!run.commands.length && <p className="text-sm text-soft">No start, build or test command was found.</p>}
        <div className="space-y-5">
          {Object.entries(STAGES).map(([key, title]) => {
            const found = run.commands.filter((c) => c.what === key);
            return found.length > 0 && (
              <div key={key}><h3 className="mb-2 text-sm font-medium">{title}</h3>
                <ul className="space-y-1.5">{found.slice(0, 6).map((c) => (
                  <li key={line(c)} className="flex items-center gap-2 rounded-lg bg-sunk py-1 pl-3 pr-1">
                    <span className="min-w-0 flex-1 py-1"><code className="block break-words font-mono text-xs">{line(c)}</code>{c.note && <span className="block truncate text-xs text-faint" title={c.note}>{c.note}</span>}</span><CopyButton text={line(c)} label="" /></li>))}</ul></div>);
          })}
        </div>
      </Panel>

      <div className="space-y-6">
        <Panel title="Several copies at once" note="On Kubernetes, or any host that scales, visitors are shared between copies of the app.">
          {run.state.length > 0 ? (
            <div className="mb-5 rounded-lg border border-warn/40 bg-warn/5 p-3.5 text-sm">
              <p className="font-medium">This project is tied to one copy for now</p>
              <ul className="mt-2 space-y-2">{run.state.map((s) => <li key={s.title}><span>{s.title}. </span><span className="text-soft">{s.advice} </span><Place file={s.file} line={s.line} onOpen={onOpen} className="align-bottom" /></li>)}</ul>
            </div>) : <p className="mb-5 text-sm text-soft">Nothing was found that ties this project to a single copy.</p>}
          <Copies copies={copies || 3} shared={!run.state.length} name="Copy" />
        </Panel>
      </div>

      {run.settings.length > 0 && (
        <Panel title="Settings it reads" note="Environment variables. Those with a key hold secrets.">
          <ul className="max-h-96 divide-y divide-line overflow-y-auto text-sm">
            {run.settings.map((v) => (
              <li key={v.name} className="flex flex-wrap items-baseline justify-between gap-x-4 py-2"><span className="inline-flex items-center gap-1.5 break-all font-mono text-[13px]">{v.secret && <KeyRound size={13} className="shrink-0 text-warn" aria-label="secret" />}{v.name}</span>
                <span className="flex min-w-0 max-w-full items-baseline gap-3 text-xs text-faint"><span className="truncate">{v.secret ? 'set it yourself' : v.default ? `${v.default} by default` : 'no default'}{!v.documented && ', not written down'}</span><Place file={v.file.split('/').pop()} line={v.line} onOpen={() => onOpen(v.file, v.line)} /></span></li>))}
          </ul>
        </Panel>)}

      {(run.images.length > 0 || run.services.length > 0 || run.kubernetes.length > 0 || run.ci.length > 0) && (
        <Panel title="Containers and automation">
          <div className="space-y-5 text-sm">
            {run.images.length > 0 && <Rows title="Images">{run.images.slice(0, 8).map((i) => <Row key={i.file} file={i.file} onOpen={onOpen}>Built on {i.base}. Runs as {i.user}.{i.health ? ' Has a health check.' : ''}</Row>)}</Rows>}
            {run.services.length > 0 && <Rows title="Started together by Compose">{run.services.slice(0, 12).map((s, i) => <Row key={i} name={s.name} file={s.file} line={s.line} onOpen={onOpen}>{[s.image && `from ${s.image}`, s.ports.length && `port ${s.ports.join(', ')}`, s.needs.length && `after ${s.needs.join(', ')}`, s.keeps && 'keeps its data'].filter(Boolean).join(', ')}</Row>)}</Rows>}
            {run.kubernetes.length > 0 && <Rows title="Kubernetes">{run.kubernetes.slice(0, 12).map((k, i) => <Row key={i} name={`${k.kind} ${k.name}`} file={k.file} line={k.line} onOpen={onOpen}>{{ Deployment: `Keeps ${k.copies || 1} ${k.copies > 1 ? 'copies' : 'copy'} running`, Service: 'One address in front of all copies', Ingress: 'The door from the internet', Secret: 'Holds keys', ConfigMap: 'Holds settings' }[k.kind] || ''}</Row>)}</Rows>}
            {run.ci.length > 0 && <Rows title="Runs on every push">{run.ci.slice(0, 8).map((j, i) => <Row key={i} name={j.name} file={j.file} onOpen={onOpen}>{j.runs.slice(0, 3).join(', ')}</Row>)}</Rows>}
          </div>
        </Panel>)}

      {run.costs.length > 0 && <Panel title="What the bill depends on" note="No prices here: they change, and depend on where you run it."><ul className="space-y-3 text-sm">{run.costs.map((c) => <li key={c.title}><p className="font-medium">{c.title}</p><p className="leading-relaxed text-soft">{c.why}</p></li>)}</ul></Panel>}
    </div>
  );
}

const Rows = ({ title, children }) => <div><h3 className="mb-2 font-medium">{title}</h3><ul className="space-y-2">{children}</ul></div>;
const Row = ({ name, file, line, onOpen, children }) => <li>{name && <span className="font-mono text-[13px]">{name} </span>}<span className="break-words text-soft">{children}</span><Place file={file} line={line} onOpen={onOpen} className="block" /></li>;
