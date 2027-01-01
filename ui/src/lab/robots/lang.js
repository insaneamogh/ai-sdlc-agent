/**
 * The language robots are programmed in here: the part of Python that people need for it. It runs in this small interpreter,
 * so a program can do nothing but calculate and use the robot's commands. The same file runs in real Python, see export.js.
 *
 * run(code, names) is a generator. It yields { line, vars } before each statement and { wait } when a command takes time:
 * whoever runs it goes on when wait.done() is true.
 */
export class CodeError extends Error {
  constructor(message, line) { super(message); this.line = line; }
}

// ---- words -----------------------------------------------------------------------

const KEYWORDS = new Set('and or not in is if elif else while for def return break continue pass None True False import from as global lambda class try except finally raise with del assert yield async await nonlocal match'.split(' '));
const UNKNOWN = { class: 'Classes', try: 'try/except', with: 'with', lambda: 'lambda', yield: 'yield', async: 'async', await: 'await', del: 'del', raise: 'raise', assert: 'assert', nonlocal: 'nonlocal', except: 'try/except', finally: 'try/except', match: 'match' };
const TOKEN = /\s*(?:(#.*)|(\d[\d_]*\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)|([fFrR]?(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'))|([A-Za-z_]\w*)|(\*\*=|\/\/=|\*\*|\/\/|[-+*/%]=|==|!=|<=|>=|->|[-+*/%<>=()[\]{},:.]))/y;

function tokens(code) {
  const out = [];
  const depth = [0];
  const open = []; // brackets: inside them a new line means nothing
  code.replace(/\t/g, '    ').split('\n').forEach((raw, i) => {
    const line = i + 1;
    const text = raw.replace(/\s+$/, '');
    if (!open.length) {
      if (/^\s*(#.*)?$/.test(text)) return;
      const lead = text.match(/^ */)[0].length;
      if (lead > depth[depth.length - 1]) { depth.push(lead); out.push({ kind: 'in', line }); }
      while (lead < depth[depth.length - 1]) { depth.pop(); out.push({ kind: 'out', line }); }
      if (lead !== depth[depth.length - 1]) throw new CodeError('This line is indented differently from the lines around it.', line);
    }
    let at = 0;
    while (at < text.length) {
      if (!text.slice(at).trim()) break;
      TOKEN.lastIndex = at;
      const m = TOKEN.exec(text);
      if (!m) {
        const rest = text.slice(at).trim();
        throw new CodeError(/^["']/.test(rest) ? 'A text starts here but its closing quote is missing.' : `"${rest[0]}" does not belong here.`, line);
      }
      at = TOKEN.lastIndex;
      if (m[1] !== undefined) break;
      if (m[2] !== undefined) out.push({ kind: 'number', value: Number(m[2].replace(/_/g, '')), whole: !/[.eE]/.test(m[2]), line });
      else if (m[3] !== undefined) out.push({ kind: 'text', value: m[3], line });
      else if (m[4] !== undefined) out.push({ kind: KEYWORDS.has(m[4]) ? 'key' : 'name', value: m[4], line });
      else {
        if ('([{'.includes(m[5])) open.push({ sign: m[5], line });
        if (')]}'.includes(m[5])) {
          const start = open.pop();
          if (!start || '([{'.indexOf(start.sign) !== ')]}'.indexOf(m[5])) throw new CodeError('This closing bracket does not match.', line);
        }
        out.push({ kind: 'sign', value: m[5], line });
      }
    }
    if (!open.length) out.push({ kind: 'end', line });
  });
  const last = out.length ? out[out.length - 1].line : 1;
  if (open.length) throw new CodeError(`The bracket "${open.at(-1).sign}" is never closed.`, open.at(-1).line);
  while (depth.pop()) out.push({ kind: 'out', line: last });
  out.push({ kind: 'eof', line: last });
  return out;
}

const ESCAPES = { n: '\n', t: '\t', '\\': '\\', '"': '"', "'": "'", 0: '\0' };
const unquote = (t) => t.slice(1, -1).replace(/\\(.)/g, (all, c) => ESCAPES[c] ?? all);

// ---- structure -------------------------------------------------------------------

const LEVELS = [['or'], ['and'], ['not'], ['<', '>', '<=', '>=', '==', '!=', 'in', 'is'], ['+', '-'], ['*', '/', '//', '%']];

class Parser {
  constructor(code) { this.list = tokens(code); this.at = 0; this.inside = { loop: 0, def: 0 }; }

  get now() { return this.list[this.at]; }

  is(...values) { return (this.now.kind === 'sign' || this.now.kind === 'key') && values.includes(this.now.value); }

  take(value) { if (this.is(value)) { this.at += 1; return true; } return false; }

  need(value, why) {
    if (!this.take(value)) throw new CodeError(why || `Expected "${value}" here${this.now.value ? `, but found "${this.now.value}"` : ''}.`, this.now.kind === 'end' || this.now.kind === 'eof' ? this.now.line : this.now.line);
  }

  name(what = 'a name') {
    if (this.now.kind !== 'name') throw new CodeError(`Expected ${what} here${this.now.value !== undefined ? `, but found "${this.now.value}"` : ''}.`, this.now.line);
    this.at += 1;
    return this.list[this.at - 1].value;
  }

  program() {
    const body = [];
    while (this.now.kind !== 'eof') {
      body.push(this.statement());
    }
    return body;
  }

  block(after) {
    if (this.is('=')) throw new CodeError('Use == to compare two values.', this.now.line);
    this.need(':', `A colon ":" is missing at the end of the "${after}" line.`);
    if (this.now.kind !== 'end') { const one = this.simple(); this.finish(); return [one]; }
    this.at += 1;
    if (this.now.kind !== 'in') throw new CodeError(`The lines that belong to "${after}" must be indented by 4 spaces.`, this.now.line);
    this.at += 1;
    const body = [];
    while (this.now.kind !== 'out') body.push(this.statement());
    this.at += 1;
    return body;
  }

  finish() {
    if (this.now.kind === 'end') { this.at += 1; return; }
    if (this.is('=')) throw new CodeError('Only a name can be given a value with "=". To compare two values use "==".', this.now.line);
    throw new CodeError(`"${this.now.value ?? ''}" is unexpected here. One instruction per line.`, this.now.line);
  }

  statement() {
    if (this.now.kind === 'in') throw new CodeError('Unexpected indentation. Remove the extra spaces.', this.now.line);
    const { line } = this.now;
    if (this.take('if')) {
      const branches = [[this.expression(), this.block('if')]];
      let other = [];
      while (this.is('elif')) { this.at += 1; branches.push([this.expression(), this.block('elif')]); }
      if (this.take('else')) other = this.block('else');
      return { is: 'if', branches, other, line };
    }
    if (this.take('while')) {
      const test = this.expression();
      this.inside.loop += 1;
      const body = this.block('while');
      this.inside.loop -= 1;
      return { is: 'while', test, body, line };
    }
    if (this.take('for')) {
      const into = this.targets();
      this.need('in', 'A "for" line looks like this: for i in range(10):');
      const over = this.expression();
      this.inside.loop += 1;
      const body = this.block('for');
      this.inside.loop -= 1;
      return { is: 'for', into, over, body, line };
    }
    if (this.take('def')) {
      const name = this.name('the name of the function');
      this.need('(');
      const params = [];
      while (!this.is(')')) {
        const p = { name: this.name('the name of an input') };
        if (this.take(':')) this.expression();
        if (this.take('=')) p.other = this.expression();
        params.push(p);
        if (!this.take(',')) break;
      }
      this.need(')');
      if (this.take('->')) this.expression();
      const { loop } = this.inside;
      this.inside = { loop: 0, def: this.inside.def + 1 };
      const body = this.block('def');
      this.inside = { loop, def: this.inside.def - 1 };
      return { is: 'def', name, params, body, line };
    }
    const one = this.simple();
    this.finish();
    return one;
  }

  targets() {
    const list = [];
    do list.push(this.postfix()); while (this.take(','));
    list.forEach((t) => this.assignable(t));
    return list.length > 1 ? { is: 'tuple', items: list, line: list[0].line } : list[0];
  }

  assignable(t) {
    if (t.is === 'tuple') t.items.forEach((x) => this.assignable(x));
    else if (!['name', 'index'].includes(t.is)) throw new CodeError('Only a name can be given a value with "=". To compare two values use "==".', t.line);
  }

  simple() {
    const { line, value, kind } = this.now;
    if (kind === 'key') {
      if (UNKNOWN[value]) throw new CodeError(`${UNKNOWN[value]} is not part of the robot language here. Functions, loops, if, lists and dictionaries are.`, line);
      if (value === 'pass' || value === 'break' || value === 'continue') {
        this.at += 1;
        if (value !== 'pass' && !this.inside.loop) throw new CodeError(`"${value}" only makes sense inside a loop.`, line);
        return { is: value, line };
      }
      if (this.take('return')) {
        if (!this.inside.def) throw new CodeError('"return" only makes sense inside a function (def).', line);
        return { is: 'return', value: this.now.kind === 'end' ? null : this.list_(), line };
      }
      if (this.take('global')) { const names = []; do names.push(this.name()); while (this.take(',')); return { is: 'global', names, line }; }
      if (value === 'import' || value === 'from') {
        this.at += 1;
        let module = this.name('the name of a module');
        while (this.take('.')) module += `.${this.name()}`;
        const names = [];
        if (value === 'from') {
          this.need('import');
          if (this.take('*')) names.push('*');
          else do { const n = this.name(); names.push([n, this.take('as') ? this.name() : n]); } while (this.take(','));
          return { is: 'from', module, names, line };
        }
        return { is: 'import', module, as: this.take('as') ? this.name() : module, line };
      }
    }
    const left = this.list_();
    if (this.now.kind === 'sign' && /^(\+|-|\*|\/|%|\/\/|\*\*)=$/.test(this.now.value)) {
      const sign = this.now.value.slice(0, -1);
      this.at += 1;
      this.assignable(left);
      return { is: 'change', to: left, sign, value: this.list_(), line };
    }
    if (this.is(':') && left.is === 'name') { this.at += 1; this.expression(); }
    if (this.is('=')) {
      const to = [left];
      let from = null;
      while (this.take('=')) { from = this.list_(); to.push(from); }
      to.pop();
      to.forEach((t) => this.assignable(t));
      return { is: 'set', to, value: from, line };
    }
    return { is: 'do', value: left, line };
  }

  /** One expression, or several with commas, which make a tuple. */
  list_() {
    const first = this.expression();
    if (!this.is(',')) return first;
    const items = [first];
    while (this.take(',')) { if (['end', 'eof'].includes(this.now.kind) || this.is('=', ')')) break; items.push(this.expression()); }
    return { is: 'tuple', items, line: first.line };
  }

  expression() {
    const value = this.level(0);
    if (!this.is('if')) return value;
    this.at += 1;
    const test = this.level(0);
    this.need('else', 'This kind of "if" needs an "else": a if test else b');
    return { is: 'choose', test, yes: value, no: this.expression(), line: value.line };
  }

  level(n) {
    if (n === LEVELS.length) return this.unary();
    const { line } = this.now;
    if (n === 2) return this.take('not') ? { is: 'not', value: this.level(2), line } : this.level(3);
    let left = this.level(n + 1);
    if (n === 3) {
      const chain = [];
      for (;;) {
        let sign = null;
        if (this.is(...LEVELS[3])) { sign = this.now.value; this.at += 1; if (sign === 'is' && this.take('not')) sign = 'is not'; } else if (this.is('not') && this.list[this.at + 1].value === 'in') { this.at += 2; sign = 'not in'; } else break;
        chain.push([sign, this.level(4)]);
      }
      return chain.length ? { is: 'compare', first: left, chain, line } : left;
    }
    while (this.is(...LEVELS[n])) {
      const sign = this.now.value;
      this.at += 1;
      left = { is: n < 2 ? 'logic' : 'math', sign, left, right: this.level(n + 1), line };
    }
    return left;
  }

  unary() {
    const { line } = this.now;
    if (this.take('-')) return { is: 'minus', value: this.unary(), line };
    if (this.take('+')) return this.unary();
    const left = this.postfix();
    return this.take('**') ? { is: 'math', sign: '**', left, right: this.unary(), line } : left;
  }

  postfix() {
    let left = this.atom();
    for (;;) {
      const { line } = this.now;
      if (this.take('.')) left = { is: 'dot', of: left, name: this.name('a command'), line };
      else if (this.take('(')) {
        const args = [];
        const named = [];
        while (!this.is(')')) {
          if (this.now.kind === 'name' && this.list[this.at + 1].value === '=' && this.list[this.at + 1].kind === 'sign') { const n = this.name(); this.at += 1; named.push([n, this.expression()]); } else args.push(this.expression());
          if (!this.take(',')) break;
        }
        this.need(')', 'A closing bracket ")" is missing.');
        left = { is: 'call', of: left, args, named, line };
      } else if (this.take('[')) {
        const from = this.is(':') ? null : this.expression();
        if (this.take(':')) { const to = this.is(']') ? null : this.expression(); this.need(']'); left = { is: 'slice', of: left, from, to, line }; } else { this.need(']', 'A closing bracket "]" is missing.'); left = { is: 'index', of: left, at: from, line }; }
      } else return left;
    }
  }

  atom() {
    const t = this.now;
    const { line } = t;
    this.at += 1;
    if (t.kind === 'number') return { is: 'value', value: t.value, line };
    if (t.kind === 'name') return { is: 'name', name: t.value, line };
    if (t.kind === 'text') {
      if (/^[fF]/.test(t.value)) return this.mixed(t);
      let text = unquote(t.value.replace(/^[rR]/, ''));
      while (this.now.kind === 'text' && !/^[fF]/.test(this.now.value)) { text += unquote(this.now.value); this.at += 1; }
      return { is: 'value', value: text, line };
    }
    if (t.kind === 'key' && ['True', 'False', 'None'].includes(t.value)) return { is: 'value', value: { True: true, False: false, None: null }[t.value], line };
    if (t.kind === 'key' && UNKNOWN[t.value]) throw new CodeError(`${UNKNOWN[t.value]} is not part of the robot language here.`, line);
    if (t.value === '(') {
      if (this.take(')')) return { is: 'tuple', items: [], line };
      const inside = this.list_();
      this.need(')', 'A closing bracket ")" is missing.');
      return inside;
    }
    if (t.value === '[') {
      const items = [];
      while (!this.is(']')) {
        items.push(this.expression());
        if (items.length === 1 && this.take('for')) {
          const into = this.targets();
          this.need('in');
          const over = this.level(0);
          const test = this.take('if') ? this.level(0) : null;
          this.need(']', 'A closing bracket "]" is missing.');
          return { is: 'each', value: items[0], into, over, test, line };
        }
        if (!this.take(',')) break;
      }
      this.need(']', 'A closing bracket "]" is missing.');
      return { is: 'list', items, line };
    }
    if (t.value === '{') {
      const pairs = [];
      while (!this.is('}')) { const k = this.expression(); this.need(':'); pairs.push([k, this.expression()]); if (!this.take(',')) break; }
      this.need('}', 'A closing bracket "}" is missing.');
      return { is: 'dict', pairs, line };
    }
    throw new CodeError(t.kind === 'end' || t.kind === 'eof' ? 'Something is missing at the end of this line.' : `"${t.value ?? ''}" is unexpected here.`, line);
  }

  mixed(t) {
    const text = t.value.slice(1);
    const pieces = [];
    const inner = text.slice(1, -1);
    let plain = '';
    for (let i = 0; i < inner.length; i += 1) {
      if ((inner[i] === '{' || inner[i] === '}') && inner[i + 1] === inner[i]) { plain += inner[i]; i += 1; } else if (inner[i] === '{') {
        const end = inner.indexOf('}', i);
        if (end < 0) throw new CodeError('In this text a "{" is never closed.', t.line);
        const [, source, form] = inner.slice(i + 1, end).match(/^([\s\S]*?)(?::([^:[\]]*))?$/);
        if (plain) pieces.push(plain);
        plain = '';
        let value;
        try { value = new Parser(source).list_(); } catch (e) { throw new CodeError(e.message, t.line); }
        pieces.push({ value, form });
        i = end;
      } else plain += inner[i];
    }
    if (plain) pieces.push(plain);
    return { is: 'mixed', pieces: pieces.map((p) => (typeof p === 'string' ? unquote(`"${p}"`) : p)), line: t.line };
  }
}

export const parse = (code) => new Parser(code).program();

// ---- running ---------------------------------------------------------------------

/** A list that cannot change, as Python's tuple. */
class Tuple extends Array {}
export const tuple = (...items) => { const t = new Tuple(); items.forEach((x) => t.push(x)); return t; };
class Func { constructor(def, home) { this.def = def; this.home = home; } }
/** Something with commands: the robot, or a module such as math. `members` holds functions and values, and nothing else can be reached. */
export class Thing { constructor(name, members) { this.name = name; this.members = members; } }

export function show(v, inside) {
  if (v === null || v === undefined) return 'None';
  if (v === true) return 'True';
  if (v === false) return 'False';
  if (typeof v === 'number') return Number.isInteger(v) ? String(v) : Number.isFinite(v) ? String(Number(v.toPrecision(12))) : v > 0 ? 'inf' : v < 0 ? '-inf' : 'nan';
  if (typeof v === 'string') return inside ? `'${v}'` : v;
  if (v instanceof Tuple) return `(${[...v].map((x) => show(x, true)).join(', ')}${v.length === 1 ? ',' : ''})`;
  if (Array.isArray(v)) return `[${v.map((x) => show(x, true)).join(', ')}]`;
  if (v instanceof Map) return `{${[...v].map(([k, x]) => `${show(k, true)}: ${show(x, true)}`).join(', ')}}`;
  if (v instanceof Thing) return `<${v.name}>`;
  return '<function>';
}
const KIND = (v) => (v === null || v === undefined ? 'nothing (None)' : typeof v === 'number' ? 'a number' : typeof v === 'string' ? 'a text' : typeof v === 'boolean' ? 'True or False' : v instanceof Map ? 'a dictionary' : Array.isArray(v) ? 'a list' : v instanceof Thing ? v.name : 'a function');
const truth = (v) => (Array.isArray(v) ? v.length > 0 : v instanceof Map ? v.size > 0 : !!v);
function same(a, b) {
  if (a === b) return true;
  if (a instanceof Map && b instanceof Map) return a.size === b.size && [...a].every(([k, v]) => b.has(k) && same(v, b.get(k)));
  if (Array.isArray(a) && Array.isArray(b)) return (a instanceof Tuple) === (b instanceof Tuple) && a.length === b.length && a.every((x, i) => same(x, b[i]));
  return num(a) === num(b);
}
const num = (v) => (typeof v === 'boolean' ? Number(v) : v);

function form(v, spec) {
  if (!spec) return show(v);
  const m = spec.match(/^([<>^]?)(\+?)(0?)(\d*)(?:\.(\d+))?([dfs%]?)$/);
  if (!m) throw new Error(`The format ":${spec}" is not known here. Try ":.2f".`);
  let t = typeof v === 'number' ? (m[6] === '%' ? `${(v * 100).toFixed(m[5] ?? 6)}%` : m[5] !== undefined || m[6] === 'f' ? v.toFixed(m[5] ?? 6) : show(v)) : show(v);
  if (m[2] && v >= 0) t = `+${t}`;
  const width = Number(m[4] || 0);
  if (t.length < width) t = m[1] === '<' || (typeof v === 'string' && m[1] !== '>') ? t.padEnd(width) : m[3] ? `${t[0] === '-' ? '-' : ''}${t.replace('-', '').padStart(width - (t[0] === '-' ? 1 : 0), '0')}` : t.padStart(width);
  return t;
}

const list = (v) => {
  if (Array.isArray(v)) return [...v];
  if (typeof v === 'string') return [...v];
  if (v instanceof Map) return [...v.keys()];
  throw new Error(`A list is needed here, but this is ${KIND(v)}.`);
};
const number = (v) => { const n = num(v); if (typeof n !== 'number') throw new Error(`A number is needed here, but this is ${KIND(v)}.`); return n; };
const several = (pick) => (...a) => { const l = a.length === 1 ? list(a[0]) : a; if (!l.length) throw new Error('This list is empty.'); return l.reduce((x, y) => (pick(number(x), number(y)) ? x : y)); };

const BUILT_IN = {
  abs: (x) => Math.abs(number(x)), min: several((a, b) => a <= b), max: several((a, b) => a >= b), len: (v) => (v instanceof Map ? v.size : list(v).length),
  round: (x, n) => { const f = 10 ** (n || 0); const y = number(x) * f; const r = Math.round(y); return (Math.abs(y % 1) === 0.5 && r % 2 ? r - 1 : r) / f; },
  int: (x) => { const n = Math.trunc(typeof x === 'string' ? Number(x) : number(x)); if (Number.isNaN(n)) throw new Error(`${show(x, true)} is not a number.`); return n; },
  float: (x) => { const n = typeof x === 'string' ? Number(x) : number(x); if (Number.isNaN(n)) throw new Error(`${show(x, true)} is not a number.`); return n; },
  str: (x) => show(x), bool: (x) => truth(x), list, tuple: (v) => tuple(...list(v || [])), sum: (v) => list(v).reduce((a, b) => a + number(b), 0),
  sorted: (v) => list(v).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)), reversed: (v) => list(v).reverse(),
  range: (a, b, c = 1) => {
    [a, b, c].forEach((x) => { if (x !== undefined && !Number.isSafeInteger(x)) throw new Error('range() needs whole numbers.'); });
    const [from, to] = b === undefined ? [0, a] : [a, b];
    if (!c || Math.abs((to - from) / c) > 1e5) throw new Error('This range is endless or too long.');
    const out = [];
    for (let i = from; c > 0 ? i < to : i > to; i += c) out.push(i);
    return out;
  },
  enumerate: (v, start = 0) => list(v).map((x, i) => tuple(i + start, x)), zip: (...v) => { const l = v.map(list); return l[0].slice(0, Math.min(...l.map((x) => x.length))).map((_, i) => tuple(...l.map((x) => x[i]))); },
};
const real = (f) => (...a) => { const y = f(...a.map(number)); if (Number.isNaN(y)) throw new Error('This calculation has no result, for example the root of a negative number.'); return y; };
const MATH = new Thing('math', {
  pi: Math.PI, tau: 2 * Math.PI, inf: Infinity, sin: real(Math.sin), cos: real(Math.cos), tan: real(Math.tan), asin: real(Math.asin), acos: real(Math.acos), atan: real(Math.atan), atan2: real(Math.atan2), sqrt: real(Math.sqrt),
  hypot: real(Math.hypot), exp: real(Math.exp), log: real(Math.log), floor: real(Math.floor), ceil: real(Math.ceil), degrees: real((x) => (x * 180) / Math.PI), radians: real((x) => (x * Math.PI) / 180), copysign: real((a, b) => Math.abs(a) * (b < 0 || Object.is(b, -0) ? -1 : 1)), fabs: real(Math.abs),
});

const METHODS = {
  list: { append: (l, x) => { l.push(x); return null; }, pop: (l, i) => { if (!l.length) throw new Error('This list is empty.'); return i === undefined ? l.pop() : l.splice(i, 1)[0]; }, insert: (l, i, x) => { l.splice(i, 0, x); return null; }, clear: (l) => { l.length = 0; return null; }, reverse: (l) => { l.reverse(); return null; }, count: (l, x) => l.filter((y) => same(x, y)).length, index: (l, x) => { const i = l.findIndex((y) => same(x, y)); if (i < 0) throw new Error(`${show(x, true)} is not in this list.`); return i; }, extend: (l, m) => { l.push(...list(m)); return null; }, sort: (l) => { l.sort((a, b) => (a < b ? -1 : a > b ? 1 : 0)); return null; } },
  dict: { get: (d, k, other = null) => (d.has(k) ? d.get(k) : other), keys: (d) => [...d.keys()], values: (d) => [...d.values()], items: (d) => [...d].map(([k, v]) => tuple(k, v)) },
  text: { upper: (t) => t.toUpperCase(), lower: (t) => t.toLowerCase(), strip: (t) => t.trim(), split: (t, by) => (by ? t.split(by) : t.trim().split(/\s+/)), join: (t, l) => list(l).map((x) => show(x)).join(t), replace: (t, a, b) => t.split(a).join(b), startswith: (t, a) => t.startsWith(a), endswith: (t, a) => t.endsWith(a) },
};

function math(sign, a, b) {
  if (sign === '+' && typeof a === 'string' && typeof b === 'string') { if (a.length + b.length > 1e5) throw new Error('This text is too long.'); return a + b; }
  if (sign === '+' && Array.isArray(a) && Array.isArray(b)) { if (a.length + b.length > 1e5) throw new Error('This list is too long.'); return a instanceof Tuple ? tuple(...a, ...b) : [...a, ...b]; }
  if (sign === '*' && (typeof a === 'string' || Array.isArray(a)) && Number.isInteger(b)) { if (a.length * b > 1e5) throw new Error('This is too long.'); return typeof a === 'string' ? a.repeat(Math.max(0, b)) : Array.from({ length: Math.max(0, b) }, () => a).flat(); }
  const x = num(a);
  const y = num(b);
  if (typeof x !== 'number' || typeof y !== 'number') throw new Error(sign === '+' && (typeof a === 'string' || typeof b === 'string') ? `A text and a number cannot be added. Write str(...) around the number, or f"...{value}".` : `"${sign}" needs two numbers, but here are ${KIND(a)} and ${KIND(b)}.`);
  if (sign === '+') return x + y;
  if (sign === '-') return x - y;
  if (sign === '*') return x * y;
  if (sign === '**') return x ** y;
  if (y === 0) throw new Error('Division by zero.');
  if (sign === '/') return x / y;
  return sign === '//' ? Math.floor(x / y) : x - y * Math.floor(x / y);
}

function near(name, names) {
  const far = (a, b) => { const d = Array.from({ length: a.length + 1 }, (_, i) => [i]); for (let j = 1; j <= b.length; j += 1) d[0][j] = j; for (let i = 1; i <= a.length; i += 1) for (let j = 1; j <= b.length; j += 1) d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1)); return d[a.length][b.length]; };
  const best = names.map((n) => [far(name.toLowerCase(), n.toLowerCase()), n]).sort((a, b) => a[0] - b[0])[0];
  return best && best[0] <= Math.max(1, Math.floor(name.length / 3)) ? ` Did you mean "${best[1]}"?` : '';
}

export function* run(code, names, modules = {}) {
  const program = parse(code);
  const all = new Map(Object.entries({ ...BUILT_IN, ...names }));
  const known = { math: MATH, ...modules };
  let depth = 0;
  let line = 1;
  const fail = (message, at) => { throw new CodeError(message, at ?? line); };
  /** Errors of commands and functions get the line they happened on. */
  const at = (n, action) => { try { return action(); } catch (e) { if (e instanceof CodeError) throw e; return fail(e instanceof RangeError ? 'Too many functions call each other here.' : e.message, n); } };

  const find = (scope, name, n) => {
    if (scope.vars.has(name)) return scope.vars.get(name);
    if (all.has(name)) return all.get(name);
    return fail(`"${name}" is not known here.${near(name, [...scope.vars.keys(), ...all.keys()])}`, n);
  };
  const put = (scope, name, v) => { (scope.outer.has(name) ? all : scope.vars).set(name, v); };
  const place = (l, i, n) => { const k = i < 0 ? l.length + i : i; if (!Number.isInteger(k) || k < 0 || k >= l.length) fail(`This list has ${l.length} ${l.length === 1 ? 'entry' : 'entries'}, so there is no number ${show(i)}. Counting starts at 0.`, n); return k; };

  function* assign(to, v, scope) {
    if (to.is === 'name') put(scope, to.name, v);
    else if (to.is === 'tuple') {
      const l = at(to.line, () => list(v));
      if (l.length !== to.items.length) fail(`${to.items.length} names, but ${l.length} values.`, to.line);
      for (let i = 0; i < l.length; i += 1) yield* assign(to.items[i], l[i], scope);
    } else {
      const of = yield* value(to.of, scope);
      const key = yield* value(to.at, scope);
      if (of instanceof Map) of.set(key, v);
      else if (Array.isArray(of) && !(of instanceof Tuple)) of[place(of, key, to.line)] = v;
      else fail(`Entries of ${KIND(of)} cannot be changed.`, to.line);
    }
  }

  function* call(x, scope) {
    const args = [];
    const named = {};
    let f;
    let own = null;
    if (x.of.is === 'dot') {
      own = yield* value(x.of.of, scope);
      const { name } = x.of;
      if (own instanceof Thing) {
        if (!Object.hasOwn(own.members, name)) fail(`${own.name} has no command "${name}".${near(name, Object.keys(own.members))}`, x.line);
        f = own.members[name];
      } else {
        if (own instanceof Tuple && !['count', 'index'].includes(name)) fail(`A tuple cannot be changed with ${name}().`, x.line);
        const kind = Array.isArray(own) ? 'list' : own instanceof Map ? 'dict' : typeof own === 'string' ? 'text' : null;
        if (!kind || !Object.hasOwn(METHODS[kind], name)) fail(`${KIND(own)} has no command "${name}".`, x.line);
        const target = own;
        f = (...a) => METHODS[kind][name](target, ...a);
      }
    } else f = yield* value(x.of, scope);
    for (const a of x.args) args.push(yield* value(a, scope));
    for (const [n, a] of x.named) named[n] = yield* value(a, scope);
    if (f instanceof Func) {
      const { params, body, name } = f.def;
      const vars = new Map();
      if (args.length > params.length) fail(`${name}() takes ${params.length} ${params.length === 1 ? 'value' : 'values'}, but ${args.length} were given.`, x.line);
      Object.keys(named).forEach((n) => { if (!params.some((p) => p.name === n)) fail(`${name}() has no input "${n}".`, x.line); });
      for (let i = 0; i < params.length; i += 1) {
        const p = params[i];
        if (i < args.length) vars.set(p.name, args[i]);
        else if (p.name in named) vars.set(p.name, named[p.name]);
        else if (p.other) vars.set(p.name, yield* value(p.other, f.home));
        else fail(`${name}() also needs "${p.name}".`, x.line);
      }
      depth += 1;
      if (depth > 80) fail(`${name}() keeps calling itself and never ends.`, x.line);
      const inner = { vars, outer: new Set() };
      const end = yield* block(body, inner);
      depth -= 1;
      return end?.is === 'return' ? end.value : null;
    }
    if (typeof f !== 'function') fail(`${x.of.name || 'This'} is ${KIND(f)}, not something that can be called with ().`, x.line);
    const out = at(x.line, () => (x.named.length ? f(...args, new Named(named)) : f(...args)));
    if (out && typeof out === 'object' && typeof out.done === 'function') {
      yield { line: x.line, wait: out };
      return at(x.line, () => (out.value ? out.value() : null)) ?? null;
    }
    // Long lists take real time. The one who runs the program counts it, so that the page stays alive.
    const size = Math.max(Array.isArray(out) ? out.length : 0, ...args.map((a) => (Array.isArray(a) ? a.length : 0)));
    if (size > 200) yield { line: x.line, cost: size / 100 };
    return out === undefined ? null : out;
  }

  function* value(x, scope) {
    switch (x.is) {
      case 'value': return x.value;
      case 'name': return find(scope, x.name, x.line);
      case 'list': { const out = []; for (const i of x.items) out.push(yield* value(i, scope)); return out; }
      case 'tuple': { const out = tuple(); for (const i of x.items) out.push(yield* value(i, scope)); return out; }
      case 'dict': { const out = new Map(); for (const [k, v] of x.pairs) out.set(yield* value(k, scope), yield* value(v, scope)); return out; }
      case 'each': {
        const out = [];
        const inner = { vars: new Map(scope.vars), outer: scope.outer };
        const over = yield* value(x.over, scope);
        for (const i of at(x.line, () => list(over))) { yield { line: x.line, cost: 0.2 }; yield* assign(x.into, i, inner); if (!x.test || truth(yield* value(x.test, inner))) out.push(yield* value(x.value, inner)); }
        return out;
      }
      case 'mixed': { let out = ''; for (const p of x.pieces) { if (typeof p === 'string') out += p; else { const v = yield* value(p.value, scope); out += at(x.line, () => form(v, p.form)); } } return out; }
      case 'minus': { const v = yield* value(x.value, scope); return at(x.line, () => -number(v)); }
      case 'not': return !truth(yield* value(x.value, scope));
      case 'logic': { const a = yield* value(x.left, scope); return truth(a) === (x.sign === 'and') ? yield* value(x.right, scope) : a; }
      case 'math': { const a = yield* value(x.left, scope); const b = yield* value(x.right, scope); return at(x.line, () => math(x.sign, a, b)); }
      case 'choose': return truth(yield* value(x.test, scope)) ? yield* value(x.yes, scope) : yield* value(x.no, scope);
      case 'compare': {
        let a = yield* value(x.first, scope);
        for (const [sign, right] of x.chain) {
          const b = yield* value(right, scope);
          let ok;
          if (sign === 'is') ok = a === b;
          else if (sign === 'is not') ok = a !== b;
          else if (sign === '==') ok = same(a, b);
          else if (sign === '!=') ok = !same(a, b);
          else if (sign === 'in' || sign === 'not in') { const l = b; const there = at(x.line, () => (typeof l === 'string' ? l.includes(show(a)) : list(l).some((y) => same(a, y)))); ok = there === (sign === 'in'); } else {
            const p = num(a);
            const q = num(b);
            if (typeof p !== typeof q || !['number', 'string'].includes(typeof p)) fail(`"${sign}" cannot compare ${KIND(a)} with ${KIND(b)}.${a === null || b === null ? ' A sensor that sees nothing answers None: check for that first.' : ''}`, x.line);
            ok = sign === '<' ? p < q : sign === '>' ? p > q : sign === '<=' ? p <= q : p >= q;
          }
          if (!ok) return false;
          a = b;
        }
        return true;
      }
      case 'index': {
        const of = yield* value(x.of, scope);
        const key = yield* value(x.at, scope);
        if (of instanceof Map) { if (!of.has(key)) fail(`There is no ${show(key, true)} in this dictionary.`, x.line); return of.get(key); }
        if (!Array.isArray(of) && typeof of !== 'string') fail(`${KIND(of)} has no entries.`, x.line);
        return of[place(of, key, x.line)];
      }
      case 'slice': { const of = yield* value(x.of, scope); const a = x.from && (yield* value(x.from, scope)); const b = x.to && (yield* value(x.to, scope)); if (!Array.isArray(of) && typeof of !== 'string') fail(`${KIND(of)} has no entries.`, x.line); return typeof of === 'string' ? of.slice(a ?? 0, b ?? undefined) : [...of].slice(a ?? 0, b ?? undefined); }
      case 'dot': {
        const of = yield* value(x.of, scope);
        if (of instanceof Thing && Object.hasOwn(of.members, x.name)) return of.members[x.name];
        return fail(`${of instanceof Thing ? of.name : KIND(of)} has no "${x.name}".${of instanceof Thing ? near(x.name, Object.keys(of.members)) : ''}`, x.line);
      }
      case 'call': return yield* call(x, scope);
      default: return fail('This is not understood.', x.line);
    }
  }

  function* block(body, scope) {
    for (const s of body) {
      line = s.line;
      if (s.is !== 'def') yield { line: s.line, vars: scope.vars };
      switch (s.is) {
        case 'do': {
          const v = yield* value(s.value, scope);
          if (s.value.is === 'dot' && s.value.of.name === 'robot' && typeof v === 'function') fail(`Use robot.${s.value.name}() to run this command.`, s.line);
          break;
        }
        case 'set': { const v = yield* value(s.value, scope); for (const t of s.to) yield* assign(t, v, scope); break; }
        case 'change': {
          // a[i()] += 1 calls i() once: find the place first, then read and write it.
          let to = s.to;
          if (to.is === 'index') to = { ...to, of: { is: 'value', value: yield* value(to.of, scope), line: to.line }, at: { is: 'value', value: yield* value(to.at, scope), line: to.line } };
          const a = yield* value(to, scope);
          const b = yield* value(s.value, scope);
          yield* assign(to, at(s.line, () => math(s.sign, a, b)), scope);
          break;
        }
        case 'if': {
          let done = false;
          for (const [test, then] of s.branches) if (truth(yield* value(test, scope))) { const end = yield* block(then, scope); if (end) return end; done = true; break; }
          if (!done) { const end = yield* block(s.other, scope); if (end) return end; }
          break;
        }
        case 'while':
          while (truth(yield* value(s.test, scope))) {
            const end = yield* block(s.body, scope);
            if (end?.is === 'break') break;
            if (end?.is === 'return') return end;
            line = s.line;
            yield { line: s.line, vars: scope.vars };
          }
          break;
        case 'for': {
          const over = yield* value(s.over, scope);
          for (const v of at(s.line, () => list(over))) {
            yield* assign(s.into, v, scope);
            const end = yield* block(s.body, scope);
            if (end?.is === 'break') break;
            if (end?.is === 'return') return end;
          }
          break;
        }
        case 'def': put(scope, s.name, new Func(s, scope)); break;
        case 'return': return { is: 'return', value: s.value ? yield* value(s.value, scope) : null };
        case 'break': case 'continue': return { is: s.is };
        case 'global': s.names.forEach((n) => scope.outer.add(n)); break;
        case 'import': case 'from': {
          const m = Object.hasOwn(known, s.module) ? known[s.module] : null;
          if (!m) fail(`The module "${s.module}" is not here. You can use: ${Object.keys(known).join(', ')}.`, s.line);
          if (s.is === 'import') put(scope, s.as, m);
          else if (s.names[0] === '*') Object.entries(m.members).forEach(([n, v]) => put(scope, n, v));
          else s.names.forEach(([n, as]) => { if (!Object.hasOwn(m.members, n)) fail(`${s.module} has no "${n}".${near(n, Object.keys(m.members))}`, s.line); put(scope, as, m.members[n]); });
          break;
        }
        default:
      }
    }
    return null;
  }
  const end = yield* block(program, { vars: all, outer: new Set() });
  return end;
}

/** Inputs given by name, as in move(elbow=40). Always the last argument of a command. */
export class Named { constructor(values) { this.values = values; } }
/** Splits the arguments of a command: inputs(args, ['x', 'y'], { y: 0 }) gives an object, and says what is missing or unknown. */
export function inputs(args, names, others = {}) {
  const last = args[args.length - 1] instanceof Named ? args[args.length - 1].values : {};
  const plain = args[args.length - 1] instanceof Named ? args.slice(0, -1) : args;
  if (plain.length > names.length) throw new Error(names.length ? `This command takes ${names.length === 1 ? 'one value' : `${names.length} values`}: ${names.join(', ')}.` : 'This command takes no values.');
  const out = { ...others };
  plain.forEach((v, i) => { out[names[i]] = v; });
  Object.entries(last).forEach(([k, v]) => { if (!names.includes(k)) throw new Error(`There is no "${k}" here.${near(k, names)} Possible: ${names.join(', ')}.`); out[k] = v; });
  names.forEach((n) => { if (out[n] === undefined) throw new Error(`The value for "${n}" is missing.`); });
  return out;
}
export const asNumber = (v, name) => { const n = num(v); if (typeof n !== 'number' || !Number.isFinite(n)) throw new Error(`"${name}" must be a number, but it is ${KIND(v)}.`); return n; };
