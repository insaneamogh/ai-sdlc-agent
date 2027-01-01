"""What the machine is and does, worked out from programs as people write them."""

from pathlib import Path

import pytest

from app import hardware
from app.hardware import firmware
from app.hardware.machine import Machine
from app.hardware.story import Story
from tests.test_hardware import build

BRIDGE = """
#define ENA 5
#define IN1 2
#define IN2 3
#define ENB 6
#define IN3 4
#define IN4 7
void go(int a, int b, int c, int d, int speed) { }
void moveForward() { analogWrite(ENA, 180); analogWrite(ENB, 180); digitalWrite(IN1, HIGH); digitalWrite(IN2, LOW); digitalWrite(IN3, HIGH); digitalWrite(IN4, LOW); }
void moveBackward() { analogWrite(ENA, 180); analogWrite(ENB, 180); digitalWrite(IN1, LOW); digitalWrite(IN2, HIGH); digitalWrite(IN3, LOW); digitalWrite(IN4, HIGH); }
void turnLeft() { analogWrite(ENA, 180); analogWrite(ENB, 180); digitalWrite(IN1, LOW); digitalWrite(IN2, HIGH); digitalWrite(IN3, HIGH); digitalWrite(IN4, LOW); }
void halt() { digitalWrite(IN1, LOW); digitalWrite(IN2, LOW); digitalWrite(IN3, LOW); digitalWrite(IN4, LOW); }
"""
SETUP = "void setup() { for (int i = 2; i < 8; i++) pinMode(i, OUTPUT); pinMode(10, OUTPUT); pinMode(11, INPUT); }\n"
SONAR = "long distance() { digitalWrite(10, LOW); delayMicroseconds(2); digitalWrite(10, HIGH); delayMicroseconds(10); digitalWrite(10, LOW); long t = pulseIn(11, HIGH, 30000); return t * 0.034 / 2; }\n"


def machine(folder, code, readme=""):
    project = build(folder, {"robot.ino": code, **({"README.md": readme} if readme else {})})
    return Machine(firmware.programs(project)[0], readme), project


def rules(project):
    return [f["rule"] for f in hardware.look(project)[1]]


def test_pins_become_motors_and_a_sensor(tmp_path):
    m, _ = machine(tmp_path, BRIDGE + SETUP + SONAR + "void loop() { if (distance() > 20) moveForward(); else turnLeft(); delay(50); }")
    view = m.view()
    motors = {p["side"]: p["pins"] for p in view["parts"] if p["kind"] == "motor"}
    assert motors == {"left": {"a": 2, "b": 3, "speed": 5}, "right": {"a": 4, "b": 7, "speed": 6}}
    assert [p["pins"] for p in view["parts"] if p["kind"] == "sonar"] == [{"trig": 10, "echo": 11}]
    assert {x["name"]: x["text"] for x in view["moves"]} == {"moveForward": "drives forward", "moveBackward": "drives backward", "turnLeft": "turns left on the spot", "halt": "stops"}
    assert view["form"] == "rover" and view["title"] == "Two-wheeled robot that steers around what is in the way"


@pytest.mark.parametrize("top, body, motors", [
    ("int leftSpeed = 3; int leftDir = 12; int rightSpeed = 11; int rightDir = 13;", "digitalWrite(leftDir, HIGH); analogWrite(leftSpeed, 200); digitalWrite(rightDir, HIGH); analogWrite(rightSpeed, 200);", {"left": {"a": 12, "speed": 3}, "right": {"a": 13, "speed": 11}}),
    ("#define RIGHT_FORWARD 9\n#define RIGHT_BACKWARD 10\n#define LEFT_FORWARD 5\n#define LEFT_BACKWARD 6", "digitalWrite(LEFT_FORWARD, HIGH); digitalWrite(RIGHT_FORWARD, HIGH);", {"left": {"a": 5, "b": 6}, "right": {"a": 9, "b": 10}}),
    ("int pwmA = 3; // left motor\nint a1 = 4;\nint a2 = 5;\nint pwmB = 9; // right motor\nint b1 = 7;\nint b2 = 8;", "digitalWrite(a1, HIGH); digitalWrite(a2, LOW); digitalWrite(b1, HIGH); digitalWrite(b2, LOW); analogWrite(pwmA, 99); analogWrite(pwmB, 99);", {"left": {"a": 4, "b": 5, "speed": 3}, "right": {"a": 7, "b": 8, "speed": 9}}),
])  # fmt: skip
def test_other_ways_to_drive_a_motor(tmp_path, top, body, motors):
    pins = " ".join(f"pinMode({p}, OUTPUT);" for p in range(2, 14))
    m, _ = machine(tmp_path, f"// robot car with two motors\n{top}\nvoid setup() {{ {pins} pinMode(LEFT_BACKWARD, OUTPUT); pinMode(RIGHT_BACKWARD, OUTPUT); }}\nvoid forward() {{ {body} }}\nvoid loop() {{ forward(); }}")
    assert {p["side"]: p["pins"] for p in m.view()["parts"] if p["kind"] == "motor"} == motors


def test_a_motor_board_and_a_library_sensor(tmp_path):
    m, _ = machine(tmp_path, "#include <AFMotor.h>\n#include <NewPing.h>\nNewPing eye(A0, A1, 200);\nAF_DCMotor leftMotor(1);\nAF_DCMotor rightMotor(4);\nvoid setup() {}\nvoid ahead() { leftMotor.run(FORWARD); rightMotor.run(FORWARD); }\nvoid loop() { if (eye.ping_cm() > 30) ahead(); }")
    assert [(p["kind"], p.get("side"), p["pins"]) for p in m.view()["parts"]] == [("motor", "left", {"port": 1}), ("motor", "right", {"port": 4}), ("sonar", "front", {"trig": "A0", "echo": "A1"})]


def test_pins_that_go_through_a_helper(tmp_path):
    m, _ = machine(tmp_path, "// my car\nint in1 = 12; int in2 = 11; int in3 = 10; int in4 = 9;\nvoid ahead(int a, int b) { digitalWrite(a, HIGH); digitalWrite(b, LOW); }\nvoid behind(int a, int b) { digitalWrite(a, LOW); digitalWrite(b, HIGH); }\nvoid setup() { pinMode(in1, OUTPUT); pinMode(in2, OUTPUT); pinMode(in3, OUTPUT); pinMode(in4, OUTPUT); }\nvoid goForward() { ahead(in1, in2); ahead(in3, in4); }\nvoid goLeft() { behind(in1, in2); ahead(in3, in4); }\nvoid loop() { goForward(); delay(900); goLeft(); delay(300); }")
    assert {p["side"]: p["pins"] for p in m.view()["parts"]} == {"left": {"a": 12, "b": 11}, "right": {"a": 10, "b": 9}}
    assert m.moves["goLeft"]["text"] == "turns left on the spot"


def test_servos_as_wheels(tmp_path):
    m, _ = machine(tmp_path, "#include <Servo.h>\nServo leftWheel;\nServo rightWheel;\nServo arm;\nvoid setup() { leftWheel.attach(12); rightWheel.attach(13); arm.attach(9); }\nvoid loop() { leftWheel.write(180); rightWheel.write(0); arm.write(20); }")
    assert [(p["kind"], p["name"]) for p in m.view()["parts"]] == [("motor", "leftWheel"), ("motor", "rightWheel"), ("servo", "arm")]


def test_bundled_line_follower(tmp_path):
    sketch = Path(__file__).parents[1] / "ui/src/lab/run/line.ino"
    project = build(tmp_path, {sketch.name: sketch.read_text()})
    program = hardware.look(project)[0]["programs"][0]
    view = program["machine"]
    assert program["main"] == "line.ino" and view["form"] == "rover" and view["follows"] == "line"
    assert [p["pins"] for p in view["parts"] if p["kind"] == "motor"] == [
        {"a": 2, "b": 3, "speed": 5}, {"a": 4, "b": 7, "speed": 6}
    ]
    assert [p["pins"]["signal"] for p in view["parts"] if p["kind"] == "eye"] == [8, 9, 12]


def test_floor_sensors_are_sorted_from_left_to_right(tmp_path):
    m, _ = machine(tmp_path, BRIDGE + "int rightSensor = 8; int middleSensor = 9; int farLeftSensor = 12; int leftSensor = 13;\n" + SETUP + "void loop() { // follow the black line\n if (digitalRead(rightSensor) || digitalRead(middleSensor) || digitalRead(farLeftSensor) || digitalRead(leftSensor)) moveForward(); else turnLeft(); }")
    eyes = [p for p in m.view()["parts"] if p["kind"] == "eye"]
    assert [(p["side"], p["far"]) for p in eyes] == [("left", True), ("left", False), ("middle", False), ("right", False)]
    assert m.view()["follows"] == "line"


def test_lamps_are_not_motors(tmp_path):
    m, _ = machine(tmp_path, "// a lamp for my robot shelf\n#define RED 3\n#define GREEN 5\nvoid setup() { pinMode(RED, OUTPUT); pinMode(GREEN, OUTPUT); }\nvoid loop() { digitalWrite(RED, HIGH); digitalWrite(GREEN, LOW); delay(500); digitalWrite(RED, LOW); digitalWrite(GREEN, HIGH); delay(500); }")
    assert m.view()["form"] == "board" and {p["kind"] for p in m.view()["parts"]} == {"led"}


def flat(steps):
    return [t for s in steps for t in ([s["text"]] if s["kind"] != "choice" else [x for o in s["options"] for x in [f"if {o['when']}" if o["when"] else "otherwise", *flat(o["do"])]]) + flat(s.get("do", []))]


def test_the_loop_in_words(tmp_path):
    code = BRIDGE + SETUP + SONAR + "#include <Servo.h>\n#define NEAR 25\nServo head;\nvoid look() { head.write(30); delay(400); if (distance() > NEAR) turnLeft(); }\nvoid prepare() { head.attach(9); }\nvoid loop() { int x = 3; long d = distance(); if (d > NEAR && x != 4) { moveForward(); } else { halt(); look(); } delay(1500); }"
    m, _ = machine(tmp_path, code)
    assert flat(Story(m).tell()) == ["measures the distance (d)", "if d is more than 25 and x is not 4", "drives forward", "otherwise", "stops", "look", "turns head to 30°", "waits 400 ms", "measures the distance", "if distance() is more than 25", "turns left on the spot", "waits 1.5 s"]


def test_speeds_in_a_call_make_a_curve(tmp_path):
    drive = "void drive(int right, int left) { digitalWrite(IN1, HIGH); digitalWrite(IN2, LOW); digitalWrite(IN3, HIGH); digitalWrite(IN4, LOW); analogWrite(ENA, left); analogWrite(ENB, right); }\n"
    m, _ = machine(tmp_path, BRIDGE + drive + SETUP + "int v = 150;\nvoid loop() { drive(v, v); drive(v, v * 0.5); drive(v / 2, v); }")
    assert flat(Story(m).tell()) == ["drives forward", "curves left", "curves right"]


def test_a_command_from_a_phone(tmp_path):
    m, _ = machine(tmp_path, BRIDGE + SETUP + "void loop() { if (Serial.available() > 0) { char c = Serial.read(); switch (c) { case 'F': moveForward(); break; case 'S': halt(); break; } } }")
    assert flat(Story(m).tell()) == ["if a command has arrived", "receives a command (c)", "if c is 'F'", "drives forward", "if c is 'S'", "stops"]
    assert m.view()["title"].endswith("is steered from a phone or computer")


NAMED = BRIDGE.replace("IN1", "LEFT_A").replace("IN2", "LEFT_B").replace("IN3", "RIGHT_A").replace("IN4", "RIGHT_B")


def test_a_turn_that_goes_the_other_way(tmp_path):
    right = NAMED.replace("void turnLeft", "void turnRight") + SETUP + "void loop() { moveForward(); turnRight(); }"
    m, project = machine(tmp_path / "a", right)
    assert "the left wheel is the slower one" in m.moves["turnRight"]["odd"] and rules(project).count("turn-other-way") == 1
    _, fine = machine(tmp_path / "b", NAMED + SETUP + "void loop() { moveForward(); turnLeft(); }")
    _, unknown = machine(tmp_path / "c", right.replace("LEFT_", "ONE_").replace("RIGHT_", "TWO_"))  # nobody says which wheel is which
    assert "turn-other-way" not in rules(fine) + rules(unknown)


def test_a_turn_that_drives_straight(tmp_path):
    straight = BRIDGE.replace("void turnLeft() { analogWrite(ENA, 180); analogWrite(ENB, 180); digitalWrite(IN1, LOW); digitalWrite(IN2, HIGH);", "void turnLeft() { analogWrite(ENA, 180); analogWrite(ENB, 180); digitalWrite(IN1, HIGH); digitalWrite(IN2, LOW);")
    m, project = machine(tmp_path, straight + SETUP + "void loop() { moveForward(); turnLeft(); }")
    assert "both wheels go forward" in m.moves["turnLeft"]["odd"] and "turn-other-way" in rules(project)


@pytest.mark.parametrize("measure, test, found", [
    (SONAR, "long d = distance(); if (d < 20) halt(); else moveForward();", True),
    (SONAR, "long d = distance(); if (d > 0 && d < 20) halt(); else moveForward();", False),
    (SONAR.replace("return t", "if (t == 0) return 400; return t"), "if (distance() < 20) halt(); else moveForward();", False),
    (SONAR.replace(", 30000", ""), "if (distance() < 20) halt(); else moveForward();", True),
    ("#include <NewPing.h>\nNewPing eye(10, 11, 200);\nint look() { return eye.ping_cm(); }\n", "if (look() < 30) halt(); else moveForward();", True),
])  # fmt: skip
def test_no_echo_is_not_a_wall(tmp_path, measure, test, found):
    _, project = machine(tmp_path, BRIDGE + SETUP + measure + f"void loop() {{ {test} }}")
    assert ("echo-zero" in rules(project)) is found


def test_explicit_nonzero_guard(tmp_path):
    for i, test in enumerate(("d && d < 20", "d < 20 && d")):
        _, project = machine(tmp_path / str(i), BRIDGE + SETUP + SONAR + f"void loop() {{ long d = distance(); if ({test}) halt(); else moveForward(); }}")
        assert "echo-zero" not in rules(project)


BOARD = "#include <AFMotor.h>\nAF_DCMotor leftMotor(1);\nAF_DCMotor rightMotor(2);\nvoid forward() { leftMotor.run(FORWARD); rightMotor.run(FORWARD); }\nvoid turnLeft() { leftMotor.setSpeed(%s); rightMotor.setSpeed(180); leftMotor.run(FORWARD); rightMotor.run(FORWARD); }\nvoid setup() {}\nvoid loop() { forward(); turnLeft(); }"


def test_a_turn_by_different_speeds_on_a_motor_board(tmp_path):
    m, project = machine(tmp_path / "a", BOARD % 60)
    assert "turn-other-way" not in rules(project) and m.moves["turnLeft"]["text"] == "drives forward, the left wheel slower"
    assert "turn-other-way" in rules(machine(tmp_path / "b", BOARD % 180)[1])
    assert "turn-other-way" not in rules(machine(tmp_path / "c", (BOARD % 180).replace("rightMotor.setSpeed(180);", ""))[1])  # nobody knows the other speed


def test_pins_that_only_a_helper_sees(tmp_path):
    m, _ = machine(tmp_path, "// robot\nvoid drive(int a, int b) { digitalWrite(a, HIGH); digitalWrite(b, LOW); }\nvoid setup() {}\nvoid loop() { drive(2, 3); drive(4, 5); }")
    assert [p["pins"] for p in m.view()["parts"]] == [{"a": 2, "b": 3}, {"a": 4, "b": 5}]


def test_long_lines_do_not_stop_the_server(tmp_path):
    import time

    start = time.monotonic()
    machine(tmp_path / "a", BRIDGE + SETUP + "".join(f"int {'a' * 180}{i} = 3;\n" for i in range(700)) + "void loop() { moveForward(); }")[0].view()
    _, project = machine(tmp_path / "b", BRIDGE + SETUP + SONAR + "void loop() { long d = distance(); long e = " + "d+\n" * 15000 + "1; if (e > 5) moveForward(); }")
    rules(project)
    assert time.monotonic() - start < 12


def test_the_page_gets_all_of_it(tmp_path):
    _, project = machine(tmp_path, BRIDGE + SETUP + SONAR + "void loop() { if (distance() > 20) moveForward(); else turnLeft(); }", "# Robot\nBuilt with an Arduino Uno and an L298N.")
    program = hardware.look(project)[0]["programs"][0]
    assert program["says"] == "Arduino Uno" and program["main"] == "robot.ino" and program["machine"]["form"] == "rover" and program["story"]


def test_short_echo_window_even_with_a_zero_check(tmp_path):
    for timeout, found in [(600, True), (30000, False)]:
        _, project = machine(tmp_path / str(timeout), BRIDGE + SETUP + SONAR.replace("30000", str(timeout)) +
                             "void loop() { long d = distance(); if (!d || d < 30) halt(); else moveForward(); }")
        assert ("echo-timeout" in rules(project)) is found
        assert "echo-zero" not in rules(project)


def test_return_on_no_echo(tmp_path):
    _, project = machine(tmp_path, BRIDGE + SETUP + SONAR + "void loop() { long d = distance(); if (!d) return; if (d < 30) halt(); else moveForward(); }")
    assert "echo-zero" not in rules(project)


@pytest.mark.parametrize("body, warn", [
    ("if(d<30) halt(); else moveForward();", True),
    ("if(d>0 && d<30) halt(); else moveForward();", False),
    ("if(d<30 && d>3) halt(); else moveForward();", False),
    ("if(d>=5 && d<30) halt(); else moveForward();", False),
    ("if(d<30 && 3<d) halt(); else moveForward();", False),
    ("if(d<30 || d>3) halt(); else moveForward();", True),
    ("if(d>=0 && d<30) halt(); else moveForward();", True),
    ("if(d==0 || d<30) halt(); else moveForward();", False),
    ("if(d==0) d=400; if(d<30) halt(); else moveForward();", False),
    ("if(d==0) return; if(d<30) halt(); else moveForward();", False),
    ("if(d==0) d=distance(); if(d==0){ halt(); return; } if(d<30) halt(); else moveForward();", False),
    ("if(!d) d=distance(); if(d<30) halt();", False),
    ("d=constrain(d,1,400); if(d<30) halt();", False),
    ("if(d>30) halt(); else moveForward();", True),
    ("if(d>30) moveForward(); else halt();", False),
    ("if(d>30) halt(); else { digitalWrite(IN1,HIGH); }", True),
    ("if(d==0) return; d=distance(); if(d<30) halt();", True),
])
def test_echo_comparisons(tmp_path, body, warn):
    _, project = machine(tmp_path, BRIDGE + SETUP + SONAR + f"void loop() {{ long d=distance(); {body} }}")
    assert ("echo-zero" in rules(project)) is warn


@pytest.mark.parametrize("reading, local, warn", [
    ("readPing()", "", False),
    ("sonar.ping_cm()", "", True),
    ("readPing()", "int distance = sonar.ping_cm();", False),
    ("sonar.ping_cm()", "int distance = readPing();", True),
])
def test_distance_from_previous_loop(tmp_path, reading, local, warn):
    code = BRIDGE + """
#include <NewPing.h>
NewPing sonar(10, 11, 200);
int distance = 100;
int readPing() { delay(70); int cm = sonar.ping_cm(); if (cm == 0) { cm = 250; } return cm; }
""" + SETUP.replace("}", "distance = readPing(); }") + f"""
void other() {{ {local} }}
void loop() {{ if (distance <= 20) halt(); else moveForward(); distance = {reading}; }}
"""
    _, project = machine(tmp_path, code)
    assert ("echo-zero" in rules(project)) is warn


@pytest.mark.parametrize("guard, warn", [
    ("look(a,b) > 3", False),
    ("look(a, b) >= 1", False),
    ("3 < look(a, b)", False),
    ("look(b, a) > 3", True),
    ("look(a, b) >= 0", True),
])
def test_echo_range_by_call(tmp_path, guard, warn):
    code = BRIDGE + SETUP + SONAR.replace("distance()", "look(int a, int b)")
    _, project = machine(tmp_path, code + f"void loop() {{ int a=10, b=11; if (look(a, b) < 15 && {guard}) halt(); else moveForward(); }}")
    assert ("echo-zero" in rules(project)) is warn


def test_repeated_distance_checks(tmp_path):
    code = BRIDGE + SETUP + SONAR + "void loop(){ long d=distance();\n"
    line = code.count("\n") + 1
    _, project = machine(tmp_path, code + "if(d<30) halt(); else moveForward();\nif(d<10) halt();\nif(d<5) halt(); }")
    marks = [f for f in hardware.look(project)[1] if f["rule"] == "echo-zero"]
    assert [(f["line"], f["also"]) for f in marks] == [(line, [f"robot.ino:{line+1}", f"robot.ino:{line+2}"])]


def test_echo_with_divider_and_zero_check(tmp_path):
    code = "// echo goes through a voltage divider\n#include <WiFi.h>\n// L298N\n" + BRIDGE + SETUP + SONAR
    _, project = machine(tmp_path, code + "void loop(){ long d=distance(); if(d==0||d<30) halt(); else moveForward(); }")
    assert not {"echo-zero", "echo-voltage"}.intersection(rules(project))


@pytest.mark.parametrize("pin, warn", [
    ("motor", True), ("MOTOR_PWM", True), ("motorEnable", False), ("MOTOR_EN", False),
    ("leftMotorDirection", False), ("motorDir", False), ("motorIN1", False), ("motor_IN2", False),
    ("motorServo", False), ("motorESC", False), ("motorBridgePWM", False),
])
def test_motor_driver_pin_names(tmp_path, pin, warn):
    _, project = machine(tmp_path, f"const int {pin}=5; void setup(){{ pinMode({pin},OUTPUT); }}\nvoid loop(){{ analogWrite({pin},100); delay(1000); }}")
    assert ("motor-driver" in rules(project)) is warn


@pytest.mark.parametrize("enable", ["Enable", "PWM"])
def test_bridge_outputs(tmp_path, enable):
    code = """const int leftMotor1=2, leftMotor2=3, leftMotorEnable=5;
const int rightMotor1=7, rightMotor2=8, rightMotorEnable=6;
void setup(){}
void loop(){
    digitalWrite(leftMotor1,HIGH); digitalWrite(leftMotor2,LOW);
    digitalWrite(rightMotor1,HIGH); digitalWrite(rightMotor2,LOW);
    analogWrite(leftMotorEnable,180); analogWrite(rightMotorEnable,180);
}"""
    _, project = machine(tmp_path, code.replace("Enable", enable))
    assert "motor-driver" not in rules(project)


@pytest.mark.parametrize("kind", ["Servo", "ESC"])
def test_servo_motor_output(tmp_path, kind):
    _, project = machine(tmp_path, "#include <Servo.h>\n" + kind + " esc; const int motor=5;\nvoid setup(){ esc.attach(motor); }\nvoid loop(){ digitalWrite(motor,LOW); }")
    assert "motor-driver" not in rules(project)


def test_bridge_with_variable_levels(tmp_path):
    code = """const int leftMotor1=2, leftMotor2=3, leftMotorPWM=5, rightMotor=6;
void setup(){}
void drive(bool a, bool b, int speed){
    digitalWrite(leftMotor1,a); digitalWrite(leftMotor2,b); analogWrite(leftMotorPWM,speed);
    analogWrite(rightMotor,100);
}
void loop(){ drive(true,false,100); }"""
    _, project = machine(tmp_path, code)
    assert [f["line"] for f in hardware.look(project)[1] if f["rule"] == "motor-driver"] == [5]
