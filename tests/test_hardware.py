"""Understanding hardware code: every check finds its fault, and stays silent about the same code written well."""

import base64
import json
import struct

import pytest

from app import hardware
from app.hardware.rules import RULES
from app.hardware.xmltree import BadXml, parse
from app.insight.manager import _walk, guess, snippet_file
from app.insight.project import Project
from tests.test_insight import analyse

ESP = "[env:a]\nplatform = espressif32\nboard = esp32dev\nframework = arduino\nmonitor_speed = 115200\n"
UNO = "[env:a]\nplatform = atmelavr\nboard = uno\nframework = arduino\nmonitor_speed = 9600\n"


def build(folder, files):
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(text if isinstance(text, bytes) else text.encode())
    return Project(folder, _walk(folder))


def sketch(setup="", loop="", top="", board=ESP):
    text = f"#include <Arduino.h>\n{top}\nvoid setup() {{\n{setup}\n}}\nvoid loop() {{\n{loop}\n}}\n"
    return {"src/main.cpp": text, **({"platformio.ini": board} if board else {})}


def stl(size):
    """A single triangle that is `size` long."""
    return b"\0" * 80 + struct.pack("<I", 1) + struct.pack("<12fH", 0, 0, 1, 0, 0, 0, size, 0, 0, 0, size, 0, 0)


LINK = '<link name="{0}"><inertial><mass value="1"/><inertia ixx="0.01" iyy="0.01" izz="0.01" ixy="0" ixz="0" iyz="0"/></inertial><collision><geometry><box size="0.3 0.3 0.3"/></geometry></collision></link>'
JOINT = '<joint name="{0}" type="{1}"><parent link="{2}"/><child link="{3}"/><axis xyz="{4}"/>{5}</joint>'
LIMIT = '<limit lower="-1" upper="1" effort="5" velocity="1"/>'


def joint(name="j", kind="revolute", parent="a", child="b", axis="0 0 1", rest=LIMIT):
    return JOINT.format(name, kind, parent, child, axis, rest)


def urdf(*parts, links="ab", more=None):
    return {"r.urdf": '<?xml version="1.0"?>\n<robot name="r">\n' + "\n".join([*(LINK.format(x) for x in links), *parts]) + "\n</robot>\n", **(more or {})}


def body(mass="1", inertia='ixx="0.01" iyy="0.01" izz="0.01"', shape='<collision><geometry><box size="0.3 0.3 0.3"/></geometry></collision>'):
    return urdf(f'<link name="b"><inertial><mass value="{mass}"/><inertia {inertia} ixy="0" ixz="0" iyz="0"/></inertial>{shape}</link>', joint(), links="a")


def mesh(size, scale="", name="part.stl"):
    return urdf(f'<link name="b"><visual><geometry><mesh filename="package://kit/{name}"{scale}/></geometry></visual><collision><geometry><box size="1 1 1"/></geometry></collision><inertial><mass value="1"/><inertia ixx="0.1" iyy="0.1" izz="0.1" ixy="0" ixz="0" iyz="0"/></inertial></link>', joint(), links="a",
                more={"package.xml": "<package><name>kit</name></package>", "part.stl": stl(size)})  # fmt: skip


def node(sends="String, 'words', 10", hears="String, 'words', self.on, 10", inside="pass", main="", needs="<depend>rclpy</depend><depend>std_msgs</depend><depend>geometry_msgs</depend>"):
    code = f"""import time
import rclpy
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from std_msgs.msg import Int32, String
from geometry_msgs.msg import Twist


class Talker(Node):
    def __init__(self):
        super().__init__('talker')
        self.out = self.create_publisher({sends})


class Listener(Node):
    def __init__(self):
        super().__init__('listener')
        self.create_subscription({hears})

    def on(self, message):
        {inside}
{main}
"""
    return {"kit/kit/talk.py": code, "kit/package.xml": f"<package><name>kit</name>{needs}</package>"}


COUNTER = "void IRAM_ATTR tick() {{ {0} }}\n"
ATTACH = "Serial.begin(115200); pinMode(4, INPUT); attachInterrupt(digitalPinToInterrupt(4), tick, RISING);"
MOTOR = "const int MOTOR_PWM = 25;\n"

# rule -> (files in which it must be found, files in which it must not)
TURN = "// a robot with two wheels\nvoid go() {{ digitalWrite(leftA, HIGH); digitalWrite(leftB, LOW); digitalWrite(rightA, HIGH); digitalWrite(rightB, LOW); }}\nvoid {0}() {{ digitalWrite(leftA, HIGH); digitalWrite(leftB, LOW); digitalWrite(rightA, LOW); digitalWrite(rightB, HIGH); }}"
WHEELS = "#define leftA 4\n#define leftB 5\n#define rightA 7\n#define rightB 8\n"
ECHO = "long far() { digitalWrite(12, HIGH); delayMicroseconds(10); digitalWrite(12, LOW); return pulseIn(13, HIGH, 30000) / 58; }\n"

CASES = {
    "pin-conflict": [
        (sketch("pinMode(LAMP, OUTPUT); pinMode(BUTTON, INPUT);", "digitalWrite(LAMP, digitalRead(BUTTON));", "#define LAMP 18\n#define BUTTON 18"), sketch("pinMode(LAMP, OUTPUT); pinMode(BUTTON, INPUT);", "digitalWrite(LAMP, digitalRead(BUTTON));", "#define LAMP 18\n#define BUTTON 19")),
        (sketch("Wire.begin(); pinMode(21, OUTPUT);", "digitalWrite(21, HIGH);", "#include <Wire.h>"), sketch("Wire.begin(25, 26); pinMode(21, OUTPUT);", "digitalWrite(21, HIGH);", "#include <Wire.h>")),
        (sketch("horn.attach(HORN); pinMode(LAMP, OUTPUT);", "", "#include <Servo.h>\nServo horn;\nconst int HORN = 9;\nconst int LAMP = 9;", UNO), sketch("pinMode(LED, OUTPUT); pinMode(STATUS_LED, OUTPUT);", "", "const int LED = 9;\nconst int STATUS_LED = LED;", UNO)),
        # Two boards: only one of the two numbers is ever compiled.
        (sketch("pinMode(LAMP, OUTPUT); pinMode(BUTTON, INPUT);", "", "const int LAMP = 4;\nconst int BUTTON = 4;"), sketch("pinMode(LAMP, OUTPUT); pinMode(BUTTON, INPUT);", "", "#ifdef BIG\n#define LAMP 4\n#define BUTTON 5\n#else\n#define LAMP 5\n#define BUTTON 4\n#endif")),
        # On an Uno, `analogRead(3)` means the input A3. And two sketches in one folder are two programs.
        (sketch("pinMode(LAMP, OUTPUT); pinMode(BUTTON, INPUT);", "", "const int LAMP = 4;\nconst int BUTTON = 4;", UNO), sketch("pinMode(LAMP, OUTPUT);", "analogRead(KNOB);", "const int LAMP = 3;\nconst int KNOB = 3;", UNO)),
        (sketch("pinMode(LAMP, OUTPUT); pinMode(BUTTON, INPUT);", "", "const int LAMP = 4;\nconst int BUTTON = 4;"), {"v1.ino": "#define LAMP 4\nvoid setup() { pinMode(LAMP, OUTPUT); }\nvoid loop() {}\n", "v2.ino": "#define BUTTON 4\nvoid setup() { pinMode(BUTTON, INPUT); }\nvoid loop() {}\n"}),
    ],
    "pin-no-mode": [
        (sketch("pinMode(4, OUTPUT);", "digitalWrite(RELAY, HIGH); digitalWrite(4, LOW);", "const int RELAY = 16;"), sketch("pinMode(4, OUTPUT); pinMode(RELAY, OUTPUT);", "digitalWrite(RELAY, HIGH); digitalWrite(4, LOW);", "const int RELAY = 16;")),
        (sketch("", "digitalWrite(16, HIGH);"), sketch("for (int i = 0; i < 2; i++) pinMode(pins[i], OUTPUT);", "digitalWrite(16, HIGH);", "const int pins[] = {16, 17};")),
    ],
    "pin-input-only": [
        (sketch("pinMode(LAMP, OUTPUT);", "digitalWrite(LAMP, HIGH);", "const int LAMP = 34;"), sketch("pinMode(LAMP, INPUT);", "analogRead(LAMP);", "const int LAMP = 34;")),
        (sketch("pinMode(35, INPUT_PULLUP);"), sketch("pinMode(35, INPUT_PULLUP);", board=ESP.replace("esp32dev", "esp32-s3-devkitc-1"))),
        ({"main.py": "import esp32\nfrom machine import Pin\nlamp = Pin(35, Pin.OUT)\n"}, {"main.py": "import rp2\nfrom machine import Pin\nlamp = Pin(35, Pin.OUT)\n"}),
        ({"CMakeLists.txt": "include($ENV{IDF_PATH}/tools/cmake/project.cmake)\n", "sdkconfig": 'CONFIG_IDF_TARGET="esp32"\n', "main/a.c": "void app_main(void) {\n  gpio_set_direction(GPIO_NUM_34, GPIO_MODE_OUTPUT);\n}\n"},
         {"CMakeLists.txt": "include($ENV{IDF_PATH}/tools/cmake/project.cmake)\n", "sdkconfig": 'CONFIG_IDF_TARGET="esp32"\n', "main/a.c": "void app_main(void) {\n  gpio_set_direction(GPIO_NUM_33, GPIO_MODE_OUTPUT);\n}\n"}),
    ],
    "pin-flash": [(sketch("pinMode(7, OUTPUT);"), sketch("pinMode(7, OUTPUT);", board=UNO))],
    "pin-strapping": [(sketch("pinMode(RELAY, OUTPUT);", top="#define RELAY 12"), sketch("pinMode(LED, OUTPUT);", top="#define LED 2"))],
    "pwm-no-pin": [(sketch("", "analogWrite(FAN, 90);", "#define FAN 4", UNO), sketch("", "analogWrite(FAN, 90); analogWrite(4, 255);", "#define FAN 5", UNO))],
    "adc2-wifi": [(sketch('WiFi.begin("a", "b");', "analogRead(27);", "#include <WiFi.h>"), sketch('WiFi.begin("a", "b");', "analogRead(33);", "#include <WiFi.h>")), (sketch('WiFi.begin("a", "b");', "analogRead(27);", "#include <WiFi.h>"), sketch("", "analogRead(27);"))],
    "isr-not-volatile": [(sketch(ATTACH, "Serial.println(count);", "int count = 0;\n" + COUNTER.format("count++;")), sketch(ATTACH, "Serial.println(count);", "volatile int count = 0;\n" + COUNTER.format("count++;")))],
    "isr-torn-read": [
        (sketch("attachInterrupt(digitalPinToInterrupt(2), tick, RISING);", "long now = count;", "volatile long count = 0;\nvoid tick() { count++; }", UNO), sketch("attachInterrupt(digitalPinToInterrupt(2), tick, RISING);", "noInterrupts(); long now = count; interrupts();", "volatile long count = 0;\nvoid tick() { count++; }", UNO)),
        (sketch("", "int now = count;", "volatile int count = 0;\nISR(TIMER1_OVF_vect) { count++; }", UNO), sketch("", "byte now = count;", "volatile byte count = 0;\nISR(TIMER1_OVF_vect) { count++; }", UNO)),
    ],
    "isr-slow": [
        (sketch(ATTACH, "", COUNTER.format("delay(10);")), sketch(ATTACH, "delay(10);", "volatile bool seen;\n" + COUNTER.format("seen = true;"))),
        (sketch(ATTACH, "", "void tell() { Serial.println(1); }\n" + COUNTER.format("tell();")), sketch(ATTACH, "tell();", "volatile bool seen;\nvoid tell() { Serial.println(1); }\n" + COUNTER.format("seen = true;"))),
    ],
    "long-delay": [(sketch("pinMode(4, INPUT);", "if (digitalRead(4)) { }\ndelay(2000);"), sketch("pinMode(4, INPUT);", "if (digitalRead(4)) { delay(2000); }\ndelay(10);"))],
    "millis-int": [(sketch("", "int start = millis();", board=UNO), sketch("", "unsigned long start = millis();", board=UNO)), (sketch("", "int start = millis();", board=UNO), sketch("", "int start = millis();"))],
    "millis-compare": [(sketch("", "if (millis() > last + 500) { last = millis(); }", "unsigned long last;"), sketch("", "if (millis() - last > 500) { last = millis(); }", "unsigned long last;"))],
    "pulse-no-timeout": [(sketch("", "long t = pulseIn(17, HIGH);"), sketch("", "long t = pulseIn(17, HIGH, 30000);"))],
    "endless-wait": [
        (sketch("while (WiFi.status() != WL_CONNECTED) { delay(500); }", top="#include <WiFi.h>"), sketch("while (WiFi.status() != WL_CONNECTED && millis() < 9000) { delay(500); }", top="#include <WiFi.h>")),
        (sketch("while (!sensor.available());"), sketch("Serial.begin(115200); while (!Serial);", "while (Serial.available()) { Serial.read(); }")),
        ({"main.py": "import network\nwlan = network.WLAN()\nfrom machine import Pin\nwhile not wlan.isconnected():\n    pass\n"}, {"main.py": "import network\nwlan = network.WLAN()\nfrom machine import Pin\nwhile not wlan.isconnected():\n    if late():\n        break\n"}),
    ],
    "integer-division": [(sketch("", "float half = 1 / 2;"), sketch("", "float half = 1.0 / 2; int third = 100 * 1 / 3;")), (sketch("", "float volts = analogRead(33) / 1023 * 5.0;"), sketch("", 'float volts = analogRead(33) / 1023.0 * 5.0; // was 1/2\n#define NOTE "1/2" // 1/4'))],
    "int-overflow": [(sketch("", "delay(60 * 1000);", board=UNO), sketch("", "delay(60UL * 1000); delay(60 * 1000UL); delay(10 * 1000);", board=UNO)), (sketch("", "delay(60 * 1000);", board=UNO), sketch("", "delay(60 * 1000);"))],
    "serial-no-begin": [(sketch("", 'Serial.println("hi");'), sketch("Serial.begin(115200);", 'Serial.println("hi");'))],
    "serial-baud": [(sketch("Serial.begin(9600);"), sketch("Serial.begin(115200);")), (sketch("Serial.begin(9600);"), sketch("Serial.begin(9600);", board=ESP.replace("esp32dev", "esp32-s3-devkitc-1")))],
    "wifi-password": [(sketch(top='const char* password = "Kr8zuTal-Gq";'), sketch(top='const char* password = "your-password";\nconst char* password_label = "Type it";'))],
    "motor-no-stop": [(sketch("pinMode(MOTOR_PWM, OUTPUT);", "if (Serial.available()) { analogWrite(MOTOR_PWM, constrain(Serial.parseInt(), 0, 200)); }", MOTOR), sketch("pinMode(MOTOR_PWM, OUTPUT);", "if (Serial.available()) { last = millis(); analogWrite(MOTOR_PWM, 100); }\nif (millis() - last > 500) analogWrite(MOTOR_PWM, 0);", MOTOR + "unsigned long last;"))],
    "motor-no-limit": [
        (sketch("arm.attach(25);", "int angle = Serial.parseInt(); arm.write(angle);", "#include <ESP32Servo.h>\nServo arm;"), sketch("arm.attach(25);", "int angle = Serial.parseInt(); arm.write(constrain(angle, 10, 170));", "#include <ESP32Servo.h>\nServo arm;")),
        (sketch("arm.attach(25);", "String said = Serial.readString(); int angle = said.toInt(); arm.write(angle);", "#include <ESP32Servo.h>\nServo arm;"), sketch("arm.attach(25);", 'String said = Serial.readString(); if (said != "10") return; int angle = said.toInt(); arm.write(angle);', "#include <ESP32Servo.h>\nServo arm;")),
    ],
    "robot-unreadable": [({"r.urdf": '<robot name="r"><link name="a"></robot>'}, urdf(joint()))],
    "robot-roots": [(urdf(joint(), links="abc"), urdf(joint(), joint("k", "fixed", "b", "c"), links="abc"))],
    "robot-cycle": [(urdf(joint("j", "fixed", "a", "b"), joint("k", "fixed", "b", "a")), urdf(joint("j", "fixed", "a", "b")))],
    "robot-two-parents": [(urdf(joint(), joint("k", "fixed", "c", "b"), joint("m", "fixed", "a", "c"), links="abc"), urdf(joint(), joint("m", "fixed", "a", "c"), links="abc"))],
    "link-unknown": [(urdf(joint(child="hand")), urdf(joint()))],
    "duplicate-name": [(urdf(joint(), links="abb"), urdf(joint())), (urdf(joint(), joint("j", "fixed", "a", "c"), links="abc"), {"r.xacro": urdf(joint(), links="abb")["r.urdf"].replace("<robot", '<robot xmlns:xacro="http://x"').replace("</robot>", '<xacro:include filename="x"/></robot>')})],
    "joint-no-limit": [(urdf(joint(rest="")), urdf(joint(kind="continuous", rest=""))), (urdf(joint(rest='<limit lower="-1" upper="1"/>')), urdf(joint()))],
    "joint-limit-order": [
        (urdf(joint(rest='<limit lower="1" upper="-1" effort="1" velocity="1"/>')), urdf(joint())),
        ({"r.xacro": '<robot name="r" xmlns:xacro="http://x"><xacro:property name="top" value="1.5"/><link name="a"/><link name="${p}b"/><joint name="j" type="revolute"><parent link="a"/><child link="${p}b"/><limit lower="${top}" upper="${-top / 2}" effort="1" velocity="1"/></joint></robot>'},
         {"r.xacro": '<robot name="r" xmlns:xacro="http://x"><link name="a"/><link name="${p}b"/><joint name="j" type="revolute"><parent link="a"/><child link="${p}b"/><limit lower="${low}" upper="${-pi}" effort="1" velocity="1"/></joint></robot>'}),
        ({"r.xml": '<mujoco><worldbody><body name="a"><joint name="j" range="90 -90"/><geom size="1"/></body></worldbody></mujoco>'}, {"r.xml": '<mujoco><worldbody><body name="a"><joint name="j" range="-90 90"/><geom size="1"/></body></worldbody></mujoco>'}),
    ],
    "joint-axis-zero": [(urdf(joint(axis="0 0 0")), urdf(joint(axis="0 0 0", kind="fixed")))],
    "mimic-unknown": [(urdf(joint(rest=LIMIT + '<mimic joint="other"/>')), urdf(joint(rest=LIMIT + '<mimic joint="k"/>'), joint("k", child="c"), links="abc"))],
    "control-unknown-joint": [
        (urdf(joint(), '<ros2_control name="c" type="system"><joint name="elbow"><command_interface name="position"/></joint></ros2_control>'), urdf(joint(), '<ros2_control name="c" type="system"><joint name="j"><command_interface name="position"/></joint></ros2_control>')),
        ({"r.xml": '<mujoco><worldbody><body name="a"><joint name="j"/><geom size="1"/></body></worldbody><actuator><motor joint="k"/></actuator></mujoco>'}, {"r.xml": '<mujoco><worldbody><body name="a"><joint name="j"/><geom size="1"/></body></worldbody><actuator><motor joint="j"/></actuator></mujoco>'}),
    ],
    "inertial-incomplete": [(urdf(f'<link name="b"><inertial>{fields}</inertial></link>', joint(), links="a"), urdf(joint()))
                            for fields in ("", '<mass value="1"/>', '<inertia ixx="1" iyy="1" izz="1"/>')],
    "joint-incomplete": [(urdf(joint().replace(end, "")), urdf(joint())) for end in ('<parent link="a"/>', '<child link="b"/>')],
    "inertia-missing": [(urdf('<link name="b"/>', joint(), links="a"), urdf('<link name="b"/>', joint(kind="fixed"), links="a"))],
    "mass-not-positive": [(body(mass="-1"), body())],
    "inertia-invalid": [(body(inertia='ixx="0.01" iyy="0.01" izz="0.05"'), body(inertia='ixx="0.01" iyy="0.01" izz="0.02"')), (body(inertia='ixx="-0.01" iyy="0.01" izz="0.01"'), body())],
    "inertia-scale": [(body(inertia='ixx="900" iyy="900" izz="900"'), body()), (body(inertia='ixx="1e-9" iyy="1e-9" izz="1e-9"'), body(shape=""))],
    "mesh-missing": [(mesh(0.1, name="Part.stl"), mesh(0.1)), (mesh(0.1, name="gone.stl"), urdf(LINK.format("b").replace("<collision>", '<visual><geometry><mesh filename="package://elsewhere/a.stl"/></geometry></visual><collision>'), joint(), links="a"))],
    "mesh-millimetres": [(mesh(120.0), mesh(120.0, ' scale="0.001 0.001 0.001"'))],
    "collision-missing": [(urdf('<link name="b"><visual><geometry><sphere radius="0.1"/></geometry></visual><inertial><mass value="1"/></inertial></link>', joint(), links="a"), urdf(joint()))],
    "topic-type": [(node(hears="Int32, 'words', self.on, 10"), node())],
    "topic-qos": [(node(sends="String, 'words', qos_profile_sensor_data"), node(sends="String, 'words', qos_profile_sensor_data", hears="String, 'words', self.on, qos_profile_sensor_data")), (node(sends="String, 'words', qos_profile_sensor_data"), node(sends="String, 'words', pick_one()"))],
    "topic-typo": [(node(sends="String, 'cmd_vle', 10", hears="String, 'cmd_vel', self.on, 10"), node(sends="String, 'camera1', 10", hears="String, 'camera2', self.on, 10"))],
    "topic-unheard": [(node(hears="String, 'laser', self.on, 10"), node())],
    "callback-sleep": [(node(inside="time.sleep(2)"), node(main="time.sleep(2)"))],
    "velocity-no-stop": [(node(sends="Twist, 'cmd_vel', 10"), node(sends="Twist, 'cmd_vel', 10", main="def end(node):\n    node.stop()"))],
    "turn-other-way": [(sketch(top=WHEELS + TURN.format("turnLeft"), loop="go(); turnLeft();", board=UNO), sketch(top=WHEELS + TURN.format("turnRight"), loop="go(); turnRight();", board=UNO))],
    "echo-voltage": [(sketch(top="// 5 V HC-SR04\n" + ECHO), sketch(top="// HC-SR04 echo through a voltage divider\n" + ECHO)),
                     (sketch(top=ECHO), sketch(top=ECHO, board=UNO))],
    "motor-driver": [(sketch("", "analogWrite(MOTOR_PWM, 150);", MOTOR), sketch("", "analogWrite(MOTOR_PWM, 150);", MOTOR + "// L298N driver"))],
    "i2c-address": [(sketch("left.begin(0x29); right.begin(0x29);", top="#include <Wire.h>\nSensor left, right;"),
                     sketch(good, top="#include <Wire.h>\nSensor left, right;")) for good in (
                         "left.begin(0x29); left.begin(0x29);", "left.begin(0x29); right.begin(0x29, &Wire1);",
                         "tcaSelect(1); left.begin(0x29); tcaSelect(2); right.begin(0x29);",
                         "Wire.beginTransmission(0x29); Wire.requestFrom(0x29, 2);")],
    "echo-timeout": [(sketch(top=ECHO.replace("30000", "600"), loop="if (far() < 30) return;"), sketch(top=ECHO, loop="if (far() < 30) return;"))],
    "echo-zero": [(sketch(top=WHEELS + TURN.format("turnRight") + ECHO, loop="if (far() < 20) turnRight(); else go();", board=UNO), sketch(top=WHEELS + TURN.format("turnRight") + ECHO, loop="long d = far(); if (d == 0) { digitalWrite(leftA, LOW); digitalWrite(leftB, LOW); digitalWrite(rightA, LOW); digitalWrite(rightB, LOW); return; } if (d > 20) go(); else turnRight();", board=UNO))],
    "package-undeclared": [(node(needs="<depend>rclpy</depend><depend>std_msgs</depend>"), node())],
}  # fmt: skip


def test_every_check_has_a_case():
    assert set(CASES) == set(RULES)


@pytest.mark.parametrize("rule, bad, good", [(rule, bad, good) for rule, pairs in CASES.items() for bad, good in pairs], ids=[f"{rule}-{i}" for rule, pairs in CASES.items() for i, _ in enumerate(pairs)])
def test_a_check_finds_its_fault_and_nothing_else(tmp_path, rule, bad, good):
    found = {f["rule"]: f for f in hardware.look(build(tmp_path / "bad", bad))[1]}
    assert rule in found
    assert found[rule]["level"] in ("proven", "likely", "opinion") and found[rule]["why"] and found[rule]["instead"] and found[rule]["note"]
    if rule in ("echo-voltage", "motor-driver", "i2c-address"):
        assert found[rule]["level"] == "opinion"
    assert rule not in {f["rule"] for f in hardware.look(build(tmp_path / "good", good))[1]}


# Findings in data/robot_project, including wiring advice.
PLANTED = {
    ("echo-voltage", "firmware/src/main.cpp", 36),  # check the sensor voltage on the ESP32
    ("adc2-wifi", "firmware/src/main.cpp", 40),  # the battery is measured on pin 27, which WiFi takes
    ("pin-input-only", "firmware/src/main.cpp", 50),  # the stop button relies on a pull-up that pin 35 does not have
    ("isr-not-volatile", "firmware/src/main.cpp", 14),  # the left wheel counter, while the right one is correct
    ("motor-no-stop", "firmware/src/main.cpp", 44),  # nothing stops the rover when the commands end
    ("serial-baud", "firmware/platformio.ini", 5),  # 9600 here, 115200 in the program
    ("joint-no-limit", "robot/rover.urdf", 87),  # the camera has a range, but no force and speed
    ("inertia-scale", "robot/rover.urdf", 75),  # the inertia of the camera is in g·mm²
    ("topic-qos", "ros/rover_bridge/rover_bridge/guard.py", 15),  # wants every message of a sender that guarantees none
}


def test_the_sample_robot_end_to_end(client):
    path, data = analyse(client, {"type": "robot_example"})
    device = data["hardware"]
    ours = [f for f in data["findings"] if f["id"] in device["findings"]]
    assert {(f["rule"], f["file"], f["line"]) for f in ours} == PLANTED and data["kind"] == "firmware for a small board"
    assert not [f for f in data["findings"] if f["severity"] != "low" and f["id"] not in device["findings"]]
    assert device["kinds"] == ["firmware", "robot", "ros"] and device["boards"][0]["chip"] == "esp32"
    pins = {p["pin"]: p for p in device["pins"]}
    assert pins[35]["name"] == "STOP_BUTTON" and pins[35]["special"] == "can only listen" and pins[18]["direction"] == "output"
    robot = device["robots"][0]
    assert (robot["name"], robot["mass"], robot["moving"], robot["roots"]) == ("rover", 1.5, 3, ["base_link"])
    speed = next(t for t in device["ros"]["topics"] if t["name"] == "/cmd_vel")
    assert {(e["role"], e["node"]) for e in speed["ends"]} == {("sends", "guard"), ("listens", "bridge")} and speed["types"] == ["geometry_msgs/Twist"]
    assert {"pwm", "interrupt", "urdf", "topics"} <= {c["id"] for c in data["concepts"]}
    assert {"rclpy", "WiFi"} <= {p["name"] for p in data["map"]["packages"] if p["what"]}

    model = client.get(f"{path}/robot", params={"file": "robot/rover.urdf"}).json()
    assert set(model) == {"file", "xml", "meshes", "missing"} and "<robot" in model["xml"]
    for other in ("README.md", "../../insights.db", "robot/none.urdf"):
        assert client.get(f"{path}/robot", params={"file": other}).status_code == 404
    client.post("/api/v1/auth/signup", json={"email": "bob@example.com", "password": "another horse"})
    assert client.get(f"{path}/robot", params={"file": "robot/rover.urdf"}).status_code == 404


def test_a_project_without_hardware_has_no_hardware_page(client):
    _, data = analyse(client, {"type": "demo"})
    assert data["hardware"] is None and not {c["group"] for c in data["concepts"]} & {"Hardware"}


def test_a_change_brings_in_only_its_own_faults(tmp_path):
    from app.insight.worker import analyse as run

    old = sketch("pinMode(35, INPUT_PULLUP);", "long t = pulseIn(17, HIGH);")
    new = sketch("// a new line\npinMode(35, INPUT_PULLUP);", "long t = pulseIn(17, HIGH);\ndigitalWrite(34, HIGH);")
    build(tmp_path / "a", old)
    build(tmp_path / "b", new)
    result, _ = run(tmp_path / "b", _walk(tmp_path / "b"), before=(tmp_path / "a", _walk(tmp_path / "a")))
    said = {(f["rule"], f["note"][:14]): f["new"] for f in result["findings"] if f["id"] in result["hardware"]["findings"]}
    assert said["pin-input-only", "This is pin 34"] is True and said["pin-input-only", "This is pin 35"] is False and not any(new for (rule, _), new in said.items() if rule == "pulse-no-timeout")
    assert "subject" not in result["findings"][0]


def test_shapes_are_found_and_sent(tmp_path):
    from app.hardware.meshes import send

    files = mesh(0.1)
    files["r.urdf"] = files["r.urdf"].replace("</robot>", '<link name="c"><visual><geometry><mesh filename="package://kit/gone.stl"/></geometry></visual></link></robot>')
    build(tmp_path, files)
    (tmp_path / "outside.stl").symlink_to("/etc/hosts")
    sent = send(tmp_path, _walk(tmp_path), "r.urdf")
    assert base64.b64decode(sent["meshes"]["part.stl"]) == stl(0.1) and sent["missing"] == ["package://kit/gone.stl"]
    assert send(tmp_path, _walk(tmp_path), "r.urdf", limit=len(sent["xml"]) + 10)["missing"] == ["package://kit/part.stl", "package://kit/gone.stl"]


def test_mujoco_files_are_put_together(tmp_path):
    project = build(tmp_path, {
        "scene.xml": '<mujoco><include file="arm.xml"/><worldbody><geom type="plane"/></worldbody></mujoco>',
        "arm.xml": '<mujoco model="arm"><compiler meshdir="shapes"/><default><default class="tight"><joint range="-90 90"/></default></default><asset><mesh file="a.stl"/></asset><worldbody><body name="base"><body name="upper" childclass="tight"><joint name="lift"/><geom mass="2"/></body></body></worldbody></mujoco>',
        "shapes/a.stl": stl(0.1),
    })  # fmt: skip
    device, found = hardware.look(project)
    robot = device["robots"][0]
    assert [r["file"] for r in device["robots"]] == ["arm.xml"] and not found and robot["meshes"][0]["status"] == "here"
    lift = next(j for j in robot["joints"] if j["name"] == "lift")
    assert (lift["parent"], lift["child"], round(lift["upper"], 3)) == ("base", "upper", 1.571)


def test_dangerous_xml_is_refused(tmp_path):
    bomb = '<?xml version="1.0"?><!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><robot name="r"><link name="&b;"/></robot>'
    with pytest.raises(BadXml):
        parse(bomb)
    with pytest.raises(BadXml):
        parse("<a>" * 1_000 + "</a>" * 1_000)
    assert hardware.look(build(tmp_path, {"r.urdf": bomb}))[0]["unreadable"][0]["file"] == "r.urdf"


def test_small_boards_with_python_and_kicad(tmp_path):
    drawing = '(kicad_sch (version 1)\n  (symbol (lib_id "Device:R") (property "Reference" "R1" (id 0)) (property "Value" "10k" (id 1)))\n  (symbol (lib_id "Device:R") (property "Reference" "R2" (id 0)) (property "Value" "10k" (id 1)))\n  (symbol (lib_id "power:GND") (property "Reference" "#PWR01" (id 0)) (property "Value" "GND" (id 1)))\n)\n'
    device, found = hardware.look(build(tmp_path, {
        "main.py": "from machine import I2C, PWM, Pin\nLAMP = 15\nlamp = PWM(Pin(LAMP))\nbutton = Pin(14, Pin.IN, Pin.PULL_UP)\ni2c = I2C(0, sda=Pin(4), scl=Pin(5))\ni2c.writeto(0x3C, b'a')\nbutton.irq(handler=lambda p: None)\n",
        "pi.py": "import RPi.GPIO as GPIO\nGPIO.setup(17, GPIO.OUT)\n", "board.kicad_sch": drawing,
    }))  # fmt: skip
    pins = {(p["program"], p["pin"]): (p["name"], p["direction"]) for p in device["pins"]}
    assert pins["main.py", 15] == ("LAMP", "output") and pins["main.py", 14] == ("button", "input with pull-up") and pins["pi.py", 17][1] == "output"
    assert device["buses"][0]["devices"][0]["address"] == "0x3C" and not found
    assert [(p["kind"], p["value"], p["names"]) for p in device["circuits"][0]["parts"]] == [("resistor", "10k", ["R1", "R2"])]


def test_arduino_files_are_read_as_cpp(tmp_path):
    from app.insight.map import language_name
    from app.insight.review import review
    from app.insight.wiring import Wiring

    project = build(tmp_path, {"blink/blink.ino": "#include <Servo.h>\nServo arm;\nvoid setup() { arm.attach(9); }\nvoid loop() {}\n"})
    assert {s.name for s in project.graph.symbols if s} == {"setup", "loop"} and language_name("a.ino") == language_name("a.pde") == "C++"
    assert "stub" not in {f["rule"] for f in review(project, Wiring(project))}  # an empty loop is not an unfinished function
    assert snippet_file("", "", "void setup() {\n}\nvoid loop() {\n}\n") == "snippet.ino" and guess('<robot name="a">\n</robot>') == "robot"
    assert [language_name(n) for n in ("a.urdf", "a.msg", "CMakeLists.txt", "sdkconfig", "platformio.ini", "a.kicad_sch")] == ["Robot model", "ROS message", "CMake", "Settings", "Settings", "KiCad"]


def test_ros_packages_are_not_missing_python_packages(tmp_path):
    from app.insight.review import review
    from app.insight.wiring import Wiring

    files = {**node(), "kit/setup.py": "from setuptools import setup\nsetup(name='kit', install_requires=['setuptools'])\n", "blink/requirements.txt": "requests\n", "blink/main.py": "from machine import Pin\nimport neopixel\nneopixel.NeoPixel(Pin(4), 1)\n"}
    project = build(tmp_path, files)
    assert "undeclared-package" not in {f["rule"] for f in review(project, Wiring(project))}


# ---- the catalogue ---------------------------------------------------------------------------------------------------------


def test_the_catalogue_is_complete_and_searched(client):
    whole = client.get("/api/v1/lab/repos").json()
    assert whole["live"] is None and len(whole["repos"]) >= 90 and len({r["name"] for r in whole["repos"]}) == len(whole["repos"])
    for repo in whole["repos"]:
        assert set(repo) == {"name", "group", "level", "new", "experienced", "licence", "stars", "pushed", "archived", "tags"}
        assert repo["group"] in whole["groups"] and repo["level"] in ("new", "experienced") and repo["new"] and repo["experienced"] and repo["stars"] > 0
    names = lambda **q: [r["name"] for r in client.get("/api/v1/lab/repos", params=q).json()["repos"]]  # noqa: E731
    assert names(q="turtelbot")[0] == "ROBOTIS-GIT/turtlebot3" and "micropython/micropython" in names(q="micropyhton")
    assert names(q="qwertyzz") == [] and len(names(group="nothing")) == len(whole["repos"])
    assert 0 < len(names(group="drones", level="new")) < len(names(group="drones"))
    client.post("/api/v1/auth/logout")
    client.cookies.clear()
    assert client.get("/api/v1/lab/repos").status_code == 401


def test_searching_github_as_well(client, monkeypatch):
    from app.api import lab
    from tests.conftest import FakeServer, reply_json

    lab._found.clear()
    answers = [(200, {"items": [{"full_name": "a/rover", "stargazers_count": 5, "description": "A rover", "license": {"spdx_id": "MIT"}, "pushed_at": "2026-01-02T00:00:00Z"}, {"full_name": "a/secret", "private": True}]}), (403, {"message": "API rate limit exceeded"})]
    server = FakeServer(lambda *_: reply_json(answers[0][1], answers[0][0]))
    try:
        store = client.app.state.accounts
        monkeypatch.setattr(store, "settings", store.settings.model_copy(update={"github_api_url": server.url}))
        ask = lambda q: client.get("/api/v1/lab/repos", params={"q": q, "live": True}).json()["live"]  # noqa: E731
        assert ask("mars rover user:ada") == {"repos": [{"name": "a/rover", "description": "A rover", "licence": "MIT", "stars": 5, "pushed": "2026-01-02"}], "note": ""}
        sent = server.requests[0][1]
        assert "user%3Aada" not in sent and "ada%40" not in sent and "topic%3A" in sent
        asked = len(server.requests)
        assert ask("Mars rover user ada")["repos"] and len(server.requests) == asked  # remembered
        answers.pop(0)
        assert ask("arm")["repos"] == [] and "minute" in ask("arm")["note"]
        assert ask("  ")["note"]
    finally:
        server.stop()


@pytest.mark.parametrize("body, warn", [
    ("Serial.println(millis());", True),
    ("if (millis() > 500) Serial.println(1);", True),
    ("delay(10); analogWrite(MOTOR_PWM, 0);", False),
    ("if (Serial.available()) analogWrite(MOTOR_PWM, 0);", True),
    ("if (millis() - last > 500) stopMotor();", False),
])
def test_motor_stop_path(tmp_path, body, warn):
    top = MOTOR + "unsigned long last; void stopMotor() { analogWrite(MOTOR_PWM, 0); }"
    files = sketch("", "if (Serial.available()) { analogWrite(MOTOR_PWM, 180); } " + body, top)
    assert ("motor-no-stop" in {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}) is warn


@pytest.mark.parametrize("setup, warn", [
    ("analogRead(27); WiFi.begin();", False),
    ("WiFi.begin(); WiFi.mode(WIFI_OFF); analogRead(27);", False),
    ("WiFi.begin(); WiFi.mode(WIFI_OFF); WiFi.begin(); analogRead(27);", True),
])
def test_adc_order(tmp_path, setup, warn):
    assert ("adc2-wifi" in {f["rule"] for f in hardware.look(build(tmp_path, sketch(setup)))[1]}) is warn


def test_feeding_watchdog_does_not_end_wait(tmp_path):
    files = sketch("wdt_enable(WDTO_2S); while (!Serial.available()) { wdt_reset(); }")
    assert "endless-wait" in {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}


def test_destroy_does_not_stop_motion(tmp_path):
    files = node(sends="Twist, 'cmd_vel', 10", main="def end(node):\n    node.destroy_node()")
    assert "velocity-no-stop" in {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}


@pytest.mark.parametrize("kind, torn", [
    ("unsigned char", False), ("uint8_t", False), ("byte", False), ("bool", False),
    ("uint16_t", True), ("uint32_t", True), ("int", True), ("long", True),
])
def test_interrupt_width(tmp_path, kind, torn):
    files = sketch(ATTACH, "long n = count;", f"volatile {kind} count; void tick() {{ count = 1; }}", UNO)
    assert ("isr-torn-read" in {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}) is torn


@pytest.mark.parametrize("body, torn", [
    ("cli(); long n = count; sei();", False),
    ("noInterrupts(); long n = count; interrupts(); Serial.println(n); delay(5);", False),
    ("portENTER_CRITICAL(&mux); long n = count; portEXIT_CRITICAL(&mux);", False),
    ("portENTER_CRITICAL(&mux); portEXIT_CRITICAL(&mux); long n = count;", True),
    ("__disable_irq(); long n = count; __enable_irq();", False),
    ("__disable_irq(); __enable_irq(); long n = count;", True),
    ("ATOMIC_BLOCK(ATOMIC_RESTORESTATE) { long n = count; }", False),
    ("noInterrupts(); digitalWrite(5, HIGH); interrupts(); long n = count;", True),
    ("cli(); long n = count; sei(); n = count;", True),
])
def test_interrupt_read_location(tmp_path, body, torn):
    files = sketch(ATTACH, body, "volatile long count; void tick() { count++; }", UNO)
    assert ("isr-torn-read" in {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}) is torn


@pytest.mark.parametrize("wait", ["delay(2)", "pulseIn(7, HIGH)", "pulseInLong(7, HIGH)"])
def test_interrupt_helpers(tmp_path, wait):
    top = f"int count; volatile long ticks; void step() {{ count++; ticks++; {wait}; again(); }} void again() {{ step(); }} void tick() {{ again(); }}"
    files = sketch(ATTACH, "long n = count + ticks;", top, UNO)
    assert {"isr-slow", "isr-not-volatile", "isr-torn-read"} <= {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}


@pytest.mark.parametrize("sent, heard, names", [
    ("words", "words", {"/left/words", "/right/words"}),
    ("/words", "/words", {"/words"}),
    ("~/words", "~/words", {"/left/talker/words", "/right/listener/words"}),
])
def test_ros_namespaces(tmp_path, sent, heard, names):
    files = node(sends=f"String, '{sent}', 10", hears=f"Int32, '{heard}', self.on, 10")
    path = "kit/kit/talk.py"
    files[path] = files[path].replace("'talker'", "'talker', namespace='/left'").replace("'listener'", "'listener', namespace='/right'")
    view, marks = hardware.look(build(tmp_path, files))
    assert {t["name"] for t in view["ros"]["topics"]} == names
    assert ("topic-type" in {m["rule"] for m in marks}) is (len(names) == 1)


@pytest.mark.parametrize("space, resolved", [("'/left'", True), ("LaunchConfiguration('ns')", False)])
def test_ros_launch_remap(tmp_path, space, resolved):
    files = node(hears="Int32, '/left/other', self.on, 10")
    files["kit/launch/run.launch.py"] = f"from launch_ros.actions import Node\nNode(package='kit', executable='talker', namespace={space}, remappings=[('words', 'other')])"
    view, marks = hardware.look(build(tmp_path, files))
    assert ("topic-type" in {m["rule"] for m in marks}) is resolved
    if not resolved:
        assert not [m for m in marks if m["rule"].startswith("topic-") and m["level"] == "proven"]


def test_ros_two_instances_and_private_remap(tmp_path):
    files = {"talk.py": "import rclpy\nn = rclpy.create_node('speaker')\nn.create_publisher(String, '~/words', 10)",
             "run.launch.xml": """<launch>
               <node pkg="kit" exec="talk" namespace="left" name="one"><remap from="~/words" to="sound"/></node>
               <node pkg="kit" exec="talk" namespace="right" name="two"/>
             </launch>"""}
    view, _ = hardware.look(build(tmp_path, files))
    assert {t["name"] for t in view["ros"]["topics"]} == {"/left/sound", "/right/two/words"}


def test_vector_write_is_not_a_main_read(tmp_path):
    files = sketch("", "int now = count;", "volatile int count;\nISR(TIMER1_OVF_vect) { count++; }", UNO)
    marks = hardware.look(build(tmp_path, files))[1]
    assert [m["line"] for m in marks if m["rule"] == "isr-torn-read"] == [8]


def test_timeout_inside_command_cannot_stop_a_silent_motor(tmp_path):
    files = sketch("", "if (Serial.available()) { analogWrite(MOTOR_PWM, 180); if (millis() - last > 500) analogWrite(MOTOR_PWM, 0); }", MOTOR + "unsigned long last;")
    assert "motor-no-stop" in {m["rule"] for m in hardware.look(build(tmp_path, files))[1]}


def test_separate_wire_instances(tmp_path):
    files = sketch("left.begin(0x29, &front); right.begin(0x29, &back);", top="#include <Wire.h>\nTwoWire front(0), back(1); Sensor left, right;")
    assert "i2c-address" not in {m["rule"] for m in hardware.look(build(tmp_path, files))[1]}


def test_timeout_with_elapsed_time_in_a_variable(tmp_path):
    files = sketch("", "unsigned long now = millis(); if (Serial.available()) { last = now; analogWrite(MOTOR_PWM, 180); } if (now - last >= 500) analogWrite(MOTOR_PWM, 0);", MOTOR + "unsigned long last;")
    assert "motor-no-stop" not in {m["rule"] for m in hardware.look(build(tmp_path, files))[1]}


def test_unresolved_ros_namespace(tmp_path):
    files = node(hears="Int32, 'words', self.on, 10")
    path = "kit/kit/talk.py"
    files[path] = files[path].replace("'talker'", "'talker', namespace=get_namespace()")
    view, marks = hardware.look(build(tmp_path, files))
    assert {t["name"] for t in view["ros"]["topics"]} == {"", "/words"}
    assert not [m for m in marks if m["rule"].startswith("topic-")]


def test_ros_launch_group(tmp_path):
    files = node()
    files["kit/launch/run.launch.py"] = """from launch_ros.actions import Node, PushRosNamespace
GroupAction([PushRosNamespace('fleet'), Node(package='kit', executable='talker', namespace='left')])
"""
    view, _ = hardware.look(build(tmp_path, files))
    assert {t["name"] for t in view["ros"]["topics"]} == {"/fleet/left/words", "/words"}


@pytest.mark.parametrize("timeout, warn", [
    ("", True),
    ("if (millis() - last > 500) digitalWrite(13, LOW);", True),
    ("if (millis() - last > 500) wheel.stop();", False),
])
def test_motor_with_constructor_pins(tmp_path, timeout, warn):
    top = """
#include <SoftwareSerial.h>
SoftwareSerial btport(5, 6);
class Motor {
    int MOTOR_IN1, MOTOR_IN2, MOTOR_REF;
public:
    Motor(int, int, int);
    void forward(int);
    void stop();
};
Motor::Motor(int in1, int in2, int ref) {
    MOTOR_IN1 = in1; MOTOR_IN2 = in2; MOTOR_REF = ref;
    pinMode(MOTOR_IN1, OUTPUT); pinMode(MOTOR_IN2, OUTPUT);
}
void Motor::forward(int s) { digitalWrite(MOTOR_IN1, HIGH); digitalWrite(MOTOR_IN2, LOW); analogWrite(MOTOR_REF, s); }
void Motor::stop() { digitalWrite(MOTOR_IN1, LOW); digitalWrite(MOTOR_IN2, LOW); }
Motor wheel(2, 3, 9);
unsigned long last;
"""
    loop = "if (btport.available()) { char c = btport.read(); if (c == 'F') wheel.forward(150); if (c == 'S') wheel.stop(); }"
    if timeout:
        loop = loop.replace("char c", "last = millis(); char c")
    files = sketch("btport.begin(9600);", loop + timeout, top, UNO)
    assert ("motor-no-stop" in {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}) is warn


CAR = """// L298N
const int motorA1=2, motorA2=3, motorEn=5;
unsigned long last;
const int T=500;
bool moving;
void forward(){ digitalWrite(motorA1,HIGH); digitalWrite(motorA2,LOW); analogWrite(motorEn,200); }
void stopAll(){ digitalWrite(motorA1,LOW); digitalWrite(motorA2,LOW); analogWrite(motorEn,0); }
"""
COMMAND = "if(Serial.available()){ char c=Serial.read(); last=millis(); if(c=='F'){ forward(); moving=true; } if(c=='S') stopAll(); }"


@pytest.mark.parametrize("loop, warn", [
    (COMMAND, True),
    (COMMAND + "if(millis()-last>500) stopAll();", False),
    ("if(millis()-last>500){ stopAll(); }" + COMMAND, False),
    (COMMAND + "checkTimeout();", False),
    (COMMAND + "if(Serial.available()) checkTimeout();", True),
    ("if(!Serial.available()) return;" + COMMAND + "checkTimeout();", True),
    (COMMAND + "if(moving && millis()-last>500){ stopAll(); moving=false; }", False),
    ("unsigned long now=millis();" + COMMAND.replace("last=millis()", "last=now") + "if(now-last>=T) stopAll();", False),
    (COMMAND + "if(millis()-last>500) analogWrite(motorEn,0);", False),
    (COMMAND + "if(millis()-last>500){ digitalWrite(motorA1,LOW); digitalWrite(motorA2,LOW); }", False),
    (COMMAND + "if(millis()-last>500) digitalWrite(13,LOW);", True),
])
def test_car_timeout(tmp_path, loop, warn):
    top = CAR + "void checkTimeout(){ if(millis()-last>500) stopAll(); }"
    files = sketch("Serial.begin(9600); pinMode(motorA1,OUTPUT); pinMode(motorA2,OUTPUT); pinMode(motorEn,OUTPUT);", loop, top, UNO)
    assert ("motor-no-stop" in {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}) is warn


@pytest.mark.parametrize("body, torn", [
    ("uint8_t s=SREG; cli(); long c=count; SREG=s; return c;", False),
    ("uint8_t s=SREG; cli(); SREG=s; return count;", True),
    ("uint8_t s=SREG; cli(); SREG=s; long c=count; cli(); sei(); return c;", True),
    ("uint8_t s=SREG; cli(); long c=count; SREG=other; return c;", True),
])
def test_saved_interrupt_state(tmp_path, body, torn):
    top = "volatile long count; void tick(){ count++; } long get(){ " + body + " }"
    files = sketch(ATTACH, "Serial.println(get()); delay(5);", top, UNO)
    assert ("isr-torn-read" in {f["rule"] for f in hardware.look(build(tmp_path, files))[1]}) is torn
