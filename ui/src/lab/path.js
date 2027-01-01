import { useDone } from './progress';
import { projects } from './bench/projects';
import { CASES, LESSONS } from './robots/lessons';

const robot = (id) => { const l = LESSONS.find((x) => x.id === id); return { id: `robot:${id}`, title: l.title, minutes: l.minutes, kind: 'Robot', to: `#/lab/robots?lesson=${id}`, text: l.tasks[l.tasks.length - 1].text }; };
const bench = (n, minutes = 10) => { const p = projects[n]; return { id: `bench:${p.id}`, title: p.title, minutes, kind: 'Bench', to: `#/lab/bench?project=${p.id}`, text: p.tasks[0].text }; };
const fault = (id) => { const c = CASES.find((x) => x.id === id); return { id: `case:${id}`, title: c.title, minutes: 10, kind: 'Fault', to: `#/lab/robots?case=${id}`, text: c.report }; };

/** From nothing to a robot of one's own. Every step is checked by the simulation. */
export const PATH = [
  { title: 'Make something move', new: 'Your first programs. Each takes a few minutes.', experienced: 'Command interface, sequencing, sensing.', steps: [robot('first-drive'), robot('loop'), robot('stop-in-time'), robot('joints'), robot('hover'), robot('walk')], read: [['dc', 'Motor'], ['servo', 'Servo'], ['ultrasonic', 'Distance sensor']] },
  { title: 'Electricity and controllers', new: 'What happens between your code and the motor: voltage, current, pins.', experienced: 'GPIO limits, PWM, ADC, interrupts, non-blocking code.', steps: [bench(0, 5), bench(1), bench(2), bench(3), bench(4), bench(5), bench(6), bench(7, 15), bench(8, 15)], read: [['bridge', 'H-bridge'], ['battery', 'Battery'], ['regulator', 'Voltage regulator']] },
  { title: 'Let the robot decide', new: 'Sensors in, decisions out. Now it reacts to the world.', experienced: 'Reactive navigation, P control, kinematics.', steps: [robot('maze'), robot('line-p'), robot('ramp'), robot('pick'), robot('hoops')], read: [['encoder', 'Encoder'], ['lidar', 'LiDAR'], ['arm', 'Arm geometry']] },
  { title: 'Control', new: 'Keep things steady: the most useful idea in all of robotics.', experienced: 'PD and state feedback on an unstable plant, damping, bandwidth, loop timing.', steps: [robot('balance'), robot('line-fast'), robot('tune'), robot('balance-push')], read: [['pid', 'PID'], ['imu', 'IMU'], ['loop', 'Loop timing']] },
  { title: 'Hard problems', new: 'Several things have to work together.', experienced: 'Error budgets, static loads, blind locomotion.', steps: [robot('load'), robot('stack'), robot('steps')], read: [['gears', 'Gears'], ['camera', 'Camera'], ['revolute', 'Joints']] },
  { title: 'Find the fault', new: 'Real robots break. Here one is broken on purpose, and the numbers tell you where.', experienced: 'Fault isolation from redundant signals. Then the electrical ones on the bench.', steps: [...CASES.map((c) => fault(c.id)), ...projects.slice(9).map((_, i) => bench(9 + i))], read: [] },
];

export const steps = PATH.flatMap((s) => s.steps);

export function nextStep(id) {
  const index = steps.findIndex((s) => s.id === id);
  return index < 0 ? undefined : steps[index + 1];
}

export function useNext() {
  const done = useDone();
  return steps.find((s) => !done[s.id]) || { title: 'Design a robot of your own', text: 'You did everything here. Time for your own machine.', to: '#/lab/design' };
}
