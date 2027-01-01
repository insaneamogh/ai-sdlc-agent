import { expect, it } from 'vitest';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { Group, PerspectiveCamera, Box3, Matrix4 } from 'three';
import { eyeFor, fitModel } from './framing';
import { LevelContext } from '../common';
import How from './How';
import { COMPONENTS } from './components';
import { experiments } from './experiments';
import { texts } from './texts';

const models = import.meta.glob(['./models/*.js', '!./models/kit.js'], { eager: true, import: 'default' });

it.each(COMPONENTS)('$id renders both levels and updates at control limits', ({ id, title }) => {
  const spec = experiments[id];
  for (const value of ['new', 'experienced']) {
    const html = renderToStaticMarkup(React.createElement(LevelContext.Provider, { value }, React.createElement(How, { id })));
    expect(html).toContain(title);
    expect(html).toContain('What the numbers mean');
    expect(html.includes(texts[id].deep.slice(0, 15))).toBe(value === 'experienced');
  }
  for (const mode of spec.mode ? [0, 1] : [0]) {
    const root = new Group(),
      names = new Set();
    const update = models[`./models/${id}.js`](
      root,
      (parent, name, detail, ...xyz) => {
        const o = new Group();
        parent.add(o);
        o.position.set(...[0, 1, 2].map((i) => xyz[i] || 0));
        names.add(name);
        expect(detail.length).toBeGreaterThan(20);
        return o;
      },
      mode
    );
    expect(names.size).toBeGreaterThanOrEqual(3);
    const controls = (mode && spec.alternate) || spec.inputs;
    const frame = new Group(),
      camera = new PerspectiveCamera();
    frame.add(root);
    camera.position.set(...eyeFor(id));
    camera.lookAt(0, 0, 0);
    const fit = fitModel(frame, root, camera, update);
    for (const key of ['min', 'value', 'max']) {
      const data = spec.run(
        controls.map((i) => i[key]),
        mode,
        key === 'max'
      );
      expect(JSON.stringify(data.readings)).not.toMatch(/NaN|Infinity|null/);
      expect(data.formula).not.toMatch(/NaN|Infinity|undefined/);
      for (const [width, height] of [
        [301, 304],
        [640, 384],
      ]) {
        camera.aspect = width / height;
        camera.fov = width < height ? 55 : 40;
        camera.updateProjectionMatrix();
        fit(data);
        for (const open of [0, 1]) {
          update(data, 3.375, open);
          frame.updateMatrixWorld(true);
          let valid = true;
          root.traverse((o) => {
            valid &&= o.matrixWorld.elements.every(Number.isFinite);
          });
          expect(valid).toBe(true);
          const bounds = new Box3(),
            box = new Box3(),
            matrix = new Matrix4();
          const view = camera.projectionMatrix.clone().multiply(camera.matrixWorldInverse);
          root.traverse((o) => {
            if (!o.geometry || !o.visible || o.isPoints) return;
            if (!o.geometry.boundingBox) o.geometry.computeBoundingBox();
            matrix.multiplyMatrices(view, o.matrixWorld);
            bounds.union(box.copy(o.geometry.boundingBox).applyMatrix4(matrix));
          });
          const extent = Math.max(Math.abs(bounds.min.x), Math.abs(bounds.min.y), bounds.max.x, bounds.max.y);
          expect(extent, id + ' ' + width + ' ' + key).toBeLessThan(1);
        }
      }
    }
  }
});

it('starts with overlapping gear faces and exposes the motor winding', () => {
  const opening = id => {
    const html = renderToStaticMarkup(React.createElement(How, { id }));
    return Number(html.match(/Pull apart[\s\S]*?type="range"[^>]*value="(\d+)"/)?.[1]) / 100;
  };
  const root = new Group();
  const update = models['./models/gears.js'](root, parent => {
    const part = new Group();
    parent.add(part);
    return part;
  }, 0);
  const spec = experiments.gears;
  update(spec.run(spec.inputs.map(i => i.value), 0), 0, opening('gears'));
  const [small, large] = root.children.map(part => new Box3().setFromObject(part));
  expect(small.min.z).toBeLessThan(large.max.z);
  expect(opening('gears')).toBe(0);
  expect(opening('dc')).toBeGreaterThan(0.75);
});
