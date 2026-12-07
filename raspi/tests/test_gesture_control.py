import unittest
from unittest.mock import Mock, patch

from gesture_engine.core.wake_gate import WakeGate
from gesture_engine.runtime import GestureRuntime


class GestureControlTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.settings = {
            "wakeEnabled": True, "holdDurationSeconds": 0.4,
            "activeWindowSeconds": 2.0, "selectedGesture": "Open Palm",
        }
        self.gate = WakeGate(lambda: self.settings)
        self.clock = patch("gesture_engine.core.wake_gate.time.monotonic", lambda: self.now)
        self.clock.start()
        self.addCleanup(self.clock.stop)
        self.gate.prime()
        self.gate.note_frame()

    def frame(self, advance_ms, names):
        self.now += advance_ms / 1000
        self.gate.note_frame()
        ts = int(self.now * 1000)
        generation = self.gate.generation_for_frame(ts)
        self.assertIsNotNone(generation)
        self.gate.observe(names, ts, generation)
        return ts, generation

    def wake(self):
        self.frame(50, ["Open Palm"])
        self.frame(200, ["Open Palm"])
        return self.frame(200, ["Open Palm"])

    def test_listening_window_expires_and_reserves_wake_gesture(self):
        self.assertEqual(self.gate.status()["mode"], "waiting_for_wake")
        _, generation = self.wake()
        self.assertTrue(self.gate.allows("Thumb+Index", generation=generation))
        self.assertFalse(self.gate.allows("Open Hand", generation=generation))
        self.assertEqual(self.gate.status()["remainingSeconds"], 2.0)
        for _ in range(11):
            self.frame(200, ["Thumb+Index"])
        self.assertEqual(self.gate.status()["mode"], "waiting_for_wake")

    def test_fist_setting_matches_mediapipe_closed_fist(self):
        self.settings["selectedGesture"] = "Fist"
        self.gate.invalidate_settings()
        self.gate.status()
        self.frame(50, ["Closed_Fist"])
        self.frame(200, ["Closed_Fist"])
        _, generation = self.frame(200, ["Closed_Fist"])
        self.assertEqual(self.gate.status()["mode"], "listening")
        self.assertFalse(self.gate.allows("Closed_Fist", generation))

    def test_missing_hand_and_capture_gap_break_the_hold(self):
        self.frame(50, ["Open Palm"])
        self.frame(200, ["Open Palm"])
        self.frame(150, [])
        self.frame(150, ["Open Palm"])
        self.frame(400, ["Open Palm"])
        self.frame(200, ["Open Palm"])
        self.assertEqual(self.gate.status()["mode"], "waiting_for_wake")
        self.frame(200, ["Open Palm"])
        self.assertEqual(self.gate.status()["mode"], "listening")

    def test_pause_resume_requires_a_fresh_wake_and_rejects_old_frames(self):
        old_timestamp, generation = self.wake()
        self.gate.set_paused(True)
        self.assertEqual(self.gate.status()["mode"], "paused")
        self.assertFalse(self.gate.allows(generation=generation))
        self.gate.set_paused(False)
        self.assertEqual(self.gate.status()["mode"], "waiting_for_wake")
        self.assertIsNone(self.gate.generation_for_frame(old_timestamp))
        self.assertFalse(self.gate.allows(generation=generation))
        _, new_generation = self.wake()
        self.assertNotEqual(new_generation, generation)

    def test_pause_does_not_change_config_and_camera_loss_is_distinct(self):
        self.settings["wakeEnabled"] = False
        self.gate.invalidate_settings()
        self.frame(50, [])
        self.assertEqual(self.gate.status()["mode"], "listening")
        self.gate.set_paused(True)
        self.gate.camera_stopped()
        self.assertEqual(self.gate.status()["mode"], "paused")
        self.gate.set_paused(False)
        self.assertEqual(self.gate.status()["mode"], "camera_waiting")
        self.assertFalse(self.settings["wakeEnabled"])

    def test_old_queued_action_cannot_dispatch_after_resume(self):
        self.settings["wakeEnabled"] = False
        self.gate.invalidate_settings()
        self.gate.status()
        trigger = Mock(return_value=True)
        runtime = GestureRuntime(Mock(), lambda: [], trigger)
        runtime.command_guard = lambda source: self.gate.allows(source.gesture)
        clock = patch("time.monotonic_ns", side_effect=lambda: int(self.now * 1_000_000_000))
        clock.start()
        self.addCleanup(clock.stop)
        def command():
            ts, _ = self.frame(50, ["Thumb+Index"])
            runtime.agreement.observe({"Right": "Thumb+Index"}, ts)
            source = runtime.agreement.capture("Thumb+Index", "Right")
            self.assertTrue(runtime.enqueue_action("media_player.tv", "Mute", event_ts_ms=ts, source=source))
            return runtime.action_queue.get_nowait()
        old = command()
        self.gate.set_paused(True)
        self.gate.set_paused(False)
        self.assertFalse(runtime.send_queued_action(*old))
        trigger.assert_not_called()
        self.assertTrue(runtime.send_queued_action(*command()))
        trigger.assert_called_once()
