import { boards, pinIssue } from './boards';
import { createCircuit } from './circuit';

function fail(line, message) { throw new Error('Line ' + line + '. ' + message); }
const types = new Set('void bool boolean byte char int short long unsigned signed float double String Servo uint8_t uint16_t uint32_t int8_t int16_t int32_t size_t word'.split(' '));
const modifiers = new Set(['static', 'const', 'volatile']);
const assignment = '= += -= *= /= %= &= |= ^= <<= >>='.split(' ');
const priority = [[], [','], assignment, ['?'], ['||'], ['&&'], ['|'], ['^'], ['&'], ['==', '!='], ['<', '>', '<=', '>='], ['<<', '>>'], ['+', '-'], ['*', '/', '%']];
const precedence = new Map(priority.flatMap((ops, i) => ops.map(op => [op, i])));

function lex(code) {
  const pattern = /\s+|\/\/[^\n]*|\/\*[\s\S]*?\*\/|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])'|0[xX][\da-fA-F]+[uUlL]*|0[bB][01]+[uUlL]*|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[fFuUlL]*|[a-zA-Z_]\w*|>>=|<<=|\+\+|--|&&|\|\||<<|>>|[+*/%&|^!<>=-]=|./g;
  const tokens = [];
  let line = 1;
  code = code.replace(/^\s*#\s*include\s*[<"]([^>"]+)[>"].*$/gm, (s, name, index) => {
    if (!['Arduino.h', 'Servo.h', 'ESP32Servo.h', 'math.h', 'stdint.h'].includes(name))
      fail(code.slice(0, index).split('\n').length, 'This bench does not include ' + name + '.');
    return s.replace(/[^\n]/g, '');
  }).replace(/^[ \t]*#\s*define\s+(\w+)\s+(.+)$/gm, (_, name, value) => 'const auto ' + name + ' = ' + value.split('//')[0] + ';');
  for (const [s] of code.matchAll(pattern)) {
    if (!/^\s|^\/[/\*]/.test(s)) tokens.push({ s, line });
    line += s.split('\n').length - 1;
  }
  tokens.push({ s: '', line });
  return tokens;
}

export function parse(code) {
  const tokens = lex(code), globals = [], functions = new Map();
  let pos = 0;
  const peek = () => tokens[pos].s;
  const take = () => tokens[pos++];
  const eat = s => peek() === s && take();
  function need(s) {
    if (!eat(s)) {
      if (s === ';') fail(tokens[pos - 1]?.line || 1, 'Add a semicolon (;) after this statement.');
      fail(tokens[pos].line, 'Expected "' + s + '" here.');
    }
  }
  function name() {
    if (!/^[a-zA-Z_]\w*$/.test(peek())) fail(tokens[pos].line, 'Give this a name.');
    return take().s;
  }
  function type() {
    const mods = [];
    while (modifiers.has(peek())) mods.push(take().s);
    const words = [];
    if (eat('unsigned')) words.push('unsigned');
    else eat('signed');
    if (types.has(peek()) || peek() === 'auto') words.push(take().s);
    if (words.includes('long') || words.includes('short')) eat('int');
    return { type: words.join(' ') || 'int', constant: mods.includes('const'), static: mods.includes('static') };
  }
  function list(read, end) {
    const a = [];
    while (peek() !== end) {
      a.push(read());
      if (!eat(',')) break;
    }
    need(end);
    return a;
  }
  function expr(min = 1) {
    const { s, line } = take();
    let a;
    if (s === 'sizeof' && peek() === '(' && types.has(tokens[pos + 1].s)) {
      take(); a = { op: 'size', type: type().type, line }; need(')');
    } else if (s === '(') {
      if (types.has(peek()) && tokens[pos + 1]?.s !== '(') {
        const cast = type(); need(')');
        a = { op: 'cast', ...cast, a: expr(14), line };
      } else { a = expr(); need(')'); }
    } else if (['+', '-', '!', '~', '++', '--', 'not', 'sizeof'].includes(s)) {
      a = { op: 'prefix', s, a: expr(14), line };
    } else if (/^\d|^\.\d|^["']/.test(s)) a = { op: 'literal', s, line };
    else if (/^\w/.test(s)) a = { op: 'name', s, line };
    else fail(line, 'Expected a value or variable here.');
    while (true) {
      if (eat('[')) { a = { op: 'index', a, b: expr(), line }; need(']'); continue; }
      if (eat('.')) { a = { op: 'member', a, s: name(), line }; continue; }
      if (eat('(')) { a = { op: 'call', a, args: list(() => expr(2), ')'), line }; continue; }
      if (peek() === '++' || peek() === '--') { a = { op: 'post', a, s: take().s, line }; continue; }
      const op = peek() === 'and' ? '&&' : peek() === 'or' ? '||' : peek();
      const rank = precedence.get(op);
      if (!rank || rank < min) return a;
      take();
      if (op === '?') {
        const b = expr(); need(':');
        a = { op, a, b, c: expr(2), line };
      } else a = { op, a, b: expr(rank === 2 ? rank : rank + 1), line };
    }
  }
  function declaration(t, first, line) {
    const vars = [];
    let id = first;
    do {
      const array = !!eat('[');
      const size = array && peek() !== ']' ? expr() : null;
      if (array) need(']');
      let init;
      if (eat('=')) init = eat('{') ? list(() => expr(2), '}') : expr(2);
      vars.push({ id, array, size, init });
      if (!eat(',')) break;
      id = name();
    } while (true);
    need(';');
    return { op: 'declare', ...t, vars, line };
  }
  function condition() { need('('); const a = expr(); need(')'); return a; }
  function statement() {
    const { s: op, line } = tokens[pos];
    if (eat('{')) {
      const body = [];
      while (peek() && peek() !== '}') body.push(statement());
      need('}');
      return { op: 'block', body, line };
    }
    if (eat('if')) return { op, test: condition(), yes: statement(), no: eat('else') && statement(), line };
    if (eat('while') || eat('switch')) return { op, test: condition(), body: statement(), line };
    if (eat('case') || eat('default')) {
      const value = op === 'case' && expr(); need(':'); return { op, value, line };
    }
    if (eat('for')) {
      need('(');
      const init = statement(), test = peek() !== ';' && expr(); need(';');
      const update = peek() !== ')' && expr(); need(')');
      return { op, init, test, update, body: statement(), line };
    }
    if (eat('do')) {
      const body = statement(); need('while'); const test = condition(); need(';');
      return { op, body, test, line };
    }
    if (eat('return') || eat('break') || eat('continue')) {
      const value = op === 'return' && peek() !== ';' && expr(); need(';');
      return { op, value, line };
    }
    if ((types.has(op) && tokens[pos + 1].s !== '(') || modifiers.has(op)) return declaration(type(), name(), line);
    const value = peek() !== ';' && expr(); need(';');
    return { op: 'expression', value, line };
  }
  while (peek()) {
    if (eat(';')) continue;
    const line = tokens[pos].line;
    if (!types.has(peek()) && !modifiers.has(peek())) fail(line, 'Start with a type such as int or void.');
    const t = type(), id = name();
    if (eat('(')) {
      if (peek() === 'void' && tokens[pos + 1].s === ')') take();
      const params = list(() => {
        const param = type(), id = name(), array = !!eat('[');
        if (array) need(']');
        return { ...param, id, array };
      }, ')');
      if (!eat(';')) functions.set(id, { ...t, params, body: statement(), line });
    } else globals.push(declaration(t, id, line));
  }
  return { globals, functions };
}

const val = (v, t = 'int') => ({ v, t });
const floating = t => t === 'float' || t === 'double';
function arithmetic(board) {
  const bits = t => /8_t|char|byte|bool/.test(t) ? 8 : /16_t|short|word/.test(t) ? 16 : /32_t|long/.test(t) ? 32 : board.bits;
  const unsigned = t => /^(u|byte|word|size_t)/.test(t);
  function cast(v, t) {
    if (t === 'String') return val(String(v), t);
    if (t === 'Servo') return val(v || { angle: 90 }, t);
    if (floating(t)) return val(t === 'double' && board.bits === 32 ? +v : Math.fround(v), t);
    if (t === 'bool' || t === 'boolean') return val(+!!v, t);
    const shift = 32 - bits(t);
    return val(unsigned(t) ? (v << shift) >>> shift : (v << shift) >> shift, t);
  }
  function promote(t) {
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
    const x = str ? a.v : cast(a.v, t).v, y = str ? b.v : cast(b.v, t).v;
    if ((op === '/' || op === '%') && !y && !floating(t)) fail(line, 'Cannot divide by zero.');
    switch (op) {
      case '+': return cast(x + y, str ? 'String' : t);
      case '-': return cast(x - y, t);
      case '*': return cast(floating(t) ? x * y : Math.imul(x, y), t);
      case '/': return cast(x / y, t);
      case '%': return cast(x % y, t);
      case '<<': return cast(x << y, t);
      case '>>': return cast(unsigned(t) ? x >>> y : x >> y, t);
      case '&': return cast(x & y, t);
      case '|': return cast(x | y, t);
      case '^': return cast(x ^ y, t);
      case '==': return val(+(x === y));
      case '!=': return val(+(x !== y));
      case '<': return val(+(x < y));
      case '>': return val(+(x > y));
      case '<=': return val(+(x <= y));
      case '>=': return val(+(x >= y));
      default: fail(line, 'Unknown operator ' + op + '.');
    }
  }
  function literal(s) {
    if (/^['"]/.test(s)) {
      const text = s.slice(1, -1).replace(/\\(.)/g, (_, c) => ({ n: '\n', t: '\t', r: '\r', 0: '\0' }[c] ?? c));
      return s[0] === '"' ? val(text, 'String') : val(text.charCodeAt(0), 'char');
    }
    const radix = /^0[xb]/i.test(s);
    if (!radix && /[.ef]/i.test(s)) return cast(parseFloat(s), 'float');
    const n = /^0[0-7]+[ul]*$/i.test(s) ? parseInt(s, 8) : Number(s.replace(/[ul]+$/i, ''));
    const u = /u/i.test(s) || n >= 2 ** 31 || (radix && n >= 2 ** (board.bits - 1) && n < 2 ** board.bits && !/l/i.test(s));
    return cast(n, (u ? 'unsigned ' : '') + (/l/i.test(s) || n >= 2 ** (board.bits - +!u) ? 'long' : 'int'));
  }
  return { cast, binary, literal, bits };
}

function scope(parent) {
  const values = new Map();
  return { get: id => values.get(id) ?? parent?.get(id), set: (id, x) => values.set(id, x) };
}

function interpreter(program, runtime) {
  const { circuit } = runtime, board = circuit.model;
  const { cast, binary, literal, bits } = arithmetic(board);
  const global = scope(), statics = new Map();
  const constants = { HIGH: 1, LOW: 0, INPUT: 0, OUTPUT: 1, INPUT_PULLUP: 2, CHANGE: 1, FALLING: 2, RISING: 3,
    true: 1, false: 0, LED_BUILTIN: board === boards.uno ? 13 : 2, HEX: 16, DEC: 10, OCT: 8, BIN: 2 };
  board.analog.forEach((n, i) => { constants['A' + i] = n; });
  for (const [id, v] of Object.entries(constants)) global.set(id, { ...val(v), constant: true });
  global.set('PI', { ...val(Math.PI, 'float'), constant: true });
  runtime.get = id => global.get(id)?.v;
  let depth = 0;
  function* call(name, args, line) {
    const fn = program.functions.get(name);
    if (!fn) fail(line, 'No function named ' + name + '. Check its spelling.');
    if (++depth > 48) fail(line, 'Too many nested calls. Check your stopping condition.');
    if (fn.params.length !== args.length) fail(line, name + ' expects ' + fn.params.length + ' arguments.');
    const local = scope(global);
    fn.params.forEach((p, i) => local.set(p.id, p.array ? args[i] : cast(args[i].v, p.type)));
    const result = yield* execute(fn.body, local);
    depth--;
    return cast(result?.value?.v ?? 0, fn.type);
  }
  function* evaluate(node, env) {
    const { op, s, line } = node;
    const read = n => evaluate(n, env);
    if (op === 'literal') return literal(s);
    const bytes = t => floating(t) ? (t === 'double' && board.bits === 32 ? 8 : 4) : bits(t) / 8;
    if (op === 'size') return val(bytes(node.type), 'size_t');
    if (op === 'name') {
      const x = env.get(s);
      if (x) return x;
      if (program.functions.has(s)) return val(s, 'function');
      fail(line, 'Unknown name "' + s + '". Declare it first.');
    }
    if (op === 'call') {
      const args = [];
      for (const arg of node.args) args.push({ ...yield* read(arg) });
      const { s: id, a: object } = node.a;
      if (object) {
        if (object.s === 'Serial') return yield* runtime.builtin('Serial.' + id, args, line);
        const servo = yield* read(object);
        if (servo.t === 'Servo') return yield* runtime.builtin('Servo.' + id, args, line, servo.v);
        fail(line, 'This object has no method named ' + id + '.');
      }
      if (types.has(id)) return cast(args[0]?.v, id);
      if (program.functions.has(id)) return yield* call(id, args, line);
      return yield* runtime.builtin(id, args, line);
    }
    const a = yield* read(node.a);
    if (op === 'cast') return cast(a.v, node.type);
    if (op === 'index') {
      const i = (yield* read(node.b)).v;
      if (!Array.isArray(a.v) || !Number.isInteger(i) || i < 0 || i >= a.v.length) fail(line, 'Array index ' + i + ' is out of range.');
      return a.v[i];
    }
    if (op === '?') return yield* read(a.v ? node.b : node.c);
    if (op === '&&') return val(+(!!a.v && !!(yield* read(node.b)).v));
    if (op === '||') return val(+(!!a.v || !!(yield* read(node.b)).v));
    const store = value => {
      if (a.constant) fail(line, 'This value is constant. Remove const to change it.');
      if (!['index', 'name'].includes(node.a.op) || Array.isArray(a.v)) fail(line, 'Choose a variable to change.');
      if (typeof value.v === 'string' && value.v.length > 65536) fail(line, 'This string is too long.');
      a.v = cast(value.v, a.t).v;
      return a;
    };
    if (op === 'prefix' || op === 'post') {
      if (s === 'sizeof') return val(Array.isArray(a.v) ? a.v.length * bytes(a.v[0]?.t || 'int') : bytes(a.t), 'size_t');
      if (s === '!' || s === 'not') return val(+!a.v);
      if (s === '~') return binary('^', a, val(-1), line);
      if (s === '+' || s === '-') return binary(s, val(0), a, line);
      const was = { ...a };
      store(binary(s[0], a, val(1), line));
      return op === 'post' ? was : a;
    }
    if (op === 'member') fail(line, 'Call this method with parentheses.');
    const before = { ...a }, b = yield* read(node.b);
    if (assignment.includes(op)) return store(op === '=' ? b : binary(op.slice(0, -1), before, b, line));
    return binary(op, before, b, line);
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
        if (statics.has(v)) { env.set(v.id, statics.get(v)); continue; }
        let x;
        if (v.array) {
          const items = [];
          if (Array.isArray(v.init)) for (const item of v.init) items.push((yield* evaluate(item, env)).v);
          else if (v.init) items.push(...Array.from(String((yield* evaluate(v.init, env)).v), c => c.charCodeAt(0)), 0);
          const n = v.size ? (yield* evaluate(v.size, env)).v : items.length;
          if (!Number.isInteger(n) || n < items.length || n > 4096) fail(line, 'Choose an array size up to 4096 that fits all the values.');
          x = val(Array.from({ length: n }, (_, i) => ({ ...cast(items[i] ?? 0, node.type), constant: node.constant })), 'array');
        } else {
          const init = v.init ? yield* evaluate(v.init, env) : val(node.type === 'String' ? '' : 0);
          x = cast(init.v, node.type === 'auto' ? init.t : node.type);
        }
        x.constant = node.constant;
        env.set(v.id, x);
        if (node.static) statics.set(v, x);
      }
    } else if (op === 'if') {
      const branch = (yield* evaluate(node.test, env)).v ? node.yes : node.no;
      yield { line };
      if (branch) return yield* execute(branch, scope(env));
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
        if (body[i].op === 'case' && (yield* evaluate(body[i].value, env)).v === key) { start = i; break; }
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
      if (['return', 'break', 'continue'].includes(op)) { yield { line }; return { op, value }; }
    }
    yield { line };
  }
  function* main() {
    for (const node of program.globals) yield* execute(node, global);
    if (program.functions.has('setup')) yield* call('setup', [], 1);
    const loop = program.functions.get('loop');
    if (!loop) fail(1, 'Add a void loop() function.');
    while (true) {
      yield* call('loop', [], loop.line);
      yield { line: loop.line };
    }
  }
  return { main: main(), call };
}

const arity = new Map([
  'digitalRead analogRead delay delayMicroseconds abs sqrt sin cos random noTone digitalPinToInterrupt Serial.begin Serial.print Servo.attach Servo.write',
  'pinMode digitalWrite analogWrite pulseIn min max pow tone', 'constrain attachInterrupt', '', 'map',
].flatMap((names, i) => names.split(' ').map(id => [id, i + 1])));

// Times in the scheduler are integer microseconds. Physics receives seconds.
export function createSketch(config) {
  const circuit = createCircuit(config);
  const { model, pins, parts, memory, connected } = circuit;
  const interrupts = new Map(), pending = new Set();
  const timed = parts.some(p => ['motor', 'servo', 'capacitor'].includes(p.type));
  const runtime = {
    circuit, us: 0, line: 0, serial: '', input: '', plot: [], baud: 0, events: {},
    builtin, advance, step: () => advance(Infinity, 1), refresh,
  };
  const machine = interpreter(parse(config.code), runtime);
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
        if (runtime.us - s.high >= 10 && circuit.readings[p.id].voltage >= 4 && connected(p.id + '.GND', 'board.GND')) {
          s.start = runtime.us + 200;
          s.width = Math.round(2e6 * p.distance / 343);
        }
        s.high = null;
      }
      s.echo = runtime.us >= s.start && runtime.us < s.start + s.width;
      if (s.start > runtime.us) nextEvent = Math.min(nextEvent, s.start);
      if (s.echo) nextEvent = Math.min(nextEvent, s.start + s.width);
    }
    circuit.step(dt);
    dirty = false;
    for (const [n, irq] of interrupts) {
      const now = circuit.read(n);
      if (now !== irq.last && (irq.mode === 1 || irq.mode === (now ? 3 : 2))) pending.add(n);
      irq.last = now;
    }
  }
  function advance(us, budget = 4000, stopAt) {
    const end = runtime.us + us;
    // A frame may run out of instructions before simulated time catches up.
    for (let count = 0, slices = 0; runtime.us < end && count < budget;) {
      if (stopAt && (count + slices) % 16 === 0 && performance.now() >= stopAt) break;
      if (!handler && pending.size) {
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
      const { value, done } = task.gen.next();
      if (done) { handler = null; continue; }
      runtime.line = value.line;
      if (dirty) refresh();
      task.until = runtime.us + (value.wait ?? 100);
      count++;
    }
    return runtime;
  }
  function* builtin(name, args, line, servo) {
    const values = args.map(x => x.v);
    const [a, b, c, d, e] = values;
    const uint = x => val(x >>> 0, 'unsigned long');
    const wait = function* (us) {
      if (!Number.isFinite(us)) fail(line, 'Choose a finite wait time.');
      yield { line, wait: Math.max(0, Math.round(us)) };
    };
    function driveServo() {
      const pin = pins[servo.pin];
      if (!pin) return;
      pin.servo = servo.angle;
      pin.value = (544 + (2400 - 544) * servo.angle / 180) / 20000;
    }
    const required = arity.get(name);
    if (required && args.length < required) fail(line, name + ' needs at least ' + required + ' arguments.');
    switch (name) {
      case 'pinMode': circuit.mode(a, ['input', 'output', 'pullup'][b] || 'input'); dirty = true; break;
      case 'digitalWrite': circuit.write(a, +!!b); dirty = true; break;
      case 'analogWrite': circuit.write(a, b / 255, true); dirty = true; break;
      case 'analogRead': case 'digitalRead': {
        if (dirty) refresh();
        const pin = name === 'analogRead' && model === boards.uno && a < 6 ? a + 14 : a;
        dirty = !pins[pin];
        const result = circuit.read(a, name === 'analogRead');
        runtime.events[name] = result;
        return val(result);
      }
      case 'millis': runtime.events.millis = true; return uint(runtime.us / 1000);
      case 'micros': return uint(runtime.us);
      case 'delay': case 'delayMicroseconds':
        if (name === 'delay') runtime.events.delay = Math.max(a, runtime.events.delay || 0);
        yield* wait(a * (name === 'delay' ? 1000 : 1)); break;
      case 'pulseIn': {
        const deadline = runtime.us + (c ?? 1e6);
        const output = Object.keys(pins).find(n => pins[n].mode === 'output' && connected('board.' + n, 'board.' + a));
        const driver = pins[output];
        if (driver?.value > 0 && driver.value < 1) {
          const n = +output;
          const hz = driver.tone || (driver.servo != null ? 50 : model === boards.uno && [5, 6].includes(n) ? 980 : 490);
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
      case 'random': return val(b == null ? Math.floor(Math.random() * a) : a + Math.floor(Math.random() * Math.max(0, b - a)), 'long');
      case 'tone': case 'noTone':
        circuit.mode(a, 'output');
        if (pins[a]?.mode === 'output' && name === 'tone') Object.assign(pins[a], { value: .5, tone: b, end: c && runtime.us + c * 1000 });
        dirty = true; break;
      case 'digitalPinToInterrupt': return val(a);
      case 'attachInterrupt': {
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
      case 'Serial.read': {
        const code = runtime.input.charCodeAt(0);
        runtime.input = runtime.input.slice(1);
        return val(Number.isNaN(code) ? -1 : code);
      }
      case 'Serial.print': case 'Serial.println': {
        let text = String(a ?? '');
        if (args[0]?.t === 'char' && b == null) text = String.fromCharCode(a);
        else if (floating(args[0]?.t)) text = a.toFixed(Math.max(0, Math.min(10, b ?? 2)));
        else if (typeof a === 'number' && [2, 8, 16].includes(b)) text = a.toString(b).toUpperCase();
        else if (Array.isArray(a)) text = a.map(x => String.fromCharCode(x.v)).join('').split('\0')[0];
        runtime.serial = (runtime.serial + text).slice(-8192);
        if (name === 'Serial.println') {
          const last = runtime.serial.split('\n').at(-1).trim();
          if (last && Number.isFinite(+last)) {
            runtime.plot.push(+last);
            if (runtime.plot.length > 120) runtime.plot.shift();
          }
          runtime.serial += '\n';
        }
        return val(text.length + (name === 'Serial.println' ? 2 : 0));
      }
      case 'Servo.attach':
        circuit.mode(a, 'output');
        if (pins[a]?.mode === 'output') { servo.pin = a; driveServo(); }
        dirty = true; break;
      case 'Servo.write':
        servo.angle = Math.max(0, Math.min(180, Math.trunc(a)));
        driveServo();
        dirty = true; break;
      case 'Servo.read': return val(servo.angle);
      case 'Servo.detach':
        if (pins[servo.pin]) circuit.mode(servo.pin, 'output');
        delete servo.pin; dirty = true; break;
      default: fail(line, 'Unknown function "' + name + '". Check its spelling or library.');
    }
    return val(0);
  }
  return runtime;
}
