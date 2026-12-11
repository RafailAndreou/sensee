"""Home Assistant action transport and request handling."""

from __future__ import annotations

import os
import threading
import time

import requests

from gesture_engine.log import get_logger

from .ha_client import HAClient, DispatchCancelled
from .ha_config import get_ha_config
from .ha_services import get_domain_from_entity, parse_action_to_service, action_service_data
from gesture_engine import control

logger = get_logger(__name__)

MOCK_MODE = False

# Keep HA calls short so network hiccups don't stall nearby workflows.
REQUEST_TIMEOUT = (0.8, 2.2)
VOLUME_MIN_INTERVAL_SECONDS = float(os.getenv("SENSEE_VOLUME_INTERVAL", "0.05"))
DEBUG_HA_TIMING = os.getenv("SENSEE_DEBUG_HA_TIMING", "0") == "1"
TV_WAKE_SCRIPT_ENTITY = os.getenv("SENSEE_TV_WAKE_SCRIPT", "script.sensee_tv_power_on").strip()
TV_WAKE_SWITCH_ENTITY = os.getenv("SENSEE_TV_WAKE_SWITCH", "").strip()
TV_WAKE_MAC = os.getenv("SENSEE_TV_WAKE_MAC", "").strip()
TURN_ON_VERIFY_DELAY_SECONDS = float(os.getenv("SENSEE_TURN_ON_VERIFY_DELAY", "0.35"))

_http_client = HAClient(timeout=REQUEST_TIMEOUT)
_volume_send_times: dict[str, float] = {}
_volume_send_lock = threading.Lock()


def get_http_client() -> HAClient:
    """Return the shared Home Assistant HTTP client."""
    return _http_client


def _has_valid_runtime_config(url_base: str, token: str) -> bool:
    """Check whether the Home Assistant runtime credentials are usable."""
    return bool(url_base and token)


def _entity_is_on(state: str) -> bool:
    """Treat common active Home Assistant states as on."""
    return state in ("on", "playing", "idle", "paused")


def _try_tv_wake_fallback_unlocked(url_base: str, token: str, target_entity_id: str, is_current=None) -> bool:
    """Try alternate wake paths when a TV power-on request does not stick."""
    attempted = False

    if TV_WAKE_SCRIPT_ENTITY:
        if is_current is not None and not is_current():
            return False
        attempted = True
        try:
            response, _ = _http_client.post_service(
                url_base,
                token,
                "script",
                "turn_on",
                {"entity_id": TV_WAKE_SCRIPT_ENTITY, "variables": {"target_entity_id": target_entity_id}},
                is_current=is_current,
            )
            if response.status_code == 200:
                return True
            logger.warning("TV wake script failed (%s): %s", response.status_code, response.text)
        except DispatchCancelled:
            return False
        except requests.exceptions.RequestException as e:
            logger.warning("TV wake script request failed: %s", e)

    if TV_WAKE_SWITCH_ENTITY:
        if is_current is not None and not is_current():
            return False
        attempted = True
        try:
            response, _ = _http_client.post_service(
                url_base,
                token,
                "switch",
                "turn_on",
                {"entity_id": TV_WAKE_SWITCH_ENTITY},
                is_current=is_current,
            )
            if response.status_code == 200:
                return True
            logger.warning("TV wake switch failed (%s): %s", response.status_code, response.text)
        except DispatchCancelled:
            return False
        except requests.exceptions.RequestException as e:
            logger.warning("TV wake switch request failed: %s", e)

    if TV_WAKE_MAC:
        if is_current is not None and not is_current():
            return False
        attempted = True
        try:
            response, _ = _http_client.post_service(
                url_base,
                token,
                "wake_on_lan",
                "send_magic_packet",
                {"mac": TV_WAKE_MAC},
                is_current=is_current,
            )
            if response.status_code == 200:
                return True
            logger.warning("TV WOL failed (%s): %s", response.status_code, response.text)
        except DispatchCancelled:
            return False
        except requests.exceptions.RequestException as e:
            logger.warning("TV WOL request failed: %s", e)

    if not attempted:
        logger.warning("No TV wake fallback configured. Set SENSEE_TV_WAKE_SCRIPT, SENSEE_TV_WAKE_SWITCH, or SENSEE_TV_WAKE_MAC.")

    return False


def _origin_guard(is_current):
    """Keep even non-camera requests/fallbacks bound to their original epoch."""
    with control.lock:
        epoch = control.epoch
    def current():
        with control.lock:
            if epoch != control.epoch:
                control.record('rejected', reason='dispatch_epoch_changed')
                return False
            return is_current is None or is_current()
    return current


def _try_tv_wake_fallback(url_base, token, target_entity_id, is_current=None):
    guard = _origin_guard(is_current)
    with control.lock:
        if control.test_mode:
            if not guard():
                return False
            control.record('test_action', entity=target_entity_id, action='TV wake fallback')
            return True
    return _try_tv_wake_fallback_unlocked(url_base, token, target_entity_id, is_current=guard)


def _trigger_ha_action_unlocked(entity_id: str, action_type: str, *, is_current=None) -> bool:
    """Send a Home Assistant service request for the configured entity."""
    if not entity_id:
        control.record("rejected", reason="missing_target")
        logger.error("Home Assistant trigger failed: no entity_id provided.")
        return False

    try:
        domain, service, data = action_service_data(entity_id, action_type)
    except ValueError as error:
        control.record("rejected", reason="invalid_action")
        logger.warning("%s", error)
        return False
    domain = get_domain_from_entity(entity_id)
    if service in ("volume_up", "volume_down") and domain != "media_player":
        control.record("rejected", reason="invalid_action")
        logger.warning("Volume action is unsupported for domain %s", domain)
        return False
    url_base, token = get_ha_config()

    if not _has_valid_runtime_config(url_base, token):
        control.record("rejected", reason="ha_config_missing")
        logger.error("Home Assistant config missing. Save URL and token from the mobile app or set SENSEE_HA_URL/SENSEE_HA_TOKEN.")
        return False

    if service in ("volume_up", "volume_down"):
        now = time.monotonic()
        key = f"{entity_id}:{service}"
        with _volume_send_lock:
            last_sent = _volume_send_times.get(key, 0.0)
            if now - last_sent < VOLUME_MIN_INTERVAL_SECONDS:
                control.record("dispatch_coalesced", reason="volume_interval", entity=entity_id)
                return True
            _volume_send_times[key] = now


    # Recheck after configuration lookup, immediately before network dispatch.
    if is_current is not None and not is_current():
        return False

    if control.test_mode:
        control.record("test_action", entity=entity_id, action=action_type)
        return True

    if MOCK_MODE:
        logger.info("MOCK HA: %s -> %s (mapped to '%s')", entity_id, action_type, service)
        return True

    try:
        response, elapsed_ms = _http_client.post_service(url_base, token, domain, service, data, is_current=is_current)
        if response.status_code == 200:
            if DEBUG_HA_TIMING:
                logger.info("HA accepted %s -> %s in %.1fms", entity_id, service, elapsed_ms)
            else:
                log = logger.debug if service in ("volume_up", "volume_down") else logger.info
                log("HA accepted: %s -> %s", entity_id, service)

            if domain == "media_player" and service == "turn_on":
                _schedule_tv_wake_verify(url_base, token, entity_id, is_current=is_current)

            return True

        control.record("rejected", reason="ha_http_error", status=response.status_code)
        logger.error("HA error %s: %s", response.status_code, response.text)

        if domain == "media_player" and service == "turn_on":
            logger.warning("turn_on failed. Trying wake fallback...")
            _schedule_tv_wake_fallback(url_base, token, entity_id, is_current=is_current)

        return False
    except DispatchCancelled:
        return False
    except requests.exceptions.RequestException as e:
        control.record("rejected", reason="ha_request_error")
        logger.error("Failed to reach Home Assistant at %s: %s", url_base, e)
        return False


def trigger_ha_action(entity_id, action_type, *, is_current=None):
    guard = _origin_guard(is_current)
    from server import direct_tv
    if entity_id.startswith(direct_tv.PREFIX):
        return direct_tv.dispatch(entity_id, action_type, guard)
    return _trigger_ha_action_unlocked(entity_id, action_type, is_current=guard)


def _schedule_tv_wake_verify(url_base: str, token: str, entity_id: str, is_current=None) -> None:
    """Verify TV state after a delay and run fallback if still off; non-blocking."""
    def _run() -> None:
        threading.Event().wait(TURN_ON_VERIFY_DELAY_SECONDS)
        try:
            if is_current is not None and not is_current():
                return
            try:
                state = _http_client.get_entity_state(url_base, token, entity_id)
            except requests.exceptions.RequestException:
                state = None
            if state is None or not _entity_is_on(state):
                logger.warning("TV state after turn_on is '%s'. Trying wake fallback...", state)
                _try_tv_wake_fallback(url_base, token, entity_id, is_current=is_current)
        finally:
            _http_client.close_thread_session()

    threading.Thread(target=_run, name="tv-wake-verify", daemon=True).start()


def _schedule_tv_wake_fallback(url_base: str, token: str, entity_id: str, is_current=None) -> None:
    """Run TV wake fallback in a background thread."""
    def _run():
        try:
            _try_tv_wake_fallback(url_base, token, entity_id, is_current=is_current)
        finally:
            _http_client.close_thread_session()

    threading.Thread(
        target=_run,
        name="tv-wake-fallback",
        daemon=True,
    ).start()
