#!/usr/bin/env python3
"""Maintain a project's local review history. The Master performs Linear MCP writes."""
import argparse
from contextlib import contextmanager, closing
from datetime import datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile

KINDS = {
    "OWNER_REQUEST", "OWNER_DECISION", "DESIGN_REVIEW", "IMPL_REVIEW",
    "VERIFICATION", "PR_DELIVERY", "PR_MERGED", "RELEASE_CHANGELOG",
}
SCHEMA = Path(__file__).resolve().parents[1] / "templates" / "project-history.sql"
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,119}")


def pack(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def atomic_write(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


class History:
    def __init__(self, root):
        self.root = root.resolve()
        self.ledger = self.root / "ledger.jsonl"
        self.db = self.root / ".padf-history.sqlite"
        self.receipts = self.root / "history-sync.json"

    @contextmanager
    def lock(self):
        with (self.root / ".padf-history.lock").open("a") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            yield

    def evidence_digest(self, evidence):
        relative = Path(evidence)
        path = (self.root / relative).resolve()
        if relative.is_absolute() or not path.is_relative_to(self.root):
            raise ValueError("source_path must remain inside the project")
        if path in {self.ledger, self.db, self.receipts}:
            raise ValueError("history cannot cite itself as original evidence")
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def validate(self, event, previous):
        for key in ("event_id", "linear_id", "version", "kind", "track",
                    "occurred_at", "actor", "summary", "source_path"):
            if not isinstance(event.get(key), str) or not event[key].strip():
                raise ValueError(f"missing {key}")
        if not ID.fullmatch(event["event_id"]) or not re.fullmatch(r"[A-Z][A-Z0-9]*-[1-9]\d*", event["linear_id"]):
            raise ValueError("invalid event_id or linear_id")
        when = datetime.fromisoformat(event["occurred_at"].replace("Z", "+00:00"))
        if when.tzinfo is None:
            raise ValueError("occurred_at must have a time zone")
        if event["kind"] not in KINDS or event["track"] not in {"LITE", "FULL"}:
            raise ValueError("invalid event kind or track")
        if event.get("visibility", "local") not in {"local", "linear"}:
            raise ValueError("invalid visibility")
        if event.get("visibility") == "linear" and not re.fullmatch(r"https://[^\s<>]+", event.get("source_url", "")):
            raise ValueError("published events require a team-accessible source_url")
        if event["source_sha256"] != self.evidence_digest(event["source_path"]):
            raise ValueError(f"evidence changed: {event['source_path']}")
        if event["kind"] == "OWNER_REQUEST":
            for key in ("responsible", "decision_kind"):
                if not isinstance(event.get(key), str) or not event[key].strip():
                    raise ValueError(f"Owner requests require {key}")
        if event["kind"] == "OWNER_DECISION":
            request = previous.get(event.get("request_id"))
            if (not request or request["kind"] != "OWNER_REQUEST"
                or any(request[k] != event.get(k) for k in ("linear_id", "version", "decision_kind"))):
                raise ValueError("decision must match one prior request, task, kind and version")
            if any(e.get("request_id") == request["event_id"] or
                   (e["kind"] == "OWNER_REQUEST" and e.get("supersedes") == request["event_id"])
                   for e in previous.values()):
                raise ValueError("request already answered or replaced; use the current request")
            if event.get("verdict") not in {"APPROVED", "DECLINED", "CONDITIONAL", "WITHDRAWN"}:
                raise ValueError("invalid Owner decision")
        if "supersedes" in event:
            prior = previous.get(event["supersedes"])
            if (not prior or any(prior.get(k) != event.get(k)
                                for k in ("linear_id", "kind", "decision_kind"))
                or any(e.get("supersedes") == event["supersedes"] for e in previous.values())):
                raise ValueError("invalid or already replaced supersedes reference")

    def read(self):
        events = {}
        raw = self.ledger.read_text() if self.ledger.exists() else ""
        if raw and not raw.endswith("\n"):
            raise ValueError("ledger missing final newline")
        for line in raw.removesuffix("\n").split("\n") if raw else ():
            event = json.loads(line)
            if event["event_id"] in events:
                raise ValueError("duplicate event in ledger")
            self.validate(event, events)
            events[event["event_id"]] = event
        return events

    @staticmethod
    def insert(db, event):
        eid, lid, version, kind = (event[k] for k in ("event_id", "linear_id", "version", "kind"))
        db.execute("INSERT INTO event(event_id,linear_id,version,kind,payload) VALUES (?,?,?,?,?)",
                   (eid, lid, version, kind, pack(event)))
        if kind == "OWNER_REQUEST":
            if event.get("supersedes"):
                db.execute("DELETE FROM pending WHERE request_id=?", (event["supersedes"],))
            db.execute("INSERT INTO pending VALUES (?,?,?)", (eid, lid, event["responsible"]))
        if kind == "OWNER_DECISION":
            db.execute("DELETE FROM pending WHERE request_id=?", (event["request_id"],))

    def rebuild(self, events):
        fd, name = tempfile.mkstemp(dir=self.root)
        os.close(fd)
        temp = Path(name)
        try:
            with closing(sqlite3.connect(temp)) as db, db:
                db.executescript(SCHEMA.read_text())
                for event in events.values():
                    self.insert(db, event)
                self.mark_current(db)
            os.replace(temp, self.db)
        finally:
            temp.unlink(missing_ok=True)

    def ledger_stamp(self):
        if not self.ledger.exists():
            return "empty"
        stat = self.ledger.stat()
        return f"{stat.st_size}:{stat.st_mtime_ns}"

    def mark_current(self, db):
        db.execute("INSERT OR REPLACE INTO projection VALUES (1,?)", (self.ledger_stamp(),))

    def check_projection(self, events):
        if not self.db.exists():
            self.rebuild(events)
            return
        with closing(sqlite3.connect(self.db)) as db, db:
            saved = db.execute("SELECT payload FROM event ORDER BY seq").fetchall()
            expected = [(pack(e),) for e in events.values()]
            if saved == expected[:len(saved)]:
                for e in list(events.values())[len(saved):]:
                    self.insert(db, e)
                self.mark_current(db)
                return
        raise ValueError("database does not match ledger; run rebuild")

    def record(self, incoming):
        events = self.read()
        self.check_projection(events)
        additions = []
        for item in incoming:
            event = dict(item)
            event["source_sha256"] = self.evidence_digest(event["source_path"])
            eid = event["event_id"]
            if eid in events:
                if events[eid] != event:
                    raise ValueError(f"event_id already used: {eid}")
                continue
            self.validate(event, events)
            events[eid] = event
            additions.append(event)
        if additions:
            tail = "".join(pack(e) + "\n" for e in additions).encode()
            previous = self.ledger.read_bytes() if self.ledger.exists() else b""
            atomic_write(self.ledger, previous + tail)
            with closing(sqlite3.connect(self.db)) as db, db:
                for e in additions:
                    self.insert(db, e)
                self.mark_current(db)
        return {"recorded": len(additions)}

    def render(self, db, reconcile_labels=False):
        receipt_keys = set(self.read_receipts())
        labels = db.execute("""
            SELECT e.event_id, e.linear_id,
              EXISTS (SELECT 1 FROM pending p WHERE p.linear_id=e.linear_id)
            FROM event e
            JOIN (SELECT linear_id, MAX(seq) AS seq FROM event GROUP BY linear_id) last ON last.seq=e.seq
            ORDER BY e.seq
        """)
        documents = db.execute("""
            SELECT e.event_id, e.payload FROM event e
            WHERE json_extract(e.payload,'$.visibility')='linear' ORDER BY e.seq
        """)
        return {
            "labels": [{"event_id": eid, "linear_id": lid, "pending": bool(active)} for eid, lid, active in labels
                       if reconcile_labels or f"label/{eid}" not in receipt_keys],
            "documents": [self.document_entry(json.loads(payload)) for eid, payload in documents
                          if f"document/{eid}" not in receipt_keys],
        }

    @staticmethod
    def document_entry(event):
        # Keep publication separate from local evidence paths and the Owner's verbatim reply.
        eid, lid, version, summary, url = (event[k] for k in
                                          ("event_id", "linear_id", "version", "summary", "source_url"))
        marker = f"[PADF:{eid}]"
        verdict = event.get("verdict", event["kind"])
        return {"event_id": eid, "marker": marker,
                "entry": f"- {marker} {lid} · {version} · {verdict} · {summary} · {url}"}

    def read_receipts(self):
        return json.loads(self.receipts.read_text()) if self.receipts.exists() else {}

    def run(self, args):
        if args.command == "record":
            with self.lock():
                value = json.loads(args.input.read_text())
                return self.record(value if isinstance(value, list) else [value])
        if args.command == "rebuild":
            with self.lock():
                events = self.read()
                self.rebuild(events)
                return {"rebuilt": len(events)}
        if not self.db.is_file():
            raise ValueError("no local database; run rebuild first")
        with self.lock(), closing(sqlite3.connect(self.db)) as db, db:
            stamp = db.execute("SELECT stamp FROM projection WHERE id=1").fetchone()
            if stamp != (self.ledger_stamp(),):
                raise ValueError("local projection is stale; run rebuild")
            if args.command == "render":
                return self.render(db, args.reconcile_labels)
            if args.command == "ack":
                jobs = self.render(db, reconcile_labels=True)["labels" if args.channel == "label" else "documents"]
                receipts = self.read_receipts()
                if args.channel == "label" and not any(j["event_id"] == args.event_id for j in jobs):
                    task = db.execute("SELECT linear_id FROM event WHERE event_id=?", (args.event_id,)).fetchone()
                    if task:
                        current = next(j for j in jobs if j["linear_id"] == task[0])
                        receipts.pop(f"label/{current['event_id']}", None)
                        atomic_write(self.receipts, (pack(receipts) + "\n").encode())
                    raise ValueError("stale label update; reconcile the latest task state")
                key = f"{args.channel}/{args.event_id}"
                if key not in receipts:
                    if not args.receipt.strip() or not any(j["event_id"] == args.event_id for j in jobs):
                        raise ValueError("ack requires a pending event and observed remote receipt")
                    receipts[key] = args.receipt
                    atomic_write(self.receipts, (pack(receipts) + "\n").encode())
                return {"acknowledged": args.event_id, "channel": args.channel}
            sql = "SELECT e.payload FROM event e"
            if args.pending_owner:
                sql += " JOIN pending p ON p.request_id=e.event_id"
            pairs = [(column, value) for column, value in
                     (("e.linear_id", args.linear), ("e.version", args.version), ("e.kind", args.type),
                      ("json_extract(e.payload,'$.feature_id')", args.feature),
                      ("json_extract(e.payload,'$.track')", args.track)) if value]
            if pairs:
                sql += " WHERE " + " AND ".join(f"{column}=?" for column, _ in pairs)
            return [json.loads(row[0]) for row in db.execute(
                sql + " ORDER BY e.seq", [value for _, value in pairs])]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=Path.cwd())
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("record").add_argument("input", type=Path)
    sub.add_parser("rebuild")
    sub.add_parser("render").add_argument("--reconcile-labels", action="store_true")
    query = sub.add_parser("query")
    for flag in ("linear", "version", "feature", "track", "type"):
        query.add_argument("--" + flag)
    query.add_argument("--pending-owner", action="store_true")
    ack = sub.add_parser("ack")
    ack.add_argument("channel", choices=["label", "document"])
    ack.add_argument("event_id")
    ack.add_argument("receipt")
    args = parser.parse_args()
    try:
        print(pack(History(args.project).run(args)))
    except (OSError, ValueError, TypeError, KeyError, sqlite3.Error) as error:
        print(f"project history: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
