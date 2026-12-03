"""Campus Venue Assistant — Gu LanTian, Sun HaoJun, Liu Chang.

Trusted application state and atomic simulated booking operations. Approval is
an application event, deliberately NOT an MCP tool or a model-generated field.
"""
import json
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from pydantic import ValidationError

from domain.query_service import QueryService, envelope
from domain.schemas import SearchRequest
from storage.repository import database_path


class BookingError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class BookingService:
    def __init__(self, path=None, now=None):
        self.path = Path(path or database_path()).resolve()
        self.now = now

    @contextmanager
    def transaction(self):
        # mode=rw never silently creates an empty database.
        con = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        try:
            con.execute("BEGIN IMMEDIATE")
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def initialize(self):
        with self.transaction() as con:
            con.execute("SELECT room_id FROM rooms LIMIT 1")
            con.execute("""CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY, version INTEGER NOT NULL,
                requirements TEXT NOT NULL, candidates TEXT NOT NULL, history TEXT NOT NULL)""")
            if "unresolved" not in {r[1] for r in con.execute("PRAGMA table_info(sessions)")}:
                con.execute("ALTER TABLE sessions ADD COLUMN unresolved TEXT NOT NULL DEFAULT '[]'")
            con.execute("""CREATE TABLE IF NOT EXISTS proposals (
                token TEXT PRIMARY KEY, session_id TEXT NOT NULL, version INTEGER NOT NULL,
                kind TEXT NOT NULL, payload TEXT NOT NULL, approved INTEGER NOT NULL DEFAULT 0,
                active INTEGER NOT NULL DEFAULT 1, expires REAL NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS operations (
                request_key TEXT PRIMARY KEY, session_id TEXT NOT NULL, token TEXT NOT NULL,
                kind TEXT NOT NULL, receipt TEXT NOT NULL)""")
            con.execute("""CREATE TABLE IF NOT EXISTS booking_owners (
                booking_id TEXT PRIMARY KEY, session_id TEXT NOT NULL)""")

    def new_session(self):
        sid = secrets.token_urlsafe(32)
        with self.transaction() as con:
            con.execute("INSERT INTO sessions(session_id,version,requirements,candidates,history) VALUES (?,0,'{}','[]','[]')", (sid,))
        return sid

    @staticmethod
    def _state(con, sid):
        row = con.execute("SELECT * FROM sessions WHERE session_id=?", (sid,)).fetchone()
        if row is None:
            raise BookingError("SESSION_NOT_FOUND", "Start a new session.")
        return {"session_id": sid, "version": row["version"],
                **{k: json.loads(row[k]) for k in ("requirements", "candidates", "history", "unresolved")}}

    def snapshot(self, sid):
        with self.transaction() as con:
            state = self._state(con, sid)
            state["bookings"] = [dict(r) for r in con.execute(
                "SELECT b.* FROM bookings b JOIN booking_owners o USING(booking_id) "
                "WHERE o.session_id=? ORDER BY b.start_ts", (sid,))]
            return state

    def begin_turn(self, sid, message):
        if not isinstance(message, str) or not 0 < len(message.strip()) <= 4000:
            raise BookingError("INVALID_ARGUMENT", "Enter 1–4000 characters.")
        with self.transaction() as con:
            state = self._state(con, sid)
            history = (state["history"] + [{"role": "user", "content": message}])[-12:]
            # Conservative invalidation: every new message retires old proposals.
            con.execute("UPDATE proposals SET active=0 WHERE session_id=?", (sid,))
            con.execute("UPDATE sessions SET version=version+1,candidates='[]',history=? WHERE session_id=?",
                        (json.dumps(history), sid))
            return self._state(con, sid)

    def update_requirements(self, sid, version, patch, *, unresolved=(), resolved=()):
        allowed = set(SearchRequest.model_fields) - {"limit"}
        if not set(patch) <= allowed:
            raise BookingError("INVALID_ARGUMENT", "Unknown requirement field.")
        if not (set(unresolved) | set(resolved)) <= allowed | {"request"}:
            raise BookingError("INVALID_ARGUMENT", "Unknown unresolved requirement field.")
        with self.transaction() as con:
            state = self._state(con, sid)
            self._version(state, version)
            merged = state["requirements"] | patch
            pending = sorted((set(state["unresolved"]) - set(resolved)) | set(unresolved))
            con.execute("UPDATE sessions SET requirements=?,unresolved=? WHERE session_id=?", (json.dumps(merged), json.dumps(pending), sid))
            return merged

    @staticmethod
    def _version(state, version):
        if state["version"] != version:
            raise BookingError("STALE_STATE", "Requirements changed. Query again and review the new options.")

    def publish_candidates(self, sid, version, candidates):
        with self.transaction() as con:
            state = self._state(con, sid)
            self._version(state, version)
            if state["unresolved"]:
                raise BookingError("UNRESOLVED_REQUIREMENTS", "Clarify or withdraw unresolved requirements before searching.")
            verified = QueryService(self.path, self.now).search(state["requirements"] | {"limit": 20})
            if not verified["ok"]:
                raise BookingError(verified["code"], verified["error"]["message"])
            valid = {c["candidate_id"]: c for c in verified["data"]["candidates"]}
            # Replace external fields with current canonical tool evidence.
            selected = [valid[cid] for cid in dict.fromkeys(c.get("candidate_id") for c in candidates) if cid in valid]
            con.execute("UPDATE sessions SET candidates=? WHERE session_id=?", (json.dumps(selected), sid))
            return selected

    def finish_turn(self, sid, version, text):
        with self.transaction() as con:
            state = self._state(con, sid)
            self._version(state, version)
            history = (state["history"] + [{"role": "assistant", "content": text}])[-12:]
            con.execute("UPDATE sessions SET history=? WHERE session_id=?", (json.dumps(history), sid))

    def prepare(self, sid, version, kind, selected_id):
        with self.transaction() as con:
            state = self._state(con, sid)
            self._version(state, version)
            if kind == "create":
                if state["unresolved"]:
                    raise BookingError("UNRESOLVED_REQUIREMENTS", "Resolve all requirements before preparing a booking.")
                candidate = next((c for c in state["candidates"] if c["candidate_id"] == selected_id), None)
                if candidate is None:
                    raise BookingError("INVALID_SELECTION", "Select an option from the latest query.")
                payload = {"candidate": candidate, "requirements": state["requirements"]}
            elif kind == "cancel":
                row = con.execute("SELECT b.* FROM bookings b JOIN booking_owners o USING(booking_id) "
                                  "WHERE b.booking_id=? AND o.session_id=? AND b.status='confirmed'",
                                  (selected_id, sid)).fetchone()
                if row is None:
                    raise BookingError("NOT_FOUND", "No active booking with this ID in this session.")
                payload = {"booking": dict(row)}
            else:
                raise BookingError("INVALID_ARGUMENT", "Unknown operation.")
            token = secrets.token_urlsafe(32)
            con.execute("UPDATE proposals SET active=0 WHERE session_id=?", (sid,))
            con.execute("INSERT INTO proposals(token,session_id,version,kind,payload,expires) VALUES (?,?,?,?,?,?)",
                        (token, sid, version, kind, json.dumps(payload), time.time() + 600))
            return {"token": token, "version": version, "kind": kind, "payload": payload}

    def approve(self, sid, token):
        """Called ONLY by the explicit UI/CLI confirmation event, never by an LLM."""
        with self.transaction() as con:
            self._proposal(con, sid, token)
            con.execute("UPDATE proposals SET approved=1 WHERE token=?", (token,))

    def _proposal(self, con, sid, token):
        state = self._state(con, sid)
        row = con.execute("SELECT * FROM proposals WHERE token=? AND session_id=?", (token, sid)).fetchone()
        if row is None or not row["active"] or row["expires"] < time.time():
            raise BookingError("STALE_CONFIRMATION", "Proposal expired or was replaced. Review a new proposal.")
        self._version(state, row["version"])
        return row

    def execute(self, sid, token, request_key, kind):
        """Atomic approval/version/constraint/overlap check + mutation + receipt."""
        try:
            if not isinstance(request_key, str) or not 8 <= len(request_key) <= 128:
                raise BookingError("INVALID_ARGUMENT", "Invalid request key.")
            with self.transaction() as con:
                previous = con.execute("SELECT * FROM operations WHERE request_key=?", (request_key,)).fetchone()
                if previous:
                    if (previous["session_id"], previous["token"], previous["kind"]) != (sid, token, kind):
                        raise BookingError("IDEMPOTENCY_MISMATCH", "Request key belongs to a different operation.")
                    return json.loads(previous["receipt"])
                proposal = self._proposal(con, sid, token)
                if not proposal["approved"] or proposal["kind"] != kind:
                    raise BookingError("CONFIRMATION_REQUIRED", "Explicit confirmation of this exact action is required.")
                payload = json.loads(proposal["payload"])
                if kind == "create":
                    candidate = payload["candidate"]
                    req = SearchRequest.model_validate(payload["requirements"])
                    # Narrow only the time window to the selected slot; preserve
                    # ALL hard constraints. Run the query under our write lock.
                    exact = req.model_dump(mode="json") | {
                        "earliest_start": candidate["start_local"][11:16],
                        "latest_end": candidate["end_local"][11:16], "limit": 20}
                    check = QueryService(self.path, self.now).search(exact)
                    if not check["ok"]:
                        raise BookingError(check["code"], check["error"]["message"])
                    if not any(c["candidate_id"] == candidate["candidate_id"] for c in check["data"]["candidates"]):
                        receipt = envelope(code="CONFLICT", message="Selected slot is no longer eligible or available. Query and confirm again.")
                    else:
                        bid = "booking_" + secrets.token_hex(12)
                        con.execute("INSERT INTO bookings VALUES (?,?,?,?, 'confirmed')",
                                    (bid, candidate["room_id"], candidate["start_ts"], candidate["end_ts"]))
                        con.execute("INSERT INTO booking_owners VALUES (?,?)", (bid, sid))
                        receipt = envelope({"booking_id": bid, "status": "confirmed", "room_id": candidate["room_id"],
                                            "start_local": candidate["start_local"], "end_local": candidate["end_local"],
                                            "requirements_version": proposal["version"]})
                elif kind == "cancel":
                    bid = payload["booking"]["booking_id"]
                    owner = con.execute("SELECT session_id FROM booking_owners WHERE booking_id=?", (bid,)).fetchone()
                    if owner is None or owner[0] != sid:
                        raise BookingError("FORBIDDEN", "Booking does not belong to this session.")
                    con.execute("UPDATE bookings SET status='cancelled' WHERE booking_id=?", (bid,))
                    receipt = envelope({"booking_id": bid, "status": "cancelled"})
                else:
                    raise BookingError("INVALID_ARGUMENT", "Unknown operation.")
                con.execute("INSERT INTO operations VALUES (?,?,?,?,?)", (request_key, sid, token, kind, json.dumps(receipt)))
                con.execute("UPDATE proposals SET active=0 WHERE token=?", (token,))
                con.execute("UPDATE sessions SET candidates='[]' WHERE session_id=?", (sid,))
                return receipt
        except BookingError as exc:
            return envelope(code=exc.code, message=str(exc))
        except ValidationError:
            return envelope(code="INVALID_ARGUMENT", message="Stored requirements are invalid; query again.")
        except sqlite3.Error:
            return envelope(code="DATA_UNAVAILABLE", message="Booking database unavailable or busy. Retry with the same request key.")
