import threading
import time

from gesture_engine import control
from gesture_engine.core.matching import canonical_gesture_name, normalize_name
from gesture_engine.log import get_logger

logger = get_logger(__name__)


class WakeGate:
    """Gate gesture execution behind a configurable wake sequence.

    Behavior:
    - When wake is disabled, all gestures are allowed.
    - When wake is enabled, gestures are blocked until the configured wake
      gesture is held long enough.
    - After waking, gestures are allowed only within the active window.
    - The wake gesture itself is reserved for arming and is never forwarded
      as an action gesture while wake mode is enabled.
    """

    def __init__(self, load_settings_fn, refresh_interval_seconds=1.0):
        self._load_settings_fn = load_settings_fn
        self._refresh_interval_seconds = max(0.1, float(refresh_interval_seconds))

        self._lock = threading.Lock()
        self._settings_refresh_ts = float("-inf")

        self._wake_enabled = False
        self._wake_selected_key = self._gesture_key("Open Hand")
        self._wake_hold_seconds = 2.0
        self._wake_active_window_seconds = 5.0

        self._wake_active_until = 0.0
        self._last_settings_tuple = None
        self._paused = False
        self._generation = 0
        self._invalid_before_ms = -1
        self._last_frame_at = None
        self._last_observation_ms = None
        self._wake_hold_started_ms = None

        self._invalidate_callback = self.invalidate_settings
        control.register(self._invalidate_callback)

    def reset_tracking(self):
        with self._lock:
            self._wake_hold_started_ms = None
            self._last_observation_ms = None

    def _gesture_key(self, gesture_name):
        normalized = " ".join(normalize_name(gesture_name).split())
        legacy_names = {
            "open hand": "open palm",
            "thumbs index": "thumb index",
        }
        return canonical_gesture_name(legacy_names.get(normalized, normalized))

    def _refresh_settings_if_needed(self, force=False):
        with control.lock:
            self._refresh_settings(force)

    def _refresh_settings(self, force):
        now = time.monotonic()
        if not force and now - self._settings_refresh_ts < self._refresh_interval_seconds:
            return

        settings = self._load_settings_fn() or {}
        wake_enabled = bool(settings.get("wakeEnabled", False))
        selected_key = self._gesture_key(settings.get("selectedGesture", "Open Hand"))
        hold_seconds = float(settings.get("holdDurationSeconds", 2.0) or 0.0)
        active_window_seconds = float(settings.get("activeWindowSeconds", 5.0) or 0.0)

        hold_seconds = max(0.0, hold_seconds)
        active_window_seconds = max(0.0, active_window_seconds)

        current_settings = (
            wake_enabled,
            selected_key,
            hold_seconds,
            active_window_seconds,
        )

        with self._lock:
            settings_changed = current_settings != self._last_settings_tuple

            self._wake_enabled = wake_enabled
            self._wake_selected_key = selected_key
            self._wake_hold_seconds = hold_seconds
            self._wake_active_window_seconds = active_window_seconds

            if settings_changed:
                self._reset_tracking_locked()

            self._last_settings_tuple = current_settings
            self._settings_refresh_ts = now

    def prime(self):
        self._refresh_settings_if_needed(force=True)

    def _reset_tracking_locked(self):
        self._wake_hold_started_ms = None
        self._wake_active_until = 0.0
        self._last_observation_ms = None
        self._generation += 1
        self._invalid_before_ms = int(time.monotonic() * 1000)

    def note_frame(self):
        with self._lock:
            now = time.monotonic()
            if self._last_frame_at is None or now - self._last_frame_at > 2:
                self._reset_tracking_locked()
            self._last_frame_at = now

    def camera_stopped(self):
        with self._lock:
            self._last_frame_at = None
            self._reset_tracking_locked()

    def invalidate_settings(self):
        with control.lock, self._lock:
            self._settings_refresh_ts = float("-inf")
            self._reset_tracking_locked()

    def set_paused(self, paused):
        with control.lock:
            with self._lock:
                if self._paused == paused:
                    return
                self._paused = paused
                self._reset_tracking_locked()
            control.invalidate("gesture_pause_changed")

    def _camera_ready_locked(self, now):
        return self._last_frame_at is not None and now - self._last_frame_at <= 2

    def _listening_locked(self, now):
        return (not self._paused and self._camera_ready_locked(now) and
                (not self._wake_enabled or now < self._wake_active_until))

    def status(self):
        self._refresh_settings_if_needed()
        with self._lock:
            now = time.monotonic()
            ready = self._camera_ready_locked(now)
            listening = self._listening_locked(now)
            mode = ("paused" if self._paused else "camera_waiting" if not ready
                    else "listening" if listening else "waiting_for_wake")
            return {
                "mode": mode,
                "paused": self._paused,
                "cameraReady": ready,
                "wakeEnabled": self._wake_enabled,
                "remainingSeconds": max(0.0, self._wake_active_until - now)
                    if listening and self._wake_enabled else None,
            }

    def observe(self, gesture_names, source_timestamp_ms, generation):
        """One observation per inference, including no-hand results (adapted from alt)."""
        self._refresh_settings_if_needed()
        keys = {self._gesture_key(name) for name in gesture_names}
        with self._lock:
            now = time.monotonic()
            if (self._paused or not self._wake_enabled or generation != self._generation
                    or not self._camera_ready_locked(now)):
                return
            previous = self._last_observation_ms
            if previous is not None and source_timestamp_ms <= previous:
                return
            self._last_observation_ms = source_timestamp_ms
            if previous is None or source_timestamp_ms - previous > 250:
                self._wake_hold_started_ms = None
            if self._wake_selected_key not in keys:
                self._wake_hold_started_ms = None
                return
            if now < self._wake_active_until:
                return
            if self._wake_hold_started_ms is None:
                self._wake_hold_started_ms = source_timestamp_ms
            if source_timestamp_ms - self._wake_hold_started_ms >= self._wake_hold_seconds * 1000:
                self._wake_active_until = now + self._wake_active_window_seconds
                self._wake_hold_started_ms = None
                logger.info("Wake gesture confirmed. Active window: %.1fs", self._wake_active_window_seconds)

    def generation_for_frame(self, timestamp_ms):
        with self._lock:
            age = int(time.monotonic() * 1000) - timestamp_ms
            if self._paused or timestamp_ms <= self._invalid_before_ms or not 0 <= age <= 250:
                return None
            return self._generation

    def allows(self, gesture_name=None, generation=None):
        self._refresh_settings_if_needed()
        with self._lock:
            if generation is not None and generation != self._generation:
                return False
            if not self._listening_locked(time.monotonic()):
                return False
            return (gesture_name is None or not self._wake_enabled or
                    self._gesture_key(gesture_name) != self._wake_selected_key)
