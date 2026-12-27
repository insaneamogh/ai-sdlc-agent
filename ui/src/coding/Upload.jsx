import React, { useRef, useState } from 'react';
import { CheckCircle2, FolderUp, Loader2 } from 'lucide-react';
import api from './api';
import { Button, cx, ErrorNote } from './ui';
import { pack, readDropped, skipped } from './zip';

/** Sends a folder or a ZIP and hands back { id, name, files }. */
export default function Upload({ value, onChange, note = 'When the agent is done, download the result.' }) {
  const folder = useRef(null);
  const archive = useRef(null);
  const [state, setState] = useState('');
  const [error, setError] = useState('');
  const [over, setOver] = useState(false);

  const send = async (name, make) => {
    setError('');
    onChange(null);
    try {
      const blob = await make();
      setState('Uploading');
      onChange({ name, ...(await api.upload(blob)) });
    } catch (e) { setError(e.message); }
    setState('');
  };
  const sendFiles = (entries, name) => {
    const wanted = entries.filter((e) => !skipped(e.path));
    if (!wanted.length) { setError('There are no files to work on in there'); return undefined; }
    return send(name, () => pack(wanted, (done) => setState(`Packing ${Math.round(done * 100)}%`)));
  };
  const picked = (e) => {
    const files = [...e.target.files];
    e.target.value = ''; // so that the same folder can be chosen again
    if (files.length) sendFiles(files.map((file) => ({ path: file.webkitRelativePath || file.name, file })), files[0].webkitRelativePath.split('/')[0] || 'project');
  };
  const pickedZip = (file) => file && send(file.name.replace(/\.zip$/i, ''), async () => file);
  const drop = async (e) => {
    e.preventDefault();
    setOver(false);
    const { files, items } = e.dataTransfer;
    if (files.length === 1 && /\.zip$/i.test(files[0].name)) { pickedZip(files[0]); return; }
    setState('Reading');
    try {
      const entries = await readDropped(items);
      await sendFiles(entries, entries[0]?.path.split('/')[0] || 'project');
    } catch (err) { setError(err.message || 'The folder could not be read'); }
    setState('');
  };

  return (
    <div>
      <div onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)} onDrop={drop}
        className={cx('flex flex-wrap items-center gap-x-4 gap-y-3 rounded-lg border border-dashed px-4 py-4', over ? 'border-brand bg-brand/10' : 'border-zinc-700')}>
        {state ? <Loader2 size={20} className="animate-spin text-brand-ink" aria-hidden /> : value ? <CheckCircle2 size={20} className="text-good" aria-hidden /> : <FolderUp size={20} className="text-faint" aria-hidden />}
        <p className="min-w-0 flex-1 basis-48 text-sm" aria-live="polite">
          {state || (value ? <><span className="font-medium">{value.name}</span> <span className="text-faint">{value.files} {value.files === 1 ? 'file' : 'files'} ready</span></> : 'Drop a project folder or a ZIP here')}
        </p>
        <div className="flex gap-2">
          <Button disabled={!!state} onClick={() => folder.current.click()}>{value ? 'Choose another' : 'Choose folder'}</Button>
          {!value && <Button kind="quiet" disabled={!!state} onClick={() => archive.current.click()}>Choose ZIP</Button>}
        </div>
      </div>
      <input ref={folder} type="file" hidden webkitdirectory="" multiple onChange={picked} />
      <input ref={archive} type="file" hidden accept=".zip,application/zip" onChange={(e) => { pickedZip(e.target.files[0]); e.target.value = ''; }} />
      <p className="mt-1.5 text-xs text-faint">Your own files stay as they are. Files that hold keys, such as .env, and folders such as .git and node_modules are left out. {note}</p>
      {error && <div className="mt-2"><ErrorNote>{error}</ErrorNote></div>}
    </div>
  );
}
