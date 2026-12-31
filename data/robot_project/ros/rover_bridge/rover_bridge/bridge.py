"""Hands speeds from ROS to the rover, and what the rover measures back to ROS."""

import socket

import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import BatteryState, Range

PORT = 4210
WHEEL_DISTANCE = 0.19  # metres
FULL_SPEED = 0.6  # metres a second at 255


class Bridge(Node):
    def __init__(self):
        super().__init__("bridge")
        self.rover = self.declare_parameter("rover", "192.168.1.20").value
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.socket.bind(("", PORT))
        self.socket.setblocking(False)
        self.range = self.create_publisher(Range, "range", qos_profile_sensor_data)
        self.battery = self.create_publisher(BatteryState, "battery", 10)
        self.create_subscription(Twist, "cmd_vel", self.on_speed, 10)
        self.create_timer(0.02, self.read)

    def on_speed(self, message):
        turn = message.angular.z * WHEEL_DISTANCE / 2
        self.send(message.linear.x - turn, message.linear.x + turn)

    def send(self, left, right):
        numbers = [max(-255, min(255, round(speed / FULL_SPEED * 255))) for speed in (left, right)]
        self.socket.sendto(f"{numbers[0]} {numbers[1]}\n".encode(), (self.rover, PORT))

    def read(self):
        try:
            distance, _, _, volts = self.socket.recv(200).decode().split()
        except (BlockingIOError, ValueError):
            return
        self.range.publish(Range(min_range=0.02, max_range=4.0, range=float(distance)))
        self.battery.publish(BatteryState(voltage=float(volts)))


def main():
    rclpy.init()
    node = Bridge()
    try:
        rclpy.spin(node)
    finally:
        node.send(0.0, 0.0)
        node.destroy_node()
