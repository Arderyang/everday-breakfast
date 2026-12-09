from datetime import date, datetime, timedelta
import calendar
import io
import json
import psycopg
from fridge_db import get_db, hash_password, verify_password, setting, local_today
import time
from google import genai
import streamlit as st

# Database schema and initial administrator are created explicitly by db_admin.py.

# --- 2. 介面全域常數與登入控制 ---
CATEGORIES = ["肉類", "蔬菜", "水果", "乳製品", "蛋類", "海鮮", "飲料", "調味料", "冷凍食品", "其他"]
LOCATIONS = ["冷藏", "冷凍", "常溫"]

st.set_page_config(page_title="智慧冰箱管理系統", page_icon="🧊", layout="centered")

st.title("🧊 智慧冰箱管理系統")
st.caption("DerYangSmartFridge V1.0.0 · PostgreSQL")

# Session State 初始化登入狀態
if "logged_in" not in st.session_state:
    st.session_state.logged_in = False
    st.session_state.username = ""
    st.session_state.role = "user"

# Revalidate identity and role every rerun, including after password changes/deletion.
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

# 側邊欄
st.sidebar.subheader("🔐 系統登入與權限")
if not st.session_state.logged_in:
    login_user = st.sidebar.text_input("帳號", key="login_user")
    login_pass = st.sidebar.text_input("密碼", type="password", key="login_pass")
    if st.sidebar.button("登入", type="primary"):
        con = get_db()
        cur = con.cursor()
        cur.execute("SELECT username, role, password_hash FROM users WHERE username = ?", (login_user.strip(),))
        user_row = cur.fetchone()
        con.close()
        
        if user_row and verify_password(login_pass, user_row["password_hash"]):
            st.session_state.logged_in = True
            st.session_state.username = user_row["username"]
            st.session_state.role = user_row["role"]
            st.session_state.auth_version = user_row["password_hash"]
            st.success("登入成功！")
            st.rerun()
        else:
            time.sleep(1)
            st.sidebar.error("帳號或密碼錯誤！")
    
    st.info("請使用已建立的帳號登入。")
    st.stop()
else:
    st.sidebar.write(f"👤 當前使用者：**{st.session_state.username}**")
    st.sidebar.write(f"🛡️ 身份權限：**{'管理員 (Admin)' if st.session_state.role == 'admin' else '一般使用者 (User)'}**")
    
    with st.sidebar.expander("🔑 修改我的密碼"):
        with st.form("change_password_form"):
            old_p = st.text_input("舊密碼", type="password")
            new_p = st.text_input("新密碼", type="password")
            confirm_p = st.text_input("確認新密碼", type="password")
            change_btn = st.form_submit_button("確認修改")
            
            if change_btn:
                if not old_p or not new_p or not confirm_p:
                    st.warning("請填寫所有欄位！")
                elif new_p != confirm_p:
                    st.error("新密碼與確認密碼不相符！")
                elif not 12 <= len(new_p) <= 256:
                    st.warning("新密碼須為 12 至 256 個字元")
                else:
                    con = get_db()
                    cur = con.cursor()
                    cur.execute("SELECT password_hash FROM users WHERE username = ? FOR UPDATE", (st.session_state.username,))
                    matched = cur.fetchone()
                    if matched and verify_password(old_p, matched['password_hash']):
                        cur.execute("UPDATE users SET password_hash = ? WHERE username = ?", (hash_password(new_p), st.session_state.username))
                        con.commit()
                        con.close()
                        st.success("密碼修改成功！請重新登入。")
                        time.sleep(1)
                        st.session_state.logged_in = False
                        st.rerun()
                    else:
                        con.close()
                        st.error("舊密碼錯誤！")

    if st.sidebar.button("登出系統"):
        st.session_state.logged_in = False
        st.session_state.username = ""
        st.session_state.role = "user"
        st.rerun()

# 選擇冰箱
con = get_db()
cur = con.cursor()
cur.execute("SELECT id, name FROM fridges")
fridges = cur.fetchall()
con.close()

if not fridges:
    st.error("尚未初始化冰箱，請執行 db_admin.py seed。")
    st.stop()
fridge_dict = {f["name"]: f["id"] for f in fridges}
selected_fridge_name = st.sidebar.selectbox("選擇目前冰箱", list(fridge_dict.keys()))
current_fridge_id = fridge_dict[selected_fridge_name]

# --- 3. 標籤頁導覽（依權限動態調整） ---
if st.session_state.role == "admin":
    tab1, tab2, tab3, tab4, tab5, tab6, tab7, tab8 = st.tabs(["📦 庫存", "📸 拍照AI", "🍳 食譜", "🍽️ 三餐與早餐規劃", "🛒 採買", "📋 取出紀錄", "📊 報表", "⚙️ 系統管理"])
else:
    tab1, tab2, tab3, tab4, tab5, tab6, tab7 = st.tabs(["📦 庫存", "📸 拍照AI", "🍳 食譜", "🍽️ 三餐與早餐規劃", "🛒 採買", "📋 取出紀錄", "📊 報表"])

# --- 標籤一：庫存管理 ---
with tab1:
    st.subheader(f"📦 食材庫存管理 ({selected_fridge_name})")
    
    with st.expander("➕ 手動新增食材"):
        with st.form("manual_add_food_form"):
            m_name = st.text_input("食材名稱")
            m_cat = st.selectbox("分類", CATEGORIES, key="m_cat")
            col_q1, col_q2 = st.columns(2)
            with col_q1:
                m_qty = st.number_input("數量", min_value=0.1, value=1.0, step=1.0, key="m_qty")
            with col_q2:
                m_unit = st.text_input("單位（如：個、克、瓶）", value="個", key="m_unit")
            m_loc = st.selectbox("存放位置", LOCATIONS, key="m_loc")
            m_expiry = st.date_input("有效期限", value=local_today() + timedelta(days=14), key="m_expiry")
            m_note = st.text_input("備註說明", key="m_note")
            
            m_submitted = st.form_submit_button("確認新增入庫", type="primary")
            if m_submitted:
                if not m_name.strip():
                    st.warning("請輸入食材名稱！")
                else:
                    con = get_db()
                    cur = con.cursor()
                    cur.execute("""INSERT INTO foods 
                        (fridge_id, name, category, quantity, unit, location, purchase_date, expiry_date, note)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (current_fridge_id, m_name.strip(), m_cat, m_qty, m_unit, m_loc, local_today().isoformat(), m_expiry.isoformat(), m_note.strip() or "手動新增"))
                    fid = cur.lastrowid
                    cur.execute("INSERT INTO transactions(food_id, action, quantity, trans_date, note) VALUES(?,?,?,?,?)",
                                (fid, "入庫", m_qty, local_today().isoformat(), "手動新增入庫"))
                    con.commit()
                    con.close()
                    st.success(f"✅ 成功手動新增 {m_qty:g} {m_unit} 的 {m_name.strip()}！")
                    st.rerun()

    st.divider()
    
    con = get_db()
    cur = con.cursor()
    cur.execute("SELECT * FROM foods WHERE fridge_id = ? AND quantity > 0 ORDER BY expiry_date ASC", (current_fridge_id,))
    foods = cur.fetchall()
    con.close()
    
    if foods:
        st.markdown("##### 現有庫存清單 (依效期排序)")
        st.caption("燈號備註：常溫、冷凍30天內🔴紅燈、90天內🟠橘燈；冷藏3天內🟠橘燈、過期🔴紅燈")
        for f in foods:
            expiry_date = date.fromisoformat(f["expiry_date"])
            days_left = (expiry_date - local_today()).days
            location = f["location"]
            
            if location in ["常溫", "冷凍"]:
                if days_left <= 30:
                    status_emoji = "🔴"
                elif days_left <= 90:
                    status_emoji = "🟠"
                else:
                    status_emoji = "🟢"
            else:
                if days_left < 0:
                    status_emoji = "🔴"
                elif days_left <= 3:
                    status_emoji = "🟠"
                else:
                    status_emoji = "🟢"
                
            with st.expander(f"{status_emoji} {f['name']} ({f['quantity']:g} {f['unit']}) - 到期日: {f['expiry_date']}"):
                st.write(f"**分類：** {f['category']} | **位置：** {f['location']}")
                st.write(f"**備註：** {f['note'] or '無'}")
                
                col1, col2 = st.columns(2)
                with col1:
                    use_qty = st.number_input("消耗數量", min_value=min(0.1, float(f["quantity"])), max_value=float(f["quantity"]), value=min(1.0, float(f["quantity"])), step=1.0, key=f"use_{f['id']}")
                    if st.button("消耗/取出", key=f"btn_use_{f['id']}"):
                        con = get_db()
                        cur = con.cursor()
                        new_q = max(0.0, f["quantity"] - use_qty)
                        cur.execute("UPDATE foods SET quantity = ? WHERE id = ? AND quantity = ? AND quantity >= ?", (new_q, f["id"], f["quantity"], use_qty))
                        if cur.rowcount != 1:
                            con.rollback()
                            con.close()
                            st.warning("庫存已由其他使用者修改，請重新整理後操作。")
                            st.stop()
                        cur.execute("INSERT INTO transactions(food_id, action, quantity, trans_date, note) VALUES(?,?,?,?,?)",
                                    (f["id"], "取出", use_qty, local_today().isoformat(), "手動消耗"))
                        con.commit()
                        con.close()
                        st.success(f"已從庫存扣除 {use_qty:g} {f['unit']} 的 {f['name']}！")
                        st.rerun()
                with col2:
                    if st.button("🗑️ 刪除此項", key=f"del_{f['id']}"):
                        con = get_db()
                        cur = con.cursor()
                        cur.execute("UPDATE foods SET quantity = 0 WHERE id = ? AND quantity = ?", (f["id"], f["quantity"]))
                        if cur.rowcount != 1:
                            con.rollback()
                            con.close()
                            st.warning("庫存已變更，請重新整理。")
                            st.stop()
                        cur.execute("INSERT INTO transactions(food_id, action, quantity, trans_date, note) VALUES(?,?,?,?,?)",
                                    (f["id"], "刪除", f["quantity"], local_today().isoformat(), "手動刪除"))
                        con.commit()
                        con.close()
                        st.success("已刪除該食材！")
                        st.rerun()
                
                st.markdown("---")
                with st.form(key=f"edit_food_form_{f['id']}"):
                    st.markdown(f"**✏️ 編輯 {f['name']} 的屬性**")
                    
                    curr_cat_idx = CATEGORIES.index(f["category"]) if f["category"] in CATEGORIES else 9
                    curr_loc_idx = LOCATIONS.index(f["location"]) if f["location"] in LOCATIONS else 0
                    try:
                        curr_exp_date = date.fromisoformat(f["expiry_date"])
                    except Exception:
                        curr_exp_date = local_today() + timedelta(days=14)
                    
                    edit_cat = st.selectbox("修改分類", CATEGORIES, index=curr_cat_idx, key=f"edit_cat_{f['id']}")
                    edit_loc = st.selectbox("修改存放位置", LOCATIONS, index=curr_loc_idx, key=f"edit_loc_{f['id']}")
                    edit_expiry = st.date_input("修改有效期限", value=curr_exp_date, key=f"edit_expiry_{f['id']}")
                    
                    submit_edit = st.form_submit_button("儲存修改")
                    if submit_edit:
                        con = get_db()
                        cur = con.cursor()
                        cur.execute("""
                            UPDATE foods 
                            SET category = ?, location = ?, expiry_date = ? 
                            WHERE id = ?
                        """, (edit_cat, edit_loc, edit_expiry.isoformat(), f["id"]))
                        con.commit()
                        con.close()
                        st.success(f"✅ {f['name']} 的屬性已成功更新！")
                        time.sleep(0.5)
                        st.rerun()
    else:
        st.info("目前冰箱內沒有食材，您可以透過上方「➕ 手動新增食材」或切換至「📸 拍照AI」加入！")

# --- 標籤二：手機拍照與 Google Gemini AI 辨識入庫 ---
with tab2:
    st.subheader(f"📸 Google AI 智慧拍照辨識入庫 ({selected_fridge_name})")
    
    if "ai_result_name" not in st.session_state:
        st.session_state.ai_result_name = ""
    if "ai_result_cat" not in st.session_state:
        st.session_state.ai_result_cat = "其他"
    if "ai_result_qty" not in st.session_state:
        st.session_state.ai_result_qty = 1.0
    if "ai_result_unit" not in st.session_state:
        st.session_state.ai_result_unit = "個"

    camera_image = st.camera_input("拍攝冰箱內部或單一食材")
    
    if camera_image is not None:
        from PIL import Image
        image = Image.open(camera_image)
        st.image(image, caption="已拍攝的照片", use_container_width=True)
        
        if st.button("🤖 開始讓 Gemini 分析食材"):
            with st.spinner("AI 正在分析影像中的食材與數量，若遇伺服器忙碌將自動重試..."):
                active_key = setting("GEMINI_API_KEY")
                if not active_key or not setting("GEMINI_MODEL"):
                    st.warning("請先由管理員設定 Gemini API Key 及有效模型名稱。")
                    st.stop()
                client = genai.Client(api_key=active_key)
                
                prompt = (
                    "請仔細分析這張照片中的主要食材及其數量。請嚴格依照下列格式回答，不要有其他廢話：\n"
                    "名稱: [食材名稱]\n"
                    "分類: [肉類/蔬菜/水果/乳製品/蛋類/海鮮/飲料/調味料/冷凍食品/其他]\n"
                    "數量: [數字]\n"
                    "單位: [單位]"
                )
                
                success = False
                ai_text = ""
                for attempt in range(3):
                    try:
                        response = client.models.generate_content(
                            model=setting("GEMINI_MODEL"),
                            contents=[image, prompt]
                        )
                        ai_text = response.text.strip()
                        success = True
                        break
                    except Exception as e:
                        if "503" in str(e) and attempt < 2:
                            time.sleep(2)
                            continue
                        else:
                            st.error("AI 辨識失敗，請檢查模型、配額及金鑰設定。")
                            break
                
                if success and ai_text:
                    parsed_any = False
                    for line in ai_text.split("\n"):
                        if "名稱" in line:
                            val = line.split(":")[-1].split("：")[-1].strip().replace("]", "").replace("[", "")
                            if val:
                                st.session_state.ai_result_name = val
                                parsed_any = True
                        elif "分類" in line:
                            cat_val = line.split(":")[-1].split("：")[-1].strip().replace("]", "").replace("[", "")
                            if cat_val in CATEGORIES:
                                st.session_state.ai_result_cat = cat_val
                        elif "數量" in line:
                            try:
                                q_str = line.split(":")[-1].split("：")[-1].strip()
                                import re
                                numbers = re.findall(r"\d+\.?\d*", q_str)
                                if numbers:
                                    st.session_state.ai_result_qty = float(numbers[0])
                            except Exception:
                                pass
                        elif "單位" in line:
                            u_val = line.split(":")[-1].split("：")[-1].strip().replace("]", "").replace("[", "")
                            if u_val:
                                st.session_state.ai_result_unit = u_val
                    
                    if parsed_any:
                        st.success("🎉 AI 分析成功！")
                        st.rerun()
                    else:
                        st.warning(f"AI 回傳內容無法正確解析，原始回應為：\n{ai_text}")

    st.markdown("##### 📝 確認辨識與入庫資訊")
    f_name = st.text_input("食材名稱", value=st.session_state.ai_result_name)
    default_cat_idx = CATEGORIES.index(st.session_state.ai_result_cat) if st.session_state.ai_result_cat in CATEGORIES else 9
    f_cat = st.selectbox("分類", CATEGORIES, index=default_cat_idx)
    f_qty = st.number_input("數量", min_value=0.1, value=float(st.session_state.ai_result_qty), step=1.0)
    f_unit = st.text_input("單位", value=st.session_state.ai_result_unit)
    f_loc = st.selectbox("存放位置", LOCATIONS)
    f_expiry = st.date_input("有效期限", value=local_today() + timedelta(days=14))
    
    if st.button("確認入庫", type="primary", key="btn_ai_submit"):
        if not f_name.strip():
            st.warning("請輸入食材名稱！")
        else:
            con = get_db()
            cur = con.cursor()
            cur.execute("""INSERT INTO foods 
                (fridge_id, name, category, quantity, unit, location, purchase_date, expiry_date, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (current_fridge_id, f_name.strip(), f_cat, f_qty, f_unit, f_loc, local_today().isoformat(), f_expiry.isoformat(), "AI 拍照辨識入庫"))
            fid = cur.lastrowid
            cur.execute("INSERT INTO transactions(food_id, action, quantity, trans_date, note) VALUES(?,?,?,?,?)",
                        (fid, "入庫", f_qty, local_today().isoformat(), "AI 拍照入庫"))
            con.commit()
            con.close()
            st.success(f"✅ 成功將 {f_qty:g} {f_unit} 的 {f_name.strip()} 加入冰箱！")

# --- 標籤三：食譜管理與匯入 ---
with tab3:
    st.subheader("🍳 食譜管理與智慧推薦")
    
    con = get_db()
    cur = con.cursor()
    recipe_mode = st.radio("選擇操作模式", ["📜 檢視食譜清單", "✍️ 手動新增食譜", "📥 匯入 JSON 食譜檔案"], horizontal=True)
    
    if recipe_mode == "📜 檢視食譜清單":
        st.markdown(f"##### 現有食譜庫存狀態檢查 ({selected_fridge_name})")
        
        cur.execute("SELECT name, quantity FROM foods WHERE fridge_id = ? AND quantity > 0", (current_fridge_id,))
        fridge_foods = {row["name"].strip(): row["quantity"] for row in cur.fetchall()}
        
        cur.execute("SELECT id, title, ingredients, instructions, category FROM recipes")
        recipes = cur.fetchall()
        
        if recipes:
            for r_id, title, ingredients, instructions, category in recipes:
                import re
                raw_lines = [l.strip() for l in ingredients.split('\n') if l.strip()]
                
                needed_items = []
                for line in raw_lines:
                    parts = re.split(r'[/／,，、]', line)
                    if len(parts) >= 3:
                        ing_name = parts[0].strip()
                        try:
                            ing_qty = float(parts[1].strip())
                        except:
                            ing_qty = 1.0
                        ing_unit = parts[2].strip()
                        needed_items.append((ing_name, ing_qty, ing_unit))
                    elif len(parts) == 2:
                        ing_name = parts[0].strip()
                        try:
                            ing_qty = float(parts[1].strip())
                            ing_unit = "個"
                        except:
                            ing_qty = 1.0
                            ing_unit = parts[1].strip()
                        needed_items.append((ing_name, ing_qty, ing_unit))
                    else:
                        if line.strip():
                            needed_items.append((line.strip(), 1.0, "個"))
                
                matched_count = 0
                missing_items = []
                
                for ing_name, ing_qty, ing_unit in needed_items:
                    found = False
                    for f_name in fridge_foods.keys():
                        if f_name in ing_name or ing_name in f_name:
                            found = True
                            break
                    if found:
                        matched_count += 1
                    else:
                        missing_items.append((ing_name, ing_qty, ing_unit))
                
                if not needed_items:
                    status_light = "🟢"
                elif matched_count == len(needed_items):
                    status_light = "🟢"
                elif matched_count == 0:
                    status_light = "🔴"
                else:
                    status_light = "🟠"
                
                with st.expander(f"{status_light} {title}（分類：{category or '一般'}）"):
                    st.markdown(f"**所需食材：**\n{ingredients}")
                    if missing_items:
                        missing_str = ", ".join([f"{name} ({qty:g}{unit})" for name, qty, unit in missing_items])
                        st.warning(f"⚠️ 缺少的食材：{missing_str}")
                        
                        if st.button("📥 將缺少的食材直接入庫", key=f"stock_missing_{r_id}", type="primary"):
                            for m_name, m_qty, m_unit in missing_items:
                                cur.execute("""INSERT INTO foods 
                                    (fridge_id, name, category, quantity, unit, location, purchase_date, expiry_date, note)
                                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                                    (current_fridge_id, m_name, "其他", m_qty, m_unit, "冷藏", local_today().isoformat(), (local_today() + timedelta(days=14)).isoformat(), f"食譜「{title}」缺少補齊入庫"))
                                fid = cur.lastrowid
                                cur.execute("INSERT INTO transactions(food_id, action, quantity, trans_date, note) VALUES(?,?,?,?,?)",
                                            (fid, "入庫", m_qty, local_today().isoformat(), f"食譜缺料直接入庫"))
                            con.commit()
                            st.success("✅ 已成功將缺少的食材依品名/數量/單位直接加入冰箱庫存！")
                            time.sleep(1)
                            st.rerun()
                            
                        if st.button("🛒 將缺少的食材加入採買清單", key=f"add_missing_shop_{r_id}"):
                            for m_name, m_qty, m_unit in missing_items:
                                cur.execute("INSERT INTO shopping_list (name, quantity, unit) VALUES (?, ?, ?)", (m_name, m_qty, m_unit))
                            con.commit()
                            st.success("✅ 已成功將缺少的食材加入「採買」分頁中！")
                            time.sleep(0.8)
                            st.rerun()
                    else:
                        st.success("🎉 目前冰箱庫存皆已備齊！")
                    st.markdown(f"**作法步驟：**\n{instructions}")
                    
                    if st.button("🗑️ 刪除此食譜", key=f"del_recipe_{r_id}"):
                        cur.execute("DELETE FROM recipes WHERE id = ?", (r_id,))
                        con.commit()
                        st.success("已成功刪除食譜！")
                        st.rerun()
        else:
            st.info("目前尚無食譜，請切換至「手動新增食譜」或「匯入 JSON 食譜檔案」加入！")
            
    elif recipe_mode == "✍️ 手動新增食譜":
        st.markdown("##### 📝 填寫新食譜資訊")
        with st.form("add_recipe_form"):
            new_title = st.text_input("食譜名稱")
            new_cat = st.selectbox("料理分類", ["家常菜", "湯品", "點心", "主食", "異國料理", "其他"])
            new_ing = st.text_area("所需食材（每行一項，格式：品名/數量/單位，例如：\n洋蔥/1/顆\n牛肉/200/克）")
            new_inst = st.text_area("作法步驟說明")
            
            submitted = st.form_submit_button("儲存食譜", type="primary")
            if submitted:
                if not new_title.strip():
                    st.warning("請輸入食譜名稱！")
                else:
                    cur.execute("INSERT INTO recipes (title, ingredients, instructions, category) VALUES (?, ?, ?, ?)",
                                (new_title.strip(), new_ing, new_inst, new_cat))
                    con.commit()
                    st.success(f"✅ 成功新增食譜：{new_title.strip()}！")
                    st.rerun()
                    
    elif recipe_mode == "📥 匯入 JSON 食譜檔案":
        st.markdown("""
        ##### 📁 上傳 JSON 格式食譜檔案
        檔案格式範例：
        ```json
        [
          {"title": "番茄炒蛋", "ingredients": "番茄/2/顆\\n雞蛋/3/顆", "instructions": "先炒蛋再炒番茄", "category": "家常菜"}
        ]
        ```
        """)
        
        uploaded_file = st.file_uploader("選擇 JSON 檔案", type=["json"])
        if uploaded_file is not None and st.button("確認匯入食譜", key="confirm_recipe_import"):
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
                
    con.close()

# --- 標籤四：每日、每周與每月三餐/早餐規劃 ---
with tab4:
    st.subheader(f"🍽️ 三餐與早餐規劃 ({selected_fridge_name})")
    
    plan_tab_1, plan_tab_2, plan_tab_3 = st.tabs(["📝 每日規劃新增", "📅 每周規劃表", "🗓️ 每月規劃總覽與匯出"])
    
    con = get_db()
    cur = con.cursor()
    
    # --- 規劃子分頁 1：每日單日新增與當日清單 ---
    with plan_tab_1:
        st.info("在這裡您可以新增指定日期的早、中、晚餐。下方亦會提示目前冰箱內需優先消耗的食材！")
        
        cur.execute("SELECT name, quantity, unit, expiry_date, location FROM foods WHERE fridge_id = ? AND quantity > 0 ORDER BY expiry_date ASC LIMIT 6", (current_fridge_id,))
        urgent_foods = cur.fetchall()
        
        if urgent_foods:
            st.markdown("##### 🚨 冰箱優先消耗食材提示")
            cols = st.columns(min(len(urgent_foods), 3))
            for idx, uf in enumerate(urgent_foods):
                with cols[idx % 3]:
                    st.markdown(f"▪️ **{uf['name']}**")
                    st.caption(f"剩 {uf['quantity']:g} {uf['unit']} (到期日: {uf['expiry_date']})")
        
        st.divider()
        selected_plan_date = st.date_input("選擇規劃日期", value=local_today(), key="single_plan_date")
        
        with st.form("meal_plan_form"):
            col_p1, col_p2 = st.columns(2)
            with col_p1:
                p_meal_type = st.selectbox("餐別", ["早餐", "午餐", "晚餐"])
            with col_p2:
                p_dish = st.text_input("預定菜色 / 規劃內容", placeholder="例如：無糖豆漿 + 水煮蛋")
            
            p_note = st.text_input("備註說明（選填）", placeholder="例如：使用快到期的雞蛋")
            
            plan_submitted = st.form_submit_button("儲存餐點規劃", type="primary")
            if plan_submitted:
                if not p_dish.strip():
                    st.warning("請輸入預定菜色！")
                else:
                    cur.execute("""
                        INSERT INTO meal_plans (fridge_id, plan_date, meal_type, dish_name, note)
                        VALUES (?, ?, ?, ?, ?)
                    """, (current_fridge_id, selected_plan_date.isoformat(), p_meal_type, p_dish.strip(), p_note.strip()))
                    con.commit()
                    st.success(f"✅ 成功新增 {selected_plan_date} 的【{p_meal_type}】規劃！")
                    st.rerun()

        st.divider()
        st.markdown(f"##### 📋 {selected_plan_date} 當日餐點清單")
        
        cur.execute("""
            SELECT id, meal_type, dish_name, note 
            FROM meal_plans 
            WHERE fridge_id = ? AND plan_date = ? 
            ORDER BY CASE meal_type WHEN '早餐' THEN 1 WHEN '午餐' THEN 2 ELSE 3 END
        """, (current_fridge_id, selected_plan_date.isoformat()))
        plans = cur.fetchall()
        
        if plans:
            for p_id, m_type, d_name, note_txt in plans:
                col_l1, col_l2, col_l3 = st.columns([1, 3, 1])
                with col_l1:
                    st.markdown(f"**【{m_type}】**")
                with col_l2:
                    st.markdown(f"🍽️ **{d_name}**" + (f" (備註: {note_txt})" if note_txt else ""))
                with col_l3:
                    if st.button("🗑️ 刪除", key=f"del_plan_{p_id}"):
                        cur.execute("DELETE FROM meal_plans WHERE id = ?", (p_id,))
                        con.commit()
                        st.success("已刪除此餐點規劃！")
                        st.rerun()
        else:
            st.info(f"📅 {selected_plan_date} 目前尚無餐點規劃，請透過上方表單新增。")

    # --- 規劃子分頁 2：每周規劃表（已修復變數綁定） ---
    with plan_tab_2:
        st.markdown("##### 📅 週菜單與早餐總覽表")
        week_ref_date = st.date_input("選擇基準日期（系統將自動計算整週）", value=local_today(), key="week_ref_date_fixed")
        
        start_of_week = week_ref_date - timedelta(days=week_ref_date.weekday())
        end_of_week = start_of_week + timedelta(days=6)
        
        st.caption(f"🗓️ 當前檢視區間：**{start_of_week.isoformat()} (週一) ～ {end_of_week.isoformat()} (週日)**")
        
        view_filter = st.radio("檢視模式", ["全部三餐", "僅看早餐 ☀️"], horizontal=True)
        
        cur.execute("""
            SELECT plan_date, meal_type, dish_name, note
            FROM meal_plans
            WHERE fridge_id = ? AND plan_date BETWEEN ? AND ?
            ORDER BY plan_date ASC, CASE meal_type WHEN '早餐' THEN 1 WHEN '午餐' THEN 2 ELSE 3 END
        """, (current_fridge_id, start_of_week.isoformat(), end_of_week.isoformat()))
        week_data = cur.fetchall()
        
        week_dict = {}
        for i in range(7):
            d_str = (start_of_week + timedelta(days=i)).isoformat()
            week_dict[d_str] = []
            
        for row in week_data:
            week_dict[row["plan_date"]].append(row)
            
        weekday_names = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]
        
        for i in range(7):
            curr_d = start_of_week + timedelta(days=i)
            curr_d_str = curr_d.isoformat()
            items = week_dict[curr_d_str]
            
            with st.expander(f"📆 {curr_d_str} ({weekday_names[i]}) — 共 {len(items)} 項規劃"):
                if items:
                    for it in items:
                        if view_filter == "僅看早餐 ☀️" and it["meal_type"] != "早餐":
                            continue
                        st.markdown(f"- **【{it['meal_type']}】** {it['dish_name']}" + (f" （_{it['note']}_）" if it['note'] else ""))
                else:
                    st.caption("尚無規劃餐點")

    # --- 規劃子分頁 3：每月規劃總覽與 Excel (CSV) 匯出 ---
    with plan_tab_3:
        st.markdown("##### 🗓️ 月度三餐與早餐統計總覽與匯出")
        
        col_m1, col_m2 = st.columns(2)
        with col_m1:
            sel_year = st.number_input("年份", min_value=2024, max_value=2030, value=local_today().year)
        with col_m2:
            sel_month = st.number_input("月份", min_value=1, max_value=12, value=local_today().month)
            
        m_start = date(sel_year, sel_month, 1).isoformat()
        _, last_day = calendar.monthrange(sel_year, sel_month)
        m_end = date(sel_year, sel_month, last_day).isoformat()
        
        cur.execute("""
            SELECT plan_date, meal_type, dish_name, note
            FROM meal_plans
            WHERE fridge_id = ? AND plan_date BETWEEN ? AND ?
            ORDER BY plan_date ASC, CASE meal_type WHEN '早餐' THEN 1 WHEN '午餐' THEN 2 ELSE 3 END
        """, (current_fridge_id, m_start, m_end))
        month_rows = cur.fetchall()
        
        if month_rows:
            st.success(f"📊 {sel_year} 年 {sel_month} 月份共有 **{len(month_rows)}** 筆餐點規劃")
            
            bf_count = sum(1 for r in month_rows if r['meal_type'] == '早餐')
            st.write(f"☀️ 其中早餐總計：**{bf_count}** 次")
            
            csv_buffer = io.StringIO()
            csv_buffer.write('\ufeff')
            csv_buffer.write("日期,餐別,菜色內容,備註\n")
            for r in month_rows:
                d_val = r['plan_date']
                m_val = r['meal_type']
                dish_val = r['dish_name'].replace('"', '""')
                note_val = (r['note'] or '').replace('"', '""')
                csv_buffer.write(f'"{d_val}","{m_val}","{dish_val}","{note_val}"\n')
            
            st.download_button(
                label="📥 下載此月份規劃 Excel (CSV 檔)",
                data=csv_buffer.getvalue(),
                file_name=f"meal_plans_{sel_year}_{sel_month:02d}.csv",
                mime="text/csv",
                type="primary"
            )
            
            st.divider()
            
            m_dict = {}
            for r in month_rows:
                p_date = r['plan_date']
                if p_date not in m_dict:
                    m_dict[p_date] = []
                m_dict[p_date].append(f"【{r['meal_type']}】{r['dish_name']}" + (f" ({r['note']})" if r['note'] else ""))
                
            for d_key in sorted(m_dict.keys()):
                st.markdown(f"**📌 {d_key}**")
                for d_dish in m_dict[d_key]:
                    st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;▪️ {d_dish}")
        else:
            st.info(f"📅 {sel_year} 年 {sel_month} 月份目前尚無任何餐點規劃。")
            
    con.close()

# --- 標籤五：採買清單 ---
with tab5:
    st.subheader(f"🛒 採買清單 ({selected_fridge_name})")
    st.info("您可以手動新增採買項目（包含數量與單位），勾選已購買的項目後可一鍵快速加入當前冰箱庫存！")
    
    con = get_db()
    cur = con.cursor()
    
    with st.form("add_shop_form"):
        col_s1, col_s2, col_s3 = st.columns([2, 1, 1])
        with col_s1:
            shop_name = st.text_input("食材名稱", placeholder="例如：蘋果")
        with col_s2:
            shop_qty = st.number_input("數量", min_value=0.1, value=1.0, step=1.0)
        with col_s3:
            shop_unit = st.text_input("單位", value="個")
            
        shop_submitted = st.form_submit_button("加入採買清單", type="primary")
        if shop_submitted:
            if shop_name.strip():
                cur.execute("INSERT INTO shopping_list (name, quantity, unit) VALUES (?, ?, ?)", 
                            (shop_name.strip(), shop_qty, shop_unit.strip() or "個"))
                con.commit()
                st.success(f"已加入採買：{shop_name.strip()} {shop_qty:g} {shop_unit}")
                st.rerun()
            else:
                st.warning("請輸入食材名稱！")
            
    st.divider()
    cur.execute("SELECT id, name, quantity, unit, checked FROM shopping_list")
    shop_items = cur.fetchall()
    
    if shop_items:
        for s_id, s_name, s_qty, s_unit, checked in shop_items:
            is_checked = st.checkbox(f"{s_name} — {s_qty:g} {s_unit}", value=bool(checked), key=f"shop_{s_id}")
            if is_checked != bool(checked):
                cur.execute("UPDATE shopping_list SET checked = ? WHERE id = ?", (int(is_checked), s_id))
                con.commit()
        
        col_btn1, col_btn2 = st.columns(2)
        with col_btn1:
            if st.button("📥 將已勾選項目加入冰箱庫存", type="primary"):
                cur.execute("SELECT id, name, quantity, unit FROM shopping_list WHERE checked = 1 ORDER BY id FOR UPDATE")
                checked_items = cur.fetchall()
                if checked_items:
                    for c_id, c_name, c_qty, c_unit in checked_items:
                        cur.execute("""INSERT INTO foods 
                            (fridge_id, name, category, quantity, unit, location, purchase_date, expiry_date, note)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                            (current_fridge_id, c_name, "其他", c_qty, c_unit, "冷藏", local_today().isoformat(), (local_today() + timedelta(days=14)).isoformat(), "採買清單購入"))
                        fid = cur.lastrowid
                        cur.execute("INSERT INTO transactions(food_id, action, quantity, trans_date, note) VALUES(?,?,?,?,?)",
                                    (fid, "入庫", c_qty, local_today().isoformat(), "採買購入入庫"))
                    
                    for c_id, _, _, _ in checked_items:
                        cur.execute("DELETE FROM shopping_list WHERE id = ?", (c_id,))
                    con.commit()
                    st.success("🎉 已成功將勾選的採買項目依品名/數量/單位加入冰箱庫存！")
                    time.sleep(1)
                    st.rerun()
                else:
                    st.warning("您尚未勾選任何已購買的項目！")
        with col_btn2:
            if st.button("🗑️ 清除已勾選項目"):
                cur.execute("DELETE FROM shopping_list WHERE checked = 1")
                con.commit()
                st.success("已清除勾選項目！")
                st.rerun()
    else:
        st.info("目前採買清單是空的。")
    con.close()

# --- 標籤六：取出紀錄 ---
with tab6:
    st.subheader("📋 冰箱食材異動紀錄")
    con = get_db()
    cur = con.cursor()
    cur.execute("""
        SELECT t.trans_date, f.name, t.action, t.quantity, f.unit, t.note
        FROM transactions t
        JOIN foods f ON t.food_id = f.id
        WHERE f.fridge_id = ?
        ORDER BY t.id DESC LIMIT 50
    """, (current_fridge_id,))
    logs = cur.fetchall()
    con.close()
    
    if logs:
        for l_date, name, action, qty, unit, note in logs:
            st.markdown(f"- **{l_date}** | 執行 **{action}** 了 `{qty:g} {unit}` 的 **{name}** （備註：{note}）")
    else:
        st.info("目前尚無異動紀錄。")

# --- 標籤七：報表與統計 ---
with tab7:
    st.subheader(f"📊 冰箱狀態總覽 ({selected_fridge_name})")
    
    con = get_db()
    cur = con.cursor()
    
    cur.execute("SELECT COUNT(*), COALESCE(SUM(quantity),0) FROM foods WHERE fridge_id = ? AND quantity > 0", (current_fridge_id,))
    count, total = cur.fetchone()
    
    col_m1, col_m2 = st.columns(2)
    with col_m1:
        st.metric("總食材品項數", f"{count} 項")
    with col_m2:
        st.metric("總庫存數量", f"{total:g} 單位")
        
    st.divider()
    
    st.markdown("##### 🏷️ 依類別細分統計")
    st.caption("燈號備註：常溫,冷凍:90天內🟠橘燈、30天內🔴紅燈\n冷藏:3天內🟠橘燈、過期🔴紅燈")
    cur.execute("""
        SELECT category, SUM(quantity), COUNT(*) 
        FROM foods 
        WHERE fridge_id = ? AND quantity > 0 
        GROUP BY category 
        ORDER BY SUM(quantity) DESC
    """, (current_fridge_id,))
    cat_rows = cur.fetchall()
    
    if cat_rows:
        for cat, q_sum, c_cnt in cat_rows:
            cat_name = cat or '未分類'
            st.markdown(f"- **{cat_name}**：總共 **{q_sum:g}** 單位（共 {c_cnt} 項品項）")
            
            cur.execute("""
                SELECT name, quantity, unit, location, expiry_date 
                FROM foods 
                WHERE fridge_id = ? AND category = ? AND quantity > 0 
                ORDER BY expiry_date ASC
            """, (current_fridge_id, cat))
            sub_items = cur.fetchall()
            for s_item in sub_items:
                exp_date = date.fromisoformat(s_item['expiry_date'])
                d_left = (exp_date - local_today()).days
                loc = s_item['location']
                
                if loc in ["常溫", "冷凍"]:
                    if d_left <= 30:
                        s_emoji = "🔴"
                    elif d_left <= 90:
                        s_emoji = "🟠"
                    else:
                        s_emoji = "🟢"
                else:
                    if d_left < 0:
                        s_emoji = "🔴"
                    elif d_left <= 3:
                        s_emoji = "🟠"
                    else:
                        s_emoji = "🟢"
                
                st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;{s_emoji} `{s_item['name']}`：**{s_item['quantity']:g} {s_item['unit']}** ({loc}, 效期: {s_item['expiry_date']})")
    else:
        st.info("目前尚無類別統計資料。")
        
    st.divider()
    
    st.markdown("##### 📍 依存放位置細分統計")
    st.caption("燈號備註：常溫,冷凍:90天內🟠橘燈、30天內🔴紅燈\n冷藏:3天內🟠橘燈、過期🔴紅燈")
    cur.execute("""
        SELECT location, SUM(quantity), COUNT(*) 
        FROM foods 
        WHERE fridge_id = ? AND quantity > 0 
        GROUP BY location 
        ORDER BY SUM(quantity) DESC
    """, (current_fridge_id,))
    loc_rows = cur.fetchall()
    
    if loc_rows:
        for loc, q_sum, c_cnt in loc_rows:
            loc_name = loc or '未指定'
            st.markdown(f"- **{loc_name}**：總共 **{q_sum:g}** 單位（共 {c_cnt} 項品項）")
            
            cur.execute("""
                SELECT name, quantity, unit, category, expiry_date 
                FROM foods 
                WHERE fridge_id = ? AND location = ? AND quantity > 0 
                ORDER BY expiry_date ASC
            """, (current_fridge_id, loc))
            sub_loc_items = cur.fetchall()
            for sl_item in sub_loc_items:
                exp_date = date.fromisoformat(sl_item['expiry_date'])
                d_left = (exp_date - local_today()).days
                
                if loc_name in ["常溫", "冷凍"]:
                    if d_left <= 30:
                        s_emoji = "🔴"
                    elif d_left <= 90:
                        s_emoji = "🟠"
                    else:
                        s_emoji = "🟢"
                else:
                    if d_left < 0:
                        s_emoji = "🔴"
                    elif d_left <= 3:
                        s_emoji = "🟠"
                    else:
                        s_emoji = "🟢"
                
                st.markdown(f"&nbsp;&nbsp;&nbsp;&nbsp;{s_emoji} `{sl_item['name']}` ({sl_item['category']})：**{sl_item['quantity']:g} {sl_item['unit']}** (效期: {sl_item['expiry_date']})")
    else:
        st.info("目前尚無位置統計資料。")
        
    con.close()

# --- 標籤八：管理員專屬 - 系統管理（用戶與冰箱） ---
if st.session_state.role == "admin":
    with tab8:
        st.subheader("⚙️ 系統管理面板")
        
        admin_sub_tab1, admin_sub_tab2 = st.tabs(["🧊 冰箱管理", "👥 用戶權限管理"])
        
        with admin_sub_tab1:
            st.markdown("##### ➕ 新增冰箱")
            with st.form("add_fridge_form"):
                new_f_name = st.text_input("新冰箱名稱（例如：辦公室冰箱）")
                f_submitted = st.form_submit_button("建立冰箱", type="primary")
                if f_submitted:
                    if not new_f_name.strip():
                        st.warning("冰箱名稱不得為空！")
                    else:
                        con = get_db()
                        cur = con.cursor()
                        cur.execute("INSERT INTO fridges (name) VALUES (?)", (new_f_name.strip(),))
                        con.commit()
                        con.close()
                        st.success(f"✅ 成功建立冰箱：{new_f_name.strip()}！")
                        st.rerun()

            st.divider()
            st.markdown("##### 📋 現有冰箱列表與刪除")
            con = get_db()
            cur = con.cursor()
            cur.execute("SELECT id, name FROM fridges")
            all_fridges = cur.fetchall()
            con.close()
            
            if all_fridges:
                for f_row in all_fridges:
                    f_id = f_row["id"]
                    f_name = f_row["name"]
                    col_f1, col_f2 = st.columns([3, 1])
                    with col_f1:
                        st.write(f"**冰箱名稱：** {f_name} (ID: {f_id})")
                    with col_f2:
                        if len(all_fridges) > 1:
                            if st.button("🗑️ 刪除", key=f"del_fridge_{f_id}"):
                                con = get_db()
                                cur = con.cursor()
                                cur.execute("LOCK TABLE fridges IN SHARE ROW EXCLUSIVE MODE")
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
                                cur.execute("DELETE FROM fridges WHERE id = ?", (f_id,))
                                con.commit()
                                con.close()
                                st.success(f"已刪除冰箱：{f_name}")
                                st.rerun()
                        else:
                            st.write("保留最後一個")
            else:
                st.info("目前無任何冰箱。")

        with admin_sub_tab2:
            st.markdown("##### ➕ 新增系統用戶")
            with st.form("add_user_form"):
                new_u_name = st.text_input("新帳號名稱")
                new_u_pass = st.text_input("密碼", type="password")
                new_u_role = st.selectbox("指派權限", ["user", "admin"])
                u_submitted = st.form_submit_button("建立用戶", type="primary")
                
                if u_submitted:
                    if not new_u_name.strip() or not new_u_pass.strip():
                        st.warning("帳號與密碼不得為空！")
                    elif not 12 <= len(new_u_pass) <= 256:
                        st.warning("密碼須為 12 至 256 個字元")
                    else:
                        try:
                            con = get_db()
                            cur = con.cursor()
                            cur.execute("INSERT INTO users (username, password_hash, role) VALUES (?, ?, ?)",
                                        (new_u_name.strip(), hash_password(new_u_pass), new_u_role))
                            con.commit()
                            con.close()
                            st.success(f"✅ 成功建立用戶：{new_u_name.strip()}（權限：{new_u_role}）")
                            st.rerun()
                        except psycopg.errors.UniqueViolation:
                            con.rollback()
                            con.close()
                            st.error("此帳號名稱已存在，請使用其他名稱。")

            st.divider()
            st.markdown("##### 📋 現有用戶清單與刪除管理")
            con = get_db()
            cur = con.cursor()
            cur.execute("SELECT id, username, role FROM users")
            all_users = cur.fetchall()
            con.close()
            
            if all_users:
                for u_id, u_name, u_role in all_users:
                    col_u1, col_u2, col_u3 = st.columns([2, 2, 1])
                    with col_u1:
                        st.write(f"**帳號：** {u_name}")
                    with col_u2:
                        st.write(f"**權限：** {u_role}")
                    with col_u3:
                        if u_name != "admin" and u_name != st.session_state.username:
                            if st.button("🗑️ 刪除", key=f"del_user_{u_id}"):
                                con = get_db()
                                cur = con.cursor()
                                cur.execute("DELETE FROM users WHERE id = ?", (u_id,))
                                con.commit()
                                con.close()
                                st.success(f"已刪除用戶 {u_name}")
                                st.rerun()
                        else:
                            st.write("保護帳號")
            else:
                st.info("目前無其他用戶。")
