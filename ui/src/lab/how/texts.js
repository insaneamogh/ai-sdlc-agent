export const texts = {
  dc: {
    what: 'A battery can turn a wheel through this motor. Swap the two wires and it turns the other way.',
    use: 'A brushed permanent-magnet motor gives roughly linear speed versus torque at fixed terminal voltage.',
    how: 'Current in the spinning coils makes magnets. Fixed magnets push on them. The brushes swap the connections as the shaft turns so the push keeps going.',
    deep: 'Rotation generates back-EMF, a voltage opposing the supply. As load slows the rotor, back-EMF falls and armature current rises.',
    numbers:
      'Torque is turning force. Speed is in turns per minute (rpm). Raise the load until the shaft stops. All the input power now heats the wire. Efficiency is the share that reaches the shaft.',
    limit: 'The graph assumes steady speed, constant rubbing force and cool wire. The heat reading measures power lost in the wire.',
    problem:
      'It hums but does not turn. A jam can hold the shaft still. Disconnect power and turn the mechanism by hand. Clear the jam before reconnecting.',
    test: 'With power off, measure winding resistance at several shaft angles. An open reading at only one position suggests a damaged brush or segment. Check supply sag under a current-limited start.',
    where: 'A yellow TT gearmotor turns the wheels of many small robot cars.',
    spec: 'Common TT versions use a 3 to 6 V motor and a plastic reduction gearbox. The readings above are for the bare example motor.',
  },
  bldc: {
    what: 'A brushless motor spins a fan or propeller without sliding electrical contacts.',
    use: 'This four-pole outrunner completes two electrical cycles per shaft revolution.',
    how: 'A circuit switches three groups of coils called phases. Orange shows current entering, blue shows it leaving. The third group rests. Changing the pair pulls the outer magnets around.',
    deep: 'Six-step commutation changes the conducting pair every 60 electrical degrees. Field-oriented control (FOC) instead resolves current along and across the rotor field and regulates those components for smoother torque.',
    numbers:
      'Current is the flow of electric charge. More load slows the motor and raises the current. The speed is in turns per minute. Try a load near the top of the efficiency curve.',
    limit:
      'The animation uses six switching states. A single equivalent winding estimates steady power. It leaves out switching loss, start-up and the control circuit.',
    problem:
      'It twitches instead of starting. A loose phase wire can break the sequence. Remove the propeller, disconnect power and reseat the three leads.',
    test: 'Disconnect the controller. Compare all three line-to-line resistances with a meter. Spin by hand and compare back-EMF waveforms with a differential probe. Repair an open connection before powering up.',
    where: 'Small quadcopters often use an A2212-style motor and a separate electronic speed controller.',
    spec: 'A 1000 Kv winding is rated near 1000 unloaded rpm per volt. Pole count and winding resistance vary by version.',
  },
  stepper: {
    what: 'A stepper moves in small clicks. Counting command pulses lets a printer move a known distance if every step lands.',
    use: 'A 200-step hybrid motor advances 1.8° per full step. One electrical cycle spans four steps.',
    how: 'Coils pull rows of iron teeth into line. Change the current pattern and the nearest place where the teeth line up moves one step.',
    deep: 'Winding inductance limits how fast current rises. High pulse rates reduce torque margin. Microstepping shapes phase currents but does not guarantee equal mechanical increments under load.',
    numbers:
      'Hertz (Hz) counts pulses each second. Raise the pulse rate until the load line crosses the falling torque curve. The drive still sends commands even if the shaft cannot follow.',
    limit:
      'This estimate treats a winding like a resistor and coil on a sine supply. Above the limit all steps are lost. Real motors can miss only some. Acceleration and vibration also matter.',
    problem:
      'A print shifts sideways. The motor may have skipped steps. Mark the shaft, run out and back slowly, then repeat faster. Reduce speed and acceleration if the marks stop matching.',
    test: 'With power off, identify each winding pair by continuity. Scope STEP relative to driver ground and check pulse spacing. Set the current limit for the motor and the actual sense resistors.',
    where: 'Many desktop printers pair a NEMA 17 motor with a DRV8825 stepper driver.',
    spec: 'NEMA 17 describes a roughly 42 mm frame. The DRV8825 supports up to 1/32 microstepping. Current and torque depend on the motor.',
  },
  servo: {
    what: 'A hobby servo turns a lever to an angle and pushes back if something moves it.',
    use: 'The pulse encodes a position setpoint. The internal controller closes the position loop locally.',
    how: 'A small motor turns gears. A turning contact called a potentiometer reports the lever angle as a voltage. The circuit compares that angle with the request and drives the gap down.',
    deep: 'The model uses proportional stiffness of 3 N·m/rad, a 0.18 N·m torque ceiling and a first-order response with a 0.18 s time constant.',
    numbers:
      'A pulse is a brief electrical signal. Its width is measured in millionths of a second. A longer pulse asks for a larger angle. The difference between the request and the held angle is the error. An opposing twist makes it larger.',
    limit:
      'This example maps 1 to 2 ms onto 180° and applies a constant load toward negative angles. The two gear stages illustrate reduction. Pulse limits and gearing vary by servo.',
    problem:
      'The lever chatters or the board resets. The supply may dip each time the motor starts. Remove the load and try a supply sized for the servo with a shared ground.',
    test: 'Scope the pulse at the connector relative to servo ground. Check the rail during reversals. If pulses and voltage are stable, inspect worn gears and feedback dead spots.',
    where: 'An SG90 micro servo often steers a tiny sensor bracket. An MG996R is a larger metal-geared example.',
    spec: 'A common starting signal is a 1.5 ms center pulse repeated about every 20 ms. Check travel before attaching the horn.',
  },
  gears: {
    what: 'Gears let a small, fast motor lift a heavier load more slowly.',
    use: 'The spur pair reverses direction. The planetary train uses a fixed annulus, sun input and carrier output.',
    how: 'Meshing teeth pass motion from wheel to wheel. In the planetary view three little wheels walk around the inside of a fixed ring. Their pins carry the output.',
    deep: 'The fixed-ring ratio follows from (ωsun − ωcarrier)/(ωring − ωcarrier) = −Nring/Nsun. The 12-tooth planets fit between a 12-tooth sun and a 36-tooth ring.',
    numbers:
      'A 3 to 1 reduction takes three turns in for one out. The drive reverses every four seconds. Watch it take up the slack, called backlash, before the output follows.',
    limit:
      'Readings describe forward input with teeth engaged. The model passes on 92% of the power. Play is a delay in angle. Tooth profiles and clearance are schematic.',
    problem:
      'The wheel clicks and hesitates on reversal. Switch off, hold the input still and rock the output. Replace worn gears or correct the spacing if the play is excessive.',
    test: 'Compare input and output encoder edges on two scope channels during a slow reversal. Measure input travel before the first output edge. Subtract encoder resolution when estimating backlash.',
    where: 'TT gearboxes use spur gears. A planetary gearbox is common on compact robot arm drives.',
    spec: 'A common TT gearbox is sold as 48∶1. The example here isolates one reduction stage.',
  },
  linear: {
    what: 'A spinning screw slides a platform in a straight line. Reverse the motor to bring it back.',
    use: 'A captive nut converts rotary work to axial work. A larger lead trades thrust for travel speed.',
    how: 'The nut follows a spiral ridge. Two guide rods keep the nut from spinning with the shaft.',
    deep: 'For one turn, axial work F × lead equals 2πτ times screw efficiency. Lead equals pitch times the number of thread starts.',
    numbers: 'Travel per turn is called lead. Double it at the same speed and the platform moves twice as fast with half as much push.',
    limit:
      'The example reverses at each end of a 20 mm stroke. It assumes 35% efficiency under drive and ignores starting friction and bending.',
    problem:
      'The nut sticks at one end. The rods may be out of line. Switch off and turn the screw by hand. Align the supports before tightening them again.',
    test: 'Log motor current over the stroke with a current probe. A repeatable peak at the same position suggests binding. Check runout and nut alignment.',
    where: 'A T8 lead screw often lifts the print head on a desktop printer.',
    spec: 'A T8×8 screw has an 8 mm nominal diameter and 8 mm lead. A four-start version has 2 mm pitch.',
  },
  revolute: {
    what: 'A revolute joint turns about a single line, like your elbow.',
    use: 'The pivot constrains translation and leaves one rotational degree of freedom.',
    how: 'The bearing carries the shaft. Stops limit how far it can swing. Gravity pulls down, so a weight held straight out is hardest to support.',
    deep: 'The holding moment is the cross product of the position vector and the opposing force. Angle here is measured from horizontal.',
    numbers: 'A newton measures push or pull. A newton-metre is the turning effect of one newton at a right angle one metre from the pivot.',
    limit: 'The load is a point at the end of a weightless, still arm. The stops clip the request. Impacts and bearing friction are omitted.',
    problem:
      'The arm droops when level. The drive may be too weak. Support it, move the weight closer to the pivot and try again. Shorten the reach or change the gearing.',
    test: 'Check the drive rail with a meter while moving from vertical toward horizontal. Compare current with the continuous torque rating. A stall rating cannot establish safe holding time.',
    where: 'A pan-and-tilt bracket has two of these joints. An MG996R can drive a small bracket.',
    spec: 'A 608 bearing has an 8 mm bore, 22 mm outside diameter and 7 mm width. Shaft retention and thrust loading still need separate checks.',
  },
  prismatic: {
    what: 'A prismatic joint lets a carriage slide along one line without twisting.',
    use: 'The guide constrains five degrees of freedom and reacts the component of weight normal to travel.',
    how: 'Sleeves run on parallel rods. As you tip the rail upright, more of the weight tries to pull the carriage down the track.',
    deep: 'Resolve mg along the rail with sin θ and normal to it with cos θ. At 90° the drive carries the full weight.',
    numbers: 'The actual position stops at either end. Holding force is the uphill push needed to keep the load still.',
    limit: 'Travel is 200 mm. This static model ignores friction, the weight of the carriage and any impact at a stop.',
    problem:
      'The slide scrapes or stalls. Support the load, switch off and slide it by hand. Clean the rods and align them if the resistance changes along the rail.',
    test: 'Isolate the limit switch and check continuity with a meter as the carriage approaches it. Adjust the trip point before the hard stop and verify the homing direction.',
    where: 'Printer beds and small pick-and-place machines often run on linear bearings.',
    spec: 'An LM8UU bearing runs on an 8 mm shaft. A common body is 15 mm in diameter and 24 mm long.',
  },
  arm: {
    what: 'Two pivoting links can place a tool anywhere inside the blue band.',
    use: 'Forward kinematics maps angles to position. Inverse kinematics finds a pose for a target point.',
    how: 'First choose the shoulder and elbow angles to see where the tip lands. Choose Find angles to enter a target instead. The second link is too short to fold all the way back to the base.',
    deep: 'The cosine rule gives two elbow branches. The solver uses positive elbow angle. At full extension or full fold the two branches meet and the Jacobian loses rank.',
    numbers: 'The links are 18 cm and 12 cm long. Their sum gives the farthest reach, 30 cm. Their difference leaves a 6 cm hole in the middle.',
    limit:
      'Both joints turn freely in one plane. The model ignores collisions and joint stops. An unreachable target stays red and the arm parks folded.',
    problem:
      'The elbow jumps near full reach. A small target change can ask for a large joint change. Move the path inward and keep the same elbow bend.',
    test: 'Verify zero offsets at a known pose. Scope both encoder channels while jogging one joint at a time. Correct direction and offsets before changing the inverse solver.',
    where: 'A desktop drawing arm can use two STS3215 bus servos to position a pen.',
    spec: 'A 12-bit position scale divides a revolution into 4096 counts. Link calibration and gear play affect actual tip accuracy.',
  },
  encoder: {
    what: 'An encoder tells a robot how far a wheel has turned and which way it went.',
    use: 'Two digital channels a quarter cycle apart form a quadrature encoder. Four transitions per cycle give four times the line count.',
    how: 'Two light readers see slots pass in a different order. A changes first going forward. B changes first going backward. The two traces are separated vertically so you can follow each edge.',
    deep: 'Forward states follow 00, 10, 11, 01. The decoder rejects two-bit jumps. Missing several edges can also look like a valid reverse step or no motion at all.',
    numbers: 'One turn gives 96 changes here. Set skip to zero to read every one. Skipping a change can spoil the next reading too.',
    limit: 'The plot shows the original signals. The decoder drops every chosen change, with no correction from an absolute position reference.',
    problem:
      'The wheel returns to its start but the count is different. Slow it down and repeat. If that helps, shorten the wires or use a faster counter.',
    test: 'Scope A and B together at the input pins. Check rise time, phase order and logic levels at peak speed. Use a hardware quadrature counter if software misses edges.',
    where: 'Slotted optical encoders measure wheel travel. An AS5600 instead reads the angle of a nearby magnet.',
    spec: 'The AS5600 reports 12-bit absolute angle over I²C. It does not supply this example’s A/B pair.',
  },
  imu: {
    what: 'An inertial measurement unit, or IMU, helps a balancing robot tell which way it is leaning.',
    use: 'Pitch or roll can be referenced to gravity. Gravity alone provides no heading reference for yaw.',
    how: 'A gyro measures how fast the board turns. A tiny constant error adds up. An accelerometer feels gravity but also feels bumps. The filter follows quick turns with the gyro and gently corrects the result with gravity.',
    deep: 'The complementary filter uses a first-order high-pass contribution from integrated rate and a low-pass contribution from accelerometer tilt.',
    numbers: 'Bias is the error added each second. A long filter time trusts the gyro longer. Compare the final angles after ten seconds.',
    limit:
      'One axis rocks through 20° either way. Noise is added to the tilt angle. The model skips travel acceleration and temperature changes.',
    problem:
      'A level robot slowly appears to tip. Keep the board still and watch the gyro reading. Average the resting reading and subtract it before adding up turns.',
    test: 'Check supply ripple with a scope and inspect sample timestamps for gaps. Log static bias after warm-up. Verify accelerometer magnitude approaches 1 g at rest.',
    where: 'The MPU-6050 combines a three-axis gyro with a three-axis accelerometer.',
    spec: 'Its selectable ranges include ±250°/s and ±2 g. Scale raw values using the configured range.',
  },
  ultrasonic: {
    what: 'A short sound above human hearing lets a robot measure a gap without touching anything.',
    use: 'The receiver measures round-trip time of flight. Air temperature changes the scale factor.',
    how: 'One can sends sound. The other listens for the reflection. Divide the total distance the sound traveled by two to find the gap.',
    deep: 'The dry-air sound speed approximation is linear near room temperature. Humidity, target angle and transducer ringing introduce other errors.',
    numbers:
      'A millisecond is a thousandth of a second. Change air temperature with the gap fixed. The error shows what a timer assuming 343 metres per second would report.',
    limit: 'The two cans count as one point. The model shows one direct echo. The gap and the pulse are enlarged for clarity.',
    problem:
      'A sloped board seems to vanish. Its echo can bounce away from the receiver. Try a flat book facing the sensor. Turn the sensor toward the surface.',
    test: 'Scope trigger and echo against ground. Confirm the trigger pulse and compare echo width at two known distances. Level-shift a 5 V echo before a 3.3 V-only input.',
    where: 'HC-SR04 modules are common on small obstacle-avoiding cars.',
    spec: 'A typical HC-SR04 uses a 5 V supply, a trigger of at least 10 µs and an eight-cycle burst near 40 kHz.',
  },
  lidar: {
    what: 'A spinning laser scanner makes a floor plan by measuring the nearest surface in many directions.',
    use: 'A planar scan converts polar range and bearing into a Cartesian point cloud.',
    how: 'The beam stops at the first wall. Each reading leaves a green dot. Move the scanner sideways to see what the corner hides.',
    deep: 'For each ray the solver intersects every finite wall segment and keeps the smallest nonnegative distance. Real scanners can infer range by triangulation or flight time.',
    numbers: 'More rays put the dots closer together. The graph unwraps one full turn, starting to the right. Short dips mean nearby walls.',
    limit:
      'The room is 4 m by 2.9 m with a recess. Rays are ideal and walls are opaque. Opening the scanner lifts the scan layer for inspection.',
    problem:
      'Part of the map disappears. A corner may block the beam or glass may pass it through. Try an opaque card in that direction. Move the scanner away from the obstruction.',
    test: 'Check motor supply with a meter and inspect the serial stream with a scope or logic analyzer. Compare angular coverage and packet continuity before blaming the optics.',
    where: 'An RPLIDAR A1 can scan a full circle on a small indoor rover.',
    spec: 'The A1 uses optical triangulation. The four-second sweep here is slowed for inspection.',
  },
  camera: {
    what: 'A camera turns directions in the world into positions on a flat sensor.',
    use: 'The pinhole model projects a point by dividing its transverse coordinate by depth.',
    how: 'Imagine a dark box with a tiny hole. Rays cross at the hole, so the image flips. Move the sensor farther behind the hole and the same object takes up more of it.',
    deep: 'A physical image plane gives the minus sign. Computer vision often uses a virtual plane in front of the pinhole and a positive projection.',
    numbers:
      'Field of view is the angle between the blue lines. A longer focal length gives a narrower view. If the orange ray misses the sensor, the point is outside the picture.',
    limit:
      'The drawing shows a horizontal slice with the camera enlarged. The ideal 6.4 mm sensor has no lens distortion, focus blur or pixel rounding.',
    problem:
      'A nearby object gets cut off. It may be outside the viewing angle. Center it and move back. Choose a shorter focal length if space is limited.',
    test: 'Measure the visible width of a flat grid at known depth. Compare it with 2Z tan(FOV/2). If frames drop too, scope the supply during capture before adjusting calibration.',
    where: 'A Raspberry Pi Camera Module 2 uses a Sony IMX219 image sensor.',
    spec: 'The IMX219 has 3280 × 2464 active image pixels in full-resolution mode. Its sensor size differs from this example.',
  },
  bridge: {
    what: 'Four electronic switches let one battery drive a motor in either direction.',
    use: 'The bridge controls polarity. Pulse-width modulation (PWM) controls mean winding voltage by changing the fraction of each period spent on.',
    how: 'Green switches conduct. A diagonal pair sends current through the motor. The opposite pair reverses it. Between pulses both lower switches give the current a path to keep flowing.',
    deep: 'This is slow-decay, sign-magnitude PWM. A brief dead time between complementary gate commands prevents overlap. Shoot-through bypasses the motor and can destroy the switches.',
    numbers:
      'Changing the on time is called pulse-width modulation, or PWM. At half on time the ideal average is half the supply voltage. A negative average means reverse. The orange dot follows the powered path. Red switches show a dangerous short.',
    limit:
      'The switches are ideal. The model shows the commanded path and voltage. It omits current ripple, diode drops and switching delays. Never try the short on hardware.',
    problem:
      'The motor only moves one way. A control wire may be loose. Switch off, check both input wires and reconnect them. Stop using a board that heats up with the motor disconnected.',
    test: 'Check logic with the motor disconnected and a current-limited supply. Scope each input relative to logic ground. Use a differential probe across the motor. A grounded probe clip on a switching node can short it.',
    where: 'A TB6612FNG or L298N board can drive two brushed motors.',
    spec: 'The TB6612FNG uses MOSFET outputs. The older bipolar L298N can lose several volts across the conducting pair under load.',
  },
  battery: {
    what: 'A battery stores energy for a robot. Its voltage can fall just when the motors need the most power.',
    use: 'A series resistance models instantaneous voltage sag at a fixed open-circuit voltage.',
    how: 'Current meets resistance inside the pack. Some energy turns into heat there. Draw twice the current and the voltage drop doubles while heating rises fourfold.',
    deep: 'Capacity in ampere-hours divided by current gives ideal discharge hours. Multiplying the capacity number by the continuous C rating gives the rated current in amperes.',
    numbers:
      'A 2 ampere-hour pack could ideally give 2 amps for an hour. A 3C rating on that pack means a 6 amp limit. Raising the rating alone does not add stored energy.',
    limit:
      'The model holds the unloaded voltage at 7.4 V. Charge level, age, temperature and the low-voltage cutoff change real run time. The cutaway is virtual. Keep real cells sealed.',
    problem:
      'The robot restarts when it accelerates. The pack voltage may dip. Try a charged, correctly rated pack and check for loose connectors. Stop using damaged or swollen cells.',
    test: 'Measure voltage across the pack before and during a known rated load. Estimate resistance from ΔV/ΔI. Repeat at the controller to find wiring loss. Never put a current meter directly across the pack.',
    where: 'Two lithium-ion cells in series often power small rovers. The cylindrical 18650 size is common.',
    spec: 'A conventional 4.2 V full-charge cell gives 8.4 V for a fully charged two-series pack. Verify chemistry and pack protection before selecting a charger.',
  },
  regulator: {
    what: 'A regulator gives electronics a steady lower voltage as the battery voltage changes.',
    use: 'Compare dissipation for a 5 V linear pass stage and a step-down switching converter, also called a buck.',
    how: 'The linear part turns extra voltage into heat. The buck switches quickly. A coil and a charge store smooth the bursts into a steady output.',
    deep: 'In continuous conduction an ideal buck balances inductor volt-seconds with duty Vout/Vin. The efficiency input separately estimates aggregate conduction and switching losses.',
    numbers:
      'Both sides feed the same load. Watts of heat measure how fast energy is wasted. Raise the input voltage to see which side needs more cooling.',
    limit:
      'Both outputs stay at 5 V. The buck uses a fixed efficiency and a 100 kHz illustration. The model omits idle current, minimum voltage margin and thermal shutdown.',
    problem:
      'The board works at first, then cuts out when hot. Reduce the load and let it cool. If it recovers, improve cooling or choose a suitable buck supply.',
    test: 'Meter input and output under load. Check output ripple with a short scope ground spring. Estimate junction rise from loss times the actual board’s thermal resistance.',
    where: 'A 7805 is a familiar linear part. Many adjustable buck boards use an LM2596.',
    spec: 'A standard 7805 targets 5 V. The LM2596 switches near 150 kHz. A module’s cooling and inductor can limit output current.',
  },
  pid: {
    what: 'A controller keeps checking the arm and correcting its position, like your hand balancing a tray.',
    use: 'The joint tracks a 60° step under gravity with limited drive torque and measured velocity feedback.',
    how: 'P pushes harder when the gap is big. I remembers a gap that persists. D slows the arm as it moves. Too much stored error can keep pushing after the arm passes the goal. This is wind-up.',
    deep: 'Derivative acts on measured angle to avoid setpoint kick. Limiting wind-up suspends integration while a saturated command and error point in the same direction.',
    numbers:
      'Overshoot is how far the arm goes past the goal. Set I to zero and look at the gap left after six seconds. Increase I and compare both wind-up settings.',
    limit:
      'The controller updates every 10 ms. The simulation advances in 1 ms steps. The final gap estimates steady error only if motion has settled. The model omits sensor noise and gear play.',
    problem:
      'The arm swings back and forth. Try less P and I, then add a little D. If it stays below the goal at full push, reduce the load before tuning again.',
    test: 'Log error, integral and clipped torque. Scope the motor command against an encoder edge. Check feedback sign at low current. If the integral keeps growing at the limit, enable clamping.',
    where: 'A robot elbow uses position feedback from an encoder such as an AS5600.',
    spec: 'A 12-bit encoder gives about 0.088° per count. Differentiating single counts at short intervals can produce noisy torque commands.',
  },
  loop: {
    what: 'A small computer repeatedly reads a sensor, works out a correction and sends it to the motor.',
    use: 'A sampled controller holds the last torque between updates. Jitter is variation in the interval between samples.',
    how: 'A late update leaves the old push on for longer. The arm can pass the goal before the next correction. Compare the moving arm with the line for evenly spaced updates.',
    deep: 'The controller uses measured elapsed time for integration and velocity. This corrects the arithmetic. It cannot remove the delay of a late sample or the zero-order hold.',
    numbers:
      'A 10 ms period means 100 updates per second. With 50% jitter, each gap can be between 5 and 15 ms. The graph compares equal average settings with and without timing variation.',
    limit:
      'Each replay uses the same sequence of random delays rounded to milliseconds. The joint and gains match the control example with wind-up limited. There is no separate sensor delay.',
    problem:
      'The arm twitches whenever the program prints a message. Turn printing off and repeat. Read and drive on a timer, then send messages between updates.',
    test: 'Toggle a spare pin at each cycle start. Scope successive edges and record minimum and maximum spacing during heavy traffic. Move blocking I/O out of the timer path.',
    where: 'An Arduino Uno R3 uses an ATmega328P to run a repeating program.',
    spec: 'The Uno R3 clock runs at 16 MHz. Update rate depends on the work in each pass and any interrupt or I/O delays.',
  },
};
