# gesture.py
# Copyright (c) 2026 Rafail Andreou. Licensed under the MIT License.


import os
import sys
import threading
import time
from queue import Full, Queue
from types import SimpleNamespace

import cv2
import mediapipe as mp
from gesture_engine.log import configure_logging, get_logger
from gesture_engine.core.confirmation import TouchConfirmation
from gesture_engine.core.cursor_control import CursorController
from voice_engine.voice_controller import VoiceController
from gesture_engine.core.matching import find_matched_config
from gesture_engine.core.workers import minimum_confidence_for_gesture
from gesture_engine.core.movement import start_hand_movement_monitor
from gesture_engine.core.touch_gestures import (
    TOUCH_CONFIRM_FRAMES,
    action_requires_confirmation,
    detect_touch_gestures,
    resolve_detected_hand,
    snapshot_to_multi_hand_landmarks,
)
from gesture_engine.capture import open_camera_capture
from gesture_engine.overlay import OVERLAY_DURATION_SECONDS, draw_action_overlay
from gesture_engine.runtime import GestureRuntime
from gesture_engine.server_runner import start_fastapi_server_in_background
from gesture_engine.ha_startup import start_home_assistant_in_background
from server import config_cache, file, homeassistant
from server.discovery import get_local_ip
from server.events import send_msg
from server.gesture_control import gesture_control
from server.streamer import set_frame_from_bgr

configure_logging()
logger = get_logger(__name__)

MIRROR_PREVIEW = True


class GestureApp:
    def __init__(self):
        self.latest_frame_ts = 0
        self.latest_frame_lock = threading.Lock()
        self.latest_result = None
        self.last_processed_inference = -1
        self.last_processed_generation = None
        self.last_submitted_ts = -1
        self.latest_result_lock = threading.Lock()

        self.wake_gate = gesture_control
        self.runtime = GestureRuntime(
            send_msg=send_msg,
            get_active_configs=config_cache.get_active_configs,
            trigger_ha_action=homeassistant.trigger_ha_action,
            can_dispatch=self.wake_gate.allows,
        )
        self.touch_confirmation = TouchConfirmation(confirm_frames=TOUCH_CONFIRM_FRAMES)
        self.wrist_queue = Queue(maxsize=1)
        self.cursor_controller = CursorController(file.load_ironman_params, can_dispatch=self.wake_gate.allows)
        self.voice_controller = VoiceController(file.load_voice_settings)

    def _get_latest_frame_ts(self):
        with self.latest_frame_lock:
            return self.latest_frame_ts

    def _update_latest_frame_ts(self, timestamp_ms):
        with self.latest_frame_lock:
            self.latest_frame_ts = timestamp_ms

    def _get_latest_snapshot(self):
        with self.latest_result_lock:
            return self.latest_result

    def enqueue_detected_gesture(
        self, gesture_name, handedness, timestamp_ms, generation, score=1.0
    ):
        if not self.wake_gate.allows(gesture_name, generation):
            return
        self.runtime.enqueue_gesture(
            SimpleNamespace(category_name=gesture_name, score=score),
            handedness,
            timestamp_ms,
            generation,
        )

    def gesture_callback(self, result, _output_image, timestamp_ms):
        generation = self.wake_gate.generation_for_frame(timestamp_ms)
        if generation is None:
            return
        with self.latest_result_lock:
            if self.latest_result is None or timestamp_ms > self.latest_result[1]:
                self.latest_result = result, timestamp_ms, generation

    def process_inference(self, snapshot, landmarks, timestamp_ms, generation):
        if self.last_processed_generation != generation:
            self.touch_confirmation = TouchConfirmation(confirm_frames=TOUCH_CONFIRM_FRAMES)
            self.last_processed_generation = generation
        if not landmarks:
            self.touch_confirmation = TouchConfirmation(confirm_frames=TOUCH_CONFIRM_FRAMES)

        recognized = [
            (i, names[0]) for i, names in enumerate(snapshot.gestures or [])
            if names and names[0].score >= minimum_confidence_for_gesture(names[0].category_name)
        ]
        observed = [result.category_name for _, result in recognized]
        for hand in landmarks:
            observed.extend(name for name, touching in detect_touch_gestures(hand) if touching)
        self.wake_gate.observe(observed, timestamp_ms, generation)

        for i, result in recognized:
            hand = (snapshot.handedness[i][0].category_name
                    if i < len(snapshot.handedness or []) and snapshot.handedness[i] else "Unknown")
            self.enqueue_detected_gesture(result.category_name, hand, timestamp_ms, generation, result.score)

        if not self.wake_gate.allows(generation=generation):
            self.touch_confirmation = TouchConfirmation(confirm_frames=TOUCH_CONFIRM_FRAMES)
            return
        for i, hand in enumerate(landmarks):
            self.process_touch_gestures_for_hand(
                i, hand, resolve_detected_hand(snapshot, i), timestamp_ms, generation
            )
            try:
                self.wrist_queue.put_nowait(hand.landmark[0])
            except Full:
                pass
        self._feed_ironman_mode(snapshot, landmarks, generation)

    def process_touch_gestures_for_hand(
        self, hand_idx, hand_landmarks, detected_hand, timestamp_ms, generation
    ):
        for gesture_name, is_touching in detect_touch_gestures(hand_landmarks):
            matched_config = find_matched_config(
                self.runtime.get_active_configs(),
                gesture_name,
                detected_hand,
            )
            if matched_config is None:
                if not is_touching:
                    self.touch_confirmation.is_confirmed(
                        (hand_idx, gesture_name), False
                    )
                else:
                    action_key = self.cursor_controller.resolve_action(gesture_name)
                    if (action_key and self.wake_gate.allows(gesture_name, generation)
                            and action_key not in ("move_cursor", "scroll", "scroll_up", "scroll_down")):
                        self.cursor_controller.fire_action(action_key, generation=generation)
                continue

            action_name = str(matched_config.get("action", ""))
            if action_requires_confirmation(action_name):
                if not self.touch_confirmation.is_confirmed(
                    (hand_idx, gesture_name), is_touching
                ):
                    continue
            elif not is_touching:
                continue

            self.enqueue_detected_gesture(gesture_name, detected_hand, timestamp_ms, generation)

    def _feed_ironman_mode(self, snapshot, multi_hand_landmarks, generation) -> None:
        if not multi_hand_landmarks:
            return

        params = self.cursor_controller.get_params()
        if not params.get("enabled", False):
            return

        always_track = params.get("always_track", False)

        if snapshot and snapshot.gestures:
            for hand_idx, gesture_list in enumerate(snapshot.gestures):
                if not gesture_list or hand_idx >= len(multi_hand_landmarks):
                    continue
                action_key = self.cursor_controller.resolve_action(gesture_list[0].category_name)
                if action_key is None or not self.wake_gate.allows(gesture_list[0].category_name, generation):
                    continue
                if action_key == "move_cursor":
                    tip = multi_hand_landmarks[hand_idx].landmark[8]
                    self.cursor_controller.feed(tip.x, tip.y, generation=generation)
                    return
                if action_key == "scroll_up":
                    self.cursor_controller.feed_scroll_up(generation=generation)
                    return
                if action_key == "scroll_down":
                    self.cursor_controller.feed_scroll_down(generation=generation)
                    return
                if action_key == "scroll":
                    wrist = multi_hand_landmarks[hand_idx].landmark[0]
                    self.cursor_controller.feed_scroll(wrist.x, wrist.y, generation=generation)
                    return
                self.cursor_controller.fire_action(action_key, generation=generation)
                break

        if always_track:
            tip = multi_hand_landmarks[0].landmark[8]
            self.cursor_controller.feed(tip.x, tip.y, generation=generation)

    def run(self):
        self.wake_gate.prime()
        _gesture_thread, _ha_action_thread, _volume_thread = self.runtime.start_workers(
            self._get_latest_frame_ts
        )
        # sys._MEIPASS is set by PyInstaller; fall back to __file__ in dev mode.
        script_dir = getattr(
            sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))
        )
        model_path = os.path.join(script_dir, "assets", "gesture_recognizer.task")
        # Python supports Unicode paths that MediaPipe's Windows file loader cannot open.
        with open(model_path, "rb") as model_file:
            base_options = mp.tasks.BaseOptions(model_asset_buffer=model_file.read())

        options = mp.tasks.vision.GestureRecognizerOptions(
            base_options=base_options,
            running_mode=mp.tasks.vision.RunningMode.LIVE_STREAM,
            num_hands=1,
            result_callback=self.gesture_callback,
        )

        recognizer = mp.tasks.vision.GestureRecognizer.create_from_options(options)
        _server_ip, _server_thread = start_fastapi_server_in_background(get_local_ip)

        _hand_thread = start_hand_movement_monitor(self.wrist_queue, send_msg)

        cap, source_label = open_camera_capture(file.load_camera_settings())
        if not cap.isOpened():
            logger.error("Failed to open camera (%s).", source_label)
            cap.release()
            recognizer.close()
            return

        mp_hands = mp.solutions.hands
        mp_drawing = mp.solutions.drawing_utils

        try:
            while cap.isOpened():
                ret, frame = cap.read()
                if not ret:
                    time.sleep(0.01)
                    continue

                self.wake_gate.note_frame()
                rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
                timestamp_ms = max(self.last_submitted_ts + 1, int(time.monotonic() * 1000))
                self.last_submitted_ts = timestamp_ms
                self._update_latest_frame_ts(timestamp_ms)
                recognizer.recognize_async(mp_image, timestamp_ms)

                result = self._get_latest_snapshot()

                if cv2.waitKey(1) & 0xFF in (ord("q"), ord("Q")):
                    break

                if result:
                    snapshot, observed_ts, generation = result
                    if self.wake_gate.generation_for_frame(observed_ts) == generation:
                        landmarks = snapshot_to_multi_hand_landmarks(snapshot) or []
                        if observed_ts > self.last_processed_inference:
                            self.last_processed_inference = observed_ts
                            try:
                                self.process_inference(snapshot, landmarks, observed_ts, generation)
                            except Exception as exc:
                                logger.warning("Hand processing error: %s", exc)
                        for hand_landmarks in landmarks:
                            mp_drawing.draw_landmarks(
                                frame, hand_landmarks, mp_hands.HAND_CONNECTIONS
                            )

                if MIRROR_PREVIEW:
                    frame = cv2.flip(frame, 1)

                with self.runtime.overlay_lock:
                    overlay_label = self.runtime.overlay_label
                    overlay_ts = self.runtime.overlay_ts
                if overlay_label and time.monotonic() - overlay_ts < OVERLAY_DURATION_SECONDS:
                    draw_action_overlay(frame, overlay_label)

                set_frame_from_bgr(frame)
                cv2.imshow("MediaPipe Hands", frame)

        finally:
            self.wake_gate.camera_stopped()
            logger.info("Shutting down gracefully...")
            cap.release()
            recognizer.close()
            cv2.destroyAllWindows()


if __name__ == "__main__":
    start_home_assistant_in_background()
    app = GestureApp()
    app.run()
