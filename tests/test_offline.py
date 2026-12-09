import hashlib
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from fridge_db import Row, Cursor, hash_password, verify_password, translate_sql, local_today
from db_admin import app_uri, sqlite_read, digest, read_snapshot, COLS
from build_v1 import transform

class OfflineTests(unittest.TestCase):
    def test_hash_verify(self):
        p='Different-strong-password!'
        h=hash_password(p)
        self.assertNotIn(p,h)
        self.assertTrue(verify_password(p,h))
        self.assertFalse(verify_password('other',h))
        self.assertNotEqual(h,hash_password(p))
    def test_short_password_rejected(self):
        with self.assertRaises(ValueError): hash_password('short')
    def test_malformed_hash_rejected(self):
        self.assertFalse(verify_password('x','invalid'))
        self.assertFalse(verify_password('x','pbkdf2_sha256$999999999$00$00'))
    def test_row(self):
        r=Row((1,'蘋果'),('id','name'))
        self.assertEqual(r['name'],'蘋果')
        self.assertEqual(tuple(r),(1,'蘋果'))
    def test_sql(self):
        self.assertEqual(translate_sql('SELECT * FROM foods WHERE id=?',(1,)),('SELECT * FROM foods WHERE id=%s',False))
        self.assertEqual(translate_sql('INSERT INTO foods(name) VALUES(?)',('蘋果',)),('INSERT INTO foods(name) VALUES(%s) RETURNING id',True))
        with self.assertRaises(ValueError): translate_sql('SELECT ?',())
    def test_lastrowid(self):
        raw=Mock(); raw.fetchone.return_value=(99,)
        cur=Cursor(raw);cur.execute('INSERT INTO foods(name) VALUES(?)',('蘋果',))
        self.assertEqual(cur.lastrowid,99)
        raw.execute.assert_called_once_with('INSERT INTO foods(name) VALUES(%s) RETURNING id',('蘋果',))
    def test_source_mismatch(self):
        with self.assertRaises(ValueError): transform(b'wrong file')
    def test_url(self):
        from urllib.parse import (
            urlsplit, urlunsplit, unquote
        )

        owner = urlunsplit((
            "postgresql",
            "postgres.fakeproject:fake_owner_pw@db.example.invalid:5432",
            "/postgres",
            "sslmode=require",
            ""
        ))

        fake_pw = "fake_test_p@ss:123"

        result = app_uri(owner, fake_pw)
        parsed = urlsplit(result)

        self.assertEqual(
            parsed.username,
            "fridge_app_v1.fakeproject"
        )

        self.assertEqual(
            unquote(parsed.password),
            fake_pw
        )

        self.assertEqual(
            parsed.hostname,
            "db.example.invalid"
        )

        self.assertEqual(parsed.port, 5432)
        self.assertEqual(parsed.scheme, "postgresql")
        self.assertEqual(parsed.path, "/postgres")
        self.assertEqual(parsed.query, "sslmode=require")
        self.assertNotIn("fake_owner_pw", result)
        self.assertIn("%40", result)
        self.assertIn("%3A", result)

    def test_sqlite_readonly(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'source.db'
            with sqlite3.connect(p) as c: c.execute('CREATE TABLE x (id INTEGER)')
            c.close()
            before=digest(p)
            c=sqlite_read(p)
            try:
                with self.assertRaises(sqlite3.OperationalError): c.execute('INSERT INTO x VALUES (1)')
            finally: c.close()
            self.assertEqual(before,digest(p))
            with self.assertRaises(ValueError): read_snapshot(p)
    def test_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'source.db'
            with sqlite3.connect(p) as c:
                for t,cols in COLS.items(): c.execute(f'CREATE TABLE {t} ({", ".join(cols)})')
                c.execute('INSERT INTO fridges VALUES (1,?)',('主冰箱',))
                c.execute('INSERT INTO foods VALUES (1,1,?,?,?,?,?,?,?,?)',('蛋','蛋類',2,'顆','冷藏','2026-12-01','2026-12-20',''))
            c.close()
            data=read_snapshot(p)
            self.assertEqual(data['foods'][0][2],'蛋')
            self.assertEqual(data['foods'][0][4],2)
            self.assertEqual(len(data),6)
    def test_local_date(self):
        from datetime import datetime, timezone, timedelta
        self.assertEqual(local_today(),datetime.now(timezone(timedelta(hours=8))).date())

if __name__=='__main__': unittest.main()
