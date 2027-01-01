import { describe, expect, it } from 'vitest';
import { createSketch } from './sketch';

const run = (body, top = '', more = {}) => createSketch({ code: `${top}\nvoid setup(){${body}} void loop(){}`, ...more }).advance(3e6, 100000).serial.trim().split('\n').join('|');

describe('the C++ people write for real boards', () => {
  it('carries out macros as text, like a compiler', () => {
    expect(run('Serial.println(FAR); Serial.println(2 * SUM); Serial.println(SQ(1 + 2)); Serial.println(ON ? 1 : 0);', '#define NEAR 30\n#define FAR NEAR+20 // cm\n#define SUM 1+1\n#define SQ(x) ((x)*(x))\n#define ON true')).toBe('50|3|9|1');
  });
  it('reads only the branch of #if that counts', () => {
    expect(run('Serial.println(A); Serial.println(B);', '#ifdef ESP32\nint A = 1;\n#else\nint A = 2;\n#endif\n#define V 3\n#if defined(V) && V > 2\nint B = 7;\n#elif 1\nint B = 8;\n#endif')).toBe('2|7');
  });
  it('knows classes, constructors, methods and arrays of objects', () => {
    const top = `class Motor { public: Motor(int p, int s = 5) : pin(p), speed(s) { made++; } void faster(int by = 1); int get() const { return speed; } static int made; private: int pin; int speed; };
      int Motor::made = 0;
      void Motor::faster(int by) { speed += by; this->pin++; }
      struct Point { int x; float y; };
      Motor both[2] = { Motor(3), Motor(4, 9) }; Point p = {1, 2.5};`;
    expect(run('both[0].faster(); both[1].faster(3); Serial.println(both[0].get()); Serial.println(both[1].get()); Point q = p; q.x = 8; Serial.println(p.x); Serial.println(q.x); Serial.println(q.y);', top)).toBe('6|12|1|8|2.50');
  });
  it('follows references and pointers', () => {
    expect(run('int a = 1, b = 2; swap(a, b); Serial.println(a); add(&a); Serial.println(a); int v[3] = {4, 5, 6}; int *p = v; p++; Serial.println(*p); Serial.println(p[1]); Serial.println(sum(v, 3));',
      'void swap(int &x, int &y) { int t = x; x = y; y = t; }\nvoid add(int *n) { *n += 10; }\nint sum(int list[], int n) { int s = 0; for (int i = 0; i < n; i++) s += list[i]; return s; }')).toBe('2|12|5|6|15');
  });
  it('knows enums, switch ranges, tables of tables and loops over arrays', () => {
    expect(run('for (int n : list) Serial.println(n); Serial.println(grid[1][2]); switch (45) { case 0 ... 39: Serial.println("low"); break; case 40 ... 69: Serial.println("mid"); break; } state = TURN; Serial.println(state);',
      'enum State { WAIT, GO, TURN };\nState state = WAIT;\nint list[] = {3, 4};\nconst int grid[2][3] = {{1, 2, 3}, {4, 5, 6}};')).toBe('3|4|6|mid|2');
  });
  it('works with String as Arduino does', () => {
    expect(run('String s = "Go"; s += 7; s += \'!\'; Serial.println(s); Serial.println(s.indexOf("7")); Serial.println(s.substring(0, 2) == "Go"); Serial.println(String(3.14159, 3)); char b[16]; sprintf(b, "%03d:%s", 7, "ok"); Serial.println(b); Serial.println(strcmp(b, "007:ok"));')).toBe('Go7!|2|1|3.142|007:ok|0');
  });
  it('waits for input the way the real calls do', () => {
    const s = createSketch({ code: 'void setup(){} void loop(){ if (Serial.available()) { String w = Serial.readStringUntil(\';\'); int n = Serial.parseInt(); Serial.print(w); Serial.println(n * 2); } }' });
    s.advance(1000); s.input = 'left;21\n'; s.advance(3e6, 100000);
    expect(s.serial).toMatch(/^left42\n/);
  });
  it('reads the other files of a project', () => {
    expect(run('Serial.println(twice(LIMIT));', '#include "motor.h"', { files: { 'src/motor.h': '#pragma once\n#define LIMIT 21\nint twice(int);', 'src/motor.cpp': '#include "motor.h"\nint twice(int n) { return n * 2; }' } })).toBe('42');
  });
  it('names what is missing instead of guessing', () => {
    expect(() => run('', '#include <Wire.h>')).toThrow(/does not include Wire/);
    const s = createSketch({ loose: true, code: '#include <Wire.h>\n#include <Gyro.h>\nGyro gyro(3);\nvoid setup(){ Wire.begin(); gyro.start(); Serial.println(gyro.angle()); } void loop(){}' });
    expect(s.advance(1e5).serial).toBe('0\n');
    expect([...s.program.missing.keys()]).toEqual(['Wire', 'Gyro']);
    expect([...s.notes.keys()].join()).toMatch(/Gyro/);
    expect(() => createSketch({ loose: true, code: 'void setup(){ digitalWriet(3, HIGH); } void loop(){}' }).advance(1e5)).toThrow(/Line 1. Unknown function "digitalWriet"/);
  });
  it('says where a mistake is, also in another file', () => {
    expect(() => createSketch({ code: 'void setup(){}\nint x = ;\nvoid loop(){}' })).toThrow(/Line 2/);
    expect(() => createSketch({ code: '#include "a.h"\nvoid setup(){} void loop(){}', files: { 'a.h': '\n\nint f = ;' } })).toThrow(/a\.h, line 3/);
    expect(() => run('dive();', 'void dive() { dive(); }')).toThrow(/calls itself/);
  });
  it('never hangs on a program that is broken or hostile', () => {
    const began = performance.now();
    for (const code of ['void loop(){ auto x = [', 'class A : public B', 'using Foo::bar', 'void loop(){ f(', 'struct', 'enum E {', 'void loop(){ for (int i', 'typedef void (*f)(', 'template <class T']) expect(() => createSketch({ code, loose: true }).advance(1e5)).toThrow();
    const doubling = Array.from({ length: 30 }, (_, i) => `#define M${i + 1} M${i} M${i}`).join('\n');
    expect(() => createSketch({ code: `#define M0\n${doubling}\nvoid loop(){ M30 }` })).toThrow(/unfold/);
    expect(() => createSketch({ code: 'class A : public A {}; A a; void setup(){} void loop(){}' }).advance(1e5)).not.toThrow();
    expect(() => createSketch({ code: 'int grid[256][256][4096]; void loop(){}' }).advance(1e5)).toThrow(/memory/);
    expect(() => createSketch({ code: 'struct Big { int x[4000]; }; Big all[4000]; void loop(){}' }).advance(1e5)).toThrow(/memory/);
    const s = createSketch({ code: '#include <LiquidCrystal_I2C.h>\nLiquidCrystal_I2C lcd(39, 1000000, 1000);\nvoid setup(){ lcd.setCursor(-5, 99); lcd.print("hi"); } void loop(){ LiquidCrystal_I2C more(39, 16, 2); }' }).advance(1e5);
    expect(s.screens.length).toBeLessThan(5);
    expect(s.screens[0].rows.join('').length).toBeLessThan(200);
    expect(performance.now() - began).toBeLessThan(4000);
  });
  it('ends for good after a mistake', () => {
    const s = createSketch({ code: 'void loop(){ int a[1]; a[2] = 0; }' });
    expect(() => s.advance(1e5)).toThrow(/out of range/);
    expect(() => s.advance(1e5)).toThrow(/ended/);
  });
});

it('keeps wide integers exact through 2^53 and stops beyond it', () => {
  expect(run(`uint64_t t=1ULL<<40; long long n=-5000000000ll;
    int64_t x=t+3; Serial.println(x); Serial.println(n*3); Serial.println(x>>32);
    Serial.println(sizeof(t)+sizeof(n)+sizeof(int64_t)); Serial.println(1LL<<53);
    Serial.println((9007199254740992LL-1)/3);`)).toBe('1099511627779|-15000000000|256|24|9007199254740992|3002399751580330');
  for (const body of ['uint64_t x=0; --x;', 'long long n=9007199254740993LL;', 'int64_t x=1LL<<53; ++x;', 'long long x=-(1LL<<53); --x;', 'uint64_t t=100000000ULL*100000000;'])
    expect(() => run(body)).toThrow(/Line 2.*64-bit.*2\^53/);
});

it('round trips all eight bytes of a signed time', () => {
  expect(run('int64_t t=-5000000000LL; EEPROM.put(0,t); t=0; EEPROM.get(0,t); Serial.println(t);', '#include <EEPROM.h>')).toBe('-5000000000');
});

it('respects buffer byte counts, pointer width and unsigned delays', () => {
  expect(run(`char buf[8]; Serial.println(snprintf(buf,4,"abcdef")); Serial.println(buf);
    byte a[]={7,8,9}; memset(a,0,1); Serial.println(a[2]); Serial.println(sizeof(void*));
    delay(-1); Serial.println(1);`, '', { board: 'esp32' })).toBe('6|abc|9|4');
  expect(run('delay(-1); Serial.println(1);')).toBe('');
});

it('reads flash tables by address and copies edited Strings with a terminator', () => {
  expect(run(`Serial.println(pgm_read_byte(&wave[1])); Serial.println(pgm_read_word(words+1));
    Serial.println(pgm_read_float_near(values)); Serial.println(pgm_read_dword(big));
    String s=F("hello"); s[0]='H'; char buf[4]; s.toCharArray(buf,4); Serial.println(buf);`,
  `const byte wave[] PROGMEM={1,23}; const word words[] PROGMEM={0,4567};
   const float values[] PROGMEM={1.25}; const uint32_t big[] PROGMEM={70000};`)).toBe('23|4567|1.25|70000|Hel');
});

it('shares EEPROM bytes across numbers, updates and struct copies', () => {
  expect(run(`Data d={513,1.25}; EEPROM.put(7,d); d.x=0; d.y=0;
    Serial.println(EEPROM.read(8)); EEPROM.update(7,9); EEPROM.write(8,3); EEPROM.get(7,d);
    Serial.println(d.x); Serial.println(d.y); float f; EEPROM.get(9,f); Serial.println(f);
    EEPROM.put(0,1234); Serial.println(EEPROM.read(0));`,
  '#include <EEPROM.h>\nstruct Data { int x; float y; };')).toBe('2|777|1.25|1.25|210');
});

it('keeps missing headers from masking unrelated mistakes in Run', () => {
  for (const [body, suggestion] of [
    ['Serail.println(42);', 'Serial'], ['digitalWriet(3,HIGH);', 'digitalWrite'], ['digitalWrit(3,HIGH);', 'digitalWrite'],
    ['int motorSpeed; motorSped++;', 'motorSpeed'], ['int x=HIG;', 'HIGH'], ['Servoo obj;', 'Servo'],
    ['Serial.prinln(42);', 'Serial.println'],
  ]) {
    expect(() => run(body, '#include <Wire.h>', { loose: true })).toThrow(new RegExp('Line 2. Unknown.*Did you mean ' + suggestion + '\\?'));
  }
  expect(() => run('Serial.println(1/0);', '', { loose: true })).toThrow(/Line 2.*divide by zero/);
  const s = createSketch({ loose: true, code: '#include <Wire.h>\nvoid setup(){\nWire.begin();\n} void loop(){}' }).advance(10000);
  expect([...s.notes]).toEqual([[expect.stringContaining('Wire.begin'), 3]]);
});

it('reads a number back from an ESP32 EEPROM block', () => {
  expect(run('EEPROM.begin(1024); uint32_t n=70000; EEPROM.put(20,n); EEPROM.commit(); n=0; EEPROM.get(20,n); Serial.println(n);',
    '#include <EEPROM.h>', { board: 'esp32' })).toBe('70000');
});

it('lists missing library names and board buses at the lines that use them', () => {
  const s = createSketch({ loose: true, code: `#include <Panel.h>
    Screen lcd(32,&Wire); Server server(80);
    Driver pwm=Driver();
    void setup(){
      WiFi.mode(WIFI_AP);
      makeKeymap(1);
      Serial.println(7);
    } void loop(){}` }).advance(10000);
  expect(s.serial).toBe('7\n');
  for (const [name, line] of [['Screen', 2], ['Server', 2], ['Wire', 2], ['Driver', 3], ['WiFi.mode', 5], ['WIFI_AP', 5], ['makeKeymap', 6]])
    expect([...s.notes]).toContainEqual([expect.stringContaining(name), line]);
  expect(run('SPI.begin(); Wire.begin(); Serial.println(8);', '', { loose: true })).toBe('8');
  for (const body of ['sonar.read();', 'Serial.println(mispelt);', 'BadType obj;', 'makeKeymap(1);'])
    expect(() => run(body, '', { loose: true })).toThrow(/Line 2. Unknown/);
});
