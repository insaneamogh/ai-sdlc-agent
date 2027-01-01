import { execFileSync } from 'node:child_process';
import { describe, expect, it } from 'vitest';
import { CodeError, inputs, run, show, Thing } from './lang';

const go = (code, names = {}) => {
  const said = [];
  const all = { print: (...a) => { said.push(a.map((x) => show(x)).join(' ')); }, ...names };
  let n = 0;
  for (const step of run(code, all)) { n += 1; if (n > 200000) throw new Error('endless'); if (step.wait) { while (!step.wait.done()); } }
  return said.join('\n');
};
const wrong = (code, names) => { try { go(code, names); } catch (e) { return e instanceof CodeError ? `${e.line}: ${e.message}` : `?? ${e.stack}`; } return 'no error'; };

const PROGRAMS = [`
a = [1]
print(a is a, a is not [1], [1] is [1], [1] == (1,))
print({"x": [1]} == {"x": [1]}, {"x": 1} != {"y": 1})
`, `
def fib(n):
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)
print([fib(i) for i in range(12) if i % 2 == 0], fib(9))
`, `
total = 0
for i, name in enumerate(["a", "b", "c"], 1):
    if name == "b":
        continue
    total += i * 2
print(total, -7 // 2, -7 % 3, 2 ** 10, 7 / 2, 1 < 2 < 3, 1 < 2 > 3)
x, y = 3, 4
x, y = y, x
print(f"{x:.2f} and {y:5d}|{'hi':>4}|{0.256:.1%}", (x, y), [x, [y]], {"k": 1.5, "l": None})
`, `
items = [3, 1, 2]
items.append(9)
items[0] = 7
items[-1] += 1
print(items, sorted(items), items[1:3], len(items), sum(items), max(items), min(4, 2), 5 in items, 7 not in items)
d = {"a": 1}
d["b"] = 2
for k, v in d.items():
    print(k, v)
print(d.get("z", 0), "x" * 3, "a b".split(), "-".join(["1", "2"]), round(2.5), round(3.14159, 2), int("4"), abs(-2.5))
`, `
import math
count = 0
def bump(by=1):
    global count
    count += by
    return count
while True:
    bump()
    if count >= 5: break
bump(by=10)
print(count, round(math.sin(math.pi / 6), 3), "yes" if count > 3 and not False else "no", None is None, "" or "other")
a = b = 2
print(a + b, (1 +
  2), "it's", 'say "x"', 1e3, 0.1 + 0.2 != 0.3)
`, `
n = 0
def where():
    global n
    n += 1
    return 0
a = [5]
a[where()] += 2
d = {"k": 1}
d["k"] *= 4
print(a, n, d)
`];

describe('the robot language', () => {
  it('does what Python does', () => {
    for (const p of PROGRAMS) expect(go(p)).toBe(execFileSync('python3', ['-c', p]).toString().trim().replace(/\b(\d+)\.0\b/g, '$1'));
  });
  it('says what is wrong and where', () => {
    expect(wrong('x = 1\nif x > 0\n    print(x)')).toBe('2: A colon ":" is missing at the end of the "if" line.');
    expect(wrong('while True:\nprint(1)')).toMatch(/^2: .*indented by 4 spaces/);
    expect(wrong('speed = 3\nprint(sped)')).toBe('2: "sped" is not known here. Did you mean "speed"?');
    expect(wrong('robot.foward(1)', { robot: new Thing('robot', { forward: () => null }) })).toBe('1: robot has no command "foward". Did you mean "forward"?');
    expect(wrong('print("a" + 1)')).toMatch(/^1: A text and a number/);
    expect(wrong('x = [1]\nx[3]')).toMatch(/^2: This list has 1 entry/);
    expect(wrong('if None < 3: pass')).toMatch(/sees nothing answers None/);
    expect(wrong('def f():\n    f()\nf()')).toMatch(/never ends/);
    expect(wrong('print("abc)')).toMatch(/closing quote/);
    expect(wrong('class A:\n    pass')).toMatch(/not part of the robot language/);
    expect(wrong('import os')).toMatch(/"os" is not here/);
    expect(wrong('range(9007199254740992, 9007199254740994)')).toMatch(/^1: /);
    expect(wrong('range(1000000)')).toMatch(/too long/);
    expect(wrong('if x = 2:\n    pass')).toMatch(/^1: .*==/);
    expect(wrong('if True:\n    x = 1\n        print(x)')).toMatch(/^3: Unexpected indentation/);
    expect(wrong('print(\n1\n2')).toMatch(/^1: .*bracket/);
    expect(wrong('(1,).append(2)')).toMatch(/tuple/);
    expect(wrong('1 / 0')).toBe('1: Division by zero.');
  });
  it('reaches nothing outside', () => {
    for (const code of ['robot.constructor', 'robot.__proto__', '"".constructor("x")', '[].constructor', 'print.constructor("return 1")()', 'robot.members', 'toString()', '{}.hasOwnProperty("a")']) expect(wrong(code, { robot: new Thing('robot', { go: () => null }) })).toMatch(/^1: /);
  });
  it('waits for commands that take time, and hands over named inputs', () => {
    let left = 3;
    const seen = [];
    const robot = new Thing('robot', { move: (...a) => { seen.push(inputs(a, ['x', 'y'], { y: 0 })); return { done: () => { left -= 1; return left <= 0; }, value: () => 'there' }; } });
    expect(go('print(robot.move(1, y=2))', { robot })).toBe('there');
    expect(seen).toEqual([{ x: 1, y: 2 }]);
    expect(wrong('robot.move(1, z=2)', { robot })).toMatch(/There is no "z" here/);
    expect(wrong('robot.move()', { robot })).toMatch(/value for "x" is missing/);
  });
});
