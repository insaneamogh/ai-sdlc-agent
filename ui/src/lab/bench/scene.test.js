import React from 'react';
import { renderToString } from 'react-dom/server';
import { it, expect, vi } from 'vitest';
import * as THREE from 'three';
import Bench from './Bench';
import { boards } from './boards';
import { catalog, part, terminals, boardPins, createCircuit } from './circuit';
import { buildBench } from './scene';
import { loadProject, projects } from './projects';

it('renders the complete bench without requiring WebGL during render', () => {
  const html = renderToString(React.createElement(Bench));
  for (const label of ['Arduino sketch', 'From pin', 'To pin', 'Run', 'Serial monitor', 'Inspect part']) expect(html).toContain(label);
});

for (const board of Object.keys(boards)) it('builds selectable ' + board + ' geometry and every part', () => {
  const noop = () => {};
  vi.stubGlobal('document', { createElement: () => ({ getContext: () => ({
    scale: noop, translate: noop, fillText: noop, fillRect: noop, beginPath: noop, moveTo: noop, lineTo: noop, stroke: noop,
  }) }) });
  try {
    const config = loadProject(projects[0]);
    config.board = board;
    config.parts = Object.keys(catalog).map(t => part(t));
    const live = { current: { config, circuit: createCircuit(config), from: 'board.9' } };
    const picked = new Set();
    const stage = { scene: new THREE.Scene(), camera: new THREE.PerspectiveCamera(40, 1.6), light: noop,
      pick: (_, id) => picked.add(id), label: () => ({ show: noop, text: noop }), calm: false };
    const scene = buildBench(stage, live);
    scene.tick(.02);
    for (const pin of boardPins(boards[board])) expect(picked.has('board.' + pin)).toBe(true);
    for (const p of config.parts) {
      expect(picked.has(p.id)).toBe(true);
      for (const t of terminals(p.type)) expect(picked.has(p.id + '.' + t)).toBe(true);
    }
    expect(new THREE.Box3().setFromObject(stage.scene).max.toArray().every(Number.isFinite)).toBe(true);
    const starter = loadProject(projects[0]);
    starter.board = board;
    stage.scene = new THREE.Scene();
    live.current = { config: starter, circuit: createCircuit(starter) };
    const { camera } = stage;
    const preview = buildBench(stage, live);
    camera.position.set(1.15, 8.6, 6.8);
    camera.lookAt(0, .55, 0);
    camera.updateMatrixWorld();
    stage.scene.updateMatrixWorld();
    for (const [width, height] of [[341, 256], [865, 496]]) {
      camera.aspect = width / height;
      preview.tick(.016);
      stage.scene.traverse(object => {
        if (!object.isMesh || object.isInstancedMesh || !object.visible) return;
        const box = new THREE.Box3().setFromObject(object);
        for (const x of [box.min.x, box.max.x]) for (const y of [box.min.y, box.max.y]) for (const z of [box.min.z, box.max.z]) {
          const point = new THREE.Vector3(x, y, z).project(camera);
          expect(Math.max(Math.abs(point.x), Math.abs(point.y))).toBeLessThan(1);
        }
      });
    }
  } finally { vi.unstubAllGlobals(); }
});
