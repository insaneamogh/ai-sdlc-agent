"""Stops the rover in front of a wall."""

import rclpy
from geometry_msgs.msg import Twist
from rclpy.node import Node
from sensor_msgs.msg import Range

CLOSE = 0.25  # metres


class Guard(Node):
    def __init__(self):
        super().__init__("guard")
        self.speed = self.create_publisher(Twist, "cmd_vel", 10)
        self.create_subscription(Range, "range", self.on_range, 10)

    def on_range(self, message):
        if message.range < CLOSE:
            self.speed.publish(Twist())  # all zero: stop


def main():
    rclpy.init()
    rclpy.spin(Guard())
