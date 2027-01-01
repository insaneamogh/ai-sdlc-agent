import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AlertTriangle, CheckCircle2, FolderUp, Info } from 'lucide-react';
import { unzipSync } from 'fflate';
import { Button, ErrorNote, Toggle } from '../../coding/ui';
import { Panel } from '../../understand/parts';
import { Reading, Slider, useLevel } from '../common';
import { kept } from '../progress';
import Stage from '../Stage';
import { loadEngine } from './engine';
import { inspect, Own, prepare } from './own';
import { draw } from './view';

const LIMIT = 60 * 1024 * 1024;
const bytes = (text) => Uint8Array.from(atob(text), (c) => c.charCodeAt(0));

/** Files from a picker, a dropped folder or a zip, as { path: Uint8Array }. They stay in this browser. */
async function open(list) {
  const out = {};
  let sum = 0;
  const add = (name, data) => { sum += data.length; if (sum > LIMIT) throw new Error('This is more than 60 MB. Choose only the robot file and its meshes.'); out[name] = data; };
  for (const f of list) {
    if (f.size > LIMIT) throw new Error('This is more than 60 MB. Choose only the robot file and its meshes.');
    const data = new Uint8Array(await f.arrayBuffer());
    if (/\.zip$/i.test(f.name)) Object.entries(unzipSync(data, { filter: (z) => /\.(urdf|xml|mjcf|stl|obj|msh)$/i.test(z.name) && z.originalSize < LIMIT })).forEach(([n, d]) => add(n, d));
    else if (/\.(urdf|xml|mjcf|stl|obj|msh)$/i.test(f.name)) add(f.webkitRelativePath || f.name, data);
  }
  return out;
}
const robotFiles = (all) => Object.keys(all).filter((n) => /\.(urdf|xml|mjcf)$/i.test(n) && /<(robot|mujoco)[\s>]/.test(new TextDecoder().decode(all[n].slice(0, 6000))));

export default function OwnRobot({ query }) {
  const [ready, setReady] = useState(false);
  const level = useLevel();
  const [source, setSource] = useState(null); // { file, xml, meshes }
  const [all, setAll] = useState(null);
  const [own, setOwn] = useState(null);
  const [missing, setMissing] = useState([]);
  const [error, setError] = useState('');
  const [show, setShow] = useState({ inside: false, forces: false });
  const [, again] = useState(0);
  const live = useRef(show);
  live.current = show;

  useEffect(() => {
    if (query.mine) { const mine = JSON.parse(kept('lab.own') || 'null'); if (mine) setSource({ ...mine, meshes: {} }); return; }
    if (!query.from) return;
    fetch(`/api/v1/insights/${encodeURIComponent(query.from)}/robot?file=${encodeURIComponent(query.file || '')}`).then(async (r) => { const d = await r.json().catch(() => ({})); if (!r.ok) throw new Error(typeof d.detail === 'string' ? d.detail : 'This robot could not be loaded.'); setSource({ file: d.file, xml: d.xml, meshes: Object.fromEntries(Object.entries(d.meshes || {}).map(([n, b]) => [n, bytes(b)])) }); }).catch((e) => setError(e.message));
  }, [query.mine, query.from, query.file]);

  useEffect(() => {
    if (!source) return undefined;
    let mine = null;
    let gone = false;
    loadEngine().then((mj) => {
      if (gone) return;
      const ready = prepare(source.xml, source.meshes);
      mine = new Own(mj, ready);
      setMissing(ready.missing);
      setError('');
      setOwn(mine);
    }).catch((e) => { if (!gone) { setOwn(null); setError(e.message); } });
    return () => { gone = true; if (mine) { mine.gone = true; setTimeout(() => mine.free(), 0); } };
  }, [source]);

  const choose = (files, name) => { setAll(files); setSource({ file: name, xml: new TextDecoder().decode(files[name]), meshes: files }); };
  const take = async (list) => {
    setError('');
    try {
      const files = await open(list);
      const robots = robotFiles(files);
      if (!robots.length) throw new Error('There is no robot in these files. A robot is a .urdf file, or an .xml file for MuJoCo.');
      choose(files, robots.find((n) => /\.urdf$/i.test(n)) || robots[0]);
    } catch (e) { setError(e.message); }
  };
  const drop = async (e) => {
    e.preventDefault();
    const found = [];
    const walk = async (entry) => { if (entry.isFile) found.push(await new Promise((ok, no) => { entry.file((f) => ok(f), no); })); else if (entry.isDirectory) { const reader = entry.createReader(); for (;;) { const part = await new Promise((ok, no) => { reader.readEntries(ok, no); }); if (!part.length) break; for (const x of part) if (found.length < 2000) await walk(x); } } };
    for (const entry of [...e.dataTransfer.items].map((i) => i.webkitGetAsEntry?.()).filter(Boolean)) await walk(entry);
    take(found.length ? found : [...e.dataTransfer.files]);
  };

  const build = useCallback((stage) => {
    if (!own) return {};
    const view = draw(stage, own);
    let since = 0;
    return { tick(dt) { if (own.gone) return; own.advance(dt); view.update(live.current); since += dt; if (own.loose && since > 0.15) { since = 0; again((n) => n + 1); } } };
  }, [own]);

  const notes = own ? inspect(own) : [];
  const deg = (j, v) => (j.slides ? v * 1000 : (v * 180) / Math.PI);
  const rad = (j, v) => (j.slides ? v / 1000 : (v * Math.PI) / 180);
  const d = own?.size || 1;
  return (
    <div className="space-y-6" onDragOver={(e) => e.preventDefault()} onDrop={drop}>
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-3xl"><p className="text-sm text-faint">Your own robot</p><h1 className="mt-1 break-words text-2xl font-bold tracking-tight">{source ? source.file.split('/').pop() : 'Open a robot model'}</h1><p className="mt-2 leading-relaxed text-soft">{level === 'new' ? 'A robot model is a text file that lists the parts of a robot and how they are joined. Open one, move its joints, and see what is wrong with it.' : 'URDF or MJCF with STL or OBJ meshes. It is compiled by MuJoCo: what loads here has valid inertias and a valid tree.'}{!query.from && ' The files stay in your browser.'}</p></div>
        <div className="flex flex-wrap gap-2">
          <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg bg-brand px-3 py-2 text-sm font-medium text-on-brand focus-within:outline focus-within:outline-2 focus-within:outline-orange-400 hover:opacity-90"><FolderUp size={16} aria-hidden />Folder<input type="file" className="sr-only" webkitdirectory="" multiple onChange={(e) => { take([...e.target.files]); e.target.value = ''; }} /></label>
          <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-line bg-card px-3 py-2 text-sm focus-within:outline focus-within:outline-2 focus-within:outline-orange-400 hover:bg-sunk">Files or zip<input type="file" className="sr-only" multiple accept=".urdf,.xml,.mjcf,.stl,.obj,.zip" onChange={(e) => { take([...e.target.files]); e.target.value = ''; }} /></label>
        </div>
      </header>
      <ErrorNote>{error}</ErrorNote>
      {all && robotFiles(all).length > 1 && <label className="block max-w-xl text-sm"><span className="mb-1.5 block text-soft">More than one robot was found</span><select className="input" value={source.file} onChange={(e) => choose(all, e.target.value)}>{robotFiles(all).map((n) => <option key={n}>{n}</option>)}</select></label>}
      {!source && !query.from && <div className="grid min-h-64 place-items-center rounded-xl border border-dashed border-line p-8 text-center text-sm text-soft"><p className="max-w-md leading-relaxed">Drop a folder here. No model at hand? <a className="link" href="#/lab/repos?group=models">Robot descriptions</a> has open-source ones, or <a className="link" href="#/lab/design">design an arm</a>.</p></div>}
      {own && (
        <div className="grid gap-5 xl:grid-cols-[minmax(0,1.5fr)_minmax(20rem,1fr)]">
          <div className="min-w-0 space-y-4">
            <Stage onReady={setReady} build={build} again={own} eye={[own.middle[0] + d * 1.1, own.middle[1] + d * 0.8, own.middle[2] + d * 1.3]} target={own.middle} label="Your robot in 3D" className="h-[46vh] min-h-[20rem] xl:h-[34rem]" />
            <fieldset disabled={!ready} className="flex flex-wrap items-center gap-x-6 gap-y-3"><Toggle checked={own.loose} onChange={(v) => { own.letGo(v); again((n) => n + 1); }} label={own.joints.some((j) => j.motor !== null) ? 'Physics on: gravity pulls, motors hold' : 'Let go: gravity pulls'} /><Toggle checked={show.inside} onChange={(v) => setShow({ ...show, inside: v })} label="Physics shapes" /><Toggle checked={show.forces} onChange={(v) => setShow({ ...show, forces: v })} label="Contact forces" /><Button className="ml-auto" onClick={() => { own.back(); again((n) => n + 1); }}>Back to the start</Button></fieldset>
            {own.broke && <ErrorNote>The simulation became unstable. That is nearly always a part with wrong mass or inertia.</ErrorNote>}
            <Panel title="First look"><ul className="space-y-3 text-sm">{missing.length > 0 && <Note kind="warn" title={`${missing.length} mesh ${missing.length === 1 ? 'file is' : 'files are'} missing`} why={`${missing.slice(0, 6).join(', ')}${missing.length > 6 ? ' and more' : ''}. The robot is shown without them. ${missing.some((m) => /\.dae$/i.test(m)) ? 'Collada files (.dae) cannot be shown: convert them to STL or OBJ.' : 'Open the whole folder to include them.'}`} />}{notes.map((n) => <Note key={n.title} {...n} />)}</ul></Panel>
          </div>
          <Panel title="Joints" className="xl:max-h-[52rem] xl:overflow-y-auto">
            <dl className="mb-5 grid grid-cols-3 gap-4"><Reading label="Joints" value={own.joints.length} /><Reading label="Weight" value={own.world.mass().toPrecision(3)} unit="kg" /><Reading label="Size" value={own.size.toPrecision(2)} unit="m" /></dl>
            {!own.joints.length && <p className="text-sm text-soft">This model has no joints that can move.</p>}
            <fieldset disabled={!ready} className="space-y-3">{own.joints.map((j) => { const [a, b] = j.limited ? [j.from, j.to] : j.slides ? [-0.5, 0.5] : [-Math.PI, Math.PI]; return <Slider key={j.id} label={j.name} unit={j.slides ? 'mm' : '°'} min={Math.round(deg(j, a) * 10) / 10} max={Math.round(deg(j, b) * 10) / 10} step={0.5} value={Math.round(deg(j, own.angle(j)) * 10) / 10} onChange={(v) => { own.set(j, rad(j, v)); again((n) => n + 1); }} hint={level === 'experienced' ? `${j.limited ? '' : 'no limits, '}${j.motor === null ? 'no motor' : j.strength ? `motor up to ${Number(j.strength.toPrecision(3))} ${j.slides ? 'N' : 'Nm'}` : 'motor'}` : undefined} />; })}</fieldset>
          </Panel>
        </div>)}
    </div>);
}

function Note({ kind, title, why }) {
  const [Icon, tone] = { warn: [AlertTriangle, 'text-warn'], info: [Info, 'text-soft'], good: [CheckCircle2, 'text-good'] }[kind];
  return <li className="flex items-start gap-2.5"><Icon size={17} className={`mt-0.5 shrink-0 ${tone}`} aria-hidden /><div><p className="font-medium">{title}</p><p className="mt-0.5 leading-relaxed text-soft">{why}</p></div></li>;
}
