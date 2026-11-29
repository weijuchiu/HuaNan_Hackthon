"""Session-only, read-only Gmail access for the desktop prototype."""

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.cookies import CookieError, SimpleCookie
from urllib.parse import urlencode
from urllib.request import Request, urlopen


SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
MAIL_COOKIE = "subscription_mail"
MAX_MESSAGES = 20
MATCH_TERMS = ('"訂閱" "自動扣款" "續約" "續訂" "subscribe" "subscription" '
               '"auto renewal" "recurring payment" "membership renewal"')
PENDING = {}
SESSIONS = {}
LOCK = threading.Lock()


def oauth_settings():
    return (os.environ.get("SUBSIGHT_GMAIL_CLIENT_ID"), os.environ.get("SUBSIGHT_GMAIL_CLIENT_SECRET"))


def browser_session(cookie):
    try:
        value = SimpleCookie(cookie or "").get(MAIL_COOKIE)
    except (ValueError, CookieError):
        return None
    return value.value if value and re.fullmatch(r"[A-Za-z0-9_-]{32,64}", value.value) else None


def _prune(now):
    for table in (PENDING, SESSIONS):
        for key in list(table):
            if table[key][-1] <= now:
                del table[key]


def gmail_token(session):
    with LOCK:
        _prune(time.monotonic())
        entry = SESSIONS.get(session)
    return entry[0] if entry else None


def begin_gmail(redirect):
    client_id, client_secret = oauth_settings()
    if not client_id or not client_secret:
        raise ValueError("本機尚未設定 Gmail OAuth。")
    state, key, verifier = (secrets.token_urlsafe(48) for _ in range(3))
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    with LOCK:
        now = time.monotonic()
        _prune(now)
        PENDING[key] = (state, verifier, redirect, now + 300)
    params = {"client_id": client_id, "redirect_uri": redirect, "response_type": "code",
              "scope": SCOPE, "state": state, "code_challenge": challenge, "code_challenge_method": "S256"}
    return key, "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(params)


def _json_request(url, *, token=None, form=None):
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = urlencode(form).encode() if form else None
    with urlopen(Request(url, data=body, headers=headers), timeout=8) as response:
        data = response.read(1_000_001)
    if len(data) > 1_000_000:
        raise ValueError("郵件服務回傳的資料超過讀取上限。")
    return json.loads(data)


def finish_gmail(session, state, code):
    if not re.fullmatch(r"[A-Za-z0-9_-]{64}", state):
        raise ValueError("授權已過期或無效。")
    with LOCK:
        _prune(time.monotonic())
        pending = PENDING.get(session)
        if not pending or pending[0] is None or not secrets.compare_digest(state, pending[0]):
            raise ValueError("授權已過期或無效。")
        _, verifier, redirect, expires = pending
        PENDING[session] = (None, None, redirect, expires)
    client_id, client_secret = oauth_settings()
    result = _json_request("https://oauth2.googleapis.com/token", form={
        "code": code, "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": redirect, "grant_type": "authorization_code", "code_verifier": verifier,
    })
    token = result.get("access_token")
    if not token or SCOPE not in result.get("scope", "").split():
        raise ValueError("未取得 Gmail 唯讀授權。")
    with LOCK:
        if PENDING.pop(session, None) is None:
            raise ValueError("連線已中斷。")
        SESSIONS[session] = (token, time.monotonic() + min(int(result.get("expires_in", 3600)), 3600))


def forget_gmail(session):
    with LOCK:
        SESSIONS.pop(session, None)
        PENDING.pop(session, None)


def search_gmail(token, days):
    query = f"newer_than:{days}d {{{MATCH_TERMS}}}"
    root = "https://gmail.googleapis.com/gmail/v1/users/me/messages"
    listing = _json_request(root + "?" + urlencode({"q": query, "maxResults": MAX_MESSAGES}), token=token)
    ids = [item.get("id") for item in listing.get("messages", [])[:MAX_MESSAGES]]

    def message(identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,120}", identifier):
            return None
        params = urlencode([("format", "metadata"), ("metadataHeaders", "Subject"), ("metadataHeaders", "Date"),
                            ("fields", "snippet,payload(headers)")])
        try:
            item = _json_request(f"{root}/{identifier}?{params}", token=token)
        except (OSError, ValueError):
            return None
        headers = {row["name"].lower(): row["value"] for row in item.get("payload", {}).get("headers", [])}
        return {"subject": headers.get("subject", "")[:250], "date": headers.get("date", "")[:100],
                "snippet": item.get("snippet", "")[:500]}

    with ThreadPoolExecutor(max_workers=4) as workers:
        messages = [item for item in workers.map(message, ids) if item is not None]
    return {"messages": messages, "more": bool(listing.get("nextPageToken")), "failed": len(ids) - len(messages)}
