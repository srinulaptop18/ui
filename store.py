"""Accounts, sessions, attempts and in-progress exams.

One code path for both a local SQLite file and a hosted PostgreSQL database
(Supabase, Neon, ...). The app picks the database from the DATABASE_URL secret.
"""
import hashlib
import hmac
import json
import re
import secrets
import time
from datetime import datetime

import pandas as pd
from sqlalchemy import (Column, Float, Integer, MetaData, String, Table, Text, create_engine, inspect, text)
from sqlalchemy.exc import IntegrityError

SESSION_TTL = 12 * 3600          # a login lasts 12 hours of inactivity
MAX_FAILS, LOCK_SECS = 5, 300    # 5 wrong PINs lock the name for 5 minutes
NAME_RE = re.compile(r"^\w[\w .'-]{1,29}$")
PIN_RE = re.compile(r"^\d{4,8}$")

_md = MetaData()
users = Table("users", _md, Column("id", Integer, primary_key=True, autoincrement=True), Column("name", Text),
              Column("name_key", String(40), unique=True), Column("salt", Text), Column("pin_hash", Text),
              Column("created", Float), Column("fails", Integer, default=0), Column("locked_until", Float, default=0))
sessions = Table("sessions", _md, Column("sid", String(64), primary_key=True), Column("user_id", Integer), Column("seen", Float))
inprog = Table("inprog", _md, Column("key", String(100), primary_key=True), Column("saved", Float), Column("exam", Text), Column("state", Text))
ATTEMPT_COLS = {"user_id": "INTEGER", "name": "TEXT", "switches": "INTEGER", "flagged": "INTEGER", "switch_log": "TEXT", "submit_reason": "TEXT"}
attempts = Table("attempts", _md, Column("id", Integer, primary_key=True, autoincrement=True), Column("code", Text), Column("ts", Text),
                 Column("score", Float), Column("maxscore", Float), Column("correct", Integer), Column("wrong", Integer),
                 Column("skipped", Integer), Column("accuracy", Float), Column("total_time", Float), Column("neg", Float),
                 Column("detail", Text), Column("name", Text), Column("switches", Integer), Column("flagged", Integer),
                 Column("switch_log", Text), Column("submit_reason", Text), Column("user_id", Integer))


def normalise_url(url):
    if url.startswith("postgres://"): url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"): url = "postgresql+psycopg2://" + url[len("postgresql://"):]
    return url


def _hash(pin, salt):
    try: return hashlib.scrypt(pin.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32).hex()
    except (AttributeError, ValueError): return hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, 200_000).hex()


class Store:
    def __init__(self, url):
        url = normalise_url(url)
        self.kind = "postgres" if url.startswith("postgresql") else "sqlite"
        kw = {"connect_args": {"check_same_thread": False}} if self.kind == "sqlite" else {"pool_size": 2, "max_overflow": 3, "pool_recycle": 300}
        self.engine = create_engine(url, pool_pre_ping=True, **kw)
        _md.create_all(self.engine)
        self._upgrade_old_attempts()

    @property
    def persistent(self):
        return self.kind == "postgres"

    def _upgrade_old_attempts(self):
        """A history.db made by an older version of the app gets the new columns added."""
        have = {c["name"] for c in inspect(self.engine).get_columns("attempts")}
        with self.engine.begin() as c:
            for col, typ in ATTEMPT_COLS.items():
                if col not in have: c.execute(text(f"ALTER TABLE attempts ADD COLUMN {col} {typ}"))

    # ---------- accounts ----------
    def register(self, name, pin):
        name = re.sub(r"\s+", " ", (name or "").strip())
        if not NAME_RE.match(name): return None, "Use 2 to 30 letters, numbers, spaces or . ' -  for your name."
        if not PIN_RE.match(pin or ""): return None, "The PIN must be 4 to 8 digits."
        key = name.lower(); salt = secrets.token_bytes(16)
        try:
            with self.engine.begin() as c:
                uid = c.execute(users.insert().values(name=name, name_key=key, salt=salt.hex(), pin_hash=_hash(pin, salt), created=time.time(),
                                                      fails=0, locked_until=0)).inserted_primary_key[0]
                # attempts saved by an older, login-less version under this same name now belong to the new account
                c.execute(text("UPDATE attempts SET user_id = :u WHERE user_id IS NULL AND lower(name) = :k"), {"u": uid, "k": key})
        except IntegrityError:
            return None, "That name is already taken. Add an initial or a number, for example 'Ravi K'."
        return {"id": uid, "name": name}, None

    def login(self, name, pin):
        bad = "The name or PIN is not correct."
        key = re.sub(r"\s+", " ", (name or "").strip()).lower()
        with self.engine.begin() as c:
            r = c.execute(users.select().where(users.c.name_key == key)).mappings().first()
            if r is None: return None, bad
            now = time.time()
            if (r["locked_until"] or 0) > now:
                return None, f"Too many wrong PINs. Try again in {int((r['locked_until'] - now) // 60) + 1} minute(s)."
            if hmac.compare_digest(_hash(pin or "", bytes.fromhex(r["salt"])), r["pin_hash"]):
                c.execute(users.update().where(users.c.id == r["id"]).values(fails=0, locked_until=0))
                return {"id": r["id"], "name": r["name"]}, None
            fails = (r["fails"] or 0) + 1
            c.execute(users.update().where(users.c.id == r["id"]).values(fails=0 if fails >= MAX_FAILS else fails,
                                                                         locked_until=now + LOCK_SECS if fails >= MAX_FAILS else 0))
        return None, bad

    def set_pin(self, name, pin):
        """Owner tool: sets a new PIN for a student who forgot theirs. Returns an error text or None."""
        if not PIN_RE.match(pin or ""): return "The PIN must be 4 to 8 digits."
        salt = secrets.token_bytes(16); key = re.sub(r"\s+", " ", (name or "").strip()).lower()
        with self.engine.begin() as c:
            n = c.execute(users.update().where(users.c.name_key == key).values(salt=salt.hex(), pin_hash=_hash(pin, salt), fails=0, locked_until=0)).rowcount
        return None if n else "No student with that name."

    # ---------- sessions (the ?sid= in the page address) ----------
    def bind_session(self, sid, user_id):
        now = time.time()
        with self.engine.begin() as c:
            c.execute(text("DELETE FROM sessions WHERE seen < :cut"), {"cut": now - SESSION_TTL})
            c.execute(text("INSERT INTO sessions(sid, user_id, seen) VALUES(:s, :u, :t) ON CONFLICT(sid) DO UPDATE SET user_id = excluded.user_id, seen = excluded.seen"),
                      {"s": sid, "u": user_id, "t": now})

    def session_user(self, sid):
        now = time.time()
        with self.engine.begin() as c:
            r = c.execute(text("SELECT u.id, u.name FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.sid = :s AND s.seen > :cut"),
                          {"s": sid, "cut": now - SESSION_TTL}).first()
            if r: c.execute(text("UPDATE sessions SET seen = :t WHERE sid = :s"), {"t": now, "s": sid})
        return {"id": r[0], "name": r[1]} if r else None

    def end_session(self, sid):
        with self.engine.begin() as c: c.execute(text("DELETE FROM sessions WHERE sid = :s"), {"s": sid})

    # ---------- attempts (always for one user) ----------
    def save_attempt(self, user_id, name, code, m, detail):
        with self.engine.begin() as c:
            c.execute(attempts.insert().values(
                code=code, ts=datetime.now().strftime("%Y-%m-%d %H:%M"), score=m["score"], maxscore=m["max"], correct=m["correct"], wrong=m["wrong"],
                skipped=m["skipped"], accuracy=m["accuracy"], total_time=m["total_time"], neg=m["neg"], detail=json.dumps(detail), name=name,
                switches=int(m.get("switches", 0)), flagged=int(bool(m.get("flagged"))), switch_log=json.dumps(m.get("switch_log", [])),
                submit_reason=m.get("reason", "manual"), user_id=user_id))

    def attempts_df(self, user_id):
        with self.engine.connect() as c:
            return pd.read_sql_query(text("SELECT * FROM attempts WHERE user_id = :u ORDER BY id"), c, params={"u": user_id})

    def attempt_stats(self, user_id):
        with self.engine.connect() as c:
            rows = c.execute(text("SELECT code, COUNT(*), MAX(score * 100.0 / maxscore) FROM attempts WHERE user_id = :u GROUP BY code"), {"u": user_id}).all()
        return {r[0]: (r[1], r[2]) for r in rows}

    def clear_attempts(self, user_id, code=None):
        with self.engine.begin() as c:
            if code: return c.execute(text("DELETE FROM attempts WHERE user_id = :u AND code = :c"), {"u": user_id, "c": code}).rowcount
            return c.execute(text("DELETE FROM attempts WHERE user_id = :u"), {"u": user_id}).rowcount

    # ---------- unfinished exam (so a refresh can resume) ----------
    def inprog_save(self, key, state, exam=None):
        """Saves the changing part of an exam. Pass `exam` the first time (it is stored once, not on every click)."""
        now = time.time()
        with self.engine.begin() as c:
            if exam is not None:
                c.execute(text("INSERT INTO inprog(key, saved, exam, state) VALUES(:k, :t, :e, :s) ON CONFLICT(key) DO UPDATE SET saved = excluded.saved, exam = excluded.exam, state = excluded.state"),
                          {"k": key, "t": now, "e": json.dumps(exam), "s": json.dumps(state)})
                return True
            return c.execute(text("UPDATE inprog SET saved = :t, state = :s WHERE key = :k"), {"k": key, "t": now, "s": json.dumps(state)}).rowcount > 0

    def inprog_load(self, key):
        with self.engine.connect() as c:
            r = c.execute(text("SELECT exam, state FROM inprog WHERE key = :k"), {"k": key}).first()
        if not r: return None
        d = json.loads(r[1]); d["exam"] = json.loads(r[0]); return d

    def inprog_clear(self, key):
        with self.engine.begin() as c: c.execute(text("DELETE FROM inprog WHERE key = :k"), {"k": key})
