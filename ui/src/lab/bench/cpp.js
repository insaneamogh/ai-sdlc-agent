/**
 * Reads the C++ that people write for Arduino boards into a tree: macros, #if, structs, classes, references, pointers, enums.
 * Not a compiler. What it does not know, it names with its line instead of guessing.
 */

const FILE = 1e6; // lines of the second file are 1000001, 1000002 ...
let titles = [];
/** 'Line 12' or 'motor.h, line 12'. */
export const where = (line, files = titles) => ({
  file: files[Math.floor(line / FILE)] || files[0], line: line % FILE,
});
export function fail(line, message) {
  const at = where(line);
  const e = new Error(`${Math.floor(line / FILE) ? `${at.file}, line` : 'Line'} ${at.line}. ${message}`);
  e.line = Math.floor(line / FILE) ? 0 : at.line;
  e.file = Math.floor(line / FILE) ? at.file : '';
  throw e;
}

export const NUMBERS = new Set('void bool boolean byte char int short long unsigned signed float double String uint8_t uint16_t uint32_t uint64_t int8_t int16_t int32_t int64_t size_t word intptr_t uintptr_t'.split(' '));
const MODIFIERS = new Set(['static', 'const', 'volatile', 'constexpr', 'inline', 'extern', 'register', 'virtual', 'explicit', 'mutable', 'PROGMEM', 'IRAM_ATTR', 'ICACHE_RAM_ATTR', 'friend', 'typename']);
const KEYWORDS = new Set(['return', 'if', 'else', 'for', 'while', 'do', 'switch', 'case', 'default', 'break', 'continue', 'new', 'delete', 'goto', 'sizeof', 'this', 'true', 'false', 'public', 'private', 'protected', 'operator', 'template', 'using', 'namespace', 'typedef', 'struct', 'class', 'enum', 'union', 'not', 'and', 'or']);
const ASSIGN = '= += -= *= /= %= &= |= ^= <<= >>='.split(' ');
const RANKS = new Map([[], [','], ASSIGN, ['?'], ['||'], ['&&'], ['|'], ['^'], ['&'], ['==', '!='], ['<', '>', '<=', '>='], ['<<', '>>'], ['+', '-'], ['*', '/', '%']].flatMap((ops, i) => ops.map((op) => [op, i])));
export const isAssign = (op) => ASSIGN.includes(op);

/** Library header -> the types it brings, for the libraries this lab has. */
export const LIBRARIES = {
  'Servo.h': ['Servo'], 'ESP32Servo.h': ['Servo'], 'NewPing.h': ['NewPing'], 'Ultrasonic.h': ['Ultrasonic'], 'HCSR04.h': ['HCSR04', 'UltraSonicDistanceSensor'], 'AFMotor.h': ['AF_DCMotor'], 'LiquidCrystal.h': ['LiquidCrystal'], 'LiquidCrystal_I2C.h': ['LiquidCrystal_I2C'],
  'SoftwareSerial.h': ['SoftwareSerial'], 'EEPROM.h': [], 'DHT.h': ['DHT'], 'PID_v1.h': ['PID'], 'QTRSensors.h': ['QTRSensors', 'QTRSensorsRC', 'QTRSensorsAnalog'], 'BluetoothSerial.h': ['BluetoothSerial'], 'Button.h': ['Button'], 'ezButton.h': ['ezButton'],
};
const PLAIN = /^(Arduino|WProgram|math|cmath|stdint|cstdint|stdio|stdlib|string|cstring|stdbool|stddef|limits|float|pgmspace|avr\/(io|pgmspace|interrupt)|util\/delay|Print|WString|pins_arduino)(\.h)?$/;

const TOKEN = /\s+|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])+'|0[xX][\da-fA-F']+[uUlL]*|0[bB][01']+[uUlL]*|(?:\d[\d']*\.?\d*|\.\d+)(?:[eE][+-]?\d+)?[fFuUlL]*|[a-zA-Z_]\w*|>>=|<<=|\.\.\.|->|::|\+\+|--|&&|\|\||<<|>>|##|[+*/%&|^!<>=-]=|[^]/g;

/** Comments become blanks, so that lines stay where they are. */
const bare = (code) => code.replace(/"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\/\/[^\n]*|\/\*[^]*?(?:\*\/|$)/g, (s) => (s[0] === '/' ? s.replace(/[^\n]/g, ' ') : s)).replace(/\[\[[\w:]+\]\]/g, (s) => ' '.repeat(s.length));

function lex(text, line) {
  const out = [];
  for (const [s] of text.matchAll(TOKEN)) { if (!/^\s/.test(s)) out.push({ s, line }); line += s.split('\n').length - 1; }
  return out;
}

/**
 * Text -> tokens, with every macro and #if carried out as a compiler would.
 * options: { files: { name: text }, board: 'uno' | 'mega' | 'esp32', loose }. loose: an unknown library is noted, not refused.
 */
function prepare(code, { files = {}, board = 'uno', loose = false, skip = new Map() }) {
  titles = ['the program'];
  const macros = new Map();
  const define = (name, body, params) => macros.set(name, { body: lex(body, 0), params });
  define('ARDUINO', '10819');
  define('__cplusplus', '201703L');
  define('__attribute__', '', ['x']);
  define(board === 'esp32' ? 'ESP32' : '__AVR__', '1');
  define(board === 'esp32' ? 'ARDUINO_ARCH_ESP32' : 'ARDUINO_ARCH_AVR', '1');
  if (board === 'esp32') define('ARDUINO_ESP32_DEV', '1');
  else {
    define(board === 'mega' ? 'ARDUINO_AVR_MEGA2560' : 'ARDUINO_AVR_UNO', '1');
    define(board === 'mega' ? '__AVR_ATmega2560__' : '__AVR_ATmega328P__', '1');
    define('F_CPU', '16000000L');
  }
  const missing = new Map();
  const libraries = new Set();
  const seen = new Set();
  const out = [];
  let work = 0; // macros that call macros can double with every line

  function expand(tokens, hidden = new Set()) {
    const done = [];
    work += tokens.length + 1;
    if (work > 400000) fail(tokens[0]?.line || 1, 'The macros of this program unfold into too much text.');
    for (let i = 0; i < tokens.length; i += 1) {
      const t = tokens[i];
      const m = !hidden.has(t.s) && macros.get(t.s);
      if (!m || t.fixed) { done.push(t); continue; }
      const inner = new Set(hidden).add(t.s);
      if (!m.params) { done.push(...expand(m.body.map((b) => ({ ...b, line: t.line })), inner)); continue; }
      if (tokens[i + 1]?.s !== '(') { done.push(t); continue; }
      const args = [[]];
      let depth = 0;
      let j = i + 2;
      for (; j < tokens.length; j += 1) {
        const { s } = tokens[j];
        if (s === ')' && !depth) break;
        if (s === ',' && !depth) { args.push([]); continue; }
        depth += '([{'.includes(s) ? 1 : ')]}'.includes(s) ? -1 : 0;
        args[args.length - 1].push(tokens[j]);
      }
      const body = m.body.flatMap((b) => { const k = m.params.indexOf(b.s); return k < 0 ? [{ ...b, line: t.line }] : expand(args[k] || [], hidden); });
      done.push(...expand(body.filter((b) => b.s !== '##'), inner));
      i = j;
    }
    return done;
  }

  const holds = (text, line) => {
    const plain = text.replace(/\bdefined\s*(?:\(\s*(\w+)\s*\)|(\w+))/g, (_, a, b) => (macros.has(a || b) ? ' 1 ' : ' 0 '));
    const tokens = expand(lex(plain, line)).map((t) => (/^[A-Za-z_]/.test(t.s) ? { ...t, s: '0' } : t));
    try { return !!fold(new Parser([...tokens, { s: '', line }], {}).expr()); } catch { return false; }
  };

  function read(text, base) {
    const lines = bare(text).split('\n');
    let run = '';
    let from = 1;
    const stack = []; // { on, done }: is this branch read, and was one of them read already
    const on = () => stack.every((s) => s.on);
    const flush = (next) => { if (run.trim()) out.push(...expand(lex(run, base + from))); run = ''; from = next; };
    for (let i = 0; i < lines.length; i += 1) {
      let line = lines[i];
      const at = base + i + 1;
      if (!/^\s*#/.test(line)) { if (!run.trim()) { run = ''; from = i + 1; } run += on() ? `${line}\n` : '\n'; continue; }
      let extra = 0;
      while (/\\\s*$/.test(line) && i + 1 < lines.length) { i += 1; extra += 1; line = `${line.replace(/\\\s*$/, ' ')}${lines[i]}`; }
      flush(i + 2);
      const [, word = '', rest = ''] = line.match(/^\s*#\s*(\w*)\s*(.*?)\s*$/) || [];
      if (word === 'if') stack.push({ on: on() && holds(rest, at), outer: on() });
      else if (word === 'ifdef') stack.push({ on: on() && macros.has(rest.split(/\W/)[0]), outer: on() });
      else if (word === 'ifndef') stack.push({ on: on() && !macros.has(rest.split(/\W/)[0]), outer: on() });
      else if (word === 'elif' || word === 'else') {
        const s = stack[stack.length - 1];
        if (!s) fail(at, `#${word} without #if.`);
        s.done ||= s.on;
        s.on = s.outer && !s.done && (word === 'else' || (() => { s.on = true; return holds(rest, at); })());
      } else if (word === 'endif') stack.pop();
      else if (!on()) continue;
      else if (word === 'define') {
        const m = rest.match(/^(\w+)(?:\(([^)]*)\))?\s*([^]*)$/);
        if (m) { const params = rest[m[1].length] === '(' ? m[2].split(',').map((x) => x.trim()).filter(Boolean) : null; macros.set(m[1], { body: lex(params || rest[m[1].length] !== '(' ? m[3] : rest.slice(m[1].length), at), params }); }
      } else if (word === 'undef') macros.delete(rest.trim());
      else if (word === 'include') include(rest.replace(/^[<"]|[>"].*$/g, ''), at);
      else if (word === 'error') fail(at, rest.replace(/^"|"$/g, '') || 'The program stops here with #error.');
    }
    flush(lines.length);
  }

  function include(name, line) {
    const short = name.split('/').pop();
    const own = Object.keys(files).find((f) => f === name || f.split('/').pop() === short);
    if (own && !skip.has(short.replace(/\.\w+$/, ''))) {
      for (const file of [own, own.replace(/\.(h|hpp)$/, '.cpp')]) {
        if (seen.has(file) || !(file in files)) continue;
        seen.add(file);
        titles.push(file.split('/').pop());
        read(files[file], (titles.length - 1) * FILE);
      }
      return;
    }
    if (LIBRARIES[short]) { libraries.add(short); return; }
    if (PLAIN.test(name)) return;
    if (!loose) fail(line, `This bench does not include ${name}.`);
    missing.set(short.replace(/\.h$/, ''), line);
  }

  read(code, 0);
  out.push({ s: '', line: code.split('\n').length });
  return { tokens: out, missing, libraries };
}

/** Sums that are known without running anything, for #if, array sizes and enums. */
function fold(n) {
  const { op } = n;
  if (op === 'literal') return Number(n.s.replace(/[uUlLfF']+$/g, (x) => (/^0x/i.test(n.s) ? x.replace(/[uUlL']/g, '') : '')));
  if (op === 'prefix') { const a = fold(n.a); return { '!': +!a, '-': -a, '+': a, '~': ~a }[n.s]; }
  if (op === '?') return fold(n.a) ? fold(n.b) : fold(n.c);
  const [a, b] = [fold(n.a), fold(n.b)];
  const v = { '+': a + b, '-': a - b, '*': a * b, '/': Math.trunc(a / b), '%': a % b, '<': +(a < b), '>': +(a > b), '<=': +(a <= b), '>=': +(a >= b), '==': +(a === b), '!=': +(a !== b), '&&': +(!!a && !!b), '||': +(!!a || !!b), '&': a & b, '|': a | b, '^': a ^ b, '<<': a << b, '>>': a >> b }[op];
  if (v === undefined || Number.isNaN(v)) throw new Error('not a constant');
  return v;
}

class Parser {
  constructor(tokens, { types = [], loose = false }) {
    this.t = tokens;
    this.pos = 0;
    this.loose = loose;
    this.types = new Set([...NUMBERS, ...types]);
    this.alias = new Map(); // typedef
    this.enums = new Set();
    this.classes = new Map();
    this.functions = new Map(); // name -> [one per number of inputs]
    this.globals = [];
  }

  // ---- tokens
  peek(k = 0) { return this.t[Math.min(this.pos + k, this.t.length - 1)].s; }
  get line() { return this.t[Math.min(this.pos, this.t.length - 1)].line; }
  take() { if (this.pos > this.t.length) fail(this.t[this.t.length - 1].line, 'The program ends in the middle of something. Is a bracket missing?'); const t = this.t[Math.min(this.pos, this.t.length - 1)]; this.pos += 1; return t; }
  eat(s) { return this.peek() === s && this.take(); }
  need(s) {
    if (this.eat(s)) return;
    if (s === ';') fail(this.t[this.pos - 1]?.line || 1, 'Add a semicolon (;) after this statement.');
    if (!this.peek()) fail(this.line, `The program ends before a "${s}". Is a bracket missing?`);
    fail(this.line, `Expected "${s}" here.`);
  }
  name() { if (!/^[a-zA-Z_]\w*$/.test(this.peek())) fail(this.line, 'Give this a name.'); return this.take().s; }
  word(k = 0) { return /^[a-zA-Z_]\w*$/.test(this.peek(k)) && !KEYWORDS.has(this.peek(k)); }
  /** Where the bracket at `k` closes. */
  close(k) { let depth = 0; for (let i = k; this.pos + i < this.t.length; i += 1) { const s = this.peek(i); if ('([{'.includes(s) && s) depth += 1; else if (')]}'.includes(s) && s) { depth -= 1; if (!depth) return i; } } return -1; }

  // ---- types
  /** Does a type, and with it a declaration, start k tokens from here? */
  isType(k = 0) {
    const s = this.peek(k);
    if (MODIFIERS.has(s) || ['struct', 'enum', 'class', 'auto'].includes(s)) return true;
    if (this.types.has(s)) return this.peek(k + 1) !== '(' && this.peek(k + 1) !== '::' && this.peek(k + 1) !== '.';
    if (!this.word(k)) return false;
    let j = k + 1;
    while (this.peek(j) === '::' && this.word(j + 1)) j += 2;
    if (this.peek(j) === '<') { let depth = 0; for (; ; j += 1) { const t = this.peek(j); if (t === '<') depth += 1; else if (t === '>') { depth -= 1; if (!depth) { j += 1; break; } } else if (!/^[\w:,*&]+$/.test(t)) return false; } }
    if (j > k + 1 && this.types.has(this.peek(j - 1)) && this.word(j)) return true;
    // `Adafruit_SSD1306 display(...)`: two names side by side are a declaration, whatever the first one is
    return this.loose && this.word(j) && ['(', ';', '=', ',', '[', '{', ')'].includes(this.peek(j + 1));
  }

  type() {
    const mods = [];
    const words = [];
    let named = '';
    for (;;) {
      const s = this.peek();
      if (MODIFIERS.has(s)) mods.push(this.take().s);
      else if (['struct', 'class', 'enum'].includes(s) && this.word(1)) this.take();
      else if (!named && NUMBERS.has(s) && (!words.length || ['unsigned', 'signed', 'long', 'short', 'int', 'char', 'double'].includes(s))) words.push(this.take().s);
      else if (!named && !words.length && s === 'auto') words.push(this.take().s);
      else if (!named && !words.length && this.word()) {
        named = this.take().s;
        while (this.peek() === '::' && this.word(1)) { this.take(); named = this.take().s; }
        if (this.peek() === '<') { let depth = 0; do { const t = this.take().s; depth += t === '<' ? 1 : t === '>' ? -1 : 0; } while (depth && this.peek()); }
      } else break;
    }
    let type = named;
    let ptr = 0;
    if (!named) {
      const has = (w) => words.includes(w);
      if (!words.length) type = 'int';
      else if (has('auto') || has('String') || has('float') || has('void')) type = words[0];
      else if (has('double')) type = 'double';
      else {
        const base = words.find((w) => !['unsigned', 'signed', 'int'].includes(w)) || 'int';
        type = `${has('unsigned') ? 'unsigned ' : ''}${words.filter((w) => w === 'long').length > 1 ? 'int64_t' : base}`.replace('unsigned int64_t', 'uint64_t').replace('unsigned char', 'byte').replace('unsigned word', 'word');
      }
    } else if (this.alias.has(named)) ({ type, ptr = 0 } = this.alias.get(named));
    else if (this.enums.has(named)) type = 'int';
    return { type, ptr, constant: mods.includes('const') || mods.includes('constexpr'), static: mods.includes('static'), extern: mods.includes('extern') };
  }

  /** The `*` and `&` in front of a name. */
  marks(t) {
    let { ptr } = t;
    let ref = false;
    for (;;) { if (this.eat('*')) ptr += 1; else if (this.eat('&') || this.eat('&&')) ref = true; else if (this.peek() === 'const' || this.peek() === 'volatile') this.take(); else break; }
    if (ptr && t.type === 'char') return { ...t, type: 'String', ptr: ptr - 1, ref, chars: true }; // `const char *text`
    return { ...t, ptr, ref };
  }

  // ---- expressions
  list(end) {
    const a = [];
    while (this.peek() !== end) { a.push(this.peek() === '{' ? this.braces() : this.expr(2)); if (!this.eat(',')) break; }
    this.need(end);
    return a;
  }
  braces() { const { line } = this.take(); return { op: 'list', items: this.list('}'), line }; }

  lambda(line) {
    while (!this.eat(']')) this.take();
    const params = this.eat('(') ? this.params() : [];
    if (this.eat('->')) this.marks(this.type());
    return { op: 'lambda', fn: { type: 'auto', params, body: this.statement(), line }, line };
  }

  /** `(int)x` and `(const char*)x`, but not `(a + b)`. */
  isCast() {
    let k = 0;
    while (MODIFIERS.has(this.peek(k)) || ['struct', 'enum'].includes(this.peek(k))) k += 1;
    if (this.loose && this.word(k) && this.peek(k + 1) === '::') { while (this.word(k) && this.peek(k + 1) === '::') k += 2; return this.word(k) && this.peek(k + 1) === ')' && /^\w/.test(this.peek(k + 2)); }
    if (!this.types.has(this.peek(k))) return false;
    while (this.types.has(this.peek(k)) || ['*', '&', 'const'].includes(this.peek(k))) k += 1;
    if (this.peek(k) === '[' && this.peek(k + 1) === ']') k += 2;
    return this.peek(k) === ')';
  }

  expr(min = 1) {
    const { s, line } = this.take();
    let a;
    if (s === 'sizeof') {
      const inside = this.peek() === '(' && this.isType(1);
      if (this.peek() === '(' && (inside || this.types.has(this.peek(1)))) { this.take(); a = { op: 'size', ...this.marks(this.type()), line }; this.need(')'); } else a = { op: 'prefix', s, a: this.expr(14), line };
    } else if (s === '(') {
      if (this.isCast()) {
        const cast = this.marks(this.type());
        const array = this.eat('[') && this.need(']') === undefined;
        this.need(')');
        a = array || this.peek() === '{' ? { op: 'array', type: cast.type, a: this.braces(), line } : { op: 'cast', type: cast.type, ptr: cast.ptr, a: this.expr(14), line };
      } else { a = this.expr(); this.need(')'); }
    } else if (['+', '-', '!', '~', '++', '--', 'not'].includes(s)) a = { op: 'prefix', s, a: this.expr(14), line };
    else if (s === '*') a = { op: 'deref', a: this.expr(14), line };
    else if (s === '&') a = { op: 'address', a: this.expr(14), line };
    else if (s === '[') a = this.lambda(line);
    else if (s === '{') { this.pos -= 1; a = this.braces(); } else if (s === 'new') {
      const t = this.marks(this.type());
      if (this.eat('[')) { a = { op: 'new', type: t.type, ptr: t.ptr, size: this.expr(), line }; this.need(']'); } else a = { op: 'new', type: t.type, args: this.eat('(') ? this.list(')') : [], line };
    } else if (s === 'delete') { if (this.eat('[')) this.need(']'); this.expr(14); a = { op: 'literal', s: '0', line }; } else if (/^(static|reinterpret|const|dynamic)_cast$/.test(s)) {
      this.need('<'); const cast = this.marks(this.type()); this.need('>'); this.need('('); a = { op: 'cast', type: cast.type, ptr: cast.ptr, a: this.expr(), line }; this.need(')');
    } else if (/^\d|^\.\d|^["']/.test(s)) {
      a = { op: 'literal', s, line };
      while (s[0] === '"' && this.peek()[0] === '"') a.s = a.s.slice(0, -1) + this.take().s.slice(1);
    } else if (/^\w/.test(s) && (!KEYWORDS.has(s) || ['this', 'true', 'false'].includes(s))) {
      a = { op: 'name', s, line };
      if (NUMBERS.has(s) && this.peek() !== '(' && this.peek() !== '{') fail(line, `"${s}" is a type. Put it at the start of the line.`);
      if (this.eat('::')) fail(line, 'Give this a name.');
      if (s === 'unsigned' || s === 'long') { while (NUMBERS.has(this.peek())) this.take(); }
      while (this.peek() === '::') { this.take(); a = { op: 'name', s: this.name(), of: a.s, line }; }
      if (this.loose && this.peek() === '<' && this.word(1) && this.peek(2) === '>' && this.peek(3) === '(') { this.pos += 3; }
    } else if (s === '::') a = { op: 'name', s: this.name(), line };
    else fail(line, s ? 'Expected a value or variable here.' : 'The program ends in the middle of something. Is a bracket missing?');
    for (;;) {
      if (this.eat('[')) { a = { op: 'index', a, b: this.expr(), line }; this.need(']'); continue; }
      if (this.peek() === '.' || this.peek() === '->') { const arrow = this.take().s === '->'; a = { op: 'member', a, s: this.name(), arrow, line }; continue; }
      if (this.eat('(')) { a = { op: 'call', a, args: this.list(')'), line }; continue; }
      if (this.peek() === '{' && a.op === 'name' && this.types.has(a.s)) { a = { op: 'call', a, args: this.braces().items, line }; continue; }
      if (this.peek() === '++' || this.peek() === '--') { a = { op: 'post', a, s: this.take().s, line }; continue; }
      const op = { and: '&&', or: '||' }[this.peek()] || this.peek();
      const rank = RANKS.get(op);
      if (!rank || rank < min) return a;
      this.take();
      if (op === '?') { const b = this.expr(); this.need(':'); a = { op, a, b, c: this.expr(2), line }; } else a = { op, a, b: this.peek() === '{' && op === '=' ? this.braces() : this.expr(rank === 2 ? rank : rank + 1), line };
    }
  }

  // ---- declarations
  declaration(t, line, end = ';') {
    const vars = [];
    do {
      const m = this.marks(t);
      if (this.peek() === '(' && this.peek(1) === '*') { // void (*action)(int)
        this.take(); this.take();
        const id = this.name();
        const array = this.eat('[') && (this.peek() === ']' || this.expr());
        if (array) this.need(']');
        this.need(')'); this.pos += this.close(0) + 1;
        vars.push({ id, type: 'function', ptr: 0, dims: array ? [null] : [], init: this.eat('=') ? (this.peek() === '{' ? this.braces() : this.expr(2)) : null });
        continue;
      }
      const v = { id: this.name(), type: m.type, ptr: m.ptr, ref: m.ref, chars: m.chars, dims: [], init: null };
      while (this.eat('[')) { v.dims.push(this.peek() === ']' ? null : this.expr()); this.need(']'); }
      this.eat('PROGMEM');
      if (this.eat('=')) v.init = this.peek() === '{' ? this.braces() : this.expr(2);
      else if (this.peek() === '{') v.init = this.braces();
      else if (this.eat('(')) v.args = this.list(')');
      else if (this.eat(':')) this.expr(3); // a bit field
      vars.push(v);
    } while (this.eat(','));
    if (end) this.need(end);
    return { op: 'declare', constant: t.constant, static: t.static, vars, line };
  }

  params() {
    if (this.peek() === 'void' && this.peek(1) === ')') this.take();
    const out = [];
    while (this.peek() !== ')') {
      if (this.eat('...')) { out.open = true; break; }
      const m = this.marks(this.type());
      const p = { type: m.type, ptr: m.ptr, ref: m.ref, id: '' };
      if (this.peek() === '(' && this.peek(1) === '*') { this.take(); this.take(); p.id = this.name(); this.need(')'); this.pos += this.close(0) + 1; p.type = 'function'; } else if (this.word()) p.id = this.name();
      while (this.eat('[')) { p.array = true; if (this.peek() !== ']') this.expr(); this.need(']'); }
      if (this.eat('=')) p.init = this.expr(2);
      out.push(p);
      if (!this.eat(',')) break;
    }
    this.need(')');
    return out;
  }

  /** After the name and `(`: is this a function, or an object with its first values as in `Servo arm(9);`? */
  isFunction() {
    const end = this.close(0);
    const after = this.peek(end + 1);
    if (['{', ':', 'const', 'override', 'noexcept'].includes(after) || this.peek(1) === ')' || (this.peek(1) === 'void' && this.peek(2) === ')')) return true;
    return after === ';' && this.isType(1);
  }

  rest(fn) { // after the inputs of a function
    while (['const', 'override', 'noexcept', 'final'].includes(this.peek())) this.take();
    if (this.eat('=')) { this.take(); this.need(';'); return null; }
    if (this.eat(';')) return null;
    fn.inits = [];
    if (this.eat(':')) do { const id = this.name(); const brace = this.peek() === '{'; const args = brace ? this.braces().items : (this.need('('), this.list(')')); fn.inits.push({ id, args }); } while (this.eat(','));
    fn.body = this.statement();
    return fn;
  }

  /** A default value may stand only in the announcement of a function: `void reset(int n = 1);` */
  announce(owner, id, fn) { if (fn.params.some((p) => p.init)) (this.announced ||= new Map()).set(`${owner}::${id}/${fn.params.length}`, fn.params); return fn; }

  add(map, name, fn, owner = '') {
    this.announced?.get(`${owner}::${name}/${fn.params.length}`)?.forEach((p, i) => { fn.params[i].init ||= p.init; });
    if (!map.has(name)) map.set(name, []);
    const all = map.get(name);
    const same = all.findIndex((f) => f.params.length === fn.params.length && f.params.every((p, i) => p.type === fn.params[i].type && p.ptr === fn.params[i].ptr));
    if (same >= 0) all[same] = fn; else all.push(fn);
  }

  enumeration() {
    this.take();
    if (['class', 'struct'].includes(this.peek())) this.take();
    const name = this.word() ? this.name() : '';
    if (name) { this.enums.add(name); this.types.add(name); }
    if (this.eat(':')) this.type();
    if (!this.eat('{')) return null;
    let last = null;
    while (this.peek() !== '}') {
      const { line } = this;
      const id = this.name();
      const init = this.eat('=') ? this.expr(2) : last ? { op: '+', a: { op: 'name', s: last, line }, b: { op: 'literal', s: '1', line }, line } : { op: 'literal', s: '0', line };
      this.globals.push({ op: 'declare', constant: true, vars: [{ id, type: 'int', ptr: 0, dims: [], init }], line, hidden: true });
      last = id;
      if (!this.eat(',')) break;
    }
    this.need('}');
    return name || 'int';
  }

  structure() {
    const kind = this.take().s;
    const { line } = this;
    const name = this.word() ? this.name() : `unnamed${this.pos}`;
    this.types.add(name);
    if (this.eat(';')) { this.pos -= 1; return name; }
    const cls = { name, base: '', fields: [], methods: new Map(), makers: [], line };
    if (this.eat(':')) { while (['public', 'private', 'protected', 'virtual'].includes(this.peek())) this.take(); cls.base = this.name(); while (this.peek() !== '{') this.take(); }
    if (this.peek() !== '{') { this.pos -= 1; return name; }
    this.classes.set(name, cls);
    this.need('{');
    if (kind === 'union') fail(line, 'This lab cannot share memory between the parts of a union.');
    while (!this.eat('}')) {
      const at = this.line;
      if (['public', 'private', 'protected'].includes(this.peek()) && this.peek(1) === ':') { this.pos += 2; continue; }
      if (this.eat(';')) continue;
      if (this.peek() === 'enum') { this.enumeration(); if (this.word()) this.name(); this.need(';'); continue; }
      if (['struct', 'class'].includes(this.peek()) && (this.peek(1) === '{' || this.peek(2) === '{')) { const t = this.structure(); if (!this.eat(';')) cls.fields.push(this.declaration({ type: t, ptr: 0 }, at)); continue; }
      if (this.eat('~')) { this.name(); this.need('('); this.params(); this.rest({}); continue; }
      while (['explicit', 'inline', 'virtual', 'constexpr'].includes(this.peek())) this.take();
      if (this.peek() === name && this.peek(1) === '(') { this.take(); this.take(); const fn = this.rest(this.announce(name, name, { type: 'void', params: this.params(), line: at })); if (fn) cls.makers.push(fn); continue; }
      const t = this.type();
      const back = this.pos;
      const m = this.marks(t);
      if (this.peek() === 'operator') fail(at, 'This lab does not know operators that a class defines itself.');
      const id = this.word() ? this.name() : '';
      if (id && this.peek() === '(' && this.isFunction()) { this.take(); const fn = this.rest(this.announce(name, id, { type: m.type, ptr: m.ptr, ref: m.ref, params: this.params(), line: at, static: t.static })); if (fn) this.add(cls.methods, id, fn, name); continue; }
      this.pos = back;
      cls.fields.push(this.declaration(t, at));
    }
    return name;
  }

  // ---- statements
  condition() { this.need('('); let a; if (this.isType() && this.peek(1) !== '(') { const t = this.type(); a = { op: 'given', declare: this.declaration(t, this.line, ''), line: this.line }; } else a = this.expr(); this.need(')'); return a; }

  statement() {
    const { s: op, line } = this.t[Math.min(this.pos, this.t.length - 1)];
    if (this.eat('{')) { const body = []; while (this.peek() && this.peek() !== '}') body.push(this.statement()); this.need('}'); return { op: 'block', body, line }; }
    if (this.eat('if')) { this.eat('constexpr'); return { op, test: this.condition(), yes: this.statement(), no: this.eat('else') && this.statement(), line }; }
    if (this.eat('while') || this.eat('switch')) return { op, test: this.condition(), body: this.statement(), line };
    if (this.eat('case') || this.eat('default')) { const value = op === 'case' && this.expr(3); const to = this.eat('...') && this.expr(3); this.need(':'); return { op, value, to, line }; }
    if (this.eat('for')) {
      this.need('(');
      if (this.isType()) {
        const back = this.pos;
        const m = this.marks(this.type());
        if (this.word() && this.peek(1) === ':') { const id = this.name(); this.take(); const over = this.peek() === '{' ? this.braces() : this.expr(); this.need(')'); return { op: 'each', id, type: m.type, ref: m.ref, over, body: this.statement(), line }; }
        this.pos = back;
      }
      const init = this.statement();
      const test = this.peek() !== ';' && this.expr(); this.need(';');
      const update = this.peek() !== ')' && this.expr(); this.need(')');
      return { op, init, test, update, body: this.statement(), line };
    }
    if (this.eat('do')) { const body = this.statement(); this.need('while'); const test = this.condition(); this.need(';'); return { op, body, test, line }; }
    if (this.eat('return') || this.eat('break') || this.eat('continue')) { const value = op === 'return' && this.peek() !== ';' && (this.peek() === '{' ? this.braces() : this.expr()); this.need(';'); return { op, value, line }; }
    if (op === 'goto') fail(line, 'This lab does not follow goto.');
    if (op === 'asm' || op === '__asm__') fail(line, 'This is machine code for the real chip. The lab cannot run it.');
    if (op === 'enum') { this.enumeration(); this.need(';'); const added = this.globals.pop(); return added || { op: 'block', body: [], line }; }
    if (this.isType()) return this.declaration(this.type(), line);
    const value = this.peek() !== ';' && this.expr();
    this.need(';');
    return { op: 'expression', value, line };
  }

  program() {
    while (this.peek()) {
      if (this.eat(';')) continue;
      const { line } = this;
      const s = this.peek();
      if (s === 'using') { this.take(); if (this.eat('namespace')) { this.name(); this.need(';'); } else { const id = this.name(); if (this.eat('=')) { this.alias.set(id, this.marks(this.type())); this.types.add(id); } else while (this.peek() !== ';') this.take(); this.need(';'); } continue; }
      if (s === 'namespace') { this.take(); if (this.word()) this.name(); this.need('{'); this.open = (this.open || 0) + 1; continue; }
      if (s === '}' && this.open) { this.take(); this.open -= 1; continue; }
      if (s === 'extern' && this.peek(1)[0] === '"') { this.pos += 2; if (this.eat('{')) this.open = (this.open || 0) + 1; continue; }
      if (s === 'template') fail(line, 'This lab does not know templates.');
      const typedef = !!this.eat('typedef');
      let t = null;
      if (this.peek() === 'enum') { const name = this.enumeration(); if (!name && this.peek() === ';') continue; t = { type: name && !this.word() && this.peek() !== ';' ? name : 'int', ptr: 0 }; if (this.eat(';')) continue; } else if (['struct', 'class', 'union'].includes(this.peek()) && (this.peek(1) === '{' || ['{', ':', ';'].includes(this.peek(2)) || (this.peek(2) === 'final'))) { t = { type: this.structure(), ptr: 0 }; if (this.eat(';')) continue; }
      if (typedef) {
        t ||= this.type();
        const m = this.marks(t);
        if (this.peek() === '(') { this.take(); this.take(); const id = this.name(); this.need(')'); this.pos += this.close(0) + 1; this.alias.set(id, { type: 'function', ptr: 0 }); this.types.add(id); } else { const id = this.name(); this.alias.set(id, m); this.types.add(id); }
        this.need(';');
        continue;
      }
      // Class::Class(...) and Class::~Class()
      if (!t && this.classes.has(s) && this.peek(1) === '::' && (this.peek(2) === s || this.peek(2) === '~')) {
        const cls = this.classes.get(s);
        this.pos += 2;
        const ends = this.eat('~');
        this.name(); this.need('(');
        const fn = this.rest({ type: 'void', params: this.params(), line });
        if (fn && !ends) { this.announced?.get(`${s}::${s}/${fn.params.length}`)?.forEach((p, i) => { fn.params[i].init ||= p.init; }); cls.makers.push(fn); }
        continue;
      }
      if ((s === 'ISR' || s === 'SIGNAL') && this.peek(1) === '(') { this.pos += 1; this.pos += this.close(0) + 1; this.statement(); this.interrupts = line; continue; }
      if (!t && !this.isType() && !this.types.has(s)) {
        if (this.word() && this.peek(1) === '(' && this.peek(this.close(1) + 1) === '{') { t = { type: 'int', ptr: 0 }; } else if (this.word() && this.word(1)) t = this.type(); else fail(line, this.word() && /^[(=.]/.test(this.peek(1)) ? `This line stands outside of every function. Move it into setup() or loop(). A "}" above may be one too many.` : s === '}' ? 'One "}" too many.' : 'Start with a type such as int or void.');
      }
      t ||= this.type();
      const back = this.pos;
      const m = this.marks(t);
      if (this.word() && this.peek(1) === '::' && this.classes.has(this.peek())) {
        const cls = this.classes.get(this.name());
        this.take();
        const id = this.name();
        if (this.peek() === '(') { this.take(); const fn = this.rest({ type: m.type, ptr: m.ptr, ref: m.ref, params: this.params(), line }); if (fn) this.add(cls.methods, id, fn, cls.name); continue; }
        this.pos -= 1; // a static member gets its value
        this.globals.push(this.declaration(t, line));
        continue;
      }
      if (this.word() && this.peek(1) === '(') {
        const id = this.name();
        if (this.isFunction()) { this.take(); const fn = this.rest(this.announce('', id, { type: m.type, ptr: m.ptr, ref: m.ref, params: this.params(), line, name: id })); if (fn) this.add(this.functions, id, fn); continue; }
      }
      this.pos = back;
      const made = this.declaration(t, line);
      if (!t.extern) this.globals.push(made);
    }
    return { globals: this.globals, functions: this.functions, classes: this.classes, interrupts: this.interrupts };
  }
}

export function parse(code, options = {}) {
  const skip = new Map(); // headers of the project that this lab cannot read, and why
  for (;;) {
    try {
      const { tokens, missing, libraries } = prepare(code, { ...options, skip });
      for (const [i, token] of tokens.entries()) {
        if (/^u?int64_t$|^\d.*ll[u]?$/i.test(token.s) || (token.s === 'long' && tokens[i + 1]?.s === 'long'))
          fail(token.line, '64-bit integers are not supported.');
      }
      const program = new Parser(tokens, { types: ['Servo', ...[...libraries].flatMap((l) => LIBRARIES[l])], loose: options.loose }).program();
      return { ...program, missing, libraries, skipped: skip, titles };
    } catch (e) {
      const name = e.file?.replace(/\.\w+$/, '');
      if (!options.loose || !name || skip.has(name)) throw e;
      skip.set(name, e.message);
    }
  }
}
