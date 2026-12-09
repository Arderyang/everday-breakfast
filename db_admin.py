"""Explicit, fail-closed database administration and read-only SQLite import."""
import argparse
from contextlib import closing
import getpass
import hashlib
import json
import math
import sqlite3
import sys
from datetime import date
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit
from fridge_db import CONFIG, ROOT, ROLE, SCHEMA, TABLES, hash_password, raw_connect, setting

COLS = {
    'fridges': ('id','name'),
    'foods': ('id','fridge_id','name','category','quantity','unit','location','purchase_date','expiry_date','note'),
    'transactions': ('id','food_id','action','quantity','trans_date','note'),
    'recipes': ('id','title','ingredients','instructions','category'),
    'meal_plans': ('id','fridge_id','plan_date','meal_type','dish_name','note'),
    'shopping_list': ('id','name','quantity','unit','checked'),
}


def confirm(message, expected):
    if input(message+' (輸入 '+expected+' 確認): ').strip() != expected:
        raise SystemExit('取消，未變更資料')


def password(label):
    a=getpass.getpass(label+': ')
    b=getpass.getpass('再次輸入: ')
    if a!=b or not 12<=len(a)<=256:
        raise ValueError('兩次密碼不一致或不足12字元')
    return a


def owner_uri():
    dsn=getpass.getpass('專用 Supabase Project 的 postgres Session pooler URI（含正確密碼）: ')
    u=urlsplit(dsn)
    if u.scheme not in ('postgres','postgresql') or not u.hostname or not u.hostname.endswith('.pooler.supabase.com') or u.port!=5432 or not (u.username or '').startswith('postgres.') or not u.password:
        raise ValueError('請使用 Supabase Connect 提供的 Session pooler 5432 URI；不是 API Key')
    return dsn


def app_uri(owner, pw):
    u=urlsplit(owner)
    username=ROLE+'.'+u.username.split('.',1)[1]
    return urlunsplit((u.scheme,quote(username,safe='')+':'+quote(pw,safe='')+'@'+u.hostname+':5432',u.path,u.query,''))


def write_config(values):
    current=json.loads(CONFIG.read_text(encoding='utf-8')) if CONFIG.exists() else {}
    current.update(values)
    tmp=CONFIG.with_suffix('.tmp')
    tmp.write_text(json.dumps(current,ensure_ascii=False,indent=2),encoding='utf-8')
    tmp.replace(CONFIG)


def init():
    import psycopg
    from psycopg import sql
    if CONFIG.exists():
        raise ValueError('本機設定已存在；避免覆蓋，請使用新的隔離目錄')
    dsn=owner_uri()
    u=urlsplit(dsn)
    print('目的 Project ref:',u.username.split('.',1)[1])
    confirm('請確認是智慧冰箱專用、非正式使用中的 Project','CREATE')
    pw=password('新建專用資料庫角色密碼')
    with raw_connect(dsn,runtime=False) as con:
        with con.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_namespace WHERE nspname=%s',(SCHEMA,))
            if cur.fetchone(): raise ValueError('Schema 已存在，停止；不覆蓋、不刪除')
            cur.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(ROLE,))
            if cur.fetchone(): raise ValueError('角色已存在，停止；不覆蓋')
            # Literal composition used for DDL; password never printed or written to SQL file.
            cur.execute(sql.SQL('CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD {}').format(sql.Identifier(ROLE),sql.Literal(pw)))
            cur.execute((ROOT/'database'/'schema_v1.sql').read_text(encoding='utf-8'))
    dsn_app=app_uri(dsn,pw)
    # Persist app credentials only; owner credentials remain in memory.
    write_config({'DATABASE_URL':dsn_app})
    with raw_connect(dsn_app) as con:
        print('PASS: 專用角色/Schema 連線',con.execute('SELECT current_user,current_schema()').fetchone())
    print('PASS: schema created; 尚未匯入資料或建立管理員')


def sqlite_read(path):
    p=Path(path).resolve(strict=True)
    return sqlite3.connect(p.as_uri()+'?mode=ro',uri=True)


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''): h.update(block)
    return h.hexdigest()


def audit(path):
    p=Path(path).resolve(strict=True)
    print('SQLite SHA256:',digest(p))
    with closing(sqlite_read(p)) as con:
        if con.execute('PRAGMA quick_check').fetchone()[0]!='ok': raise ValueError('SQLite quick_check 失敗')
        tables={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        print('資料表:',', '.join(sorted(tables)))
        for table in TABLES:
            if table not in tables:
                print(table, 'MISSING')
            else:
                print(table, con.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
        print('PASS: 唯讀檢查完成；未驗證來源是否為正式 Streamlit 資料庫')


def read_snapshot(path):
    out={}
    with closing(sqlite_read(path)) as con:
        con.execute('BEGIN')
        if con.execute('PRAGMA quick_check').fetchone()[0]!='ok': raise ValueError('SQLite 損毀')
        tables={r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not set(COLS)<=tables: raise ValueError('來源缺少必要資料表；請選真正的 fridge.db 或先個別轉換')
        for table,cols in COLS.items():
            existing={r[1] for r in con.execute(f'PRAGMA table_info("{table}")')}
            if not set(cols)<=existing: raise ValueError(f'{table} 欄位不完整；停止，不默默補值')
            out[table]=con.execute(f'SELECT {", ".join(cols)} FROM "{table}" ORDER BY id').fetchall()
        for row in out['foods']:
            date.fromisoformat(row[8])
            if not math.isfinite(row[4]) or row[4]<0: raise ValueError('食材數量不合法')
        for row in out['transactions']:
            if not math.isfinite(row[3]) or row[3]<0: raise ValueError('異動數量不合法')
        for row in out['meal_plans']: date.fromisoformat(row[2])
        for row in out['shopping_list']:
            if not math.isfinite(row[2]) or row[2]<=0 or row[4] not in (0,1): raise ValueError('採買資料不合法')
        if 'users' in tables:
            print('舊帳號筆數（不匯入明文密碼）:',con.execute('SELECT COUNT(*) FROM users').fetchone()[0])
    return out


def migrate(path):
    from psycopg import sql
    before=digest(path)
    data=read_snapshot(path)
    if before!=digest(path): raise ValueError('來源檔案變動；停止。請使用靜態備份')
    print('預計匯入:',{t:len(rows) for t,rows in data.items()})
    dsn=owner_uri()
    target_ref=urlsplit(dsn).username.split('.',1)[1]
    configured=urlsplit(setting('DATABASE_URL') or '')
    if configured.username != ROLE+'.'+target_ref or configured.hostname != urlsplit(dsn).hostname:
        raise ValueError('目的 Project 與本機初始化設定不一致')
    print('目的 Project ref:',target_ref)
    confirm('僅允許匯入完全空白的 smart_fridge；舊帳號需重新建立','IMPORT')
    with raw_connect(dsn,runtime=False) as con:
        with con.cursor() as cur:
            for table in TABLES:
                cur.execute(sql.SQL('LOCK TABLE {}.{} IN ACCESS EXCLUSIVE MODE').format(sql.Identifier(SCHEMA),sql.Identifier(table)))
                cur.execute(sql.SQL('SELECT COUNT(*) FROM {}.{}').format(sql.Identifier(SCHEMA),sql.Identifier(table)))
                if cur.fetchone()[0]: raise ValueError(f'{table} 非空白；拒絕重複匯入')
            for table,rows in data.items():
                cols=COLS[table]
                if rows:
                    query=sql.SQL('INSERT INTO {}.{} ({}) VALUES ({})').format(sql.Identifier(SCHEMA),sql.Identifier(table),sql.SQL(',').join(map(sql.Identifier,cols)),sql.SQL(',').join([sql.Placeholder() for _ in cols]))
                    cur.executemany(query,rows)
                cur.execute(sql.SQL('SELECT {} FROM {}.{} ORDER BY id').format(sql.SQL(',').join(map(sql.Identifier,cols)),sql.Identifier(SCHEMA),sql.Identifier(table)))
                if cur.fetchall()!=rows: raise ValueError(f'{table} 逐列核對失敗')
                # Restart identity transactionally, not setval which is non-transactional.
                max_id=max((r[0] for r in rows),default=0)
                cur.execute(sql.SQL('ALTER TABLE {}.{} ALTER COLUMN id RESTART WITH {}').format(sql.Identifier(SCHEMA),sql.Identifier(table),sql.Literal(max(max_id+1,1))))
    print('PASS: 六張資料表逐列核對；交易已提交。舊 SQLite 未修改')


def seed():
    pw=password('新 admin 登入密碼（不是資料庫密碼）')
    encoded=hash_password(pw)
    with raw_connect(setting('DATABASE_URL')) as con:
        con.execute('LOCK TABLE users IN SHARE ROW EXCLUSIVE MODE')
        if con.execute('SELECT COUNT(*) FROM users').fetchone()[0]: raise ValueError('已存在帳號，拒絕重設')
        con.execute('LOCK TABLE fridges IN SHARE ROW EXCLUSIVE MODE')
        if not con.execute('SELECT COUNT(*) FROM fridges').fetchone()[0]:
            con.execute('INSERT INTO fridges(name) VALUES (%s)',('主冰箱',))
        con.execute('INSERT INTO users(username,password_hash,role) VALUES (%s,%s,%s)',('admin',encoded,'admin'))
    print('PASS: 初始管理員建立成功，沒有固定預設密碼')


def configure_ai():
    key=getpass.getpass('Gemini API Key: ')
    model=input('您在 Google AI Studio 確認可用的模型 ID: ').strip()
    if not key or not model: raise ValueError('不可為空')
    from google import genai
    client=genai.Client(api_key=key)
    # Listing models tests credentials without sending photos or generating content.
    names={m.name.removeprefix('models/') for m in client.models.list() if m.name}
    if model.removeprefix('models/') not in names: raise ValueError('該模型未出現在可用清單；未儲存')
    write_config({'GEMINI_API_KEY':key,'GEMINI_MODEL':model.removeprefix('models/')})
    print('PASS: Gemini 模型清單檢查；拍照生成仍需實測')


def verify():
    from psycopg import sql
    with raw_connect(setting('DATABASE_URL')) as con:
        cur=con.cursor()
        cur.execute('SELECT current_user,current_schema()')
        print('PASS: identity',cur.fetchone())
        cur.execute("SELECT has_schema_privilege(current_user,'smart_fridge','CREATE'), has_schema_privilege('anon','smart_fridge','USAGE'), has_schema_privilege('authenticated','smart_fridge','USAGE')")
        if any(cur.fetchone()): raise ValueError('權限驗收不符')
        print('PASS: 無 Schema CREATE 權限，anon/authenticated 無 USAGE')
        for t in TABLES:
            cur.execute(sql.SQL('SELECT COUNT(*) FROM {}').format(sql.Identifier(t)))
            print(t,cur.fetchone()[0])
        cur.execute('SELECT COUNT(*) FROM users WHERE role=%s',('admin',))
        if cur.fetchone()[0]<1: raise ValueError('尚未建立管理員')
        # Real writes rolled back: IDs may skip due to identity sequences; data rows do not persist.
        cur.execute('INSERT INTO fridges(name) VALUES (%s) RETURNING id',('__acceptance_'+__import__('uuid').uuid4().hex,))
        fid=cur.fetchone()[0]
        cur.execute('INSERT INTO foods(fridge_id,name,quantity,expiry_date) VALUES (%s,%s,%s,%s) RETURNING id',(fid,'__acceptance',2,'2030-01-01'))
        food=cur.fetchone()[0]
        cur.execute('INSERT INTO transactions(food_id,action,quantity) VALUES (%s,%s,%s)',(food,'入庫',2))
        cur.execute('UPDATE foods SET quantity=quantity-1 WHERE id=%s AND quantity>=1 RETURNING quantity',(food,))
        if cur.fetchone()[0]!=1: raise ValueError('交易核對失敗')
        con.rollback()
        if con.execute('SELECT COUNT(*) FROM fridges WHERE id=%s',(fid,)).fetchone()[0]: raise ValueError('回滾驗收失敗')
        print('PASS: PostgreSQL 新增、異動、扣庫、回滾')


def main():
    parser=argparse.ArgumentParser()
    p=parser.add_subparsers(dest='cmd',required=True)
    for cmd in ('init','seed','verify','configure-ai'): p.add_parser(cmd)
    for cmd in ('audit','import-sqlite'): p.add_parser(cmd).add_argument('path')
    a=parser.parse_args()
    try:
        {'init':init,'seed':seed,'verify':verify,'configure-ai':configure_ai,
         'audit':lambda:audit(a.path),'import-sqlite':lambda:migrate(a.path)}[a.cmd]()
    except Exception as e:
        # No DSN, SQL parameters or private row data printed.
        print('FAIL:',type(e).__name__, '；請檢查操作、權限、資料結構或網路。未提交的交易已回滾。',file=sys.stderr)
        if isinstance(e,ValueError) and not isinstance(e, (UnicodeError, json.JSONDecodeError)):
            # Avoid potentially sensitive third-party exception text.
            print('請核對本文件指定的檔案、格式、空白目標及帳號設定。',file=sys.stderr)
        sys.exit(1)

if __name__=='__main__': main()
