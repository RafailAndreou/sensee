"""Shared gesture state for the camera engine and its local dashboard."""
from gesture_engine.core.wake_gate import WakeGate
from server import file

gesture_control = WakeGate(lambda: file.load_gesture_settings())
