import React from 'react';
import { ArrowRight, Bot, CircuitBoard, FileSearch, Github, Plug, Ruler, Settings2, Sparkles } from 'lucide-react';
import { cx } from '../coding/ui';
import { useLevel } from './common';
import { PATH, useNext } from './path';
import { useDone } from './progress';

const DOORS = [
  ['robots/rover', Bot, 'Program a robot', 'Five robots in real physics: a rover, an arm, a drone, a dog and one that balances. Write a few lines and press Run.', 'MuJoCo in the browser, models of the SO-100, Crazyflie and Go1. Step through code, plot signals, inject faults.'],
  ['bench', CircuitBoard, 'Build a circuit', 'Connect an LED, a button or a motor to an Arduino, on a table that cannot burn down.', 'Nodal analysis, Arduino C++ on a simulated Uno or ESP32, pin limits and electrical faults.'],
  ['how', Settings2, 'Look inside the parts', 'Take motors, gears, sensors and batteries apart and turn them slowly.', '19 parts with their equations, operating points, failure modes and how to measure them.'],
  ['design', Ruler, 'Design your own robot', 'Pick a motor, a battery and wheels. See if it can climb the hill, then drive it.', 'Sizing of drives and arms: torque, current, thermal reserve, grip, run time.'],
  ['repos', FileSearch, 'Check hardware code', 'Bring a project from GitHub. See which pin does what, and what will go wrong.', 'Pin tables, interrupts, timing, URDF inertias, ROS 2 graph and QoS, computed from the source.'],
  ['connect', Plug, 'Connect a real device', 'Plug in your board and watch what it measures.', 'Serial monitor and plotter, live view of an SO-101, export to MicroPython, LeRobot and cflib.'],
];

export default function Home() {
  const level = useLevel();
  const done = useDone();
  const next = useNext();
  const all = PATH.flatMap((s) => s.steps);
  const n = all.filter((s) => done[s.id]).length;
  return (
    <div className="mx-auto max-w-5xl space-y-10">
      <header>
        <h1 className="text-3xl font-bold tracking-tight sm:text-[2.6rem] sm:leading-tight">Learn robotics by doing it</h1>
        <p className="mt-3 max-w-3xl text-lg text-soft">{level === 'new' ? 'You need no robot, no tools and no experience. Start with one line of code that makes a rover move.' : 'Simulate, size, debug and check hardware and its code. The physics is MuJoCo, the numbers are in SI units, and nothing is faked.'}</p>
      </header>
      <div className="grid gap-4 lg:grid-cols-2">
      <a href={next.to} className="panel group flex items-center gap-x-5 p-5 hover:border-zinc-600">
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-lg bg-gradient-to-br from-orange-500 to-orange-700"><Sparkles size={20} aria-hidden /></span>
        <span className="min-w-0 flex-1"><span className="block text-sm text-faint">{n ? `${n} of ${all.length} steps done. Next` : 'Start here'}</span><span className="block text-lg font-semibold">{next.title}</span><span className="block text-sm text-soft">{next.text}</span></span>
        <span className="inline-flex items-center gap-2 text-sm font-medium text-brand-ink">{n ? 'Go on' : 'Begin'}<ArrowRight size={16} aria-hidden /></span>
      </a>
      <a href="#/lab/run" className="panel flex items-center gap-x-5 p-5 hover:border-zinc-600">
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-lg bg-zinc-800"><Github size={20} aria-hidden /></span>
        <span className="min-w-0 flex-1"><span className="block text-sm text-faint">{level === 'new' ? 'Or start with somebody else\'s robot' : 'Unmodified Arduino C++ on simulated pins'}</span><span className="block text-lg font-semibold">Run a real program</span><span className="block text-sm text-soft">From GitHub, or your own. See what it does and let it drive in 3D.</span></span>
        <span className="inline-flex items-center gap-2 text-sm font-medium text-brand-ink">Open<ArrowRight size={16} aria-hidden /></span>
      </a>
      </div>
      <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        {DOORS.map(([to, Icon, title, simple, deep]) => (
          <li key={to} className="flex"><a href={`#/lab/${to}`} className="panel flex w-full flex-col p-5 hover:border-zinc-600"><span className={cx('flex items-center gap-2.5 font-medium')}><Icon size={18} className="text-brand-ink" aria-hidden />{title}</span><span className="mt-2 text-sm leading-relaxed text-soft">{level === 'new' ? simple : deep}</span></a></li>))}
      </ul>
      <p className="text-sm text-faint">Built on open source: MuJoCo and three.js, robot models from MuJoCo Menagerie. Runs on your computer, also without a model key.</p>
    </div>
  );
}
