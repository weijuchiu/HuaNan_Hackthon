"""Score documented cancellation paths independently of transaction risk."""

from unicodedata import normalize

CANCELLATION_RUBRIC = {
    "version": 1,
    "max_score": 100,
    "steps": {"included": 2, "per_additional": 5, "max_points": 30},
    "method_points": {"self_service": 0, "written_contact": 25, "phone": 45, "in_person": 55},
    "reason_prompt": 10,
    "advance_deadline": 5,
    "levels": {"low": 0, "moderate": 15, "high": 45},
}

PAYMENT_CHANNELS = {
    "apple": "app_store", "app store": "app_store", "apple app store": "app_store",
    "app_store": "app_store", "apple.com/bill": "app_store", "itunes.com/bill": "app_store",
    "google play": "google_play", "google_play": "google_play",
}

CHANNEL_GUIDANCE = {
    "website": {"note": "先確認收據由商家直接開立，再從商家帳戶的方案或帳單頁辦理。"},
    "app_store": {"entry_url": "https://apps.apple.com/account/subscriptions", "entry_label": "開啟 Apple 訂閱管理",
                  "note": "限 Apple 收據列出的訂閱。只有使用 Apple Pay 付款時，請先確認實際收費方。"},
    "google_play": {"entry_url": "https://play.google.com/store/account/subscriptions",
                    "entry_label": "開啟 Google Play 訂閱管理",
                    "note": "請用收據上的 Google 帳戶找訂閱。限由 Google Play 收費的方案。"},
    "carrier": {"note": "先到電信帳單的加值服務或代收明細核對方案與業者，再從該業者的會員中心或客服辦理。"},
}


def _match_key(name):
    return " ".join(normalize("NFKC", name).casefold().split())


def _known_paths(service, profiles, payment_channels, include_simulated):
    key = _match_key(service)
    candidates = next((paths for name, paths in profiles.items() if _match_key(name) == key), [])
    candidates = [path for path in candidates if include_simulated or not path.get("simulated")]
    covered = {path.get("channel", "website") for path in candidates}
    for channel, template in profiles.get("_channel_templates", {}).items():
        services = {_match_key(name) for name in template["services"]}
        if channel not in covered and (channel in payment_channels or key in services):
            candidates.append({**template["path"], "channel": channel})
    return candidates


def score_cancellation_paths(service, profiles, *, payment_channels=(), include_simulated=False):
    observed = {PAYMENT_CHANNELS.get(_match_key(channel)) for channel in payment_channels}
    observed.discard(None)
    rubric = CANCELLATION_RUBRIC
    step_rule = rubric["steps"]
    levels = rubric["levels"]
    paths = []
    for path in _known_paths(service, profiles, observed, include_simulated):
        cancellation_steps = len(path["steps"]) or None
        signup_steps = len(path.get("signup_steps", [])) or None
        cancellation_minimum = cancellation_steps is None or bool(path.get("minimum_steps"))
        signup_minimum = bool(path.get("signup_minimum_steps"))
        difference = None
        if cancellation_steps is not None and signup_steps is not None and not (cancellation_minimum or signup_minimum):
            difference = cancellation_steps - signup_steps
        factors = {
            "steps": min(step_rule["max_points"],
                         step_rule["per_additional"] * max(0, (cancellation_steps or 0) - step_rule["included"])),
            "method": rubric["method_points"][path["method"]],
            "reason_prompt": rubric["reason_prompt"] if path.get("reason_prompt") else 0,
            "advance_deadline": rubric["advance_deadline"] if path.get("advance_deadline") else 0,
        }
        points = min(rubric["max_score"], sum(factors.values()))
        level = "high" if points >= levels["high"] else "moderate" if points >= levels["moderate"] else "low"
        paths.append({**path, "channel": path.get("channel", "website"),
                      "signup_step_count": signup_steps, "cancellation_step_count": cancellation_steps,
                      "minimum_steps": cancellation_minimum,
                      "step_difference": difference, "score": points, "factors": factors, "level": level})
    return {"status": "documented" if paths else "unverified", "paths": paths, "channel_guidance": CHANNEL_GUIDANCE,
            "observed_channels": sorted(observed), "rubric_version": rubric["version"]}
