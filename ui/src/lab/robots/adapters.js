import { parse } from './lang';

/**
 * Files that give a real robot the same commands as the simulated one, so a program runs on both. Each is one readable file:
 * people should be able to see everything that moves their hardware.
 */
const ROVER = `# robot.py: the rover commands for an ESP32 with MicroPython.
# Change the pin numbers and the three sizes to fit your rover. Lift the wheels off the table for the first test.
from machine import I2C, PWM, Pin, time_pulse_us
import time as clock

WHEEL_RADIUS = 0.033      # metres
TRACK = 0.162             # metres between the wheels
COUNTS = 960              # encoder counts per turn of a wheel (one channel, rising and falling edge)
TOP_SPEED = 0.7           # m/s at full power
LEFT = {"pwm": 25, "a": 26, "b": 27, "encoder": 34, "direction": 35}
RIGHT = {"pwm": 14, "a": 32, "b": 13, "encoder": 36, "direction": 39}
STANDBY, TRIGGER, ECHO = 33, 18, 19   # ECHO gives 5 V: use a voltage divider (1 k and 2 k) in front of the ESP32
SDA, SCL, GYRO = 21, 22, 0x68         # MPU-6050


def limit(value, low, high):
    if not low <= value <= high:
        print("limited", value, "to", low, "...", high)
    if value != value:   # not a number
        raise ValueError("not a number")
    return max(low, min(high, value))


class Wheel:
    def __init__(self, pins):
        self.pwm = PWM(Pin(pins["pwm"]), freq=20000)
        self.a, self.b = Pin(pins["a"], Pin.OUT), Pin(pins["b"], Pin.OUT)
        self.direction = Pin(pins["direction"], Pin.IN)
        self.encoder = Pin(pins["encoder"], Pin.IN)
        self.count, self.last, self.sum, self.now, self.want = 0, 0, 0.0, 0.0, 0.0
        self.encoder.irq(self.step, Pin.IRQ_RISING | Pin.IRQ_FALLING)
        self.power(0)

    def step(self, pin):
        self.count += 1 if pin.value() != self.direction.value() else -1

    def power(self, part):
        part = max(-1.0, min(1.0, part))
        self.a.value(part > 0)
        self.b.value(part < 0)
        self.pwm.duty_u16(int(abs(part) * 65535))

    def metres(self):
        return self.count / COUNTS * 6.2832 * WHEEL_RADIUS

    def control(self, dt):
        here = self.metres()
        self.now += ((here - self.last) / dt - self.now) * 0.4
        self.last = here
        if self.want == 0:
            self.sum = 0.0
            self.power(0)
            return
        off = self.want - self.now
        self.sum = max(-0.5, min(0.5, self.sum + off * dt * 4))
        self.power(self.want / TOP_SPEED + off * 0.8 + self.sum)


class Robot:
    def __init__(self):
        self.left, self.right = Wheel(LEFT), Wheel(RIGHT)
        self.trigger, self.echo = Pin(TRIGGER, Pin.OUT), Pin(ECHO, Pin.IN)
        self.bus = I2C(0, sda=Pin(SDA), scl=Pin(SCL), freq=400000)
        self.bus.writeto_mem(GYRO, 0x6B, b"\\x00")
        self.angle, self.bias = 0.0, 0.0
        self.bias = sum(self.rate() for _ in range(200)) / 200   # keep it still while it starts
        self.at = clock.ticks_us()
        self.standby = Pin(STANDBY, Pin.OUT)
        self.standby.value(1)

    def off(self):
        """Cuts the motor power at once. Reads no sensor, so it also works when one of them failed."""
        self.standby.value(0)
        for wheel in (self.left, self.right):
            wheel.want = 0
            wheel.pwm.duty_u16(0)

    def rate(self):
        raw = self.bus.readfrom_mem(GYRO, 0x47, 2)
        value = raw[0] << 8 | raw[1]
        return (value - 65536 if value > 32767 else value) / 131 - self.bias

    def run(self):
        """One round of the control loop, at most every 10 ms. wait() calls it all the time."""
        now = clock.ticks_us()
        dt = clock.ticks_diff(now, self.at) / 1e6
        if dt < 0.01:
            return
        self.at = now
        self.angle += self.rate() * dt
        self.left.control(dt)
        self.right.control(dt)

    def drive(self, left, right):
        self.left.want = limit(left, -TOP_SPEED, TOP_SPEED)
        self.right.want = limit(right, -TOP_SPEED, TOP_SPEED)

    def stop(self):
        self.drive(0, 0)
        self.left.power(0)
        self.right.power(0)
        wait(0.2)

    def forward(self, distance, speed=0.3):
        distance, speed = limit(distance, -5, 5), limit(speed, 0.05, TOP_SPEED)
        start, aim, way = sum(self.wheels()) / 2, self.angle, 1 if distance > 0 else -1
        until = clock.ticks_add(clock.ticks_ms(), int((abs(distance) / speed + 3) * 1000))
        while clock.ticks_diff(until, clock.ticks_ms()) > 0:
            left = abs(distance) - abs(sum(self.wheels()) / 2 - start)
            if left <= 0.003:
                break
            v = min(speed, left ** 0.5 + 0.03)
            steer = max(-0.12, min(0.12, (aim - self.angle) * 0.012))
            self.drive(way * v - steer, way * v + steer)
            wait(0.01)
        self.stop()

    def back(self, distance, speed=0.3):
        self.forward(-distance, speed)

    def turn(self, angle):
        angle = limit(angle, -1080, 1080)
        aim = self.angle + angle
        until = clock.ticks_add(clock.ticks_ms(), int((abs(angle) / 45 + 3) * 1000))
        while abs(aim - self.angle) > 1 and clock.ticks_diff(until, clock.ticks_ms()) > 0:
            off = aim - self.angle
            v = max(0.05, min(0.2, abs(off) * 0.004)) * (1 if off > 0 else -1)
            self.drive(-v, v)
            wait(0.01)
        self.stop()

    def distance(self, side="front"):
        if side != "front":
            raise ValueError("This rover has one distance sensor, and it looks to the front")
        self.trigger.value(1)
        clock.sleep_us(10)
        self.trigger.value(0)
        t = time_pulse_us(self.echo, 1, 24000)   # gives up after 4 m, so a lost echo never blocks the motors
        return None if t < 0 else round(t * 343 / 2e6, 3)

    def heading(self):
        return round(self.angle, 1)

    def wheels(self):
        return self.left.metres(), self.right.metres()

    def speed(self):
        return round((self.left.now + self.right.now) / 2, 3)


def wait(seconds):
    end = clock.ticks_add(clock.ticks_ms(), int(seconds * 1000))
    robot.run()
    while clock.ticks_diff(end, clock.ticks_ms()) > 0:
        robot.run()
        clock.sleep_ms(1)


def time():
    return clock.ticks_diff(clock.ticks_ms(), _start) / 1000


def plot(name, value):
    print(name + ":" + str(value))


_start = clock.ticks_ms()
robot = Robot()
`;

const limits = { base: [-105, 105], shoulder: [0, 180], elbow: [0, 170], wrist: [-90, 90], roll: [-150, 150] };

const ARM = `# robot.py: the arm commands for a real SO-100 or SO-101 with LeRobot 0.7.
#   pip install "lerobot[feetech]"
#   lerobot-find-port
#   lerobot-calibrate --robot.type=so101_follower --robot.port=PORT --robot.id=my_arm
import time as clock

from lerobot.robots.so_follower import SO101Follower, SO101FollowerConfig

PORT = "/dev/ttyACM0"     # what lerobot-find-port printed
ARM_ID = "my_arm"

# joint here: (joint in LeRobot, direction, our angle where LeRobot shows 0).
# LeRobot counts from the middle of the calibrated range. Run "python robot.py" first: it only reads.
# Keep the arm still and compare. If a joint counts the wrong way, change 1 to -1 before you let it move.
JOINTS = {
    "base": ("shoulder_pan", 1, 0),
    "shoulder": ("shoulder_lift", -1, 90),
    "elbow": ("elbow_flex", 1, 85),
    "wrist": ("wrist_flex", 1, 0),
    "roll": ("wrist_roll", 1, 0),
}
LIMITS = ${JSON.stringify(limits)}


class Robot:
    def __init__(self):
        # Never more than 8 degrees away from where a joint is now: a wrong number cannot throw the arm around.
        self.arm = SO101Follower(SO101FollowerConfig(port=PORT, id=ARM_ID, max_relative_target=8.0))
        self.rate = 45

    def connect(self):
        self.arm.connect()

    def angles(self):
        seen = self.arm.get_observation()
        return {n: round(seen[f"{j}.pos"] * way + zero, 1) for n, (j, way, zero) in JOINTS.items()}

    def move(self, ${Object.keys(limits).map((n) => n + '=None').join(', ')}):
        targets = {n: v for n, v in zip(LIMITS, (${Object.keys(limits).join(', ')})) if v is not None}
        if not targets:
            raise ValueError("Choose a joint to move")
        for name, goal in targets.items():
            low, high = LIMITS[name]
            if not low <= goal <= high:
                raise ValueError(f"{name}={goal} is outside {low} to {high} degrees")
        start = self.angles()
        steps = max(1, int(max(abs(g - start[n]) for n, g in targets.items()) / self.rate * 50))
        for i in range(1, steps + 1):
            self.arm.send_action({f"{JOINTS[n][0]}.pos": (start[n] + (g - start[n]) * i / steps - JOINTS[n][2]) * JOINTS[n][1] for n, g in targets.items()})
            clock.sleep(0.02)
        clock.sleep(0.4)

    def _grip(self, percent):
        self.arm.send_action({"gripper.pos": percent})
        clock.sleep(0.8)

    def open(self):
        for _ in range(12):
            self._step(100)

    def close(self):
        for _ in range(12):
            self._step(0)

    def _step(self, percent):   # the 8 degree limit above makes the gripper move in small steps
        self.arm.send_action({"gripper.pos": percent})
        clock.sleep(0.08)

    def home(self):
        self.move(base=0, shoulder=90, elbow=90, wrist=85)

    def speed(self, degrees_per_second):
        self.rate = max(5, min(120, degrees_per_second))

    def off(self):
        """Stays where it is. Cutting the power would let the arm fall."""
        seen = self.arm.get_observation()
        self.arm.send_action({k: v for k, v in seen.items() if k.endswith(".pos")})

    def move_to(self, x, y, z, tilt=None):
        raise NotImplementedError("Print robot.angles() in the simulator after move_to() and use move() with those angles.")


def wait(seconds):
    clock.sleep(seconds)


def time():
    return clock.monotonic() - _start


def plot(name, value):
    print(f"{name}: {value}")


_start = clock.monotonic()
robot = Robot()
if __name__ == "__main__":   # reads only, leaves torque unchanged
    robot.arm.bus.connect()
    while True:
        print(robot.angles())
        clock.sleep(0.3)
else:
    robot.connect()
`.replace(/    def _grip\(self, percent\):[\s\S]*?clock\.sleep\(0\.8\)\n\n/, '');

const DRONE = `# robot.py: the drone commands for a real Crazyflie with a positioning deck (Flow deck, Lighthouse or Loco).
#   pip install cflib
# Fly over a floor with a pattern, 2 m away from people, and keep a finger on Ctrl+C.
import time as clock

import cflib.crtp
from cflib.crazyflie import Crazyflie
from cflib.crazyflie.syncCrazyflie import SyncCrazyflie
from cflib.positioning.position_hl_commander import PositionHlCommander

URI = "radio://0/80/2M/E7E7E7E7E7"
HIGHEST, FURTHEST = 1.2, 1.5     # metres. The drone refuses to go beyond.


class Robot:
    def __init__(self):
        cflib.crtp.init_drivers()
        self.link = SyncCrazyflie(URI, cf=Crazyflie(rw_cache="./cache"))
        self.link.open_link()
        self.fly = PositionHlCommander(self.link, default_velocity=0.3)

    def take_off(self, height=0.5):
        self.fly.take_off(min(height, HIGHEST))

    def go_to(self, x, y, z):
        if abs(x) > FURTHEST or abs(y) > FURTHEST or not 0.2 <= z <= HIGHEST:
            self.land()
            raise ValueError(f"({x}, {y}, {z}) is outside the allowed space, so the drone landed")
        self.fly.go_to(x, y, z)

    def move(self, x=0, y=0, z=0):
        a, b, c = self.fly.get_position()
        self.go_to(a + x, b + y, c + z)

    def position(self):
        return self.fly.get_position()

    def land(self):
        self.fly.land()

    def off(self):
        """Down slowly and then motors off, whatever height the commander believes it has."""
        high = self.link.cf.high_level_commander
        try:
            high.land(0.0, 4.0)
            clock.sleep(4.5)
        finally:
            high.stop()
            self.link.close_link()


def wait(seconds):
    clock.sleep(seconds)


def time():
    return clock.monotonic() - _start


def plot(name, value):
    print(f"{name}: {value}")


_start = clock.monotonic()
robot = Robot()
`;

export const ADAPTERS = {
  rover: { code: ROVER, on: 'an ESP32 with MicroPython', missing: ['line', 'volts'], parts: 'ESP32 DevKit, TB6612FNG motor driver, two gear motors with encoders, HC-SR04 with a voltage divider, MPU-6050, 2S battery with a 5 V regulator',
    steps: ['Put MicroPython on the ESP32 (micropython.org/download).', 'Set your pins and sizes at the top of robot.py.', 'Wheels in the air: copy the commands with "mpremote cp robot.py :" and start your program with "mpremote run main.py". Do not copy main.py to the board: it would drive off by itself at every power-on.', 'Turn a wheel forward by hand. If its count goes down, swap the two encoder wires.'] },
  arm: { code: ARM, on: 'an SO-100 or SO-101 with LeRobot', missing: ['move_to', 'see', 'holding', 'load', 'position'], parts: 'SO-101 follower arm (6 STS3215 servos), serial bus board, 7.4 V or 12 V supply to match the servos',
    steps: ['Install LeRobot and calibrate the arm.', 'Run "python robot.py". It only reads: leave the arm still and compare the angles with the simulator.', 'Clear the table, keep a hand on the power switch, and run main.py.'] },
  drone: { code: DRONE, on: 'a Crazyflie with cflib', missing: ['turn', 'tilt', 'motors', 'tune', 'height', 'flying'], parts: 'Crazyflie 2.1 or later, Crazyradio, a positioning deck',
    steps: ['Test in the simulator first, with the same numbers.', 'Set the address of your drone in robot.py.', 'Start on the floor in the middle of a free space, nose pointing away from you.'] },
};

/** Commands in a program that the adapter does not have. */
export function lacking(id, code) {
  const found = new Set();
  function visit(node, parent) {
    if (!node || typeof node !== 'object') return;
    if (node.is === 'dot' && node.of.name === 'robot' && parent?.is !== 'call') found.add(`Use robot.${node.name}() directly`);
    if (node.is === 'call' && node.of.is === 'dot' && node.of.of.name === 'robot') {
      const name = node.of.name;
      const adapter = ADAPTERS[id];
      if (adapter?.missing.includes(name) || !adapter?.code.includes(`    def ${name}(`)) found.add(`${name}()`);
      if (id === 'arm' && ['angles', 'home', 'open', 'close'].includes(name) && (node.args.length || node.named.length)) found.add(`${name}() takes no values`);
      if (id === 'rover' && name === 'distance') {
        const side = node.args[0] || node.named[0]?.[1];
        if (side && side.is !== 'value') found.add('The real robot only has a front sensor.');
        else if (side && side.value !== 'front') found.add('Use distance() to look straight ahead.');
      }
      if (id === 'arm' && name === 'move') {
        const joints = Object.keys(limits);
        const pairs = [...node.args.map((v, i) => [joints[i] || 'gripper', v]), ...node.named];
        const seen = new Set();
        for (const [joint, arg] of pairs) {
          if (!Object.hasOwn(limits, joint) || seen.has(joint)) found.add(`move(${joint}=…)`);
          else if (arg.is === 'value' || (arg.is === 'minus' && arg.value.is === 'value')) {
            const [low, high] = limits[joint];
            const value = arg.is === 'minus' ? -arg.value.value : arg.value;
            if (value !== null && !(typeof value === 'number' && value >= low && value <= high)) found.add(`${joint} must be between ${low} and ${high} degrees`);
          }
          seen.add(joint);
        }
        if (!pairs.some(([, v]) => v.value !== null)) found.add('move() needs a joint');
      }
    }
    Object.values(node).forEach((child) => visit(child, node));
  }
  try { visit(parse(code)); } catch (e) { found.add(e.message); }
  return [...found];
}
export const mainFile = (code) => `from robot import robot, wait, time, plot\n\ntry:\n${code.replace(/\s+$/, '').split('\n').map((l) => (l ? `    ${l}` : '')).join('\n')}\nfinally:\n    robot.off()   # whatever happens above, also after Ctrl+C or an error\n`;
