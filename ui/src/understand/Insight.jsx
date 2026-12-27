import React, { useCallback, useEffect, useState } from 'react';
import { BookOpen, FileText, GraduationCap, Loader2, Map as MapIcon, MousePointerClick, FileSearch, Server, Trash2 } from 'lucide-react';
import { Button, cx, ErrorNote, Segmented } from '../coding/ui';
import api from './api';
import Documents from './Documents';
import Findings from './Findings';
import Flows from './Flows';
import Learn from './Learn';
import MapView from './MapView';
import Overview from './Overview';
import RunIt from './RunIt';

const TABS = [['overview', 'Overview', BookOpen], ['map', 'Map', MapIcon], ['flows', 'Click to data', MousePointerClick], ['review', 'Review', FileSearch], ['run', 'Run it', Server], ['learn', 'Learn', GraduationCap], ['documents', 'Documents', FileText]];

export default function Insight({ id, tab, user }) {
  const [record, setRecord] = useState(null);
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [file, setFile] = useState(null); // { path, line } shown beside the map
  const [trail, setTrail] = useState(null);
  const [level, setLevel] = useState(() => localStorage.getItem('reader') || 'new');
  const go = useCallback((to) => { window.location.hash = `/understand/${id}/${to}`; }, [id]);

  useEffect(() => {
    let current = true;
    let timer;
    const load = async () => {
      try {
        const found = await api.read(id);
        if (!current) return;
        setRecord(found);
        if (found.status === 'working') timer = setTimeout(load, 900);
        else {
          window.dispatchEvent(new Event('work-changed'));
          if (found.status === 'done') {
            const result = await api.result(id);
            if (current) setData(result);
          }
        }
      } catch (e) { if (current) setError(e.message); }
    };
    load();
    return () => { current = false; clearTimeout(timer); };
  }, [id]);

  const open = useCallback((path, line) => { setTrail(null); setFile({ path, line }); if (!window.location.hash.endsWith('/map')) go('map'); }, [go]);
  const remove = async () => { if (window.confirm('Delete this analysis? The code itself is not touched.')) { await api.remove(id).catch(() => {}); window.dispatchEvent(new Event('work-changed')); window.location.hash = '/understand'; } };
  const snippet = record?.source.type === 'snippet';
  const tabs = snippet ? TABS.filter(([key]) => ['review', 'learn', 'map'].includes(key)) : TABS;
  const at = tabs.some(([key]) => key === tab) ? tab : snippet ? 'review' : 'overview';

  if (error) return <div className="mx-auto max-w-xl p-6 pt-20"><ErrorNote>{error}</ErrorNote><p className="mt-4"><a className="link text-sm" href="#/understand">Analyse something else</a></p></div>;
  if (!record) return null;
  if (!data) return <Waiting record={record} />;
  const shared = { id, data, onOpen: open, user, level };
  return (
    <div className="flex h-full min-h-0 flex-col">
      <header className="shrink-0 border-b border-line bg-page/90 px-4 pt-4 sm:px-6">
        <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
          <h1 className="min-w-0 truncate text-lg font-semibold">{record.name}</h1>
          <div className="flex items-center gap-2">
            {!snippet && <Segmented label="Who is reading" value={level} onChange={(v) => { setLevel(v); localStorage.setItem('reader', v); }} options={[{ value: 'new', label: 'I am learning' }, { value: 'experienced', label: 'I know my way' }]} />}
            <Button kind="quiet" aria-label="Delete this analysis" title="Delete this analysis" onClick={remove}><Trash2 size={16} /></Button>
          </div>
        </div>
        <nav aria-label="Views" className="-mx-1 mt-3 flex gap-1 overflow-x-auto text-sm">
          {tabs.map(([key, label, Icon]) => (
            <a key={key} href={`#/understand/${id}/${key}`} aria-current={at === key ? 'page' : undefined} className={cx('-mb-px inline-flex items-center gap-2 whitespace-nowrap border-b-2 px-3 py-2.5', at === key ? 'border-brand-ink text-ink' : 'border-transparent text-soft hover:text-ink')}><Icon size={15} aria-hidden />{label}{key === 'review' && data.findings.length > 0 && <span className="text-faint">{data.findings.length}</span>}</a>))}
        </nav>
      </header>
      {at === 'map' ? <div className="min-h-0 flex-1"><MapView {...shared} file={file?.path} line={file?.line} onClose={() => setFile(null)} trail={trail} onTrail={setTrail} /></div> : (
        <div key={at} className="min-h-0 flex-1 overflow-y-auto"><div className="mx-auto max-w-7xl px-4 py-6 sm:px-6 lg:px-8">
          {at === 'overview' && <Overview {...shared} name={record.name} onTab={go} />}
          {at === 'flows' && <Flows {...shared} onMap={(flow) => { setFile(null); setTrail(flow); go('map'); }} />}
          {at === 'review' && <Findings {...shared} whole={snippet ? record.source.file : null} onChange={(findings) => setData((d) => ({ ...d, findings }))} />}
          {at === 'run' && <RunIt {...shared} onTab={go} />}
          {at === 'learn' && <Learn {...shared} />}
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
        {failed ? <div className="mt-4 text-left"><ErrorNote>{record.error}</ErrorNote><p className="mt-4 text-center"><a className="link text-sm" href="#/understand">Try again</a></p></div>
          : <p className="mt-2 text-sm text-soft" aria-live="polite">{record.step || 'Almost there'}</p>}
      </div>
    </div>
  );
}
