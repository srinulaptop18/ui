"""RRB ALP CBT-1 mock test, premium edition. Run: streamlit run app.py"""
import base64, hmac, html, json, math, os, uuid, random, re, time
from datetime import datetime
from pathlib import Path
import pandas as pd
import inspect
import streamlit as st
from zoneinfo import ZoneInfo
import streamlit.components.v1 as components

import admin
import store

ROOT = Path(__file__).parent
EXAMS = ROOT / "exams"
CODE_RE = re.compile(r"^[A-Za-z0-9_\-]{2,60}$")   # letters, digits, - and _ only (blocks path tricks)
NEG_RRB = 1 / 3
SHORT = {"Mathematics": "Maths", "General Science": "Science", "General Awareness": "GA"}
s = st.session_state
FLAG_AT = 3          # default; the real value comes from the admin settings (set again below)
RADIO_KW = {"width": "stretch"} if "width" in inspect.signature(st.radio).parameters else {}   # full-width answer cards
st.set_page_config(page_title="RRB ALP CBT-1 Mock", layout="wide", initial_sidebar_state="collapsed")

def normalize(raw, code):
    """Accept {"questions":[...]} or a bare list; tolerate common key/answer styles."""
    if isinstance(raw, list):
        raw = {"questions": raw}
    qs = raw.get("questions") if isinstance(raw, dict) else None
    if not qs:
        raise ValueError("Exam file has no questions.")
    out, ints = [], []
    for n, q in enumerate(qs, 1):
        opts = q.get("options") or q.get("choices")
        if isinstance(opts, dict):
            opts = [opts[k] for k in sorted(opts)]
        text = q.get("question") or q.get("text") or q.get("q")
        if not text or not opts or len(opts) != 4:
            raise ValueError(f"Question {n}: needs question text and exactly 4 options.")
        ans = q.get("answer", q.get("correct_answer", q.get("correct", q.get("correct_option"))))
        if ans is None:
            raise ValueError(f"Question {n}: no answer key found.")
        out.append(dict(question=str(text), options=[str(o) for o in opts], _ans=ans,
                        section=q.get("section") or q.get("subject") or "General",
                        topic=q.get("topic") or q.get("chapter") or q.get("section") or "General",
                        difficulty=q.get("difficulty") or "Medium",
                        explanation=q.get("explanation") or q.get("solution") or "No explanation provided."))
        if isinstance(ans, int) and not isinstance(ans, bool):
            ints.append(ans)
    one_based = bool(ints) and min(ints) >= 1 and max(ints) <= 4 and len(ints) == len(out) and 0 not in ints
    for n, q in enumerate(out, 1):
        a = q.pop("_ans")
        if isinstance(a, int):
            a = a - 1 if one_based else a
        else:
            a = str(a).strip()
            if a.upper() in ("A", "B", "C", "D"):
                a = "ABCD".index(a.upper())
            elif a.isdigit():
                a = int(a) - 1 if one_based else int(a)
            elif a in q["options"]:
                a = q["options"].index(a)
            else:
                raise ValueError(f"Question {n}: answer '{a}' doesn't match any option.")
        if not 0 <= a <= 3:
            raise ValueError(f"Question {n}: answer index out of range.")
        q["answer"] = a
    return dict(code=code, title=raw.get("title", f"RRB ALP CBT-1 Mock - {code}") if isinstance(raw, dict) else code,
                duration_minutes=raw.get("duration_minutes", 60), marks_per_question=raw.get("marks_per_question", 1),
                negative_marking=raw.get("negative_marking", 0.0), questions=out)

RESERVED = {"questions", "package", "package-lock", "tsconfig", "manifest", "secrets"}   # json files that are not exams

def exam_files():
    """Exam .json files from the exams/ folder and from the main folder next to app.py (flat layout)."""
    seen = {}
    for d in (EXAMS, ROOT):
        if d.is_dir():
            for f in sorted(d.glob("*.json")):
                if f.stem.lower() not in RESERVED and not f.name.startswith(".") and f.stem.lower() not in seen:
                    seen[f.stem.lower()] = (f, d == ROOT)
    return list(seen.values())          # [(path, found_in_main_folder)]

def find_exam(code):
    for f, _ in exam_files():
        if f.stem.lower() == code.lower(): return f

# ---------------- storage and accounts (store.py) ----------------
def _secret(name):
    try: v = st.secrets.get(name)
    except Exception: v = None
    return v or os.environ.get(name)

ADMIN_PW = _secret("ADMIN_PASSWORD")            # set in Streamlit Secrets; without it the admin area is switched off

@st.cache_resource
def get_store():
    """Hosted Postgres if a DATABASE_URL secret exists, otherwise a local SQLite file."""
    return store.Store(_secret("DATABASE_URL") or f"sqlite:///{ROOT / 'history.db'}")

try:
    STORE = get_store()
except Exception as e:      # never show the connection string
    st.error("The database is not answering right now.")
    st.markdown("**If you run this app:** open your Supabase (or Neon) dashboard and check that the project is not paused. Free projects pause after about a week "
                f"without use. Restore it, then press Try again. If it keeps failing, check the `DATABASE_URL` secret. (Technical detail: {type(e).__name__})")
    st.button("🔄 Try again", key="db_retry"); st.stop()

@st.cache_data(ttl=5, show_spinner=False)
def _settings_cached():
    return STORE.get_settings()          # admin settings: flag limit, auto-submit, sign-ups, announcement, hidden exams

def cfg():
    return _settings_cached()

def hosted():
    """True when the app is open on a public web address and not on your own computer."""
    try: host = (st.context.headers.get("host") or "").lower()
    except Exception: host = ""
    return bool(host) and not host.startswith(("localhost", "127.0.0.1", "[::1]", "0.0.0.0"))

def ephemeral_warning():
    """On a public address without a database, everything is erased when the app sleeps. Say so loudly."""
    if hosted() and not STORE.persistent:
        st.warning("⚠️ **Test mode:** accounts and scores on this app are NOT saved permanently. They are erased when the app goes to sleep or restarts. "
                   "Please tell the teacher to finish the setup.")

FLAG_AT = int(cfg()["flag_limit"])

@st.cache_data(ttl=5, show_spinner=False)
def _rules_cached():
    return STORE.rules_all()             # per-exam rules: opening/closing time, attempts allowed, when answers are shown

def settings_changed():
    _settings_cached.clear(); _rules_cached.clear()

def tz():
    try: return ZoneInfo(cfg()["timezone"])
    except Exception: return ZoneInfo("UTC")

def when_text(ts):
    return datetime.fromtimestamp(ts, tz()).strftime("%a %d %b, %I:%M %p")

def exam_access(code):
    """Can this student start this exam now? -> (state, rule, attempts used). State: open / not_yet / closed / no_attempts."""
    used = sum(v[0] for k, v in STORE.attempt_stats(s.user["id"]).items() if k.lower() == code.lower())
    r = _rules_cached().get(code.lower())
    return store.rule_state(r, used, time.time()), r, used

def access_message(state, r):
    r = r or {}
    if state == "not_yet": return f"This exam opens {when_text(r['opens'])}."
    if state == "closed": return "This exam is closed."
    if state == "no_attempts": return f"You have used all {r.get('max_attempts')} attempt(s) of this exam."
    return ""

def access_note(state, r, used):
    r = r or {}
    if state == "not_yet": return f"🕒 Opens {when_text(r['opens'])}"
    if state == "closed": return "🔒 Closed"
    if state == "no_attempts": return f"🔁 No attempts left ({used} of {r['max_attempts']} used)"
    bits = ([f"closes {when_text(r['closes'])}"] if r.get("closes") else []) + ([f"{r['max_attempts'] - used} of {r['max_attempts']} attempt(s) left"] if r.get("max_attempts") else [])
    return "⏳ " + " · ".join(bits) if bits else ""

def answers_open(code):
    return store.answers_visible(_rules_cached().get(code.lower()), time.time())

def answers_note(code):
    r = _rules_cached().get(code.lower()) or {}
    if r.get("show_answers") == "after_close" and r.get("closes"): return f"The correct answers and explanations will be shown after the exam closes ({when_text(r['closes'])})."
    return "The teacher has chosen not to show the correct answers for this exam."

def exam_catalog():
    """Every exam: stored in the database (added by an admin) or a .json file. A database exam replaces a file with the same code."""
    rows = {}
    for f, from_root in exam_files():
        try:
            raw = json.loads(f.read_text(encoding="utf-8-sig")); qs = raw if isinstance(raw, list) else raw.get("questions", [])
            if from_root and not (isinstance(qs, list) and qs): continue      # other json files in the main folder are not exams
            rows[f.stem.lower()] = dict(code=f.stem, questions=len(qs), minutes=60 if isinstance(raw, list) else raw.get("duration_minutes", 60),
                                        title="" if isinstance(raw, list) else raw.get("title", ""), source="file")
        except (ValueError, OSError, AttributeError):
            if not from_root: rows[f.stem.lower()] = dict(code=f.stem, questions=0, minutes=0, title="⚠ unreadable file", source="file")
    for e in STORE.exam_list():
        key = e["code"].lower(); rows[key] = dict(e, source="database", also_file=bool(rows.get(key, {}).get("source") == "file"))
    return sorted(rows.values(), key=lambda r: r["code"], reverse=True)

def file_exam_raw(code):
    """The exam exactly as it is in the .json file (None if there is no such file)."""
    f = find_exam(code)
    try: return json.loads(f.read_text(encoding="utf-8-sig")) if f else None
    except (ValueError, OSError): return None

def exam_raw(code):
    """The exam as students get it: the database copy if there is one, otherwise the file."""
    raw = STORE.exam_get(code)
    return raw if raw is not None else file_exam_raw(code)

def load_exam(code):
    if not CODE_RE.match(code):
        return None, "Code can contain only letters, numbers, - and _ (e.g. TECH-20260313-S1)."
    nope = "No exam found for this code. Pick one from the available exams below."
    if code.lower() in {h.lower() for h in cfg()["hidden_exams"]}: return None, nope
    state, r, _ = exam_access(code)
    if state != "open": return None, access_message(state, r)
    raw = STORE.exam_get(code)
    if raw is not None:
        canon = next((e["code"] for e in STORE.exam_list() if e["code"].lower() == code.lower()), code)
        try: return normalize(raw, canon), None
        except ValueError as e: return None, f"Exam problem: {e}"
    f = find_exam(code)
    if not f: return None, nope
    try:
        return normalize(json.loads(f.read_text(encoding="utf-8-sig")), f.stem), None
    except (ValueError, json.JSONDecodeError) as e:
        return None, f"Exam file problem: {e}"

def list_exams():
    hist = STORE.attempt_stats(s.user["id"]); hidden = {h.lower() for h in cfg()["hidden_exams"]}; rl, now = _rules_cached(), time.time()
    rows = []
    for e in exam_catalog():
        if e["code"].lower() in hidden: continue
        n, best = hist.get(e["code"], (0, None))
        r = rl.get(e["code"].lower()); state = store.rule_state(r, n, now)
        rows.append({"Code": e["code"], "Questions": e["questions"], "Minutes": e["minutes"], "Title": e["title"],
                     "Attempts": n, "Best %": round(best, 1) if best is not None else None, "State": state, "Note": access_note(state, r, n)})
    return pd.DataFrame(rows)

def analyse(exam, answers, qtime):
    Q = exam["questions"]; target = exam["duration_minutes"] * 60 / len(Q)   # benchmark secs per question
    rows, det = [], []
    for i, q in enumerate(Q):
        a, t = answers.get(i), qtime[i]
        if a is None: stt, cat = "Skipped", "Skipped"
        elif a == q["answer"]: stt, cat = "Correct", "Fast & correct" if t <= target else "Slow & correct"
        else: stt, cat = "Wrong", "Slow & wrong" if t > target else "Fast & wrong"
        rows.append(dict(No=i+1, Section=q["section"], Topic=q["topic"], Difficulty=q["difficulty"], Status=stt, Category=cat, Time=round(t, 1)))
        det.append(dict(q, user=a, Status=stt, Category=cat, time=round(t, 1)))
    return pd.DataFrame(rows), det, target

def clean(t):
    for a, b in {"×": "x", "÷": "/", "–": "-", "—": "-", "…": "...", "’": "'", "‘": "'", "“": '"', "”": '"', "₹": "Rs ",
                 "≤": "<=", "≥": ">=", "°": " deg", "²": "^2", "³": "^3", "√": "sqrt"}.items():
        t = str(t).replace(a, b)
    return t.encode("latin-1", "replace").decode("latin-1")

def make_pdf(title, summary, sec, top, det, show_answers=True):
    from fpdf import FPDF
    pdf = FPDF(); pdf.set_auto_page_break(True, 15); pdf.add_page()
    def w(txt, size=10, bold=False, font="Helvetica"):
        pdf.set_font(font, "B" if bold else "", size); pdf.multi_cell(0, 5.5, clean(txt), new_x="LMARGIN", new_y="NEXT")
    w(title, 15, True); w(summary); pdf.ln(2)
    w("Section-wise", 12, True); w(sec.to_string(index=False), 8, font="Courier"); pdf.ln(2)
    w("Topic-wise", 12, True); w(top.to_string(index=False), 8, font="Courier"); pdf.ln(3)
    w("Question-wise analysis", 12, True)
    for i, d in enumerate(det, 1):
        you = d["options"][d["user"]] if d["user"] is not None else "Not attempted"
        w(f"Q{i} [{d['Status']}] {d['section']} / {d['topic']} / {d['difficulty']} / {d['time']}s", 10, True)
        w(d["question"]); w(f"Your answer: {you}")
        if show_answers: w(f"Correct answer: {d['options'][d['answer']]}"); w(f"Explanation: {d['explanation']}")
        pdf.ln(2)
    return bytes(pdf.output())

def report_frame(det, show_answers=True):
    """The question-wise table of a result, for the CSV download. Correct answers and explanations are left out when the teacher holds them back."""
    df = pd.DataFrame([dict(No=i+1, Section=d["section"], Topic=d["topic"], Difficulty=d["difficulty"], Question=d["question"],
                            YourAnswer=d["options"][d["user"]] if d["user"] is not None else "Not attempted",
                            CorrectAnswer=d["options"][d["answer"]], Status=d["Status"], Category=d["Category"],
                            TimeSec=d["time"], Explanation=d["explanation"]) for i, d in enumerate(det)])
    return df if show_answers else df.drop(columns=["CorrectAnswer", "Explanation"])

def start(exam, name=None):
    n, now = len(exam["questions"]), time.time()
    s.update(exam=exam, answers={}, marked=set(), visited={0}, qtime=[0.0]*n, cur=0, last=now, start=now,
             submitted=False, end=None, saved=False, confirm=False, name=name or s.user["name"],
             tab_switches=0, flagged=False, switch_log=[], last_switch_t=0.0)
    s.pop("pending", None); s.pop("_ip_tag", None)

def flush():
    now = time.time(); s.qtime[s.cur] += now - s.last; s.last = now

def goto(i):
    flush(); s.cur = i; s.visited.add(i)

def sid():
    """Private id kept in the page URL (?sid=...). A refresh keeps it; other visitors get their own."""
    if "sid" not in s:
        q = st.query_params.get("sid", "")
        if not re.fullmatch(r"[A-Za-z0-9]{8,32}", q or ""):
            q = uuid.uuid4().hex; st.query_params["sid"] = q
        s.sid = q
    return s.sid

def pkey():
    return f"{s.user['id']}-{sid()}"       # an unfinished exam belongs to one student in one browser session

def inprog_save():
    qt = list(s.qtime); qt[s.cur] += time.time() - s.last
    state = dict(answers=s.answers, marked=sorted(s.marked), visited=sorted(s.visited), qtime=qt, cur=s.cur, start=s.start, name=s.name,
                 switches=s.get("tab_switches", 0), flagged=bool(s.get("flagged")), switch_log=s.get("switch_log", []))
    tag = (pkey(), s.exam["code"], len(s.exam["questions"]))
    if s.get("_ip_tag") != tag or not STORE.inprog_save(pkey(), state):        # the exam itself is stored once, then only the answers
        STORE.inprog_save(pkey(), state, exam=s.exam); s._ip_tag = tag

def inprog_load():
    return STORE.inprog_load(pkey())

def inprog_clear():
    STORE.inprog_clear(pkey())

def login_user(u):
    """Signs in. The session id is replaced, so an old link can never be reused."""
    s.sid = uuid.uuid4().hex; st.query_params["sid"] = s.sid
    STORE.bind_session(s.sid, u["id"]); s.user = u

def sign_out():
    STORE.end_session(sid()); s.clear()

def submit(reason="manual"):          # reason: manual | time | tab
    if not s.submitted:
        flush(); s.submitted = True; s.end = time.time(); s.submit_reason = reason; inprog_clear()

def resume(d):
    s.update(exam=d["exam"], answers={int(k): v for k, v in d["answers"].items()}, marked=set(d["marked"]),
             visited=set(d["visited"]), qtime=d["qtime"], cur=d["cur"], last=time.time(), start=d["start"],
             submitted=False, end=None, saved=False, confirm=False, name=d["name"],
             tab_switches=d.get("switches", 0), flagged=d.get("flagged", False), switch_log=d.get("switch_log", []), last_switch_t=0.0)
    s.pop("pending", None); s.pop("_ip_tag", None)
    if time.time() - d["start"] >= d["exam"]["duration_minutes"] * 60:
        submit("time")          # time ran out while the page was closed

def record_switch():
    """Called when the browser reports that the student left this tab/window and came back."""
    if s.get("submitted") or time.time() - s.get("last_switch_t", 0.0) < 2: return     # ignore duplicates within 2 s
    s.last_switch_t = time.time()
    s.tab_switches = s.get("tab_switches", 0) + 1
    s.switch_log = list(s.get("switch_log", [])) + [datetime.now().strftime("%H:%M:%S")]
    if s.tab_switches >= FLAG_AT:
        s.flagged = True                       # limit reached: flag the attempt ...
        if cfg()["auto_submit"]: submit("tab")  # ... and submit it automatically, unless the admin turned that off

def save_answer(i):
    v = s.get(f"opt{i}")
    if v is not None: s.answers[i] = v

# ---------------- progress & practice page ----------------
def do_clear(scope):
    n = STORE.clear_attempts(s.user["id"], None if scope.startswith("Everything") else scope.split(": ", 1)[1])
    s.clear_sure = False; s.clear_scope = "Everything (all attempts and scores)"
    s.hist_msg = f"Deleted {n} attempt{'s' if n != 1 else ''}."

def clear_panel(att):
    st.divider()
    with st.container(border=True, key="clearbox"):
        st.markdown("#### 🗑 Clear history")
        st.caption("Deletes YOUR saved attempts, scores and progress. Other students' results and the exam files are not touched.")
        scope = st.selectbox("What to clear", ["Everything (all attempts and scores)"] + [f"Only exam: {c}" for c in sorted(att.code.unique())],
                             key="clear_scope")
        sure = st.checkbox("I understand this cannot be undone", key="clear_sure")
        st.button("Delete selected history", disabled=not sure, key="clear_btn", on_click=do_clear, args=(scope,))

def progress():
    if s.get("hist_msg"): st.success(s.pop("hist_msg"))
    att = STORE.attempts_df(s.user["id"])
    if att.empty:
        st.info("No attempts yet. Finish a test and it will appear here."); return
    _progress(att)
    clear_panel(att)

def topic_bars(t, n=6):
    out = ""
    for _, r in t.head(n).iterrows():
        acc = r["Accuracy %"]; cls = "lo" if acc < 50 else "mid" if acc < 75 else "hi"
        out += (f"<div class='tb'><div class='tbh'><span>{html.escape(str(r.topic))}</span><b>{acc:.0f}%</b></div>"
                f"<div class='tbt'><div class='{cls}' style='width:{max(acc, 3):.0f}%'></div></div><small>{int(r.Correct)} of {int(r.Questions)} correct</small></div>")
    return out

def _progress(att):
    real = att[att.code != "PRACTICE"].copy()
    latest = {}
    for code, dj in zip(att.code, att.detail):   # latest result per question wins
        if code != "PRACTICE" and not answers_open(code): continue       # the teacher is holding back this exam's answers: no practice from it
        for d in json.loads(dj): latest[d["question"]] = d
    pool = [d for d in latest.values() if d["Status"] != "Correct" or d["Category"] == "Slow & correct"]
    if not real.empty:
        real["Score %"] = (100 * real.score / real.maxscore).round(1)
        flagged = int(real["flagged"].fillna(0).sum()) if "flagged" in real else 0
        st.markdown(f"""<div class="stats"><div><span>{len(real)}</span>Tests taken</div><div><span>{real['Score %'].mean():.0f}%</span>Average score</div>
          <div><span>{real['Score %'].max():.0f}%</span>Best score</div><div><span>{real.accuracy.mean():.0f}%</span>Average accuracy</div>
          <div><span>{flagged}</span>Flagged attempts</div></div>""", unsafe_allow_html=True)
    # practice panel first: it is the thing people come here to do
    with st.container(border=True, key="practicebox"):
        if not pool:
            st.markdown("#### 🎯 Practice")
            st.success("Nothing to revise. Everything was answered correctly and quickly.")
        else:
            p1, p2, p3 = st.columns([3, 1.1, 1.3], vertical_alignment="center")
            p1.markdown(f"#### 🎯 Practice your weak spots\n**{len(pool)}** questions are waiting: the ones you got wrong, skipped or answered slowly.")
            n = p2.number_input("How many?", 1, len(pool), min(30, len(pool)), key="prac_n")
            if p3.button("▶ Start practice", type="primary", width="stretch", key="prac_go"):
                random.shuffle(pool)
                qs = [{k: d[k] for k in ("question", "options", "answer", "section", "topic", "difficulty", "explanation")} for d in pool[:n]]
                start(dict(code="PRACTICE", title="Practice: my wrong & slow questions", duration_minutes=max(5, math.ceil(n * 0.8)),
                           marks_per_question=1, negative_marking=0.0, questions=qs)); st.rerun()
    if real.empty: return
    rows = [dict(topic=d["topic"], ok=d["Status"] == "Correct") for dj in real.detail for d in json.loads(dj)]
    t = pd.DataFrame(rows).groupby("topic").ok.agg(Questions="count", Correct="sum").reset_index()
    t["Accuracy %"] = (100 * t.Correct / t.Questions).round(1); t = t.sort_values("Accuracy %")
    cl, cr = st.columns([1.6, 1], gap="large")
    with cl, st.container(border=True, key="trendbox"):
        st.markdown("#### 📈 Your trend")
        st.caption("Score % and accuracy % across your tests, oldest to newest")
        st.line_chart(real.reset_index(drop=True).rename(columns={"accuracy": "Accuracy %"})[["Score %", "Accuracy %"]])
    with cr, st.container(border=True, key="focusbox"):
        st.markdown("#### 🎯 Focus topics")
        st.caption("Your lowest accuracy first")
        st.markdown(topic_bars(t), unsafe_allow_html=True)
    with st.expander("📚 All topics (weakest first)"):
        st.dataframe(t, width="stretch", hide_index=True)
    with st.expander("📜 Attempt history"):
        real["Proctoring"] = real["flagged"].map(lambda v: "—" if pd.isna(v) else ("🚩 Flagged" if v == 1 else "✔ Clean")) if "flagged" in real else "—"
        st.dataframe(real[["ts", "code", "score", "maxscore", "correct", "wrong", "skipped", "accuracy", "Proctoring"]].iloc[::-1],
                     width="stretch", hide_index=True)


FS_HTML = """<style>body{margin:0}button{width:100%;height:42px;border:1px solid rgba(201,162,74,.75);border-radius:12px;cursor:pointer;font:600 14px Poppins,Segoe UI,sans-serif;
color:#f6e9c5;background:linear-gradient(135deg,#0b2545,#13315c);box-shadow:0 4px 12px rgba(11,37,69,.28)}button:hover{filter:brightness(1.1)}</style>
<button id="b">⛶ Full screen</button>
<script>
const d = window.parent.document, b = document.getElementById('b');
const upd = () => { b.textContent = d.fullscreenElement ? '🗗 Exit full screen' : '⛶ Full screen'; };
b.onclick = () => { try { d.fullscreenElement ? d.exitFullscreen() : d.documentElement.requestFullscreen(); }
                    catch (e) { b.textContent = 'Press F11 for full screen'; } };
d.addEventListener('fullscreenchange', upd); upd();
window.addEventListener('pagehide', () => d.removeEventListener('fullscreenchange', upd));
</script>"""

def _embed(page, height):
    if hasattr(st, "iframe"): st.iframe(page, height=height)       # newer Streamlit
    else: components.html(page, height=height)                       # older Streamlit

REASONS = {"manual": "Submitted by the candidate", "time": "Auto-submitted: time was up", "tab": "Auto-submitted: tab-switch limit reached"}

def proctor_card(m):
    bad, n = m["flagged"], m["switches"]
    sub = (f"The candidate left the exam tab {n} times (limit {FLAG_AT}). " + ("The exam was submitted automatically and flagged for review." if m["reason"] == "tab" else "The attempt was flagged for review.")
           if bad else ("No violations were detected during this attempt." if not n else f"{n} tab switch{'es' if n != 1 else ''} detected, below the flag limit of {FLAG_AT}."))
    times = ", ".join(m["switch_log"]) if m["switch_log"] else "None"
    st.markdown(f"<div class='pcard {'bad' if bad else 'ok'}'><div class='pc-badge'>{'🚩' if bad else '🛡'}</div>"
                f"<div class='pc-main'><div class='pc-title'>PROCTORED · {'FLAGGED' if bad else 'CLEAN'}</div><div class='pc-sub'>{sub}</div></div>"
                f"<div class='pc-stats'><div><small>TAB SWITCHES</small><b>{n} / {FLAG_AT}</b></div>"
                f"<div><small>SUBMISSION</small><b>{REASONS.get(m['reason'], REASONS['manual'])}</b></div>"
                f"<div><small>SWITCH TIMES</small><b>{times}</b></div></div></div>", unsafe_allow_html=True)

def fs_button():
    _embed(FS_HTML, 46)

# Runs in the browser: when the student leaves the tab/window and returns, it clicks a hidden Streamlit button.
# A click inside this page's own iframes (e.g. the full-screen button) is NOT counted, because the page keeps focus.
WATCH_HTML = """<script>
(function () {
  var P = window.parent, D = P.document, old = P.__tabWatch;
  if (old) { D.removeEventListener('visibilitychange', old.v); P.removeEventListener('blur', old.b); P.removeEventListener('focus', old.f); D.removeEventListener('keydown', old.k); }
  var st = (old && old.st) || {left: false};
  function press(sel) { try { var b = D.querySelector(sel); if (b && !b.disabled) { b.click(); return true; } } catch (e) {} return false; }
  function left() { st.left = true; }
  function back() { if (st.left) { st.left = false; press('.st-key-tabswitch_btn button'); } }
  var v = function () { if (D.hidden) left(); else back(); };
  var b = function () { setTimeout(function () { if (D.hidden || !D.hasFocus()) left(); }, 250); };
  var f = function () { back(); };
  // keyboard: A-D or 1-4 answer, N next, P previous, M mark for review, X clear
  var k = function (e) {
    if (e.ctrlKey || e.altKey || e.metaKey || e.repeat) return;
    var t = D.activeElement, tag = t && t.tagName, key = (e.key || '').toLowerCase();
    if (key.length !== 1) return;
    if (tag === 'TEXTAREA' || tag === 'SELECT' || (t && t.isContentEditable) || (tag === 'INPUT' && t.type !== 'radio' && t.type !== 'checkbox')) return;
    var n = 'abcd'.indexOf(key); if (n < 0) n = '1234'.indexOf(key);
    if (n >= 0) { var L = D.querySelectorAll('[data-testid="stRadio"] div[role="radiogroup"] label'); if (L[n]) { L[n].click(); e.preventDefault(); } return; }
    var m = {n: 'nextq', p: 'prevq', m: 'mark', x: 'clear'}[key];
    if (m && press('.st-key-' + m + ' button')) e.preventDefault();
  };
  D.addEventListener('visibilitychange', v); P.addEventListener('blur', b); P.addEventListener('focus', f); D.addEventListener('keydown', k);
  P.__tabWatch = {v: v, b: b, f: f, k: k, st: st};
})();
</script>"""

def _svg_doc(body, label):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 390 112" width="390" height="112"><defs>'
            '<pattern id="sl" width="13" height="6" patternUnits="userSpaceOnUse"><rect width="8" height="6" fill="#4a382b"/></pattern>'
            '<linearGradient id="glass" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#e0f2fe"/><stop offset="1" stop-color="#6cb8e6"/></linearGradient>'
            '<linearGradient id="shade" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".5"/>'
            '<stop offset=".45" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".30"/></linearGradient></defs>'
            '<rect x="382" y="5" width="4" height="84" fill="#7b8794"/><rect x="368" y="7" width="30" height="3" fill="#7b8794"/>'
            '<line x1="0" y1="9" x2="390" y2="9" stroke="#cbd5e1" stroke-width="1.6"/>'
            '<rect x="0" y="86" width="390" height="14" fill="#7a6e62"/><rect x="0" y="88" width="390" height="6" fill="url(#sl)"/>'
            '<rect x="0" y="85.5" width="390" height="2.4" fill="#d5dbe3"/><rect x="0" y="87.9" width="390" height="1" fill="#59606b"/>'
            '<rect x="0" y="100" width="390" height="12" fill="#2e2620"/>' + body +
            f'<text x="195" y="109.5" text-anchor="middle" font-family="Lora,Georgia,serif" font-size="10" font-weight="700" fill="#f3d9a0">{label}</text></svg>')
def _bogie(x, axles=3):
    out = f'<rect x="{x-6}" y="75" width="{axles*19+2}" height="8" rx="3" fill="#1f2937"/>'
    for i in range(axles):
        cx = x + 6 + i * 19
        out += f'<circle cx="{cx}" cy="79" r="7.5" fill="#111827"/><circle cx="{cx}" cy="79" r="5" fill="#374151"/><circle cx="{cx}" cy="79" r="2" fill="#9ca3af"/>'
    return out
def _pan(x):
    return (f'<rect x="{x}" y="30" width="26" height="3.5" fill="#64748b"/>'
            f'<path d="M{x+3} 30 L{x+14} 15 L{x+23} 30 M{x+9} 23 L{x+20} 23 M{x+14} 15 V11" stroke="#e5e7eb" stroke-width="2.2" fill="none" stroke-linejoin="round"/>'
            f'<rect x="{x+3}" y="8" width="22" height="3" rx="1.5" fill="#f1f5f9"/>')
def _louvres(x0, x1, step, y, h, dark, light):
    return "".join(f'<rect x="{x}" y="{y}" width="9" height="{h}" rx="1.5" fill="{dark}"/>'
                   + "".join(f'<rect x="{x+1}" y="{y+2+k*4}" width="7" height="1.2" fill="{light}"/>' for k in range((h - 3) // 4))
                   for x in range(x0, x1, step))
def _svg_wag12b():      # heavy electric freight locomotive: twin cabs, two pantographs, two 3-axle bogies
    return _svg_doc('<path d="M10 76 V40 Q10 33 18 33 H272 Q280 33 280 40 V76 Z" fill="#1e4fbf"/>'
                    '<rect x="10" y="60" width="270" height="6" fill="#f59e0b"/><rect x="10" y="67" width="270" height="2" fill="#fff" opacity=".85"/>'
                    '<rect x="128" y="27" width="22" height="7" rx="1" fill="#475569"/>'
                    + _louvres(62, 250, 15, 41, 19, "#12306b", "#4f78c9") +
                    '<rect x="20" y="38" width="30" height="15" rx="3" fill="url(#glass)" stroke="#0f2a63" stroke-width="2"/>'
                    '<rect x="242" y="38" width="30" height="15" rx="3" fill="url(#glass)" stroke="#0f2a63" stroke-width="2"/>'
                    '<path d="M10 76 V40 Q10 33 18 33 H272 Q280 33 280 40 V76 Z" fill="url(#shade)"/>'
                    '<rect x="10" y="74" width="270" height="3" fill="#1f2937"/>'
                    '<circle cx="14" cy="66" r="3" fill="#fde68a"/><circle cx="276" cy="66" r="3" fill="#fde68a"/>'
                    '<rect x="3" y="70" width="8" height="5" fill="#9ca3af"/><rect x="279" y="70" width="8" height="5" fill="#9ca3af"/>'
                    + _pan(86) + _pan(170) + _bogie(36) + _bogie(204), "WAG-12B · Freight")
def _svg_wap9():        # streamlined high-speed passenger locomotive
    body = "M10 76 V40 Q10 33 18 33 H206 Q252 34 286 60 L290 76 Z"
    return _svg_doc(f'<path d="{body}" fill="#f1f5f9"/><path d="M10 58 H282 L288 66 H10 Z" fill="#1d4ed8"/><path d="M10 66 H288 L289 70 H10 Z" fill="#f59e0b"/>'
                    + _louvres(62, 196, 13, 39, 17, "#94a3b8", "#e2e8f0") +
                    '<path d="M222 38 Q254 40 272 56 H222 Z" fill="#0f172a"/><path d="M227 41 Q248 43 262 52" stroke="#64748b" stroke-width="1.5" fill="none"/>'
                    '<rect x="20" y="38" width="26" height="14" rx="3" fill="url(#glass)" stroke="#475569" stroke-width="1.6"/>'
                    f'<path d="{body}" fill="url(#shade)"/><rect x="10" y="74" width="278" height="3" fill="#1f2937"/>'
                    '<circle cx="285" cy="66" r="3" fill="#fde68a"/><rect x="3" y="70" width="8" height="5" fill="#9ca3af"/>'
                    + _pan(112) + _bogie(34) + _bogie(196), "WAP-9 · Express")
def _svg_mmts():        # suburban electric multiple unit: three coaches with a driving cab at the front
    body = ""
    for i in range(3):
        x = 6 + i * 121; last = i == 2
        shape = (f"M{x} 76 V39 Q{x} 34 {x+6} 34 H{x+108} Q{x+124} 36 {x+126} 58 V76 Z" if last
                 else f"M{x} 76 V39 Q{x} 34 {x+6} 34 H{x+112} Q{x+118} 34 {x+118} 39 V76 Z")
        body += f'<path d="{shape}" fill="#f5c518"/><rect x="{x}" y="60" width="{126 if last else 118}" height="7" fill="#1e40af"/>'
        body += f'<rect x="{x+8}" y="29" width="{100 if not last else 90}" height="5" rx="2" fill="#cbd5e1"/><rect x="{x+30}" y="26" width="24" height="4" rx="1" fill="#94a3b8"/>'
        body += "".join(f'<rect x="{x+9+j*20}" y="40" width="14" height="14" rx="2" fill="url(#glass)" stroke="#1e3a8a" stroke-width="1.8"/>' for j in range(5 if not last else 4))
        if last: body += f'<path d="M{x+88} 38 H{x+108} Q{x+119} 39 {x+120} 52 H{x+88} Z" fill="#0f172a"/><circle cx="{x+122}" cy="64" r="3" fill="#fde68a"/>'
        body += f'<path d="{shape}" fill="url(#shade)"/><rect x="{x}" y="74" width="{118}" height="3" fill="#1f2937"/>'
        body += _bogie(x + 14, 2) + _bogie(x + 70, 2)
        if not last: body += f'<rect x="{x+118}" y="62" width="9" height="5" fill="#1f2937"/>'
    return _svg_doc(body + _pan(6 + 121 + 48), "MMTS · Suburban")
def _uri(svg): return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
def _hill_uri(color, y0, amp):
    d = f"M0 {y0} Q75 {y0-amp} 150 {y0-amp//3} T300 {y0-amp//2} T450 {y0-amp*2//3} T600 {y0} V140 H0Z"
    return _uri(f'<svg xmlns="http://www.w3.org/2000/svg" width="600" height="140" viewBox="0 0 600 140"><path d="{d}" fill="{color}"/></svg>')
def _cloud_uri():
    g = "".join(f'<g fill="#fff" opacity=".85"><ellipse cx="{x}" cy="{y}" rx="{w}" ry="{w//3}"/><ellipse cx="{x+w//2}" cy="{y-8}" rx="{w//2}" ry="{w//4}"/>'
                f'<ellipse cx="{x-w//2}" cy="{y-4}" rx="{w//2}" ry="{w//5}"/></g>' for x, y, w in [(120, 40, 60), (430, 72, 80), (720, 36, 55)])
    return _uri(f'<svg xmlns="http://www.w3.org/2000/svg" width="900" height="120" viewBox="0 0 900 120">{g}</svg>')

@st.cache_data(show_spinner=False)
def _photo_strip(sig):
    """Header from the images in assets/. Each image is shrunk and embedded ONCE (as a CSS class), then repeated cheaply."""
    import io
    from PIL import Image, ImageOps
    H, SPEED = 170, 70                     # picture height (px) and scroll speed (px/s)
    loaded = []
    for path, _ in sig:
        f = Path(path)
        try:
            im = ImageOps.exif_transpose(Image.open(f))
            cut = im.mode in ("RGBA", "LA", "P") and im.convert("RGBA").getchannel("A").getextrema()[0] < 250   # transparent background?
            im = im.convert("RGBA" if cut else "RGB"); im.thumbnail((3000, round(H * 1.6)))
        except Exception:
            continue                       # unreadable image: skip it
        buf = io.BytesIO()
        if cut: im.save(buf, "WEBP", quality=70, method=6, alpha_quality=80)
        else: im.save(buf, "JPEG", quality=72, optimize=True)
        cap = html.escape(re.sub(r"^\d+[\s_\-]*", "", f.stem).replace("_", " ").replace("-", " ").strip().upper())
        loaded.append((max(1, round(H * im.width / im.height)), cut, base64.b64encode(buf.getvalue()).decode(), cap))
    if not loaded: return ""
    min_gap = 150 if any(c for _, c, _, _ in loaded) else 44               # cut-out trains: keep a clear gap so they read as separate trains
    gap = max(min_gap, (1500 - sum(w for w, *_ in loaded)) // len(loaded))
    css = "".join(f".p{i}{{background-image:url(data:image/{'webp' if c else 'jpeg'};base64,{b})}}" for i, (w, c, b, _) in enumerate(loaded))
    items = "".join(f"<figure class='{'cut' if c else 'ph'}' style='width:{w}px;margin-right:{gap}px'><div class='pi p{i}' style='width:{w}px;height:{H}px'></div>"
                    f"<figcaption>{cap}</figcaption></figure>" for i, (w, c, b, cap) in enumerate(loaded))
    setw = sum(w + gap for w, *_ in loaded); reps = min(12, max(2, -(-2800 // setw) + 1))
    wired = " wired" if any(c for _, c, _, _ in loaded) else ""            # cut-out trains run under a continuous overhead wire
    return (f"<style>{css}</style><div class='pstrip{wired}'><div class='pmv' style='--setw:{setw}px;animation-duration:{setw / SPEED:.0f}s'>"
            + items * reps + "</div></div>")

def train_strip():
    """Your own images (assets/ folder, or numbered images in the main folder) if present, otherwise the drawn trains."""
    found = {}
    adir = ROOT / "assets"
    if adir.is_dir():
        for f in adir.iterdir():
            if f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp"): found[f.name.lower()] = f
    for f in ROOT.iterdir():                # main folder: only numbered files such as 1_WAG-12B.png, so other images are never picked up
        if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp") and re.match(r"^\d+[\s_\-]", f.name): found.setdefault(f.name.lower(), f)
    pics = sorted(found.values(), key=lambda f: f.name.lower())
    strip = _photo_strip(tuple((str(f), f.stat().st_mtime) for f in pics[:8])) if pics else ""
    if strip: return strip
    imgs = "".join(f"<img class='tr' src='{_uri(f())}'/>" for f in (_svg_wag12b, _svg_wap9, _svg_mmts)) * 4
    return f"<div class='rail'><div class='mv'>{imgs}</div></div>"

CAPTIONS = ["Every mock test brings you one step closer to the Loco Pilot’s cab.",
            "Discipline today, a railway career tomorrow.",
            "Practise with patience, succeed with confidence.",
            "Your journey to the Indian Railways starts with the next question."]

@st.cache_data(show_spinner=False)
def _css_text(stamp):
    return (ROOT / "style.css").read_text(encoding="utf-8")

def inject_css():
    """One stylesheet for the whole app: style.css (edit colours and sizes there)."""
    f = ROOT / "style.css"
    if not f.exists():
        st.warning("style.css is missing. Upload it next to app.py to get the full design."); return
    css = (_css_text(f.stat().st_mtime).replace("__CLOUDS__", _cloud_uri())
           .replace("__FAR__", _hill_uri("#5d7ea6", 80, 46)).replace("__NEAR__", _hill_uri("#2f5a45", 96, 40)))
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)

inject_css()



def go_home():
    s.clear()

def hero(title, sub, trains=True, home=False):
    if home:
        hc, _, c = st.columns([1.5, 7.5, 1.2], vertical_alignment="center")
        hc.button("🏠 Home", key="home_top", on_click=go_home, width="stretch")
    else:
        _, c = st.columns([9, 1.2])
    with c: fs_button()
    if not trains:
        st.markdown(f"<div class='hero slim'><div class='htxt'><h1>{title}</h1><p>{sub}</p></div></div>", unsafe_allow_html=True); return
    strip = train_strip(); m = re.match(r"\s*(<style>.*?</style>)", strip, re.S)
    if m: st.markdown(m.group(1), unsafe_allow_html=True); strip = strip[m.end():]
    caps = "".join(f"<span style='animation-delay:{i*5}s'>{html.escape(t)}</span>" for i, t in enumerate(CAPTIONS))
    st.markdown(f"<div class='hero'><div class='clouds'></div><div class='hills far'></div><div class='hills near'></div>"
                f"<div class='htxt'><h1>{title}</h1><p>{sub}</p><div class='caps'>{caps}</div></div>{strip}</div>", unsafe_allow_html=True)


def card_meta(code):
    m = re.match(r"^([A-Za-z]+)[-_](\d{8})", code)
    if m:
        try: return m[1].upper(), datetime.strptime(m[2], "%Y%m%d").strftime("%d %b %Y")
        except ValueError: pass
    return code.split("-")[0].upper()[:8], "Custom test"

def open_exam(code, neg):
    ex, err = load_exam(code) if code else (None, "Type an exam code or pick one below.")
    if err: st.error(err); return
    ex["negative_marking"] = NEG_RRB if neg else 0.0
    s.pending = ex; st.rerun()

def upload_panel(neg):
    """Start an exam .json file from your computer. (Adding exams for everyone is done in the admin dashboard.)"""
    with st.container(border=True, key="uploadbox"):
        st.markdown("#### 📤 Upload an exam file")
        files = st.file_uploader("Choose one or more exam .json files (any layout the app supports)", type=["json"],
                                 accept_multiple_files=True, key="exam_upload")
        for f in files or []:
            code = re.sub(r"[^A-Za-z0-9_\-]", "_", Path(f.name).stem)[:60] or "UPLOAD"
            uid = re.sub(r"\W", "_", f"{f.name}_{f.size}")
            try:
                ex = normalize(json.loads(f.getvalue().decode("utf-8-sig")), code)
            except (ValueError, UnicodeDecodeError) as e:        # JSONDecodeError is a ValueError
                st.error(f"**{f.name}** can't be used: {e}"); continue
            secs = {}
            for q in ex["questions"]: secs[q["section"]] = secs.get(q["section"], 0) + 1
            c1, c3 = st.columns([3, 1.3], vertical_alignment="center")
            c1.markdown(f"✅ **{html.escape(f.name)}** → code `{code}` · **{len(ex['questions'])}** questions · "
                        + ", ".join(f"{a} {b}" for a, b in secs.items()))
            if c3.button("▶ Start now", key=f"go_{uid}", type="primary", width="stretch"):
                ex["negative_marking"] = NEG_RRB if neg else 0.0
                s.pending = ex; st.rerun()

# ---------------- instructions + candidate name ----------------
def section_panel(ex):
    """Optional section-wise test: choose which sections to attempt; time is scaled to match."""
    secs = list(dict.fromkeys(q["section"] for q in ex["questions"]))
    if len(secs) < 2: return ex
    with st.container(border=True, key="setupbox"):
        st.markdown("#### 🧩 Sections to attempt")
        pick = st.multiselect("Keep all selected for the full paper, or choose specific sections for a section-wise test",
                              secs, default=secs, key=f"cfg_sec_{ex['code']}")
        if not pick: st.warning("Select at least one section. Using all sections."); pick = secs
        qs = [q for q in ex["questions"] if q["section"] in pick]
        mins = max(1, round(ex["duration_minutes"] * len(qs) / len(ex["questions"])))
        st.caption(f"{len(qs)} questions · {mins} minutes")
    return dict(ex, questions=qs, duration_minutes=mins)

def instructions():
    hero("📋 Instructions", html.escape(s.pending["title"]), trains=False)
    ex = section_panel(s.pending); Qs = ex["questions"]; n = len(Qs); mins = ex["duration_minutes"]
    neg, mpq = ex.get("negative_marking", 0.0), ex.get("marks_per_question", 1)
    negtxt = (f"<b>{'1/3' if abs(neg-NEG_RRB)<.01 else f'{neg:.2f}'} mark</b> is deducted for every wrong answer."
              if neg else "There is <b>no negative marking</b> in this attempt.")
    L, R = st.columns([2, 1.1], gap="large")
    with L, st.container(border=True):
        st.markdown("### Please read carefully")
        st.markdown(f"""<ol class="inst">
<li>The test has <b>{n} multiple-choice questions</b>, each with four options. Only one option is correct.</li>
<li>Total time is <b>{mins} minutes</b>. The countdown (top right) starts the moment you click <i>Start test</i>, and the test <b>auto-submits</b> when it reaches zero.</li>
<li>Each correct answer carries <b>+{mpq} mark</b>. {negtxt} Unanswered questions carry no marks.</li>
<li>Use <b>Previous / Next</b> or click a number in the <b>question palette</b> to jump to any question. Section tabs in the palette let you move between subjects freely.</li>
<li><b>Mark for review</b> flags a question to revisit. A marked question that has an answer is still evaluated.</li>
<li><b>Clear</b> removes your selected answer for the current question.</li>
<li>A small timer shows the time spent on the current question. It feeds your speed analysis after the test.</li>
<li>Keep this page open during the test. If it refreshes by accident, open the <b>same web address</b> again (it ends with <i>?sid=…</i>) and click <b>Resume</b>. The clock keeps running while you are away.</li>
<li><b>Do not switch tabs or windows.</b> Every time you leave this page and come back it is counted. At <b>{FLAG_AT} switches your exam is {'submitted automatically and ' if cfg()['auto_submit'] else ''}flagged</b>; the flag is shown on your result.</li>
<li><b>Keyboard shortcuts:</b> press <b>A</b> to <b>D</b> (or <b>1</b> to <b>4</b>) to choose an answer, <b>N</b> for next, <b>P</b> for previous, <b>M</b> to mark for review and <b>X</b> to clear.</li>\n<li>Click <b>Submit test</b> and confirm to finish early. You will then see your score, topic analysis and a downloadable report.</li></ol>""",
                    unsafe_allow_html=True)
        st.markdown("**Palette colours**")
        st.markdown("""<span class="chip" style="background:#16a34a;color:#fff">Answered</span><span class="chip" style="background:#7c3aed;color:#fff">Marked for review</span>
          <span class="chip" style="background:#fecaca;color:#7f1d1d">Visited, not answered</span><span class="chip" style="background:#e2e8f0;color:#334155">Not visited</span>""",
                    unsafe_allow_html=True)
    with R, st.container(border=True):
        st.markdown("### Candidate")
        st.markdown(f"**Candidate:** {html.escape(s.user['name'])}")
        secs = {}
        for x in Qs: secs[x["section"]] = secs.get(x["section"], 0) + 1
        st.markdown(f"**Exam:** `{ex['code']}`")
        k = st.columns(2); k[0].metric("Questions", n); k[1].metric("Minutes", mins)
        st.markdown("".join(f"<span class='chip'>{html.escape(a)} · {b}</span>" for a, b in secs.items()), unsafe_allow_html=True)
        agree = st.checkbox("I have read and understood the instructions")
        state, rule, _ = exam_access(ex["code"])
        if state != "open": st.error(access_message(state, rule))
        if st.button("▶ Start test", type="primary", disabled=not agree or state != "open", width="stretch"):
            start(ex, s.user["name"]); st.rerun()
        if st.button("← Back", width="stretch"):
            s.pop("pending"); st.rerun()

def login_screen():
    hero("🚆 RRB ALP CBT-1 – Daily Mock Test", "Sign in to take tests and keep your scores.")
    ephemeral_warning()
    _, mid, _ = st.columns([1, 1.7, 1])
    with mid, st.container(border=True, key="authbox"):
        t_in, t_new = st.tabs(["🔑  Sign in", "✨  Create account"])
        with t_in, st.form("signin"):
            nm = st.text_input("Your name"); pin = st.text_input("PIN", type="password", max_chars=8)
            if st.form_submit_button("Sign in", type="primary", width="stretch"):
                u, err = STORE.login(nm, pin)
                if err: st.error(err)
                else: login_user(u); st.rerun()
        with t_new:
            if not cfg()["registrations_open"]:
                st.info("New accounts are closed right now. Please ask your teacher.")
            else:
                with st.form("signup"):
                    nm = st.text_input("Your name", help="This is how you sign in. It must be different from every other student's name.")
                    pin = st.text_input("Choose a PIN (4 to 8 digits)", type="password", max_chars=8)
                    pin2 = st.text_input("Repeat the PIN", type="password", max_chars=8)
                    if st.form_submit_button("Create my account", type="primary", width="stretch"):
                        if pin != pin2: st.error("The two PINs do not match.")
                        else:
                            u, err = STORE.register(nm, pin)
                            if err: st.error(err)
                            else: login_user(u); st.rerun()
        st.caption("Forgot your PIN? Ask your teacher to reset it. Your results are private to your account."
                   + ("" if STORE.persistent else " (This server keeps results in a local file, which can be erased on a restart.)"))

    if ADMIN_PW:
        with mid, st.expander("🛠 Admin sign-in"):
            with st.form("adminlogin"):
                pw = st.text_input("Admin password", type="password")
                if st.form_submit_button("Open the admin dashboard", width="stretch"):
                    wait = STORE.admin_locked()
                    if wait: st.error(f"Too many wrong attempts. Try again in {wait // 60 + 1} minute(s).")
                    elif hmac.compare_digest(pw.encode(), ADMIN_PW.encode()): STORE.admin_ok(); admin_login(); st.rerun()
                    else: STORE.admin_fail(); st.error("Wrong password.")

def admin_login():
    s.sid = uuid.uuid4().hex; st.query_params["sid"] = s.sid       # a fresh session id, as for students
    STORE.bind_session(s.sid, store.ADMIN_UID)

if ADMIN_PW and STORE.is_admin_session(sid()):                      # admins see the dashboard instead of the student pages
    admin.render(STORE, dict(hero=hero, sign_out=sign_out, exam_catalog=exam_catalog, normalize=normalize, settings_changed=settings_changed,
                           exam_raw=exam_raw, file_raw=file_exam_raw, tz=tz, root=ROOT, admin_pw_len=len(ADMIN_PW or ""), hosted=hosted()))
    st.stop()

if "user" not in s:                                  # a refresh keeps you signed in for 12 hours
    u = STORE.session_user(sid())
    if u: s.user = u
if "user" not in s:
    login_screen(); st.stop()

if "exam" not in s and "pending" in s:
    instructions(); st.stop()

# ---------------- entry screen ----------------
if "exam" not in s:
    hero("🚆 RRB ALP CBT-1 – Daily Mock Test", "Prepare. Practise. Progress. Your journey to the Loco Pilot’s seat begins here.")
    ub1, ub2 = st.columns([6, 1.3], vertical_alignment="center")
    ub1.markdown(f"<div class='userbar'>👤 Signed in as <b>{html.escape(s.user['name'])}</b></div>", unsafe_allow_html=True)
    ub2.button("Sign out", key="logout", on_click=sign_out, width="stretch")
    if cfg()["announcement"]: st.markdown(f"<div class='announce'>📢 {html.escape(cfg()['announcement'])}</div>", unsafe_allow_html=True)
    ephemeral_warning()
    d = inprog_load()
    if d:
        left = d["exam"]["duration_minutes"] * 60 - (time.time() - d["start"])
        with st.container(border=True, key="resumebox"):
            c1, c2, c3 = st.columns([4, 1, 1], vertical_alignment="center")
            c1.markdown(f"#### ⏸ Unfinished test: `{html.escape(d['exam']['code'])}`")
            c1.markdown(f"👤 {html.escape(d['name'])} · answered **{len(d['answers'])}/{len(d['exam']['questions'])}** · "
                        + ("⏰ **time is up**, it will be submitted when you resume" if left <= 0 else f"⏱ **{int(left)//60:02d}:{int(left)%60:02d}** left (the clock kept running)"))
            if c2.button("▶ Resume", type="primary", key="resume_btn", width="stretch"): resume(d); st.rerun()
            if c3.button("Discard", key="discard_btn", width="stretch"): inprog_clear(); st.rerun()
    with st.container(key="hometabs"):
        t1, t2 = st.tabs(["📝  Take exam", "📈  Progress & practice"])
    with t1:
        avail = list_exams()
        bests = avail["Best %"].dropna() if not avail.empty else []
        st.markdown(f"""<div class="stats"><div><span>{len(avail)}</span>Exams available</div>
          <div><span>{int(avail.Attempts.sum()) if not avail.empty else 0}</span>Attempts so far</div>
          <div><span>{f'{bests.max():.0f}%' if len(bests) else '—'}</span>Best score</div><div><span>1/3</span>Negative marking</div></div>""",
                    unsafe_allow_html=True)
        lc, rc = st.columns(2, gap="large")
        with lc, st.container(border=True, key="codebox"):
            st.markdown("#### 🔑 Have an exam code?")
            typed = st.text_input("Exam code", placeholder="e.g. TECH-20260313-S1", label_visibility="collapsed").strip()
            a1, b1 = st.columns([1.3, 1], vertical_alignment="center")
            neg = a1.toggle("Negative marking (1/3)", value=True)
            go = b1.button("Load code", type="primary", width="stretch")
            st.caption("Type the code of any exam file, or just pick a test below.")
        with rc: upload_panel(neg)
        if go: open_exam(typed, neg)
        hc1, hc2 = st.columns([2, 1], vertical_alignment="center")
        hc1.markdown("### 🗂 Choose a test")
        q = hc2.text_input("Search", placeholder="🔍 Search tests", label_visibility="collapsed", key="test_search").strip().lower()
        if avail.empty: st.info("No exam files found. Put exam .json files in the main folder next to app.py, or in an exams folder.")
        rows = [r for r in avail.to_dict("records") if q in r["Code"].lower()]
        if q and not rows: st.info("No test matches your search.")
        for r0 in range(0, len(rows), 3):
            for col, r in zip(st.columns(3), rows[r0:r0 + 3]):
                kid = re.sub(r"\W", "_", r["Code"])
                with col, st.container(border=True, key=f"ec_{kid}"):
                    pre, date = card_meta(r["Code"])
                    stat = (f"<span class='estat done'>✔ {r['Attempts']} attempt{'s' if r['Attempts'] != 1 else ''} · best {r['Best %']:.0f}%</span>"
                            if r["Attempts"] and pd.notna(r["Best %"]) else "<span class='estat new'>● New</span>")
                    st.markdown(f"<span class='tag'>{html.escape(pre)}</span><div class='ecode'>{html.escape(r['Code'])}</div>"
                                f"<div class='edate'>{date}</div><div class='emeta'><b>{r['Questions']}</b> questions<i></i><b>{r['Minutes']}</b> min</div>{stat}"
                                + (f"<div class='enote'>{html.escape(r['Note'])}</div>" if r["Note"] else ""), unsafe_allow_html=True)
                    label = {"open": "▶ Start", "not_yet": "🕒 Not open yet", "closed": "🔒 Closed", "no_attempts": "No attempts left"}[r["State"]]
                    if st.button(label, key=f"card_{r['Code']}", type="primary", width="stretch", disabled=r["State"] != "open"):
                        open_exam(r["Code"], neg)
    with t2: progress()
    st.stop()

exam = s.exam; Q = exam["questions"]; N = len(Q)
DUR = exam["duration_minutes"] * 60
NEG = exam.get("negative_marking", 0.0)
MPQ = exam.get("marks_per_question", 1)
fmt = lambda t: f"{int(max(t,0))//60:02d}:{int(max(t,0))%60:02d}"

REPORT_REASONS = ["The answer key looks wrong", "The question is unclear or has a typo", "More than one answer could be correct", "Other"]

# ---------------- results screen ----------------
if s.submitted:
    df, det, target = analyse(exam, s.answers, s.qtime)
    c, w, sk = (int((df.Status == x).sum()) for x in ("Correct", "Wrong", "Skipped"))
    score = (c - w * NEG) * MPQ; plain = c * MPQ
    total_t = sum(s.qtime)
    m = dict(reason=s.get("submit_reason", "manual"), score=score, max=N*MPQ, correct=c, wrong=w, skipped=sk, accuracy=100*c/max(c+w, 1), total_time=total_t, neg=NEG,
             switches=s.get("tab_switches", 0), flagged=bool(s.get("flagged")), switch_log=s.get("switch_log", []))
    if not s.saved:
        STORE.save_attempt(s.user["id"], s.name, exam["code"], m, det); s.saved = True
    hero(f"📊 Result – {html.escape(s.name)}", f"{html.escape(exam['title'])} · {datetime.now():%d %b %Y}", trains=False, home=True)
    pct = max(0.0, score) / max(N * MPQ, 1) * 100
    st.markdown(f"<div class='verdict'><div class='vscore'><small>YOUR SCORE</small><b>{score:.2f}</b><span> / {N*MPQ} · {pct:.0f}%</span></div>"
                f"<div class='vbar'><div style='width:{pct:.0f}%'></div></div>"
                f"<div class='vchips'><span class='ok'>✔ {c} correct</span><span class='no'>✖ {w} wrong</span><span class='sk'>⏭ {sk} skipped</span></div></div>", unsafe_allow_html=True)
    proctor_card(m)
    k = st.columns(3)
    k[0].metric("Accuracy (of attempted)", f"{m['accuracy']:.1f}%"); k[1].metric("Total time", fmt(total_t))
    k[2].metric("Avg time / question", f"{total_t/N:.1f}s")
    st.caption(f"Without negative marking: **{plain:.2f}** · With 1/3 negative marking: **{(c - w*NEG_RRB)*MPQ:.2f}** · Applied in this attempt: **{score:.2f}**")

    st.subheader("Section-wise score")
    sec = df.groupby("Section").agg(Questions=("No", "count"), Correct=("Status", lambda x: (x == "Correct").sum()),
                                    Wrong=("Status", lambda x: (x == "Wrong").sum()), Skipped=("Status", lambda x: (x == "Skipped").sum()),
                                    AvgTime=("Time", "mean")).reset_index()
    sec["Marks"] = ((sec.Correct - sec.Wrong * NEG) * MPQ).round(2)
    sec["Accuracy %"] = (100 * sec.Correct / sec.Questions).round(1); sec["AvgTime"] = sec.AvgTime.round(1)
    st.dataframe(sec, width="stretch", hide_index=True)

    st.subheader("Topic-wise performance")
    g = df.groupby(["Section", "Topic"]).agg(Questions=("No", "count"), Correct=("Status", lambda x: (x == "Correct").sum()),
                                             Wrong=("Status", lambda x: (x == "Wrong").sum()), Skipped=("Status", lambda x: (x == "Skipped").sum()),
                                             AvgTime=("Time", "mean")).reset_index()
    g["Accuracy %"] = (100 * g.Correct / g.Questions).round(1); g["AvgTime"] = g.AvgTime.round(1)   # skipped counts against you
    st.dataframe(g, width="stretch", hide_index=True)
    a, b = st.columns(2)
    a.success("💪 Strong (≥75%): " + (", ".join(g[g["Accuracy %"] >= 75].Topic) or "—"))
    b.error("⚠️ Weak (<50%): " + (", ".join(g[g["Accuracy %"] < 50].Topic) or "—"))

    st.subheader("Charts")
    c1, c2, c3 = st.columns(3)
    c1.caption("Topic accuracy (%)"); c1.bar_chart(df.groupby("Topic").Status.apply(lambda x: 100 * (x == "Correct").mean()))
    c2.caption("Time spent per question (s)"); c2.scatter_chart(df, x="No", y="Time", color="Status")
    c3.caption("Speed vs accuracy (count)"); c3.bar_chart(df.Category.value_counts())

    st.subheader("Speed vs accuracy")
    st.caption(f"'Fast' = within {target:.0f}s (exam time ÷ questions).")
    for cat in ["Fast & correct", "Slow & correct", "Slow & wrong", "Fast & wrong", "Skipped"]:
        nums = df[df.Category == cat].No.tolist()
        st.write(f"**{cat}** ({len(nums)}): {', '.join(map(str, nums)) or '—'}")

    st.subheader("Download report")
    show_ans = answers_open(exam["code"])
    rep = report_frame(det, show_ans)
    d1, d2 = st.columns(2)
    d1.download_button("⬇ CSV report", rep.to_csv(index=False).encode("utf-8-sig"), f"{exam['code']}_report.csv", "text/csv", width="stretch")
    try:
        summ = (f"Score {score:.2f}/{N*MPQ} | Correct {c} | Wrong {w} | Skipped {sk} | Accuracy {m['accuracy']:.1f}% | "
                f"Total time {fmt(total_t)} | Avg {total_t/N:.1f}s/question | Negative marking {NEG:.2f}" + f" | Proctoring: {'FLAGGED (' + str(m['switches']) + ' tab switches, auto-submitted)' if m['flagged'] else 'clean'}")
        d2.download_button("⬇ PDF report", make_pdf(f'{exam["title"]} - {s.name}', summ, sec, g, det, show_ans), f"{exam['code']}_report.pdf",
                           "application/pdf", width="stretch")
    except ImportError:
        d2.info("For PDF: pip install fpdf2")

    st.subheader("Question-wise analysis")
    reported = STORE.my_reported(s.user["id"], exam["code"])
    if s.get("report_msg"): st.success(s.pop("report_msg"))
    if not show_ans: st.info("🔒 " + answers_note(exam["code"]))
    redo = [d for d in det if d["Status"] != "Correct"] if show_ans else []        # retrying would reveal the answers
    if redo and st.button(f"🎯 Retry my {len(redo)} wrong / skipped questions", type="primary"):
        qs = [{k: d[k] for k in ("question", "options", "answer", "section", "topic", "difficulty", "explanation")} for d in redo]
        start(dict(code="PRACTICE", title="Retry: wrong & skipped questions", duration_minutes=max(5, math.ceil(len(qs) * 0.8)),
                   marks_per_question=1, negative_marking=0.0, questions=qs), s.name); st.rerun()
    flt = st.radio("Show", ["All", "Wrong", "Skipped", "Slow (over benchmark)", "Marked for review"], horizontal=True)
    keep = lambda i, d: (flt == "All" or (flt == "Wrong" and d["Status"] == "Wrong") or (flt == "Skipped" and d["Status"] == "Skipped")
                         or (flt.startswith("Slow") and d["time"] > target) or (flt.startswith("Marked") and i in s.marked))
    shown = [(i, d) for i, d in enumerate(det) if keep(i, d)]
    st.caption(f"{len(shown)} question(s) shown")
    for i, d in shown:
        icon = {"Correct": "✅", "Wrong": "❌", "Skipped": "⏭️"}[d["Status"]]
        with st.expander(f"{icon} Q{i+1} · {d['topic']} · {d['difficulty']} · {d['time']}s · {d['Category']}", expanded=s.get("report_open") == i):
            st.write(d["question"])
            st.write(f"**Your answer:** {d['options'][d['user']] if d['user'] is not None else 'Not attempted'}")
            if show_ans:
                st.write(f"**Correct answer:** {d['options'][d['answer']]}")
                st.info(d["explanation"])
            if not show_ans: pass
            elif store.qhash(d["question"]) in reported: st.caption("✓ You reported this question. Thank you.")
            elif s.get("report_open") == i:
                reason = st.selectbox("What is wrong?", REPORT_REASONS, key=f"rr_{i}")
                note = st.text_area("Anything else? (optional)", max_chars=300, key=f"rn_{i}")
                r1, r2 = st.columns(2)
                if r1.button("Send report", type="primary", key=f"rs_{i}", width="stretch"):
                    sent = STORE.report_add(s.user["id"], s.name, exam["code"], d, reason, note)
                    s.report_msg = "Thank you! Your report was sent to the teacher." if sent else "You have already reported this question."
                    s.report_open = None; st.rerun()
                if r2.button("Cancel", key=f"rc_{i}", width="stretch"): s.report_open = None; st.rerun()
            elif st.button("🚩 Report a problem with this question", key=f"rep_{i}"): s.report_open = i; st.rerun()
    st.button("🏠 Back to Home", key="home_bottom", on_click=go_home)
    st.stop()

# ---------------- exam screen ----------------
inprog_save()      # every interaction is saved, so a refresh can be resumed
@st.fragment(run_every=1)
def timers():
    left = DUR - (time.time() - s.start)
    if left <= 0:
        submit("time"); st.rerun()
    qt = s.qtime[s.cur] + time.time() - s.last
    st.markdown(f"""<div style="text-align:right"><span class="pill {'low' if left < 300 else ''}"><b>{fmt(left)}</b><span>TIME LEFT</span></span>
      <span class="pill"><b>{int(qt)}s</b><span>THIS QUESTION</span></span></div>""", unsafe_allow_html=True)

n_sw = s.get("tab_switches", 0)
with st.container(key="watchbox"):                      # invisible: hidden button + browser script
    st.button("tab", key="tabswitch_btn", on_click=record_switch)
    _embed(WATCH_HTML, 1)
top = st.columns([3, 2, 0.9, 1.1], vertical_alignment="center")
top[0].markdown(f"""<div class="topbar" style="margin:0"><div><div class="t">🚆 {html.escape(exam.get('title', 'ALP CBT-1 Mock'))}</div>
  <div class="s">👤 {html.escape(s.name)} · {N} questions · {exam['duration_minutes']} min · negative marking {'1/3' if abs(NEG-NEG_RRB)<.01 else ('off' if not NEG else f'{NEG:.2f}')}<span class='pchip pc{min(n_sw, 2)}'>🛡 PROCTORED · {n_sw}/{FLAG_AT}</span></div></div></div>""", unsafe_allow_html=True)
with top[1]: timers()
with top[2]: fs_button()
if top[3].button("✔ Submit test", key="submit_top", width="stretch"):
    s.confirm = True

if n_sw:
    flagged_now, auto = bool(s.get("flagged")), cfg()["auto_submit"]
    danger = flagged_now or FLAG_AT - n_sw <= 1
    how = "submitted automatically and " if auto else ""
    if flagged_now: title, text = "Your exam has been flagged", f"Tab switches: {n_sw} of {FLAG_AT}. This attempt will be marked as flagged for review."
    elif danger: title, text = "Final warning: the next tab switch " + ("submits" if auto else "flags") + " your exam", f"Tab switches: {n_sw} of {FLAG_AT}. Your exam will be {how}flagged."
    else: title, text = "Tab switch detected", f"Warning {n_sw} of {FLAG_AT}. Stay on this page. At {FLAG_AT} switches your exam is <b>{how}flagged</b>."
    pips = "".join(f"<i class='{'on' if k < n_sw else ''}'></i>" for k in range(FLAG_AT))
    st.markdown(f"<div class='proctor {'danger' if danger else ''}'><div class='pi'>{'🚨' if danger else '⚠'}</div><div><b>{title}</b><span class='t'>{text}</span></div><div class='pips'>{pips}</div></div>", unsafe_allow_html=True)
done = len(s.answers)
st.markdown(f"<div class='prog'><div style='width:{100*done/N:.0f}%'></div></div>"
            f"<div class='progtxt'>{done} of {N} answered · {len(s.marked)} marked for review</div>", unsafe_allow_html=True)
if s.get("confirm"):
    with st.container(border=True, key="confirmbox"):
        st.markdown(f"#### Submit your test?\nAnswered **{done}** · Not answered **{N-done}** · Marked for review **{len(s.marked)}**. "
                    "You cannot change answers after submitting.")
        y, n_, _ = st.columns([1, 1, 4])
        if y.button("Yes, submit", type="primary", width="stretch"): s.confirm = False; submit(); st.rerun()
        if n_.button("Cancel", width="stretch"): s.confirm = False; st.rerun()

def pal_css():   # the colour of each question number follows its state
    r = []
    for k in range(N):
        ans, mk = k in s.answers, k in s.marked
        bg, fg = ("#7c3aed", "#fff") if mk else ("#16a34a", "#fff") if ans else ("#fecaca", "#7f1d1d") if k in s.visited else ("#e2e8f0", "#334155")
        ring = "outline:3px solid #c9a24a;outline-offset:2px;" if k == s.cur else ""
        r.append(f".st-key-palbox .st-key-p{k} button{{background:{bg};color:{fg};border:none;width:100%;{ring}}}"
                 f".st-key-palbox .st-key-p{k} button:hover{{color:{fg};filter:brightness(1.1)}}")
    return "<style>" + "".join(r) + "</style>"
st.markdown(pal_css(), unsafe_allow_html=True)

main, pal = st.columns([3, 1.1])
i = s.cur; q = Q[i]
with main:
    with st.container(border=True, key="qcard"):
        st.markdown(f"<div class='qmeta'><span>Q {i+1} / {N}</span><span>{html.escape(q['section'])}</span>{'' if q['topic'] == q['section'] else '<span>' + html.escape(q['topic']) + '</span>'}<span>{html.escape(q['difficulty'])}</span></div>"
                    f"<div class='qtext'>{q['question']}</div>", unsafe_allow_html=True)
        st.radio("Options", range(4), index=s.answers.get(i), key=f"opt{i}", label_visibility="collapsed",
                 format_func=lambda k: f"{'ABCD'[k]}.  {q['options'][k]}", on_change=save_answer, args=(i,), **RADIO_KW)
    c = st.columns(4)
    c[0].button("⬅ Previous", key="prevq", disabled=i == 0, on_click=goto, args=(i-1,), width="stretch")
    if c[1].button("Clear response", key="clear", width="stretch"):
        s.answers.pop(i, None); s.pop(f"opt{i}", None); st.rerun()
    if c[2].button("Unmark review" if i in s.marked else "🔖 Mark for review", key="mark", width="stretch"):
        s.marked.symmetric_difference_update({i}); st.rerun()
    c[3].button("Save & Next ➡", key="nextq", type="primary", disabled=i == N-1, on_click=goto, args=(i+1,), width="stretch")
    st.markdown("<div class='kbd'>⌨ <kbd>A</kbd>–<kbd>D</kbd> answer · <kbd>N</kbd> next · <kbd>P</kbd> previous · <kbd>M</kbd> mark · <kbd>X</kbd> clear</div>", unsafe_allow_html=True)

def pal_buttons(idxs):
    cols = st.columns(5)
    for n, k in enumerate(idxs):
        cols[n % 5].button(str(k+1), key=f"p{k}", on_click=goto, args=(k,), width="stretch")

with pal:
    with st.container(border=True, key="palbox"):
        st.markdown("**Question palette**")
        na = len(s.visited - set(s.answers)); nv = N - len(s.visited)
        st.markdown(f"""<div class="cnt"><div style="background:#16a34a;color:#fff"><b>{done}</b>Answered</div>
          <div style="background:#7c3aed;color:#fff"><b>{len(s.marked)}</b>Marked</div>
          <div style="background:#fecaca;color:#7f1d1d"><b>{na}</b>Not answered</div>
          <div style="background:#e2e8f0;color:#334155"><b>{nv}</b>Not visited</div></div>""", unsafe_allow_html=True)
        secs = list(dict.fromkeys(x["section"] for x in Q))
        if len(secs) > 1:
            groups = [[k for k in range(N) if Q[k]["section"] == sc] for sc in secs]
            tabs = st.tabs([f"{SHORT.get(sc, sc)} {sum(k in s.answers for k in g)}/{len(g)}" for sc, g in zip(secs, groups)])
            for tb, g in zip(tabs, groups):
                with tb: pal_buttons(g)
        else:
            pal_buttons(range(N))
