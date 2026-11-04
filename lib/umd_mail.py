"""Campus events announced only by email: which messages to read, and what they said.

Until 4 Nov 2026 scout pulled these out, as one side task in a session that
was also judging internships, deadlines and a hundred other messages, and
wrote them straight onto the calendar. Two things went wrong. The QUEST Honors
info sessions (CMNS undergraduate digest, 30 Oct) reached that session and
were never extracted, and nothing recorded that the digest had been read and
found empty. And events went on before the review saw them, so the review
deleted a day later what scout had added (the user called it churn).

So the campus review does both halves now. A message from one of
`umd.event_mail_labels` is read once, in a session of its own, which must
account for every message: the events in it, or why there are none. Each
event becomes a `campus_mail/event` fact, a listing like any scraped one, and
reaches the calendar only through the same verdict as everything else.

A message's reading is a `campus_mail/read` fact keyed by its Gmail id. It is
never redone: mail does not change after it arrives.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import re

SOURCE = "campus_mail"
EVENT = "event"
READ = "read"
PREFIX = "mail:"

#: How far back an unread message is still worth reading. Older ones are
#: past events or already covered by the feeds; this also bounds the first run.
LOOKBACK_DAYS = 10

#: Characters of message text per session. Listserv digests run to 15k; one
#: session reads a few dozen messages without the prompt getting unwieldy.
SESSION_CHARS = 160_000
MESSAGE_CHARS = 30_000


def label_ids(con, labels: list[str]) -> set[str]:
    if not labels:
        return set()
    marks = ",".join("?" for _ in labels)
    return {r[0] for r in con.execute(
        "SELECT external_id FROM facts WHERE source='gmail' AND kind='label'"
        f" AND title IN ({marks})", labels)}


def unread(con, labels: list[str], now: dt.datetime) -> list[dict]:
    """Labelled messages from the lookback window with no reading yet, oldest first."""
    ids = label_ids(con, labels)
    if not ids:
        return []
    done = {r[0] for r in con.execute(
        "SELECT external_id FROM facts WHERE source=? AND kind=?", (SOURCE, READ))}
    since = (now - dt.timedelta(days=LOOKBACK_DAYS)).isoformat()
    out = []
    for r in con.execute("""SELECT external_id, ts, title, body, data FROM facts
                            WHERE source='gmail' AND kind='message' AND ts >= ?
                            ORDER BY ts""", (since,)):
        if r["external_id"] in done:
            continue
        d = json.loads(r["data"] or "{}")
        if d.get("in_trash") or d.get("in_spam") or not set(d.get("labels") or []) & ids:
            continue
        out.append({"id": r["external_id"], "ts": r["ts"], "subject": r["title"] or "",
                    "from": d.get("from") or "", "body": r["body"] or ""})
    return out


def batches(messages: list[dict], text) -> list[list[dict]]:
    """Messages packed into sessions by length. `text` renders one message."""
    out, cur, n = [], [], 0
    for m in messages:
        size = len(text(m))
        if cur and n + size > SESSION_CHARS:
            out.append(cur)
            cur, n = [], 0
        cur.append(m)
        n += size
    if cur:
        out.append(cur)
    return out


def known(con, today: str) -> list[dict]:
    """Mail events already extracted that have not happened yet."""
    return [{"key": r["external_id"], "ts": r["ts"], "title": r["title"]}
            for r in con.execute("""SELECT external_id, ts, title FROM facts
                                    WHERE source=? AND kind=? AND ts >= ?
                                    ORDER BY ts""", (SOURCE, EVENT, today))]


def key_for(title: str, start: str) -> str:
    norm = re.sub(r"\W+", " ", (title or "").lower()).strip()
    return PREFIX + hashlib.sha256(f"{norm}\x1f{start[:16]}".encode()).hexdigest()[:12]


_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2}(:\d{2})?([+-]\d{2}:\d{2}|Z)?)?$")


def valid_start(value: str) -> bool:
    return bool(_ISO.match(value or ""))


def event_data(ev: dict, message: dict) -> dict:
    """The fact data for one extracted event, in the scraped listings' shape."""
    start = ev.get("start") or ""
    return {
        "source": "mail",
        "end": ev.get("end") or None,
        "all_day": bool(ev.get("all_day")) or len(start) == 10,
        "location": (ev.get("location") or "").strip(),
        "host": (ev.get("host") or "").strip(),
        "url": (ev.get("url") or "").strip() or None,
        "categories": [c for c in (ev.get("categories") or []) if isinstance(c, str)][:5],
        "status": "cancelled" if ev.get("cancelled") else "confirmed",
        "message_id": message["id"],
        "subject": message["subject"][:200],
        "merged_keys": [],
    }
