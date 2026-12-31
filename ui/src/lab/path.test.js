import { expect, it } from 'vitest';
import { projects } from './bench/projects';
import { COMPONENTS } from './how/components';
import { PATH } from './path';
import { CASES, LESSONS } from './robots/lessons';
import { ROBOTS } from './robots/words';

it('the path covers everything once, and every link leads somewhere', () => {
  const ids = PATH.flatMap((s) => s.steps.map((x) => x.id));
  expect(new Set(ids).size).toBe(ids.length);
  expect([...ids].sort()).toEqual([...LESSONS.map((l) => `robot:${l.id}`), ...CASES.map((c) => `case:${c.id}`), ...projects.map((p) => `bench:${p.id}`)].sort());
  const how = new Set(COMPONENTS.map((c) => c.id));
  const linked = [...LESSONS.flatMap((l) => l.how), ...PATH.flatMap((s) => s.read.map(([id]) => id)), ...Object.values(ROBOTS).flatMap((r) => Object.values(r.parts).map((p) => p[2]))];
  expect(linked.filter((id) => !how.has(id))).toEqual([]);
});
