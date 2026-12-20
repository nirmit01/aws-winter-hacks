"""AWS Lambda entry point (API Gateway HTTP API, payload v2) + EventBridge schedule."""
import base64
import hmac
import json
import os
import re

import logic
from logic import ApiError
from store import get_store

MAX_BODY = 20_000


def _resp(status, body):
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json", "cache-control": "no-store"},
        "body": json.dumps(body),
    }


def _org_ok(headers):
    key = os.environ.get("ORGANIZER_KEY", "")
    given = headers.get("x-organizer-key", "")
    return bool(key) and hmac.compare_digest(key.encode(), given.encode())


# ---- route handlers: each takes (store, params, body) ---------------------------------------
def h_health(s, p, b):
    return {"ok": True}


def h_public_drives(s, p, b):
    return {"drives": logic.list_public(s)}


def h_public_drive(s, p, b):
    return logic.public_view(s, logic.get_drive(s, p["id"]))


def h_pledge(s, p, b):
    return logic.add_pledge(s, p["id"], b)


def h_join(s, p, b):
    return logic.join_pool(s, b)


def h_confirm_get(s, p, b):
    return logic.confirm_get(s, p["token"])


def h_confirm_post(s, p, b):
    return logic.confirm_post(s, p["token"], b.get("action"))


def h_org_ping(s, p, b):
    return {"ok": True}


def h_org_list(s, p, b):
    return {"drives": logic.list_org(s)}


def h_org_create(s, p, b):
    return {"drive": logic.create_drive(s, b)}


def h_org_detail(s, p, b):
    return logic.org_detail(s, p["id"])


def h_org_approve(s, p, b):
    return logic.approve(s, p["id"])


def h_org_dismiss(s, p, b):
    return logic.dismiss(s, p["id"])


def h_org_check(s, p, b):
    return logic.run_check(s)


def h_org_demo_get(s, p, b):
    return logic.get_demo(s)


def h_org_demo_set(s, p, b):
    return logic.set_demo(s, bool(b.get("enabled")))


def h_org_seed(s, p, b):
    return logic.seed_demo(s)


ID = r"(?P<id>[\w-]{1,40})"
TOKEN = r"(?P<token>[\w-]{1,64})"
ROUTES = [  # (method, pattern, handler, needs_organizer_key)
    ("GET", r"^/health$", h_health, False),
    ("GET", r"^/drives$", h_public_drives, False),
    ("GET", rf"^/drives/{ID}$", h_public_drive, False),
    ("POST", rf"^/drives/{ID}/pledge$", h_pledge, False),
    ("POST", r"^/donors$", h_join, False),
    ("GET", rf"^/confirm/{TOKEN}$", h_confirm_get, False),
    ("POST", rf"^/confirm/{TOKEN}$", h_confirm_post, False),
    ("GET", r"^/org/ping$", h_org_ping, True),
    ("GET", r"^/org/drives$", h_org_list, True),
    ("POST", r"^/org/drives$", h_org_create, True),
    ("GET", rf"^/org/drives/{ID}$", h_org_detail, True),
    ("POST", rf"^/org/drives/{ID}/approve$", h_org_approve, True),
    ("POST", rf"^/org/drives/{ID}/dismiss$", h_org_dismiss, True),
    ("POST", r"^/org/check$", h_org_check, True),
    ("GET", r"^/org/demo$", h_org_demo_get, True),
    ("POST", r"^/org/demo$", h_org_demo_set, True),
    ("POST", r"^/org/demo/seed$", h_org_seed, True),
]


def handler(event, context=None):
    store = get_store()

    # EventBridge schedule -> run the forecast check for every drive
    if event.get("source") == "aws.events" or event.get("detail-type") == "Scheduled Event":
        out = logic.run_check(store)
        print("scheduled check:", json.dumps(out))
        return out

    try:
        method = event["requestContext"]["http"]["method"].upper()
        path = event.get("rawPath", "/").rstrip("/") or "/"
        headers = {k.lower(): v for k, v in (event.get("headers") or {}).items()}
        raw = event.get("body") or ""
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode("utf-8", "replace")
        if len(raw) > MAX_BODY:
            return _resp(413, {"error": "Request too large"})
        try:
            body = json.loads(raw) if raw else {}
        except ValueError:
            return _resp(400, {"error": "Body must be valid JSON"})
        if not isinstance(body, dict):
            return _resp(400, {"error": "Body must be a JSON object"})

        for m, pattern, fn, needs_key in ROUTES:
            if m != method:
                continue
            match = re.match(pattern, path)
            if not match:
                continue
            if needs_key and not _org_ok(headers):
                return _resp(401, {"error": "Organizer passcode required"})
            return _resp(200, fn(store, match.groupdict(), body))
        return _resp(404, {"error": "Not found"})
    except ApiError as e:
        return _resp(e.status, {"error": e.message})
    except Exception as e:  # never leak internals to clients
        print("unhandled error:", repr(e))
        return _resp(500, {"error": "Internal error"})
