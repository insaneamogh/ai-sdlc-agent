import React, { useEffect, useState } from 'react';
import { Github } from 'lucide-react';
import { listRepositories } from '../api';
import GitHubConnect from '../components/GitHubConnect';
import api from './api';
import RepoPicker, { ownerOf } from './RepoPicker';
import Upload from './Upload';
import { ErrorNote, Input, Segmented } from './ui';

/** Where the code is: everything the picker below needs, and what to send to the server. */
export function useSource(user, saved = {}) {
  const [caps, setCaps] = useState(null);
  const [error, setError] = useState('');
  const [repositories, setRepositories] = useState([]);
  const [listError, setListError] = useState('');
  const [connecting, setConnecting] = useState(false);
  const [source, setSource] = useState(saved.source || '');
  const [url, setUrl] = useState(saved.url || '');
  const [ref, setRef] = useState('');
  const [path, setPath] = useState(saved.path || '');
  const [upload, setUpload] = useState(null);

  useEffect(() => { api.capabilities().then(setCaps).catch((e) => setError(e.message)); }, []);
  useEffect(() => {
    setListError('');
    if (user.github) listRepositories().then(setRepositories).catch((e) => setListError(e.message));
    else setRepositories([]);
  }, [user.github]);

  const local = !!caps?.local_folders.length;
  const where = !source ? (local ? 'local' : 'git') : source === 'local' && caps && !local ? 'git' : source;
  const ready = { git: url.trim(), local: path.trim(), upload }[where] ?? true;
  return {
    user, caps, error, repositories, listError, connecting, setConnecting, setSource, url, setUrl, ref, setRef, path, setPath, upload, setUpload, local, where,
    missing: ready ? '' : { git: 'Choose a repository', local: 'Enter a folder', upload: 'Choose the code to upload' }[where],
    remember: { source: where, url, path },
    body: where === 'upload' ? { type: 'upload', id: upload?.id, name: upload?.name } : { type: where, url: url.trim(), ref: ref.trim(), path: path.trim() },
    // An error that a token would solve opens the place to enter one.
    onError: (e) => where === 'git' && /connect (GitHub|another)|token/i.test(e.message) && setConnecting(true),
  };
}

export default function Source({ s, onChange, extra = [], uploadNote, children }) {
  const { user, where } = s;
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-medium">Code</span>
        <Segmented label="Where the code is" value={where} onChange={s.setSource} options={[
          ...(s.local ? [{ value: 'local', label: 'Local folder' }] : []), { value: 'git', label: 'Repository' }, { value: 'upload', label: 'Upload' }, ...extra]} />
      </div>
      {where === 'git' && (
        <>
          <RepoPicker url={s.url} setUrl={s.setUrl} branch={s.ref} setBranch={s.setRef} repositories={s.repositories} connected={!!user.github} />
          <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-faint">
            <span className="inline-flex items-center gap-1.5"><Github size={13} aria-hidden />{!user.github ? 'Public repositories work now.' : user.github.private === false ? 'Your token only covers public repositories.' : `Connected${user.github.hint ? ` as ${user.github.login}` : ''}, including the private repositories your token covers.`}</span>
            <button type="button" className="link" aria-expanded={s.connecting} onClick={() => s.setConnecting(!s.connecting)}>{s.connecting ? 'Close' : user.github ? 'Use another token' : 'Open a private repository'}</button>
          </div>
          {s.listError && <div className="mt-2"><ErrorNote>{`Your repositories could not be listed. ${s.listError}`}</ErrorNote></div>}
          {s.connecting && (
            <div className="mt-4 rounded-lg border border-line bg-page p-4">
              <GitHubConnect owner={ownerOf(s.url)} onChange={(me) => { onChange(me); s.setConnecting(false); }} />
              <p className="mt-3 border-t border-line pt-3 text-xs text-faint">No token, or the code is somewhere else? <button type="button" className="link" onClick={() => { s.setSource('upload'); s.setConnecting(false); }}>Upload the folder</button> instead.</p>
            </div>)}
        </>)}
      {where === 'upload' && <Upload value={s.upload} onChange={s.setUpload} note={uploadNote} />}
      {where === 'local' && <Input aria-label="Folder" value={s.path} onChange={(e) => s.setPath(e.target.value)} placeholder={`${s.caps?.local_folders[0] || '/path/to'}/my-project`} spellCheck={false} />}
      {children}
    </>
  );
}
