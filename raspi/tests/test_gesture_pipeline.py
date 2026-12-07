import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gesture import GestureApp
from gesture_engine.core.observations import FrameClock, ObservationMailbox
from gesture_engine.core.touch_gestures import detect_touch_gestures
from gesture_engine.core.wake_gate import WakeGate
from server import config_cache


def landmarks(*touching_indices):
    points = [SimpleNamespace(x=1, y=1, z=0) for _ in range(21)]
    points[4] = SimpleNamespace(x=0, y=0, z=0)
    for index in touching_indices:
        points[index] = SimpleNamespace(x=0, y=0, z=0)
    return points


def snapshot(points, name='None', score=1.0):
    return SimpleNamespace(
        hand_landmarks=[points] if points else [],
        handedness=[[SimpleNamespace(category_name='Right')]] if points else [],
        gestures=[[SimpleNamespace(category_name=name, score=score)]] if points else [],
    )


def simulate_camera_clock(app):
    # Exercise the same frame-ready boundary as CaptureWorker with synthetic timestamps.
    clock = patch('time.monotonic', return_value=0)
    now = clock.start()
    app.wake_gate.prime()
    app.wake_gate.note_frame()
    callback = app.gesture_callback
    def capture(result, image, timestamp):
        now.return_value = timestamp / 1000
        app.wake_gate.note_frame()
        callback(result, image, timestamp)
    app.gesture_callback = capture
    return clock.stop


def observe_frame(gate, names, timestamp):
    with patch('time.monotonic', return_value=timestamp / 1000):
        gate.note_frame()
        gate.observe(names, timestamp, gate.generation_for_frame(timestamp))


class GesturePipelineTests(unittest.TestCase):
    def setUp(self):
        clock = patch("gesture_engine.control.time.monotonic_ns", return_value=0)
        clock.start()
        self.addCleanup(clock.stop)
        previous = config_cache.get_loaded_config()
        self.addCleanup(config_cache.set_loaded_config, previous)
        config_cache.set_loaded_config([{'id': '1', 'gesture': 'Thumb+Index', 'action': 'Turn off',
                                        'hand': 'Both Hands', 'sound': 'Light', 'entityId': 'light.first'}])
        self.cursor = Mock()
        self.cursor.get_params.return_value = {'enabled': False}
        self.cursor.resolve_action.return_value = None
        self.app = GestureApp(cursor_controller=self.cursor, voice_controller=Mock())
        self.app.wake_gate = WakeGate(lambda: {'wakeEnabled': False})
        self.addCleanup(simulate_camera_clock(self.app))

    def test_confirmation_counts_distinct_inference_results(self):
        result = snapshot(landmarks(8))
        self.app.gesture_callback(result, None, 1000)
        self.assertTrue(self.app.process_latest_observation(1000))
        self.assertFalse(self.app.process_latest_observation(1010))
        self.assertIsNone(self.app.runtime.pop_latest_gesture())
        self.app.gesture_callback(result, None, 1033)
        self.app.process_latest_observation(1033)
        event = self.app.runtime.pop_latest_gesture()
        self.assertEqual((event[0].category_name, event[2]), ('Thumb+Index', 1033))

    def test_old_observation_is_not_restamped_or_dispatched(self):
        self.app.gesture_callback(snapshot(landmarks(8)), None, 1000)
        self.assertFalse(self.app.process_latest_observation(1200))
        self.assertIsNone(self.app.runtime.pop_latest_gesture())
        self.cursor.fire_action.assert_not_called()

    def test_tracking_loss_rearms_touch_confirmation(self):
        for timestamp in (1000, 1033):
            self.app.gesture_callback(snapshot(landmarks(8)), None, timestamp)
            self.app.process_latest_observation(timestamp)
        self.assertIsNotNone(self.app.runtime.pop_latest_gesture())
        self.app.gesture_callback(snapshot(None), None, 1066)
        self.app.process_latest_observation(1066)
        for timestamp in (1100, 1133):
            self.app.gesture_callback(snapshot(landmarks(8)), None, timestamp)
            self.app.process_latest_observation(timestamp)
        self.assertIsNotNone(self.app.runtime.pop_latest_gesture())
        self.cursor.reset_tracking.assert_called()

    def test_expired_tracking_resets_cursor_and_touch_state(self):
        self.app.gesture_callback(snapshot(landmarks(8)), None, 1000)
        self.app.process_latest_observation(1000)
        self.app.process_latest_observation(1200)
        self.assertIsNone(self.app.last_result_ts)
        self.assertFalse(self.app.touch_confirmation._state)

    def test_full_transition_queue_retries_held_confirmation(self):
        self.app.runtime.max_transitions = 0
        for timestamp in (1000, 1033):
            self.app.gesture_callback(snapshot(landmarks(8)), None, timestamp)
            self.app.process_latest_observation(timestamp)
        self.app.runtime.max_transitions = 32
        self.app.gesture_callback(snapshot(landmarks(8)), None, 1066)
        self.app.process_latest_observation(1066)
        self.assertEqual(self.app.runtime.pop_latest_gesture()[0].category_name, 'Thumb+Index')

    def test_low_confidence_builtin_does_not_drive_ironman(self):
        self.cursor.get_params.return_value = {'enabled': True}
        self.app.gesture_callback(snapshot(landmarks(), 'Open_Palm', .2), None, 1000)
        self.app.process_latest_observation(1000)
        self.assertIsNone(self.app.runtime.pop_latest_gesture())
        self.cursor.fire_action.assert_not_called()
        self.cursor.feed.assert_not_called()

    def test_continuous_touch_wins_over_builtin_in_same_observation(self):
        config_cache.set_loaded_config([{'id': '1', 'gesture': 'Thumb+Index', 'action': 'Volume up',
                                        'hand': 'Both Hands', 'sound': 'TV'}])
        self.app.gesture_callback(snapshot(landmarks(8), 'Closed_Fist'), None, 1000)
        self.app.process_latest_observation(1000)
        self.assertEqual(self.app.runtime.pop_latest_gesture()[0].category_name, 'Thumb+Index')

    def test_definite_touch_release_cancels_confirmed_command_before_age_limit(self):
        for timestamp in (1000, 1033):
            self.app.gesture_callback(snapshot(landmarks(8)), None, timestamp)
            self.app.process_latest_observation(timestamp)
        event = self.app.runtime.pop_latest_gesture()
        self.app.gesture_callback(snapshot(landmarks()), None, 1066)
        self.app.process_latest_observation(1066)
        with patch('gesture_engine.runtime.time.monotonic_ns', return_value=1066000000):
            self.assertFalse(self.app.runtime.command_is_fresh(event[2], event[3]))

    def test_near_contact_uncertainty_blocks_one_shots(self):
        for timestamp in (1000, 1033):
            self.app.gesture_callback(snapshot(landmarks(8)), None, timestamp)
            self.app.process_latest_observation(timestamp)
        event = self.app.runtime.pop_latest_gesture()
        points = landmarks()
        points[8].x, points[8].y = .055, 0
        self.app.gesture_callback(snapshot(points), None, 1066)
        self.app.process_latest_observation(1066)
        with patch('gesture_engine.runtime.time.monotonic_ns', return_value=1066000000):
            self.assertFalse(self.app.runtime.command_is_fresh(event[2], event[3]))
        with patch('gesture_engine.runtime.time.monotonic_ns', return_value=1084000000):
            self.assertFalse(self.app.runtime.command_is_fresh(event[2], event[3]))

    def test_uncertain_contact_does_not_rearm_held_one_shot(self):
        points = landmarks()
        points[8].x, points[8].y = .055, 0
        for timestamp, hand in ((1000, landmarks(8)), (1033, landmarks(8))):
            self.app.gesture_callback(snapshot(hand), None, timestamp)
            self.app.process_latest_observation(timestamp)
        self.assertIsNotNone(self.app.runtime.pop_latest_gesture())
        for timestamp, hand in ((1066, points), (1099, landmarks(8)), (1132, landmarks(8)),
                                (1165, points), (1198, landmarks(8))):
            self.app.gesture_callback(snapshot(hand), None, timestamp)
            self.app.process_latest_observation(timestamp)
        self.assertIsNone(self.app.runtime.pop_latest_gesture())

    def test_new_pending_callback_already_cancels_previous_command(self):
        for timestamp in (1000, 1033):
            self.app.gesture_callback(snapshot(landmarks(8)), None, timestamp)
            self.app.process_latest_observation(timestamp)
        event = self.app.runtime.pop_latest_gesture()
        self.app.gesture_callback(snapshot(landmarks(), 'Open_Palm'), None, 1066)
        # No main-loop consumption of the new result yet.
        with patch('gesture_engine.runtime.time.monotonic_ns', return_value=1066000000):
            self.assertFalse(self.app.runtime.command_is_fresh(event[2], event[3]))

    def test_matching_pending_callback_retains_current_command_agreement(self):
        for timestamp in (1000, 1033):
            self.app.gesture_callback(snapshot(landmarks(8)), None, timestamp)
            self.app.process_latest_observation(timestamp)
        event = self.app.runtime.pop_latest_gesture()
        self.app.gesture_callback(snapshot(landmarks(8)), None, 1066)
        with patch('gesture_engine.runtime.time.monotonic_ns', return_value=1066000000):
            self.assertTrue(self.app.runtime.command_is_fresh(event[2], event[3]))

    def test_callback_from_before_invalidation_cannot_reestablish_agreement(self):
        from gesture_engine import control
        with patch('gesture_engine.control.time.monotonic_ns', return_value=1050000000):
            control.invalidate('camera_disconnect')
        self.app.gesture_callback(snapshot(landmarks(8)), None, 1033)
        self.assertFalse(self.app.process_latest_observation(1066))
        self.assertIsNone(self.app.runtime.agreement.capture('Thumb+Index', 'Right', True))

    def test_no_hand_cancels_pending_command_and_return_does_not_revive_it(self):
        for timestamp in (1000, 1033):
            self.app.gesture_callback(snapshot(landmarks(8)), None, timestamp)
            self.app.process_latest_observation(timestamp)
        event = self.app.runtime.pop_latest_gesture()
        for points, timestamp in ((None, 1066), (landmarks(8), 1090)):
            self.app.gesture_callback(snapshot(points), None, timestamp)
            self.app.process_latest_observation(timestamp)
        with patch('gesture_engine.runtime.time.monotonic_ns', return_value=1090000000):
            self.assertFalse(self.app.runtime.command_is_fresh(event[2], event[3]))


class RecognitionStateTests(unittest.TestCase):
    def test_touch_priority_suppresses_every_lower_contact(self):
        for touching, expected in [((20, 16, 12, 8), 'Thumb+Pinky'), ((16, 8), 'Thumb+Ring'),
                                   ((20, 12), 'Thumb+Pinky'), ((12, 8), 'Thumb+Middle')]:
            with self.subTest(touching=touching):
                self.assertEqual([name for name, active in detect_touch_gestures(landmarks(*touching)) if active], [expected])

    def test_mailbox_rejects_late_callbacks_and_returns_each_result_once(self):
        mailbox = ObservationMailbox()
        mailbox.publish('new', 1100)
        mailbox.publish('old', 1000)
        self.assertEqual(mailbox.take(1100, 100), ('new', 1100))
        self.assertIsNone(mailbox.take(1101, 100))

    def test_frame_clock_is_strictly_increasing_even_with_equal_ticks(self):
        clock = FrameClock()
        with patch('gesture_engine.core.observations.time.monotonic_ns', side_effect=[1000000, 1000000, 0]):
            self.assertEqual([clock.next() for _ in range(3)], [1, 2, 3])

    def test_wake_requires_uninterrupted_observations(self):
        settings = {'wakeEnabled': True, 'selectedGesture': 'Open Palm',
                    'holdDurationSeconds': 2, 'activeWindowSeconds': 5}
        gate = WakeGate(lambda: settings)
        with patch('time.monotonic', return_value=9.9):
            gate.prime()
            gate.note_frame()
        with patch('gesture_engine.core.wake_gate.time.monotonic', return_value=10):
            observe_frame(gate, ['Open Palm'], 10000)
        with patch('gesture_engine.core.wake_gate.time.monotonic', return_value=20):
            observe_frame(gate, ['Open Palm'], 20000)
            self.assertFalse(gate.allows('Victory'))
            for timestamp in range(20100, 22200, 100):
                observe_frame(gate, ['Open Palm'], timestamp)
            self.assertTrue(gate.allows('Victory'))
            self.assertFalse(gate.allows('Open Palm'))

    def test_touch_wake_is_observed_even_without_an_action_mapping(self):
        gate = WakeGate(lambda: {'wakeEnabled': True, 'selectedGesture': 'Thumb+Index',
                                'holdDurationSeconds': .1, 'activeWindowSeconds': 1})
        with patch('time.monotonic', return_value=9.9):
            gate.prime()
            gate.note_frame()
        with patch('gesture_engine.core.wake_gate.time.monotonic', return_value=10):
            observe_frame(gate, ['Closed Fist', 'Thumb+Index'], 10000)
            observe_frame(gate, ['Closed Fist', 'Thumb+Index'], 10150)
            self.assertTrue(gate.allows('Victory'))
            self.assertFalse(gate.allows('Thumb+Index'))

    def test_no_hand_resets_wake_hold(self):
        gate = WakeGate(lambda: {'wakeEnabled': True, 'selectedGesture': 'Open Palm',
                                'holdDurationSeconds': .15, 'activeWindowSeconds': 1})
        with patch('time.monotonic', return_value=9.9):
            gate.prime()
            gate.note_frame()
        with patch('gesture_engine.core.wake_gate.time.monotonic', return_value=10):
            observe_frame(gate, ['Open Palm'], 10000)
            observe_frame(gate, [], 10100)
            observe_frame(gate, ['Open Palm'], 10200)
            self.assertFalse(gate.allows('Victory'))
