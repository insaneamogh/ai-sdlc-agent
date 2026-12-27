import React, { useEffect, useId, useRef, useState } from 'react';
import { Lock } from 'lucide-react';
import { listBranches } from '../api';
import { cx, Input } from './ui';

const slugOf = (text) => text.trim().match(/^(?:https:\/\/github\.com\/|git@github\.com:)?([\w.-]+\/[\w.-]+?)(?:\.git)?(?:\/.*)?$/)?.[1];
export const ownerOf = (text) => slugOf(text)?.split('/')[0];

/** Search your own repositories, or type any address. */
export default function RepoPicker({ url, setUrl, branch, setBranch, repositories, connected }) {
  const [open, setOpen] = useState(false);
  const [at, setAt] = useState(0);
  const [branches, setBranches] = useState([]);
  const list = useRef(null);
  const id = useId();
  const words = url.toLowerCase().split(/\s+/).filter(Boolean);
  const chosen = repositories.find((r) => r.name === url.trim());
  const found = (chosen ? repositories : repositories.filter((r) => words.every((w) => r.name.toLowerCase().includes(w)))).slice(0, 60);
  const show = open && found.length > 0;

  useEffect(() => { list.current?.children[at]?.scrollIntoView({ block: 'nearest' }); }, [at, show]);
  useEffect(() => {
    setBranches([]);
    const slug = slugOf(url);
    if (!connected || !slug) return undefined;
    let current = true;
    const timer = setTimeout(() => listBranches(slug).then((b) => current && setBranches(b)).catch(() => {}), 500);
    return () => { current = false; clearTimeout(timer); };
  }, [url, connected]);

  const pick = (r) => { setUrl(r.name); setBranch(''); setOpen(false); };
  const keys = (e) => {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      setOpen(true);
      setAt((n) => Math.max(0, Math.min(found.length - 1, n + (show ? (e.key === 'ArrowDown' ? 1 : -1) : 0))));
    } else if (e.key === 'Enter' && show) {
      e.preventDefault();
      pick(found[at]);
    } else if (e.key === 'Escape') setOpen(false);
  };
  return (
    <div className="flex flex-col gap-2 sm:flex-row">
      <div className="relative sm:flex-[2]">
        <Input aria-label="Repository" role="combobox" aria-expanded={show} aria-controls={id} aria-activedescendant={show ? `${id}-${at}` : undefined} autoComplete="off" spellCheck={false}
          value={url} placeholder={repositories.length ? 'Search your repositories, or paste an address' : 'owner/name or an address'}
          onChange={(e) => { setUrl(e.target.value); setBranch(''); setAt(0); setOpen(true); }} onFocus={() => { setAt(0); setOpen(true); }} onBlur={() => setOpen(false)} onKeyDown={keys} />
        {show && (
          <ul ref={list} id={id} role="listbox" aria-label="Your repositories" className="panel absolute inset-x-0 top-full z-20 mt-1 max-h-72 overflow-auto p-1 shadow-xl">
            {found.map((r, i) => (
              <li key={r.name} id={`${id}-${i}`} role="option" aria-selected={i === at} onMouseDown={(e) => { e.preventDefault(); pick(r); }} onMouseMove={() => setAt(i)}
                className={cx('flex cursor-pointer items-center justify-between gap-3 rounded-lg px-2.5 py-2 text-sm', i === at && 'bg-sunk')}>
                <span className="min-w-0 truncate"><span className="text-faint">{r.name.split('/')[0]}/</span>{r.name.split('/')[1]}</span>
                {r.private && <span className="inline-flex shrink-0 items-center gap-1 text-xs text-faint"><Lock size={12} aria-hidden />Private</span>}
              </li>))}
          </ul>)}
      </div>
      <Input aria-label="Branch" list={`${id}-branches`} value={branch} onChange={(e) => setBranch(e.target.value)} placeholder={chosen?.branch ? `Branch: ${chosen.branch}` : 'Default branch'} spellCheck={false} className="sm:flex-1" />
      <datalist id={`${id}-branches`}>{branches.map((b) => <option key={b} value={b} />)}</datalist>
    </div>
  );
}
