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
ATTEMPT_COLS = {"user_id": "INTEGER", "name": "TEXT", "switches": "INTEGER", "flagged": "INTEGER", "switch_log": "TEXT", "submit_reason": "TEXT", "admin_note": "TEXT"}
attempts = Table("attempts", _md, Column("id", Integer, primary_key=True, autoincrement=True), Column("code", Text), Column("ts", Text),
                 Column("score", Float), Column("maxscore", Float), Column("correct", Integer), Column("wrong", Integer),
                 Column("skipped", Integer), Column("accuracy", Float), Column("total_time", Float), Column("neg", Float),
                 Column("detail", Text), Column("name", Text), Column("switches", Integer), Column("flagged", Integer),
                 Column("switch_log", Text), Column("submit_reason", Text), Column("user_id", Integer), Column("admin_note", Text))
settings = Table("settings", _md, Column("key", String(60), primary_key=True), Column("value", Text))
audit = Table("audit", _md, Column("id", Integer, primary_key=True, autoincrement=True), Column("ts", Float), Column("action", Text), Column("detail", Text))
exams = Table("exams", _md, Column("code", String(60), primary_key=True), Column("title", Text), Column("questions", Integer),
              Column("minutes", Integer), Column("created", Float), Column("data", Text))

reports = Table("reports", _md, Column("id", Integer, primary_key=True, autoincrement=True), Column("ts", Float), Column("exam_code", String(60)),
                Column("qhash", String(20)), Column("question", Text), Column("options", Text), Column("correct_idx", Integer), Column("chosen_idx", Integer),
                Column("user_id", Integer), Column("name", Text), Column("reason", Text), Column("note", Text),
                Column("status", String(12), default="open"), Column("admin_note", Text))


def qhash(question):
    """A short fingerprint of a question's text, so the same question is recognised across students and attempts."""
    return hashlib.md5(re.sub(r"\s+", " ", (question or "").strip().lower()).encode()).hexdigest()[:16]


ADMIN_UID, ADMIN_TTL = -1, 2 * 3600              # an admin session is a session whose user id is -1; it lasts 2 hours of inactivity
ADMIN_MAX_FAILS, ADMIN_LOCK = 8, 300
DEFAULT_SETTINGS = {"flag_limit": 3, "auto_submit": True, "registrations_open": True, "announcement": "", "hidden_exams": [], "timezone": "Asia/Kolkata"}
SHOW_ANSWERS = {"always": "Always (right after the test)", "after_close": "Only after the exam closes", "never": "Never"}

exam_rules = Table("exam_rules", _md, Column("code", String(60), primary_key=True), Column("opens", Float), Column("closes", Float),
                   Column("max_attempts", Integer), Column("show_answers", String(12)))


def rule_state(rule, used, now):
    """Can a student start this exam now? Returns 'open', 'not_yet', 'closed' or 'no_attempts'.
    `used` is how many times this student already took it. The closing time is the last moment to START; a running exam finishes normally."""
    r = rule or {}
    if r.get("opens") and now < r["opens"]: return "not_yet"
    if r.get("closes") and now > r["closes"]: return "closed"
    if r.get("max_attempts") and used >= r["max_attempts"]: return "no_attempts"
    return "open"


def answers_visible(rule, now):
    """May students see the correct answers and explanations of this exam yet?"""
    r = rule or {}; mode = r.get("show_answers") or "always"
    if mode == "never": return False
    if mode == "after_close": return bool(r.get("closes")) and now >= r["closes"]
    return True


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

    # ======================= admin =======================
    # ---------- settings ----------
    def get_settings(self):
        d = dict(DEFAULT_SETTINGS)
        with self.engine.connect() as c:
            for k, v in c.execute(text("SELECT key, value FROM settings")).all():
                if k in DEFAULT_SETTINGS:
                    try: d[k] = json.loads(v)
                    except ValueError: pass
        return d

    def _put(self, c, key, value):
        c.execute(text("INSERT INTO settings(key, value) VALUES(:k, :v) ON CONFLICT(key) DO UPDATE SET value = excluded.value"), {"k": key, "v": json.dumps(value)})

    def set_setting(self, key, value):
        with self.engine.begin() as c: self._put(c, key, value)

    # ---------- admin sign-in protection and sessions ----------
    def admin_locked(self):
        with self.engine.connect() as c:
            r = c.execute(text("SELECT value FROM settings WHERE key = '_admin_locked'")).first()
        left = (json.loads(r[0]) if r else 0) - time.time()
        return int(left) + 1 if left > 0 else 0

    def admin_fail(self):
        with self.engine.begin() as c:
            r = c.execute(text("SELECT value FROM settings WHERE key = '_admin_fails'")).first()
            n = (json.loads(r[0]) if r else 0) + 1
            if n >= ADMIN_MAX_FAILS: self._put(c, "_admin_locked", time.time() + ADMIN_LOCK); n = 0
            self._put(c, "_admin_fails", n)

    def admin_ok(self):
        with self.engine.begin() as c: self._put(c, "_admin_fails", 0)

    def is_admin_session(self, sid):
        now = time.time()
        with self.engine.begin() as c:
            r = c.execute(text("SELECT 1 FROM sessions WHERE sid = :s AND user_id = :a AND seen > :cut"), {"s": sid, "a": ADMIN_UID, "cut": now - ADMIN_TTL}).first()
            if r: c.execute(text("UPDATE sessions SET seen = :t WHERE sid = :s"), {"t": now, "s": sid})
        return bool(r)

    # ---------- activity log ----------
    def log(self, action, detail=""):
        with self.engine.begin() as c: c.execute(audit.insert().values(ts=time.time(), action=action, detail=detail))

    def audit_df(self, limit=200):
        with self.engine.connect() as c:
            df = pd.read_sql_query(text("SELECT ts, action, detail FROM audit ORDER BY id DESC LIMIT :n"), c, params={"n": limit})
        df["when"] = df.ts.map(lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S"))
        return df[["when", "action", "detail"]]

    # ---------- students ----------
    def students_summary(self):
        sql = """SELECT u.id, u.name, u.created, u.fails, u.locked_until, COUNT(a.id) AS attempts,
                        AVG(a.score * 100.0 / NULLIF(a.maxscore, 0)) AS avg_pct, MAX(a.score * 100.0 / NULLIF(a.maxscore, 0)) AS best_pct,
                        COALESCE(SUM(a.flagged), 0) AS flagged, MAX(a.ts) AS last_ts
                 FROM users u LEFT JOIN attempts a ON a.user_id = u.id AND a.code <> 'PRACTICE'
                 GROUP BY u.id, u.name, u.created, u.fails, u.locked_until ORDER BY u.name"""
        with self.engine.connect() as c: df = pd.read_sql_query(text(sql), c)
        for col in ("avg_pct", "best_pct"): df[col] = pd.to_numeric(df[col], errors="coerce")      # students with no tests have no average
        df["joined"] = df.created.map(lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d"))
        df["locked"] = df.locked_until.fillna(0) > time.time()
        return df

    def set_pin_id(self, user_id, pin):
        if not PIN_RE.match(pin or ""): return "The PIN must be 4 to 8 digits."
        salt = secrets.token_bytes(16)
        with self.engine.begin() as c:
            n = c.execute(users.update().where(users.c.id == user_id).values(salt=salt.hex(), pin_hash=_hash(pin, salt), fails=0, locked_until=0)).rowcount
        return None if n else "No such student."

    def unlock(self, user_id):
        with self.engine.begin() as c: c.execute(users.update().where(users.c.id == user_id).values(fails=0, locked_until=0))

    def delete_student(self, user_id):
        with self.engine.begin() as c:
            for sql in ("DELETE FROM attempts WHERE user_id = :u", "DELETE FROM sessions WHERE user_id = :u", "DELETE FROM users WHERE id = :u"):
                c.execute(text(sql), {"u": user_id})
            c.execute(text("DELETE FROM inprog WHERE key LIKE :p"), {"p": f"{user_id}-%"})

    # ---------- attempts (all students) ----------
    def all_attempts(self, limit=5000):
        sql = """SELECT id, user_id, name, code, ts, score, maxscore, accuracy, total_time, correct, wrong, skipped,
                        flagged, switches, submit_reason, admin_note FROM attempts ORDER BY id DESC LIMIT :n"""
        with self.engine.connect() as c: df = pd.read_sql_query(text(sql), c, params={"n": limit})
        df["pct"] = (100 * df.score / df.maxscore.where(df.maxscore > 0)).round(1)
        return df

    def attempt_row(self, attempt_id):
        with self.engine.connect() as c:
            r = c.execute(attempts.select().where(attempts.c.id == attempt_id)).mappings().first()
        return dict(r) if r else None

    def delete_attempt(self, attempt_id):
        with self.engine.begin() as c: c.execute(text("DELETE FROM attempts WHERE id = :i"), {"i": attempt_id})

    def dismiss_flag(self, attempt_id, note):
        with self.engine.begin() as c:
            c.execute(attempts.update().where(attempts.c.id == attempt_id).values(flagged=0, admin_note=note or "flag dismissed by admin"))

    def purge_attempts(self):
        with self.engine.begin() as c: return c.execute(text("DELETE FROM attempts")).rowcount

    def question_stats(self, code):
        """How every question of one exam went across all students (hardest first)."""
        with self.engine.connect() as c: rows = c.execute(text("SELECT detail FROM attempts WHERE code = :c AND detail IS NOT NULL"), {"c": code}).all()
        recs = []
        for (dj,) in rows:
            try: det = json.loads(dj)
            except ValueError: continue
            for d in det: recs.append(dict(question=d.get("question", ""), topic=d.get("topic", ""), status=d.get("Status", ""), time=d.get("time", 0)))
        if not recs: return pd.DataFrame(columns=["Question", "Topic", "Answered", "Correct %", "Skipped %", "Avg time s"])
        df = pd.DataFrame(recs); g = df.groupby(["question", "topic"])
        out = g.agg(Answered=("status", "count"), correct=("status", lambda x: (x == "Correct").mean() * 100),
                    skipped=("status", lambda x: (x == "Skipped").mean() * 100), t=("time", "mean")).reset_index()
        out = out.rename(columns={"question": "Question", "topic": "Topic", "correct": "Correct %", "skipped": "Skipped %", "t": "Avg time s"}).round(1)
        return out.sort_values(["Correct %", "Answered"]).reset_index(drop=True)

    # ---------- exams stored in the database (so an admin can add one without touching GitHub) ----------
    def exam_put(self, code, raw, title, n_questions, minutes):
        with self.engine.begin() as c:
            c.execute(text("""INSERT INTO exams(code, title, questions, minutes, created, data) VALUES(:c, :t, :q, :m, :n, :d)
                              ON CONFLICT(code) DO UPDATE SET title = excluded.title, questions = excluded.questions, minutes = excluded.minutes,
                              created = excluded.created, data = excluded.data"""),
                      {"c": code, "t": title, "q": n_questions, "m": minutes, "n": time.time(), "d": json.dumps(raw)})

    def exam_list(self):
        with self.engine.connect() as c: rows = c.execute(text("SELECT code, title, questions, minutes FROM exams ORDER BY code")).all()
        return [dict(code=r[0], title=r[1] or "", questions=r[2] or 0, minutes=r[3] or 60) for r in rows]

    def exam_get(self, code):
        with self.engine.connect() as c: r = c.execute(text("SELECT data FROM exams WHERE lower(code) = lower(:c)"), {"c": code}).first()
        return json.loads(r[0]) if r else None

    def exam_delete(self, code):
        with self.engine.begin() as c: c.execute(text("DELETE FROM exams WHERE code = :c"), {"c": code})

    # ---------- "report a wrong question" ----------
    def report_add(self, user_id, name, exam_code, d, reason, note):
        """d = one question of a finished attempt. Returns False if this student already reported this question."""
        h = qhash(d["question"])
        with self.engine.begin() as c:
            if c.execute(text("SELECT 1 FROM reports WHERE user_id = :u AND exam_code = :e AND qhash = :h"), {"u": user_id, "e": exam_code, "h": h}).first():
                return False
            c.execute(reports.insert().values(ts=time.time(), exam_code=exam_code, qhash=h, question=d["question"], options=json.dumps(d["options"]),
                                              correct_idx=d["answer"], chosen_idx=d.get("user"), user_id=user_id, name=name, reason=reason,
                                              note=(note or "")[:300], status="open", admin_note=""))
        return True

    def my_reported(self, user_id, exam_code):
        with self.engine.connect() as c:
            return {r[0] for r in c.execute(text("SELECT qhash FROM reports WHERE user_id = :u AND exam_code = :e"), {"u": user_id, "e": exam_code}).all()}

    def reports_df(self):
        with self.engine.connect() as c:
            df = pd.read_sql_query(text("SELECT * FROM reports ORDER BY id DESC"), c)
        df["when"] = df.ts.map(lambda t: datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M"))
        return df

    def report_open_count(self):
        with self.engine.connect() as c: return c.execute(text("SELECT COUNT(DISTINCT exam_code || qhash) FROM reports WHERE status = 'open'")).scalar() or 0

    def report_set_group(self, exam_code, h, status, note=""):
        """Marks every report of one question (in one exam) as open / fixed / dismissed."""
        with self.engine.begin() as c:
            return c.execute(text("UPDATE reports SET status = :s, admin_note = :n WHERE exam_code = :e AND qhash = :h"), {"s": status, "n": note, "e": exam_code, "h": h}).rowcount

    def report_delete_group(self, exam_code, h):
        with self.engine.begin() as c: c.execute(text("DELETE FROM reports WHERE exam_code = :e AND qhash = :h"), {"e": exam_code, "h": h})

    # ---------- per-exam rules: opening/closing time, attempts allowed, when answers are shown ----------
    def rules_all(self):
        with self.engine.connect() as c: rows = c.execute(text("SELECT code, opens, closes, max_attempts, show_answers FROM exam_rules")).all()
        return {r[0].lower(): dict(code=r[0], opens=r[1], closes=r[2], max_attempts=r[3], show_answers=r[4] or "always") for r in rows}

    def rule_set(self, code, opens, closes, max_attempts, show_answers):
        with self.engine.begin() as c:
            c.execute(text("""INSERT INTO exam_rules(code, opens, closes, max_attempts, show_answers) VALUES(:c, :o, :x, :m, :s)
                              ON CONFLICT(code) DO UPDATE SET opens = excluded.opens, closes = excluded.closes, max_attempts = excluded.max_attempts, show_answers = excluded.show_answers"""),
                      {"c": code.lower(), "o": opens, "x": closes, "m": max_attempts or None, "s": show_answers})

    def rule_clear(self, code):
        with self.engine.begin() as c: c.execute(text("DELETE FROM exam_rules WHERE code = :c"), {"c": code.lower()})

    # ---------- adding many students at once (admin) ----------
    def bulk_register(self, lines):
        """lines: list of 'Name' or 'Name, PIN'. Returns rows of (name, pin, status). A missing PIN is generated."""
        out, seen = [], set()
        for raw in lines[:300]:
            raw = raw.strip()
            if not raw: continue
            name, _, pin = (p.strip() for p in raw.partition(","))
            if not pin: pin = f"{secrets.randbelow(10 ** 6):06d}"
            key = re.sub(r"\s+", " ", name).lower()
            if key in seen: out.append((name, "", "duplicate in this list")); continue
            seen.add(key)
            u, err = self.register(name, pin)
            out.append((name, pin if u else "", "created" if u else err))
        return out

    # ---------- backup and restore ----------
    def export_all(self):
        """Everything worth keeping, as plain data: accounts (PINs stay scrambled), results, exams added in the dashboard, rules, settings, reports."""
        out = {"format": 1, "created": time.time(), "tables": {}}
        with self.engine.connect() as c:
            for t in (users, attempts, exams, exam_rules, settings, reports):
                rows = [dict(r) for r in c.execute(t.select()).mappings().all()]
                if t.name == "settings": rows = [r for r in rows if not r["key"].startswith("_")]      # sign-in lock counters are not data
                out["tables"][t.name] = rows
        return out

    def restore_all(self, data):
        """Puts a backup into this database. Only allowed when it holds no students, attempts or reports yet, so nothing is overwritten.
        Exams, rules and settings that already exist here are kept. Returns an error text, or None on success."""
        if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("tables"), dict):
            return "This is not a backup file made by this app."
        with self.engine.begin() as c:
            if any(c.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar() for t in ("users", "attempts", "reports")):
                return "A restore only works into an empty database. This one already has students or results."
            for t, key in ((users, None), (attempts, None), (reports, None), (exams, "code"), (exam_rules, "code"), (settings, "key")):
                rows = [{k: v for k, v in r.items() if k in t.c} for r in data["tables"].get(t.name, [])]
                if key:
                    have = {r[0] for r in c.execute(text(f"SELECT {key} FROM {t.name}")).all()}
                    rows = [r for r in rows if r.get(key) not in have]
                if rows: c.execute(t.insert(), rows)
            if self.kind == "postgres":       # the id counters must continue after the restored rows
                for name in ("users", "attempts", "reports"):
                    c.execute(text(f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), COALESCE((SELECT MAX(id) FROM {name}), 0) + 1, false)"))
        return None
