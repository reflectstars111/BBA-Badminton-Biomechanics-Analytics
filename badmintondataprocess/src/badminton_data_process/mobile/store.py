"""SQLite is local to one host. Each write transition is a short transaction."""

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256, scrypt
import json
import os
from pathlib import Path
import secrets
import shutil
import sqlite3
from time import time
from uuid import uuid4


class Problem(Exception):
    def __init__(self, status, code, message, retryable=False):
        self.status, self.code, self.message, self.retryable = status, code, message, retryable
        super().__init__(message)


def uid(kind):
    return f"{kind}_{uuid4().hex}"


def dump(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(value):
    return sha256(value.encode()).hexdigest()


def password_hash(password, salt):
    return scrypt(password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=256 * 1024**2, dklen=32)


def missing():
    return Problem(404, "NOT_FOUND", "资源不存在或已过期。")


def owned(db, table, key, owner):
    if table not in {"uploads", "jobs", "previews", "media"}:
        raise ValueError(table)
    row = db.execute(f"SELECT * FROM {table} WHERE id=? AND owner=?", (key, owner)).fetchone()
    if row is None:
        raise missing()
    return row


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
 id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, salt BLOB NOT NULL, verifier BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
 hash TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id), expires INTEGER NOT NULL);
CREATE INDEX IF NOT EXISTS sessions_ttl ON sessions(expires);
CREATE TABLE IF NOT EXISTS attempts (bucket TEXT PRIMARY KEY, count INTEGER NOT NULL, until INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS uploads (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id), created INTEGER NOT NULL,
 info TEXT NOT NULL, media_id TEXT UNIQUE NOT NULL);
CREATE TABLE IF NOT EXISTS transfers (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 name TEXT NOT NULL, size INTEGER NOT NULL, sha TEXT NOT NULL, chunk INTEGER NOT NULL,
 created INTEGER NOT NULL, updated INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'receiving',
 error TEXT, attempts INTEGER NOT NULL DEFAULT 0,
 upload TEXT UNIQUE REFERENCES uploads(id) ON DELETE CASCADE, UNIQUE(owner,sha,size));
CREATE INDEX IF NOT EXISTS transfers_queue ON transfers(state,updated);
CREATE TABLE IF NOT EXISTS transfer_parts (
 transfer TEXT NOT NULL REFERENCES transfers(id) ON DELETE CASCADE,
 part INTEGER NOT NULL, sha TEXT NOT NULL, PRIMARY KEY(transfer,part));
CREATE TABLE IF NOT EXISTS media (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, upload TEXT NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
 path TEXT NOT NULL, mime TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS previews (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, upload TEXT NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
 kind TEXT NOT NULL, view TEXT NOT NULL, frame INTEGER NOT NULL, info TEXT NOT NULL,
 UNIQUE(upload,kind,view,frame));
CREATE TABLE IF NOT EXISTS jobs (
 id TEXT PRIMARY KEY, owner TEXT NOT NULL, upload TEXT NOT NULL REFERENCES uploads(id) ON DELETE CASCADE,
 idem TEXT NOT NULL, params TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
 stage TEXT, progress REAL, eta INTEGER, reason TEXT, created INTEGER NOT NULL, updated INTEGER NOT NULL,
 attempt INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0, report TEXT,
 actions TEXT NOT NULL DEFAULT '[]', UNIQUE(owner,idem));
CREATE TABLE IF NOT EXISTS practice_progress (
 owner TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
 question TEXT NOT NULL, previews INTEGER NOT NULL DEFAULT 0,
 choice TEXT CHECK(choice IN ('A','B','UNSURE')), PRIMARY KEY(owner,question));
CREATE TABLE IF NOT EXISTS match_profiles (
 job TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
 features TEXT NOT NULL, mapping TEXT, version INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS match_progress (
 job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
 peer TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
 question TEXT NOT NULL, previews INTEGER NOT NULL DEFAULT 0, choice TEXT,
 PRIMARY KEY(job,peer,question));
CREATE INDEX IF NOT EXISTS jobs_queue ON jobs(status,created);
CREATE INDEX IF NOT EXISTS jobs_history ON jobs(owner,created,id);
"""


@dataclass(frozen=True)
class Store:
    root: Path
    home: Path
    max_bytes: int = 2 * 1024**3
    ttl: int = 86400
    retention_days: int = 30
    registration: bool = False
    ai: bool = False

    @classmethod
    def env(cls):
        root = Path(os.getenv("BBA_PROJECT_ROOT", Path(__file__).resolve().parents[3])).resolve()
        home = Path(os.getenv("BBA_MOBILE_HOME", Path.home() / ".bba" / "mobile")).expanduser().resolve()
        return cls(
            root,
            home,
            int(os.getenv("BBA_MAX_UPLOAD_MB", "2048")) * 1024**2,
            int(os.getenv("BBA_SESSION_SECONDS", "86400")),
            int(os.getenv("BBA_RETENTION_DAYS", "30")),
            os.getenv("BBA_ALLOW_REGISTRATION") == "1",
            os.getenv("BBA_COACH_AI") == "1",
        )

    def init(self):
        if min(self.max_bytes, self.ttl, self.retention_days) <= 0:
            raise ValueError("Upload limit, session lifetime and retention must be positive")
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(SCHEMA)
        with self.connect(True) as db:
            if "eta" not in {c["name"] for c in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN eta INTEGER")
        return self

    @contextmanager
    def connect(self, write=False):
        db = sqlite3.connect(self.home / "mobile.sqlite3", timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def folder(self, upload):
        # Never resolve a user supplied filename or URL as a filesystem path.
        if not (
            upload.startswith("u_")
            and len(upload) == 34
            and all(c in "0123456789abcdef" for c in upload[2:])
        ):
            raise missing()
        path = self.home / upload
        if path.resolve() != path:
            raise missing()
        return path

    def register_media(self, db, owner, upload, path, mime="video/mp4", key=None):
        key = key or uid("m")
        path = path.resolve(strict=True)
        relative = path.relative_to(self.folder(upload))
        if not path.is_file() or not path.stat().st_size:
            raise ValueError("Missing media")
        db.execute(
            "INSERT INTO media VALUES(?,?,?,?,?)", (key, owner, upload, relative.as_posix(), mime)
        )
        return "/api/v1/media/" + key

    def create_account(self, username, password):
        salt = secrets.token_bytes(16)
        verifier = password_hash(password, salt)
        user = uid("user")
        try:
            with self.connect(True) as db:
                db.execute("INSERT INTO accounts VALUES(?,?,?,?)", (user, username, salt, verifier))
        except sqlite3.IntegrityError:
            raise Problem(409, "NAME_TAKEN", "该用户名不可用。") from None
        return {"user_id": user, "username": username}

    def throttle(self, bucket, count, window):
        now = int(time())
        with self.connect(True) as db:
            row = db.execute("SELECT * FROM attempts WHERE bucket=?", (bucket,)).fetchone()
            if row and row["until"] > now:
                if row["count"] >= count:
                    raise Problem(429, "RATE_LIMIT", "请求频繁，请稍后重试。", True)
                db.execute("UPDATE attempts SET count=count+1 WHERE bucket=?", (bucket,))
            else:
                db.execute("INSERT OR REPLACE INTO attempts VALUES(?,1,?)", (bucket, now + window))

    def login(self, username, password):
        with self.connect() as db:
            user = db.execute("SELECT * FROM accounts WHERE username=?", (username,)).fetchone()
        actual = password_hash(password, user["salt"] if user else bytes(16))
        if not user or not secrets.compare_digest(actual, user["verifier"]):
            raise Problem(401, "INVALID_LOGIN", "用户名或密码错误。")
        token, expires = secrets.token_urlsafe(32), int(time()) + self.ttl
        with self.connect(True) as db:
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(token), user["id"], expires))
        return dict(access_token=token, token_type="bearer", expires_at=expires, user_id=user["id"])

    def remove(self, owner, upload, cutoff=None):
        with self.connect(True) as db:
            row = owned(db, "uploads", upload, owner)
            active = db.execute(
                "SELECT 1 FROM jobs WHERE upload=? AND status IN ('queued','running')", (upload,)
            ).fetchone()
            if active:
                raise Problem(409, "TASK_ACTIVE", "存在排队或运行中的任务。")
            if cutoff and (
                row["created"] >= cutoff
                or db.execute(
                    "SELECT 1 FROM jobs WHERE upload=? AND updated>=?", (upload, cutoff)
                ).fetchone()
            ):
                return
            folder = self.folder(upload)
            if folder.exists():
                shutil.rmtree(folder)
            db.execute("DELETE FROM uploads WHERE id=?", (upload,))

    def cleanup(self):
        now = int(time())
        cutoff = now - self.retention_days * 86400
        with self.connect(True) as db:
            db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
            db.execute("DELETE FROM attempts WHERE until<=?", (now,))
            expired = db.execute("SELECT id,owner FROM uploads WHERE created<?", (cutoff,)).fetchall()
        for row in expired:
            try:
                self.remove(row["owner"], row["id"], cutoff)
            except Problem:
                continue
