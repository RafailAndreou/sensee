from gesture_engine.core.matching import canonical_gesture_name, canonical_hand_name


def _normalize_hand_value(value: str) -> str:
    return canonical_hand_name(str(value))


def _find_duplicate_gesture_hand(configs: list[dict]):
    seen: dict[tuple[str, str], dict] = {}
    for config in configs:
        gesture = canonical_gesture_name(config.get("gesture", ""))
        hand = _normalize_hand_value(config.get("hand", ""))
        key = (gesture, hand)

        if key in seen:
            return seen[key], config

        seen[key] = config

    return None, None


def _find_invalid_hand_combination(configs: list[dict]):
    gesture_to_hands: dict[str, set[str]] = {}
    for config in configs:
        gesture = canonical_gesture_name(config.get("gesture", ""))
        hand = _normalize_hand_value(config.get("hand", ""))
        if not gesture or not hand:
            continue

        hands = gesture_to_hands.setdefault(gesture, set())
        hands.add(hand)

    for gesture, hands in gesture_to_hands.items():
        if "both hands" in hands and ("left hand" in hands or "right hand" in hands):
            return gesture, hands

    return None, None


def validate_configuration_payload(configs: list[dict]) -> str | None:
    from server.ha_services import action_service_data
    from server.direct_tv import PREFIX, KEYS
    for config in configs:
        if str(config.get('entityId', '')).startswith(PREFIX):
            fingerprint = config['entityId'][len(PREFIX):]
            if len(fingerprint) != 64 or any(ch not in '0123456789abcdef' for ch in fingerprint):
                return 'Invalid direct TV identifier.'
            if config.get('connectionType') != 'smart' or config.get('sound') != 'TV' or config.get('action') not in KEYS:
                return 'Direct Android TV supports volume up and down.'
            continue
        if (config.get('connectionType') == 'smart' or config.get('entityId')) and str(config.get('sound','')).lower() != 'pc':
            try:
                action_service_data(config.get('entityId', ''), config.get('action', ''))
            except ValueError as error:
                return str(error)
    first, second = _find_duplicate_gesture_hand(configs)
    if first and second:
        gesture = second.get("gesture", "")
        hand = second.get("hand", "")
        return f"Duplicate gesture+hand mapping is not allowed: {gesture} / {hand}"

    invalid_gesture, invalid_hands = _find_invalid_hand_combination(configs)
    if invalid_gesture and invalid_hands:
        return (
            "Invalid hand combination for gesture "
            f"'{invalid_gesture}': Both Hands cannot coexist with Left/Right Hand mappings"
        )

    return None
