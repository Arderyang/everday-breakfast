"""Generate the complete candidate from the pinned Git blob, never edit breakfast.py."""

def protect_recipe_import(source):
    import ast
    import textwrap

    matches = [
        n for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.Try)
        and n.body
        and ast.unparse(n.body[0]) == "data = json.load(uploaded_file)"
        and "count_imported" in ast.unparse(n)
    ]

    if len(matches) != 1:
        raise RuntimeError("Unexpected recipe import structure")

    node = matches[0]

    replacement = """
    try:
        data = json.load(uploaded_file)

        if isinstance(data, list):
            count_imported = 0
            count_skipped = 0

            cur.execute(
                "SET TRANSACTION ISOLATION LEVEL READ COMMITTED"
            )
            cur.execute(
                "LOCK TABLE smart_fridge.recipes "
                "IN SHARE ROW EXCLUSIVE MODE"
            )

            for item in data:
                if not isinstance(item, dict):
                    raise ValueError("Invalid recipe item")

                title = item.get("title")
                ingredients = item.get("ingredients", "")
                instructions = item.get("instructions", "")
                category = item.get("category", "其他")

                values = (
                    title, ingredients, instructions, category
                )

                if not all(isinstance(v, str) for v in values):
                    raise ValueError("Invalid recipe field type")

                title = title.strip()
                if not title:
                    raise ValueError("Empty recipe title")

                values = (
                    title, ingredients, instructions, category
                )

                cur.execute(
                    "SELECT id FROM recipes "
                    "WHERE title = ? AND ingredients = ? "
                    "AND instructions = ? AND category = ? "
                    "LIMIT 1",
                    values
                )

                if cur.fetchone() is not None:
                    count_skipped += 1
                    continue

                cur.execute(
                    "INSERT INTO recipes "
                    "(title, ingredients, instructions, category) "
                    "VALUES (?, ?, ?, ?)",
                    values
                )
                count_imported += 1

            con.commit()
            st.success(
                f"成功新增 {count_imported} 筆食譜；"
                f"略過重複食譜 {count_skipped} 筆。"
            )
        else:
            st.error("JSON 格式不正確，最外層必須是陣列格式（List）。")

    except Exception:
        con.rollback()
        st.error("食譜匯入失敗，未完成的資料已取消。")
    """

    block = textwrap.indent(
        textwrap.dedent(replacement).strip("\n"),
        " " * node.col_offset
    ) + "\n"

    lines = source.splitlines(keepends=True)
    lines[node.lineno - 1:node.end_lineno] = [block]
    result = "".join(lines)

    compile(result, "breakfast_v1.py", "exec")
    return result

import ast
import hashlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = '9ce40ead44a36851d0649ec41a4a74b5d0b07b1b'
BLOB = '0a08543b32110633ede9f39493e9dd14db1bbf23'
BRANCH = 'migration/supabase-render'


def git(*args):
    return subprocess.check_output(['git', '-C', str(ROOT), *args])


def transform(raw):
    if hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest() != BLOB:
        raise ValueError('Git blob 不符合鎖定版本；停止產生程式')
    lines = raw.decode('utf-8').splitlines()
    if len(lines) not in (1116,1117):
        raise ValueError('行數不符合預期')
    edits = []
    def edit(a,b,expected,replacement):
        actual = '\n'.join(lines[a-1:b])
        if expected not in actual:
            raise ValueError(f'原始碼錨點不符：{a}-{b}')
        edits.append((a,b,replacement))
    edit(5,5,'import sqlite3','import psycopg\nfrom fridge_db import get_db, hash_password, verify_password, setting, local_today')
    edit(10,121,'sqlite3.connect("fridge.db")','# Database schema and initial administrator are created explicitly by db_admin.py.\n')
    edit(129,129,'st.title(', 'st.title("🧊 智慧冰箱管理系統")\nst.caption("DerYangSmartFridge V1.0.0 · PostgreSQL")')
    edit(137,137,'# 側邊欄', '''# Revalidate identity and role every rerun, including after password changes/deletion.
if st.session_state.logged_in:
    con = get_db()
    cur = con.cursor()
    cur.execute("SELECT role, password_hash FROM users WHERE username = ?", (st.session_state.username,))
    account = cur.fetchone()
    con.close()
    if not account or account['password_hash'] != st.session_state.get('auth_version'):
        st.session_state.logged_in = False
        st.session_state.username = ""
        st.session_state.role = "user"
        st.rerun()
    st.session_state.role = account['role']

# 側邊欄''')
    edit(145,145,'AND password = ?', '        cur.execute("SELECT username, role, password_hash FROM users WHERE username = ?", (login_user.strip(),))')
    edit(149,149,'if user_row:', '        if user_row and verify_password(login_pass, user_row["password_hash"]):')
    edit(152,152,'user_row["role"]','            st.session_state.role = user_row["role"]\n            st.session_state.auth_version = user_row["password_hash"]')
    edit(156,156,'帳號或密碼錯誤','            time.sleep(1)\n            st.sidebar.error("帳號或密碼錯誤！")')
    edit(158,158,'預設管理員帳號','    st.info("請使用已建立的帳號登入。")')
    edit(175,175,'新密碼與確認密碼不相符','                    st.error("新密碼與確認密碼不相符！")\n                elif not 12 <= len(new_p) <= 256:\n                    st.warning("新密碼須為 12 至 256 個字元")')
    edit(179,182,'AND password = ?', '''                    cur.execute("SELECT password_hash FROM users WHERE username = ? FOR UPDATE", (st.session_state.username,))
                    matched = cur.fetchone()
                    if matched and verify_password(old_p, matched['password_hash']):
                        cur.execute("UPDATE users SET password_hash = ? WHERE username = ?", (hash_password(new_p), st.session_state.username))''')
    edit(206,206,'fridge_dict =', '''if not fridges:
    st.error("尚未初始化冰箱，請執行 db_admin.py seed。")
    st.stop()
fridge_dict = {f["name"]: f["id"] for f in fridges}''')
    edit(289,289,'use_qty =', lines[288].replace('min_value=0.1','min_value=min(0.1, float(f["quantity"]))').replace('value=1.0','value=min(1.0, float(f["quantity"]))'))
    edit(293,294,'UPDATE foods SET quantity', '''                        new_q = max(0.0, f["quantity"] - use_qty)
                        cur.execute("UPDATE foods SET quantity = ? WHERE id = ? AND quantity = ? AND quantity >= ?", (new_q, f["id"], f["quantity"], use_qty))
                        if cur.rowcount != 1:
                            con.rollback()
                            con.close()
                            st.warning("庫存已由其他使用者修改，請重新整理後操作。")
                            st.stop()''')
    edit(305,305,'UPDATE foods SET quantity = 0', '''                        cur.execute("UPDATE foods SET quantity = 0 WHERE id = ? AND quantity = ?", (f["id"], f["quantity"]))
                        if cur.rowcount != 1:
                            con.rollback()
                            con.close()
                            st.warning("庫存已變更，請重新整理。")
                            st.stop()''')
    edit(367,367,'st.secrets.get', '''                active_key = setting("GEMINI_API_KEY")
                if not active_key or not setting("GEMINI_MODEL"):
                    st.warning("請先由管理員設定 Gemini API Key 及有效模型名稱。")
                    st.stop()''')
    edit(383,383,'model=', '                            model=setting("GEMINI_MODEL"),')
    edit(394,394,'AI 辨識發生錯誤', '                            st.error("AI 辨識失敗，請檢查模型、配額及金鑰設定。")')
    edit(594,594,'if uploaded_file is not None:', '        if uploaded_file is not None and st.button("確認匯入食譜", key="confirm_recipe_import"):')
    edit(614,614,'解析檔案時發生錯誤', '                con.rollback()\n                st.error("食譜匯入失敗，未完成的資料已取消。")')
    edit(844,844,'WHERE checked = 1','                cur.execute("SELECT id, name, quantity, unit FROM shopping_list WHERE checked = 1 ORDER BY id FOR UPDATE")')
    edit(856,856,'DELETE FROM shopping_list','                    for c_id, _, _, _ in checked_items:\n                        cur.execute("DELETE FROM shopping_list WHERE id = ?", (c_id,))')
    edit(1053,1054,'DELETE FROM foods', '''                                cur.execute("LOCK TABLE fridges IN SHARE ROW EXCLUSIVE MODE")
                                cur.execute("SELECT COUNT(*) FROM fridges")
                                fridge_count = cur.fetchone()[0]
                                cur.execute("SELECT COUNT(*) FROM foods WHERE fridge_id = ?", (f_id,))
                                food_count = cur.fetchone()[0]
                                cur.execute("SELECT COUNT(*) FROM meal_plans WHERE fridge_id = ?", (f_id,))
                                plan_count = cur.fetchone()[0]
                                if fridge_count <= 1 or food_count or plan_count:
                                    con.rollback()
                                    con.close()
                                    st.warning("最後一個冰箱或仍有食材、歷史紀錄、餐點規劃的冰箱不可刪除。")
                                    st.stop()
                                cur.execute("DELETE FROM fridges WHERE id = ?", (f_id,))''')
    edit(1074,1074,'帳號與密碼不得為空','                        st.warning("帳號與密碼不得為空！")\n                    elif not 12 <= len(new_u_pass) <= 256:\n                        st.warning("密碼須為 12 至 256 個字元")')
    edit(1079,1080,'INSERT INTO users (username, password, role)', '''                            cur.execute("INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                                        (new_u_name.strip(), hash_password(new_u_pass), new_u_role))''')
    edit(1085,1085,'except sqlite3.IntegrityError','                        except psycopg.errors.UniqueViolation:\n                            con.rollback()\n                            con.close()')
    for a,b,rep in sorted(edits, reverse=True):
        lines[a-1:b] = rep.splitlines()
    result = '\n'.join(lines)+'\n'
    result = result.replace('date.today()', 'local_today()')
    # Catch accidental residual SQLite/password patterns before writing.
    if any(x in result for x in ('sqlite3','admin123','PRAGMA','AND password =','SET password =','st.secrets.get')):
        raise ValueError('發現未移除的舊資料庫或登入邏輯')
    tree = ast.parse(result, filename='breakfast_v1.py')
    # SQL is fixed, parameter counts checked in runtime adapter.
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'execute':
            if not node.args or not isinstance(node.args[0], ast.Constant) or not isinstance(node.args[0].value,str):
                raise ValueError('未審核的動態 SQL')
            q=node.args[0].value
            n=len(node.args[1].elts) if len(node.args)>1 and isinstance(node.args[1],ast.Tuple) else 0
            if q.count('?')!=n:
                raise ValueError(f'SQL 參數數量不一致：{node.lineno}')
    compile(tree, 'breakfast_v1.py', 'exec')
    return result


def main():
    if git('branch','--show-current').decode().strip() != BRANCH:
        raise SystemExit('拒絕：必須位於 migration/supabase-render 分支')
    if git('rev-parse','HEAD:breakfast.py').decode().strip() != BLOB:
        raise SystemExit('拒絕：目前分支的 breakfast.py 不符鎖定版本')
    raw=git('show', BASE+':breakfast.py')
    candidate=transform(raw)
    dest=ROOT/'breakfast_v1.py'
    if dest.exists() and dest.read_text(encoding='utf-8') != candidate:
        raise SystemExit('拒絕覆蓋已有不同內容的 breakfast_v1.py，先備份或移走')
    dest.write_text(protect_recipe_import(candidate),encoding='utf-8',newline='\n')
    print(f'PASS: {dest.name}, {len(candidate.splitlines())} lines; original unchanged')
    print('SHA256:',hashlib.sha256(candidate.encode()).hexdigest())

if __name__=='__main__':
    main()
