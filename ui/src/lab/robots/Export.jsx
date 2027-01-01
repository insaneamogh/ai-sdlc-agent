import React, { useState } from 'react';
import { AlertTriangle, Download } from 'lucide-react';
import { Button, CopyButton } from '../../coding/ui';
import { Code } from '../../understand/parts';
import { ADAPTERS, lacking, mainFile } from './adapters';

export function save(name, text) {
  const url = URL.createObjectURL(new Blob([text], { type: 'text/plain' }));
  const a = Object.assign(document.createElement('a'), { href: url, download: name });
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** The same program on real hardware. */
export default function Export({ id, code }) {
  const [open, setOpen] = useState('main.py');
  const to = ADAPTERS[id];
  if (!to) return <p className="text-sm leading-relaxed text-soft">{id === 'dog' ? 'A Go1 is driven through the maker\'s own software (unitree_legged_sdk), which takes the same walking speeds as walk(). It weighs 12 kg and is strong, so there is no ready-made file here: start with the maker\'s safety guide.' : 'To build this one, use the rover file as a start and send torque() as motor current. It must run on the controller itself at 250 Hz: a computer over USB is too slow and too irregular.'}</p>;
  const warnings = lacking(id, code);
  const missing = warnings.filter((w) => /^\w+\(\)$/.test(w));
  const checks = warnings.filter((w) => !missing.includes(w));
  const files = { 'main.py': mainFile(code), 'robot.py': to.code };
  return (
    <div className="space-y-4 text-sm">
      <p className="leading-relaxed text-soft">robot.py gives the real robot the same commands. Use it with main.py on {to.on}. Check the limits and test each move first.</p>
      {missing.length > 0 && <p className="flex items-start gap-2 text-warn"><AlertTriangle size={15} className="mt-0.5 shrink-0" aria-hidden />The real robot does not have {new Intl.ListFormat('en').format(missing)} yet.</p>}
      {checks.length > 0 && <div className="text-warn">Check these before export
        <ul className="list-disc pl-5">{checks.map((w) => <li key={w}>{w}</li>)}</ul>
      </div>}
      <div className="flex flex-wrap items-center gap-2">
        {Object.keys(files).map((f) => <Button key={f} aria-pressed={open === f} className={open === f ? '!bg-zinc-800' : ''} onClick={() => setOpen(f)}>{f}</Button>)}
        <span className="ml-auto flex"><CopyButton text={files[open]} /><Button kind="quiet" icon={Download} onClick={() => save(open, files[open])}>Download</Button></span>
      </div>
      <Code text={files[open]} path={open} className="max-h-72" />
      <ol className="list-decimal space-y-1 pl-5 leading-relaxed text-soft">{to.steps.map((s) => <li key={s}>{s}</li>)}</ol>
      <p className="text-soft"><span className="text-ink">You need: </span>{to.parts}.</p>
      <p className="text-xs text-faint">Written from the makers' documentation and checked with a stand-in for the hardware, not on a real {id}. Test slowly, with the wheels or the arm free, and within reach of the switch.</p>
    </div>);
}
