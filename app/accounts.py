"""SQLite accounts, sessions and saved screening results.

The local build keeps real accounts; the public demo runs with
``STOCKLENS_AUTH=off`` so it does not depend on writable storage.
"""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import pbkdf2_hmac, sha256
from hmac import compare_digest
import json
from secrets import token_bytes, token_urlsafe
import sqlite3
from threading import Lock

from .config import db_path

SESSION_SECONDS = 7 * 24 * 60 * 60
COOKIE_NAME = 'stocklens_session'
HASH_ITERATIONS = 260_000

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_expires ON sessions(expires_at);
CREATE TABLE IF NOT EXISTS screen_results (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    strategy TEXT NOT NULL,
    market TEXT NOT NULL,
    payload TEXT NOT NULL,
    reusable INTEGER NOT NULL,
    saved_at TEXT NOT NULL,
    viewed_at TEXT NOT NULL,
    PRIMARY KEY (user_id, strategy, market)
);
"""

_screen_lock = Lock()


class AccountError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _now():
    return datetime.now(timezone.utc)


def _iso(moment):
    return moment.isoformat().replace('+00:00', 'Z')


@contextmanager
def connection():
    path = db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with connection() as conn:
        conn.executescript(SCHEMA)


def credentials(payload, register=False):
    if not isinstance(payload, dict):
        raise AccountError(400, '请填写用户名和密码。')
    raw_name, password = payload.get('username'), payload.get('password')
    username = raw_name.strip().lower() if isinstance(raw_name, str) and raw_name.isascii() else ''
    valid_password = isinstance(password, str) and 0 < len(password) <= 128
    if valid_password:
        try:
            password.encode('utf-8')
        except UnicodeError:
            valid_password = False
    if (len(username) < 3 or len(username) > 32
            or any(ch not in 'abcdefghijklmnopqrstuvwxyz0123456789_-' for ch in username)
            or not valid_password or (register and len(password) < 12)):
        if register:
            raise AccountError(400, '用户名使用 3–32 个字母、数字、短横线或下划线。密码至少 12 个字符，最多 128 个。')
        raise AccountError(401, '用户名或密码错误。')
    return username, password


def password_hash(password, salt, iterations=HASH_ITERATIONS):
    return pbkdf2_hmac('sha256', password.encode('utf-8'), salt, iterations)


def token_digest(token):
    return sha256(token.encode('ascii')).hexdigest()


def _create_session(conn, user_id, old_token):
    token = token_urlsafe(32)
    expiry = _iso(_now() + timedelta(seconds=SESSION_SECONDS))
    if old_token:
        conn.execute('DELETE FROM sessions WHERE token_hash = ?', (token_digest(old_token),))
    conn.execute(
        'INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)',
        (token_digest(token), user_id, expiry),
    )
    return token


def start_session(payload, old_token=None, register=False):
    username, password = credentials(payload, register)
    with connection() as conn:
        conn.execute('DELETE FROM sessions WHERE expires_at <= ?', (_iso(_now()),))
        if register:
            salt = token_bytes(16)
            record = f'pbkdf2_sha256:{HASH_ITERATIONS}:{salt.hex()}:{password_hash(password, salt).hex()}'
            try:
                cursor = conn.execute(
                    'INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)',
                    (username, record, _iso(_now())),
                )
            except sqlite3.IntegrityError as exc:
                raise AccountError(409, '这个用户名已被注册。') from exc
            user_id = cursor.lastrowid
        else:
            row = conn.execute(
                'SELECT id, password_hash FROM users WHERE username = ?', (username,)
            ).fetchone()
            _, iterations, salt, expected = (row['password_hash'].split(':') if row else
                                             ('pbkdf2_sha256', HASH_ITERATIONS, '00' * 16, '00' * 32))
            actual = password_hash(password, bytes.fromhex(salt), int(iterations))
            if not row or not compare_digest(actual, bytes.fromhex(expected)):
                raise AccountError(401, '用户名或密码错误。')
            user_id = row['id']
        token = _create_session(conn, user_id, old_token)
        return {'id': user_id, 'username': username}, token


def session_user(token):
    if not token:
        return None
    with connection() as conn:
        row = conn.execute('''
            SELECT u.id, u.username
            FROM sessions s JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ?
        ''', (token_digest(token), _iso(_now()))).fetchone()
        return dict(row) if row else None


def end_session(token):
    if token:
        with connection() as conn:
            conn.execute('DELETE FROM sessions WHERE token_hash = ?', (token_digest(token),))


def _response_from_row(row, cached):
    return {**json.loads(row['payload']), 'saved_at': row['saved_at'], 'cached': cached}


def latest_screen(user_id):
    with connection() as conn:
        row = conn.execute('''
            SELECT payload, saved_at FROM screen_results WHERE user_id = ?
            ORDER BY viewed_at DESC LIMIT 1
        ''', (user_id,)).fetchone()
        return _response_from_row(row, True) if row else None


def saved_screen(user_id, strategy, market, generate):
    key = (user_id, strategy, market)
    with _screen_lock, connection() as conn:
        row = conn.execute(
            'SELECT payload, reusable, saved_at FROM screen_results '
            'WHERE user_id = ? AND strategy = ? AND market = ?', key
        ).fetchone()
        if row and row['reusable']:
            conn.execute(
                'UPDATE screen_results SET viewed_at = ? WHERE user_id = ? AND strategy = ? AND market = ?',
                (_iso(_now()), *key),
            )
            return _response_from_row(row, True)

        result = generate()
        state = result['ai']['status']
        reusable = state == 'generated' or (state == 'not_needed' and result['evaluated'] > 0)
        serialized = json.dumps(result, ensure_ascii=False, allow_nan=False)
        now = _iso(_now())
        if row:
            conn.execute('''
                UPDATE screen_results SET payload = ?, reusable = ?, saved_at = ?, viewed_at = ?
                WHERE user_id = ? AND strategy = ? AND market = ?
            ''', (serialized, reusable, now, now, *key))
        else:
            conn.execute('''
                INSERT INTO screen_results
                    (user_id, strategy, market, payload, reusable, saved_at, viewed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            ''', (*key, serialized, reusable, now, now))
        return {**result, 'saved_at': now, 'cached': False}
