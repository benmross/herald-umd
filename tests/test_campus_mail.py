"""Reading campus mail for events, offline: what is read, what is stored, what waits."""

import datetime as dt
import importlib.util
import json
import pathlib
import sqlite3
import sys
import unittest
from types import SimpleNamespace

_EXT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_EXT / "lib"))
import umd_mail  # noqa: E402
import umd_review  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "campus_review", _EXT / "cycles" / "campus_review.py")
cr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cr)

_spec = importlib.util.spec_from_file_location(
    "campus_calendar", _EXT / "collectors" / "campus_calendar.py")
cc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cc)

NOW = dt.datetime(2026, 11, 4, 12, 0, tzinfo=dt.timezone(dt.timedelta(hours=-5)))


def _db():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE facts (id INTEGER PRIMARY KEY, source, kind, external_id,"
                " ts, title, body, data, ingested_at, UNIQUE (source, kind, external_id))")
    con.execute("INSERT INTO facts (source, kind, external_id, title) VALUES"
                " ('gmail','label','Label_9','Maryland')")
    return con


def _mail(con, mid, ts, subject, labels=("Label_9",), **extra):
    con.execute("INSERT INTO facts (source, kind, external_id, ts, title, body, data)"
                " VALUES ('gmail','message',?,?,?,?,?)",
                (mid, ts, subject, f"body of {subject}",
                 json.dumps({"labels": list(labels), "from": "list@umd.edu", **extra})))


class Unread(unittest.TestCase):
    def test_only_labelled_recent_unread_mail(self):
        con = _db()
        _mail(con, "a", "2026-11-03T12:00:00-05:00", "Digest")
        _mail(con, "b", "2026-11-03T13:00:00-05:00", "Other", labels=("INBOX",))
        _mail(con, "c", "2026-10-01T12:00:00-04:00", "Too old")
        _mail(con, "d", "2026-11-03T14:00:00-05:00", "Trashed", in_trash=True)
        _mail(con, "e", "2026-11-03T15:00:00-05:00", "Already read")
        con.execute("INSERT INTO facts (source, kind, external_id) VALUES (?,?,?)",
                    (umd_mail.SOURCE, umd_mail.READ, "e"))
        got = [m["id"] for m in umd_mail.unread(con, ["Maryland"], NOW)]
        self.assertEqual(got, ["a"])

    def test_no_labels_reads_nothing(self):
        con = _db()
        _mail(con, "a", "2026-11-03T12:00:00-05:00", "Digest")
        self.assertEqual(umd_mail.unread(con, [], NOW), [])

    def test_batches_split_by_length(self):
        msgs = [{"id": str(i)} for i in range(5)]
        out = umd_mail.batches(msgs, lambda m: "x" * (umd_mail.SESSION_CHARS // 2))
        self.assertEqual([len(b) for b in out], [2, 2, 1])


class Reading(unittest.TestCase):
    def _run(self, con, messages, answer):
        result = SimpleNamespace(ok=True, error=None, model="sonnet",
                                 json=lambda: answer)
        orig_think = cr.think.think
        cr.think.think = lambda *a, **k: result
        try:
            return cr.read_mail(con, messages, None, now=NOW)
        finally:
            cr.think.think = orig_think

    def _msgs(self, con):
        _mail(con, "a", "2026-10-30T12:00:00-04:00", "CMNS digest")
        _mail(con, "b", "2026-10-31T12:00:00-04:00", "Newsletter")
        return umd_mail.unread(con, ["Maryland"], NOW)

    def _ev(self, **kw):
        ev = {"title": "QUEST Honors Info Session", "start": "2026-11-11T18:00:00-05:00",
              "end": "2026-11-11T19:00:00-05:00", "all_day": False,
              "location": "A.V. Williams Building (AVW) 1101", "host": "QUEST",
              "url": "", "description": "For CMNS freshmen.", "categories": [],
              "cancelled": False, "same_as": ""}
        ev.update(kw)
        return ev

    def test_events_stored_and_every_answered_message_marked_read(self):
        con = _db()
        msgs = self._msgs(con)
        read, stored = self._run(con, msgs, {"messages": [
            {"id": "M0", "events": [self._ev()], "none_reason": ""},
            {"id": "M1", "events": [], "none_reason": "deadlines only"}]})
        self.assertEqual((read, stored), (2, 1))
        ev = con.execute("SELECT * FROM facts WHERE source=? AND kind=?",
                         (umd_mail.SOURCE, umd_mail.EVENT)).fetchone()
        self.assertTrue(ev["external_id"].startswith("mail:"))
        self.assertEqual(json.loads(ev["data"])["message_id"], "a")
        why = con.execute("SELECT data FROM facts WHERE kind=? AND external_id='b'",
                          (umd_mail.READ,)).fetchone()[0]
        self.assertEqual(json.loads(why)["reason"], "deadlines only")
        self.assertEqual(umd_mail.unread(con, ["Maryland"], NOW), [])

    def test_a_skipped_message_comes_round_again(self):
        con = _db()
        msgs = self._msgs(con)
        self._run(con, msgs, {"messages": [{"id": "M0", "events": [], "none_reason": "x"}]})
        self.assertEqual([m["id"] for m in umd_mail.unread(con, ["Maryland"], NOW)], ["b"])

    def test_guessed_or_bad_times_are_not_stored(self):
        con = _db()
        msgs = self._msgs(con)
        _, stored = self._run(con, msgs, {"messages": [
            {"id": "M0", "events": [self._ev(start="next Thursday")], "none_reason": ""}]})
        self.assertEqual(stored, 0)

    def test_all_day_is_stored_at_local_midnight(self):
        con = _db()
        msgs = self._msgs(con)
        self._run(con, msgs, {"messages": [
            {"id": "M0", "events": [self._ev(start="2026-11-12", end="", all_day=True)],
             "none_reason": ""}]})
        ts, data = con.execute("SELECT ts, data FROM facts WHERE kind=?",
                               (umd_mail.EVENT,)).fetchone()
        self.assertTrue(ts.startswith("2026-11-12T00:00:00"))
        self.assertTrue(json.loads(data)["all_day"])

    def test_a_repeat_updates_the_known_event(self):
        con = _db()
        msgs = self._msgs(con)
        self._run(con, msgs[:1], {"messages": [
            {"id": "M0", "events": [self._ev()], "none_reason": ""}]})
        self._run(con, msgs[1:], {"messages": [
            {"id": "M0", "events": [self._ev(title="QUEST Info Session (room change)",
                                             location="Edward St. John (ESJ) 0202",
                                             same_as="K0")], "none_reason": ""}]})
        rows = con.execute("SELECT title, data FROM facts WHERE kind=?",
                           (umd_mail.EVENT,)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertIn("ESJ", json.loads(rows[0]["data"])["location"])


class OnTheCalendar(unittest.TestCase):
    def test_kept_mail_event_is_desired_and_unjudged_one_is_held(self):
        con = _db()
        ts = "2026-11-11T18:00:00-05:00"
        for key, title in (("mail:aaa", "QUEST Info Session"), ("mail:bbb", "Unjudged")):
            data = {"source": "mail", "location": "AVW 1101", "end": None, "host": "",
                    "all_day": False, "categories": [], "status": "confirmed"}
            con.execute("INSERT INTO facts (source, kind, external_id, ts, title, body, data)"
                        " VALUES (?,?,?,?,?,?,?)",
                        (umd_mail.SOURCE, umd_mail.EVENT, key, ts, title, "", json.dumps(data)))
            if key == "mail:aaa":
                h = umd_review.content_hash(title, ts, data, "")
                con.execute("INSERT INTO facts (source, kind, external_id, data) VALUES (?,?,?,?)",
                            (umd_review.SOURCE, umd_review.KIND, key,
                             json.dumps({"keep": True, "v": umd_review.VERSION, "hash": h})))
        lo = dt.datetime(2026, 11, 4, tzinfo=dt.timezone.utc)
        want, _, _, held = cc.desired_events(con, lo, lo + dt.timedelta(days=30), set(), True)
        self.assertEqual(set(want), {"mail:aaa"})
        self.assertEqual(held, 1)
        self.assertIn("mail:", cc.PURGEABLE_PREFIXES)


if __name__ == "__main__":
    unittest.main()
