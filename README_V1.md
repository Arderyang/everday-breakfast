# DerYangSmartFridge V1.0.0 — 本機移轉候選版

本套件以 GitHub `Arderyang/everday-breakfast` 的固定 Commit `9ce40ead44a36851d0649ec41a4a74b5d0b07b1b` 與 `breakfast.py` Git blob `0a08543b32110633ede9f39493e9dd14db1bbf23` 為來源。26 個修改錨點已對照 GitHub 原始碼。`build_v1.py` 在您的 Windows 電腦取得固定 Git blob、核對 SHA、套用所有修改、檢查 SQL 參數及 Python 語法，再輸出完整 `breakfast_v1.py`。不會修改原 `breakfast.py`。本套件不含原始資料庫、不含任何 API Key 或帳號密碼。由於此執行環境無法 clone GitHub 並無實際 PostgreSQL/Streamlit 安裝，完整候選程式的產生及端到端驗收必須在您的電腦執行；離線測試通過不等同正式上線驗收。

## STEP 007：開啟 Windows CMD（不是 PowerShell），檢查環境

```cmd
"D:\Python\Python314\python.exe" --version
git --version
```

## STEP 008：隔離下載新分支

確認 D:\DerYangSmartFridge 尚不存在，若已存在，不要刪除或覆蓋，改用另一個空白目錄。以下每條指令成功後才執行下一條。

```cmd
git clone --branch migration/supabase-render https://github.com/Arderyang/everday-breakfast.git D:\DerYangSmartFridge
cd /d D:\DerYangSmartFridge
git branch --show-current
git rev-parse HEAD:breakfast.py
git status --short
```

預期 branch = migration/supabase-render；blob = 0a08543b32110633ede9f39493e9dd14db1bbf23。若不符合，停止，不要強制 reset。

## STEP 009：解壓縮、複製候選套件

將下載的 ZIP 解壓縮至 `%USERPROFILE%\Downloads\DerYangSmartFridge_V1.0.0`（內部應直接看到 build_v1.py、db_admin.py 等檔案）。

```cmd
cd /d D:\DerYangSmartFridge
xcopy "%USERPROFILE%\Downloads\DerYangSmartFridge_V1.0.0\*" "D:\DerYangSmartFridge\" /E /H /I /-Y
dir /a
"D:\Python\Python314\python.exe" build_v1.py
```

如 xcopy 提示檔案已存在，不覆蓋；先檢查原因。應顯示 PASS、候選程式行數及 SHA256。失敗請停止並提供錯誤（不含機密）。

## STEP 010：建立獨立虛擬環境、驗收

```cmd
"D:\Python\Python314\python.exe" -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements-v1.txt
.venv\Scripts\python.exe -m pip check
.venv\Scripts\python.exe -m py_compile breakfast_v1.py fridge_db.py fridge_render.py db_admin.py build_v1.py
.venv\Scripts\python.exe -m unittest discover -s tests -v
.venv\Scripts\python.exe -m pip freeze > local-requirements-freeze.txt
```

預期 11 tests OK。freeze 是本機環境紀錄，不能直接視為跨 Linux/Windows 的鎖檔。requirements-v1.txt 已固定三個直接依賴版本。若相依套件安裝失敗，保留錯誤，不要任意降級。可使用 `git diff -- breakfast.py` 驗證舊程式未改。

## STEP 011：唯讀檢查舊資料

```cmd
.venv\Scripts\python.exe db_admin.py audit smart_fridge.db
```

如已取得原網站實際使用的 `fridge.db` 靜態備份，另存於 GitHub 工作目錄以外，例如 `D:\FridgeBackup\fridge.db`，再執行：

```cmd
.venv\Scripts\python.exe db_admin.py audit "D:\FridgeBackup\fridge.db"
```

兩者不能混為一談。原程式實際使用 `fridge.db`，GitHub 檔案叫 `smart_fridge.db`。原網站上的資料可能只存在 Streamlit 容器。請先確定真正來源、將寫入暫停或使用 SQLite backup API 取得一致快照（WAL 尚有未 checkpoint 資料時不可只複製主檔）。audit 不會顯示明文密碼或食材內容。若有舊資料卻拿不到實際檔案，不要先匯入 GitHub 的同名/異名檔案或宣稱資料已完成移轉。只有確認原系統不需移轉資料時，才走空白初始化。舊帳號不匯入，所有家庭成員要重新建立帳號與密碼。

## STEP 012：初始化獨立 Supabase 專案

在 https://supabase.com/dashboard 選智慧冰箱專用 Project（請勿使用其他購物系統或正式資料庫）。Connect > Session pooler > URI，port 5432。將 URI 中 `[YOUR-PASSWORD]` 換成實際資料庫密碼；如果含特殊字元須 URL percent-encode。建議在私人的本機操作，不要把 URI 貼到 ChatGPT/GitHub。使用 owner 連線僅一次建立角色與 Schema。

```cmd
.venv\Scripts\python.exe db_admin.py init
```

依提示輸入 URI（不回顯）、核對 Project ref、輸入 CREATE、設定專用角色 `fridge_app_v1` 的新高強度密碼（與 owner/登入密碼均不同）。建立七表及授權後，程式只儲存專用角色 URI 在 `fridge_local_config.json`，不儲存 owner URI。此檔仍含機密，請保護 Windows 檔案權限，不外傳。確認：

```cmd
git check-ignore fridge_local_config.json
```

應顯示該檔名。若 init 在建立完成後的角色連線驗證失敗，DDL 可能已提交；不要盲目重跑或刪除 Schema，先檢查設定及 pooler 主機/角色。已存在 schema/role 時會停止。TLS `require` 確保加密但不是主機憑證驗證；建議從 Supabase 專案下載 CA 並設定 `PGSSLROOTCERT` 路徑，以使用 verify-full。不要把 CA 或其他 secrets 提交到 GitHub。

## STEP 013：只在確認來源正確且目標全空時匯入（可選）

```cmd
.venv\Scripts\python.exe db_admin.py import-sqlite "D:\FridgeBackup\fridge.db"
```

輸入 owner Session pooler URI、核對筆數、輸入 IMPORT。必須與本機初始化 Project 一致。六張資料表逐列核對、保留 ID、重設 identity；任一外鍵、必填欄位或日期問題即停止回滾。不會搬移 users 明文密碼，亦不會合併或覆蓋現有資料。**必須在 seed 前匯入。** 若確認沒有任何需移轉資料，跳過這一步。

## STEP 014：建立管理員、Gemini 設定與 DB 驗收

```cmd
.venv\Scripts\python.exe db_admin.py seed
.venv\Scripts\python.exe db_admin.py verify
.venv\Scripts\python.exe db_admin.py configure-ai
```

seed 建立 admin 及初始冰箱（若無冰箱）。選擇新的 12 字元以上密碼。verify 驗證專用角色、Schema 權限、資料表筆數、管理員存在，以及真實新增/扣庫/異動/回滾；測試資料列不保留，identity 可能跳號。Gemini 為原有 AI 服務；configure-ai 會檢查金鑰可列出的模型名稱，模型請以您在 Google AI Studio 可用的實際 ID 為準，不假定原程式寫死的 gemini-3.8-flash 必定可用。若暫無 Key，可先測試非 AI 功能。照片沿用原程式的即時辨識流程，沒有新建照片永久儲存功能。

## STEP 015：本機啟動及人工驗收

```cmd
.venv\Scripts\python.exe -m streamlit run fridge_render.py --server.address 127.0.0.1 --server.port 8501 --client.showErrorDetails none
```

開啟 http://127.0.0.1:8501 。勿啟動 breakfast.py（那是原有 SQLite 版）。

1. 管理員登入；錯密碼不得登入；舊預設密碼無法登入。
2. 主冰箱新增 3 個雞蛋，消耗 1 個，核對庫存 2 及異動紀錄。
3. 兩個瀏覽器同時消耗同一庫存：舊數量應拒絕重複扣減並刷新。
4. 修改效期與存放位置；刪除食材應清零而非刪除歷史。
5. 拍照辨識、確認後入庫。AI Key 不得出現在畫面或 log。
6. 手動食譜、JSON 確認匯入、缺料加入採買。
7. 三餐與早餐（日、週、月）規劃及 CSV 下載。
8. 採買項目勾選、轉入庫存；核對未重複入庫、採買清單刪除相應項目。
9. 報表與取出紀錄核對；建立第二冰箱、切換；有歷史資料的冰箱不可刪除。
10. 新建一般使用者，不可進系統管理；變更密碼/刪除帳號，既有登入下次 rerun 應失效。
11. Ctrl+C 停止並重新啟動，確認資料仍在 Supabase。確認試用的資料屬於隔離測試資料。
12. 手機 Safari/Chrome 拍照及頁面測試須在 HTTPS 的 Render 測試站完成。

## STEP 016：驗收通過後才提交到新分支

```cmd
git branch --show-current
git status --short
git diff -- breakfast.py
git check-ignore fridge_local_config.json
git add .gitignore build_v1.py breakfast_v1.py fridge_db.py fridge_render.py db_admin.py database/schema_v1.sql requirements-v1.txt render.yaml README_V1.md tests/test_offline.py
git diff --cached --stat
git diff --cached --name-only
```

檢查暫存區只能有以上程式檔，不包含資料庫、JSON 設定、密碼、API Key、測試輸出、venv。不要用 git add . 或 git push origin main。原先已被追蹤的 smart_fridge.db 不會因 gitignore 而退出版本管理，公開歷史也不會消失；若含私人資料，先規劃移除公開資料及必要時改私有/清除歷史、重設憑證，不要任意重寫 main 歷史。上述檢查無誤後：

```cmd
git commit -m "DerYangSmartFridge V1.0.0 PostgreSQL migration candidate"
git push origin migration/supabase-render
```

## STEP 017：Render 獨立測試部署

在 https://dashboard.render.com 新建 Web Service，選同一 GitHub repo、branch migration/supabase-render，測試方案 Free、Singapore（可用時）。不修改原服務；選單填入下列值，或使用 render.yaml 建立 Blueprint（先確認新服務不與既有服務撞名）。

Build Command: `pip install -r requirements-v1.txt && python -m py_compile breakfast_v1.py fridge_db.py fridge_render.py`

Start Command: `streamlit run fridge_render.py --server.address 0.0.0.0 --server.port $PORT --client.showErrorDetails none`

Health Check: `/_stcore/health`

Environment: `PYTHON_VERSION` = `3.14.3`（或本機測過的完整 3.14.x）、`DATABASE_URL` = 本機 config 的**專用角色** URI（不是 postgres owner）、`GEMINI_API_KEY`、`GEMINI_MODEL`。CA 可用 Render Secret File 並配置 `PGSSLROOTCERT`。不要把本機 config 檔上傳 repo。Free 閒置後可能休眠且本機檔案不持久；這版庫存存 Supabase。試用成功後再安排正式資料切換，不能讓舊 SQLite 與新 Supabase 同時正式寫入造成資料分岔。

## 目前驗證狀態

- GitHub 原始碼錨點：26/26 PASS。
- 本套件 Python 模組語法及 11 個離線單元測試：PASS（Linux 執行環境，非您的 Windows 3.14）。
- 完整 breakfast_v1.py 生成、Windows 依賴、Supabase DDL/角色權限、真實 Gemini 拍照、Render、手機驗收：待本機及測試環境執行。
- 未修改 GitHub、Supabase、Render 或原網站。現階段屬候選版；安全性與完整功能尚未實際上線驗證。僅針對單一家庭共用庫存設計，尚未支援獨立多家庭租戶隔離、Supabase Auth 或照片永久保存。
