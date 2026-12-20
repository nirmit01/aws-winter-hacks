"""Cold-wave / fog risk scoring and alternative-slot suggestions.

Data source: Open-Meteo (free, no API key): hourly temperature_2m + visibility.
The thresholds below are simple, adjustable heuristics -- NOT official IMD definitions.
"""
import datetime as dt
import json
import urllib.parse
import urllib.request

HIGH, MEDIUM, LOW = "HIGH", "MEDIUM", "LOW"
_RANK = {LOW: 0, MEDIUM: 1, HIGH: 2}

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


def _get_json(url, params, timeout=8):
    with urllib.request.urlopen(url + "?" + urllib.parse.urlencode(params), timeout=timeout) as r:
        return json.loads(r.read().decode())


def geocode(city):
    """City name -> {"lat","lon"} or None."""
    try:
        d = _get_json(GEO_URL, {"name": city, "count": 1, "countryCode": "IN", "language": "en"})
        res = (d.get("results") or [None])[0]
        if res:
            return {"lat": res["latitude"], "lon": res["longitude"]}
    except Exception as e:  # network down, etc.
        print("geocode failed:", e)
    return None


def fetch_forecast(lat, lon):
    """-> {"YYYY-MM-DD": {hour:int -> {"temp": C, "vis": metres}}}"""
    d = _get_json(
        FORECAST_URL,
        {
            "latitude": lat,
            "longitude": lon,
            "hourly": "temperature_2m,visibility",
            "timezone": "Asia/Kolkata",
            "forecast_days": 16,
        },
    )
    h = d["hourly"]
    out = {}
    for t, temp, vis in zip(h["time"], h["temperature_2m"], h["visibility"]):
        day, hour = t.split("T")
        out.setdefault(day, {})[int(hour[:2])] = {"temp": temp, "vis": vis}
    return out


def temp_points(t):
    if t is None:
        return 0
    return 3 if t <= 3 else 2 if t <= 6 else 1 if t <= 9 else 0


def fog_points(v):
    if v is None:
        return 0
    return 3 if v < 200 else 2 if v < 500 else 1 if v < 1000 else 0


def score_window(day, start_h, end_h, travel=2):
    """Score the drive window plus `travel` hours before it (donors travel in the cold)."""
    hrs = [h for h in range(max(0, start_h - travel), end_h) if h in day]
    if not hrs:
        return None
    temps = [day[h]["temp"] for h in hrs if day[h].get("temp") is not None]
    viss = [day[h]["vis"] for h in hrs if day[h].get("vis") is not None]
    min_t = min(temps) if temps else None
    min_v = min(viss) if viss else None
    tp, fp = temp_points(min_t), fog_points(min_v)
    score = tp + fp
    level = HIGH if score >= 3 else MEDIUM if score == 2 else LOW
    reasons = []
    if tp >= 2:
        reasons.append(f"cold-wave risk (min {min_t:.0f}°C)")
    elif tp == 1:
        reasons.append(f"cold morning (min {min_t:.0f}°C)")
    if fp >= 2:
        reasons.append(f"dense fog (visibility ~{min_v:.0f} m)")
    elif fp == 1:
        reasons.append(f"reduced visibility (~{min_v:.0f} m)")
    return {"level": level, "score": score, "min_temp": min_t, "min_vis": min_v, "reasons": reasons}


def demo_day():
    """Synthetic foggy cold morning that clears by late morning (used by Demo mode)."""
    temp = lambda h: 3 if h <= 7 else 4 if h == 8 else 6 if h == 9 else 8 if h == 10 else 10
    vis = lambda h: 150 if h <= 8 else 400 if h == 9 else 1500 if h == 10 else 5000
    return {h: {"temp": temp(h), "vis": vis(h)} for h in range(24)}


def _fmt(h):
    return f"{h:02d}:00"


def suggest_alternative(forecast, drive, current_level):
    """Cheapest fix first: shift slot same day -> move day -> indoor/heated venue."""
    d, s, e = drive["date"], drive["start_h"], drive["end_h"]
    dur = e - s
    day = forecast.get(d, {})

    best = None
    for ns in range(9, 15):
        ne = ns + dur
        if ne > 18 or ns == s:
            continue
        r = score_window(day, ns, ne)
        if r is None:
            continue
        key = (_RANK[r["level"]], abs(ns - s))
        if best is None or key < best[0]:
            best = (key, ns, ne, r)
    if best and best[3]["level"] != HIGH and _RANK[best[3]["level"]] < _RANK[current_level]:
        _, ns, ne, r = best
        return {
            "type": "shift_slot",
            "date": d,
            "start_h": ns,
            "end_h": ne,
            "expected_level": r["level"],
            "summary": f"Shift the drive to {_fmt(ns)}-{_fmt(ne)} on the same day, after the fog lifts "
            f"(forecast risk then: {r['level'].lower()}).",
        }

    base = dt.date.fromisoformat(d)
    cands = []
    for k in range(1, 4):
        nd = (base + dt.timedelta(days=k)).isoformat()
        r = score_window(forecast.get(nd, {}), s, e)
        if r and r["level"] != HIGH and _RANK[r["level"]] < _RANK[current_level]:
            cands.append((_RANK[r["level"]], k, nd, r))
    if cands:
        cands.sort(key=lambda c: (c[0], c[1]))
        _, _, nd, r = cands[0]
        return {
            "type": "move_day",
            "date": nd,
            "start_h": s,
            "end_h": e,
            "expected_level": r["level"],
            "summary": f"Move the drive to {nd}, same hours (forecast risk: {r['level'].lower()}).",
        }

    return {
        "type": "indoor",
        "date": d,
        "start_h": s,
        "end_h": e,
        "expected_level": current_level,
        "summary": "No safer slot found nearby. Hold the drive in a heated indoor venue "
        "(hospital blood centre or community hall) and arrange morning transport for donors.",
    }


def evaluate_drive(drive, demo=False, fetch=fetch_forecast):
    """-> (risk dict, forecast dict). Never raises; unknown forecast counts as LOW with a note."""
    s, e = drive["start_h"], drive["end_h"]
    if demo:
        forecast = {drive["date"]: demo_day()}
        r = score_window(forecast[drive["date"]], s, e)
        r["source"] = "demo"
        return r, forecast
    try:
        if drive.get("lat") is None or drive.get("lon") is None:
            raise ValueError("drive has no coordinates")
        forecast = fetch(drive["lat"], drive["lon"])
    except Exception as ex:
        print("forecast unavailable:", ex)
        return {"level": LOW, "score": 0, "min_temp": None, "min_vis": None,
                "reasons": ["forecast unavailable"], "source": "none"}, {}
    r = score_window(forecast.get(drive["date"], {}), s, e)
    if r is None:
        return {"level": LOW, "score": 0, "min_temp": None, "min_vis": None,
                "reasons": ["forecast not available for this date yet"], "source": "none"}, forecast
    r["source"] = "open-meteo"
    return r, forecast
