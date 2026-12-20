"""Run:  python -m unittest discover -s tests -v   (no AWS or network needed)"""
import datetime as dt
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "backend"))
for k in ("TABLE_NAME", "USE_BEDROCK", "AUDIO_BUCKET", "SNS_TOPIC_ARN", "SES_SENDER"):
    os.environ.pop(k, None)
os.environ["ORGANIZER_KEY"] = "secret123"

import app  # noqa: E402
import logic  # noqa: E402
import risk  # noqa: E402
import store as st  # noqa: E402

TODAY = dt.date(2026, 12, 20)


def day(temp, vis):
    return {h: {"temp": temp, "vis": vis} for h in range(24)}


def foggy_fetch(lat, lon):
    return {(TODAY + dt.timedelta(days=k)).isoformat(): day(3, 100) for k in range(0, 8)}


def clear_fetch(lat, lon):
    return {(TODAY + dt.timedelta(days=k)).isoformat(): day(14, 10000) for k in range(0, 8)}


class Base(unittest.TestCase):
    def setUp(self):
        self.s = st.MemoryStore()

    def mk(self, days=4, **kw):
        data = dict(title="Test Drive", organizer="NSS Unit", city="Delhi", venue="Town Hall",
                    date=(TODAY + dt.timedelta(days=days)).isoformat(), start_h=10, end_h=14,
                    targets={"O+": 5, "A+": 3}, lat=28.6, lon=77.2)
        data.update(kw)
        return logic.create_drive(self.s, data, TODAY)

    def check(self, fetch, today=TODAY):
        return logic.run_check(self.s, today=today, fetch=fetch)

    def drive(self, did):
        return self.s.get("DRIVE", did)


class TestScoring(unittest.TestCase):
    def test_levels(self):
        self.assertEqual(risk.score_window(day(14, 10000), 10, 14)["level"], "LOW")
        self.assertEqual(risk.score_window(day(3, 10000), 10, 14)["level"], "HIGH")   # cold wave alone
        self.assertEqual(risk.score_window(day(14, 100), 10, 14)["level"], "HIGH")    # dense fog alone
        self.assertEqual(risk.score_window(day(8, 800), 10, 14)["level"], "MEDIUM")
        self.assertIsNone(risk.score_window({}, 10, 14))

    def test_demo_day_suggests_shift_after_fog_lifts(self):
        drive = {"date": "2026-12-24", "start_h": 10, "end_h": 14}
        fc = {drive["date"]: risk.demo_day()}
        self.assertEqual(risk.score_window(fc[drive["date"]], 10, 14)["level"], "HIGH")
        alt = risk.suggest_alternative(fc, drive, "HIGH")
        self.assertEqual(alt["type"], "shift_slot")
        self.assertEqual((alt["start_h"], alt["end_h"]), (12, 16))

    def test_falls_back_to_indoor(self):
        drive = {"date": "2026-12-24", "start_h": 10, "end_h": 14}
        fc = {"2026-12-24": day(3, 100)}
        self.assertEqual(risk.suggest_alternative(fc, drive, "HIGH")["type"], "indoor")


class TestAntiChurn(Base):
    def test_needs_two_consecutive_high_checks(self):
        d = self.mk(days=4)
        self.check(foggy_fetch)
        self.assertEqual(self.drive(d["id"])["status"], "monitoring")
        self.assertIsNone(self.drive(d["id"])["suggestion"])
        self.check(foggy_fetch)
        got = self.drive(d["id"])
        self.assertEqual(got["status"], "at_risk")
        self.assertEqual(got["suggestion"]["state"], "pending")

    def test_far_drive_is_watch_only(self):
        d = self.mk(days=9)
        self.check(foggy_fetch)
        self.check(foggy_fetch)
        got = self.drive(d["id"])
        self.assertEqual(got["status"], "watch")
        self.assertIsNone(got["suggestion"])

    def test_locked_within_two_days_and_pending_expires(self):
        d = self.mk(days=4)
        self.check(foggy_fetch)
        self.check(foggy_fetch)
        self.assertEqual(self.drive(d["id"])["suggestion"]["state"], "pending")
        self.check(foggy_fetch, today=TODAY + dt.timedelta(days=2))  # now 2 days left
        got = self.drive(d["id"])
        self.assertTrue(got["locked"])
        self.assertEqual(got["suggestion"]["state"], "expired")
        with self.assertRaises(logic.ApiError):
            logic.approve(self.s, d["id"], TODAY + dt.timedelta(days=2))

    def test_clears_after_two_safe_checks_and_withdraws_suggestion(self):
        d = self.mk(days=5)
        self.check(foggy_fetch)
        self.check(foggy_fetch)
        self.check(clear_fetch)
        self.assertEqual(self.drive(d["id"])["status"], "at_risk")  # one safe check is not enough
        self.check(clear_fetch)
        got = self.drive(d["id"])
        self.assertEqual(got["status"], "clear")
        self.assertEqual(got["suggestion"]["state"], "withdrawn")

    def test_demo_mode_flags_a_drive(self):
        d = self.mk(days=4)
        logic.set_demo(self.s, True)
        self.check(None)
        self.check(None)
        got = self.drive(d["id"])
        self.assertEqual(got["status"], "at_risk")
        self.assertEqual(got["last_risk"]["source"], "demo")


class TestRecallFlow(Base):
    def test_approve_recalls_donors_once_and_confirm_updates_turnout(self):
        d = self.mk(days=4, targets={"O+": 4, "A+": 2})
        logic.add_pledge(self.s, d["id"], dict(name="Asha", contact="asha@example.com", blood_group="O+",
                                               home_city="Delhi", language="en"), TODAY)
        # pool donors: two O+ in Delhi (eligible), one O+ in Pune (wrong city),
        # one O+ who donated 10 days ago (not eligible), two A+ in Delhi
        old = (TODAY - dt.timedelta(days=300)).isoformat()
        recent = (TODAY - dt.timedelta(days=10)).isoformat()
        for i, (bg, city, ld) in enumerate([("O+", "Delhi", old), ("O+", "delhi ", None), ("O+", "Pune", old),
                                           ("O+", "Delhi", recent), ("A+", "Delhi", old), ("A+", "Delhi", None)]):
            logic._upsert_donor(self.s, f"Donor{i}", f"donor{i}@example.com", bg, city, "hi", ld)

        logic.set_demo(self.s, True)
        self.check(None)
        self.check(None)
        res = logic.approve(self.s, d["id"], TODAY)
        self.assertEqual(res["reconfirm"], 1)   # Asha gets a 'plan changed' message
        self.assertEqual(res["invited"], 4)     # 2 O+ (Delhi, eligible) + 2 A+
        self.assertEqual(res["nudged"], 5)

        got = self.drive(d["id"])
        self.assertEqual((got["start_h"], got["end_h"]), (12, 16))  # fog lifted -> shifted
        self.assertEqual(got["original"]["start_h"], 10)
        self.assertEqual(got["plan_changes"], 1)

        # one nudge per donor per day: running recall again sends nothing new
        again = logic.recall(self.s, got, TODAY, "x")
        self.assertEqual(again["nudged"], 0)

        # an invited donor confirms via their token -> counts toward turnout
        invited = [p for p in self.s.query(f"PLEDGE#{d['id']}") if p["status"] == "invited"]
        info = logic.confirm_get(self.s, invited[0]["token"])
        self.assertIn("Donor", info["name"])
        self.assertTrue(info["message"])
        logic.confirm_post(self.s, invited[0]["token"], "yes", TODAY)
        stats = logic.drive_stats(self.s, got)
        self.assertEqual(stats["committed_total"], 2)

        # at most one reschedule: later high-risk checks do not create a second suggestion
        self.check(None)
        self.check(None)
        self.assertEqual(self.drive(d["id"])["suggestion"]["state"], "approved")

    def test_messages_both_languages_contain_facts(self):
        ctx = dict(name="Asha", city="Delhi", date="2026-12-24", start_h=12, end_h=16, venue="Hall", blood_group="O+")
        for lang in ("en", "hi"):
            for kind in ("recall", "replan"):
                text = notify_text(kind, ctx, lang)
                self.assertIn("Asha", text)
                self.assertIn("O+", text)


def notify_text(kind, ctx, lang):
    import notify
    return notify.draft_message(kind, ctx, lang)[0]


class TestValidationAndApi(Base):
    def call(self, method, path, body=None, key=None):
        event = {"rawPath": path, "requestContext": {"http": {"method": method}},
                 "headers": {"x-organizer-key": key} if key else {}, "body": json.dumps(body) if body is not None else ""}
        r = app.handler(event)
        return r["statusCode"], json.loads(r["body"])

    def test_org_routes_need_passcode(self):
        self.assertEqual(self.call("GET", "/org/drives")[0], 401)
        self.assertEqual(self.call("GET", "/org/drives", key="wrong")[0], 401)
        self.assertEqual(self.call("GET", "/org/drives", key="secret123")[0], 200)

    def test_public_endpoints_hide_contacts(self):
        d = self.mk(days=4)
        logic.add_pledge(self.s, d["id"], dict(name="Asha", contact="asha@example.com", blood_group="O+",
                                               home_city="Delhi"), TODAY)
        text = json.dumps(logic.public_view(self.s, d))
        self.assertNotIn("asha@example.com", text)

    def test_validation(self):
        d = self.mk(days=4)
        bad = [dict(name="A", contact="x", blood_group="O+", home_city="Delhi"),
               dict(name="Asha", contact="asha@example.com", blood_group="Z+", home_city="Delhi"),
               dict(name="Asha", contact="12345", blood_group="O+", home_city="Delhi")]
        for b in bad:
            with self.assertRaises(logic.ApiError):
                logic.add_pledge(self.s, d["id"], b, TODAY)
        with self.assertRaises(logic.ApiError):
            self.mk(date=(TODAY - dt.timedelta(days=1)).isoformat())
        with self.assertRaises(logic.ApiError):
            self.mk(targets={})
        good = dict(name="Asha", contact="9876543210", blood_group="O+", home_city="Delhi")
        logic.add_pledge(self.s, d["id"], good, TODAY)
        with self.assertRaises(logic.ApiError):  # duplicate contact
            logic.add_pledge(self.s, d["id"], good, TODAY)

    def test_bad_token_and_seed(self):
        with self.assertRaises(logic.ApiError):
            logic.confirm_get(self.s, "nope")
        self.assertTrue(logic.seed_demo(self.s, TODAY)["seeded"])
        self.assertFalse(logic.seed_demo(self.s, TODAY)["seeded"])
        self.assertEqual(len(logic.list_public(self.s, TODAY)), 3)


if __name__ == "__main__":
    unittest.main()
