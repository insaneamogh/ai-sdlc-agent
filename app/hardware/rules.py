"""The hardware checks: what each is called, how serious it is, why it matters and what to do.

Every one is computed from the files. `proven` means nothing had to be assumed, `likely` that something was, and `opinion` that it is advice.
"""

import re
from collections import defaultdict
from typing import Dict, List, NamedTuple, Optional, Tuple

from app.insight.project import Project, in_tests
from app.insight.review import MANY, SEVERITIES, Rule, excerpt


class Found(NamedTuple):
    rule: str
    file: str
    line: int
    note: str
    subject: str = ""  # what it is about. The same subject in the old version means that a change did not bring it in
    level: str = "proven"
    severity: str = ""  # where it differs from the one of the rule
    also: Tuple[str, ...] = ()
    end: int = 0
    hide: bool = False  # the line holds a password


RULES: Dict[str, Rule] = {
    # ---- firmware: pins
    "pin-conflict": Rule("One pin is used for two things", "bug", "high",
        "A pin is one wire. When two parts of the program use it for different jobs, each undoes what the other did, and one of the two devices does not work.",
        "Give one of them another free pin, both in the code and on the board."),
    "pin-no-mode": Rule("Pin is used but never set up", "bug", "medium",
        "After a restart every pin is an input. Writing to an input only switches a weak resistor, so a lamp hardly glows and a motor driver sees no clear signal.",
        "Call `pinMode(pin, OUTPUT)` or `pinMode(pin, INPUT)` once in `setup()`."),
    "pin-input-only": Rule("This pin can only listen", "bug", "high",
        "Pins 34 to 39 of the ESP32 have no output stage and no built-in pull-up resistor. The call does nothing and reports no error.",
        "Move an output to another pin, such as 16 to 19, 21 to 23, 25 to 27, 32 or 33. For a button on 34 to 39, add a resistor of about 10 kΩ to 3.3 V."),
    "pin-flash": Rule("This pin belongs to the memory chip", "bug", "high",
        "On the usual ESP32 and ESP8266 modules, pins 6 to 11 are the wires to the chip that holds your program. Using them makes the board crash and restart.",
        "Use another pin."),
    "pin-strapping": Rule("Pin that is read while the board starts", "risk", "low",
        "The ESP32 looks at a few pins at power-on to decide how to start. Something connected there can pull the pin the wrong way, and then the board does not start.",
        "Take another pin if one is free. If not, check that whatever is connected leaves the pin alone during power-on."),
    "pwm-no-pin": Rule("This pin cannot dim", "bug", "medium",
        "`analogWrite` switches a pin on and off very fast, and only some pins have the timer for that. On the others it is just on from 128 upwards, and off below.",
        "Use a pin marked with `~` on the board. On an Uno or Nano those are 3, 5, 6, 9, 10 and 11."),
    "adc2-wifi": Rule("Analogue pin that stops working with WiFi", "bug", "high",
        "The ESP32 has two converters for analogue signals. The WiFi radio takes the second one for itself, so readings on its pins fail as soon as WiFi is on.",
        "Move the sensor to a pin of the first converter: 32 to 39."),
    # ---- firmware: interrupts and time
    "isr-not-volatile": Rule("Changed by an interrupt, but not marked volatile", "bug", "medium",
        "An interrupt changes this variable behind the back of the main program. Without `volatile` the compiler may keep an old copy in a register and never look again.",
        "Write `volatile` in front of its type."),
    "isr-torn-read": Rule("Number can change while it is being read", "bug", "medium",
        "This processor handles 8 bits at a time, so a larger number is read in several steps. If the interrupt comes in between, half of it is old and half new, and the value is far off.",
        "Copy it with interrupts off: `noInterrupts(); long copy = value; interrupts();` and use the copy."),
    "isr-slow": Rule("Slow work inside an interrupt", "bug", "high",
        "While an interrupt handler runs, everything else stands still, including the clock that `delay` waits for and the port that `Serial` sends through. The program can hang or crash.",
        "Only set a flag or count in the handler. Do the work in `loop()` when it sees the flag."),
    "long-delay": Rule("Long pause in a loop that also reads a button", "bug", "low",
        "During `delay()` the program does nothing at all. A button that is pressed and released in that time is never seen.",
        "Note the time with `millis()` and do the slow thing when enough time has passed, so that `loop()` runs through thousands of times a second."),
    "millis-int": Rule("Time is kept in a number that is too small", "bug", "medium",
        "`millis()` counts milliseconds since the start. An `int` on an 8-bit Arduino ends at 32,767, so after half a minute the time turns negative and the comparison goes wrong.",
        "Use `unsigned long` for everything that holds a time."),
    "millis-compare": Rule("Comparison that fails when the clock starts over", "bug", "low",
        "`millis()` goes back to 0 after about 50 days. The sum on the other side goes over the end earlier or later than the clock does, and then the action comes at once or not for weeks.",
        "Subtract: `millis() - start >= interval`. That stays right across the jump."),
    "pulse-no-timeout": Rule("Waits up to a second for an echo", "risk", "low",
        "Without a third value `pulseIn` waits a full second when no pulse comes. If the sensor is unplugged or nothing is in reach, the whole program stops that long every time.",
        "Give a limit in microseconds as the third value. For an ultrasonic sensor, 30000 is enough for about 5 metres."),
    "endless-wait": Rule("Waits without a limit", "risk", "low",
        "The loop ends only when the outside world does what is expected. If the network is away or a wire is loose, the program stands still here until someone presses reset.",
        "Remember when the waiting began, and give up or go on without it after a few seconds. Feeding a watchdog in the loop keeps it from resetting the board."),
    # ---- firmware: numbers and the serial port
    "integer-division": Rule("Division that always gives a whole number", "bug", "high",
        "Two whole numbers are divided, so C drops everything after the point. A fraction below one becomes 0, and everything it is multiplied with as well.",
        "Make one of the two a decimal number: `1.0 / 3`, or `value / 1023.0`."),
    "int-overflow": Rule("Result does not fit into the number", "bug", "high",
        "On an 8-bit Arduino whole numbers are 16 bits wide and end at 32,767. The multiplication goes past that and comes out as something else, often negative.",
        "Put `UL` behind one of the numbers, as in `60UL * 1000`. Then it is worked out with 32 bits."),
    "serial-no-begin": Rule("Writes to a serial port that was never opened", "bug", "medium",
        "Nothing arrives on the computer, because the speed of the connection was never set.",
        "Call `Serial.begin(115200)` first in `setup()`, and choose the same speed in the monitor."),
    "serial-baud": Rule("The two ends of the serial line use different speeds", "bug", "medium",
        "The program and the monitor have to agree how long one bit lasts. If they do not, you see random characters.",
        "Set `monitor_speed` in platformio.ini to the number in `Serial.begin`."),
    "wifi-password": Rule("Password in the code", "risk", "medium",
        "Everyone who can read the code can use it, and it stays in the Git history after you delete it. It can also be read out of the finished firmware.",
        "Change the password if this code was ever shared. Put it into a file such as `secrets.h` that `.gitignore` leaves out, or let the user enter it in a set-up page."),
    # ---- firmware: things that move
    "motor-no-stop": Rule("The motor may keep running if commands stop", "risk", "medium",
        "If the radio, cable or computer fails, a motor can keep running on the last command.",
        "Remember when the last command came. If it is older than about half a second, stop the motors. Try it by pulling the cable while the wheels are off the ground."),
    "motor-no-limit": Rule("Number from outside goes straight to a motor", "risk", "low",
        "A typing mistake or a damaged message can ask for a position or speed that the mechanics do not survive.",
        "Limit it first: `constrain(value, lowest, highest)`."),
    "turn-other-way": Rule("Function does not turn the way its name says", "bug", "medium",
        "Everything that calls it expects the turn in its name. The robot then turns away from what it should turn to, for example away from the line it follows.",
        "Swap the directions of the two wheels in this function. If the robot turns correctly in real life, two wires are crossed: swap them back, because the other functions trust the names too."),
    "echo-voltage": Rule("Check the echo voltage", "risk", "high",
        "A 5 V HC-SR04 can send 5 V back on its echo wire. That can damage a 3.3 V input.",
        "Check the sensor output before connecting it. Use a voltage divider or a level shifter to bring a 5 V echo down to 3.3 V."),
    "motor-driver": Rule("Check for a motor driver", "risk", "high",
        "A DC motor can draw more current than a pin can supply. It can also send a voltage spike back into the board.",
        "Connect the pin to a motor driver. Power the motor through the driver."),
    "i2c-address": Rule("Check for a shared I2C address", "risk", "medium",
        "Two devices at the same address on one bus can answer at the same time and spoil the reading.",
        "Change one address or put the devices on separate buses or separate channels of an I2C multiplexer."),
    "echo-zero": Rule("No echo means the distance is unknown", "risk", "medium",
        "A reading of 0 means no echo came back in time. The sensor may be unplugged or the wait may be too short. The path may still be blocked.",
        "Stop on 0 and read again. Give up after a short time and stay stopped until you get a valid reading. Check the sensor and its time limit."),
    "echo-timeout": Rule("The echo wait may be too short", "risk", "medium",
        "Sound has to reach the object and come back before the wait ends. Otherwise the sensor can read 0.",
        "Allow about 58 microseconds per centimetre, plus time for the pulse to start. Stop and retry if no echo comes back."),
    # ---- robot models
    "robot-unreadable": Rule("Robot model that cannot be read", "bug", "high",
        "The file is not valid XML, so no tool can load the robot.",
        "Correct the place named here. Most often a bracket or a closing tag is missing."),
    "robot-roots": Rule("The robot is in several pieces", "bug", "high",
        "A robot model is a tree: one base, and every other part hangs on a joint. Here more than one part hangs on nothing, so loaders refuse the file or show only one piece.",
        "Connect the extra part with a joint, or delete it."),
    "robot-cycle": Rule("The parts hang on each other in a circle", "bug", "high",
        "Each part gets its position from the one before. In a circle nobody has a position, and the file cannot be loaded.",
        "Remove one joint of the circle. A closed mechanism needs a `mimic` joint, or a simulator that knows loops."),
    "robot-two-parents": Rule("A part hangs on two joints", "bug", "high",
        "In this format every part has exactly one place where it is attached.",
        "Keep one of the joints."),
    "joint-incomplete": Rule("Joint missing a link", "bug", "high",
        "A simulator needs both ends of a joint to connect the parts. MuJoCo rejects this model when it loads the URDF.",
        "Give the joint a `<parent link='...'/>` and a `<child link='...'/>` that name existing parts."),
    "link-unknown": Rule("Joint connects a part that does not exist", "bug", "high",
        "The name is written nowhere else in the robot, so the file cannot be loaded.",
        "Correct the name, or add the part."),
    "duplicate-name": Rule("Two parts have the same name", "bug", "high",
        "Names are how everything else finds a part. With two of them loaders stop, or quietly use only one.",
        "Give each its own name."),
    "joint-no-limit": Rule("Joint without the limits it must have", "bug", "high",
        "This kind of joint needs a `<limit>` with `effort` (largest force) and `velocity` (largest speed). Without them the robot is refused when it is loaded.",
        'Add for example `<limit lower="-1.57" upper="1.57" effort="10" velocity="1"/>`. Angles are in radians.'),
    "joint-limit-order": Rule("Lowest and highest position are swapped", "bug", "high",
        "The lower limit is above the upper one, so there is no position the joint may take.",
        "Swap the two numbers, or correct the sign."),
    "joint-axis-zero": Rule("Joint without a direction", "bug", "high",
        "The axis is `0 0 0`. Nothing can turn around or slide along a line that has no direction.",
        "Write the direction, such as `0 0 1` for turning around the upright axis."),
    "mimic-unknown": Rule("Joint follows a joint that does not exist", "bug", "high",
        "It is meant to copy the movement of another joint, and there is none with that name.",
        "Correct the name in `<mimic joint=...>`."),
    "control-unknown-joint": Rule("Controls a joint that does not exist", "bug", "high",
        "The motor or controller names a joint that the robot model does not have, so it cannot start.",
        "Use the exact name of a joint of this robot."),
    "inertial-incomplete": Rule("Incomplete inertial data", "bug", "high",
        "Mass tells a simulator how hard a part is to move. Inertia tells it how hard the part is to turn. MuJoCo rejects a URDF inertial block missing either one.",
        "Add both `<mass>` and `<inertia>` inside `<inertial>`. Use the values for this part."),
    "inertia-missing": Rule("Moving part without a mass", "risk", "medium",
        "For drawing the robot this is fine. A physics simulator needs to know how heavy a part is: without it, the part is left out, or the robot explodes or falls through the floor.",
        "Add `<inertial>` with mass, centre and inertia. A CAD program can work them out, or start with the formula for a box."),
    "mass-not-positive": Rule("Mass is zero or negative", "bug", "high",
        "Nothing that moves has no mass. The simulator divides by it, and the robot flies apart or is refused.",
        "Weigh the part or take the value from the CAD program. In kilograms."),
    "inertia-invalid": Rule("Inertia that no real object can have", "bug", "medium",
        "The six numbers say how hard it is to turn the part around each axis. For a real object all three main values are above zero, and none is larger than the other two together. Simulators refuse this or become unstable.",
        "Let the CAD program export them again, about the centre of mass, and check the unit: kg·m²."),
    "inertia-scale": Rule("Inertia does not fit the size and mass", "bug", "medium",
        "An object of this mass and size cannot be that hard to turn, or that easy. Most often the numbers are in g·mm² where kg·m² is meant.",
        "Check the units of the CAD export. For a box, the value around one axis is mass / 12 × (a² + b²), in metres."),
    "mesh-missing": Rule("The shape file is not there", "bug", "medium",
        "The model names a file with the shape of this part. It is not in the project, so the part is invisible or the robot does not load.",
        "Add the file, or correct the path. On Linux, small and capital letters are different."),
    "mesh-millimetres": Rule("Shape is probably a thousand times too large", "bug", "medium",
        "Robot models are in metres. CAD programs mostly export millimetres, so a part of 10 cm becomes 100 metres.",
        'Add `scale="0.001 0.001 0.001"` to the mesh, or export it in metres.'),
    "collision-missing": Rule("Part that nothing can touch", "risk", "low",
        "It has a shape to look at and none to bump into. In a simulation other things pass through it.",
        "Add `<collision>`. A simple box or cylinder around the part is enough, and is faster than the exact shape."),
    # ---- ROS
    "topic-type": Rule("Sender and receiver disagree about the message", "bug", "high",
        "The two ends of a topic must use the same message type. If they do not, ROS never connects them, and most tools show no error.",
        "Use the same type on both sides."),
    "topic-qos": Rule("Receiver asks for more than the sender promises", "bug", "high",
        "One side sends without a guarantee, the other insists on one. ROS 2 then connects nothing, and only a warning in the log says so.",
        "Use the same reliability on both sides. For sensor data that is mostly `best effort`."),
    "topic-typo": Rule("Two topic names that differ by a letter", "bug", "medium",
        "One is only sent to and the other only listened to. ROS does not complain about it: the receiver just waits for ever.",
        "Write the name the same way on both sides."),
    "topic-unheard": Rule("Listens to a topic nobody here sends to", "risk", "low",
        "Nothing in this project sends to it. That is fine when a driver, a simulator or another package does.",
        "Check with `ros2 topic info` while the robot runs, and write in the README where it comes from."),
    "callback-sleep": Rule("Pause inside a callback", "bug", "medium",
        "A node normally handles one thing after the other. While this callback sleeps, no other message, timer or stop command of the node is handled.",
        "Use a timer for what should happen later."),
    "velocity-no-stop": Rule("Does not stop the robot when it ends", "risk", "low",
        "Many robots keep the last speed they were told. If this program ends or crashes while driving, nothing here tells the robot to stop.",
        "Send a speed of zero when the node shuts down, and let the motor controller stop by itself when no command comes for half a second."),
    "package-undeclared": Rule("Uses a ROS package that the project does not name", "bug", "medium",
        "It works on your machine because the package happens to be installed. On a clean robot or in a container, `rosdep` does not install it and the start fails.",
        "Add `<depend>name</depend>` to package.xml, and for C++ also `find_package(name REQUIRED)` to CMakeLists.txt."),
}  # fmt: skip


_PER_ROBOT = {"inertia-missing", "mass-not-positive", "inertia-invalid", "inertia-scale", "mesh-missing", "mesh-millimetres", "mimic-unknown", "joint-no-limit", "control-unknown-joint", "link-unknown"}


def as_findings(project: Project, marks: List[Found]) -> List[dict]:
    """The same form as the findings of the review. Many of a kind in one file become one: small ones, and those of a robot with thirty fingers."""
    grouped: Dict[Tuple[str, str], List[Found]] = defaultdict(list)
    for mark in dict.fromkeys(marks):
        grouped[mark.rule, mark.file].append(mark)
    out = []
    for (rule, _), group in grouped.items():
        group.sort(key=lambda m: m.line)
        worst = lambda m: SEVERITIES.index(m.severity or RULES[rule].severity)  # noqa: E731
        if len(group) > MANY and (rule in _PER_ROBOT or all(worst(m) == 2 for m in group)):
            group.sort(key=lambda m: (worst(m), m.line))
            also = tuple(f"{m.file}:{m.line}" for m in group[1:])
            group = [group[0]._replace(note=f"{len(group)} times in this file. {group[0].note}", also=also, subject=f"{len(group)} times")]
        out += [f for m in group if (f := _finding(project, m))]
    return sorted(out, key=lambda f: (SEVERITIES.index(f["severity"]), f["file"], f["line"]))


def _finding(project: Project, mark: Found) -> Optional[dict]:
    source, rule = project.sources.get(mark.file), RULES[mark.rule]
    if not source:
        return None
    line = min(max(mark.line, 1), len(source.lines))
    end, severity = min(max(mark.end, line), len(source.lines)), mark.severity or rule.severity
    code = excerpt(source, line, end)
    if mark.hide:
        at = line - code["start"]
        code["lines"][at] = re.sub(r"\"[^\"]*\"|'[^']*'", '"[hidden]"', code["lines"][at])
    return {
        "rule": mark.rule, "title": rule.title, "kind": rule.kind, "severity": "low" if in_tests(mark.file) and severity != "low" else severity, "file": mark.file, "line": line, "end": end,
        "level": mark.level, "note": mark.note, "why": rule.why, "instead": rule.instead, "also": list(mark.also[:30]), "code": code, "by": "rules",
        "where": project.graph.label(project.around(mark.file, line)).split(" (")[0] if mark.file in project.graph.facts else "", "subject": mark.subject or mark.note,
    }  # fmt: skip
