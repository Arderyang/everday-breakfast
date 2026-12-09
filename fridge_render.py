"""Streamlit entry point. Run the generated original-UI candidate."""
from pathlib import Path
import psycopg
import streamlit as st
from fridge_db import close_all

source = Path(__file__).with_name('breakfast_v1.py')
try:
    if not source.is_file():
        st.error('請先執行 build_v1.py 產生 breakfast_v1.py')
        st.stop()
    exec(compile(source.read_text(encoding='utf-8'), str(source), 'exec'),
         {'__name__': '__main__', '__file__': str(source)})
except (psycopg.Error, RuntimeError):
    st.error('資料庫或設定無法使用，本次未提交的交易已取消。請檢查管理端連線設定。')
finally:
    close_all()
