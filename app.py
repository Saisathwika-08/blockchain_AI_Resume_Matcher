"""Blockchain AI Resume & Job Matcher - Flask web app.

Run:  python app.py      then open http://127.0.0.1:5000
Demo: python seed.py     creates sample users, resumes, credentials and jobs
"""
import os
import re
import secrets
import sqlite3
from datetime import datetime, timezone
from functools import wraps

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import blockchain as bc
import contracts as ct
import matcher as mt

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.environ.get("RESUME_APP_DATA", os.path.join(BASE_DIR, "data"))
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, "app.db")
CHAIN_PATH = os.path.join(DATA_DIR, "chain.json")


def _secret_key():
    path = os.path.join(DATA_DIR, "secret.key")
    if not os.path.exists(path):
        with open(path, "w") as f:
            f.write(secrets.token_hex(32))
    with open(path) as f:
        return f.read().strip()


app = Flask(__name__)
app.config["SECRET_KEY"] = _secret_key()
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024
chain = bc.Blockchain(CHAIN_PATH)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN ('candidate','issuer','employer')),
  display_name TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS resumes(
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL, filename TEXT, text TEXT NOT NULL,
  sha256 TEXT NOT NULL, version INTEGER NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS jobs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, employer_id INTEGER NOT NULL, title TEXT NOT NULL,
  company TEXT NOT NULL, description TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS credentials(
  id INTEGER PRIMARY KEY AUTOINCREMENT, credential_id TEXT UNIQUE NOT NULL, issuer_id INTEGER NOT NULL,
  holder_id INTEGER NOT NULL, title TEXT NOT NULL, details TEXT NOT NULL, issued_at TEXT NOT NULL,
  cred_hash TEXT NOT NULL);
"""


def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ database
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(_exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    with sqlite3.connect(DB_PATH) as con:
        con.executescript(SCHEMA)


init_db()


# ------------------------------------------------------------- auth and CSRF
def csrf_token():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return session["csrf"]


app.jinja_env.globals["csrf_token"] = csrf_token


@app.before_request
def before_request():
    chain.reload()  # pick up any manual edit of data/chain.json
    if request.method == "POST":
        token = session.get("csrf")
        if not token or token != request.form.get("csrf_token"):
            abort(400, "Missing or invalid form token. Reload the page and try again.")


def current_user():
    uid = session.get("uid")
    if uid is None:
        return None
    return get_db().execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()


@app.context_processor
def inject_user():
    return {"user": current_user()}


def login_required(role=None):
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                flash("Please sign in first.", "bad")
                return redirect(url_for("login", next=request.path))
            if role and user["role"] != role:
                abort(403, f"This page is for {role} accounts.")
            return fn(*args, **kwargs)
        return wrapper
    return decorator


ERRORS = (ValueError, ct.ContractError, bc.ChainError)


# ------------------------------------------------------------------ services
def create_user(username, password, role, display_name):
    username = (username or "").strip().lower()
    display_name = (display_name or "").strip()
    if not re.fullmatch(r"[a-z0-9_]{3,30}", username):
        raise ValueError("Username must be 3-30 characters: lowercase letters, digits or underscore.")
    if len(password or "") < 6:
        raise ValueError("Password must be at least 6 characters.")
    if role not in ("candidate", "issuer", "employer"):
        raise ValueError("Choose a valid account type.")
    if not display_name:
        raise ValueError("Enter your name or organisation name.")
    db = get_db()
    if db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
        raise ValueError("That username is already taken.")
    if role == "issuer":  # smart contract: registers the issuer on-chain first
        ct.register_issuer(chain, username, role, display_name)
    db.execute("INSERT INTO users(username, password_hash, role, display_name, created_at) VALUES(?,?,?,?,?)",
               (username, generate_password_hash(password), role, display_name, now_iso()))
    db.commit()
    return db.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()


def save_resume(user, text, filename, share=None):
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) < 30:
        raise ValueError("The resume text is too short to analyse.")
    db = get_db()
    version = db.execute("SELECT COUNT(*) FROM resumes WHERE user_id = ?", (user["id"],)).fetchone()[0] + 1
    digest = bc.sha256_hex(text)
    ct.register_resume(chain, user["username"], user["role"], digest, version)
    db.execute("INSERT INTO resumes(user_id, filename, text, sha256, version, created_at) VALUES(?,?,?,?,?,?)",
               (user["id"], filename or "pasted text", text, digest, version, now_iso()))
    db.commit()
    if share is not None and ct.State(chain).consents.get(user["username"]) != share:
        ct.set_consent(chain, user["username"], user["role"], share)
    return version


def issue_credential(issuer, holder_username, title, details):
    db = get_db()
    holder = db.execute("SELECT * FROM users WHERE username = ?", ((holder_username or "").strip().lower(),)).fetchone()
    if holder is None:
        raise ValueError("No candidate with that username exists.")
    title, details, issued_at = (title or "").strip(), (details or "").strip(), now_iso()
    cred_id, digest, _info = ct.issue_credential(chain, issuer["username"], issuer["role"],
                                                 holder["username"], holder["role"], title, details, issued_at)
    db.execute("INSERT INTO credentials(credential_id, issuer_id, holder_id, title, details, issued_at, cred_hash)"
               " VALUES(?,?,?,?,?,?,?)", (cred_id, issuer["id"], holder["id"], title, details, issued_at, digest))
    db.commit()
    return cred_id


CRED_SQL = """
SELECT c.*, i.username AS issuer_username, i.display_name AS issuer_org,
       h.username AS holder_username, h.display_name AS holder_name
FROM credentials c JOIN users i ON i.id = c.issuer_id JOIN users h ON h.id = c.holder_id
"""


def credentials_where(clause, params, state):
    rows = get_db().execute(CRED_SQL + " WHERE " + clause + " ORDER BY c.id DESC", params).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["check"] = ct.verify_credential(state, item)
        out.append(item)
    return out


def latest_resume(user_id):
    return get_db().execute("SELECT * FROM resumes WHERE user_id = ? ORDER BY id DESC LIMIT 1", (user_id,)).fetchone()


def job_text(job):
    return f"{job['title']}\n{job['description']}"


def rank_for_job(job, state, verified_only=False):
    """Rank every candidate who agreed to share, after the blockchain integrity check."""
    rows = get_db().execute(
        "SELECT u.id AS user_id, u.username, u.display_name, r.text, r.version, r.created_at "
        "FROM users u JOIN resumes r ON r.id = (SELECT MAX(id) FROM resumes WHERE user_id = u.id) "
        "WHERE u.role = 'candidate'").fetchall()
    candidates, excluded, hidden = [], [], 0
    for row in rows:
        if not state.consents.get(row["username"], False):
            hidden += 1
            continue
        integrity = ct.verify_resume(state, row["username"], row["text"])
        if integrity["status"] != "intact":
            excluded.append({"username": row["username"], "name": row["display_name"], "integrity": integrity})
            continue
        creds = credentials_where("h.username = ?", (row["username"],), state)
        valid = sum(1 for c in creds if c["check"]["status"] == "valid")
        if verified_only and valid == 0:
            continue
        candidates.append({"key": row["username"], "name": row["display_name"], "text": row["text"],
                           "version": row["version"], "integrity": integrity,
                           "valid_creds": valid, "total_creds": len(creds)})
    ranked = mt.match_candidates(job_text(job), candidates) if candidates else []
    ranked.sort(key=lambda r: (r["score"], r["item"]["valid_creds"]), reverse=True)
    return ranked, excluded, hidden


# -------------------------------------------------------------- public pages
@app.route("/")
def index():
    ok, _problems = chain.validate()
    txs = sum(len(b["transactions"]) for b in chain.chain)
    return render_template("index.html", blocks=len(chain.chain), txs=txs, valid=ok)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        try:
            user = create_user(request.form.get("username"), request.form.get("password"),
                               request.form.get("role"), request.form.get("display_name"))
        except ERRORS as exc:
            flash(str(exc), "bad")
        else:
            session.clear()
            session["uid"] = user["id"]
            flash("Account created. Welcome!", "ok")
            return redirect(url_for("dashboard"))
    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        row = get_db().execute("SELECT * FROM users WHERE username = ?",
                               ((request.form.get("username") or "").strip().lower(),)).fetchone()
        if row and check_password_hash(row["password_hash"], request.form.get("password") or ""):
            session.clear()
            session["uid"] = row["id"]
            target = request.args.get("next", "")
            if target.startswith("/") and not target.startswith("//"):
                return redirect(target)
            return redirect(url_for("dashboard"))
        flash("Wrong username or password.", "bad")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/dashboard")
@login_required()
def dashboard():
    return redirect(url_for({"candidate": "candidate_home", "issuer": "issuer_home",
                             "employer": "employer_home"}[current_user()["role"]]))


@app.route("/verify")
def verify():
    cred_id = (request.args.get("id") or "").strip().upper()
    result = None
    if cred_id:
        rows = credentials_where("c.credential_id = ?", (cred_id,), ct.State(chain))
        result = rows[0] if rows else {}
    return render_template("verify.html", cred_id=cred_id, result=result)


@app.route("/chain")
def explorer():
    ok, problems = chain.validate()
    counts = {}
    for _i, _h, tx in chain.iter_txs():
        counts[tx["type"]] = counts.get(tx["type"], 0) + 1
    return render_template("explorer.html", blocks=list(reversed(chain.chain)), valid=ok, problems=problems,
                           counts=counts, difficulty=chain.difficulty)


# ---------------------------------------------------------------- candidate
@app.route("/candidate")
@login_required("candidate")
def candidate_home():
    user, db, state = current_user(), get_db(), ct.State(chain)
    resume = latest_resume(user["id"])
    creds = credentials_where("h.username = ?", (user["username"],), state)
    profile = integrity = None
    matches = []
    if resume:
        profile = mt.parse_profile(resume["text"])
        integrity = ct.verify_resume(state, user["username"], resume["text"])
        for c in creds:
            c["in_resume"] = mt.claim_in_text(resume["text"], c["title"])
        jobs = [dict(j) | {"text": job_text(j)} for j in db.execute("SELECT * FROM jobs ORDER BY id DESC").fetchall()]
        if jobs:
            matches = mt.match_jobs(resume["text"], jobs)
    return render_template("candidate.html", resume=resume, profile=profile, integrity=integrity, creds=creds,
                           shared=state.consents.get(user["username"], False), matches=matches)


@app.route("/candidate/resume", methods=["POST"])
@login_required("candidate")
def candidate_upload():
    user = current_user()
    text, filename = request.form.get("text", ""), None
    upload = request.files.get("file")
    try:
        if upload and upload.filename:
            filename = upload.filename
            text = mt.extract_text(upload.filename, upload.read())
        version = save_resume(user, text, filename, share=bool(request.form.get("share")))
        flash(f"Resume version {version} analysed, hashed and registered on the blockchain.", "ok")
    except ERRORS as exc:
        flash(str(exc), "bad")
    except Exception:
        flash("That file could not be read. Try pasting the text instead.", "bad")
    return redirect(url_for("candidate_home"))


@app.route("/candidate/share", methods=["POST"])
@login_required("candidate")
def candidate_share():
    user = current_user()
    allow = request.form.get("allow") == "1"
    try:
        ct.set_consent(chain, user["username"], user["role"], allow)
        flash("Employers can now see your resume." if allow else "Your resume is now hidden from employers.", "ok")
    except ERRORS as exc:
        flash(str(exc), "bad")
    return redirect(url_for("candidate_home"))


@app.route("/demo/tamper-resume", methods=["POST"])
@login_required("candidate")
def demo_tamper_resume():
    """Demo only: edit the stored resume behind the blockchain's back."""
    resume = latest_resume(current_user()["id"])
    if resume:
        db = get_db()
        db.execute("UPDATE resumes SET text = ? WHERE id = ?", (resume["text"] + "\nSenior Architect, 15 years of experience.", resume["id"]))
        db.commit()
        flash("The stored resume was edited directly in the database. Check the integrity result below.", "bad")
    return redirect(url_for("candidate_home"))


# ------------------------------------------------------------------- issuer
@app.route("/issuer")
@login_required("issuer")
def issuer_home():
    user, state = current_user(), ct.State(chain)
    issued = credentials_where("i.username = ?", (user["username"],), state)
    return render_template("issuer.html", registered=state.issuers.get(user["username"]), issued=issued)


@app.route("/issuer/issue", methods=["POST"])
@login_required("issuer")
def issuer_issue():
    try:
        cred_id = issue_credential(current_user(), request.form.get("holder"), request.form.get("title"),
                                   request.form.get("details"))
        flash(f"Credential {cred_id} issued and recorded on the blockchain.", "ok")
    except ERRORS as exc:
        flash(str(exc), "bad")
    return redirect(url_for("issuer_home"))


@app.route("/issuer/revoke/<cred_id>", methods=["POST"])
@login_required("issuer")
def issuer_revoke(cred_id):
    try:
        ct.revoke_credential(chain, current_user()["username"], cred_id)
        flash(f"Credential {cred_id} revoked on the blockchain.", "ok")
    except ERRORS as exc:
        flash(str(exc), "bad")
    return redirect(url_for("issuer_home"))


# ----------------------------------------------------------------- employer
@app.route("/employer")
@login_required("employer")
def employer_home():
    jobs = get_db().execute("SELECT * FROM jobs WHERE employer_id = ? ORDER BY id DESC", (current_user()["id"],)).fetchall()
    return render_template("employer.html", jobs=jobs)


@app.route("/employer/jobs", methods=["POST"])
@login_required("employer")
def employer_create_job():
    user = current_user()
    title, description = request.form.get("title", "").strip(), request.form.get("description", "").strip()
    if not title or len(description) < 30:
        flash("Enter a job title and a description of at least 30 characters.", "bad")
        return redirect(url_for("employer_home"))
    db = get_db()
    cur = db.execute("INSERT INTO jobs(employer_id, title, company, description, created_at) VALUES(?,?,?,?,?)",
                     (user["id"], title, user["display_name"], description, now_iso()))
    db.commit()
    flash("Job posted.", "ok")
    return redirect(url_for("employer_job", job_id=cur.lastrowid))


def _own_job(job_id):
    job = get_db().execute("SELECT * FROM jobs WHERE id = ? AND employer_id = ?", (job_id, current_user()["id"])).fetchone()
    if job is None:
        abort(404, "Job not found.")
    return job


@app.route("/employer/jobs/<int:job_id>")
@login_required("employer")
def employer_job(job_id):
    job, state = _own_job(job_id), ct.State(chain)
    verified_only = request.args.get("verified") == "1"
    ranked, excluded, hidden = rank_for_job(job, state, verified_only)
    recorded = [m for m in state.matches if m["job_id"] == job_id and m["employer"] == current_user()["username"]]
    return render_template("job.html", job=job, requirements=mt.parse_profile(job_text(job), is_job=True),
                           ranked=ranked, excluded=excluded, hidden=hidden, verified_only=verified_only,
                           recorded=recorded, embedder=mt.get_embedder().name)


@app.route("/employer/jobs/<int:job_id>/record", methods=["POST"])
@login_required("employer")
def employer_record(job_id):
    job, user = _own_job(job_id), current_user()
    ranked, _excluded, _hidden = rank_for_job(job, ct.State(chain))
    try:
        info = ct.record_match(chain, user["username"], user["role"], job_id, job_text(job),
                               [(r["item"]["key"], r["score"]) for r in ranked])
        flash(f"Ranking of {len(ranked)} candidates recorded in block #{info['block']}.", "ok")
    except ERRORS as exc:
        flash(str(exc), "bad")
    return redirect(url_for("employer_job", job_id=job_id))


@app.route("/employer/candidate/<username>")
@login_required("employer")
def employer_candidate(username):
    state = ct.State(chain)
    row = get_db().execute("SELECT * FROM users WHERE username = ? AND role = 'candidate'", (username,)).fetchone()
    if row is None:
        abort(404, "Candidate not found.")
    if not ct.can_view_candidate(state, current_user()["role"], username):
        abort(403, "This candidate has not agreed to share their resume with employers.")
    resume = latest_resume(row["id"])
    if resume is None:
        abort(404, "This candidate has not uploaded a resume yet.")
    integrity = ct.verify_resume(state, username, resume["text"])
    creds = credentials_where("h.username = ?", (username,), state)
    for c in creds:
        c["in_resume"] = mt.claim_in_text(resume["text"], c["title"])
    job, fit = None, None
    if request.args.get("job", "").isdigit():
        job = get_db().execute("SELECT * FROM jobs WHERE id = ? AND employer_id = ?",
                               (int(request.args["job"]), current_user()["id"])).fetchone()
        if job:
            fit = mt.match_candidates(job_text(job), [{"key": username, "text": resume["text"]}])[0]
    return render_template("candidate_view.html", cand=row, resume=resume, integrity=integrity, creds=creds,
                           profile=mt.parse_profile(resume["text"]), job=job, fit=fit)


# ------------------------------------------------------------------- errors
@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
def http_error(err):
    return render_template("error.html", code=err.code, message=err.description), err.code


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
