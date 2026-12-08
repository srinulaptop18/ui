"""Admin dashboard: students, attempts, exams, settings and an activity log.

Shown only to a browser session that signed in with the ADMIN_PASSWORD secret (see app.py).
`ctx` carries the few things that live in app.py: hero(), sign_out(), exam_catalog(), normalize(), settings_changed().
"""
import html
import json
import re
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

s = st.session_state


def _csv(df):
    return df.to_csv(index=False).encode("utf-8-sig")


def _tiles(items):
    return "<div class='stats'>" + "".join(f"<div><span>{v}</span>{html.escape(l)}</div>" for v, l in items) + "</div>"


def _flash(msg):
    s.adm_msg = msg
    st.rerun()


def _topic_bars(att):
    rows = [dict(topic=d.get("topic", ""), ok=d.get("Status") == "Correct") for dj in att.detail.dropna() if dj for d in json.loads(dj)]
    if not rows: return "<small>No answered questions yet.</small>"
    t = pd.DataFrame(rows).groupby("topic").ok.agg(n="count", c="sum").reset_index()
    t["acc"] = 100 * t.c / t.n; t = t.sort_values("acc")
    out = ""
    for _, r in t.head(8).iterrows():
        cls = "lo" if r.acc < 50 else "mid" if r.acc < 75 else "hi"
        out += (f"<div class='tb'><div class='tbh'><span>{html.escape(str(r.topic))}</span><b>{r.acc:.0f}%</b></div>"
                f"<div class='tbt'><div class='{cls}' style='width:{max(r.acc, 3):.0f}%'></div></div><small>{int(r.c)} of {int(r.n)} correct</small></div>")
    return out


# ---------------------------------------------------------------- overview
def _overview(db):
    stu, att = db.students_summary(), db.all_attempts()
    real = att[att.code != "PRACTICE"]
    week = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d")
    st.markdown(_tiles([(len(stu), "Students"), (len(real), "Tests taken"), (f"{real.pct.mean():.0f}%" if len(real) else "—", "Average score"),
                        (int(real.flagged.fillna(0).sum()), "Flagged attempts"), (int((stu.last_ts.fillna("") >= week).sum()), "Active this week")]), unsafe_allow_html=True)
    if real.empty:
        st.info("No tests have been taken yet. Numbers and charts appear here as students finish tests."); return
    c1, c2 = st.columns(2, gap="large")
    with c1, st.container(border=True):
        st.markdown("#### 📅 Tests per day (last 30 days)")
        days = pd.date_range(end=datetime.now().date(), periods=30).strftime("%Y-%m-%d")
        st.bar_chart(real.ts.str[:10].value_counts().reindex(days, fill_value=0).rename("Tests"))
    with c2, st.container(border=True):
        st.markdown("#### 🎯 Score distribution")
        bins = pd.cut(real.pct.fillna(0).clip(lower=0), [-1, 20, 40, 60, 80, 100.1], labels=["0-20%", "21-40%", "41-60%", "61-80%", "81-100%"])
        st.bar_chart(bins.value_counts().reindex(["0-20%", "21-40%", "41-60%", "61-80%", "81-100%"], fill_value=0).rename("Students' tests"))
    a, b = st.columns(2, gap="large")
    with a, st.container(border=True):
        st.markdown("#### 📚 Most-attempted exams")
        ex = real.groupby("code").agg(Attempts=("id", "count"), AvgPct=("pct", "mean"), Flagged=("flagged", lambda x: int(x.fillna(0).sum()))).reset_index()
        ex["AvgPct"] = ex.AvgPct.round(1); st.dataframe(ex.sort_values("Attempts", ascending=False).head(8).rename(columns={"code": "Exam", "AvgPct": "Avg %"}), hide_index=True, width="stretch")
    with b, st.container(border=True):
        st.markdown("#### 🚩 Latest flagged attempts")
        fl = real[real.flagged.fillna(0) == 1].head(8)
        if fl.empty: st.success("No flagged attempts.")
        else: st.dataframe(fl[["ts", "name", "code", "pct", "switches"]].rename(columns={"ts": "When", "name": "Student", "code": "Exam", "pct": "Score %", "switches": "Switches"}), hide_index=True, width="stretch")


# ---------------------------------------------------------------- students
def _students(db):
    stu = db.students_summary()
    if stu.empty:
        st.info("No students have signed up yet."); return
    q = st.text_input("Search students", placeholder="🔍 Search by name", label_visibility="collapsed", key="adm_stu_q").strip().lower()
    view = stu[stu.name.str.lower().str.contains(re.escape(q))] if q else stu
    show = view.assign(Status=view.locked.map({True: "🔒 Locked", False: "Active"}), avg=view.avg_pct.round(1), best=view.best_pct.round(1))[
        ["name", "joined", "attempts", "avg", "best", "flagged", "last_ts", "Status"]].rename(
        columns={"name": "Student", "joined": "Joined", "attempts": "Tests", "avg": "Avg %", "best": "Best %", "flagged": "Flagged", "last_ts": "Last test"})
    st.dataframe(show, hide_index=True, width="stretch")
    st.download_button("⬇ Download students (CSV)", _csv(show), "students.csv", "text/csv")
    if view.empty: return
    st.markdown("### Open a student")
    sel = st.selectbox("Student", view.name.tolist(), label_visibility="collapsed", key="adm_stu_sel")
    r = view[view.name == sel].iloc[0]; uid = int(r.id)
    hist = db.attempts_df(uid); real = hist[hist.code != "PRACTICE"]
    st.markdown(_tiles([(int(r.attempts), "Tests taken"), (f"{r.avg_pct:.0f}%" if pd.notna(r.avg_pct) else "—", "Average"),
                        (f"{r.best_pct:.0f}%" if pd.notna(r.best_pct) else "—", "Best"), (int(r.flagged), "Flagged"), ("🔒" if r.locked else "✔", "Account")]), unsafe_allow_html=True)
    l, rt = st.columns([1.6, 1], gap="large")
    with l, st.container(border=True):
        st.markdown("#### 🧾 Attempts")
        if hist.empty: st.caption("No attempts yet.")
        else:
            h = hist.assign(pct=(100 * hist.score / hist.maxscore).round(1), flag=hist.flagged.fillna(0).map({1: "🚩", 0: ""}))[
                ["id", "ts", "code", "score", "maxscore", "pct", "accuracy", "switches", "flag", "submit_reason"]]
            st.dataframe(h.iloc[::-1].rename(columns={"ts": "When", "code": "Exam", "pct": "Score %", "maxscore": "Out of", "submit_reason": "Ended"}), hide_index=True, width="stretch")
            st.download_button("⬇ This student's attempts (CSV)", _csv(h), f"{sel}_attempts.csv", "text/csv", key=f"adm_dl_{uid}")
    with rt, st.container(border=True):
        st.markdown("#### 🎯 Focus topics")
        st.markdown(_topic_bars(real) if len(real) else "<small>No tests yet.</small>", unsafe_allow_html=True)
    with st.container(border=True, key=f"adm_actions_{uid}"):
        st.markdown("#### Controls")
        a, b, c = st.columns(3, gap="large")
        with a:
            st.markdown("**Reset PIN**")
            pin = st.text_input("New PIN (4 to 8 digits)", type="password", max_chars=8, key=f"adm_pin_{uid}", label_visibility="collapsed", placeholder="New PIN (4 to 8 digits)")
            if st.button("Set new PIN", key=f"adm_setpin_{uid}", width="stretch"):
                err = db.set_pin_id(uid, pin)
                if err: st.error(err)
                else: db.log("reset PIN", sel); _flash(f"New PIN set for {sel}. The account is unlocked.")
        with b:
            st.markdown("**Account lock**")
            st.caption("Locked after 5 wrong PINs." if r.locked else "Not locked.")
            if st.button("🔓 Unlock account", key=f"adm_unlock_{uid}", width="stretch", disabled=not (r.locked or r.fails)):
                db.unlock(uid); db.log("unlock", sel); _flash(f"{sel} can sign in again.")
        with c:
            st.markdown("**Danger zone**")
            ok1 = st.checkbox("Delete this student's attempts", key=f"adm_ok1_{uid}")
            if st.button("Delete attempts", key=f"adm_delatt_{uid}", disabled=not ok1, width="stretch"):
                n = db.clear_attempts(uid); db.log("delete attempts", f"{sel}: {n}"); _flash(f"Deleted {n} attempts of {sel}.")
            ok2 = st.checkbox("Delete the whole account", key=f"adm_ok2_{uid}")
            if st.button("Delete student", key=f"adm_delstu_{uid}", disabled=not ok2, width="stretch"):
                db.delete_student(uid); db.log("delete student", sel); _flash(f"{sel} was deleted.")


# ---------------------------------------------------------------- attempts
def _attempts(db):
    att = db.all_attempts()
    if att.empty:
        st.info("No attempts yet."); return
    f1, f2, f3 = st.columns([2, 2, 1], vertical_alignment="bottom")
    codes = f1.multiselect("Exam", sorted(att.code.unique()), placeholder="All exams", key="adm_att_codes")
    who = f2.text_input("Student", placeholder="🔍 Student name", key="adm_att_who").strip().lower()
    only = f3.toggle("🚩 Flagged only", key="adm_att_flag")
    v = att
    if codes: v = v[v.code.isin(codes)]
    if who: v = v[v.name.fillna("").str.lower().str.contains(re.escape(who))]
    if only: v = v[v.flagged.fillna(0) == 1]
    show = v.assign(flag=v.flagged.fillna(0).map({1: "🚩", 0: ""}))[["id", "ts", "name", "code", "score", "maxscore", "pct", "accuracy", "switches", "flag", "submit_reason", "admin_note"]]
    st.caption(f"{len(v)} attempt(s)")
    st.dataframe(show.rename(columns={"ts": "When", "name": "Student", "code": "Exam", "pct": "Score %", "maxscore": "Out of", "submit_reason": "Ended", "admin_note": "Admin note"}), hide_index=True, width="stretch")
    st.download_button("⬇ Download these attempts (CSV)", _csv(show), "attempts.csv", "text/csv")
    if v.empty: return
    st.markdown("### Open an attempt")
    labels = {int(r.id): f"#{int(r.id)} · {r['name']} · {r.code} · {r.pct}%" + (" · 🚩" if r.flagged == 1 else "") for _, r in v.head(300).iterrows()}
    aid = st.selectbox("Attempt", list(labels), format_func=labels.get, label_visibility="collapsed", key="adm_att_sel")
    row = db.attempt_row(aid)
    if not row: return
    sw = json.loads(row["switch_log"] or "[]")
    st.markdown(_tiles([(f"{row['score']:.2f} / {row['maxscore']:.0f}", "Score"), (int(row["correct"] or 0), "Correct"), (int(row["wrong"] or 0), "Wrong"),
                        (int(row["skipped"] or 0), "Skipped"), (f"{(row['total_time'] or 0) / 60:.1f} min", "Time used")]), unsafe_allow_html=True)
    with st.container(border=True):
        st.markdown(f"**{html.escape(row['name'] or '')}** · {row['code']} · {row['ts']} · ended: **{row['submit_reason'] or 'manual'}**")
        if sw: st.markdown(f"🚩 Tab switches: **{row['switches']}** at {', '.join(sw)}" + ("" if row["flagged"] else " (flag dismissed)"))
        if row["admin_note"]: st.info(f"Admin note: {row['admin_note']}")
        det = json.loads(row["detail"] or "[]")
        if det:
            with st.expander("Question-wise result"):
                st.dataframe(pd.DataFrame([dict(No=i + 1, Topic=d.get("topic", ""), Result=d.get("Status", ""), Seconds=d.get("time", 0)) for i, d in enumerate(det)]), hide_index=True, width="stretch")
        a, b = st.columns(2, gap="large")
        with a:
            note = st.text_input("Note for the record", placeholder="e.g. false alarm: phone call", key=f"adm_note_{aid}")
            if st.button("Dismiss flag", key=f"adm_dismiss_{aid}", disabled=row["flagged"] != 1, width="stretch"):
                db.dismiss_flag(aid, note); db.log("dismiss flag", f"#{aid} {row['name']}: {note}"); _flash(f"Flag on attempt #{aid} dismissed.")
        with b:
            ok = st.checkbox("Delete this attempt", key=f"adm_okd_{aid}")
            if st.button("Delete attempt", key=f"adm_del_{aid}", disabled=not ok, width="stretch"):
                db.delete_attempt(aid); db.log("delete attempt", f"#{aid} {row['name']} {row['code']}"); _flash(f"Attempt #{aid} deleted.")


# ---------------------------------------------------------------- exams
def _exams(db, ctx):
    cat, cfg = ctx["exam_catalog"](), db.get_settings()
    hidden = {h.lower() for h in cfg["hidden_exams"]}
    att = db.all_attempts(); real = att[att.code != "PRACTICE"]
    g = real.groupby("code").agg(Attempts=("id", "count"), AvgPct=("pct", "mean"), AvgMin=("total_time", lambda x: x.mean() / 60), Flagged=("flagged", lambda x: int(x.fillna(0).sum())))
    rows = []
    for e in cat:
        a = g.loc[e["code"]] if e["code"] in g.index else None
        rows.append({"Exam": e["code"], "Source": e["source"], "Questions": e["questions"], "Minutes": e["minutes"],
                     "Visible": "Hidden" if e["code"].lower() in hidden else "✔ Visible", "Attempts": int(a.Attempts) if a is not None else 0,
                     "Avg %": round(a.AvgPct, 1) if a is not None else None, "Flagged": int(a.Flagged) if a is not None else 0})
    if rows: st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    else: st.info("No exams yet. Upload one below.")
    if cat:
        st.markdown("### Manage an exam")
        code = st.selectbox("Exam", [e["code"] for e in cat], label_visibility="collapsed", key="adm_exam_sel")
        e = next(x for x in cat if x["code"] == code); is_hidden = code.lower() in hidden
        with st.container(border=True, key="adm_exam_box"):
            vis = st.toggle("Visible to students", value=not is_hidden, key=f"adm_vis_{code}", help="Hide an exam without deleting it. Hidden exams cannot be opened, even by typing the code.")
            if vis == is_hidden:
                new = [h for h in cfg["hidden_exams"] if h.lower() != code.lower()] + ([] if vis else [code])
                db.set_setting("hidden_exams", new); db.log("exam visibility", f"{code}: {'visible' if vis else 'hidden'}"); ctx["settings_changed"](); _flash(f"{code} is now {'visible' if vis else 'hidden'}.")
            if e["source"] == "database":
                ok = st.checkbox("Delete this exam from the database", key=f"adm_okx_{code}")
                if st.button("Delete exam", key=f"adm_delx_{code}", disabled=not ok):
                    db.exam_delete(code); db.log("delete exam", code); _flash(f"{code} deleted.")
            else:
                st.caption("This exam comes from a file in your GitHub repo. Hide it here, or delete the file in GitHub to remove it for good.")
        with st.expander("🧠 Question analysis: which questions were hardest"):
            qs = db.question_stats(code)
            if qs.empty: st.caption("No attempts of this exam yet.")
            else: st.dataframe(qs.head(25), hide_index=True, width="stretch")
    st.markdown("### Add an exam")
    with st.container(border=True, key="adm_upload"):
        st.caption("Upload an exam .json file. It is stored in the database, so students see it at once and it survives restarts. Re-uploading the same name replaces it.")
        up = st.file_uploader("Exam file", type=["json"], label_visibility="collapsed", key="adm_exam_up")
        if up is not None:
            code = re.sub(r"[^A-Za-z0-9_\-]", "_", up.name.rsplit(".", 1)[0])[:60] or "UPLOAD"
            try:
                raw = json.loads(up.getvalue().decode("utf-8-sig")); ex = ctx["normalize"](raw, code)
            except (ValueError, UnicodeDecodeError) as err:
                st.error(f"This file cannot be used: {err}")
            else:
                st.success(f"`{code}`: {len(ex['questions'])} questions, {ex['duration_minutes']} minutes.")
                if st.button("➕ Add to the database", type="primary", key="adm_exam_add"):
                    db.exam_put(code, raw, ex["title"], len(ex["questions"]), ex["duration_minutes"]); db.log("add exam", code); _flash(f"{code} added.")


# ---------------------------------------------------------------- settings
def _settings(db, ctx):
    cur = db.get_settings()
    with st.form("adm_settings"), st.container():
        st.markdown("#### 🛡 Proctoring")
        a, b = st.columns(2, gap="large")
        limit = a.number_input("Tab switches that flag an exam", 1, 10, int(cur["flag_limit"]))
        auto = b.toggle("Submit the exam automatically when the limit is reached", value=bool(cur["auto_submit"]))
        st.markdown("#### 👥 Students")
        reg = st.toggle("Allow new students to create accounts", value=bool(cur["registrations_open"]), help="Turn this off once everyone has signed up.")
        ann = st.text_area("Announcement on every student's home page (leave empty for none)", value=cur["announcement"], max_chars=300)
        if st.form_submit_button("Save settings", type="primary"):
            new = {"flag_limit": int(limit), "auto_submit": bool(auto), "registrations_open": bool(reg), "announcement": ann.strip()}
            changed = [k for k, v in new.items() if cur[k] != v]
            for k in changed: db.set_setting(k, new[k])
            if changed: db.log("settings", ", ".join(f"{k}={new[k]!r}"[:80] for k in changed)); ctx["settings_changed"]()
            _flash("Settings saved." if changed else "Nothing changed.")
    st.markdown("#### 📦 Export")
    stu = db.students_summary()[["name", "joined", "attempts", "avg_pct", "best_pct", "flagged", "last_ts"]]
    att = db.all_attempts()
    e1, e2 = st.columns(2)
    e1.download_button("⬇ All students (CSV)", _csv(stu), "students.csv", "text/csv", width="stretch")
    e2.download_button("⬇ All attempts (CSV)", _csv(att), "attempts.csv", "text/csv", width="stretch")
    with st.container(border=True, key="adm_danger"):
        st.markdown("#### ⚠ Danger zone")
        ok = st.checkbox(f"I understand this deletes all {len(att)} attempts of every student and cannot be undone", key="adm_ok_purge")
        if st.button("Delete ALL attempts", disabled=not ok, key="adm_purge"):
            n = db.purge_attempts(); db.log("purge attempts", str(n)); _flash(f"Deleted {n} attempts.")
    st.caption("The admin password is set in Streamlit Secrets (ADMIN_PASSWORD). Change it there.")


# ---------------------------------------------------------------- entry point
def render(db, ctx):
    ctx["hero"]("🛠 Admin dashboard", "Students, scores, flagged attempts and exam controls", trains=False)
    top = st.columns([8, 1.3], vertical_alignment="center")
    top[0].markdown("<div class='userbar'>Signed in as <b>Administrator</b> · the session ends after 2 hours without activity</div>", unsafe_allow_html=True)
    top[1].button("Sign out", key="adm_out", on_click=ctx["sign_out"], width="stretch")
    if s.get("adm_msg"): st.success(s.pop("adm_msg"))
    t = st.tabs(["📊  Overview", "👥  Students", "🧾  Attempts", "📚  Exams", "⚙️  Settings", "🕘  Activity log"])
    with t[0]: _overview(db)
    with t[1]: _students(db)
    with t[2]: _attempts(db)
    with t[3]: _exams(db, ctx)
    with t[4]: _settings(db, ctx)
    with t[5]:
        log = db.audit_df(300)
        if log.empty: st.info("Nothing has been changed yet. Every admin action is recorded here.")
        else: st.dataframe(log, hide_index=True, width="stretch")
