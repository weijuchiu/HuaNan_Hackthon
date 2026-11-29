"""Score documented cancellation paths independently of transaction risk."""

METHOD_POINTS = {"self_service": 0, "written_contact": 25, "phone": 45, "in_person": 55}
CHANNEL_GUIDANCE = {
    "website": {"note": "先確認收據由商家直接開立，再從商家帳戶的方案或帳單頁辦理。"},
    "app_store": {"entry_url": "https://apps.apple.com/account/subscriptions", "entry_label": "開啟 Apple 訂閱管理",
                  "note": "限 Apple 收據列出的訂閱。只有使用 Apple Pay 付款時，請先確認實際收費方。"},
    "carrier": {"note": "先到電信帳單的加值服務或代收明細核對方案與業者，再從該業者的會員中心或客服辦理。"},
}


def score_cancellation_paths(service, profiles, *, include_simulated=False):
    paths = []
    for path in profiles.get(service, []):
        if path.get("simulated") and not include_simulated:
            continue
        cancellation_steps = len(path["steps"]) or None
        signup_steps = len(path.get("signup_steps", [])) or None
        cancellation_minimum = bool(path.get("minimum_steps"))
        signup_minimum = bool(path.get("signup_minimum_steps"))
        difference = None
        if cancellation_steps is not None and signup_steps is not None and not (cancellation_minimum or signup_minimum):
            difference = cancellation_steps - signup_steps
        factors = {
            "steps": min(30, 5 * max(0, (cancellation_steps or 0) - 2)),
            "method": METHOD_POINTS[path["method"]],
            "reason_prompt": 10 if path.get("reason_prompt") else 0,
            "advance_deadline": 5 if path.get("advance_deadline") else 0,
        }
        points = sum(factors.values())
        paths.append({**path, "channel": path.get("channel", "website"),
                      "signup_step_count": signup_steps, "cancellation_step_count": cancellation_steps,
                      "step_difference": difference, "score": points, "factors": factors,
                      "level": "high" if points >= 45 else "moderate" if points >= 15 else "low"})
    return {"status": "documented" if paths else "unverified", "paths": paths, "channel_guidance": CHANNEL_GUIDANCE}
