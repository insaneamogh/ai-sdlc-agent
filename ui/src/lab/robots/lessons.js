/**
 * Lessons: an idea, a program to change, and tasks that are checked against the simulated world, never against the text of the program.
 * check gets { s: state now, first: state at the start, time, over, used: commands, seen: extremes, said, world }.
 */
import { TRACK } from './models';

const near = (s, x, y, r) => Math.hypot(s.x - x, s.y - y) < r;
function held(c, key, condition, seconds) {
  if (!condition) delete c.seen[key];
  else c.seen[key] ??= c.time;
  return condition && c.time - c.seen[key] >= seconds;
}

function standing(c, x, y, radius) {
  if (!c.over || !near(c.s, x, y, radius)) { delete c.seen.rest; return false; }
  const rest = c.seen.rest;
  if (!rest || !near(c.s, rest.x, rest.y, 0.01)) c.seen.rest = { x: c.s.x, y: c.s.y, time: c.time };
  return c.time - c.seen.rest.time >= 0.2;
}

function tracking(c, seconds) {
  const moving = Math.hypot(...c.world.data.qvel.slice(0, 2)) > 0.02;
  return held(c, 'tracking', c.used.has('line') && moving && c.machine.line() !== null, seconds);
}

function crossing(c, x, y, z, axis) {
  const a = c.runner.previous;
  const b = c.s;
  const plane = axis === 'x' ? x : y;
  const t = (plane - a[axis]) / (b[axis] - a[axis]);
  if (!b.on || !(t > 0 && t <= 1)) return false;
  const at = (k) => a[k] + t * (b[k] - a[k]);
  return Math.hypot(at('x') - x, at('y') - y, at('z') - z) < 0.16;
}

const lines = (t) => t.replace(/^\n/, '').replace(/\n\s*$/, '\n');
/** How many of the 96 pieces of the track were driven in order. Starts again when the line is lost. */
function along(c) {
  const r = c.runner;
  if (c.machine.line() === null) { r.lap = null; return 0; }
  let at = 0;
  TRACK.forEach(([x, y], i) => { if (Math.hypot(x - c.s.x, y - c.s.y) < Math.hypot(TRACK[at][0] - c.s.x, TRACK[at][1] - c.s.y)) at = i; });
  at %= 96;
  const step = r.lap ? ((at - r.lap.at + 144) % 96) - 48 : 0;
  r.lap = Math.abs(step) > 12 ? { at, sum: 0 } : { at, sum: (r.lap?.sum || 0) + step };
  return r.lap.sum;
}
const upTo = (c, name, x, y, r) => { const p = c.world.body(name); return Math.hypot(-p[1] - x, p[0] - y) < r; };

const wallProgram = (distance) => lines(`
# Drive to the wall and stop 20 to 30 cm in front of it.
while time() < 8:
    d = robot.distance()
    if d is None:
        robot.stop()
        print("No echo. Stopping.")
        wait(0.1)
    elif d <= ${distance}:
        break
    else:
        robot.drive(0.3, 0.3)
        wait(0.02)
robot.stop()
`);

export const LESSONS = [
  {
    id: 'first-drive', camera: { eye: [1, 2.9, 2.7], target: [1, 0, 0] }, robot: 'rover', place: 'room', level: 1, minutes: 5, title: 'Your first drive', how: ['dc'],
    idea: { new: 'A program is a list of instructions. The robot does them one after another, from top to bottom. robot.forward(1) drives one metre. robot.turn(90) turns left by a quarter turn. robot.turn(-90) turns right.', experienced: 'robot.forward(1) uses a trapezoidal speed profile on encoder distance with heading hold from the gyro. The wheel speed loop below it is PI with feed-forward, at 100 Hz. Watch the voltages while it accelerates.' },
    code: lines(`
# Bring the rover onto the green disc. A box is in the way.
robot.forward(0.6)
robot.turn(-90)
`),
    tasks: [{ text: 'Turn at least once', check: (c) => c.used.has('turn') && Math.abs(c.s.heading) > 30 }, { text: 'Stand on the green disc', check: (c) => standing(c, 2.05, 0, 0.13) }],
    hint: 'Go around the box: right, forward, left, forward. The disc is 2.05 m ahead of the start and not to the side.',
    solution: lines(`
robot.forward(0.6)
robot.turn(-90)
robot.forward(0.5)
robot.turn(90)
robot.forward(1.45)
robot.turn(90)
robot.forward(0.5)
`),
  },
  {
    id: 'loop', robot: 'rover', place: 'empty', level: 1, minutes: 5, title: 'Repeat with a loop', how: ['encoder'],
    idea: { new: 'Writing the same lines four times is boring and easy to get wrong. A loop repeats them for you: everything indented below "for i in range(4):" happens four times.', experienced: 'A square is the classic odometry test (UMBmark): small errors in wheel size and track width show up as a gap between start and end. Drive it left and right to separate the two.' },
    code: lines(`
# One side of a square. Repeat it so that the rover ends where it began.
robot.forward(0.4)
robot.turn(90)
`),
    tasks: [{ text: 'Go at least 0.35 m away in both directions', check: (c) => { c.runner.far = { x: Math.max(c.runner.far?.x || 0, Math.abs(c.s.x)), y: Math.max(c.runner.far?.y || 0, Math.abs(c.s.y)) }; return c.runner.far.x > 0.35 && c.runner.far.y > 0.35; } }, { text: 'Come back to the start', after: true, check: (c) => c.over && near(c.s, 0, 0, 0.06) }],
    hint: 'Put "for i in range(4):" above the two lines and indent both by 4 spaces.',
    solution: lines(`
for i in range(4):
    robot.forward(0.4)
    robot.turn(90)
`),
  },
  {
    id: 'stop-in-time', robot: 'rover', place: 'wall', level: 1, minutes: 8, title: 'See the wall and stop', how: ['ultrasonic'],
    idea: { new: 'A while loop repeats the lines below it as long as its test is true. Here the rover has eight seconds. Drive a little, look, decide, then do it again. robot.distance() gives the distance in metres. None means no echo, so stop and try again. When the wall is close, break leaves the loop and the rover stops.', experienced: 'Sense, decide, act at 50 Hz. Stopping distance is v·t_latency + v²/2a: raise the speed and see how the threshold has to grow. The HC-SR04 model has a 20° cone, 2 mm noise and a range of 2 cm to 4 m.' },
    code: wallProgram('1.0'),
    tasks: [{ text: 'Use the distance sensor', check: (c) => c.used.has('distance') }, { text: 'Stop 20 to 30 cm before the wall', check: (c) => c.over && Math.abs(c.s.left) < 0.02 && 1.28 - (c.s.x + 0.1) > 0.19 && 1.28 - (c.s.x + 0.1) < 0.31 }],
    hint: 'The number 1.0 is the distance at which the rover stops. The rover needs a few centimetres to come to rest.',
    solution: wallProgram('0.28'),
  },
  {
    id: 'maze', robot: 'rover', place: 'maze', level: 2, minutes: 15, title: 'Out of the maze', how: ['lidar'],
    idea: { new: 'Nobody tells the rover the way. It has to look left and right and decide itself. "if" does something only when a condition is true, "else" is for the other case.', experienced: 'A reactive planner: no map, only local free space. It solves this corridor but would loop forever in a maze with islands, which is why real robots keep a map (SLAM) and plan on it (A*, Nav2).' },
    code: lines(`
# Drive until a wall comes near. Then turn to the side with more room.
def room(side):
    d = robot.distance(side)
    return 4 if d is None else d

while True:
    if room("front") > 0.3:
        robot.drive(0.3, 0.3)
    else:
        robot.stop()
        robot.turn(90)
    wait(0.02)
`),
    tasks: [{ text: 'Look to the left or right', check: (c) => c.used.has('distance') }, { text: 'Get past the first wall', check: (c) => c.s.x > 0.55 }, { text: 'Stop on the green disc', check: (c) => standing(c, 2.08, -0.6, 0.14) }],
    hint: 'Turn towards the side with more room. At the end both sides are closed in. Stop near the back wall.',
    solution: lines(`
def room(side):
    d = robot.distance(side)
    return 4 if d is None else d

while time() < 60:
    if room("front") > 0.3:
        robot.drive(0.3, 0.3)
    else:
        robot.stop()
        left, right = room("left"), room("right")
        if left < 0.6 and right < 0.6:
            robot.forward(0.08)
            break
        if left > right:
            robot.turn(90)
        else:
            robot.turn(-90)
    wait(0.02)
`),
  },
  {
    id: 'line-p', robot: 'rover', place: 'line', level: 2, minutes: 10, title: 'Follow a line', how: ['pid'],
    idea: { new: 'robot.line() tells where the white line is: -1 far left, 0 in the middle, 1 far right, None when it is lost. The further away it is, the more the rover should steer. "More error, more correction" is called proportional control.', experienced: 'P control on lateral error. Loop gain grows with speed, so the gain that works at 0.15 m/s oscillates at 0.35. Plot the error and look for the ringing before the line is lost.' },
    code: lines(`
gain = 0.02      # how strongly to steer
speed = 0.2
while time() < 25:
    error = robot.line()
    if error is None:
        print("Line lost")
        break
    plot("error", error)
    robot.drive(speed + gain * error, speed - gain * error)
    wait(0.02)
robot.stop()
`),
    tasks: [{ text: 'Stay on the line for 10 seconds', check: (c) => tracking(c, 10) }, { text: 'Finish 25 seconds without losing it', after: true, check: (c) => tracking(c, 24.9) }],
    hint: 'The gain is far too small, so the rover steers too late. Try 0.05, 0.1, 0.2.',
    solution: lines(`
gain = 0.12
speed = 0.2
while time() < 25:
    error = robot.line()
    if error is None:
        print("Line lost")
        break
    plot("error", error)
    robot.drive(speed + gain * error, speed - gain * error)
    wait(0.02)
robot.stop()
`),
  },
  {
    id: 'line-fast', robot: 'rover', place: 'line', level: 3, minutes: 15, title: 'A fast lap', how: ['pid'],
    idea: { new: 'Going faster makes the rover swing from side to side. Looking at how quickly the error changes helps: when it is already coming back, steer less. This is the D in PID.', experienced: 'Add the derivative of the error to buy phase margin, and trade speed against curvature: v = v_max - k·|e|. One lap is about 4 m. A noisy sensor makes raw differences ugly, so filter them.' },
    code: lines(`
gain = 0.12
damping = 0.0    # reacts to how fast the error changes
speed = 0.38
last = 0
while time() < 16:
    error = robot.line()
    if error is None:
        print("Line lost")
        break
    change = (error - last) / 0.02
    last = error
    steer = gain * error + damping * change
    robot.drive(speed + steer, speed - steer)
    plot("error", error)
    wait(0.02)
robot.stop()
`),
    tasks: [{ text: 'Reach 0.33 m/s on the line', check: (c) => (c.s.left + c.s.right) / 2 > 0.33 && c.machine.line() !== null }, { text: 'One whole lap in under 14 seconds', check: (c) => c.time < 14 && Math.abs(along(c)) > 94 }],
    hint: 'Raise the gain to about 0.25 and add a little damping, around 0.01.',
    solution: lines(`
gain = 0.25
damping = 0.01
speed = 0.38
last = 0
while time() < 13:
    error = robot.line()
    if error is None:
        print("Line lost")
        break
    change = (error - last) / 0.02
    last = error
    steer = gain * error + damping * change
    robot.drive(speed + steer, speed - steer)
    plot("error", error)
    wait(0.02)
robot.stop()
`),
  },
  {
    id: 'ramp', robot: 'rover', place: 'ramp', level: 2, minutes: 8, title: 'Uphill: speed costs volts', how: ['bridge', 'gears'],
    idea: { new: 'Uphill the motors must push harder. The control loop notices that the wheels are too slow and gives the motors more volts. Watch the volts on the flat floor and on the ramp.', experienced: 'On the slope each wheel needs T = m·g·sin(15°)·r / 2 on top of friction. Voltage splits into torque and back-EMF, so the reserve above the operating point tells how steep or how fast it can still go.' },
    code: lines(`
robot.drive(0.25, 0.25)
while time() < 4:
    left, right = robot.volts()
    plot("volts", (left + right) / 2)
    plot("speed x10", robot.speed() * 10)
    wait(0.05)
robot.stop()
`),
    tasks: [{ text: 'Measure the volts', check: (c) => c.used.has('volts') }, { text: 'Get up the ramp, 10 cm above the floor', check: (c) => c.s.z > 0.13 }, { text: 'Hold still on the slope for a second', after: true, check: (c) => { const r = c.runner; if (Math.abs(c.s.left) + Math.abs(c.s.right) > 0.03) r.still = c.time; return c.time - (r.still ?? c.time) > 1; } }],
    hint: 'It has to drive longer: about 6 seconds at 0.25 m/s. Then stop() and wait(2).',
    solution: lines(`
robot.drive(0.25, 0.25)
while time() < 4.9:
    left, right = robot.volts()
    plot("volts", (left + right) / 2)
    plot("speed x10", robot.speed() * 10)
    wait(0.05)
robot.stop()
wait(2)
`),
  },
  {
    id: 'joints', robot: 'arm', place: 'table', level: 1, minutes: 6, title: 'Move the joints of an arm', how: ['servo', 'revolute'],
    idea: { new: 'An arm is a chain of joints, like your shoulder, elbow and wrist. Each one is moved by a small motor that holds the angle you ask for. Move one joint and everything behind it moves too.', experienced: 'Six position-controlled servos (kp 50, 3.5 Nm limit), a serial chain. Angles here: shoulder 0° is horizontal forward, elbow and wrist are relative. Watch how the tracking error grows with load: a P servo sags.' },
    code: lines(`
robot.move(base=45)
robot.move(shoulder=70, elbow=60)
print(robot.angles())
`),
    tasks: [{ text: 'Turn the base to the right side (below -40°)', check: (c) => c.s.angles.base < -40 }, { text: 'Reach up: fingertips above 40 cm', check: (c) => c.s.tip[2] > 0.4 }, { text: 'Open the gripper wide', check: (c) => c.s.angles.gripper > 60 }],
    hint: 'To reach up: shoulder=90, elbow=0, wrist=0. The gripper opens with robot.open().',
    solution: lines(`
robot.move(base=-60)
robot.move(shoulder=90, elbow=0, wrist=0)
robot.open()
`),
  },
  {
    id: 'pick', robot: 'arm', place: 'table', level: 2, minutes: 12, title: 'Pick up a cube', how: ['arm'],
    idea: { new: 'Thinking in angles is hard. robot.move_to(0.2, 0, 0.15) lets you say where the fingertips should go: x forward, y left, z up, in metres. The arm works out the angles. To pick something up: open, go above it, go down, close, lift.', experienced: 'move_to() solves inverse kinematics with damped least squares on the Jacobian and prefers a vertical hand. The grasp is friction only: normal force times μ has to carry the cube, so watch the gripper torque.' },
    code: lines(`
x, y, z = robot.see("red")     # where the red cube is
print("The cube is at", x, y, z)
robot.open()
robot.move_to(x, y, 0.09)      # above it
`),
    tasks: [{ text: 'Hold the red cube', check: (c) => c.s.holding === 'red' }, { text: 'Lift it 5 cm', check: (c) => c.s.holding === 'red' && c.world.body('red')[2] > 0.06 }, { text: 'Put it on the green disc and let go', check: (c) => upTo(c, 'red', 0.16, 0.18, 0.045) && c.world.body('red')[2] < 0.02 && !c.s.holding }],
    hint: 'Go down with move_to(x, y, 0.015), then close(). The green disc is at x=0.16, y=0.18.',
    solution: lines(`
x, y, z = robot.see("red")
robot.open()
robot.move_to(x, y, 0.09)
robot.move_to(x, y, 0.015)
robot.close()
robot.move_to(x, y, 0.1)
robot.move_to(0.16, 0.18, 0.1)
robot.move_to(0.16, 0.18, 0.018)
robot.open()
robot.move_to(0.16, 0.18, 0.1)
`),
  },
  {
    id: 'stack', robot: 'arm', place: 'table', level: 3, minutes: 20, title: 'Build a tower', how: ['camera', 'arm'],
    idea: { new: 'A function gives a name to a few steps, so that you can use them again with other values. Write one for "pick up" and one for "put down", and the tower builds itself.', experienced: 'Errors add up: camera noise, joint tracking, gravity sag, release motion. The tower needs the sum below half a cube. Look again before each pick instead of trusting where a thing was.' },
    code: lines(`
def pick(name):
    x, y, z = robot.see(name)
    robot.open()
    robot.move_to(x, y, z + 0.08)
    robot.move_to(x, y, max(z, 0.015))
    robot.close()
    robot.move_to(x, y, z + 0.09)

pick("blue")
`),
    tasks: [{ text: 'Pick up the blue cube', check: (c) => c.s.holding === 'blue' }, { text: 'Blue stands on red', check: (c) => { const [a, b] = [c.world.body('blue'), c.world.body('red')]; return !c.s.holding && a[2] - b[2] > 0.02 && a[2] - b[2] < 0.03 && Math.hypot(a[0] - b[0], a[1] - b[1]) < 0.0125; } }],
    hint: 'Write put_on(name): see where that cube is, move above it, go down to its height plus 0.027, open, go up.',
    solution: lines(`
def pick(name):
    x, y, z = robot.see(name)
    robot.open()
    robot.move_to(x, y, z + 0.08)
    robot.move_to(x, y, max(z, 0.015))
    robot.close()
    robot.move_to(x, y, z + 0.09)

def put_on(name):
    x, y, z = robot.see(name)
    robot.move_to(x, y, z + 0.09)
    robot.move_to(x, y, z + 0.031)
    wait(0.3)
    robot.open()
    robot.move_to(x, y, z + 0.1)

robot.speed(60)
pick("blue")
put_on("red")
wait(1)
`),
  },
  {
    id: 'load', robot: 'arm', place: 'empty', level: 3, minutes: 10, title: 'Why arms are weak when stretched', how: ['revolute', 'gears'],
    idea: { new: 'Hold a bottle close to your body, then with a stretched arm. The second one is much harder. A robot shoulder feels the same: the longer the lever, the more turning force (torque) it needs.', experienced: 'Static load is τ = Σ m·g·x, the horizontal distance of each mass from the joint. This is what sizes the servo: take the worst pose, add payload, add acceleration, then a factor of two.' },
    code: lines(`
robot.move(shoulder=90, elbow=0, wrist=0)
wait(1)
print("Pointing up:", robot.load("shoulder"), "Nm")
`),
    tasks: [{ text: 'Measure the shoulder with the arm pointing up (below 0.15 Nm)', check: (c) => c.machine.shoulderReading?.angle > 80 && c.machine.shoulderReading.reading < 0.15 }, { text: 'Measure more than 0.75 Nm at the shoulder', check: (c) => c.machine.shoulderReading?.reading > 0.75 }],
    hint: 'Stretch it out forward: shoulder=10, elbow=0, wrist=0.',
    solution: lines(`
robot.move(shoulder=90, elbow=0, wrist=0)
wait(1)
print("Pointing up:", robot.load("shoulder"), "Nm")
robot.move(shoulder=8, elbow=0, wrist=0)
wait(1)
print("Stretched:", robot.load("shoulder"), "Nm")
`),
  },
  {
    id: 'balance', robot: 'balancer', place: 'empty', level: 2, minutes: 15, title: 'Keep your balance', how: ['imu', 'pid'],
    idea: { new: 'Balance a broom on your hand: when it leans forward, you move your hand forward. This robot does the same with its wheels, 250 times per second. robot.tilt() is how far it leans, robot.tilt_speed() how fast it is falling.', experienced: 'An inverted pendulum is unstable: P alone gives an undamped or slowly diverging swing. D on the gyro rate adds the damping. The pole near 7 rad/s sets how fast the loop has to be: try wait(0.05).' },
    code: lines(`
kp = 0.002    # push per degree of tilt
kd = 0.0      # push per degree per second
while not robot.fallen() and time() < 6:
    push = kp * robot.tilt() + kd * robot.tilt_speed()
    robot.torque(push)
    plot("tilt", robot.tilt())
    wait(0.004)
print("Stood for", time(), "seconds")
`),
    tasks: [{ text: 'Stay up for 2 seconds', check: (c) => !c.s.fell && c.time > 2 }, { text: 'Stay up for 6 seconds', check: (c) => !c.s.fell && c.time > 5.9 }],
    hint: 'Raise kp to about 0.035 first. When it swings back and forth, raise kd to about 0.003.',
    solution: lines(`
kp = 0.035
kd = 0.0035
while not robot.fallen() and time() < 6.2:
    push = kp * robot.tilt() + kd * robot.tilt_speed()
    robot.torque(push)
    plot("tilt", robot.tilt())
    wait(0.004)
print("Stood for", time(), "seconds")
`),
  },
  {
    id: 'balance-push', robot: 'balancer', place: 'empty', level: 3, minutes: 20, title: 'Take a push and come back', how: ['pid'],
    idea: { new: 'Now the robot stays up but rolls away. It must also care about where it is: robot.position() and robot.speed() tell. To go back it has to lean back a little first, just like you do.', experienced: 'Full state feedback: tilt, tilt rate, position, speed. The place loop must be slower than the balance loop by a factor of 3 to 5, and its sign surprises everyone: it is a non-minimum-phase system.' },
    code: lines(`
kp, kd = 0.035, 0.0035
kx, kv = 0.0, 0.0      # for position and speed
pushed = False
while not robot.fallen() and time() < 12:
    if time() > 3 and not pushed:
        robot.push(0.25)
        pushed = True
    robot.torque(kp * robot.tilt() + kd * robot.tilt_speed() + kx * robot.position() + kv * robot.speed())
    plot("position", robot.position())
    wait(0.004)
`),
    tasks: [{ text: 'Survive the push', check: (c) => c.used.has('push') && !c.s.fell && c.time > 6 }, { text: 'Be back within 5 cm of the start after 12 seconds', check: (c) => c.used.has('push') && !c.s.fell && c.time > 11.8 && Math.abs(c.s.position) < 0.05 }],
    hint: 'Both have the same sign as kp. Start with kx=0.12 and kv=0.12.',
    solution: lines(`
kp, kd = 0.035, 0.0035
kx, kv = 0.12, 0.12
pushed = False
while not robot.fallen() and time() < 12:
    if time() > 3 and not pushed:
        robot.push(0.25)
        pushed = True
    robot.torque(kp * robot.tilt() + kd * robot.tilt_speed() + kx * robot.position() + kv * robot.speed())
    plot("position", robot.position())
    wait(0.004)
`),
  },
  {
    id: 'hover', robot: 'drone', place: 'empty', level: 1, minutes: 6, title: 'Take off, fly, land', how: ['bldc'],
    idea: { new: 'Four propellers push air down, so the drone goes up. To fly forward it leans forward a little. Its flight computer keeps it level by itself, hundreds of times per second. You only say where to go.', experienced: 'A Crazyflie 2 (27 g). Cascade: position to acceleration, to attitude, to body torques, to four thrusts through the mixer. Motor percentages near 45 % at hover leave the headroom that control needs.' },
    code: lines(`
robot.take_off(0.5)
robot.go_to(0.5, 0, 0.5)
robot.land()
`),
    tasks: [{ text: 'Fly higher than 0.9 m', check: (c) => c.s.z > 0.9 }, { text: 'Land 1 m to the left of the start', check: (c) => !c.s.on && c.s.z < 0.04 && near(c.s, 0, 1, 0.15) }],
    hint: 'y counts to the left: go_to(0, 1, 1), then land().',
    solution: lines(`
robot.take_off(1)
robot.go_to(0, 1, 1)
robot.land()
`),
  },
  {
    id: 'hoops', robot: 'drone', place: 'hoops', level: 2, minutes: 12, title: 'Through the hoops', how: ['imu'],
    idea: { new: 'A list holds many values. Here it holds the points to fly to, and a loop goes through them one by one. Add the points so that the drone flies through every hoop.', experienced: 'Waypoints with straight segments at constant speed. The controller stops at each one. Planners for fast flight minimise snap, the fourth derivative of position, because body torque depends on it: the path gets smooth enough for the motors to follow without stopping.' },
    code: lines(`
# The hoops stand at (0.8, 0, 0.6), (1.5, 0.5, 0.9) and (0.8, 1.1, 0.7).
points = [
    (0.8, 0, 0.6),
]
robot.take_off(0.6)
for x, y, z in points:
    robot.go_to(x, y, z)
robot.land()
`),
    tasks: [[0.8, 0, 0.6], [1.5, 0.5, 0.9], [0.8, 1.1, 0.7]].map(([x, y, z], i) => ({ text: `Fly through hoop ${i + 1}`, check: (c) => crossing(c, x, y, z, i === 1 ? 'y' : 'x') })).concat([{ text: 'Land on the green disc', check: (c) => !c.s.on && c.s.z < 0.04 && near(c.s, 0, 1.1, 0.16) }]),
    hint: 'The first and third hoop are flown through along x, the second along y. Go to (1.5, 0, 0.9) before the second hoop and (1.5, 1.1, 0.9) after it.',
    solution: lines(`
points = [(0.8, 0, 0.6), (1.5, 0, 0.9), (1.5, 0.5, 0.9), (1.5, 1.1, 0.9), (1.2, 1.1, 0.7), (0.8, 1.1, 0.7), (0, 1.1, 0.6)]
robot.take_off(0.6)
for x, y, z in points:
    robot.go_to(x, y, z)
robot.land()
`),
  },
  {
    id: 'tune', robot: 'drone', place: 'empty', level: 3, minutes: 15, title: 'Tune a wobbly drone', how: ['pid'],
    idea: { new: 'Somebody set the numbers of this drone badly. It overshoots and swings. kp is how strongly it pulls to its goal, kd is the brake. Find values that make it arrive calmly.', experienced: 'The place loop behaves like s² + kd·s + kp. Damping ratio is kd / (2·√kp): aim for 0.7 to 1. Too much kd amplifies noise and fights the attitude loop, which limits the usable bandwidth to about 3 rad/s.' },
    code: lines(`
robot.tune(kp=9, ki=0, kd=1.0)
robot.take_off(0.6)
robot.go_to(0.6, 0, 0.6)
start = time()
while time() - start < 5:
    x, y, z = robot.position()
    plot("x", x)
    wait(0.02)
robot.land()
`),
    tasks: [{ text: 'Fly with your settings from robot.tune()', check: (c) => c.used.has('tune') && c.s.on && c.s.z > 0.1 }, { text: 'Reach x = 0.6 m with less than 4 cm overshoot, and settle there', check: (c) => { c.seen.peak = Math.max(c.seen.peak || 0, c.s.x);
      return held(c, 'settled', c.s.on && c.s.z > 0.1 && c.seen.peak < 0.64 && Math.abs(c.s.x - 0.6) < 0.025, 1.2); } }],
    hint: 'Damping is kd divided by twice the root of kp. For kp=6 that asks for kd between 3.4 and 5.',
    solution: lines(`
robot.tune(kp=6, ki=1, kd=4.5)
robot.take_off(0.6)
robot.go_to(0.6, 0, 0.6)
start = time()
while time() - start < 5:
    x, y, z = robot.position()
    plot("x", x)
    wait(0.02)
robot.land()
`),
  },
  {
    id: 'walk', robot: 'dog', place: 'empty', level: 1, minutes: 6, title: 'Teach a dog to walk', how: ['bldc', 'revolute'],
    idea: { new: 'This robot has 12 motors, three in each leg. When it trots, two diagonal legs carry it while the other two swing forward. robot.walk(0.2) sets the speed. The dog walks until you stop it or the program ends.', experienced: 'A Unitree Go1 with an open-loop trot (0.42 s period, 50 % duty), foot placement by the Raibert rule, body levelling through leg length, and leg inverse kinematics. Commercial controllers use model predictive control or a learned policy.' },
    code: lines(`
robot.walk(forward=0.3)
wait(2)
robot.stop()
robot.sit()
`),
    tasks: [{ text: 'Walk 1 m away from the start', check: (c) => Math.hypot(c.s.x, c.s.y) > 1 && !c.s.fell }, { text: 'Look back to where it came from (turn around)', check: (c) => Math.abs(c.s.heading) > 150 && !c.s.fell }, { text: 'Sit down', check: (c) => c.used.has('sit') && c.s.pitch < -6 && !c.s.fell }],
    hint: 'forward(1.1), then turn(180), then sit().',
    solution: lines(`
robot.forward(1.1)
robot.turn(180)
robot.sit()
`),
  },
  {
    id: 'steps', robot: 'dog', place: 'steps', level: 3, minutes: 12, title: 'Up the steps', how: ['imu'],
    idea: { new: 'Wheels stop at a step, legs climb it. These steps are low, but still the dog can stumble when it is too fast or stands too low. Find a speed that works.', experienced: 'The gait is blind: feet lift 7 cm and the steps are 2.4 cm. Clearance is fine, the disturbance is early contact. Log tilt() over time and compare speeds. Better: detect contact early and switch the leg to stance.' },
    code: lines(`
robot.height(0.2)
robot.forward(1, speed=0.6)
print("Tilt:", robot.tilt())
`),
    tasks: [{ text: 'Stand on the first step', check: (c) => c.s.x > 1.15 && !c.s.fell }, { text: 'Reach the green disc on top without falling', check: (c) => standing(c, 2.9, 0, 0.45) && !c.s.fell && c.s.z > 0.28 }],
    hint: 'Stand tall with robot.height(0.3), go slower (0.3) and further: the disc is 2.9 m away.',
    solution: lines(`
robot.height(0.3)
robot.forward(2.9, speed=0.3)
`),
  },
];

export const LEVELS = { 1: 'First steps', 2: 'Getting serious', 3: 'Hard' };

/** Something is broken on purpose. People test, look at the numbers, and say what it is. */
const ROVER = { gyro: 'The gyro drifts', encoder: 'The left wheel encoder misses counts', motor: 'The right motor is weak', eyes: 'The distance sensor has a loose contact' };
const ARMS = { horn: 'The elbow servo horn is mounted one tooth off', camera: 'The camera image is noisy' };
export const CASES = [
  { id: 'crooked', robot: 'rover', place: 'empty', fault: { kind: 'gyro' }, choices: ROVER, title: 'It never drives straight', report: 'The rover says it drove straight, but it ends up far to the side.', code: 'robot.forward(1.5)\nprint("heading", robot.heading())\nprint("wheels", robot.wheels())\nwait(3)\nprint("heading after standing still", robot.heading())\n',
    answer: 'Standing still, the heading keeps changing by about 3.5 degrees per second. Only the gyro can do that: the wheels do not turn.', real: 'On a real robot: keep it still for a second at power-on, average the gyro and subtract it (bias calibration). Let it warm up first, the bias moves with temperature. Fuse with wheel odometry or a magnetometer for the long run.' },
  { id: 'circles', robot: 'rover', place: 'empty', fault: { kind: 'encoder' }, choices: ROVER, title: 'Same command, different wheels', report: 'With drive(0.3, 0.3) the rover drives in a wide curve to the right.', code: 'robot.drive(0.3, 0.3)\nwait(3)\nrobot.stop()\nprint("wheels", robot.wheels())\nprint("heading", robot.heading())\nprint("volts", robot.volts())\n',
    answer: 'The wheels report similar distances, but the gyro says the rover turned. The left wheel really went further than it reports: it misses counts, so its control loop speeds it up.', real: 'Turn the wheel by hand exactly ten times and compare the counts. Look at channels A and B on an oscilloscope: weak edges, a missing pull-up, a sensor too far from the magnet, or interrupts that come faster than the program handles them.' },
  { id: 'weak', robot: 'rover', place: 'ramp', fault: { kind: 'motor' }, choices: ROVER, title: 'It pulls to the right', report: 'The rover turns right even before it reaches the ramp.', code: 'robot.drive(0.3, 0.3)\nfor i in range(12):\n    wait(0.4)\n    print(robot.wheels(), robot.volts(), robot.heading())\nrobot.stop()\n',
    answer: 'robot.volts() shows the voltage the controller asks for. It asks for more on the right, yet that wheel falls behind. In this fault the right motor gets only 55% of the requested voltage.', real: 'Swap the two motors: if the fault moves along, it is the motor (worn brushes, partly shorted winding), otherwise the driver or cable. Measure the winding resistance and the voltage directly at the motor under load.' },
  { id: 'ghosts', robot: 'rover', place: 'wall', fault: { kind: 'eyes' }, choices: ROVER, title: 'It stops for nothing', report: 'The rover stops in the middle of the room as if there were a wall.', code: 'for i in range(20):\n    print(robot.distance())\n    wait(0.1)\n',
    answer: 'About one reading in three jumps to 0.02 m while the others stay near the true distance. A real obstacle does not come and go within 0.1 s.', real: 'Wiggle the plug while watching the values. Check the 5 V at the sensor under load. In software, take the median of five readings: it rejects isolated spikes. After a sudden change, three new readings must arrive, a delay of two sample intervals.' },
  { id: 'misses', robot: 'arm', place: 'table', fault: { kind: 'horn' }, choices: ARMS, title: 'The arm always misses', report: 'The arm grabs beside the cube, always on the same side.', code: 'robot.move(shoulder=90, elbow=90, wrist=90)\nprint(robot.angles())\nrobot.move(elbow=40)\nprint(robot.angles())\nfor i in range(3):\n    print(robot.see("red"))\n',
    answer: 'The elbow stands about 14 degrees away from the angle it was told, always by the same amount and in every pose, while the camera values repeat well.', real: 'A servo spline has 25 teeth, so one tooth is 14.4 degrees. Centre the servo by software first, then mount the horn. Smaller errors are removed with a calibration offset per joint, which is what lerobot-calibrate does.' },
  { id: 'shaky', robot: 'arm', place: 'table', fault: { kind: 'camera' }, choices: ARMS, title: 'Sometimes it works', report: 'The arm picks up the cube in one of three tries. Nothing was changed in between.', code: 'for i in range(6):\n    print(robot.see("red"))\nrobot.move(shoulder=90, elbow=60, wrist=60)\nprint(robot.angles())\n',
    answer: 'The cube does not move, but its position jumps by more than a centimetre from one look to the next. The joints go exactly where they are told.', real: 'More light and a shorter exposure, lens focus, a bigger marker (AprilTag), and a new camera calibration if errors grow to the image edges. Average several images while the robot stands still.' },
  { id: 'droops', robot: 'drone', place: 'empty', fault: { kind: 'propeller' }, choices: { propeller: 'One propeller is damaged', imu: 'The gyro is noisy' }, title: 'It never hovers in the right place', report: 'The drone hovers beside the place it was told to hold, and one motor gets hotter than the others.', code: 'robot.take_off(0.5)\nfor i in range(8):\n    wait(0.4)\n    print(robot.motors(), "tilt", robot.tilt(), robot.position())\nrobot.land()\n',
    answer: 'Motor 2 has to be driven clearly harder than the others all the time. One corner gives less lift for the same command.', real: 'Swap that propeller. Look for a bent shaft, hair around it, and the right turning direction (two kinds of propellers). The vibration spectrum shows a bent propeller as a peak at its speed.' },
  { id: 'nervous', robot: 'drone', place: 'empty', fault: { kind: 'imu' }, choices: { propeller: 'One propeller is damaged', imu: 'The gyro is noisy' }, title: 'The motors sound rough', report: 'The drone flies, but its motors howl and get hot.', code: 'robot.take_off(0.5)\nfor i in range(10):\n    wait(0.05)\n    print(robot.motors(), "tilt", robot.tilt())\nrobot.land()\n',
    answer: 'All four motors change strongly from one moment to the next although the drone hardly tilts. The controller answers noise, not movement.', real: 'Mount the sensor soft (foam), balance the propellers, and set the low-pass or notch filter at the motor frequency. Do not just lower the gains: that hides the noise and makes the flight worse.' },
];
