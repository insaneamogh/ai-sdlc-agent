import React, { useMemo, useRef, useState } from 'react';
import { Cpu, Lightbulb, MapPin, Pause, Play, RotateCcw, SkipForward, Wrench } from 'lucide-react';
import Stage from '../Stage';
import { Reading, Slider, useLevel } from '../common';
import { Button, Segmented, Select, Toggle, cx } from '../../coding/ui';
import { Panel } from '../../understand/parts';
import { COMPONENTS } from './components';
import { experiments, fmt } from './experiments';
import { texts } from './texts';
import { THREE, group } from './models/kit';
import { eyeFor, fitModel } from './framing';

const models = import.meta.glob(['./models/*.js', '!./models/kit.js'], { eager: true, import: 'default' });
const groups = [...new Set(COMPONENTS.map((c) => c.group))].map((name) => [name, COMPONENTS.filter((c) => c.group === name)]);
const origin = [0, 0, 0];
const defaults = (inputs) => inputs.map((i) => i.value);

function Plot({ plot, cursor, duration }) {
  const entries = Object.entries(plot.lines);
  const values = entries.flatMap(([, v]) => v);
  const low = Math.min(...values),
    high = Math.max(low + 0.01, ...values);
  const colors = ['#fb923c', '#34d399', '#60a5fa'];
  const paths = entries.map(([, v]) =>
    v
      .map(
        (y, i) =>
          `${i ? (plot.stepped ? 'H' : 'L') : 'M'}${fmt((260 * i) / Math.max(1, v.length - 1))}${i && plot.stepped ? 'V' : ' '}${fmt(6 + (64 * (high - y)) / (high - low || 1))}`
      )
      .join(' ')
  );
  return (
    <figure className="border-t border-line pt-3 text-xs text-faint">
      <figcaption className="flex flex-wrap gap-x-3 gap-y-1">
        {entries.map(([name], i) => (
          <span key={name} className="flex items-center gap-1.5 text-soft">
            <span className="h-0.5 w-3" style={{ background: colors[i] }} />
            {name}
          </span>
        ))}
      </figcaption>
      <div className="mt-1 flex gap-2">
        <div className="flex flex-col justify-between py-0.5 text-right tabular-nums">
          <span>{fmt(high, 2)}</span>
          <span>{fmt(low, 2)}</span>
        </div>
        <svg
          className="h-20 min-w-0 flex-1"
          viewBox="0 0 260 76"
          preserveAspectRatio="none"
          role="img"
          aria-label={entries.map(([name]) => name).join(', ') + ' · ' + plot.axis}
        >
          <path d="M0 6H260M0 38H260M0 70H260" stroke="#3f3f46" strokeDasharray="3 3" />
          {paths
            .map((d, i) => <path key={i} d={d} stroke={colors[i]} strokeWidth={i ? 1.2 : 2} vectorEffect="non-scaling-stroke" fill="none" />)
            .reverse()}
          {(duration || plot.marker != null) && (
            <path ref={cursor} d="M0 2V74" transform={`translate(${(plot.marker || 0) * 260} 0)`} stroke="#e4e4e7" strokeOpacity=".68" />
          )}
        </svg>
      </div>
      <p className="text-right">{plot.axis}</p>
    </figure>
  );
}

function Cutaway({ id, title, mode, data, playback, cursor, reset }) {
  const [ready, setReady] = useState(false);
  const [parts, setParts] = useState([]);
  const [picked, pick] = useState('');
  const initial = id === 'gears' ? 0 : id === 'dc' ? 85 : 54;
  const [open, setOpen] = useState(initial);
  const [paused, pause] = useState(false);
  const [calm, setCalm] = useState(false);
  const step = useRef(0),
    stageRef = useRef(null),
    live = useRef();
  const eye = eyeFor(id);
  const active = parts.find((p) => p.name === picked) || parts[0];
  live.current = { data, open: open / 100, paused, selected: active?.name, reset };
  function build(stage) {
    stageRef.current = stage;
    setCalm(stage.calm);
    const frame = group(stage.scene),
      root = group(frame);
    const pieces = [];
    function part(parent, name, detail, ...xyz) {
      const object = group(parent, ...xyz);
      stage.pick(object, name);
      pieces.push({ object, name, detail });
      return object;
    }
    const update = models[`./models/${id}.js`](root, part, mode);
    // The part buttons below these dense models double as their labels.
    const labels = id === 'gears' || id === 'dc' ? [] : pieces;
    for (const piece of labels) {
      piece.anchor = piece.object.userData.anchor || piece.object;
      piece.label = stage.label(piece.anchor, piece.name, { id: piece.name });
    }
    const fit = fitModel(frame, root, stage.camera, update);
    setParts(pieces.map(({ name, detail }) => ({ name, detail })));
    let chosen,
      previous,
      elapsed = 0,
      lastStep = step.current,
      version = reset;
    const position = new THREE.Vector3();
    let ordered = labels;
    return {
      tick(dt) {
        const current = live.current;
        if (previous !== current.data || version !== current.reset) {
          elapsed = 0;
          previous = current.data;
          version = current.reset;
        }
        if (!current.paused && !stage.calm) elapsed += dt;
        elapsed += (step.current - lastStep) * (previous.duration ? previous.duration / 48 : 0.08);
        lastStep = step.current;
        fit(previous);
        update(previous, elapsed, current.open);
        if (cursor.current && previous.duration)
          cursor.current.setAttribute('transform', `translate(${(260 * (elapsed % previous.duration)) / previous.duration} 0)`);
        const selected = current.selected || pieces[0].name;
        if (chosen !== selected) {
          stage.light(selected);
          chosen = selected;
          ordered = [...labels].sort((a, b) => Number(b.name === chosen) - Number(a.name === chosen));
        }
        const used = [];
        const width = stage.renderer.domElement.clientWidth,
          height = stage.renderer.domElement.clientHeight;
        for (const piece of ordered) {
          const { object, name, label } = piece;
          const status = object.userData.status;
          const text = status ? name + ' · ' + status : name;
          label.text(text);
          piece.anchor.getWorldPosition(position).project(stage.camera);
          const x = (position.x * width) / 2,
            y = (position.y * height) / 2,
            w = 8 + text.length * 3.2;
          const show =
            Math.abs(x) + w < width / 2 &&
            Math.abs(y) < height / 2 - 17 &&
            !used.some((p) => Math.abs(p.y - y) < 35 && Math.abs(p.x - x) < p.w + w + 10);
          label.show(show);
          if (show) used.push({ x, y, w });
        }
      },
      dispose() {
        stageRef.current = null;
      },
    };
  }
  const restart = () => {
    stageRef.current?.look(eye, origin);
    setOpen(initial);
    pick('');
    pause(false);
  };
  const priorReset = useRef(reset);
  React.useEffect(() => {
    if (priorReset.current !== reset) {
      priorReset.current = reset;
      restart();
    }
  }, [reset]);
  return (
    <div className="flex min-w-0 flex-col gap-3">
      <Stage
        onReady={setReady}
        build={build}
        onPick={pick}
        eye={eye}
        target={origin}
        floor={false}
        label={title + ' cutaway'}
        className="h-[19rem] sm:h-[24rem] xl:h-auto xl:min-h-[24rem] xl:flex-1"
      />
      <fieldset disabled={!ready} className="flex flex-wrap items-center justify-between gap-2 text-xs text-faint">
        <span>Drag to turn. Pinch or scroll to zoom.</span>
        {playback && (
          <div className="flex items-center gap-1">
            <span className="mr-1">{playback}</span>
            {!calm && (
              <Button
                kind="quiet"
                className="!p-2"
                icon={paused ? Play : Pause}
                aria-label={paused ? 'Play' : 'Pause'}
                onClick={() => pause(!paused)}
              />
            )}
            <Button
              kind="quiet"
              className="!p-2"
              icon={SkipForward}
              aria-label="Advance one step"
              onClick={() => {
                pause(true);
                step.current++;
              }}
            />
          </div>
        )}
      </fieldset>
      {active && (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-1.5">
            {parts.map(({ name }) => (
              <button
                type="button"
                key={name}
                aria-pressed={name === active.name}
                onClick={() => pick(name)}
                className={cx(
                  'rounded-md border px-2 py-1 text-xs',
                  name === active.name ? 'border-orange-500/40 bg-brand/10 text-brand-ink' : 'border-line text-soft hover:text-ink'
                )}
              >
                {name}
              </button>
            ))}
          </div>
          <p className="text-sm leading-relaxed text-soft" aria-live="polite">
            {active.detail}
          </p>
        </div>
      )}
      <fieldset disabled={!ready}><Slider label="Pull apart" min={0} max={100} unit="%" value={open} onChange={setOpen} /></fieldset>
    </div>
  );
}

function Notes({ text, data, experienced }) {
  const sections = [
    [Lightbulb, 'What it does', text.what, experienced && text.use],
    [Cpu, 'How it works', text.how, experienced && text.deep],
    [Wrench, 'What goes wrong and how you notice', text.problem, experienced && text.test],
    [MapPin, 'Where you meet it', text.where, experienced && text.spec],
  ];
  return (
    <Panel className="space-y-5">
      <div className="grid gap-5 md:grid-cols-2">{sections.slice(0, 2).map(section)}</div>
      <div className="space-y-2 border-y border-line py-5 text-sm leading-relaxed text-soft">
        <h3 className="font-medium text-ink">What the numbers mean</h3>
        <p>{text.numbers}</p>
        {experienced && (
          <pre className="whitespace-pre-wrap break-words rounded-lg bg-sunk p-3 font-mono text-xs leading-5 text-ink">{data.formula}</pre>
        )}
        <p className="text-xs leading-5 text-faint">{text.limit}</p>
      </div>
      <div className="grid gap-5 md:grid-cols-2">{sections.slice(2).map(section)}</div>
    </Panel>
  );
  function section([Icon, title, plain, extra]) {
    return (
      <section key={title} className="space-y-2 text-sm leading-relaxed text-soft">
        <h3 className="flex items-center gap-2 font-medium text-ink">
          <Icon size={15} className="shrink-0 text-brand-ink" aria-hidden />
          {title}
        </h3>
        <p>{plain}</p>
        {extra && <p>{extra}</p>}
      </section>
    );
  }
}

function Experiment({ item }) {
  const { id, title, short } = item;
  const experiment = experiments[id];
  const [mode, setMode] = useState(0),
    [fault, setFault] = useState(false),
    [reset, setReset] = useState(0);
  const inputs = (mode && experiment.alternate) || experiment.inputs;
  const [values, setValues] = useState(() => defaults(inputs));
  const data = useMemo(() => experiment.run(values, mode, fault), [experiment, values, mode, fault]);
  const cursor = useRef(null);
  const experienced = useLevel() === 'experienced';
  return (
    <article className="min-w-0 space-y-5">
      <Panel
        title={title}
        note={short}
        aside={
          <Button
            kind="quiet"
            icon={RotateCcw}
            onClick={() => {
              setMode(0);
              setFault(false);
              setValues(defaults(experiment.inputs));
              setReset((n) => n + 1);
            }}
          >
            Reset
          </Button>
        }
      >
        <div className="grid min-w-0 grid-cols-1 gap-5 xl:grid-cols-[minmax(0,1fr)_19rem]">
          <Cutaway key={id === 'gears' ? mode : id} {...{ id, title, mode, data, cursor, reset }} playback={experiment.playback} />
          <div className="min-w-0 space-y-4 border-t border-line pt-4 xl:border-l xl:border-t-0 xl:pl-5 xl:pt-0">
            {experiment.mode && (
              <Segmented
                {...experiment.mode}
                value={mode}
                onChange={(next) => {
                  if (experiment.alternate && mode !== next) setValues(defaults(next ? experiment.alternate : experiment.inputs));
                  setMode(next);
                }}
              />
            )}
            <div className="grid gap-x-6 gap-y-3 sm:grid-cols-2 xl:grid-cols-1">
              {inputs.map((input, i) => (
                <Slider key={input.label} {...input} value={values[i]} onChange={(n) => setValues(values.map((v, j) => (i === j ? n : v)))} />
              ))}
            </div>
            {experiment.fault && <Toggle label="Simulate shoot-through" checked={fault} onChange={setFault} />}
            <dl className="grid grid-cols-2 gap-3 border-t border-line pt-4 sm:grid-cols-4 xl:grid-cols-2">
              {data.readings.map(([label, value, unit]) => (
                <Reading key={label} label={label} value={typeof value === 'number' ? fmt(value, Math.abs(value) >= 100 ? 0 : Math.abs(value) >= 10 ? 1 : 2) : value} unit={unit} />
              ))}
            </dl>
            {data.warning && (
              <p role="status" className="text-sm leading-relaxed text-warn">
                {data.warning}
              </p>
            )}
            {data.plot && <Plot plot={data.plot} duration={data.duration} cursor={cursor} />}
          </div>
        </div>
      </Panel>
      <Notes data={data} experienced={experienced} text={texts[id]} />
    </article>
  );
}

export default function How({ id, onSelect }) {
  const item = COMPONENTS.find((c) => c.id === id) || COMPONENTS[0];
  return (
    <div className="grid min-w-0 grid-cols-1 items-start gap-5 lg:grid-cols-[14rem_minmax(0,1fr)]">
      <Select className="min-w-0 lg:hidden" aria-label="Component" value={item.id} onChange={(e) => onSelect(e.target.value)}>
        {groups.map(([name, items]) => (
          <optgroup label={name} key={name}>
            {items.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </optgroup>
        ))}
      </Select>
      <nav
        aria-label="How it works"
        className="panel hidden space-y-4 p-3 lg:sticky lg:top-4 lg:block lg:max-h-[calc(100dvh-2rem)] lg:overflow-y-auto"
      >
        {groups.map(([name, items]) => (
          <div key={name}>
            <h3 className="px-2.5 pb-1 text-xs text-faint">{name}</h3>
            {items.map((c) => (
              <button
                key={c.id}
                type="button"
                aria-current={c.id === item.id || undefined}
                onClick={() => onSelect(c.id)}
                className={cx(
                  'block w-full rounded-lg px-2.5 py-1.5 text-left text-sm',
                  c.id === item.id ? 'bg-zinc-800 text-ink' : 'text-soft hover:bg-sunk hover:text-ink'
                )}
              >
                {c.title}
              </button>
            ))}
          </div>
        ))}
      </nav>
      <Experiment key={item.id} item={item} />
    </div>
  );
}
