# Rover

A small rover with two driven wheels, a distance sensor and a camera that can look left and right.

The board on the rover is an ESP32. It drives the motors, counts the turns of the wheels and sends what it measures over WiFi. A computer runs ROS 2 and tells the rover how fast to go.

- `firmware/`: the program on the ESP32, built with PlatformIO
- `robot/rover.urdf`: the model of the rover for viewers and simulators
- `ros/rover_bridge/`: the ROS 2 side

Copy `firmware/include/secrets.example.h` to `secrets.h` and enter your network. Then run `pio run -t upload` in `firmware/`.
