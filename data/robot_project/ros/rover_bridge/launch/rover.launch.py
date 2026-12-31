"""Starts both programs of the rover."""

from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    return LaunchDescription([
        Node(package="rover_bridge", executable="bridge", parameters=[{"rover": "192.168.1.20"}]),
        Node(package="rover_bridge", executable="guard"),
    ])
