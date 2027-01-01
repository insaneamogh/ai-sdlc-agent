import { mega, pinConstants, pinIssue } from './boards';
import { createCircuit } from './circuit';
import { fail, isAssign, LIBRARIES, NUMBERS, parse } from './cpp';
import { CONSTANTS, libraries } from './libs';

export { parse };

const val = (v, t = 'int') => ({ v, t });
const CHIP = /^(PORT|PIN|DDR)[A-L]$|^(TCCR|OCR|TIMSK|ICR|TCNT|TIFR|ADCSR|ADMUX|SREG|EIMSK|EICRA|PCMSK|PCICR|WGM|COM|CS|OCIE|TOIE)\d\w*$|^(SREG|ADMUX|ADCSRA|EIMSK|EICRA|PCICR|ADPS\d)$/;
const numeric = t => NUMBERS.has(t) || /^unsigned /.test(t);
const floating = t => t === 'float' || t === 'double';
function arithmetic(board, runtime) {
  const bits = t => /64_t/.test(t) ? 64 : /8_t|char|byte|bool/.test(t) ? 8 : /16_t|short|word/.test(t) ? 16 : /32_t|long/.test(t) ? 32 : board.bits;
  const unsigned = t => /^(u|byte|word|size_t)/.test(t);
  function cast(v, t, line = runtime.line) {
    if (t === 'uint64_t' || t === 'int64_t') {
      if (typeof v === 'number') v = Math.trunc(v);
      if (!(v >= (unsigned(t) ? 0 : -(2 ** 53)) && v <= 2 ** 53))
        fail(line, 'This 64-bit result is out of range. Use ' + (unsigned(t) ? '0' : '−2^53') + ' to 2^53.');
      return val(Number(v), t);
    }
    if (floating(t)) return val(t === 'double' && board.bits === 32 ? +v : Math.fround(v), t);
    if (t === 'bool' || t === 'boolean') return val(+!!v, t);
    const shift = 32 - bits(t);
    return val(unsigned(t) ? (v << shift) >>> shift : (v << shift) >> shift, t);
  }
  function promote(t) {
    if (t === 'uint64_t' || t === 'int64_t') return t;
    if (bits(t) < board.bits || /^bool/.test(t)) return 'int';
    return (unsigned(t) ? 'unsigned ' : '') + (bits(t) > board.bits || t.includes('long') ? 'long' : 'int');
  }
  function binary(op, a, b, line) {
    if (op === ',') return b;
    const str = a.t === 'String' || b.t === 'String';
    const l = promote(a.t), r = promote(b.t);
    let t = bits(l) === bits(r) ? (unsigned(l) ? l : r) : bits(l) > bits(r) ? l : r;
    if (floating(a.t) || floating(b.t)) t = a.t === 'double' || b.t === 'double' ? 'double' : 'float';
    if (op === '<<' || op === '>>') t = l;
    // Check the exact result before converting back to Number. 2^53 + 1 would round down.
    const wide = !str && (t === 'uint64_t' || t === 'int64_t');
    const operand = v => str ? v : wide ? BigInt(v) : cast(v, t).v;
    const x = operand(a.v), y = operand(b.v);
    if (wide && (op === '<<' || op === '>>') && (y < 0 || y >= 64)) fail(line, 'Choose a shift from 0 to 63.');
    const result = v => cast(v, t, line);
    if ((op === '/' || op === '%') && !y && !floating(t)) return fail(line, 'Cannot divide by zero.');
    switch (op) {
      case '+': return str ? val(x + y, 'String') : result(x + y);
      case '-': return result(x - y);
      case '*': return result(wide || floating(t) ? x * y : Math.imul(x, y));
      case '/': return result(x / y);
      case '%': return result(x % y);
      case '<<': return result(x << y);
      case '>>': return result(!wide && unsigned(t) ? x >>> y : x >> y);
      case '&': return result(x & y);
      case '|': return result(x | y);
      case '^': return result(x ^ y);
      case '==': return val(+(x === y));
      case '!=': return val(+(x !== y));
      case '<': return val(+(x < y));
      case '>': return val(+(x > y));
      case '<=': return val(+(x <= y));
      case '>=': return val(+(x >= y));
      default: fail(line, 'Unknown operator ' + op + '.');
    }
  }
  function literal(s, line) {
    if (/^['"]/.test(s)) {
      const text = s.slice(1, -1).replace(/\\(x[\da-fA-F]{1,2}|[0-7]{1,3}|.)/g, (_, c) => ({ n: '\n', t: '\t', r: '\r', a: '\x07', b: '\b' }[c] ?? (/^x./.test(c) ? String.fromCharCode(parseInt(c.slice(1), 16)) : /^[0-7]/.test(c) ? String.fromCharCode(parseInt(c, 8)) : c)));
      return s[0] === '"' ? val(text, 'String') : val(text.charCodeAt(0), 'char');
    }
    s = s.replace(/'/g, '');
    const radix = /^0[xb]/i.test(s);
    if (!radix && /[.ef]/i.test(s)) return cast(parseFloat(s), 'float');
    const n = /^0[0-7]+[ul]*$/i.test(s) ? parseInt(s, 8) : Number(s.replace(/[ul]+$/i, ''));
    if (/ll/i.test(s) || n > 0xffffffff) {
      const digits = s.replace(/[ul]+$/i, '').replace(/^0([0-7]+)$/, '0o$1');
      return cast(BigInt(digits), /u/i.test(s) ? 'uint64_t' : 'int64_t', line);
    }
    const u = /u/i.test(s) || n >= 2 ** 31 || (radix && n >= 2 ** (board.bits - 1) && n < 2 ** board.bits && !/l/i.test(s));
    return cast(n, (u ? 'unsigned ' : '') + (/l/i.test(s) || n >= 2 ** (board.bits - +!u) ? 'long' : 'int'));
  }
  return { cast, binary, literal, bits };
}

/** Names in one block. In a method, the fields of the object stand behind the local names. */
function scope(parent, self) {
  const values = new Map();
  const it = { self: self || parent?.self, get: id => values.get(id) ?? self?.f[id] ?? parent?.get(id), own: id => values.get(id), set: (id, x) => values.set(id, x) };
  return it;
}
const chars = cells => { const a = cells.map(c => c.v); const end = a.indexOf(0); return String.fromCharCode(...(end < 0 ? a : a.slice(0, end))); };

function near(a, b) {
  if (Math.abs(a.length - b.length) > 1 || Math.max(a.length, b.length) < 4 || a === b) return false;
  if (a.length > b.length) return near(b, a);
  let i = 0;
  while (a[i] === b[i]) i++;
  if (a.slice(i + (a.length === b.length ? 1 : 0)) === b.slice(i + 1)) return true;
  return a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2);
}

function interpreter(program, runtime, loose) {
  const { circuit } = runtime, board = circuit.model;
  const math = arithmetic(board, runtime), { literal, bits } = math;
  const global = scope(), statics = new Map();
  const isClass = t => program.classes.has(t);
  const isLibrary = t => t === 'Servo' || [...program.libraries].some(l => LIBRARIES[l].includes(t));
  const stranger = t => !numeric(t) && !['auto', 'function', 'array', 'ptr'].includes(t) && !isClass(t) && !isLibrary(t);

  /** What a value says when it is printed or joined to a text. */
  function text(x, format) {
    if (!x) return '';
    if (Array.isArray(x.v)) return chars(x.v);
    if (x.t === 'ptr') return x.v ? chars(x.v.a.slice(x.v.i)) : '';
    if (x.t === 'char' && format == null) return String.fromCharCode(x.v);
    if (floating(x.t)) return Number.isFinite(x.v) ? x.v.toFixed(Math.max(0, Math.min(10, format ?? 2))) : Number.isNaN(x.v) ? 'nan' : 'inf';
    if (typeof x.v === 'number' && [2, 8, 16].includes(format)) return (x.v < 0 ? x.v >>> 0 : x.v).toString(format).toUpperCase();
    return String(x.v);
  }
  const copy = v => v?.cls ? { cls: v.cls, f: Object.fromEntries(Object.entries(v.f).map(([k, c]) => [k, dup(c)])) } : v;
  const dup = c => Array.isArray(c.v) ? { ...c, v: c.v.map(dup) } : { ...c, v: copy(c.v) };
  /** A value in a variable of type t. */
  function cast(v, t, ptr) {
    if (ptr || t === 'ptr') return val(Array.isArray(v) ? { a: v, i: 0 } : v || 0, 'ptr');
    if (t === 'function' || t === 'array') return val(v, t);
    if (t === 'String') return val(Array.isArray(v) ? chars(v) : v?.a ? chars(v.a.slice(v.i)) : String(v), t);
    if (v !== null && typeof v === 'object') return val(isClass(t) ? copy(v) : v, numeric(t) ? (Array.isArray(v) ? 'array' : v.a ? 'ptr' : v.cls || v.lib) : t);
    if (!numeric(t)) return val(v, t);
    if (typeof v === 'string') v = v.length === 1 ? v.charCodeAt(0) : 1;
    return math.cast(v, t);
  }
  const { make, call: method } = libraries(runtime, { val, cast, text });

  const constants = { HIGH: 1, LOW: 0, INPUT: 0, OUTPUT: 1, INPUT_PULLUP: 2, CHANGE: 1, FALLING: 2, RISING: 3,
    true: 1, false: 0, NULL: 0, nullptr: 0, HEX: 16, DEC: 10, OCT: 8, BIN: 2,
    ...pinConstants(board), Serial: 1, Serial1: 1, Serial2: 1, Serial3: 1 };
  for (const [id, v] of Object.entries({ ...(program.libraries.size ? CONSTANTS : {}), ...constants })) global.set(id, { ...val(v), constant: true });
  const angles = { PI: Math.PI, M_PI: Math.PI, TWO_PI: 2 * Math.PI, HALF_PI: Math.PI / 2, DEG_TO_RAD: Math.PI / 180, RAD_TO_DEG: 180 / Math.PI };
  for (const [id, v] of Object.entries(angles)) global.set(id, { ...val(v, 'float'), constant: true });
  const types = new Set([...program.types, ...Object.values(LIBRARIES).flat()]);
  const known = new Set([...program.names, ...program.functions.keys(), ...types, ...Object.keys(constants),
    ...Object.keys(angles), ...Object.keys(CONSTANTS), ...arity.keys(), 'Wire', 'SPI']);
  function unknown(kind, name, line, label = name) {
    const message = 'Unknown ' + kind + ' "' + name + '".';
    const bus = name === 'Wire' || name === 'SPI';
    if (!loose || (!program.missing.size && !bus)) {
      const hint = kind === 'name' ? ' Declare it first.' : kind === 'function' ? ' Check its spelling or library.' : '';
      fail(line, message + hint);
    }
    if (!bus && !program.missing.has(name)) {
      for (const id of kind === 'type' ? types : known) if (near(name, id)) fail(line, message + ' Did you mean ' + id + '?');
    }
    runtime.note(label + ' was skipped. ' + (bus ? 'This lab does not simulate this bus.' : 'A library is missing.'), line);
    return val(0);
  }
  runtime.get = id => global.get(id)?.v;
  runtime.names = () => program.globals.filter(g => !g.hidden).flatMap(g => g.vars.map(v => [v.id, global.get(v.id)])).filter(([, x]) => x && !x.constant);
  let depth = 0;

  /** The one of several functions with this name that fits what it is given. */
  function choose(list, args) {
    const fits = (list || []).filter(f => (args.length <= f.params.length || f.params.open) && f.params.slice(args.length).every(p => p.init));
    if (fits.length < 2) return fits[0];
    const kind = (t, ptr) => ptr ? 'ptr' : t === 'String' ? 's' : floating(t) ? 'f' : numeric(t) ? 'n' : t;
    const score = f => f.params.reduce((s, p, i) => s + (args[i] ? (p.type === args[i].t) + 2 * (kind(p.type, p.ptr) === kind(args[i].t)) : -1), 0);
    return fits.sort((a, b) => score(b) - score(a))[0];
  }
  const inherited = cls => { const all = []; for (let c = program.classes.get(cls); c && !all.includes(c); c = program.classes.get(c.base)) all.push(c); return all; };
  const find = (cls, name) => inherited(cls).map(c => c.methods.get(name)).find(Boolean);

  function* invoke(fn, args, line, self, name = 'This function') {
    if (++depth > 120) fail(line, name + '() calls itself again and again. Each call takes some of the 2 kB of memory of an Uno, until the board crashes. Use a loop.');
    const local = scope(global, self);
    for (let i = 0; i < fn.params.length; i++) {
      const p = fn.params[i];
      const x = args[i] || (p.init && (yield* evaluate(p.init, local)));
      if (!x) fail(line, name + ' expects ' + fn.params.length + ' arguments.');
      const given = x.cell || x;
      local.set(p.id || '#' + i, p.array ? cast(given.v, 'ptr') : p.ref ? given : cast(x.v, p.type === 'auto' ? x.t : p.type, p.ptr));
    }
    for (const { id, args: list } of fn.inits || []) yield* start(self, id, list, local, line);
    const result = yield* execute(fn.body, local);
    depth--;
    const out = result?.value;
    if (fn.type === 'void' || !out) return val(0);
    return fn.ref ? out : fn.type === 'auto' ? out : cast(out.v, fn.type, fn.ptr);
  }
  /** One entry of `Motor(int p) : pin(p), speed(0)`. */
  function* start(self, id, list, env, line) {
    const args = [];
    for (const a of list) args.push(yield* argument(a, env));
    if (program.classes.has(id) && id !== self.cls) { const fn = choose(program.classes.get(id).makers, args); if (fn) yield* invoke(fn, args, line, self, id); return; }
    const cell = self.f[id];
    if (!cell) fail(line, 'This class has no field named ' + id + '.');
    if (isClass(cell.t) && !args[0]?.v?.cls) cell.v = (yield* build(cell.t, args, line)).v;
    else if (isLibrary(cell.t) && !args[0]?.v?.lib) cell.v = make(cell.t, args);
    else if (args.length) cell.v = cast(args[0].v, cell.t).v;
  }
  /** A new object of a class or library. */
  function* build(type, args, line, list) {
    if (isLibrary(type)) return val(make(type, args), type);
    if (!isClass(type)) {
      unknown('type', type, line);
      return val({ lib: '?', type }, type);
    }
    const self = { cls: type, f: {} };
    const chain = inherited(type).reverse(), env = scope(global, self);
    for (const c of chain) for (const field of c.fields) {
      for (const v of field.vars) {
        const key = c.name + '::' + v.id;
        if (field.static) { if (!statics.has(key)) statics.set(key, yield* create(v, field, env)); self.f[v.id] = global.own(key) || statics.get(key); } else self.f[v.id] = yield* create(v, field, env);
      }
    }
    const own = program.classes.get(type);
    if (list && !own.makers.length) {
      const names = chain.flatMap(c => c.fields.filter(f => !f.static).flatMap(f => f.vars));
      for (let i = 0; i < list.length; i++) if (names[i]) self.f[names[i].id] = yield* create({ ...names[i], init: list[i] }, {}, env);
      return val(self, type);
    }
    const makers = [...inherited(type)].find(c => c.makers.length)?.makers;
    const fn = choose(makers, args);
    if (fn) yield* invoke(fn, args, line, self, type);
    else if (args.length && makers) fail(line, 'No constructor of ' + type + ' takes ' + args.length + ' values.');
    return val(self, type);
  }
  /** The variable that a declaration makes. */
  function* create(v, node, env, dims = v.dims) {
    const { line } = node;
    if (++runtime.made > 60000) fail(line, 'This needs more memory than the board has.');
    const items = v.init?.op === 'list' ? v.init.items : null;
    if (dims?.length) {
      let list = items;
      if (!list && v.init) { const x = yield* evaluate(v.init, env); if (Array.isArray(x.v)) return { v: x.v.map(dup), t: 'array' }; list = Array.from(text(x) + '\0', c => ({ op: 'value', x: val(c.charCodeAt(0), 'char') })); }
      const n = dims[0] ? (yield* evaluate(dims[0], env)).v : list?.length ?? 0;
      if (!Number.isInteger(n) || n < (list?.length ?? 0) || n > 4096 || (dims.length > 1 && n > 256)) fail(line, 'Choose an array size up to 4096 that fits all the values.');
      const out = [];
      for (let i = 0; i < n; i++) out.push(yield* create({ ...v, args: undefined, init: list?.[i] }, node, env, dims.slice(1)));
      return { v: out, t: 'array', constant: node.constant };
    }
    let x;
    if (!v.ptr && (isClass(v.type) || isLibrary(v.type) || stranger(v.type))) {
      const args = [];
      for (const a of v.args || (items && !(isClass(v.type) && !program.classes.get(v.type).makers.length) ? items : [])) args.push(yield* argument(a, env));
      if (v.init && !items) { const from = yield* evaluate(v.init, env); x = from.v?.cls || from.v?.lib ? cast(from.v, v.type) : yield* build(v.type, [from], line); } else x = yield* build(v.type, args, line, items);
    } else if (v.type === 'auto' && v.init) { const from = yield* evaluate(v.init, env); x = Array.isArray(from.v) ? cast(from.v, 'ptr') : val(copy(from.v), from.t); } else {
      const init = items ? (items[0] ? yield* evaluate(items[0], env) : val(0)) : v.init ? yield* evaluate(v.init, env) : v.args?.length ? yield* evaluate(v.args[0], env) : val(v.type === 'String' && !v.ptr ? '' : 0);
      if (v.ref) return init.cell || init;
      x = cast(init.v, v.type, v.ptr);
      if (v.type === 'String' && !v.ptr && init.t === 'char') x = val(text(init), 'String');
      else if (v.type === 'String' && !v.ptr && floating(init.t)) x = val(text(init), 'String');
    }
    x.constant = node.constant && !v.ptr && !v.chars;
    return x;
  }
  function* argument(node, env) { const x = yield* evaluate(node, env); return { ...x, cell: x }; }
  const point = (x, line) => { const p = x.t === 'array' ? { a: x.v, i: 0 } : x.v; if (!p?.a) fail(line, 'This pointer points at nothing.'); const cell = p.a[p.i]; if (!cell) fail(line, 'This pointer is past the end of its array.'); return cell; };

  function* evaluate(node, env) {
    const { op, s, line } = node;
    const read = n => evaluate(n, env);
    if (op === 'literal') return node.known ||= literal(s, line);
    if (op === 'value') return node.x;
    const bytes = t => t === 'ptr' ? board.bits / 8 : floating(t) ? (t === 'double' && board.bits === 32 ? 8 : 4) : bits(t) / 8;
    const size = x => Array.isArray(x.v) ? x.v.reduce((n, c) => n + size(c), 0) : x.v?.cls ? Object.values(x.v.f).reduce((n, c) => n + size(c), 0) : x.t === 'String' ? 6 : bytes(x.t);
    if (op === 'size') return val(node.ptr ? bytes('ptr') : isClass(node.type) ? size(yield* build(node.type, [], line)) : bytes(node.type), 'size_t');
    if (op === 'lambda') return val({ ...node.fn, env }, 'function');
    if (op === 'list' || op === 'array') { const from = op === 'list' ? node.items : node.a.items, out = []; for (const n of from) { const x = yield* read(n); out.push(op === 'array' ? cast(x.v, node.type) : { ...x }); } return val(out, 'array'); }
    if (op === 'given') { yield* execute(node.declare, env); return env.get(node.declare.vars[0].id); }
    if (op === 'new') {
      if (node.size) { const n = (yield* read(node.size)).v, a = []; if (!(n >= 0 && n <= 4096)) fail(line, 'Choose an array size up to 4096 that fits all the values.'); for (let i = 0; i < n; i++) a.push(yield* create({ type: node.type, ptr: node.ptr, dims: [] }, node, env)); return val({ a, i: 0 }, 'ptr'); }
      const args = []; for (const a of node.args) args.push(yield* argument(a, env));
      return val({ a: [numeric(node.type) ? cast(args[0]?.v ?? 0, node.type) : yield* build(node.type, args, line)], i: 0 }, 'ptr');
    }
    if (op === 'name') {
      if (s === 'this' && env.self) return val({ a: [val(env.self, env.self.cls)], i: 0 }, 'ptr');
      const x = (node.of && (global.own(node.of + '::' + s) || statics.get(node.of + '::' + s))) || env.get(s);
      if (x) return x;
      if (program.functions.has(s)) return val(s, 'function');
      const bin = /^B([01]{1,8})$/.exec(s);
      if (bin) return val(parseInt(bin[1], 2));
      if (loose && CHIP.test(s)) { runtime.note(s + ' is a switch inside the real chip. Setting it changes nothing here.', line); const cell = val(0, 'byte'); global.set(s, cell); return cell; }
      if (CHIP.test(s)) fail(line, s + ' is a switch inside the real chip. This lab only knows commands such as digitalWrite() and analogWrite().');
      return unknown('name', s, line);
    }
    if (op === 'address') {
      if (node.a.op === 'index') { const list = yield* read(node.a.a), i = (yield* read(node.a.b)).v; const p = list.t === 'ptr' ? list.v : { a: list.v, i: 0 }; return val({ a: p.a, i: p.i + i }, 'ptr'); }
      const x = yield* read(node.a);
      return x.t === 'function' ? x : val(x.t === 'array' ? { a: x.v, i: 0 } : { a: [x], i: 0 }, 'ptr');
    }
    if (op === 'deref') { const x = yield* read(node.a); return x.t === 'function' ? x : point(x, line); }
    if (op === 'member') {
      const x = yield* read(node.a), o = (node.arrow ? point(x, line) : x).v;
      if (o?.lib === '?') {
        runtime.note(o.type + '.' + s + ' was skipped because the library is missing.', line);
        return val(0);
      }
      if (!o?.cls) fail(line, node.s === 'length' || isLibrary(x.t) ? 'Call this method with parentheses.' : '"' + (node.a.s || 'This') + '" has no part named ' + s + '.');
      return o.f[s] || fail(line, o.cls + ' has no part named ' + s + '.');
    }
    if (op === 'call') {
      const { a: target } = node, id = target.s;
      if (target.op === 'member') {
        if (/^Serial\d?$/.test(target.a.s) && !env.own?.(target.a.s)) { const args = []; for (const a of node.args) args.push(yield* argument(a, env)); return yield* runtime.builtin('Serial.' + id, args, line); }
        if (program.libraries.has('EEPROM.h') && target.a.s === 'EEPROM') { const args = []; for (const a of node.args) args.push(yield* argument(a, env)); return memory(id, args, line); }
        if (target.a.op === 'name' && !env.get(target.a.s) && !target.a.of) {
          for (const a of node.args) yield* read(a);
          return unknown('name', target.a.s, line, target.a.s + '.' + id + '()');
        }
        const x = yield* read(target.a), args = [];
        for (const a of node.args) args.push(yield* argument(a, env));
        const held = target.arrow || (x.t === 'ptr' && x.v) ? point(x, line) : x, o = held.v;
        if (o?.cls) {
          const fn = choose(find(o.cls, id), args);
          if (fn) return yield* invoke(fn, args, line, o, id);
          if (o.f[id]?.t === 'function') return yield* apply(o.f[id].v, args, line);
          fail(line, o.cls + ' has no function ' + id + '() that takes ' + args.length + ' values.');
        }
        if (o?.lib) return yield* method(o, id, args, line);
        if (held.t === 'String') return string(held, id, args, line);
        fail(line, 'This object has no method named ' + id + '.');
      }
      const args = [];
      for (const a of node.args) args.push(yield* argument(a, env));
      if (target.op !== 'name') return yield* apply((yield* read(target)).v, args, line);
      const mine = !target.of && env.self && choose(find(env.self.cls, id), args);
      if (mine) return yield* invoke(mine, args, line, env.self, id);
      if (target.of && isClass(target.of)) { const fn = choose(find(target.of, id), args); if (fn) return yield* invoke(fn, args, line, env.self || { cls: target.of, f: {} }, id); }
      const local = env.get(id);
      if (local?.t === 'function' || local?.t === 'ptr') return yield* apply(local.t === 'ptr' ? point(local, line).v : local.v, args, line);
      if (program.functions.has(id)) return yield* call(id, args, line);
      const pgm = /^pgm_read_(byte|word|dword|float|ptr)(?:_near|_far)?$/.exec(id);
      if (pgm) {
        const x = args[0], p = x.t === 'array' ? { a: x.v, i: 0 } : x.v;
        const first = point(x, line);
        if (pgm[1] === 'ptr') return first;
        const [type, t, length] = { byte: ['Uint8', 'byte', 1], word: ['Uint16', 'word', 2],
          dword: ['Uint32', 'uint32_t', 4], float: ['Float32', 'float', 4] }[pgm[1]];
        const { bytes } = pack(val(p.a.slice(p.i, p.i + length), 'array'), line);
        if (bytes.length < length) fail(line, 'Read past the end of program memory.');
        return val(new DataView(bytes.buffer)['get' + type](0, true), t);
      }
      if (numeric(id)) return id === 'String' ? val(text(args[0], args[1]?.v), 'String') : cast(args[0]?.v ?? 0, id);
      if (isClass(id) || isLibrary(id)) return yield* build(id, args, line);
      return yield* runtime.builtin(id, args, line);
    }
    const a = yield* read(node.a);
    if (op === 'cast') return node.type === 'void' ? val(0) : cast(a.t === 'char' && node.type === 'String' ? text(a) : a.v, node.type, node.ptr && node.type !== 'String');
    if (op === 'index') {
      const i = (yield* read(node.b)).v;
      if (a.t === 'String') return {
        t: 'char', constant: a.constant,
        get v() { return a.v.charCodeAt(i) || 0; },
        set v(code) {
          if (i < 0 || i >= a.v.length) fail(line, 'String index out of range.');
          a.v = a.v.slice(0, i) + String.fromCharCode(code & 255) + a.v.slice(i + 1);
        },
      };
      const p = a.t === 'ptr' ? a.v : { a: a.v, i: 0 };
      if (!Array.isArray(p?.a) || !Number.isInteger(i) || p.i + i < 0 || p.i + i >= p.a.length) fail(line, 'Array index ' + i + ' is out of range.');
      return p.a[p.i + i];
    }
    if (op === '?') return yield* read(a.v ? node.b : node.c);
    if (op === '&&') return val(+(!!a.v && !!(yield* read(node.b)).v));
    if (op === '||') return val(+(!!a.v || !!(yield* read(node.b)).v));
    const store = value => {
      if (a.constant) fail(line, 'This value is constant. Remove const to change it.');
      if (!['index', 'name', 'member', 'deref', 'call', 'prefix'].includes(node.a.op) || Array.isArray(a.v)) fail(line, 'Choose a variable to change.');
      if (typeof value.v === 'string' && value.v.length > 65536) fail(line, 'This string is too long.');
      a.v = a.t === 'String' ? text(value) : a.t === 'ptr' ? cast(value.v, 'ptr').v : cast(value.v, a.t).v;
      return a;
    };
    const combine = (o, x, y) => {
      const p = x.t === 'array' ? cast(x.v, 'ptr') : x, q = y.t === 'array' ? cast(y.v, 'ptr') : y;
      if ((p.t === 'ptr' || q.t === 'ptr') && p.t !== 'String' && q.t !== 'String') {
        if (p.v && !q.v?.a && (o === '+' || o === '-')) return val({ a: p.v.a, i: p.v.i + (o === '+' ? q.v : -q.v) }, 'ptr');
        if (o === '-' && p.v && q.v) return val(p.v.i - q.v.i);
        const same = p.v?.a && q.v?.a ? p.v.a === q.v.a && p.v.i === q.v.i : !p.v === !q.v;
        if (o === '==' || o === '!=') return val(+(same === (o === '==')));
        if (p.v?.a && q.v?.a) return math.binary(o, val(p.v.i), val(q.v.i), line);
      }
      if (x.t === 'String' || y.t === 'String') { x = val(text(x), 'String'); y = val(text(y), 'String'); }
      return math.binary(o, x, y, line);
    };
    if (op === 'prefix' || op === 'post') {
      if (s === 'sizeof') return val(size(a), 'size_t');
      if (s === '!' || s === 'not') return val(+!a.v);
      if (s === '~') return combine('^', a, val(-1));
      if (s === '+') return { ...a };
      if (s === '-') return combine('-', val(0), a);
      const was = { ...a };
      store(combine(s[0], a, val(1)));
      return op === 'post' ? was : a;
    }
    const before = { ...a }, b = yield* read(node.b);
    if (isAssign(op)) {
      if (op === '=' && b.t === 'array' && a.v?.cls) { a.v = (yield* build(a.t, [], line, node.b.items)).v; return a; }
      return store(op === '=' ? b : combine(op.slice(0, -1), before, b));
    }
    return combine(op, before, b);
  }

  /** What a variable that holds a function does when it is called. */
  function* apply(f, args, line) {
    if (typeof f === 'string') return yield* call(f, args, line);
    if (!f?.body) fail(line, 'There is no function to call here.');
    return yield* invoke({ ...f }, args, line, f.env?.self);
  }
  function* call(name, args, line) {
    if (typeof name !== 'string') return yield* apply(name, args, line);
    const list = program.functions.get(name);
    if (!list) fail(line, 'No function named ' + name + '. Check its spelling.');
    const fn = choose(list, args);
    if (!fn) fail(line, name + ' expects ' + list[0].params.length + ' arguments.');
    return yield* invoke(fn, args, line, null, name);
  }

  // Byte operations share the board's little-endian layout.
  function pack(root, line) {
    const fields = [];
    let offset = 0;
    const align = n => { offset = Math.ceil(offset / n) * n; };
    const children = x => Array.isArray(x.v) ? x.v : x.v?.cls ? Object.values(x.v.f) : null;
    const width = t => floating(t) ? (t === 'double' && !board.avr ? 8 : 4) : bits(t) / 8;
    const alignment = x => board.avr ? 1 : children(x)?.reduce((n, c) => Math.max(n, alignment(c)), 1) ?? width(x.t);
    function visit(x) {
      const group = children(x);
      const boundary = alignment(x);
      align(boundary);
      if (group) {
        group.forEach(visit);
        align(boundary);
        return;
      }
      if (!numeric(x.t) || x.t === 'String') fail(line, 'Only numbers and groups of numbers support byte access.');
      const size = width(x.t);
      const type = (floating(x.t) ? 'Float' : /^(u|byte|word|size_t)/.test(x.t) ? 'Uint' : 'Int') + size * 8;
      fields.push({ x, offset, type: size === 8 && !floating(x.t) ? 'Big' + type : type });
      offset += size;
    }
    visit(root);
    const bytes = new Uint8Array(offset), view = new DataView(bytes.buffer);
    for (const { x, offset, type } of fields) view['set' + type](offset, type.startsWith('Big') ? BigInt(x.v) : x.v, true);
    function restore() {
      for (const { x, offset, type } of fields) x.v = math.cast(view['get' + type](offset, true), x.t, line).v;
    }
    return { bytes, restore };
  }

  let cells = new Uint8Array(board === mega ? 4096 : 1024).fill(255);
  function memory(id, args, line) {
    const at = args[0]?.v ?? 0;
    if (id === 'begin') {
      if (!board.avr && args.length) {
        if (!Number.isInteger(at) || at < 1 || at > 65536) fail(line, 'This EEPROM size is not supported.');
        const next = new Uint8Array(at).fill(255);
        next.set(cells.subarray(0, at));
        cells = next;
      }
      return val(1);
    }
    if (id === 'length') return val(cells.length);
    if (!Number.isInteger(at) || at < 0 || at >= cells.length) fail(line, 'EEPROM address out of range.');
    if (id === 'read') return val(cells[at], 'byte');
    if (id === 'write' || id === 'update') { cells[at] = args[1].v; return val(0); }
    if (id === 'put' || id === 'get') {
      const x = args[1].cell || args[1];
      const { bytes, restore } = pack(x, line);
      if (at + bytes.length > cells.length) fail(line, 'This value does not fit in EEPROM.');
      if (id === 'put') cells.set(bytes, at);
      else { bytes.set(cells.subarray(at, at + bytes.length)); restore(); }
      return x;
    }
    if (id === 'commit') return val(1);
    return fail(line, 'EEPROM has no method named ' + id + ' in this lab.');
  }

  function string(x, id, args, line) {
    const a = args.map(b => b.v), t = args.map(b => text(b)), v = x.v, S = y => val(y, 'String');
    switch (id) {
      case 'length': return val(v.length);
      case 'toCharArray': {
        const list = Array.isArray(a[0]) ? a[0] : a[0]?.a?.slice(a[0].i);
        const out = v.slice(a[2] ?? 0).slice(0, Math.max(0, a[1] - 1));
        if (!a[1]) return val(0);
        if (!list || out.length >= list.length) fail(line, 'The text does not fit in this buffer.');
        [...out, '\0'].forEach((ch, i) => { list[i].v = ch.charCodeAt(0); });
        return val(0);
      }
      case 'charAt': return val(v.charCodeAt(a[0]) || 0, 'char');
      case 'indexOf': return val(v.indexOf(t[0], a[1] || 0));
      case 'lastIndexOf': return val(v.lastIndexOf(t[0]));
      case 'substring': return S(v.substring(a[0], a[1] ?? v.length));
      case 'startsWith': return val(+v.startsWith(t[0]));
      case 'endsWith': return val(+v.endsWith(t[0]));
      case 'equals': return val(+(v === t[0]));
      case 'equalsIgnoreCase': return val(+(v.toLowerCase() === t[0].toLowerCase()));
      case 'compareTo': return val(v < t[0] ? -1 : +(v > t[0]));
      case 'toInt': return val(parseInt(v, 10) || 0, 'long');
      case 'toFloat': case 'toDouble': return val(parseFloat(v) || 0, 'float');
      case 'c_str': return S(v);
      case 'isEmpty': return val(+!v);
      case 'concat': x.v = v + t[0]; return val(1);
      case 'trim': x.v = v.trim(); return val(0);
      case 'toLowerCase': x.v = v.toLowerCase(); return val(0);
      case 'toUpperCase': x.v = v.toUpperCase(); return val(0);
      case 'replace': x.v = v.split(t[0]).join(t[1]); return val(0);
      case 'remove': x.v = v.slice(0, a[0]) + (a[1] === undefined ? '' : v.slice(a[0] + a[1])); return val(0);
      case 'setCharAt': x.v = v.slice(0, a[0]) + t[1] + v.slice(a[0] + 1); return val(0);
      case 'reserve': return val(1);
      default: return fail(line, 'A String has no method named ' + id + ' in this lab.');
    }
  }

  function* execute(node, env) {
    const { op, line } = node;
    if (op === 'block') {
      const block = scope(env);
      for (const item of node.body) {
        const out = yield* execute(item, block);
        if (out) return out;
      }
      return;
    }
    if (op === 'declare') {
      for (const v of node.vars) {
        if (node.static && env !== global && statics.has(v)) { env.set(v.id, statics.get(v)); continue; }
        const x = yield* create(v, node, env);
        env.set(v.id, x);
        if (node.static && env !== global) statics.set(v, x);
      }
      if (node.hidden) return;
    } else if (op === 'if') {
      const inside = scope(env);
      const branch = (yield* evaluate(node.test, inside)).v ? node.yes : node.no;
      yield { line };
      if (branch) return yield* execute(branch, scope(inside));
      return;
    } else if (op === 'each') {
      const over = yield* evaluate(node.over, env);
      const list = over.t === 'String' ? Array.from(over.v, c => val(c.charCodeAt(0), 'char')) : over.v;
      if (!Array.isArray(list)) fail(line, 'This loop needs an array.');
      for (const x of list) {
        const loop = scope(env);
        loop.set(node.id, node.ref ? x : node.type === 'auto' ? dup(x) : cast(x.v, node.type));
        yield { line };
        const out = yield* execute(node.body, loop);
        if (out?.op === 'return') return out;
        if (out?.op === 'break') return;
      }
      return;
    } else if (['for', 'while', 'do'].includes(op)) {
      const loop = scope(env);
      if (node.init) yield* execute(node.init, loop);
      let first = true;
      while (true) {
        const run = (op === 'do' && first) || !node.test || (yield* evaluate(node.test, loop)).v;
        yield { line };
        if (!run) return;
        first = false;
        const out = yield* execute(node.body, scope(loop));
        if (out?.op === 'return') return out;
        if (out?.op === 'break') return;
        if (node.update) { yield* evaluate(node.update, loop); yield { line }; }
      }
    } else if (op === 'switch') {
      const key = (yield* evaluate(node.test, env)).v;
      const body = node.body.body || [];
      let start = body.findIndex(x => x.op === 'default');
      for (let i = 0; i < body.length; i++) {
        if (body[i].op !== 'case') continue;
        const from = (yield* evaluate(body[i].value, env)).v;
        if (body[i].to ? key >= from && key <= (yield* evaluate(body[i].to, env)).v : from === key) { start = i; break; }
      }
      yield { line };
      const block = scope(env);
      if (start >= 0) for (const item of body.slice(start + 1)) {
        const out = yield* execute(item, block);
        if (out) return out.op === 'break' ? undefined : out;
      }
      return;
    } else {
      const value = node.value && (yield* evaluate(node.value, env));
      if (op === 'expression' && node.value?.op === 'call' && ['delay', 'delayMicroseconds'].includes(node.value.a.s)) return;
      if (['return', 'break', 'continue'].includes(op)) { yield { line }; return { op, value: value && (value.v?.cls ? { ...value } : value) }; }
    }
    yield { line };
  }
  function* main() {
    for (const node of program.globals) yield* execute(node, global);
    if (program.interrupts) runtime.note('A timer interrupt of the real chip is defined here. It does not run in this lab.', program.interrupts);
    if (program.functions.has('setup')) yield* call('setup', [], 1);
    const loop = program.functions.get('loop')?.[0];
    if (!loop) fail(1, 'Add a void loop() function.');
    while (true) {
      runtime.rounds = (runtime.rounds || 0) + 1;
      yield* call('loop', [], loop.line);
      yield { line: loop.line };
    }
  }
  return { main: main(), call, text, cast, pack, program, unknown };
}

const arity = new Map([
  'Serial.println Serial.write Serial.available Serial.end Serial.flush Serial.setDebugOutput Serial.setTimeout Serial.availableForWrite Serial.peek Serial.read Serial.readString Serial.readStringUntil Serial.parseInt Serial.parseFloat Serial.readBytes Serial.readBytesUntil Serial.printf ' +
  'analogWriteFreq millis micros floor ceil round tan atan asin acos atan2 exp log log10 hypot fabs fabsf sqrtf fmod fmin fmax fmap sq square isnan random randomSeed srand analogReference yield analogWriteFrequency analogWriteRange _BV sbi cbi analogSetAttenuation wdt_reset rand bitRead bit bitSet bitClear bitWrite lowByte highByte F PSTR FPSTR atoi atol atof strlen strcmp strcasecmp strncmp strstr strcpy strcat sprintf snprintf memset itoa dtostrf isDigit isdigit isAlpha isalpha isSpace isspace toupper toUpperCase tolower toLowerCase noInterrupts cli interrupts sei detachInterrupt pulseInLong shiftOut',
  'digitalRead analogRead delay delayMicroseconds abs sqrt sin cos noTone digitalPinToInterrupt Serial.begin Serial.print Servo.attach Servo.write Servo.writeMicroseconds analogReadResolution analogWriteResolution',
  'pinMode digitalWrite analogWrite pulseIn min max pow tone ledcAttachPin ledcWrite', 'constrain attachInterrupt ledcSetup ledcAttach', '', 'map',
].flatMap((names, i) => names.split(' ').map(id => [id, i])));

// Times in the scheduler are integer microseconds. Physics receives seconds.
export function createSketch(config) {
  const circuit = config.circuit || createCircuit(config);
  const cost = config.cost ?? 100; // microseconds one statement takes
  const { model, pins, parts, memory, connected } = circuit;
  const interrupts = new Map(), pending = new Set();
  let enabled = true;
  const irqPins = model.interrupts;
  const interruptPin = id => irqPins?.[id] ?? id;
  const fixed = model.avr && (!config.loose || /^(uno|nano|mega|atmega328p?|atmega2560)$/i.test(config.chip));
  let adc = model.adc, pwm;
  const resolutions = new Map(), channels = new Map(), attached = new Map();
  const timed = parts.some(p => ['motor', 'servo', 'capacitor'].includes(p.type));
  const runtime = {
    circuit, us: 0, line: 0, serial: '', input: '', plot: [], baud: 0, events: {}, screens: [], made: 0, notes: new Map(),
    note(text, line) {
      const key = runtime.notes.has(text) && runtime.notes.get(text) !== line ? text + ' (line ' + line + ')' : text;
      runtime.notes.set(key, line);
    },
    builtin, advance, step: () => advance(Infinity, 1), refresh,
  };
  const machine = interpreter(parse(config.code, { files: config.files, board: model === mega ? 'mega' : model.avr ? 'uno' : 'esp32', loose: config.loose }), runtime, config.loose);
  const { text } = machine;
  circuit.clock = () => runtime.us;
  const main = { gen: machine.main, until: 0 };
  let handler, dirty = false, nextEvent = Infinity;
  const pinOf = terminal => Object.keys(pins).find(n => connected('board.' + n, terminal));
  function refresh(dt = 0) {
    nextEvent = Infinity;
    for (const [n, pin] of Object.entries(pins)) if (pin.end) {
      if (runtime.us >= pin.end) circuit.write(+n, 0);
      else nextEvent = Math.min(nextEvent, pin.end);
    }
    for (const p of parts) {
      if (p.type !== 'sonar') continue;
      const s = memory[p.id], trigger = pins[pinOf(p.id + '.trig')];
      if (trigger?.value && s.high == null) s.high = runtime.us;
      if (!trigger?.value && s.high != null) {
        if (runtime.us - s.high >= 10 && circuit.readings[p.id]?.voltage >= 4 && connected(p.id + '.GND', 'board.GND')) {
          s.start = runtime.us + 200;
          s.width = Math.round(2e6 * p.distance / 343);
        }
        s.high = null;
      }
      s.echo = runtime.us >= s.start && runtime.us < s.start + s.width;
      if (s.start > runtime.us) nextEvent = Math.min(nextEvent, s.start);
      if (s.echo) nextEvent = Math.min(nextEvent, s.start + s.width);
    }
    if (circuit.next) nextEvent = Math.min(nextEvent, circuit.next(runtime.us));
    circuit.step(dt);
    dirty = false;
    for (const [n, irq] of interrupts) {
      const now = circuit.read(n);
      if (now !== irq.last && (irq.mode === 1 || irq.mode === (now ? 3 : 2))) pending.add(n);
      irq.last = now;
    }
  }
  function advance(us, budget = 4000, stopAt) {
    if (interrupts.size) refresh();
    const end = runtime.us + us;
    // A frame may run out of instructions before simulated time catches up.
    for (let count = 0, slices = 0; runtime.us < end && count < budget;) {
      if (stopAt && (count + slices) % 16 === 0 && performance.now() >= stopAt) break;
      if (enabled && !handler && pending.size) {
        const n = pending.values().next().value;
        pending.delete(n);
        handler = { gen: machine.call(interrupts.get(n).fn, [], runtime.line), until: runtime.us };
        runtime.events.interrupts = (runtime.events.interrupts || 0) + 1;
      }
      const task = handler || main;
      if (task.until > runtime.us) {
        const dt = Math.min(task.until, end, nextEvent, runtime.us + (timed ? 5000 : Infinity)) - runtime.us;
        runtime.us += dt;
        if (timed || runtime.us >= nextEvent) refresh(dt / 1e6);
        if (++slices >= 4096) break;
        continue;
      }
      runtime.made = 0;
      const { value, done } = task.gen.next();
      if (done && task === main) throw new Error('The program has ended.');
      if (done) { handler = null; continue; }
      runtime.line = value.line;
      if (dirty) refresh();
      task.until = runtime.us + (value.wait ?? cost);
      count++;
    }
    return runtime;
  }
  /** printf */
  function format(args) {
    let i = 0;
    return text(args[0]).replace(/%([-+0 #]*)(\d+)?(?:\.(\d+))?(?:hh|h|ll|l|z)?([diuxXcsfeg%])/g, (all, flags, wide, exact, kind) => {
      if (kind === '%') return '%';
      const x = args[++i];
      if (!x) return '';
      let out = kind === 'c' ? String.fromCharCode(x.v) : kind === 's' ? text(x) : 'feg'.includes(kind) ? Number(x.v).toFixed(exact ?? 6) : 'xX'.includes(kind) ? (x.v >>> 0).toString(16) : String(Math.trunc(x.v));
      if (kind === 'X') out = out.toUpperCase();
      return flags.includes('-') ? out.padEnd(wide || 0) : out.padStart(wide || 0, flags.includes('0') && kind !== 's' ? '0' : ' ');
    });
  }
  function* builtin(name, args, line, servo) {
    const values = args.map(x => x.v);
    let [a, b, c, d, e] = values;
    const uint = x => val(x >>> 0, 'unsigned long');
    const wait = function* (us) {
      if (!Number.isFinite(us)) fail(line, 'Choose a finite wait time.');
      yield { line, wait: Math.max(0, Math.round(us)) };
    };
    function driveServo() {
      const pin = pins[servo.pin];
      if (!pin) return;
      pin.servo = servo.angle;
      pin.pulse = servo.pulse;
      pin.value = servo.pulse / 20000;
    }
    const required = arity.get(name);
    if (required && args.length < required) fail(line, name + ' needs at least ' + required + ' arguments.');
    switch (name) {
      case 'pinMode': circuit.mode(a, ['input', 'output', 'pullup'][b] || 'input'); dirty = true; break;
      case 'digitalWrite': circuit.write(a, +!!b); dirty = true; if (circuit.next) refresh(); break;
      case 'analogWriteFreq':
        if (fixed) fail(line, 'Changing the PWM frequency is not supported on this board.');
        runtime.note('The lab uses average power and skips analogWriteFreq().', line);
        break;
      case 'analogReadResolution': case 'analogWriteResolution': {
        const bits = b ?? a;
        if (fixed || !Number.isInteger(bits) || bits < 1 || bits > 16) fail(line, 'This resolution is not supported.');
        if (name === 'analogReadResolution') adc = bits;
        else if (b == null) pwm = bits;
        else resolutions.set(a, bits);
        break;
      }
      case 'analogWrite': {
        const bits = resolutions.get(a) ?? pwm;
        circuit.write(a, model.avr && !bits ? (b & 255) / 255 : b / (2 ** (bits ?? 8) - 1), true);
        dirty = true; break;
      }
      case 'ledcSetup': case 'ledcAttach': {
        if (model.avr || !(b > 0) || !Number.isInteger(c) || c < 1 || c > 20 || b * 2 ** c > 80000000)
          fail(line, 'This PWM frequency or resolution is not supported.');
        const setup = { hz: b, bits: c };
        if (name === 'ledcSetup') {
          if (!Number.isInteger(a) || a < 0 || a > 15) fail(line, 'Choose LEDC channel 0 to 15.');
          channels.set(a, setup);
          return val(b, 'double');
        }
        attached.set(a, setup);
        circuit.mode(a, 'output'); dirty = true;
        return val(+(pins[a]?.mode === 'output'));
      }
      case 'ledcAttachPin':
        if (!channels.has(b)) fail(line, 'Set up this LEDC channel first.');
        attached.set(a, { channel: b });
        circuit.mode(a, 'output'); dirty = true; break;
      case 'ledcWrite': {
        const targets = [...attached].filter(([pin, setup]) => setup.channel == null ? pin === a : setup.channel === a);
        if (!targets.length) fail(line, 'Attach a pin to LEDC first.');
        for (const [pin, setup] of targets) {
          const { bits, hz } = channels.get(setup.channel) ?? setup;
          circuit.write(pin, b / (2 ** bits - 1), true);
          if (pins[pin]?.mode === 'output') pins[pin].hz = hz;
        }
        dirty = true; return val(1);
      }
      case 'analogRead': case 'digitalRead': {
        if (dirty) refresh();
        const pin = name === 'analogRead' && model.avr && a < model.analog.length ? model.analog[0] + a : a;
        dirty = !pins[pin];
        if (circuit.solved === false) fail(line, 'No consistent circuit solution. Check the wiring.');
        const result = circuit.read(a, name === 'analogRead', adc);
        runtime.events[name] = result;
        return val(result);
      }
      case 'millis': runtime.events.millis = true; return uint(runtime.us / 1000);
      case 'micros': return uint(runtime.us);
      case 'delay': case 'delayMicroseconds':
        a = name === 'delay' ? a >>> 0 : machine.cast(a, 'unsigned int').v;
        if (name === 'delay') runtime.events.delay = Math.max(a, runtime.events.delay || 0);
        yield* wait(a * (name === 'delay' ? 1000 : 1)); break;
      case 'pulseIn': {
        const deadline = runtime.us + (c ?? 1e6);
        const output = Object.keys(pins).find(n => pins[n].mode === 'output' && connected('board.' + n, 'board.' + a));
        const driver = pins[output];
        if (driver?.value > 0 && driver.value < 1) {
          const n = +output;
          const hz = driver.tone || driver.hz || (driver.servo != null ? 50 : model.avr && [5, 6].includes(n) ? 980 : 490);
          const period = 1e6 / hz;
          const width = period * (b ? driver.value : 1 - driver.value);
          const phase = b ? 0 : period * driver.value;
          const remaining = period - ((runtime.us - phase + period) % period);
          const duration = remaining + width;
          yield* wait(Math.min(duration, deadline - runtime.us));
          return uint(duration > (c ?? 1e6) ? 0 : Math.round(width));
        }
        const level = () => circuit.read(a) === +!!b;
        if (dirty) refresh();
        let start;
        for (const high of [true, false, true]) {
          while (level() === high) {
            if (runtime.us >= deadline) return uint(0);
            yield* wait(Math.min(deadline, nextEvent, runtime.us + (timed ? 1000 : Infinity)) - runtime.us);
          }
          if (!high) start = runtime.us;
        }
        return uint(runtime.us - start);
      }
      case 'map':
        if (c === b) fail(line, 'The input range needs two different ends.');
        return val((Math.trunc(Math.imul(a - b, e - d) / (c - b)) + d) | 0, 'long');
      case 'constrain': return val(Math.min(c, Math.max(b, a)), args[0].t);
      case 'min': case 'max': case 'abs': case 'sqrt': case 'pow': case 'sin': case 'cos':
        return val(Math[name](...values), ['min', 'max', 'abs'].includes(name) ? args[0].t : 'float');
      case 'floor': case 'ceil': case 'round': case 'tan': case 'atan': case 'asin': case 'acos': case 'atan2': case 'exp': case 'log': case 'log10': case 'hypot': case 'fabs': case 'fabsf': case 'sqrtf': case 'fmod': case 'fmin': case 'fmax': case 'fmap': {
        const f = { fabs: Math.abs, fabsf: Math.abs, sqrtf: Math.sqrt, fmod: (x, y) => x % y, fmin: Math.min, fmax: Math.max }[name] || Math[name];
        return val(f(...values), name === 'round' ? 'long' : 'double');
      }
      case 'sq': case 'square': return val(a * a, args[0].t === 'int' ? 'long' : args[0].t);
      case 'isnan': return val(+Number.isNaN(a));
      case 'random': return val(b == null ? Math.floor(Math.random() * a) : a + Math.floor(Math.random() * Math.max(0, b - a)), 'long');
      case 'randomSeed': case 'srand': case 'analogReference': case 'yield': case 'analogWriteFrequency': case 'analogWriteRange': case '_BV': case 'sbi': case 'cbi': case 'analogSetAttenuation': case 'wdt_reset': break;
      case 'rand': return val(Math.floor(Math.random() * 32768));
      case 'bitRead': return val((a >> b) & 1);
      case 'bit': return val(1 << a);
      case 'bitSet': case 'bitClear': case 'bitWrite': { const into = args[0].cell || args[0]; const on = name === 'bitWrite' ? c : name === 'bitSet'; into.v = machine.cast(on ? into.v | (1 << b) : into.v & ~(1 << b), into.t).v; break; }
      case 'lowByte': return val(a & 255, 'byte');
      case 'highByte': return val((a >> 8) & 255, 'byte');
      case 'F': case 'PSTR': case 'FPSTR': return args[0];
      case 'atoi': case 'atol': return val(parseInt(text(args[0]), 10) || 0, name === 'atoi' ? 'int' : 'long');
      case 'atof': return val(parseFloat(text(args[0])) || 0, 'double');
      case 'strlen': return val(text(args[0]).length);
      case 'strcmp': case 'strcasecmp': case 'strncmp': { let [x, y] = [text(args[0]), text(args[1])]; if (name === 'strcasecmp') [x, y] = [x.toLowerCase(), y.toLowerCase()]; if (name === 'strncmp') [x, y] = [x.slice(0, c), y.slice(0, c)]; return val(x < y ? -1 : +(x > y)); }
      case 'strstr': return val(+text(args[0]).includes(text(args[1])));
      case 'strcpy': case 'strcat': case 'sprintf': case 'snprintf': case 'memset': case 'itoa': case 'dtostrf': {
        const [into, from] = name === 'itoa' ? [args[1], null] : name === 'dtostrf' ? [args[3], null] : [args[0], null];
        const list = Array.isArray(into.v) ? into.v : into.v?.a?.slice(into.v.i);
        if (!list) fail(line, name + '() needs an array of char to write into.');
        if (name === 'memset') {
          const data = machine.pack(val(list, 'array'), line);
          if (c < 0 || c > data.bytes.length) fail(line, 'memset exceeds the buffer.');
          data.bytes.fill(b, 0, c);
          data.restore();
          return into;
        }
        const s = name === 'strcpy' ? text(args[1]) : name === 'strcat' ? text(args[0]) + text(args[1]) : name === 'itoa' ? a.toString(c || 10) : name === 'dtostrf' ? a.toFixed(c).padStart(b) : format(name === 'sprintf' ? args.slice(1) : args.slice(2));
        if (name === 'snprintf') {
          if (b < 0 || Math.min(b, s.length + 1) > list.length) fail(line, 'snprintf exceeds the buffer.');
          if (b) [...s.slice(0, b - 1), '\0'].forEach((ch, i) => { list[i].v = ch.charCodeAt(0); });
          return val(s.length);
        }
        if (s.length >= list.length) fail(line, 'The text "' + s.slice(0, 40) + '" does not fit into this array of ' + list.length + '.');
        [...s, '\0'].forEach((ch, i) => { list[i].v = ch.charCodeAt(0); });
        return val(s.length);
      }
      case 'isDigit': case 'isdigit': return val(+/\d/.test(String.fromCharCode(a)));
      case 'isAlpha': case 'isalpha': return val(+/[a-z]/i.test(String.fromCharCode(a)));
      case 'isSpace': case 'isspace': return val(+/\s/.test(String.fromCharCode(a)));
      case 'toupper': case 'toUpperCase': return val(String.fromCharCode(a).toUpperCase().charCodeAt(0), 'char');
      case 'tolower': case 'toLowerCase': return val(String.fromCharCode(a).toLowerCase().charCodeAt(0), 'char');
      case 'noInterrupts': case 'cli': enabled = false; break;
      case 'interrupts': case 'sei': enabled = true; break;
      case 'detachInterrupt':
        interrupts.delete(interruptPin(a)); pending.delete(interruptPin(a)); break;
      case 'pulseInLong': return yield* builtin('pulseIn', args, line);
      case 'shiftOut': break;
      case 'tone': case 'noTone':
        circuit.mode(a, 'output');
        if (pins[a]?.mode === 'output' && name === 'tone') Object.assign(pins[a], { value: .5, tone: b, end: c && runtime.us + c * 1000 });
        dirty = true; break;
      case 'digitalPinToInterrupt': return val(irqPins ? irqPins.indexOf(a) : a);
      case 'attachInterrupt': {
        a = interruptPin(a);
        const issue = pinIssue(model, a, 'interrupt');
        if (issue) circuit.warn('Pin ' + a + '. ' + issue);
        else {
          if (dirty) refresh();
          interrupts.set(a, { fn: b, mode: c, last: circuit.read(a) });
        }
        dirty = true; break;
      }
      case 'Serial.begin': runtime.baud = a; break;
      case 'Serial.available': return val(runtime.input.length);
      case 'Serial.end': case 'Serial.flush': case 'Serial.setDebugOutput': break;
      case 'Serial.setTimeout': runtime.patience = a; break;
      case 'Serial.availableForWrite': return val(63);
      case 'Serial.peek': case 'Serial.read': {
        const code = runtime.input.charCodeAt(0);
        if (name === 'Serial.read') runtime.input = runtime.input.slice(1);
        return val(Number.isNaN(code) ? -1 : code & 255);
      }
      case 'Serial.readString': case 'Serial.readStringUntil': case 'Serial.parseInt': case 'Serial.parseFloat': case 'Serial.readBytes': case 'Serial.readBytesUntil': {
        // Like the real ones, these wait up to a second for more, unless they find where to stop.
        const number = name.startsWith('Serial.parse'), until = name === 'Serial.readStringUntil' ? String.fromCharCode(a) : name === 'Serial.readBytesUntil' ? String.fromCharCode(a) : null;
        const most = name === 'Serial.readBytes' ? b : name === 'Serial.readBytesUntil' ? c : Infinity;
        let got = '', last = runtime.us;
        while (runtime.us - last < (runtime.patience ?? 1000) * 1000 && got.length < most) {
          const next = runtime.input[0];
          if (next === undefined) { yield { line, wait: 1000 }; continue; }
          last = runtime.us;
          if (number && !/[\d.-]/.test(next)) { if (/\d/.test(got)) break; got = ''; runtime.input = runtime.input.slice(1); continue; }
          runtime.input = runtime.input.slice(1);
          if (next === until) break;
          got += next;
        }
        if (name.startsWith('Serial.readBytes')) { const into = args[name === 'Serial.readBytes' ? 0 : 1]; const list = Array.isArray(into.v) ? into.v : into.v?.a || []; [...got].forEach((ch, i) => { if (list[i]) list[i].v = ch.charCodeAt(0); }); return val(got.length); }
        return number ? val(parseFloat(got) || 0, name === 'Serial.parseInt' ? 'long' : 'float') : val(got, 'String');
      }
      case 'Serial.printf': case 'Serial.print': case 'Serial.println': case 'Serial.write': {
        const said = name === 'Serial.printf' ? format(args) : name === 'Serial.write' && typeof a === 'number' ? String.fromCharCode(a) : text(args[0], b);
        runtime.serial = (runtime.serial + said).slice(-8192);
        if (name === 'Serial.println') {
          const last = runtime.serial.split('\n').at(-1).trim();
          if (last && Number.isFinite(+last)) {
            runtime.plot.push(+last);
            if (runtime.plot.length > 120) runtime.plot.shift();
          }
          runtime.serial += '\n';
        }
        return val(said.length + (name === 'Serial.println' ? 2 : 0));
      }
      case 'Servo.attach':
        servo.min = b ?? 544;
        servo.max = c ?? 2400;
        if (args.length === 2) fail(line, 'Give both the minimum and maximum pulse widths.');
        if (servo.min >= servo.max) fail(line, 'Servo minimum must be below maximum.');
        circuit.mode(a, 'output');
        if (pins[a]?.mode === 'output') { servo.pin = a; driveServo(); }
        dirty = true; break;
      case 'Servo.write': case 'Servo.writeMicroseconds': {
        const { min, max } = servo;
        if (name === 'Servo.write' && a < 544) a = min + Math.trunc(Math.max(0, Math.min(180, Math.trunc(a))) * (max - min) / 180);
        servo.pulse = Math.max(min, Math.min(max, Math.trunc(a)));
        servo.angle = Math.round((servo.pulse - min) * 180 / (max - min));
        driveServo();
        dirty = true; break;
      }
      case 'Servo.readMicroseconds': return val(servo.pulse);
      case 'Servo.read': return val(servo.angle);
      case 'Servo.detach':
        if (pins[servo.pin]) circuit.mode(servo.pin, 'input');
        delete servo.pin; dirty = true; break;
      default:
        return machine.unknown('function', name, line);
    }
    return val(0);
  }
  runtime.program = machine.program;
  return runtime;
}
