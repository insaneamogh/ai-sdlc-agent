import React from 'react';
import { CheckCircle2, Circle } from 'lucide-react';
import { cx } from '../coding/ui';
import { useLevel } from './common';
import { PATH, useNext } from './path';
import { useDone } from './progress';

const FURTHER = [
  ['Robot mathematics', 'Modern Robotics, Northwestern University', 'https://modernrobotics.northwestern.edu/', 'Free book, videos and exercises: rigid motions, kinematics, dynamics, planning.'],
  ['Robots that work together', 'ROS 2 tutorials', 'https://docs.ros.org/', 'Nodes, topics, transforms. What most robots in companies run on.'],
  ['Learning from examples', 'LeRobot, Hugging Face', 'https://github.com/huggingface/lerobot', 'Show an arm a task fifty times and train a model on it.'],
  ['Robots that see', 'MIT Robotic Manipulation', 'https://manipulation.csail.mit.edu/', 'Perception and grasping, with notebooks that run in the browser.'],
  ['Legs and balance', 'MIT Underactuated Robotics', 'https://underactuated.mit.edu/', 'Why walking works, and optimal control. Needs mathematics.'],
];

export default function LearnPath() {
  const level = useLevel();
  const done = useDone();
  const next = useNext();
  return (
    <div className="space-y-6">
      <header className="max-w-3xl"><h1 className="text-2xl font-bold tracking-tight">Learning path</h1><p className="mt-2 leading-relaxed text-soft">{level === 'new' ? 'Go from top to bottom, or pick what you like. A step is done when the robot or the circuit really does it.' : 'Skip ahead as you like: nothing is locked. The last two groups are where it gets interesting.'}</p></header>
      <ol className="space-y-4">
        {PATH.map((s, i) => {
          const n = s.steps.filter((x) => done[x.id]).length;
          return (
            <li key={s.title} className="panel grid gap-x-8 gap-y-4 p-5 lg:grid-cols-[16rem_minmax(0,1fr)]">
              <div><p className="text-xs text-faint">{n} of {s.steps.length} done</p><h2 className="mt-0.5 text-lg font-semibold">{i + 1}. {s.title}</h2><p className="mt-1 text-sm leading-relaxed text-soft">{s[level]}</p>
                {s.read.length > 0 && <p className="mt-3 text-sm text-faint">How it works: {s.read.map(([id, t], k) => <React.Fragment key={id}>{k > 0 && ', '}<a className="link" href={`#/lab/how/${id}`}>{t}</a></React.Fragment>)}</p>}</div>
              <ul className="grid content-start gap-x-4 sm:grid-cols-2">{s.steps.map((x) => <li key={x.id}><a href={x.to} className={cx('flex items-start gap-2.5 rounded-lg px-2.5 py-2 text-sm hover:bg-sunk', x === next && 'bg-sunk')}>{done[x.id] ? <CheckCircle2 size={17} className="mt-0.5 shrink-0 text-good" aria-label="Done" /> : <Circle size={17} className={cx('mt-0.5 shrink-0', x === next ? 'text-brand-ink' : 'text-faint')} aria-label="Open" />}<span className="min-w-0 flex-1">{x.title}<span className="block text-xs text-faint">{x.kind}, {x.minutes} min</span></span></a></li>)}</ul>
            </li>);
        })}
      </ol>
      <section className="panel p-5"><h2 className="text-lg font-semibold">And then</h2><p className="mt-1 text-sm text-soft">Free courses and tools that go on where this ends.</p>
        <ul className="mt-4 grid gap-x-8 gap-y-4 text-sm sm:grid-cols-2">{FURTHER.map(([topic, name, url, text]) => <li key={name}><p className="text-xs text-faint">{topic}</p><a className="link" href={url} target="_blank" rel="noreferrer">{name}</a><p className="mt-0.5 leading-relaxed text-soft">{text}</p></li>)}</ul></section>
    </div>
  );
}
