import React, { useCallback, useEffect, useState } from 'react';
import { Cpu, FileText, Footprints, GraduationCap, Loader2, Map as MapIcon, FileSearch, ListTree, Trash2 } from 'lucide-react';
import { Button, cx, ErrorNote, Segmented } from '../coding/ui';
import api from './api';
import Documents from './Documents';
import Findings from './Findings';
import Hardware from './Hardware';
import Learn from './Learn';
import MapView from './MapView';
import Overview from './Overview';
import RunIt from './RunIt';
import { TracePage } from './Trace';
import Walk from './Walk';

const HINTS = {
  explained: ['Read it step by step. Select a file name to see the code.', 'What changed, in reading order.'],
  map: ['Each box is a file, each line a connection. Select one to see who uses it and what breaks when it changes.', 'Files and how they depend on each other. Select one for its callers.'],
  trace: ['Follow one function on a real input: every line, every value, every error.', 'Step through a function: values, calls across files, errors, memory.'],
  review: ['Problems with their exact place. "Proven" was computed, "opinion" is a judgement. Choose some and hand them to an agent.', 'Findings, most serious first. Choose some and hand them to an agent.'],
  hardware: ['The parts of this project that touch the real world. Select a place to see its code.', 'Pins, buses, joints, topics and parts, computed from the source.'],
  learn: ['The ideas this code is built on, and how to run it.', 'Concepts, start commands, settings and containers.'],
  documents: ['Ready-made documents about this code. Copy or download them.', 'Generated documents to copy or download.'],
};
const TABS = [['explained', 'Explained', Footprints], ['map', 'Map', MapIcon], ['trace', 'Trace', ListTree], ['review', 'Review', FileSearch], ['hardware', 'Hardware', Cpu], ['learn', 'Learn', GraduationCap], ['documents', 'Documents', FileText]];

export default function Insight({ id, tab, user }) {
  const [record, setRecord] = useState(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [deleteError, setDeleteError] = useState('');
  const [round, setRound] = useState(0); // bumped when the model starts writing again
  const [file, setFile] = useState(null); // { path, line } shown beside the map
  const [trail, setTrail] = useState(null);
  const [target, setTarget] = useState(''); // the function that is traced, as path::name
  const [level, setLevel] = useState(() => localStorage.getItem('reader') || 'new');
  const go = useCallback((to) => { window.location.hash = `/explain/${id}/${to}`; }, [id]);

  useEffect(() => {
    let current = true;
    let timer;
    const load = async () => {
      try {
        const found = await api.read(id);
        if (!current) return;
        setRecord(found);
        if (found.status === 'done') {
          const result = await api.result(id);
          if (current) setData(result);
        }
        if (found.status === 'working' || found.telling) timer = setTimeout(load, found.telling ? 2000 : 700);
        else window.dispatchEvent(new Event('work-changed'));
      } catch (e) { if (current) setError(e.message); }
    };
    load();
    return () => { current = false; clearTimeout(timer); };
  }, [id, round]);

  const open = useCallback((path, line) => { setTrail(null); setFile({ path, line }); if (!window.location.hash.endsWith('/map')) go('map'); }, [go]);
  const remove = async () => {
    if (!window.confirm('Delete this analysis? The code itself is not touched.')) return;
    try {
      await api.remove(id);
    } catch (e) {
      setDeleteError(e.message);
      return;
    }
    window.dispatchEvent(new Event('work-changed'));
    window.location.hash = '/';
  };
  const snippet = record?.source.type === 'snippet';
  const tabs = TABS.filter(([key]) => (key === 'hardware' ? data?.hardware : !snippet || ['explained', 'trace', 'review', 'learn'].includes(key)));
  const at = tabs.some(([key]) => key === tab) ? tab : 'explained';
  const count = data ? data.findings.filter((f) => !data.change || f.new).length : 0;

  if (error) return <div className="mx-auto max-w-xl p-6 pt-20"><ErrorNote>{error}</ErrorNote><p className="mt-4"><a className="link text-sm" href="#/">Analyse something else</a></p></div>;
  if (!record) return null;
  if (!data) return <Waiting record={record} />;
  const onMap = (flow) => { setFile(null); setTrail(flow); go('map'); };
  const retell = () => { setRecord((r) => ({ ...r, telling: true })); setRound(round + 1); };
  const onTrace = (what) => { setTarget(what); go('trace'); };
  const shared = { id, data, onOpen: open, user, level, onTrace };
  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="shrink-0 border-b border-line bg-page/90 px-4 pt-4 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <h1 className="min-w-0 truncate text-lg font-semibold">{record.name}</h1>
          <div className="flex items-center gap-2">
            <Segmented label="Who is reading" value={level} onChange={(v) => { setLevel(v); localStorage.setItem('reader', v); }} options={[{ value: 'new', label: 'I am learning' }, { value: 'experienced', label: 'I know my way' }]} />
            <Button kind="quiet" aria-label="Delete this analysis" title="Delete this analysis" onClick={remove}><Trash2 size={16} /></Button>
          </div>
        </div>
        {deleteError && <ErrorNote>{deleteError}</ErrorNote>}
        <nav aria-label="Views" className="-mx-1 mt-3 flex gap-1 overflow-x-auto text-sm">
          {tabs.map(([key, label, Icon]) => (
            <a key={key} href={`#/explain/${id}/${key}`} aria-current={at === key ? 'page' : undefined} className={cx('-mb-px inline-flex items-center gap-2 whitespace-nowrap border-b-2 px-3 py-2.5', at === key ? 'border-brand-ink text-ink' : 'border-transparent text-soft hover:text-ink')}><Icon size={15} aria-hidden />{label}{key === 'review' && count > 0 && <span className="text-faint">{count}</span>}</a>))}
        </nav>
      </header>
      {at === 'map' ? <div className="min-h-0 flex-1"><MapView {...shared} file={file?.path} line={file?.line} onClose={() => setFile(null)} trail={trail} onTrail={setTrail} /></div> : (
        <div key={at} className="min-h-0 flex-1 overflow-y-auto"><div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8">
          <p className="mb-6 text-sm text-faint">{at === 'explained' && !data.change ? 'What this project is, what happens when it runs, and where to start reading.' : HINTS[at][level === 'new' ? 0 : 1]}</p>
          {at === 'explained' && (data.change ? <Walk {...shared} record={record} onMap={onMap} onStory={retell} /> : <Overview {...shared} record={record} onMap={onMap} onStory={retell} />)}
          {at === 'trace' && <TracePage {...shared} target={target} onTarget={setTarget} onMap={onMap} />}
          {at === 'review' && <Findings {...shared} whole={snippet ? record.source.file : null} onChange={(findings) => setData((d) => ({ ...d, findings }))} />}
          {at === 'hardware' && <Hardware {...shared} />}
          {at === 'learn' && <><Learn {...shared} />{!snippet && <div className="mt-12"><h2 className="mb-4 text-xl font-semibold">How it runs</h2><RunIt {...shared} onTab={go} /></div>}</>}
          {at === 'documents' && <Documents {...shared} onTab={go} />}
        </div></div>)}
    </div>
  );
}

function Waiting({ record }) {
  const failed = record.status === 'failed';
  return (
    <div className="grid h-full place-items-center p-6">
      <div className="max-w-md text-center">
        {!failed && <Loader2 size={28} className="mx-auto animate-spin text-brand-ink" aria-hidden />}
        <h1 className="mt-4 text-lg font-semibold">{record.name}</h1>
        {failed ? <div className="mt-4 text-left"><ErrorNote>{record.error}</ErrorNote><p className="mt-4 text-center"><a className="link text-sm" href="#/">Try again</a></p></div>
          : <p className="mt-2 text-sm text-soft" aria-live="polite">{record.step || 'Almost there'}</p>}
      </div>
    </div>
  );
}
