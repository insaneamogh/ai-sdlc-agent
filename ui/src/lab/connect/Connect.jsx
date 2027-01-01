import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Plug, Send, Unplug } from 'lucide-react';
import { Button, ErrorNote, Input, Segmented, Select } from '../../coding/ui';
import { Panel } from '../../understand/parts';
import { useLevel } from '../common';
import Plot from '../Plot';
import { loadEngine } from '../robots/engine';
import { fetchRobot, Runner } from '../robots/runner';
import { draw } from '../robots/view';
import Stage from '../Stage';
import { Answers, askPosition, canConnect, connect, readings, turnedBy } from './serial';

export default function Connect() {
  const level = useLevel();
  const [what, setWhat] = useState('board');
  return (
    <div className="space-y-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div className="max-w-3xl"><h1 className="text-2xl font-bold tracking-tight">Connect real hardware</h1><p className="mt-2 leading-relaxed text-soft">{level === 'new' ? 'Plug your board into this computer with a USB cable. You see here what it says, as text and as curves.' : 'Web Serial: a serial monitor with plotter for any board, and a read-only live view of an SO-100 or SO-101. Nothing goes over the internet.'}</p></div>
        <Segmented label="Device" value={what} onChange={setWhat} options={[{ value: 'board', label: 'Arduino, ESP32, Pico' }, { value: 'arm', label: 'SO-101 arm' }]} />
      </header>
      {!canConnect() && <ErrorNote>This browser cannot talk to USB devices. Chrome and Edge on a computer can. Safari, Firefox and phones cannot.</ErrorNote>}
      {what === 'board' ? <Board /> : <Arm />}
      <Ways />
    </div>);
}

/** Errors when a port is opened, in words that say what to do. */
const explain = (e) => (e.name === 'NotFoundError' ? '' : /open/i.test(e.message) ? 'The port could not be opened. Another program probably uses it: close the serial monitor of the Arduino IDE, then try again.' : e.message);

function useDevice() {
  const [device, setDevice] = useState(null);
  const [error, setError] = useState('');
  const held = useRef(null);
  const here = useRef(true);
  useEffect(() => { here.current = true; return () => { here.current = false; held.current?.close().catch(() => {}); }; }, []);
  const open = async (baud, onData) => { setError(''); try { const d = await connect(baud, onData, (why) => { held.current = null; setDevice(null); setError(why); }); if (!here.current) { await d.close(); return null; } held.current = d; setDevice(d); return d; } catch (e) { setError(explain(e)); return null; } };
  const close = async () => { const d = held.current; held.current = null; setDevice(null); await d?.close().catch(() => setError('The port did not close. Unplug the device before you connect again.')); };
  return { device, error, setError, open, close };
}

function Board() {
  const { device, error, setError, open, close } = useDevice();
  const [baud, setBaud] = useState(115200);
  const [lines, setLines] = useState([]);
  const [text, setText] = useState('');
  const curves = useRef(new Map());
  const box = useRef(null);
  const level = useLevel();
  const start = async () => {
    const decode = new TextDecoder();
    let rest = '';
    let fresh = [];
    const from = performance.now();
    curves.current = new Map();
    setLines([]);
    await open(baud, (data) => {
      const parts = (rest + decode.decode(data, { stream: true })).split(/\r?\n/);
      rest = parts.pop().slice(-2000);
      if (!parts.length) return;
      if (!fresh.length) setTimeout(() => { const add = fresh; fresh = []; setLines((x) => [...x, ...add].slice(-400)); }, 100); // a fast board must not redraw the page a thousand times per second
      const t = (performance.now() - from) / 1000;
      parts.forEach((line) => { fresh.push(line); readings(line).forEach(([name, v]) => { const list = curves.current.get(name) || (curves.current.size < 4 ? [] : null); if (!list) return; curves.current.set(name, list); list.push([t, v]); if (list.length > 1500) list.splice(0, 300); }); });
    });
  };
  useEffect(() => { const el = box.current; if (el && el.scrollHeight - el.scrollTop - el.clientHeight < 120) el.scrollTop = el.scrollHeight; }, [lines]);
  const odd = lines.length > 3 && lines.slice(-8).join('').replace(/[\x20-\x7e\t]/g, '').length > 12;
  const send = async (e) => { e.preventDefault(); try { await device.send(`${text}\n`); setText(''); } catch (x) { setError(x.message); } };
  return (
    <Panel title="Serial monitor and plotter" note={level === 'new' ? 'Lines like "distance: 23.5" are drawn as a curve by themselves.' : 'Draws up to four named values per line ("name: value") or a plain list of numbers.'}
      aside={<div className="flex flex-wrap items-center gap-2"><Select aria-label="Speed of the connection (baud)" className="!w-auto !py-1.5" value={baud} disabled={!!device} onChange={(e) => setBaud(Number(e.target.value))}>{[9600, 19200, 38400, 57600, 115200, 230400, 460800, 921600, 1000000].map((b) => <option key={b} value={b}>{b} baud</option>)}</Select>{device ? <Button icon={Unplug} onClick={close}>Disconnect</Button> : <Button kind="primary" icon={Plug} disabled={!canConnect()} onClick={start}>Connect</Button>}</div>}>
      <div className="space-y-4">
        <ErrorNote>{error}</ErrorNote>
        {odd && <p className="text-sm text-warn">These characters look like noise. The speed is probably wrong: choose the number that stands in Serial.begin(...).</p>}
        <pre ref={box} className="h-64 overflow-auto rounded-lg bg-sunk p-3 font-mono text-xs leading-5">{lines.length ? lines.join('\n') : <span className="text-faint">{device ? 'Connected. Waiting for the board to say something. Press its reset button if nothing comes.' : 'Not connected.'}</span>}</pre>
        <Plot curves={curves.current} />
        <form onSubmit={send} className="flex gap-2"><Input aria-label="Text to send" placeholder="Send a line to the board" value={text} disabled={!device} onChange={(e) => setText(e.target.value)} /><Button type="submit" icon={Send} disabled={!device || !text}>Send</Button></form>
      </div>
    </Panel>);
}

const JOINTS = ['base', 'shoulder', 'elbow', 'wrist', 'roll', 'gripper'];
const POSE = { base: 0, shoulder: 90, elbow: 90, wrist: 90, roll: 0, gripper: 20 };

export function armReadings(seen, zero, flip, time) {
  return Object.fromEntries(JOINTS.map((j, i) => {
    const id = i + 1;
    const reading = seen[id];
    const old = !!reading && time - reading.time >= 1000;
    const angle = !reading || old || zero?.[id] == null ? null
      : POSE[j] + (flip[j] ? -1 : 1) * turnedBy(reading.position, zero[id]);
    return [j, { ...reading, old, angle }];
  }));
}

/** The real arm moves the one on the screen. */
function Arm() {
  const { device, error, setError, open, close } = useDevice();
  const [runner, setRunner] = useState(null);
  const [seen, setSeen] = useState({});
  const [zero, setZero] = useState(null);
  const [flip, setFlip] = useState({});
  const live = useRef({});
  const now = armReadings(seen, zero, flip, performance.now());
  live.current = now;
  useEffect(() => {
    let mine = null;
    let gone = false;
    Promise.all([loadEngine(), fetchRobot('arm')]).then(([mj, source]) => { if (!gone) { mine = new Runner(mj, 'arm', source, { place: 'empty' }); setRunner(mine); } }).catch((e) => setError(e.message));
    return () => { gone = true; if (mine) { mine.gone = true; setTimeout(() => mine.free(), 0); } };
  }, [setError]);
  const build = useCallback((stage) => {
    if (!runner) return {};
    const view = draw(stage, runner);
    return { tick() {
      if (runner.gone) return;
      runner.machine.parts.forEach((p) => {
        runner.world.data.qpos[p.q] = runner.machine.inner(p, live.current[p.name].angle ?? POSE[p.name]);
      });
      runner.world.forward();
      view.update({});
    } };
  }, [runner]);
  const start = async () => {
    const answers = new Answers();
    const found = {};
    const d = await open(1000000, (data) => answers.add(data).forEach((a) => {
      found[a.id] = { position: a.position, time: performance.now() };
    }));
    if (d) d.found = found;
  };
  useEffect(() => {
    if (!device) { setSeen({}); setZero(null); setFlip({}); return; }
    let id = 0;
    const timer = setInterval(() => {
      id = (id % 6) + 1;
      device.send(askPosition(id)).catch(() => clearInterval(timer));
    }, 6);
    const refresh = setInterval(() => setSeen({ ...device.found }), 100);
    return () => { clearInterval(timer); clearInterval(refresh); };
  }, [device]);
  const fresh = JOINTS.filter(j => now[j].position != null && !now[j].old);
  const count = fresh.length;
  const calibrate = () => setZero(Object.fromEntries(fresh.map(j => [JOINTS.indexOf(j) + 1, now[j].position])));
  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,1.4fr)_minmax(18rem,1fr)]">
      <Stage build={build} again={runner} eye={[0.42, 0.36, 0.5]} target={[0, 0.1, 0.13]} label="Live view of the arm" className="h-[26rem]" />
      <Panel title="See your arm live" aside={device ? <Button icon={Unplug} onClick={close}>Disconnect</Button> : <Button kind="primary" icon={Plug} disabled={!canConnect()} onClick={start}>Connect</Button>}>
        <div className="space-y-4 text-sm">
          <ErrorNote>{error}</ErrorNote>
          <p className="leading-relaxed text-soft">Move the real arm by hand and the one on the screen follows. This page only reads the servos. It has no command to move them.</p>
          {device && <p>{count} of 6 servos answered in the last second. Unknown joints use the starting pose in the picture.</p>}
          {device && count > 0 && !zero && <><p>Match the starting pose. Raise the upper arm, point the forearm forward and the hand down.</p><Button kind="primary" onClick={calibrate}>Set this pose</Button></>}
          {device && <table className="w-full"><tbody>{JOINTS.map(j => {
            const { position, old, angle } = now[j];
            return <tr key={j} className="border-t border-line">
              <td className="py-1.5">{j}</td>
              <td className="text-right tabular-nums text-soft">{position ?? 'silent'}{old && ' (old)'}</td>
              <td className="text-right tabular-nums">{angle == null ? 'unknown' : angle.toFixed(1) + '°'}</td>
              <td className="text-right">{angle != null && <button type="button" aria-pressed={!!flip[j]} className="text-xs text-faint hover:text-ink" onClick={() => setFlip({ ...flip, [j]: !flip[j] })}>Wrong way? Flip</button>}</td>
            </tr>;
          })}</tbody></table>}
        </div>
      </Panel>
    </div>);
}

function Ways() {
  const level = useLevel();
  const rows = [
    ['Arduino Uno, Nano', 'Write and test on the bench here, download the .ino file, flash it with the Arduino IDE.', 'arduino-cli compile --upload -b arduino:avr:uno -p PORT .'],
    ['ESP32, Pico with MicroPython', 'Program a rover in the simulator, then take the two files from "On a real robot".', 'mpremote cp robot.py :   then   mpremote run main.py'],
    ['SO-100, SO-101 arm', 'LeRobot drives the servos, records demonstrations and trains on them.', 'lerobot-calibrate --robot.type=so101_follower --robot.port=PORT --robot.id=my_arm'],
    ['Robots with ROS 2', 'Look at topics, transforms and camera images live with Foxglove or RViz. Check the code with "My hardware project".', 'ros2 launch foxglove_bridge foxglove_bridge_launch.xml'],
    ['Crazyflie drone', 'Export from the simulator. The drone needs a positioning deck.', 'pip install cflib'],
  ];
  return (
    <Panel title="Ways from here to a real machine" note={level === 'new' ? 'Start with a board and an LED. It costs less than a pizza.' : undefined}>
      <ul className="divide-y divide-line text-sm">{rows.map(([name, how, command]) => <li key={name} className="grid gap-x-6 gap-y-1 py-3 first:pt-0 last:pb-0 md:grid-cols-[13rem_minmax(0,1fr)]"><p className="font-medium">{name}</p><div className="min-w-0"><p className="leading-relaxed text-soft">{how}</p>{level === 'experienced' && <code className="mt-1 block overflow-x-auto whitespace-nowrap font-mono text-xs text-orange-200">{command}</code>}</div></li>)}</ul>
      <p className="mt-4 border-t border-line pt-4 text-sm leading-relaxed text-soft"><span className="text-ink">Before anything moves: </span>wheels in the air or the arm clear of the table, a switch within reach that cuts motor power, low speed, and nobody's fingers in the gears. Lithium batteries never charge unwatched.</p>
    </Panel>);
}
