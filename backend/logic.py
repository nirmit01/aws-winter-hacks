"""Business logic for Winter Blood Guard. Storage-agnostic and unit-testable.

Anti-churn rules (the "we recommend, we don't reshuffle" principle):
  * Forecast is checked twice a day, but nothing changes unless risk is HIGH on two checks in a row.
  * Suggestions are only created 3-5 days before a drive. Beyond 5 days: "watch" only.
  * Within 2 days of the drive the plan is locked: no more suggestions.
  * The organizer must approve any change. At most ONE reschedule per drive.
  * A donor is nudged at most once per drive per day.
"""
import datetime as dt
import os
import re
import secrets
import uuid

import notify
import risk

BLOOD_GROUPS = ["O+", "O-", "A+", "A-", "B+", "B-", "AB+", "AB-"]
ELIGIBILITY_DAYS = int(os.environ.get("ELIGIBILITY_DAYS", "120"))  # placeholder: set per your blood bank's rules
MAX_NUDGES = int(os.environ.get("MAX_NUDGES_PER_APPROVAL", "40"))
FRONTEND_URL = os.environ.get("FRONTEND_URL", "http://localhost:8080").rstrip("/")
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))

PHONE = re.compile(r"^(\+?91)?[6-9]\d{9}$")
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class ApiError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status, self.message = status, message


def today_ist():
    return dt.datetime.now(IST).date()


def now_iso():
    return dt.datetime.now(IST).isoformat(timespec="seconds")


def _id(prefix):
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


# ---------------------------------------------------------------- validation
def _text(v, lo, hi, label):
    v = v.strip() if isinstance(v, str) else ""
    if not lo <= len(v) <= hi:
        raise ApiError(400, f"{label} must be {lo}-{hi} characters")
    return v


def _group(v):
    if v not in BLOOD_GROUPS:
        raise ApiError(400, "Invalid blood group")
    return v


def _contact(v):
    v = _text(v, 5, 80, "Contact")
    if not (EMAIL.match(v) or PHONE.match(re.sub(r"[\s-]", "", v))):
        raise ApiError(400, "Contact must be a valid email or 10-digit Indian mobile number")
    return v


def norm_contact(c):
    c = c.strip().lower()
    return c if "@" in c else re.sub(r"\D", "", c)[-10:]


def _lang(v):
    return v if v in ("en", "hi") else "en"


def _same_city(a, b):
    return (a or "").strip().lower() == (b or "").strip().lower()


# ---------------------------------------------------------------- demo mode
def get_demo(store):
    return store.get("SETTINGS", "demo") or {"enabled": False}


def set_demo(store, enabled):
    store.put({"pk": "SETTINGS", "sk": "demo", "enabled": bool(enabled)})
    return {"enabled": bool(enabled)}


# ---------------------------------------------------------------- drives
def create_drive(store, data, today=None):
    today = today or today_ist()
    title = _text(data.get("title"), 3, 100, "Title")
    organizer = _text(data.get("organizer"), 2, 80, "Organizer")
    city = _text(data.get("city"), 2, 60, "City")
    venue = _text(data.get("venue"), 3, 120, "Venue")
    try:
        date = dt.date.fromisoformat(str(data.get("date", "")))
    except ValueError:
        raise ApiError(400, "Invalid date")
    if date < today:
        raise ApiError(400, "Date must be today or later")
    try:
        s, e = int(data.get("start_h")), int(data.get("end_h"))
    except (TypeError, ValueError):
        raise ApiError(400, "Invalid start/end time")
    if not (6 <= s < e <= 20) or e - s < 2:
        raise ApiError(400, "Drive must run at least 2 hours between 06:00 and 20:00")
    raw = data.get("targets") or {}
    targets = {}
    for g in BLOOD_GROUPS:
        try:
            n = int(raw.get(g) or 0)
        except (TypeError, ValueError):
            raise ApiError(400, "Targets must be numbers")
        if not 0 <= n <= 500:
            raise ApiError(400, "Targets must be between 0 and 500")
        targets[g] = n
    if sum(targets.values()) == 0:
        raise ApiError(400, "Set a target for at least one blood group")

    lat, lon = data.get("lat"), data.get("lon")
    if lat is None or lon is None:
        geo = risk.geocode(city) or {}
        lat, lon = geo.get("lat"), geo.get("lon")

    did = _id("d")
    drive = {
        "pk": "DRIVE", "sk": did, "id": did, "title": title, "organizer": organizer, "city": city,
        "venue": venue, "date": date.isoformat(), "start_h": s, "end_h": e, "targets": targets,
        "lat": lat, "lon": lon, "status": "watch", "locked": False, "risk_history": [],
        "last_risk": None, "suggestion": None, "plan_changes": 0, "original": None, "notice": "",
        "demo": bool(data.get("demo")), "created_at": now_iso(),
    }
    store.put(drive)
    return drive


def get_drive(store, did):
    d = store.get("DRIVE", did)
    if not d:
        raise ApiError(404, "Drive not found")
    return d


def group_counts(pledges):
    out = {g: {"committed": 0, "invited": 0} for g in BLOOD_GROUPS}
    for p in pledges:
        if p["status"] in ("pledged", "confirmed"):
            out[p["blood_group"]]["committed"] += 1
        elif p["status"] == "invited":
            out[p["blood_group"]]["invited"] += 1
    return out


def drive_stats(store, drive):
    counts = group_counts(store.query(f"PLEDGE#{drive['id']}"))
    return {
        "groups": {g: {"target": drive["targets"][g], **counts[g]} for g in BLOOD_GROUPS},
        "target_total": sum(drive["targets"].values()),
        "committed_total": sum(c["committed"] for c in counts.values()),
    }


def public_view(store, drive):
    st = drive_stats(store, drive)
    keys = ("id", "title", "organizer", "city", "venue", "date", "start_h", "end_h", "notice", "locked", "demo")
    out = {k: drive.get(k) for k in keys}
    out.update(targets=drive["targets"], stats=st)
    return out


def list_public(store, today=None):
    today = (today or today_ist()).isoformat()
    ds = [d for d in store.query("DRIVE") if d["date"] >= today]
    ds.sort(key=lambda d: d["date"])
    return [public_view(store, d) for d in ds]


def list_org(store):
    ds = sorted(store.query("DRIVE"), key=lambda d: d["date"])
    out = []
    for d in ds:
        d = dict(d)
        d["stats"] = drive_stats(store, d)
        out.append(d)
    return out


def org_detail(store, did):
    d = dict(get_drive(store, did))
    d["stats"] = drive_stats(store, d)
    pledges = sorted(store.query(f"PLEDGE#{did}"), key=lambda p: p.get("created_at", ""))
    d["pledges"] = [{k: p.get(k) for k in ("id", "name", "contact", "blood_group", "home_city", "status", "language")}
                    for p in pledges]
    nudges = sorted(store.query(f"NUDGE#{did}"), key=lambda n: n["at"], reverse=True)
    for n in nudges:
        n["audio_url"] = notify.audio_url(n.get("audio_key"))
    d["nudges"] = nudges
    return d


# ---------------------------------------------------------------- risk check
def process_drive(store, drive, today, demo, fetch):
    days_left = (dt.date.fromisoformat(drive["date"]) - today).days
    if days_left < 0:
        drive["status"] = "past"
        store.put(drive)
        return {"id": drive["id"], "status": "past"}
    if days_left <= 2:
        drive["locked"] = True
        drive["status"] = "locked"
        s = drive.get("suggestion")
        if s and s["state"] == "pending":
            s["state"] = "expired"
        store.put(drive)
        return {"id": drive["id"], "status": "locked"}

    r, forecast = risk.evaluate_drive(drive, demo=demo, fetch=fetch)
    entry = {"at": now_iso(), **r}
    drive["last_risk"] = entry
    hist = (drive.get("risk_history") or []) + [entry]
    drive["risk_history"] = hist[-6:]
    last2 = [h["level"] for h in hist[-2:]]
    both_high = len(last2) == 2 and all(x == risk.HIGH for x in last2)
    both_safe = len(last2) == 2 and all(x != risk.HIGH for x in last2)

    if days_left > 5:
        drive["status"] = "watch"
    elif both_high:
        drive["status"] = "at_risk"
        s = drive.get("suggestion")
        if drive.get("plan_changes", 0) < 1 and (s is None or s["state"] == "withdrawn"):
            alt = risk.suggest_alternative(forecast, drive, r["level"])
            drive["suggestion"] = {
                "id": _id("s"), "state": "pending", "created_at": now_iso(),
                "reason": ", ".join(r["reasons"]) or "weather risk", **alt,
            }
    elif both_safe and drive["status"] == "at_risk":
        drive["status"] = "clear"
        s = drive.get("suggestion")
        if s and s["state"] == "pending":
            s["state"] = "withdrawn"
    elif drive["status"] != "at_risk":
        drive["status"] = "monitoring"
    store.put(drive)
    return {"id": drive["id"], "status": drive["status"], "level": r["level"]}


def run_check(store, today=None, fetch=None):
    today = today or today_ist()
    demo = get_demo(store)["enabled"]
    base_fetch = fetch or risk.fetch_forecast
    cache = {}

    def cached(lat, lon):
        k = (round(lat, 2), round(lon, 2))
        if k not in cache:
            cache[k] = base_fetch(lat, lon)
        return cache[k]

    results = [process_drive(store, d, today, demo, cached) for d in store.query("DRIVE")]
    return {"checked": len(results), "demo": demo, "drives": results}


# ---------------------------------------------------------------- approve / dismiss / recall
def dismiss(store, did):
    d = get_drive(store, did)
    s = d.get("suggestion")
    if not s or s["state"] != "pending":
        raise ApiError(409, "No pending suggestion")
    s["state"] = "dismissed"
    store.put(d)
    return {"ok": True}


def approve(store, did, today=None):
    today = today or today_ist()
    d = get_drive(store, did)
    s = d.get("suggestion")
    if not s or s["state"] != "pending":
        raise ApiError(409, "No pending suggestion")
    if d.get("locked"):
        raise ApiError(409, "Plan is locked (drive is within 2 days)")
    d["original"] = {k: d[k] for k in ("date", "start_h", "end_h", "venue")}
    if s["type"] in ("shift_slot", "move_day"):
        d["date"], d["start_h"], d["end_h"] = s["date"], s["start_h"], s["end_h"]
    else:
        d["venue"] = d["venue"] + " (move indoors)"
    d["notice"] = "Plan updated: " + s["summary"]
    s["state"] = "approved"
    s["approved_at"] = now_iso()
    d["plan_changes"] = d.get("plan_changes", 0) + 1
    d["status"] = "replanned"
    d["risk_history"] = []
    store.put(d)
    result = recall(store, d, today, s.get("reason", "weather risk"))
    return {"ok": True, **result}


def _eligible(donor, today):
    ld = donor.get("last_donation")
    if not ld:
        return True
    try:
        return (today - dt.date.fromisoformat(ld)).days >= ELIGIBILITY_DAYS
    except ValueError:
        return True


def _new_pledge(store, drive, name, contact, bg, city, lang, status):
    p = {
        "pk": f"PLEDGE#{drive['id']}", "sk": _id("p"), "name": name, "contact": contact, "blood_group": bg,
        "home_city": city, "language": lang, "status": status, "token": secrets.token_urlsafe(9),
        "created_at": now_iso(),
    }
    p["id"] = p["sk"]
    store.put(p)
    store.put({"pk": "TOKEN", "sk": p["token"], "drive_id": drive["id"], "pledge_id": p["id"]})
    return p


def _nudge(store, drive, p, kind, today):
    nk = f"{p['id']}#{today.isoformat()}"
    if store.get(f"NUDGE#{drive['id']}", nk):
        return None  # one nudge per donor per drive per day
    lang = p.get("language", "en")
    ctx = {"name": p["name"], "city": drive["city"], "date": drive["date"], "start_h": drive["start_h"],
           "end_h": drive["end_h"], "venue": drive["venue"], "blood_group": p["blood_group"]}
    text, how = notify.draft_message(kind, ctx, lang)
    audio_key = notify.make_audio(p["token"], text, lang)
    link = f"{FRONTEND_URL}/#/confirm/{p['token']}"
    channel = notify.deliver(p["contact"], "Blood donation drive update", f"{text}\n\nConfirm here: {link}")
    p["message"], p["audio_key"], p["nudged_at"] = text, audio_key, now_iso()
    store.put(p)
    item = {"pk": f"NUDGE#{drive['id']}", "sk": nk, "name": p["name"], "blood_group": p["blood_group"],
            "kind": kind, "text": text, "lang": lang, "channel": channel, "drafted_by": how,
            "audio_key": audio_key, "link": link, "at": now_iso()}
    store.put(item)
    return item


def recall(store, drive, today, reason):
    did = drive["id"]
    pledges = store.query(f"PLEDGE#{did}")
    counts = group_counts(pledges)
    have = {norm_contact(p["contact"]) for p in pledges}
    queue = [(p, "replan") for p in pledges if p["status"] in ("pledged", "confirmed")]

    donors = store.query("DONOR")
    for g in BLOOD_GROUPS:
        gap = drive["targets"][g] - counts[g]["committed"]
        if gap <= 0:
            continue
        cands = [x for x in donors if x["blood_group"] == g and _same_city(x["home_city"], drive["city"])
                 and _eligible(x, today) and norm_contact(x["contact"]) not in have]
        cands.sort(key=lambda x: x.get("last_donation") or "")  # longest since last donation first
        for x in cands[: gap * 3]:  # invite ~3x the gap; not everyone replies
            p = _new_pledge(store, drive, x["name"], x["contact"], g, x["home_city"], x.get("language", "en"), "invited")
            have.add(norm_contact(x["contact"]))
            queue.append((p, "recall"))

    sent = []
    for p, kind in queue[:MAX_NUDGES]:
        n = _nudge(store, drive, p, kind, today)
        if n:
            sent.append(n)
    notify.digest(
        f"Blood Guard: {len(sent)} donors nudged - {drive['title']}",
        [f"{n['name']} ({n['blood_group']}, {n['kind']}, via {n['channel']})\n{n['text']}\nConfirm link: {n['link']}"
         for n in sent],
    )
    return {"nudged": len(sent), "invited": sum(1 for _, k in queue if k == "recall"),
            "reconfirm": sum(1 for _, k in queue if k == "replan")}


# ---------------------------------------------------------------- donors & pledges
def _donor_fields(data):
    return (_text(data.get("name"), 2, 60, "Name"), _contact(data.get("contact")), _group(data.get("blood_group")),
            _text(data.get("home_city"), 2, 60, "Home city"), _lang(data.get("language")))


def _upsert_donor(store, name, contact, bg, city, lang, last_donation=None, demo=False):
    key = norm_contact(contact)
    ex = store.get("DONOR", key) or {}
    store.put({"pk": "DONOR", "sk": key, "name": name, "contact": contact, "blood_group": bg, "home_city": city,
               "language": lang, "last_donation": last_donation or ex.get("last_donation"),
               "demo": demo or ex.get("demo", False), "created_at": ex.get("created_at") or now_iso()})


def join_pool(store, data):
    name, contact, bg, city, lang = _donor_fields(data)
    ld = (data.get("last_donation") or "").strip() or None
    if ld:
        try:
            dt.date.fromisoformat(ld)
        except ValueError:
            raise ApiError(400, "Invalid last donation date")
    _upsert_donor(store, name, contact, bg, city, lang, ld)
    return {"ok": True}


def add_pledge(store, did, data, today=None):
    today = today or today_ist()
    d = get_drive(store, did)
    if d["date"] < today.isoformat():
        raise ApiError(409, "This drive has already happened")
    name, contact, bg, city, lang = _donor_fields(data)
    if any(norm_contact(p["contact"]) == norm_contact(contact) and p["status"] != "declined"
           for p in store.query(f"PLEDGE#{did}")):
        raise ApiError(409, "This contact has already pledged for this drive")
    p = _new_pledge(store, d, name, contact, bg, city, lang, "pledged")
    _upsert_donor(store, name, contact, bg, city, lang)
    return {"ok": True, "token": p["token"]}


def confirm_get(store, token):
    t = store.get("TOKEN", token)
    if not t:
        raise ApiError(404, "This link is not valid")
    p = store.get(f"PLEDGE#{t['drive_id']}", t["pledge_id"])
    d = get_drive(store, t["drive_id"])
    keys = ("id", "title", "organizer", "city", "venue", "date", "start_h", "end_h", "notice")
    return {"name": p["name"], "blood_group": p["blood_group"], "status": p["status"],
            "language": p.get("language", "en"), "message": p.get("message"),
            "audio_url": notify.audio_url(p.get("audio_key")), "drive": {k: d.get(k) for k in keys}}


def confirm_post(store, token, action, today=None):
    today = today or today_ist()
    t = store.get("TOKEN", token)
    if not t:
        raise ApiError(404, "This link is not valid")
    if action not in ("yes", "no"):
        raise ApiError(400, "Invalid action")
    d = get_drive(store, t["drive_id"])
    if d["date"] < today.isoformat():
        raise ApiError(409, "This drive has already happened")
    p = store.get(f"PLEDGE#{t['drive_id']}", t["pledge_id"])
    p["status"] = "confirmed" if action == "yes" else "declined"
    p["responded_at"] = now_iso()
    store.put(p)
    return {"ok": True, "status": p["status"]}


# ---------------------------------------------------------------- demo data
def seed_demo(store, today=None):
    today = today or today_ist()
    if any(d.get("demo") for d in store.query("DRIVE")):
        return {"seeded": False, "message": "Demo data already loaded"}
    plan = [
        ("Winter Blood Camp - University NSS", "NSS Unit, Delhi University", "Delhi", "North Campus Auditorium",
         28.6139, 77.2090, 4, {"O+": 12, "A+": 8, "B+": 8, "O-": 4, "AB+": 3}),
        ("Community Blood Drive - Rotary Centre", "Rotary Blood Bank", "Lucknow", "Rotary Hall, Gomti Nagar",
         26.8467, 80.9462, 9, {"O+": 10, "B+": 8, "A+": 6, "A-": 2}),
        ("Thalassemia Support Drive", "Thalassemia Care Society", "Patna", "Community Centre, Kankarbagh",
         25.5941, 85.1376, 14, {"B+": 10, "O+": 10, "A+": 6, "AB+": 2}),
    ]
    first = None
    for title, org, city, venue, lat, lon, days, targets in plan:
        d = create_drive(store, {
            "title": title, "organizer": org, "city": city, "venue": venue, "lat": lat, "lon": lon,
            "date": (today + dt.timedelta(days=days)).isoformat(), "start_h": 10, "end_h": 14,
            "targets": targets, "demo": True}, today)
        first = first or d
    names = ["Aarav", "Diya", "Vivaan", "Ananya", "Kabir", "Isha", "Reyansh", "Meera", "Arjun", "Saanvi",
             "Vihaan", "Kiara", "Aditya", "Riya", "Krish", "Tara"]
    groups = ["O+", "A+", "B+", "O+", "A+", "B+", "O-", "AB+", "O+", "A+", "B+", "O+", "A-", "B+", "O+", "A+"]
    for i, (n, g) in enumerate(zip(names, groups)):
        old = (today - dt.timedelta(days=150 + i * 7)).isoformat() if i % 3 else None
        _upsert_donor(store, f"{n} (demo)", f"demo{i + 1}@example.com", g, "Delhi" if i < 12 else "Lucknow",
                      "hi" if i % 2 == 0 else "en", old, demo=True)
    # a few existing pledges for the Delhi drive so the dashboard shows progress
    for i in range(5):
        _new_pledge(store, first, f"Pledged Donor {i + 1} (demo)", f"pledge{i + 1}@example.com",
                    ["O+", "A+", "B+", "O+", "A+"][i], "Delhi", "en", "pledged")
    return {"seeded": True, "message": "Loaded 3 demo drives and 16 demo donors"}
