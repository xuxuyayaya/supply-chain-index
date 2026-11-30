"""Initiative response site. All records and backups stay outside the repository."""
import hashlib
import hmac
import importlib.util
import io
import json
import os
import secrets
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from functools import wraps
from contextlib import contextmanager, closing
from pathlib import Path

from flask import Flask, Response, abort, jsonify, request, send_file, session
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.middleware.proxy_fix import ProxyFix

ROOT = Path(__file__).resolve().parent
PDF_ROOT = ROOT.parent / "initiative-download"
spec = importlib.util.spec_from_file_location("initiative_pdf", PDF_ROOT / "server.py")
pdf_module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pdf_module)
CONTENT = json.loads((PDF_ROOT / "content.json").read_text())
VERSION = "2026-12-18"
REVISION = hashlib.sha256(json.dumps(CONTENT, ensure_ascii=False).encode()).hexdigest()
CN = timezone(timedelta(hours=8))


def create_app(config=None):
    app = Flask(__name__, static_folder=None)
    app.config.update(
        SECRET_KEY=os.environ.get("APP_SECRET", ""),
        ADMIN_PASSWORD=os.environ.get("ADMIN_PASSWORD", ""),
        DATA_DIR=os.environ.get("DATA_DIR", str(ROOT / "local-data")),
        SESSION_COOKIE_NAME="initiative_admin",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "true") == "true",
        SESSION_COOKIE_SAMESITE="Lax",
        PERMANENT_SESSION_LIFETIME=timedelta(hours=8),
        MAX_CONTENT_LENGTH=16384,
    )
    if config:
        app.config.update(config)
    if os.environ.get("TRUST_PROXY") == "1":
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)
    if len(app.config["SECRET_KEY"]) < 32:
        raise RuntimeError("APP_SECRET must contain at least 32 characters")
    if len(app.config["ADMIN_PASSWORD"]) < 12:
        raise RuntimeError("ADMIN_PASSWORD must contain at least 12 characters")
    password_hash = generate_password_hash(app.config["ADMIN_PASSWORD"])
    password_epoch = hmac.new(app.config["SECRET_KEY"].encode(),
                              app.config["ADMIN_PASSWORD"].encode(), hashlib.sha256).hexdigest()
    data_dir = Path(app.config["DATA_DIR"])
    data_dir.mkdir(parents=True, exist_ok=True)
    db_path = data_dir / "responses.sqlite3"
    backup_lock = threading.Lock()

    @contextmanager
    def connect():
        con = sqlite3.connect(db_path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=20000")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    with connect() as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript("""
        CREATE TABLE IF NOT EXISTS responses (
          id INTEGER PRIMARY KEY, response_id TEXT NOT NULL UNIQUE,
          receipt_token TEXT NOT NULL UNIQUE, company TEXT NOT NULL,
          company_key TEXT NOT NULL, version TEXT NOT NULL,
          revision TEXT NOT NULL, content_json TEXT NOT NULL,
          confirmed_at TEXT NOT NULL,
          UNIQUE(company_key, revision)
        );
        CREATE TABLE IF NOT EXISTS login_attempts (
          bucket TEXT PRIMARY KEY, failures INTEGER NOT NULL, expires REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS confirmed_at_idx ON responses(confirmed_at);
        """)

    def backup():
        # SQLite online backup produces a consistent snapshot, including WAL writes.
        today = datetime.now(CN).strftime("%Y-%m-%d")
        directory = data_dir / "backups"
        directory.mkdir(exist_ok=True)
        target = directory / (today + ".sqlite3")
        with backup_lock:
            temporary = directory / (today + ".tmp")
            with connect() as source, closing(sqlite3.connect(temporary)) as dest:
                source.backup(dest)
            os.replace(temporary, target)
            snapshots = sorted(directory.glob("*.sqlite3"))
            for old in snapshots[:-14]:
                old.unlink()

    def public_record(row):
        return {"company": row["company"], "confirmedAt": row["confirmed_at"],
                "response_id": row["response_id"], "version": row["version"],
                "pdfUrl": "/api/receipts/" + row["receipt_token"] + ".pdf"}

    def admin_required(fn):
        @wraps(fn)
        def wrapped(*args, **kwargs):
            if not session.get("admin") or not hmac.compare_digest(
                    session.get("epoch", ""), password_epoch):
                return jsonify(error="请先登录管理后台"), 401
            return fn(*args, **kwargs)
        return wrapped

    def filters():
        clauses, args = [], []
        search = request.args.get("q", "").strip()[:100]
        if search:
            clauses.append("instr(company, ?) > 0")
            args.append(search)
        for field, op in [("start", ">="), ("end", "<")]:
            value = request.args.get(field, "")
            if value:
                try:
                    date = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=CN)
                except ValueError:
                    abort(400, "日期格式应为YYYY-MM-DD")
                if field == "end":
                    date += timedelta(days=1)
                clauses.append("confirmed_at " + op + " ?")
                args.append(date.isoformat(timespec="seconds"))
        return (" WHERE " + " AND ".join(clauses) if clauses else ""), args

    @app.before_request
    def protect_mutations():
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("Origin")
            if origin and origin.rstrip("/") != request.host_url.rstrip("/"):
                abort(403)
            if not request.is_json:
                abort(415)

    @app.after_request
    def security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(413)
    @app.errorhandler(415)
    def bad_request(error):
        return jsonify(error="请求无效，请刷新页面后重试"), error.code

    @app.get("/")
    def index():
        return Response((ROOT / "index.html").read_text(), content_type="text/html; charset=utf-8")

    @app.get("/admin")
    def admin_page():
        return Response((ROOT / "admin.html").read_text(), content_type="text/html; charset=utf-8")

    @app.get("/health")
    def health():
        with connect() as con:
            con.execute("SELECT 1").fetchone()
        return jsonify(ok=True)

    @app.post("/api/responses")
    def respond():
        data = request.get_json()
        if not isinstance(data, dict):
            abort(400)
        company = data.get("company")
        response_id = data.get("response_id")
        if (not isinstance(company, str) or not 2 <= len(company.strip()) <= 100
                or any(unicodedata.category(c).startswith("C") for c in company)
                or not isinstance(response_id, str) or not 10 <= len(response_id) <= 100
                or not all(c.isalnum() or c in "-_" for c in response_id)):
            abort(400)
        if data.get("confirmed") != "已阅读并确认响应":
            abort(400)
        company = company.strip()
        key = "".join(unicodedata.normalize("NFKC", company).split()).casefold()
        now = datetime.now(CN).isoformat(timespec="seconds")
        with connect() as con:
            con.execute("BEGIN IMMEDIATE")
            old = con.execute("SELECT * FROM responses WHERE response_id=?", (response_id,)).fetchone()
            if old and (old["company_key"] != key or old["revision"] != REVISION):
                return jsonify(error="提交编号已使用，请刷新页面后重试"), 409
            if old is None:
                old = con.execute("SELECT * FROM responses WHERE company_key=? AND revision=?",
                                  (key, REVISION)).fetchone()
            if old is not None:
                return jsonify(success=True, record=public_record(old), duplicate=True)
            token = secrets.token_urlsafe(32)
            con.execute("""INSERT INTO responses
                (response_id,receipt_token,company,company_key,version,revision,content_json,confirmed_at)
                VALUES (?,?,?,?,?,?,?,?)""",
                (response_id, token, company, key, VERSION, REVISION,
                 json.dumps(CONTENT, ensure_ascii=False), now))
            row = con.execute("SELECT * FROM responses WHERE response_id=?", (response_id,)).fetchone()
        # Backup failure must not turn a committed acknowledgement into a failed response.
        try:
            backup()
        except (OSError, sqlite3.Error):
            app.logger.exception("Database backup failed")
        return jsonify(success=True, record=public_record(row)), 201

    @app.get("/api/receipts/<token>.pdf")
    def certificate(token):
        if len(token) != 43:
            abort(404)
        with connect() as con:
            row = con.execute("SELECT * FROM responses WHERE receipt_token=?", (token,)).fetchone()
        if row is None:
            abort(404)
        # The issued content is immutable: do not silently replace it after later revisions.
        content = json.loads(row["content_json"])
        pdf = pdf_module.create_pdf(row["company"], row["confirmed_at"].replace("T", " ")[:19],
                                    content=content)
        return send_file(io.BytesIO(pdf), mimetype="application/pdf",
                         download_name="倡议响应凭证-" + row["company"] + ".pdf",
                         as_attachment=request.args.get("mode") == "download")

    @app.post("/api/admin/login")
    def login():
        data = request.get_json()
        password = data.get("password", "") if isinstance(data, dict) else ""
        if not isinstance(password, str) or len(password) > 256:
            abort(400)
        # The app is deployed with one trusted Render proxy hop.
        addr = request.remote_addr or "unknown"
        bucket = hmac.new(app.config["SECRET_KEY"].encode(), addr.encode(), hashlib.sha256).hexdigest()
        now = time.time()
        with connect() as con:
            con.execute("DELETE FROM login_attempts WHERE expires < ?", (now,))
            attempt = con.execute("SELECT * FROM login_attempts WHERE bucket=?", (bucket,)).fetchone()
            if attempt and attempt["failures"] >= 10:
                return jsonify(error="尝试次数过多，请15分钟后重试"), 429
            if not check_password_hash(password_hash, password):
                con.execute("""INSERT INTO login_attempts VALUES (?,1,?)
                    ON CONFLICT(bucket) DO UPDATE SET failures=failures+1""", (bucket, now+900))
                return jsonify(error="管理密码不正确"), 401
            con.execute("DELETE FROM login_attempts WHERE bucket=?", (bucket,))
        session.clear()
        session.update(admin=True, epoch=password_epoch, csrf=secrets.token_urlsafe(32))
        session.permanent = True
        return jsonify(ok=True, csrf=session["csrf"])

    @app.get("/api/admin/me")
    @admin_required
    def whoami():
        return jsonify(ok=True, csrf=session["csrf"])

    @app.post("/api/admin/logout")
    @admin_required
    def logout():
        if not hmac.compare_digest(request.headers.get("X-CSRF-Token", ""), session["csrf"]):
            abort(403)
        session.clear()
        return jsonify(ok=True)

    @app.get("/api/admin/responses")
    @admin_required
    def records():
        where, args = filters()
        try:
            page = min(100000, max(1, int(request.args.get("page", 1))))
        except ValueError:
            abort(400)
        with connect() as con:
            total = con.execute("SELECT count(*) FROM responses" + where, args).fetchone()[0]
            rows = con.execute("SELECT * FROM responses" + where +
                " ORDER BY id DESC LIMIT 50 OFFSET ?", [*args, (page-1)*50]).fetchall()
            all_count = con.execute("SELECT count(*) FROM responses").fetchone()[0]
        return jsonify(total=total, allCount=all_count, page=page, pageSize=50,
                       records=[dict(id=r["id"], **public_record(r)) for r in rows])

    @app.get("/api/admin/export.xlsx")
    @admin_required
    def export():
        where, args = filters()
        wb = Workbook()
        ws = wb.active
        ws.title = "倡议响应记录"
        ws.append(["序号", "响应单位", "确认时间（北京时间）", "响应状态", "倡议版本", "响应编号"])
        with connect() as con:
            for i, row in enumerate(con.execute("SELECT * FROM responses" + where + " ORDER BY id", args), 1):
                ws.append([i, row["company"], row["confirmed_at"].replace("T", " ")[:19],
                           "已确认响应", row["version"], row["response_id"]])
                # User-supplied text must never become an Excel formula.
                for cell in ws[ws.max_row]:
                    if isinstance(cell.value, str):
                        cell.data_type = "s"
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="991D28")
        for col, width in {"A":9,"B":45,"C":27,"D":17,"E":17,"F":40}.items():
            ws.column_dimensions[col].width = width
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        out = io.BytesIO(); wb.save(out); out.seek(0)
        return send_file(out, mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                         as_attachment=True, download_name="倡议响应记录.xlsx")

    @app.get("/api/admin/backup.sqlite3")
    @admin_required
    def download_backup():
        backup()
        path = data_dir / "backups" / (datetime.now(CN).strftime("%Y-%m-%d") + ".sqlite3")
        return send_file(path, as_attachment=True, download_name="倡议响应数据备份.sqlite3")

    return app


if __name__ == "__main__":
    create_app().run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
