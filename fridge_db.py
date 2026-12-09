"""Backend-only connection and compatibility adapter for fixed legacy SQL."""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ROLE = 'fridge_app_v1'
SCHEMA = 'smart_fridge'
TABLES = ('fridges','foods','transactions','recipes','meal_plans','users','shopping_list')
CONFIG = ROOT / 'fridge_local_config.json'
_tls = threading.local()


def setting(key, default=None):
    if os.environ.get(key):
        return os.environ[key]
    if CONFIG.exists():
        return json.loads(CONFIG.read_text(encoding='utf-8')).get(key, default)
    return default


def local_today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def hash_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 256:
        raise ValueError('密碼長度必須為 12 至 256 個字元')
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600_000)
    return f'pbkdf2_sha256$600000${salt.hex()}${digest.hex()}'


def verify_password(password, encoded):
    try:
        if not isinstance(password, str) or len(password) > 256:
            return False
        algorithm, rounds, salt, digest = encoded.split('$')
        if algorithm != 'pbkdf2_sha256' or rounds != '600000' or len(salt) != 32 or len(digest) != 64:
            return False
        actual = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(actual, bytes.fromhex(digest))
    except (ValueError, AttributeError, TypeError):
        return False


class Row(tuple):
    def __new__(cls, values, columns):
        obj = super().__new__(cls, values)
        obj.columns = tuple(columns)
        return obj

    def __getitem__(self, item):
        if isinstance(item, str):
            item = self.columns.index(item)
        return super().__getitem__(item)


def translate_sql(query, params=()):
    # Original app contains fixed SQL literals; values always bound separately.
    if query.count('?') != len(params):
        raise ValueError('SQL placeholder count mismatch')
    q = query.replace('%', '%%').replace('?', '%s') if params else query
    inserted_food = bool(re.match(r'\s*INSERT\s+INTO\s+foods\s*\(', query, re.I))
    if inserted_food:
        q = q.rstrip().rstrip(';') + ' RETURNING id'
    return q, inserted_food


class Cursor:
    def __init__(self, raw):
        self.raw = raw
        self.lastrowid = None

    def execute(self, query, params=()):
        sql, returning = translate_sql(query, params)
        self.lastrowid = None
        if params:
            self.raw.execute(sql, params)
        else:
            self.raw.execute(sql)
        if returning:
            self.lastrowid = self.raw.fetchone()[0]
        return self

    @property
    def rowcount(self):
        return self.raw.rowcount

    def fetchone(self):
        row = self.raw.fetchone()
        return None if row is None else Row(row, [c.name for c in self.raw.description])

    def fetchall(self):
        columns = [c.name for c in self.raw.description]
        return [Row(row, columns) for row in self.raw.fetchall()]


class Connection:
    def __init__(self, raw):
        self.raw = raw
    def cursor(self):
        return Cursor(self.raw.cursor())
    def commit(self):
        self.raw.commit()
    def rollback(self):
        self.raw.rollback()
    def close(self):
        self.raw.close()
        active = getattr(_tls, 'active', [])
        if self in active:
            active.remove(self)


def raw_connect(dsn, *, runtime=True):
    import psycopg
    if not dsn:
        raise RuntimeError('未設定 DATABASE_URL')
    # Enforce TLS. Optional CA path enables hostname verification.
    ca = setting('PGSSLROOTCERT')
    tls = {'sslmode': 'verify-full', 'sslrootcert': ca} if ca else {'sslmode': 'require'}
    con = psycopg.connect(dsn, connect_timeout=10, **tls)
    try:
        con.execute('SET search_path TO smart_fridge, pg_catalog')
        con.execute("SET statement_timeout = '20s'")
        if runtime:
            user, schema = con.execute('SELECT current_user, current_schema()').fetchone()
            if user != ROLE or schema != SCHEMA:
                raise RuntimeError('拒絕連線：必須使用專用角色及 Schema，禁止使用 postgres 管理員')
        con.commit()
        return con
    except BaseException:
        con.close()
        raise


def get_db():
    con = Connection(raw_connect(setting('DATABASE_URL')))
    if not hasattr(_tls, 'active'):
        _tls.active = []
    _tls.active.append(con)
    return con


def close_all():
    for con in list(getattr(_tls, 'active', [])):
        con.close()  # psycopg rolls back uncommitted transactions on close
