import { it, expect } from 'vitest';
import { createSketch } from './sketch';
import { part } from './circuit';

function run(body, board = 'uno', extra = '') {
  return createSketch({ code: extra + '\nvoid setup(){' + body + '} void loop(){}', board }).advance(100000);
}

it('wraps int at the board width and truncates division toward zero', () => {
  const body = 'int x=32767; Serial.println(++x); Serial.println(-7/3); byte b=255; Serial.println(++b);';
  expect(run(body).serial).toBe('' + -32768 + '\n-2\n0\n');
  expect(run(body, 'esp32').serial).toBe('32768\n-2\n0\n');
});
it('uses array elements, casts, functions, static locals and control flow', () => {
  const s = run(`int xs[]={1,2,3}; int x=0;
    for(int i=0; i<3; i++){ if(i==1) continue; x+=xs[i]; }
    do { x++; } while(x<6);
    switch(x){case 6: x<<=1; break; default: x=0;}
    Serial.println(x==12 ? next() : 0); Serial.println(next());
    Serial.println((float)x/5); Serial.println(String("ok"));`, 'uno',
  '#define START 3\nint next(){static int n=START;return n++;}');
  expect(s.serial).toBe('3\n4\n2.40\nok\n');
});
it('suspends on delay and advances millis', () => {
  const s = createSketch({ code: 'void loop(){delay(100);Serial.println(millis());}' });
  s.advance(99999); expect(s.serial).toBe('');
  s.advance(500); expect(s.serial).toBe('100\n');
});
it('yields even for empty loops and reports the line of a missing semicolon', () => {
  expect(createSketch({ code: 'void loop(){while(true){}}' }).advance(1e9, 25).us).toBeLessThan(3000);
  expect(() => createSketch({ code: 'void loop(){\n int x=0\n}' })).toThrow(/Line 2.*semicolon/);
});
it('services an interrupt during delay once per falling edge', () => {
  const button = part('button');
  const s = createSketch({ parts: [button], wires: [['button.a', 'board.2'], ['button.b', 'board.GND']],
    code: `volatile int n=0; void hit(){n++;} void setup(){ pinMode(2,INPUT_PULLUP);
    attachInterrupt(digitalPinToInterrupt(2),hit,FALLING); } void loop(){delay(500);}` });
  s.advance(10000); button.pressed = true; s.refresh(); s.advance(5000);
  expect(s.get('n')).toBe(1);
  button.pressed = false; s.refresh(); s.advance(5000);
  expect(s.get('n')).toBe(1);
});

it('handles array size, unsigned rollover and logical short circuiting', () => {
  const s = run(`int pins[] = {3, 5, 6, 9, 10, 11};
    Serial.println(sizeof(pins)/sizeof(int));
    unsigned long clock = 0xFFFFFFFFUL;
    Serial.println(++clock);
    int i = 0; if(false && ++i) i = 7; Serial.println(i);`);
  expect(s.serial).toBe('6\n0\n0\n');
});
it('reads serial bytes, controls a servo and stops a timed tone', () => {
  const s = createSketch({ code: `#include <Servo.h>
    Servo arm; void setup() {arm.attach(3); arm.write(120); Serial.println(arm.read()); arm.detach(); tone(4, 880, 10);}
    void loop(){ if (Serial.available()) Serial.println((char)Serial.read()); }` });
  s.input = 'a';
  s.advance(3000);
  expect(s.serial).toBe('120\na\n');
  expect(s.circuit.pins[3].servo).toBeUndefined();
  expect(s.circuit.pins[4].tone).toBe(880);
  s.advance(20000);
  expect(s.circuit.pins[4].tone).toBeUndefined();
});
it('identifies invalid interrupts and missing arguments on the right line', () => {
  expect(run('attachInterrupt(5, hit, RISING);', 'uno', 'void hit(){}').circuit.faults.join()).toMatch(/pin 2 or 3/);
  expect(() => run('digitalWrite(3);')).toThrow(/Line 2.*needs/);
});

it('steps over a wait and measures pulse width on a connected tone pin', () => {
  const s = createSketch({ wires: [['board.3', 'board.2']], code: `void loop(){
  tone(3, 1000);
  delay(50);
  Serial.println(pulseIn(2, HIGH, 3000));
}` });
  s.step(); expect(s.line).toBe(2);
  s.step(); expect(s.line).toBe(3);
  s.step(); expect(s.us).toBeGreaterThanOrEqual(50000);
  s.advance(5000);
  expect(s.plot).toEqual([500]);
});
