import React, { lazy, Suspense, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Segmented } from '../coding/ui';
import { LevelContext } from './common';
import Home from './Home';

const page = (get) => lazy(get);
const PAGES = {
  learn: page(() => import('./LearnPath')), robots: page(() => import('./robots/Robots')), own: page(() => import('./robots/OwnRobot')), bench: page(() => import('./bench/Bench')),
  how: page(() => import('./how/How')), design: page(() => import('./design/Design')), connect: page(() => import('./connect/Connect')), repos: page(() => import('./Repos')), run: page(() => import('./run/Run')),
};

/** The robotics half of the app. path is what follows #/lab. */
export default function Lab({ path }) {
  const [level, setLevel] = useState(() => localStorage.getItem('reader') || 'new');
  const [where, search = ''] = path.split('?');
  const [, name = '', id] = where.split('/');
  const query = Object.fromEntries(new URLSearchParams(search));
  const Page = PAGES[name === 'robots' && (id === 'own' || query.from) ? 'own' : name];
  return (
    <LevelContext.Provider value={level}>
      <div className="mb-6 flex justify-end">
        <Segmented label="Who is reading" value={level} onChange={(v) => { setLevel(v); localStorage.setItem('reader', v); }} options={[{ value: 'new', label: 'I am learning' }, { value: 'experienced', label: 'I know my way' }]} />
      </div>
      <Suspense fallback={<p className="flex items-center gap-2 py-24 text-sm text-soft"><Loader2 size={16} className="animate-spin" aria-hidden />Opening</p>}>
        {Page ? <Page key={name === 'bench' ? query.project : name} id={id} query={query} start={query.project} onSelect={(to) => { window.location.hash = `/lab/${name}/${to}`; }} /> : <Home />}
      </Suspense>
    </LevelContext.Provider>
  );
}
