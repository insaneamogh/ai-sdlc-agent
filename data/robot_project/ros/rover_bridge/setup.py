from glob import glob

from setuptools import setup

setup(
    name="rover_bridge",
    version="0.1.0",
    packages=["rover_bridge"],
    data_files=[
        ("share/ament_index/resource_index/packages", ["resource/rover_bridge"]),
        ("share/rover_bridge", ["package.xml"]),
        ("share/rover_bridge/launch", glob("launch/*.py")),
    ],
    install_requires=["setuptools"],
    entry_points={"console_scripts": ["bridge = rover_bridge.bridge:main", "guard = rover_bridge.guard:main"]},
)
