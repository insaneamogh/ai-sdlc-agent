import React, { useEffect, useRef, useState } from 'react';
import * as THREE from 'three';
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import { cx } from '../coding/ui';

/** Colours that mean the same thing everywhere in the lab. */
export const INK = { accent: '#ea580c', steel: '#a3a7b0', dark: '#2b2d33', copper: '#c87533', board: '#0f5c4a', gold: '#d9a441', red: '#e5484d', blue: '#3987e5', green: '#199e70', white: '#e8e8ea', yellow: '#eab308' };

export const metal = (color = INK.steel, more) => new THREE.MeshStandardMaterial({ color, metalness: 0.85, roughness: 0.35, ...more });
export const plastic = (color = INK.dark, more) => new THREE.MeshStandardMaterial({ color, metalness: 0.05, roughness: 0.55, ...more });
export const glass = (color = '#9ecbff', opacity = 0.22, more) => new THREE.MeshPhysicalMaterial({ color, transparent: true, opacity, roughness: 0.1, metalness: 0, depthWrite: false, side: THREE.DoubleSide, ...more });

const calm = () => window.matchMedia('(prefers-reduced-motion: reduce)').matches;

function free(root) {
  root.traverse((o) => {
    o.geometry?.dispose();
    (Array.isArray(o.material) ? o.material : [o.material]).forEach((m) => { if (m) { m.map?.dispose(); m.dispose(); } });
  });
}

export function Controls({ ready, children }) {
  return <fieldset id="lab-scene" tabIndex={-1} disabled={!ready} className="flex min-w-0 scroll-mt-16 focus:outline-none flex-wrap items-center gap-2 disabled:opacity-60">{children}</fieldset>;
}

/**
 * A 3D view. Everything in the lab that is 3D goes through here, so light, camera, labels and clean-up are the same.
 *
 * build(stage) runs once (again when `again` changes) and may return { tick(dt, time), dispose(), background }. With background it ticks on out of sight.
 * stage has: scene, camera, controls, renderer, calm (the person wants less motion),
 *   label(object3d, text, { offset: [x, y, z], id }) -> { text(value), show(boolean), remove() }: text that stays at an object,
 *   pick(object3d, id): makes it selectable, onPick(id) is called,
 *   light(id | null): makes one pickable object glow, look(eye, target): moves the camera there.
 * Y is up. dt is in seconds and never more than 0.05.
 */
export default function Stage({ build, again, onReady, onPick, eye = [3, 2.2, 4], target = [0, 0.5, 0], floor = true, label, className, children }) {
  const box = useRef(null);
  const words = useRef(null);
  const latest = useRef({});
  latest.current = { build, onPick };
  const [broken, setBroken] = useState(false);
  const [attempt, retry] = useState(0);
  const from = JSON.stringify([eye, target, floor]);

  useEffect(() => {
    const host = box.current;
    const [start, middle, ground] = JSON.parse(from);
    let renderer;
    try {
      renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true, powerPreference: 'low-power' });
    } catch { setBroken(true); onReady?.(false); return undefined; }
    setBroken(false);
    onReady?.(true);
    const lost = () => { renderer.setAnimationLoop(null); setBroken(true); onReady?.(false); };
    renderer.domElement.addEventListener('webglcontextlost', lost);
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.shadowMap.enabled = true;
    renderer.shadowMap.type = THREE.PCFShadowMap;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.domElement.className = 'block h-full w-full touch-none outline-none';
    renderer.domElement.setAttribute('role', 'img');
    renderer.domElement.setAttribute('aria-label', label || '3D view');
    host.prepend(renderer.domElement);

    const scene = new THREE.Scene();
    const sky = new THREE.PMREMGenerator(renderer);
    const room = sky.fromScene(new RoomEnvironment(), 0.04);
    scene.environment = room.texture;
    scene.environmentIntensity = 0.55;
    const camera = new THREE.PerspectiveCamera(40, 1, 0.01, 100);
    camera.position.set(...start);
    const controls = new OrbitControls(camera, renderer.domElement);
    controls.target.set(...middle);
    controls.enableDamping = true;
    controls.maxPolarAngle = ground ? Math.PI * 0.495 : Math.PI;
    const size = Math.max(camera.position.distanceTo(controls.target), 0.1);
    controls.minDistance = size * 0.2;
    controls.maxDistance = size * 4;
    camera.near = size / 200;
    camera.far = size * 40;
    const sun = new THREE.DirectionalLight('#fff4e8', 2.2);
    sun.position.set(size * 0.6, size * 1.4, size * 0.5).add(controls.target);
    sun.target.position.copy(controls.target);
    sun.castShadow = true;
    sun.shadow.mapSize.set(1024, 1024);
    Object.assign(sun.shadow.camera, { left: -size, right: size, top: size, bottom: -size, near: 0.01, far: size * 5 });
    sun.shadow.bias = -0.0005;
    sun.shadow.normalBias = size * 0.003;
    scene.add(sun, sun.target);
    if (ground) {
      const shade = new THREE.Mesh(new THREE.CircleGeometry(size * 6, 48), new THREE.ShadowMaterial({ opacity: 0.35 }));
      shade.rotation.x = -Math.PI / 2;
      shade.receiveShadow = true;
      const lines = new THREE.GridHelper(size * 6, 48, '#3f3f46', '#27272a');
      lines.position.y = -0.0005 * size;
      lines.material.transparent = true;
      lines.material.opacity = 0.6;
      scene.add(shade, lines);
    }

    const labels = new Set();
    const pickable = new Map();
    let glowing = [];
    const at = new THREE.Vector3();
    const stage = {
      scene, camera, controls, renderer, calm: calm(),
      label(object, text, { offset = [0, 0, 0], id } = {}) {
        const el = document.createElement(id ? 'button' : 'span');
        el.className = `absolute left-0 top-0 whitespace-nowrap rounded-md border border-line bg-card/90 px-1.5 py-0.5 text-[11px] leading-4 text-ink ${id ? 'pointer-events-auto hover:border-zinc-500' : ''}`;
        el.textContent = text;
        if (id) { el.type = 'button'; el.onclick = () => latest.current.onPick?.(id); }
        words.current.append(el);
        const item = { el, object, offset: new THREE.Vector3(...offset), shown: true };
        labels.add(item);
        return { text: (t) => { if (el.textContent !== t) el.textContent = t; }, show: (on) => { item.shown = on; }, remove: () => { labels.delete(item); el.remove(); } };
      },
      pick(object, id) { pickable.set(object, id); },
      light(id) {
        glowing.forEach(([m, was]) => { m.emissive.copy(was.color); m.emissiveIntensity = was.strength; });
        glowing = [];
        pickable.forEach((name, object) => {
          if (name !== id) return;
          object.traverse((o) => { if (o.material?.emissive) { glowing.push([o.material, { color: o.material.emissive.clone(), strength: o.material.emissiveIntensity }]); o.material.emissive.set(INK.accent); o.material.emissiveIntensity = 0.45; } });
        });
      },
      look(to, middleOf) { camera.position.set(...to); controls.target.set(...middleOf); controls.update(); },
    };

    const ray = new THREE.Raycaster();
    const find = (e) => {
      if (!pickable.size) return undefined;
      const r = renderer.domElement.getBoundingClientRect();
      ray.setFromCamera(new THREE.Vector2(((e.clientX - r.left) / r.width) * 2 - 1, -((e.clientY - r.top) / r.height) * 2 + 1), camera);
      for (const hit of ray.intersectObjects([...pickable.keys()], true)) for (let o = hit.object; o; o = o.parent) if (pickable.has(o) && hit.object.visible) return pickable.get(o);
      return undefined;
    };
    let down = null;
    const press = (e) => { down = [e.clientX, e.clientY]; };
    const lift = (e) => { if (down && Math.hypot(e.clientX - down[0], e.clientY - down[1]) < 5) { const id = find(e); if (id !== undefined) latest.current.onPick?.(id); } down = null; };
    const move = (e) => { if (!e.buttons) renderer.domElement.style.cursor = find(e) !== undefined ? 'pointer' : 'grab'; };
    renderer.domElement.addEventListener('pointerdown', press);
    renderer.domElement.addEventListener('pointerup', lift);
    renderer.domElement.addEventListener('pointermove', move);

    const made = latest.current.build(stage) || {};
    scene.traverse((o) => { if (o.isMesh && !o.material.transparent) { o.castShadow = true; o.receiveShadow = true; } });

    let width = 0;
    let height = 0;
    const fit = new ResizeObserver(([e]) => {
      ({ width, height } = e.contentRect);
      if (!width || !height) return;
      renderer.setSize(width, height, false);
      camera.aspect = width / height;
      camera.fov = camera.aspect < 1 ? 55 : 40;
      camera.updateProjectionMatrix();
    });
    fit.observe(host);
    let seen = true;
    const watch = new IntersectionObserver(([e]) => { seen = e.isIntersecting; });
    watch.observe(host);

    let last = performance.now();
    let time = 0;
    renderer.setAnimationLoop((now) => {
      const dt = Math.min((now - last) / 1000, 0.05);
      last = now;
      if (!width || (!seen && !made.background)) return;
      time += dt;
      made.tick?.(dt, time);
      if (!seen) return;
      controls.update();
      renderer.render(scene, camera);
      labels.forEach((l) => {
        l.object.getWorldPosition(at).add(l.offset).project(camera);
        const on = l.shown && at.z < 1 && Math.abs(at.x) < 1.05 && Math.abs(at.y) < 1.05;
        l.el.style.display = on ? '' : 'none';
        if (on) l.el.style.transform = `translate(-50%, -50%) translate(${((at.x + 1) / 2) * width}px, ${((1 - at.y) / 2) * height}px)`;
      });
    });
    return () => {
      renderer.setAnimationLoop(null);
      renderer.domElement.removeEventListener('webglcontextlost', lost);
      fit.disconnect();
      watch.disconnect();
      made.dispose?.();
      labels.forEach((l) => l.el.remove());
      controls.dispose();
      free(scene);
      room.dispose();
      sky.dispose();
      renderer.dispose();
      renderer.forceContextLoss();
      renderer.domElement.remove();
    };
  }, [again, from, label, attempt, onReady]);

  return (
    <div ref={box} className={cx('relative min-h-0 overflow-hidden rounded-xl border border-line bg-sunk', className)}>
      {broken && <div className="absolute inset-0 z-10 grid place-content-center gap-3 bg-sunk p-6 text-center text-sm text-soft">
        <p>The 3D view needs WebGL. Turn it on in your browser.</p>
        <button type="button" className="link" onClick={() => retry(attempt + 1)}>Try again</button>
      </div>}
      <div ref={words} className="pointer-events-none absolute inset-0 overflow-hidden" />
      {!broken && children}
    </div>
  );
}
