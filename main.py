"""
城治学生会物资管理系统 - 后端主程序（升级版）
功能：用户登录、物资管理、数据大屏、扫码领用、扫码归还、图片上传、物资查询
"""

import os
import io
import base64
import time
import json
import sqlite3
import uuid
import random
import re
import string
import smtplib
import threading
import shutil
import tempfile
import zipfile
from contextlib import contextmanager
from urllib.parse import quote, unquote, urlsplit
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart
from datetime import datetime, timedelta
from typing import Optional, List

try:
    from pypinyin import lazy_pinyin
except Exception:  # 未安装时降级：账号回退为姓名本身
    lazy_pinyin = None

try:
    import qrcode as _qrcode
    from PIL import Image as _PILImage
    from PIL import ImageDraw as _PILDraw
    from PIL import ImageFont as _PILFont
    _HAS_QRCODE = True
except Exception:  # 未安装时降级：二维码接口返回明确提示
    _qrcode = None
    _PILImage = None
    _PILDraw = None
    _PILFont = None
    _HAS_QRCODE = False


# ---------- 打印版二维码：中文字体探测 ----------
# 物资名是中文，生成 A4 拼版必须有中文字体。
# 部署到 Linux 时执行 apt install fonts-wqy-zenhei 即可命中下面第 4~6 项。
_CJK_FONT_CANDIDATES = [
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyhbd.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/simsun.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc",
    "/usr/share/fonts/truetype/wqy/wqy-microhei.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
]
_CJK_FONT_PATH = None
_FONT_CACHE = {}


def _cjk_font_path():
    global _CJK_FONT_PATH
    if _CJK_FONT_PATH is None:
        for p in _CJK_FONT_CANDIDATES:
            if os.path.exists(p):
                _CJK_FONT_PATH = p
                break
    return _CJK_FONT_PATH


def _font(size):
    """取指定字号的中文字体，失败返回 None"""
    if not _HAS_QRCODE:
        return None
    path = _cjk_font_path()
    if not path:
        return None
    key = (path, size)
    if key not in _FONT_CACHE:
        try:
            _FONT_CACHE[key] = _PILFont.truetype(path, size)
        except Exception:
            return None
    return _FONT_CACHE[key]


def _fit_text(draw, text, font, max_w):
    """按可用宽度截断文字，超出补省略号"""
    text = (text or "").strip()
    if not text or not font:
        return ""
    if draw.textlength(text, font=font) <= max_w:
        return text
    s = text
    while s and draw.textlength(s + "…", font=font) > max_w:
        s = s[:-1]
    return (s + "…") if s else ""

# ==================== 账号生成规则 ====================
def name_to_username(name: str) -> str:
    """中文姓名 -> 全拼小写账号；无拼音库时回退为去空格原名"""
    raw = (name or "").strip()
    if not raw:
        return ""
    if lazy_pinyin is None:
        return "".join(raw.split())
    py = "".join(lazy_pinyin(raw))
    py = "".join(ch for ch in py if ch.isalnum()).lower()
    return py or "".join(raw.split())


_TEACHER_SURNAME_OVERRIDES = {
    '单': 'shan', '解': 'xie', '查': 'zha', '曾': 'zeng', '区': 'ou', '朴': 'piao',
    '仇': 'qiu', '缪': 'miao', '乐': 'yue', '覃': 'qin', '翟': 'zhai', '盖': 'ge',
    '乜': 'nie', '冼': 'xian', '宁': 'ning', '都': 'du', '繁': 'po', '繆': 'miao',
    '令狐': 'linghu', '尉迟': 'yuchi', '长孙': 'zhangsun', '万俟': 'moqi', '欧阳': 'ouyang',
}


def teacher_name_to_pinyin(name: str) -> str:
    """教师姓名 -> 全拼小写，常见多音姓氏按姓氏读音处理（如 单田->shantian、曾敏->zengmin）。"""
    raw = ''.join(str(name or '').split())
    raw = re.sub(r'(副教授|教授|讲师|老师)+$', '', raw)
    if not raw:
        return ''
    if lazy_pinyin is None:
        return name_to_username(raw)
    for sur_len in (2, 1):
        sur = raw[:sur_len]
        if len(raw) > sur_len and sur in _TEACHER_SURNAME_OVERRIDES:
            py = _TEACHER_SURNAME_OVERRIDES[sur] + ''.join(lazy_pinyin(raw[sur_len:]))
            py = ''.join(ch for ch in py if ch.isalnum()).lower()
            return py
    return name_to_username(raw)


def unique_username(cur, base: str) -> str:
    """重名账号自动追加 2、3、4…"""
    if not base:
        return base
    name = base
    n = 1
    while True:
        cur.execute("SELECT id FROM users WHERE username = ?", (name,))
        if not cur.fetchone():
            return name
        n += 1
        name = "%s%d" % (base, n)


# ==================== 版本信息 ====================
VERSION = "3.53.0"
TEACHER_DEPARTMENT = "教师"
TEACHER_LEGACY_DEPARTMENT = "老师"
TEACHER_COLLEGE = "重庆超大城市数字化治理学院"
TEACHER_COLLEGE_SHORT = "城治学院"


def normalize_department(dep):
    dep = (dep or "").strip()
    return TEACHER_DEPARTMENT if dep == TEACHER_LEGACY_DEPARTMENT else dep


def is_teacher_department(dep):
    return normalize_department(dep) == TEACHER_DEPARTMENT


def is_teacher_account(user):
    try:
        dep = user["department"]
    except Exception:
        dep = (user or {}).get("department") if isinstance(user, dict) else ""
    return is_teacher_department(dep)


def can_submit_emp(user):
    """就业材料上报权限：教师可上报；总管周新越账号（zhouxinyue）也可代传。"""
    if is_teacher_account(user):
        return True
    try:
        uname = user["username"]
    except Exception:
        uname = (user or {}).get("username") if isinstance(user, dict) else ""
    return str(uname or '').strip() == DATA_OWNER_USERNAME


def _require_emp_manage(user):
    """就业上报与管理台账权限：教师账号或周新越本人（zhouxinyue）；其他账号一律只读查看。"""
    if not can_submit_emp(user):
        raise HTTPException(status_code=403, detail='就业材料仅限教师或周新越本人账号（zhouxinyue）上报和管理台账，其他账号只能查看')
VERSION_DATE = "2026-12-28"

# 加载 .env 文件（纯 Python 实现，不依赖 python-dotenv）
def load_env():
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = value

load_env()

from fastapi import FastAPI, Depends, HTTPException, status, Header, UploadFile, File, Form, Query, Body, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse, Response
from starlette.background import BackgroundTask
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from jose import JWTError, jwt
import bcrypt
import openpyxl
from io import BytesIO

try:
    from PIL import Image, ImageOps
    PILLOW_AVAILABLE = True
except Exception:
    Image = None
    ImageOps = None
    PILLOW_AVAILABLE = False

# ==================== 配置 ====================
DATABASE_FILE = os.environ.get("DATABASE_FILE", "data/material.db")
DATABASE_DIR_ABS = os.path.dirname(os.path.abspath(DATABASE_FILE))
PROJECT_ROOT = os.path.dirname(os.path.abspath(__file__))
UPLOAD_DIR = (os.path.abspath(os.environ["UPLOAD_DIR"]) if os.environ.get("UPLOAD_DIR")
              else os.path.join(DATABASE_DIR_ABS, "uploads"))
LEGACY_UPLOAD_DIR = os.path.join(PROJECT_ROOT, "static", "uploads")
ROOT_UPLOAD_DIR = os.path.join(PROJECT_ROOT, "uploads")
FILE_TRASH_DIR = os.path.join(DATABASE_DIR_ABS, "file_trash")
BACKUP_DIR = os.path.join(DATABASE_DIR_ABS, "backups")
MAX_UPLOAD_SIZE = 500 * 1024 * 1024  # 活动/技能文档上传上限：500MB

# 图片压缩参数：原图长边 1600、JPEG 质量 82；列表用 360 长边缩略图
IMAGE_MAX_EDGE = int(os.environ.get("IMAGE_MAX_EDGE", "1600"))
IMAGE_THUMB_EDGE = int(os.environ.get("IMAGE_THUMB_EDGE", "360"))
IMAGE_JPEG_QUALITY = int(os.environ.get("IMAGE_JPEG_QUALITY", "82"))
IMAGE_UPLOAD_LIMIT = 30 * 1024 * 1024  # 单张图片上传上限：30MB


def _load_image(raw: bytes):
    """把上传的字节读成 PIL 图片（自动纠正手机照片方向），失败返回 None"""
    if not PILLOW_AVAILABLE:
        return None
    try:
        img = Image.open(BytesIO(raw))
        img.load()
        return ImageOps.exif_transpose(img)
    except Exception:
        return None


def _encode_main_image(img, fmt: str) -> bytes:
    buf = BytesIO()
    if fmt == "PNG":
        img.save(buf, format="PNG", optimize=True)
    else:
        img.save(buf, format="JPEG", quality=IMAGE_JPEG_QUALITY, optimize=True, progressive=True)
    return buf.getvalue()


def _make_thumb_bytes(img) -> bytes:
    """生成缩略图：长边 360，透明图铺白底，统一输出 JPEG"""
    thumb = img.copy()
    thumb.thumbnail((IMAGE_THUMB_EDGE, IMAGE_THUMB_EDGE), Image.LANCZOS)
    if thumb.mode in ("RGBA", "LA", "P"):
        thumb = thumb.convert("RGBA")
        bg = Image.new("RGB", thumb.size, (255, 255, 255))
        bg.paste(thumb, mask=thumb.split()[-1])
        thumb = bg
    elif thumb.mode != "RGB":
        thumb = thumb.convert("RGB")
    buf = BytesIO()
    thumb.save(buf, format="JPEG", quality=78, optimize=True, progressive=True)
    return buf.getvalue()


def _save_uploaded_image(raw: bytes, orig_ext: str) -> dict:
    """
    保存上传图片：自动压缩（长边 1600 / JPEG 82）并生成缩略图。
    非图片或压缩失败时按原文件保存，保证上传功能不中断。
    """
    stem = uuid.uuid4().hex
    original_size = len(raw)
    img = _load_image(raw)
    out_ext = (orig_ext or ".jpg").lower()
    compressed = False
    if img is not None:
        has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        fmt = "PNG" if has_alpha else "JPEG"
        if max(img.size) > IMAGE_MAX_EDGE:
            img.thumbnail((IMAGE_MAX_EDGE, IMAGE_MAX_EDGE), Image.LANCZOS)
        if fmt == "JPEG" and img.mode != "RGB":
            img = img.convert("RGB")
        data = _encode_main_image(img, fmt)
        if len(data) <= original_size:
            out_ext = ".png" if fmt == "PNG" else ".jpg"
            compressed = True
        else:
            # 已经很小或已优化过的图，保留原文件
            data = raw
        try:
            thumb = _make_thumb_bytes(img)
            thumb_dir = os.path.join(UPLOAD_DIR, "thumbs")
            os.makedirs(thumb_dir, exist_ok=True)
            with open(os.path.join(thumb_dir, stem + "_thumb.jpg"), "wb") as f:
                f.write(thumb)
        except Exception:
            pass
    else:
        data = raw
    filename = stem + out_ext
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with open(os.path.join(UPLOAD_DIR, filename), "wb") as f:
        f.write(data)
    return {
        "url": f"/uploads/{filename}",
        "thumb_url": f"/thumb/{filename}",
        "filename": filename,
        "size": len(data),
        "original_size": original_size,
        "compressed": compressed,
    }
SECRET_KEY = os.environ.get("SECRET_KEY", "material-system-secret-key-change-me-in-production")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_HOURS = 24 * 7

# CORS 允许的来源，多个用逗号分隔，默认全部允许（开发用）
CORS_ORIGINS = os.environ.get("CORS_ORIGINS", "*")

# ====== 邮箱SMTP配置（忘记密码功能需要配置）======
# 配置说明：通过环境变量设置，不要把密码写在代码里
# 1. QQ邮箱：SMTP_SERVER="smtp.qq.com", SMTP_PORT=465, SMTP_USER="你的QQ邮箱@qq.com", SMTP_PASSWORD="QQ邮箱授权码"
#    授权码获取：QQ邮箱→设置→账户→POP3/SMTP服务→开启→生成授权码
# 2. 163邮箱：SMTP_SERVER="smtp.163.com", SMTP_PORT=465, SMTP_USER="你的邮箱@163.com", SMTP_PASSWORD="授权码"
# 3. 不配置则忘记密码功能不可用，不影响其他功能
SMTP_SERVER = os.environ.get("SMTP_SERVER", "smtp.qq.com")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "465"))
SMTP_USER = os.environ.get("SMTP_USER", "3541269828@qq.com")
SMTP_PASSWORD = os.environ.get("SMTP_PASSWORD", "ydsutyzuijgyciga")
SMTP_ENABLED = bool(SMTP_SERVER and SMTP_USER and SMTP_PASSWORD)

# 验证码存储（内存）：{email: {"code": "123456", "expire": datetime}}
reset_codes = {}
register_codes = {}

# 确保上传目录存在
os.makedirs(UPLOAD_DIR, exist_ok=True)

# ==================== 初始化 ====================
app = FastAPI(title="城治学生会物资管理系统")

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS.split(",") if CORS_ORIGINS != "*" else ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 密码加密
def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))
    except Exception:
        return False

# ==================== 数据库初始化 ====================
def init_db():
    # 确保数据库目录存在
    db_dir = os.path.dirname(DATABASE_FILE)
    if db_dir:
        os.makedirs(db_dir, exist_ok=True)
    conn = sqlite3.connect(DATABASE_FILE)
    conn.row_factory = sqlite3.Row
    # WAL 模式：提升并发读写能力（持久化到数据库文件）
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except Exception:
        pass
    c = conn.cursor()

    # 用户表
    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            password_hash TEXT NOT NULL,
            real_name TEXT NOT NULL,
            phone TEXT DEFAULT '',
            email TEXT DEFAULT '',
            department TEXT DEFAULT '',
            cohort TEXT DEFAULT '',
            role TEXT DEFAULT 'user',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 登录会话表（单设备登录：同一账号同一时间只允许一个设备在线）
    c.execute("""
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            user_id TEXT NOT NULL,
            device TEXT DEFAULT 'pc',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id)")

    # 早自习：班级
    c.execute("""
        CREATE TABLE IF NOT EXISTS early_classes (
            id TEXT PRIMARY KEY,
            class_name TEXT NOT NULL,
            grade TEXT DEFAULT '',
            major TEXT DEFAULT '',
            counselor TEXT DEFAULT '',
            headcount INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # 老库补字段（已存在则忽略）
    try:
        c.execute("ALTER TABLE early_classes ADD COLUMN counselor TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    # 早自习：班级学生名册
    c.execute("""
        CREATE TABLE IF NOT EXISTS early_students (
            id TEXT PRIMARY KEY,
            class_id TEXT NOT NULL,
            name TEXT NOT NULL,
            student_no TEXT DEFAULT '',
            status TEXT DEFAULT 'active',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_early_students_class ON early_students(class_id)")
    # 早自习：每日上报（一班一天一条）
    c.execute("""
        CREATE TABLE IF NOT EXISTS early_reports (
            id TEXT PRIMARY KEY,
            class_id TEXT NOT NULL,
            report_date TEXT NOT NULL,
            should_count INTEGER DEFAULT 0,
            actual_count INTEGER DEFAULT 0,
            abnormal TEXT DEFAULT '[]',
            note TEXT DEFAULT '',
            submitter_id TEXT DEFAULT '',
            submitter_name TEXT DEFAULT '',
            is_late INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(class_id, report_date)
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_early_reports_date ON early_reports(report_date)")
    # 老库补字段：补报标记
    try:
        c.execute("ALTER TABLE early_reports ADD COLUMN is_makeup INTEGER DEFAULT 0")
    except sqlite3.OperationalError:
        pass

    # 物资表
    c.execute("""
        CREATE TABLE IF NOT EXISTS materials (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            qr_code TEXT UNIQUE NOT NULL,
            spec TEXT,
            unit TEXT DEFAULT '个',
            total_stock INTEGER DEFAULT 0,
            available_stock INTEGER DEFAULT 0,
            location TEXT,
            image TEXT DEFAULT '',
            operator TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            condition TEXT DEFAULT '正常'
        )
    """)

    # 兼容旧库：materials 表补充 condition 列
    try:
        c.execute("SELECT condition FROM materials LIMIT 1")
    except Exception:
        c.execute("ALTER TABLE materials ADD COLUMN condition TEXT DEFAULT '正常'")
    # 兼容旧库：materials 表补充 remark 备注列
    try:
        c.execute("SELECT remark FROM materials LIMIT 1")
    except Exception:
        c.execute("ALTER TABLE materials ADD COLUMN remark TEXT DEFAULT ''")

    # 公告表（id=1 为管理员公告，损坏提醒自动生成）
    c.execute("""
        CREATE TABLE IF NOT EXISTS announcements (
            id INTEGER PRIMARY KEY,
            content TEXT DEFAULT '',
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("INSERT OR IGNORE INTO announcements (id, content) VALUES (1, '欢迎使用城治学生会物资管理系统！')")

    # 物资位置表（同一物资可存放在多个位置，每个位置独立库存）
    c.execute("""
        CREATE TABLE IF NOT EXISTS material_locations (
            id TEXT PRIMARY KEY,
            material_id TEXT NOT NULL,
            location TEXT NOT NULL,
            stock INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(material_id, location)
        )
    """)

    # 迁移现有物资的位置数据到位置表
    c.execute("SELECT id, location, total_stock FROM materials WHERE location IS NOT NULL AND location != ''")
    existing_materials = c.fetchall()
    for m in existing_materials:
        # 检查是否已经迁移过
        c.execute("SELECT COUNT(*) FROM material_locations WHERE material_id=?", (m["id"],))
        if tuple(c.fetchone())[0] == 0:
            loc_id = str(uuid.uuid4())
            c.execute("INSERT INTO material_locations (id, material_id, location, stock) VALUES (?, ?, ?, ?)",
                      (loc_id, m["id"], m["location"], m["total_stock"]))

    # 物资室柜子（板块）表：先按物资室划分，室内再按柜子/类别细分
    c.execute("""
        CREATE TABLE IF NOT EXISTS cabinets (
            id TEXT PRIMARY KEY,
            room TEXT NOT NULL,
            label TEXT NOT NULL,
            category TEXT DEFAULT '',
            description TEXT DEFAULT '',
            sort_order INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(room, label)
        )
    """)
    # 兼容旧库：materials 补充 cabinet_id 列
    try:
        c.execute("SELECT cabinet_id FROM materials LIMIT 1")
    except Exception:
        c.execute("ALTER TABLE materials ADD COLUMN cabinet_id TEXT DEFAULT ''")

    conn.commit()

    # 领用归还表
    c.execute("""
        CREATE TABLE IF NOT EXISTS transactions (
            id TEXT PRIMARY KEY,
            material_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            type TEXT NOT NULL,
            quantity INTEGER NOT NULL,
            status TEXT DEFAULT 'active',
            activity_name TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            borrow_image TEXT DEFAULT '',
            return_time TEXT DEFAULT '',
            return_location TEXT DEFAULT '',
            return_image TEXT DEFAULT '',
            borrowed_at TEXT DEFAULT CURRENT_TIMESTAMP,
            returned_at TEXT,
            remark TEXT
        )
    """)

    # 活动记录表
    c.execute("""
        CREATE TABLE IF NOT EXISTS activities (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            start_time TEXT NOT NULL,
            location TEXT DEFAULT '',
            organizer TEXT DEFAULT '',
            description TEXT DEFAULT '',
            folder_link TEXT DEFAULT '',
            files TEXT DEFAULT '[]',
            status TEXT DEFAULT 'planned',
            creator_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 考勤记录表
    c.execute("""
        CREATE TABLE IF NOT EXISTS attendance (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            type TEXT DEFAULT 'meeting',
            activity_id TEXT,
            date TEXT NOT NULL,
            attendees TEXT DEFAULT '[]',
            absentees TEXT DEFAULT '[]',
            leave TEXT DEFAULT '[]',
            remark TEXT DEFAULT '',
            extra_fields TEXT DEFAULT '{}',
            creator_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 系统配置表（存储自定义字段等配置）
    c.execute("""
        CREATE TABLE IF NOT EXISTS config (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)

    # 技能文档表（管理员上传模板/技能文档，全员可下载）
    c.execute("""
        CREATE TABLE IF NOT EXISTS skill_files (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            original_name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            file_size INTEGER DEFAULT 0,
            file_type TEXT DEFAULT '',
            category TEXT DEFAULT '其他',
            description TEXT DEFAULT '',
            uploader TEXT DEFAULT '',
            uploader_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 小工具分享表（管理员维护好用的小链接，全员可点击使用）
    c.execute("""
        CREATE TABLE IF NOT EXISTS tool_links (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            url TEXT NOT NULL,
            remark TEXT DEFAULT '',
            creator_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # 活动规划表（部门未来活动的时间线展示）
    c.execute("""
        CREATE TABLE IF NOT EXISTS activity_plans (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            department TEXT DEFAULT '',
            plan_date TEXT NOT NULL,
            location TEXT DEFAULT '',
            description TEXT DEFAULT '',
            status TEXT DEFAULT 'planned',
            creator_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_activity_plans_date ON activity_plans(plan_date)")

    # 届别表（学生会届数分类，如第二届/第三届）
    c.execute('''
        CREATE TABLE IF NOT EXISTS cohorts (
            id TEXT PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            sort_order INTEGER DEFAULT 0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    # 迁移：skill_files 加 category 列（旧库）
    _cols = [r["name"] for r in c.execute("PRAGMA table_info(skill_files)").fetchall()]
    if "category" not in _cols:
        c.execute("ALTER TABLE skill_files ADD COLUMN category TEXT DEFAULT '其他'")

    _default_cohorts = ["第三届"]
    for _idx, _cn in enumerate(_default_cohorts):
        _ex = c.execute("SELECT id FROM cohorts WHERE name=?", (_cn,)).fetchone()
        if not _ex:
            c.execute("INSERT INTO cohorts (id, name, sort_order) VALUES (?,?,?)",
                      (str(uuid.uuid4()), _cn, _idx))

    # 索引
    c.execute("CREATE INDEX IF NOT EXISTS idx_materials_qr ON materials(qr_code)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_transactions_material ON transactions(material_id)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_transactions_user ON transactions(user_id)")

    # 升级旧数据库：增加新字段（如果不存在）
    def add_column_if_not_exists(table, column, definition):
        c.execute(f"PRAGMA table_info({table})")
        columns = [row[1] for row in c.fetchall()]
        if column not in columns:
            c.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    add_column_if_not_exists("materials", "image", "TEXT DEFAULT ''")
    add_column_if_not_exists("materials", "operator", "TEXT DEFAULT ''")
    add_column_if_not_exists("transactions", "activity_name", "TEXT DEFAULT ''")
    add_column_if_not_exists("transactions", "phone", "TEXT DEFAULT ''")
    add_column_if_not_exists("transactions", "borrow_image", "TEXT DEFAULT ''")
    add_column_if_not_exists("transactions", "return_time", "TEXT DEFAULT ''")
    add_column_if_not_exists("transactions", "return_location", "TEXT DEFAULT ''")
    add_column_if_not_exists("transactions", "return_image", "TEXT DEFAULT ''")
    add_column_if_not_exists("transactions", "borrow_location", "TEXT DEFAULT ''")
    # 是否需要归还（1=需要归还 0=不归还/已发放消耗）
    add_column_if_not_exists("transactions", "need_return", "INTEGER DEFAULT 1")
    # 超期提醒上次发送时间（避免重复提醒）
    add_column_if_not_exists("transactions", "reminded_at", "TEXT DEFAULT ''")
    add_column_if_not_exists("users", "phone", "TEXT DEFAULT ''")
    add_column_if_not_exists("users", "email", "TEXT DEFAULT ''")
    add_column_if_not_exists("users", "department", "TEXT DEFAULT ''")
    # 届别（如：第二届学生会 / 第三届学生会）
    add_column_if_not_exists("users", "cohort", "TEXT DEFAULT ''")
    add_column_if_not_exists("users", "college", "TEXT DEFAULT ''")
    # 用户审核状态：approved=正常, pending=待审核, rejected=已拒绝, disabled=已禁用
    add_column_if_not_exists("users", "status", "TEXT DEFAULT 'approved'")
    add_column_if_not_exists("sessions", "device", "TEXT DEFAULT 'pc'")
    # 学委账号绑定的班级（early_classes.id）
    add_column_if_not_exists("users", "class_id", "TEXT DEFAULT ''")
    # 开放注册资料：职位（学生/教师）、年级（两位数字）、专业全称、班号（0~9数字）
    add_column_if_not_exists("users", "position", "TEXT DEFAULT ''")
    add_column_if_not_exists("users", "grade", "TEXT DEFAULT ''")
    add_column_if_not_exists("users", "major", "TEXT DEFAULT ''")
    add_column_if_not_exists("users", "class_num", "TEXT DEFAULT ''")
    add_column_if_not_exists("activities", "extra_fields", "TEXT DEFAULT '{}'")
    add_column_if_not_exists("attendance", "extra_fields", "TEXT DEFAULT '{}'")
    add_column_if_not_exists("attendance", "leave", "TEXT DEFAULT '[]'")
    # 活动规划是否已同步到活动记录（0=未同步 1=已同步）
    add_column_if_not_exists("activity_plans", "synced", "INTEGER DEFAULT 0")
    # 活动规划类型：activity=活动, meeting=例会
    add_column_if_not_exists("activity_plans", "plan_type", "TEXT DEFAULT 'activity'")
    # 双向关联：规划同步生成的活动记录ID / 活动记录来源规划ID（用于联动删除）
    add_column_if_not_exists("activity_plans", "activity_id", "TEXT DEFAULT ''")
    add_column_if_not_exists("activities", "plan_id", "TEXT DEFAULT ''")

    # 初始化管理员
    c.execute("SELECT COUNT(*) FROM users WHERE username = 'admin'")
    if tuple(c.fetchone())[0] == 0:
        c.execute("""
            INSERT INTO users (id, username, password_hash, real_name, phone, role)
            VALUES (?, ?, ?, ?, ?, 'admin')
        """, (str(uuid.uuid4()), "admin", hash_password("admin123"), "系统管理员", ""))

    # 初始化测试用户（中文用户名，密码123456）
    test_users = [
        ("张三", "13800138001"),
        ("李四", "13800138002"),
        ("王五", "13800138003"),
    ]
    for name, phone in test_users:
        c.execute("SELECT COUNT(*) FROM users WHERE username = ?", (name,))
        if tuple(c.fetchone())[0] == 0:
            c.execute("""
                INSERT INTO users (id, username, password_hash, real_name, phone, role)
                VALUES (?, ?, ?, ?, ?, 'user')
            """, (str(uuid.uuid4()), name, hash_password("123456"), name, phone))

    # 初始化测试物资
    c.execute("SELECT COUNT(*) FROM materials")
    if tuple(c.fetchone())[0] == 0:
        samples = [
            (str(uuid.uuid4()), "笔记本电脑", "MAT-0001", "ThinkPad X1", "台", 5, 5, "办公室A柜", ""),
            (str(uuid.uuid4()), "投影仪", "MAT-0002", "爱普生 CB-X06", "台", 2, 2, "会议室B柜", ""),
            (str(uuid.uuid4()), "万用表", "MAT-0003", "数字式", "个", 10, 10, "工具柜C层", ""),
            (str(uuid.uuid4()), "马克笔", "MAT-0004", "黑色", "支", 50, 50, "文具柜", ""),
            (str(uuid.uuid4()), "订书机", "MAT-0005", "标准型", "个", 8, 8, "文具柜", ""),
        ]
        c.executemany("""
            INSERT INTO materials (id, name, qr_code, spec, unit, total_stock, available_stock, location, image)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, samples)

    # ==================== 青春歌舞秀投票 ====================
    c.execute("""
        CREATE TABLE IF NOT EXISTS vote_programs (
            id INTEGER PRIMARY KEY,
            round INTEGER NOT NULL,
            seq INTEGER NOT NULL,
            title TEXT NOT NULL,
            ptype TEXT DEFAULT '',
            performers TEXT DEFAULT '',
            classes TEXT DEFAULT ''
        )
    """)
    c.execute("""
        CREATE TABLE IF NOT EXISTS vote_records (
            id TEXT PRIMARY KEY,
            round INTEGER NOT NULL,
            device_id TEXT NOT NULL,
            voter_name TEXT DEFAULT '',
            ip TEXT DEFAULT '',
            ua TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(round, device_id)
        )
    """)
    # 兼容旧库：补 voter_name 列
    try:
        c.execute("SELECT voter_name FROM vote_records LIMIT 1")
    except sqlite3.OperationalError:
        c.execute("ALTER TABLE vote_records ADD COLUMN voter_name TEXT DEFAULT ''")
    c.execute("""
        CREATE TABLE IF NOT EXISTS vote_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            record_id TEXT NOT NULL,
            round INTEGER NOT NULL,
            program_id INTEGER NOT NULL,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_vote_items_round ON vote_items(round, program_id)")
    # 同一个姓名在每一轮只能有一条记录（多台手机填同一个名字也拦）
    try:
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_vote_round_name "
                  "ON vote_records(round, voter_name) WHERE voter_name <> ''")
    except sqlite3.IntegrityError:
        print("[vote] 已存在同轮同名记录，跳过唯一索引（接口层仍会拦）")
    c.execute("""
        CREATE TABLE IF NOT EXISTS vote_roster (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            cls TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)
    # 节目单（以官方《风采展示顺序》为准，2026-12 核对：姓名/节目名/类别均已校正）
    programs = [
        (1, 1, 1, "晴天", "演唱", "姜涵焜、胡婕、张航维、谢林欢", "25级大数据管理与应用1班、26级区块链工程2班、25级物联网工程4班"),
        (2, 1, 2, "50Feet", "舞蹈", "麻思吉、茅晨敏", "25级区块链工程2班、24级物联网工程（专本贯通）2班"),
        (3, 1, 3, "探窗", "演唱", "陈暇、胡娟", "26级物联网工程5班、26级区块链工程2班"),
        (4, 1, 4, "心之火", "演唱", "郑加恩", "26级物联网工程3班"),
        (5, 1, 5, "不该", "演唱", "文冬梅、袁梦瑶", "26级城市管理1班"),
        (6, 1, 6, "繁花", "舞蹈", "赵曼琪、华诗琦", "26级物联网工程3班、26级大数据管理与应用2班"),
        (7, 2, 7, "听海", "演唱", "杨镇语", "25级物联网工程1班"),
        (8, 2, 8, "如果呢", "演唱", "孙璇", "24级大数据管理与应用1班"),
        (9, 2, 9, "最初的记忆", "演唱", "易敏、吴恩熙", "26级物联网工程5班、26级城市管理1班"),
        (10, 2, 10, "Strategy", "舞蹈", "符思格、黄依朵", "26级计算机科学与技术1班、25级计算机科学与技术4班"),
        (11, 2, 11, "轨迹", "演唱", "刘鑫", "24级物联网工程贯通3班"),
        (12, 2, 12, "至少还有你", "演唱", "姚慧联、高樱", "26级计算机科学与技术5班、26级计算机科学与技术1班"),
        (13, 3, 13, "Marry", "演唱", "冉博睿", "25级城市管理1班"),
        (14, 3, 14, "画中游", "舞蹈", "黄凯欣、张若水、宋沛然", "26级计算机科学与技术1班、25级计算机科学与技术4班"),
        (15, 3, 15, "租购", "演唱", "王艺旋", "26级大数据管理与应用2班"),
        (16, 3, 16, "富士山下", "演唱", "钱俊雨", "24级计算机科学与技术2班"),
        (17, 3, 17, "This Is For", "舞蹈", "麻思吉、向思雨、邹诗玟、蒋鑫茹、谭紫黟", "26级物联网工程1班、26级大数据管理与应用2班、24级物联网工程贯通2班"),
        (18, 3, 18, "Try", "演唱", "陈瑜庆", "26级物联网工程5班"),
    ]
    c.execute("SELECT COUNT(*) FROM vote_programs")
    if tuple(c.fetchone())[0] == 0:
        c.executemany("INSERT INTO vote_programs (id, round, seq, title, ptype, performers, classes) VALUES (?,?,?,?,?,?,?)", programs)

    # 存量库校正：按 (round, seq) 覆盖标题/类别/表演人员，保留原 id 与班级、不影响已投记录
    SEED_VER = "5"
    c.execute("SELECT value FROM config WHERE key = 'vote_program_seed_ver'")
    _v = c.fetchone()
    if (not _v) or str(tuple(_v)[0]) != SEED_VER:
        for _pid, _rd, _sq, _ti, _pt, _pf, _cl in programs:
            c.execute("UPDATE vote_programs SET title = ?, ptype = ?, performers = ?, classes = ? WHERE round = ? AND seq = ?",
                      (_ti, _pt, _pf, _cl, _rd, _sq))
            if c.rowcount == 0:
                c.execute("INSERT INTO vote_programs (round, seq, title, ptype, performers, classes) VALUES (?,?,?,?,?,?)",
                          (_rd, _sq, _ti, _pt, _pf, _cl))
        c.execute("INSERT INTO config (key, value) VALUES ('vote_program_seed_ver', ?) "
                  "ON CONFLICT(key) DO UPDATE SET value = excluded.value", (SEED_VER,))

    # 就业材料上报：图片原件确认存入 WPS 后清理服务器副本，本地保留文字台账与小缩略图
    c.execute("""
        CREATE TABLE IF NOT EXISTS emp_submissions (
            id TEXT PRIMARY KEY,
            user_id TEXT,
            uploader_name TEXT NOT NULL DEFAULT '',
            uploader_username TEXT NOT NULL DEFAULT '',
            department TEXT NOT NULL DEFAULT '',
            major TEXT NOT NULL,
            category TEXT NOT NULL,
            company_name TEXT NOT NULL DEFAULT '',
            item_count INTEGER NOT NULL DEFAULT 1,
            links TEXT NOT NULL DEFAULT '',
            remark TEXT NOT NULL DEFAULT '',
            review_status TEXT NOT NULL DEFAULT '已提交',
            review_note TEXT NOT NULL DEFAULT '',
            wps_record_id TEXT NOT NULL DEFAULT '',
            wps_sync_status TEXT NOT NULL DEFAULT 'pending',
            wps_sync_message TEXT NOT NULL DEFAULT '',
            sync_attempts INTEGER NOT NULL DEFAULT 0,
            next_retry_at REAL NOT NULL DEFAULT 0,
            last_sync_at TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE SET NULL
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_emp_sub_created ON emp_submissions(created_at DESC)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_emp_sub_major_cat ON emp_submissions(major, category)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_emp_sub_user_time ON emp_submissions(user_id, created_at DESC)")
    c.execute("CREATE INDEX IF NOT EXISTS idx_emp_sub_sync ON emp_submissions(wps_sync_status, next_retry_at)")
    c.execute("""
        CREATE TABLE IF NOT EXISTS emp_images (
            id TEXT PRIMARY KEY,
            submission_id TEXT NOT NULL,
            original_name TEXT NOT NULL DEFAULT '',
            local_url TEXT NOT NULL DEFAULT '',
            thumb_url TEXT NOT NULL DEFAULT '',
            size_bytes INTEGER NOT NULL DEFAULT 0,
            mime_type TEXT NOT NULL DEFAULT 'image/jpeg',
            sort_order INTEGER NOT NULL DEFAULT 0,
            in_wps INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY(submission_id) REFERENCES emp_submissions(id) ON DELETE CASCADE
        )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS idx_emp_img_sub ON emp_images(submission_id, sort_order)")

    # 确保 admin 绑定邮箱（用于忘记密码）
    if SMTP_ENABLED:
        c.execute("UPDATE users SET email = ? WHERE username = 'admin'", (SMTP_USER,))

    # 教师统一口径：旧“老师”更名“教师”；教师不设届别，学院归属城治学院
    c.execute("UPDATE users SET department=? WHERE department=?", (TEACHER_DEPARTMENT, TEACHER_LEGACY_DEPARTMENT))
    c.execute("UPDATE users SET cohort='', college=? WHERE department=?", (TEACHER_COLLEGE, TEACHER_DEPARTMENT))

    conn.commit()
    conn.close()
    print("  [数据库] 本地数据库初始化完成（升级版）")

init_db()

# ==================== 数据库连接 ====================
# 追踪活动数据库会话：平时不串行化并发；仅在“恢复换库”时短暂拦住新请求并等待旧请求释放。
_DB_TRACK_COND = threading.Condition()
_DB_ACTIVE_SESSIONS = 0
_DB_SESSIONS_BY_ID = {}
_DB_MAINTENANCE_MODE = False


@contextmanager
def _db_session_guard():
    global _DB_ACTIVE_SESSIONS
    with _DB_TRACK_COND:
        deadline = time.time() + 120
        while _DB_MAINTENANCE_MODE:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise HTTPException(status_code=503, detail="系统正在执行数据库恢复，请稍后重试")
            _DB_TRACK_COND.wait(min(remaining, 0.5))
        _DB_ACTIVE_SESSIONS += 1
    try:
        yield
    finally:
        with _DB_TRACK_COND:
            _DB_ACTIVE_SESSIONS -= 1
            if _DB_ACTIVE_SESSIONS == 0:
                _DB_TRACK_COND.notify_all()


@contextmanager
def _db_maintenance_guard(timeout=120):
    global _DB_MAINTENANCE_MODE
    with _DB_TRACK_COND:
        deadline = time.time() + timeout
        while _DB_MAINTENANCE_MODE or _DB_ACTIVE_SESSIONS > 0:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise HTTPException(status_code=503, detail="当前仍有进行中的数据库操作，请稍后重试恢复")
            _DB_TRACK_COND.wait(min(remaining, 0.5))
        _DB_MAINTENANCE_MODE = True
    try:
        yield
    finally:
        with _DB_TRACK_COND:
            _DB_MAINTENANCE_MODE = False
            _DB_TRACK_COND.notify_all()


def _release_request_db_connection(conn):
    """恢复接口在换库前先释放本请求及鉴权共用的连接，避免等待自己。"""
    if conn is None:
        return
    with _DB_TRACK_COND:
        tracked = _DB_SESSIONS_BY_ID.pop(id(conn), None)
        if tracked is not None:
            try:
                conn.close()
            finally:
                globals()["_DB_ACTIVE_SESSIONS"] -= 1
                if _DB_ACTIVE_SESSIONS == 0:
                    _DB_TRACK_COND.notify_all()


def get_db():
    # check_same_thread=False：FastAPI 用线程池执行同步接口，连接可能跨线程使用
    # timeout=30 / busy_timeout=30s：并发写时等待数据库锁；foreign_keys=ON：让新表外键真正生效
    global _DB_ACTIVE_SESSIONS
    with _DB_TRACK_COND:
        deadline = time.time() + 120
        while _DB_MAINTENANCE_MODE:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise HTTPException(status_code=503, detail="系统正在执行数据库恢复，请稍后重试")
            _DB_TRACK_COND.wait(min(remaining, 0.5))
        _DB_ACTIVE_SESSIONS += 1
    try:
        conn = sqlite3.connect(DATABASE_FILE, check_same_thread=False, timeout=30)
    except Exception:
        with _DB_TRACK_COND:
            _DB_ACTIVE_SESSIONS -= 1
        raise
    conn.row_factory = sqlite3.Row
    with _DB_TRACK_COND:
        _DB_SESSIONS_BY_ID[id(conn)] = True
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA busy_timeout=30000")
        yield conn
    finally:
        _release_request_db_connection(conn)

# ==================== 数据模型 ====================
class LoginRequest(BaseModel):
    username: str
    password: str
    device: str = "pc"  # pc=电脑端, mobile=手机端（同类型设备互踢，不同类型可共存）
    force: bool = False  # 强制登录：超出2台限制时踢掉最早登录的设备

class ChangePasswordRequest(BaseModel):
    username: str
    old_password: str
    new_password: str

class RegisterRequest(BaseModel):
    username: str = ""
    password: str = ""
    real_name: str = ""
    phone: str = ""
    email: str = ""
    department: str = "无"
    code: str = ""
    college: str = ""
    position: str = "学生"
    grade: str = ""
    major: str = ""
    class_num: str = ""

class UserCreateRequest(BaseModel):
    username: str = ""
    password: str = "123456"
    real_name: str = ""
    phone: str = ""
    email: str = ""
    department: str = ""
    cohort: str = ""
    college: str = ""
    role: str = "user"
    class_id: str = ""
    position: str = ""
    grade: str = ""
    major: str = ""
    class_num: str = ""

class UserUpdateRequest(BaseModel):
    username: Optional[str] = None
    real_name: Optional[str] = None
    phone: Optional[str] = None
    email: Optional[str] = None
    department: Optional[str] = None
    cohort: Optional[str] = None
    college: Optional[str] = None
    role: Optional[str] = None
    password: Optional[str] = None
    class_id: Optional[str] = None
    position: Optional[str] = None
    grade: Optional[str] = None
    major: Optional[str] = None
    class_num: Optional[str] = None

class MaterialCreate(BaseModel):
    name: str
    spec: Optional[str] = ""
    condition: Optional[str] = "正常"
    unit: str = "个"
    total_stock: int = 0
    location: Optional[str] = ""
    image: Optional[str] = ""
    qr_code: Optional[str] = ""
    cabinet_id: Optional[str] = ""
    remark: Optional[str] = ""
    locations: list = []  # 多位置：[{"location": "A柜", "stock": 10}, ...]

class MaterialUpdate(BaseModel):
    name: Optional[str] = None
    spec: Optional[str] = None
    condition: Optional[str] = None
    unit: Optional[str] = None
    total_stock: Optional[int] = None
    location: Optional[str] = None
    image: Optional[str] = None
    qr_code: Optional[str] = None
    cabinet_id: Optional[str] = None
    remark: Optional[str] = None

class BorrowRequest(BaseModel):
    material_id: str
    quantity: int = 1
    activity_name: str = ""
    phone: str = ""
    borrow_image: str = ""
    location: str = ""
    need_return: bool = True

class ReturnRequest(BaseModel):
    material_id: str
    quantity: int = 1
    return_time: str = ""
    return_location: str = ""
    return_image: str = ""
    consumed_quantity: int = 0

class BatchDeleteRequest(BaseModel):
    ids: list = []

# 公开接口请求模型（带登录信息，无需预先登录）
class PublicBorrowRequest(BaseModel):
    username: str
    password: str
    material_id: str
    quantity: int = 1
    activity_name: str = ""
    phone: str = ""
    borrow_image: str = ""
    location: str = ""
    need_return: bool = True

class PublicReturnRequest(BaseModel):
    username: str
    password: str
    material_id: str
    quantity: int = 1
    return_time: str = ""
    return_location: str = ""
    return_image: str = ""

# ==================== 认证 ====================
def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(hours=ACCESS_TOKEN_EXPIRE_HOURS)
    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)

def get_current_user(authorization: str = Header(None), token: str = Query(None), conn=Depends(get_db)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="登录已过期，请重新登录",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        # 优先从 Authorization header 获取，其次从 URL query 参数获取（用于下载/导出等浏览器直接打开的场景）
        if authorization and authorization.startswith("Bearer "):
            jwt_token = authorization[7:]
        elif token:
            jwt_token = token
        else:
            raise credentials_exception
        payload = jwt.decode(jwt_token, SECRET_KEY, algorithms=[ALGORITHM])
        user_id: str = payload.get("sub")
        if user_id is None:
            raise credentials_exception
    except JWTError:
        raise credentials_exception

    cur = conn.cursor()
    # 会话校验：token 必须存在于有效会话表中
    cur.execute("SELECT 1 FROM sessions WHERE token = ?", (jwt_token,))
    if cur.fetchone() is None:
        raise HTTPException(status_code=401, detail="登录已失效，请重新登录")
    cur.execute("SELECT id, username, real_name, phone, email, department, cohort, college, role, class_id, status FROM users WHERE id = ?", (user_id,))
    user = cur.fetchone()
    if user is None:
        raise credentials_exception
    # 账号状态校验（禁用/拒绝的账号禁止使用）
    if user["status"] == "disabled":
        raise HTTPException(status_code=403, detail="账号已被禁用，请联系管理员")
    if user["status"] == "rejected":
        raise HTTPException(status_code=403, detail="账号审核未通过，请联系管理员")
    if user["status"] == "pending":
        raise HTTPException(status_code=403, detail="账号待管理员审核，请等待审核通过")
    return dict(user)

# ==================== API 接口 ====================

# ==================== 版本信息 ====================
@app.get("/api/version")
def get_version():
    changelog = []
    try:
        changelog_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "CHANGELOG.md")
        with open(changelog_path, "r", encoding="utf-8") as f:
            content = f.read()
        # 简单解析，返回所有版本
        import re
        versions = re.findall(r'## \[([^\]]+)\]\s*([^\n]*)\n(.*?)(?=\n## \[|\Z)', content, re.DOTALL)
        for v, tail, body in versions:
            tail = (tail or '').strip()
            if tail.startswith('-'):
                tail = tail[1:].strip()
            date = tail[:33].strip()
            changelog.append({"version": v, "date": date, "content": body.strip()})
    except Exception:
        pass
    return {
        "version": VERSION,
        "date": VERSION_DATE,
        "changelog": changelog
    }

@app.post("/api/login")
def login(req: LoginRequest, conn=Depends(get_db)):
    cur = conn.cursor()
    uname_in = str(req.username or "").strip()
    cur.execute("SELECT * FROM users WHERE LOWER(username) = LOWER(?) LIMIT 1", (uname_in,))
    user = cur.fetchone()
    if not user and '@' in uname_in:
        cur.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?) AND COALESCE(email,'') != '' LIMIT 1", (uname_in,))
        user = cur.fetchone()
    elif not user and re.fullmatch(r"[0-9]{11}", uname_in):
        cur.execute("SELECT * FROM users WHERE phone = ? LIMIT 1", (uname_in,))
        user = cur.fetchone()
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="账号或密码错误")
    # 审核状态检查
    if user["status"] == "pending":
        raise HTTPException(status_code=400, detail="账号待管理员审核，请等待审核通过后登录")
    if user["status"] == "rejected":
        raise HTTPException(status_code=400, detail="账号审核未通过，请联系管理员")
    if user["status"] == "disabled":
        raise HTTPException(status_code=400, detail="账号已被禁用，请联系管理员")
    access_token = create_access_token(data={"sub": user["id"], "jti": str(uuid.uuid4())})
    # 多端登录：电脑端和手机端可同时在线（类QQ/微信），最多允许 2 台设备同时在线
    device = "mobile" if req.device == "mobile" else "pc"
    other_device = "mobile" if device == "pc" else "pc"
    # 检测另一端设备是否已在线（用于前端提示）
    cur.execute("SELECT 1 FROM sessions WHERE user_id = ? AND device = ?", (user["id"], other_device))
    other_device_online = cur.fetchone() is not None
    # 限制：电脑端和手机端都已在线时，第三台设备不允许登录（除非强制登录）
    if other_device_online:
        cur.execute("SELECT 1 FROM sessions WHERE user_id = ? AND device = ?", (user["id"], device))
        current_same_online = cur.fetchone() is not None
        if current_same_online:
            if not req.force:
                raise HTTPException(status_code=400, detail="该账号已在电脑端和手机端同时登录，最多允许两台设备同时在线，请先在其他设备退出登录，或选择强制登录")
            # 强制登录：踢掉该账号最早登录的会话（释放一个名额）
            cur.execute("SELECT token FROM sessions WHERE user_id = ? ORDER BY created_at ASC, rowid ASC LIMIT 1", (user["id"],))
            oldest = cur.fetchone()
            if oldest:
                cur.execute("DELETE FROM sessions WHERE token = ?", (oldest["token"],))
    # 同类型设备新登录踢掉旧的（每类设备最多 1 台）
    cur.execute("DELETE FROM sessions WHERE user_id = ? AND device = ?", (user["id"], device))
    cur.execute("INSERT INTO sessions (token, user_id, device) VALUES (?, ?, ?)", (access_token, user["id"], device))
    conn.commit()
    early_class_name = ""
    if (user["class_id"] or ""):
        cur.execute("SELECT class_name FROM early_classes WHERE id = ?", (user["class_id"],))
        _ec = cur.fetchone()
        if _ec:
            early_class_name = _ec["class_name"]
    return {
        "token": access_token,
        "user_id": user["id"],
        "username": user["username"],
        "real_name": user["real_name"],
        "class_id": user["class_id"] or "",
        "class_name": early_class_name,
        "phone": user["phone"],
        "email": user["email"],
        "department": normalize_department(user["department"]),
        "college": TEACHER_COLLEGE if is_teacher_account(user) else (user["college"] or ""),
        "role": user["role"],
        "status": user["status"],
        "device": device,
        "other_device_online": other_device_online,
        "other_device": other_device if other_device_online else None,
    }

# ---------- 退出登录（删除会话）----------
@app.post("/api/logout")
def logout(authorization: str = Header(None), token: str = Query(None), conn=Depends(get_db)):
    try:
        jwt_token = None
        if authorization and authorization.startswith("Bearer "):
            jwt_token = authorization[7:]
        elif token:
            jwt_token = token
        if jwt_token:
            cur = conn.cursor()
            cur.execute("DELETE FROM sessions WHERE token = ?", (jwt_token,))
            conn.commit()
    except Exception:
        pass
    return {"success": True, "message": "已退出登录"}

# 账号密码验证（公开接口用）：校验密码和审核状态
def authenticate_user(username: str, password: str, conn):
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE username = ?", (username,))
    user = cur.fetchone()
    if not user or not verify_password(password, user["password_hash"]):
        return None
    if user["status"] == "pending":
        raise HTTPException(status_code=403, detail="账号待管理员审核，请等待审核通过")
    if user["status"] == "rejected":
        raise HTTPException(status_code=403, detail="账号审核未通过，请联系管理员")
    if user["status"] == "disabled":
        raise HTTPException(status_code=403, detail="账号已被禁用，请联系管理员")
    return dict(user)

# ---------- 修改密码 ----------
@app.post("/api/change-password")
def change_password(req: ChangePasswordRequest, conn=Depends(get_db)):
    if len(req.new_password) < 4:
        raise HTTPException(status_code=400, detail="新密码至少4位")
    cur = conn.cursor()
    cur.execute("SELECT * FROM users WHERE username = ?", (req.username,))
    user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=400, detail="账号不存在")
    if not verify_password(req.old_password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="原密码错误")
    new_hash = hash_password(req.new_password)
    cur.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user["id"]))
    conn.commit()
    return {"success": True, "message": "密码修改成功，请用新密码登录"}

# ---------- 用户注册（面向全院开放，默认密码 123456）----------
_REG_RATE = {}

def normalize_college_name(col):
    clean = re.sub(r'\s+', '', str(col or ''))
    if not clean:
        return ''
    if '重庆超大城市数字化治理学院' in clean or clean == TEACHER_COLLEGE_SHORT:
        return TEACHER_COLLEGE_SHORT
    return clean


def normalize_position_value(pos):
    p = (pos or '').strip()
    if p in ('教师', '老师', '教职工'):
        return '教师'
    if p in ('', '学生'):
        return '学生'
    raise HTTPException(status_code=400, detail="职位只能选择“学生”或“教师”")


def validate_class_fields(position, grade, major, class_num):
    g = re.sub(r'\s+', '', str(grade or ''))
    mj = str(major or '').strip()
    cn = re.sub(r'\s+', '', str(class_num or ''))
    if position == '学生':
        if not re.fullmatch(r'[0-9]{2}', g):
            raise HTTPException(status_code=400, detail="年级须为两位阿拉伯数字（0~9），例如 24 表示24级")
        if not mj or len(mj) > 60:
            raise HTTPException(status_code=400, detail="请填写专业全称（如：大数据管理与应用）")
        if not re.fullmatch(r'[0-9]{1,2}', cn):
            raise HTTPException(status_code=400, detail="班号须由数字 0~9 组成（如 1、2、12），不能填汉字或字母")
        cn = str(int(cn))
    else:
        if g and not re.fullmatch(r'[0-9]{2}', g):
            raise HTTPException(status_code=400, detail="年级须为两位阿拉伯数字（如 24），教师可不填")
        if cn and not re.fullmatch(r'[0-9]{1,2}', cn):
            raise HTTPException(status_code=400, detail="班号须为数字 0~9，教师可不填")
        cn = str(int(cn)) if cn else ''
    return g, mj, cn


def user_class_text(grade, major, class_num, fallback=''):
    parts = []
    if grade:
        parts.append(str(grade) + '级')
    if major:
        parts.append(str(major))
    if class_num:
        parts.append(str(class_num) + '班')
    return ' · '.join(parts) if parts else (fallback or '')


@app.post("/api/register")
def register(req: RegisterRequest, request: Request, conn=Depends(get_db)):
    import time as _time
    # 简单防刷：同一 IP 10 分钟内最多提交 40 次（含校验失败），保护公开接口
    ip = (request.client.host if request and request.client else '') or 'unknown'
    now_ts = _time.time()
    hits = [t for t in _REG_RATE.get(ip, []) if now_ts - t < 600]
    if len(hits) >= 40:
        raise HTTPException(status_code=429, detail="提交过于频繁，请稍后再试")
    hits.append(now_ts)
    _REG_RATE[ip] = hits

    real_name = (req.real_name or '').strip()
    if not real_name or len(real_name) > 30:
        raise HTTPException(status_code=400, detail="请填写真实姓名（不超过30个字）")
    position = normalize_position_value(req.position)
    college = normalize_college_name(req.college)
    if not college:
        raise HTTPException(status_code=400, detail="请填写学院全称（本院填重庆超大城市数字化治理学院）")
    phone = re.sub(r'\s+', '', req.phone or '')
    if not re.fullmatch(r'1[0-9]{10}', phone):
        raise HTTPException(status_code=400, detail="请填写正确的11位手机号")
    email = (req.email or '').strip().lower()
    if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise HTTPException(status_code=400, detail="请填写正确的邮箱地址")
    department = (req.department or '').strip() or '无'
    if len(department) > 30:
        raise HTTPException(status_code=400, detail="部门名称不能超过30个字")
    grade, major, class_num = validate_class_fields(position, req.grade, req.major, req.class_num)

    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE phone = ? LIMIT 1", (phone,))
    if cur.fetchone():
        raise HTTPException(status_code=400, detail="该手机号已被注册，可直接用手机号登录或找回密码")
    cur.execute("SELECT id FROM users WHERE LOWER(email) = LOWER(?) LIMIT 1", (email,))
    if cur.fetchone():
        raise HTTPException(status_code=400, detail="该邮箱已被注册")

    typed_username = (req.username or '').strip()
    if typed_username:
        if len(typed_username) < 2 or len(typed_username) > 30:
            raise HTTPException(status_code=400, detail="登录账号长度须为 2~30 个字符")
        cur.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", (typed_username,))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail="该登录账号已被使用")
        username = typed_username
    else:
        base = name_to_username(real_name) or ('user' + uuid.uuid4().hex[:6])
        username = unique_username(cur, base)

    # 开放注册密码统一默认 123456，普通用户角色，立即可登录；身份教师不等于拥有教师部门权限
    password = '123456'
    user_id = str(uuid.uuid4())
    cur.execute("""
        INSERT INTO users (id, username, password_hash, real_name, phone, email, department, cohort, college,
                           role, class_id, status, position, grade, major, class_num)
        VALUES (?, ?, ?, ?, ?, ?, ?, '', ?, 'user', '', 'approved', ?, ?, ?, ?)
    """, (user_id, username, hash_password(password), real_name, phone, email, department, college,
          position, grade, major, class_num))
    # 默认按年级同步一条可选届别不做强制，避免干扰原有“第三届”届别口径
    conn.commit()
    return {
        "success": True,
        "message": "注册成功！登录账号已生成，默认密码 123456，可直接登录。",
        "username": username,
        "password": password,
        "real_name": real_name,
        "position": position,
        "college": college,
        "department": department,
        "grade": grade,
        "major": major,
        "class_num": class_num,
        "class_text": user_class_text(grade, major, class_num),
    }

# ---------- 用户管理（管理员）----------
@app.get("/api/users")
def list_users(conn=Depends(get_db), user=Depends(get_current_user)):
    """通讯录：所有登录成员都可查看；增删改仍限管理员"""
    cur = conn.cursor()
    cur.execute("""
        SELECT u.id, u.username, u.real_name, u.phone, u.email, u.department, u.cohort, u.college,
               u.role, u.status, u.class_id, u.created_at, u.position, u.grade, u.major, u.class_num,
               COALESCE(c.class_name, '') AS class_name,
               COALESCE(c.grade, '') AS class_grade
        FROM users u LEFT JOIN early_classes c ON c.id = u.class_id
        ORDER BY u.created_at DESC
    """)
    rows = []
    for r in cur.fetchall():
        d = dict(r)
        d["department"] = normalize_department(d.get("department"))
        if is_teacher_department(d["department"]):
            d["department"] = TEACHER_DEPARTMENT
            d["cohort"] = ""
            d["college"] = TEACHER_COLLEGE
        d["position"] = (d.get("position") or '').strip() or (TEACHER_DEPARTMENT if is_teacher_department(d["department"]) else ("学生" if d.get("role") in ("user", "class_admin") else ""))
        d["college_display"] = TEACHER_COLLEGE_SHORT if (d.get("college") or '') in (TEACHER_COLLEGE, TEACHER_COLLEGE_SHORT) else (d.get("college") or '')
        d["class_text"] = user_class_text(d.get("grade"), d.get("major"), d.get("class_num"), d.get("class_name") or '')
        rows.append(d)
    return rows

@app.get("/api/pinyin")
def suggest_username(name: str = "", conn=Depends(get_db), user=Depends(get_current_user)):
    """按姓名给出唯一拼音账号建议（管理员）"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以使用")
    base = name_to_username(name)
    cur = conn.cursor()
    final = unique_username(cur, base) if base else ""
    return {"name": (name or "").strip(), "base": base, "username": final}


@app.post("/api/users")
def create_user(req: UserCreateRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以创建用户")
    cur = conn.cursor()
    real_name = (req.real_name or "").strip()
    typed = (req.username or "").strip()

    # 账号留空时：按真实姓名自动生成全拼账号
    if not typed:
        typed = name_to_username(real_name)
    if not typed:
        raise HTTPException(status_code=400, detail="请填写姓名或用户名")

    # 手填账号重名直接报错；自动生成的账号重名自动加后缀
    cur.execute("SELECT id FROM users WHERE username = ?", (typed,))
    if cur.fetchone():
        if (req.username or "").strip():
            raise HTTPException(status_code=400, detail="该用户名已存在")
        username = unique_username(cur, typed)
    else:
        username = typed

    password = req.password if req.password else "123456"
    if not real_name:
        real_name = username
    user_id = str(uuid.uuid4())
    department = normalize_department(req.department)
    cohort = (req.cohort or '').strip()
    college = (getattr(req, 'college', '') or '').strip()
    if is_teacher_department(department):
        department = TEACHER_DEPARTMENT
        cohort = ''
        college = TEACHER_COLLEGE
    if req.role == "class_admin" and not (req.class_id or "").strip():
        raise HTTPException(status_code=400, detail="学委账号必须绑定班级")
    position = (req.position or '').strip()
    grade = (req.grade or '').strip()
    major = (req.major or '').strip()
    class_num = (req.class_num or '').strip()
    if position:
        position = normalize_position_value(position)
        if position == '学生' and (grade or major or class_num):
            grade, major, class_num = validate_class_fields(position, grade, major, class_num)
        else:
            class_num = str(int(class_num)) if class_num.isdigit() else ''
    if college and not is_teacher_department(department):
        college = normalize_college_name(college)
    cur.execute("""
        INSERT INTO users (id, username, password_hash, real_name, phone, email, department, cohort, college, role, class_id, status,
                           position, grade, major, class_num)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'approved', ?, ?, ?, ?)
    """, (user_id, username, hash_password(password), real_name, req.phone, req.email, department, cohort, college, req.role, (req.class_id or "").strip(),
          position, grade, major, class_num))
    conn.commit()
    return {"success": True, "message": "用户创建成功", "user_id": user_id,
            "username": username, "password": password}

@app.put("/api/users/{user_id}")
def update_user(user_id: str, req: UserUpdateRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以修改用户")
    cur = conn.cursor()
    cur.execute("SELECT id, department FROM users WHERE id = ?", (user_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="用户不存在")
    fields = {}
    if req.username is not None:
        new_username = req.username.strip()
        if not new_username:
            raise HTTPException(status_code=400, detail="用户名不能为空")
        cur.execute("SELECT id FROM users WHERE username = ? AND id != ?", (new_username, user_id))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail="该用户名已被使用")
        fields["username"] = new_username
    if req.real_name is not None:
        fields["real_name"] = req.real_name
    if req.phone is not None:
        fields["phone"] = req.phone
    if req.email is not None:
        fields["email"] = req.email
    if req.department is not None:
        fields["department"] = normalize_department(req.department)
    eff_dep = fields.get("department", row["department"])
    if is_teacher_department(eff_dep):
        fields["department"] = TEACHER_DEPARTMENT
        fields["cohort"] = ""
        fields["college"] = TEACHER_COLLEGE
    else:
        if req.cohort is not None:
            fields["cohort"] = req.cohort
        if req.college is not None:
            fields["college"] = normalize_college_name(req.college)
    if req.role is not None:
        if req.role not in ("admin", "user", "class_admin"):
            raise HTTPException(status_code=400, detail="角色只能是 admin、user 或 class_admin")
        fields["role"] = req.role
    if req.class_id is not None:
        fields["class_id"] = (req.class_id or "").strip()
    if req.position is not None:
        fields["position"] = normalize_position_value(req.position) if (req.position or '').strip() else ''
    for _k in ("grade", "major", "class_num"):
        if getattr(req, _k, None) is not None:
            fields[_k] = (getattr(req, _k) or '').strip()
    if req.password is not None:
        if len(req.password) < 4:
            raise HTTPException(status_code=400, detail="密码至少4位")
        fields["password_hash"] = hash_password(req.password)
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields.keys())
        params = list(fields.values()) + [user_id]
        cur.execute(f"UPDATE users SET {sets} WHERE id = ?", params)
        conn.commit()
    return {"success": True, "message": "用户信息已更新"}

# ---------- 修改自己的个人信息（任何登录用户）----------
@app.put("/api/profile")
def update_profile(req: UserUpdateRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    fields = {}
    if req.username is not None:
        new_username = req.username.strip()
        if not new_username:
            raise HTTPException(status_code=400, detail="用户名不能为空")
        cur.execute("SELECT id FROM users WHERE username = ? AND id != ?", (new_username, user["id"]))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail="该用户名已被使用")
        fields["username"] = new_username
    if req.real_name is not None:
        fields["real_name"] = req.real_name
    if req.phone is not None:
        fields["phone"] = req.phone
    if req.email is not None:
        fields["email"] = req.email
    if req.department is not None:
        fields["department"] = normalize_department(req.department)
    eff_dep = fields.get("department", user.get("department"))
    if is_teacher_department(eff_dep):
        fields["department"] = TEACHER_DEPARTMENT
        fields["cohort"] = ""
        fields["college"] = TEACHER_COLLEGE
    elif req.college is not None:
        fields["college"] = req.college
    if req.password is not None:
        if len(req.password) < 4:
            raise HTTPException(status_code=400, detail="密码至少4位")
        fields["password_hash"] = hash_password(req.password)
    if fields:
        sets = ", ".join(f"{k} = ?" for k in fields.keys())
        params = list(fields.values()) + [user["id"]]
        cur.execute(f"UPDATE users SET {sets} WHERE id = ?", params)
        conn.commit()
        cur.execute("SELECT id, username, real_name, phone, email, department, cohort, college, role FROM users WHERE id = ?", (user["id"],))
        updated = dict(cur.fetchone())
        updated["department"] = normalize_department(updated["department"])
        return {"success": True, "message": "个人信息已更新", "user": updated}
    return {"success": True, "message": "没有需要更新的内容"}

# ==================== 届别管理 ====================
class CohortCreate(BaseModel):
    name: str

class CohortUpdate(BaseModel):
    name: Optional[str] = None

@app.get("/api/cohorts")
def list_cohorts(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT c.id, c.name, c.sort_order, c.created_at,
               (SELECT COUNT(*) FROM users u WHERE u.cohort = c.name) as user_count
        FROM cohorts c
        ORDER BY c.sort_order ASC, c.created_at ASC
    """)
    return [dict(r) for r in cur.fetchall()]

@app.post("/api/cohorts")
def create_cohort(req: CohortCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以管理届别")
    name = req.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="届别名不能为空")
    cur = conn.cursor()
    cur.execute("SELECT id FROM cohorts WHERE name=?", (name,))
    if cur.fetchone():
        raise HTTPException(status_code=400, detail="该届别已存在")
    cid = str(uuid.uuid4())
    cur.execute("SELECT COUNT(*) as n FROM cohorts")
    cnt = cur.fetchone()["n"]
    cur.execute("INSERT INTO cohorts (id, name, sort_order) VALUES (?,?,?)", (cid, name, cnt))
    conn.commit()
    return {"success": True, "message": "届别已创建", "id": cid}

@app.put("/api/cohorts/{cohort_id}")
def update_cohort(cohort_id: str, req: CohortUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以管理届别")
    cur = conn.cursor()
    cur.execute("SELECT * FROM cohorts WHERE id=?", (cohort_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="届别不存在")
    new_name = (req.name or "").strip()
    if not new_name:
        raise HTTPException(status_code=400, detail="届别名不能为空")
    cur.execute("SELECT id FROM cohorts WHERE name=? AND id!=?", (new_name, cohort_id))
    if cur.fetchone():
        raise HTTPException(status_code=400, detail="该届别已存在")
    old_name = row["name"]
    # 同步修改用户表中的届别
    cur.execute("UPDATE users SET cohort=? WHERE cohort=?", (new_name, old_name))
    cur.execute("UPDATE cohorts SET name=? WHERE id=?", (new_name, cohort_id))
    conn.commit()
    return {"success": True, "message": "届别已更新"}

@app.delete("/api/cohorts/{cohort_id}")
def delete_cohort(cohort_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以管理届别")
    cur = conn.cursor()
    cur.execute("SELECT * FROM cohorts WHERE id=?", (cohort_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="届别不存在")
    # 该届用户届别置空，保留用户
    cur.execute("UPDATE users SET cohort='' WHERE cohort=?", (row["name"],))
    cur.execute("DELETE FROM cohorts WHERE id=?", (cohort_id,))
    conn.commit()
    return {"success": True, "message": "届别已删除，该届成员已归入未设置届别"}

@app.delete("/api/users/{user_id}")
def delete_user(user_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除用户")
    if user_id == user["id"]:
        raise HTTPException(status_code=400, detail="不能删除当前登录的账号")
    cur = conn.cursor()
    cur.execute("SELECT username FROM users WHERE id = ?", (user_id,))
    target = cur.fetchone()
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    cur.execute("DELETE FROM users WHERE id = ?", (user_id,))
    cur.execute("DELETE FROM transactions WHERE user_id = ?", (user_id,))
    cur.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    conn.commit()
    return {"success": True, "message": f"用户 {target['username']} 已删除"}

# ---------- 用户审核/状态管理（管理员）----------
class UserStatusRequest(BaseModel):
    status: str  # approved / rejected / disabled

@app.post("/api/users/{user_id}/status")
def update_user_status(user_id: str, req: UserStatusRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以操作")
    if req.status not in ("approved", "rejected", "disabled"):
        raise HTTPException(status_code=400, detail="无效的状态值")
    if user_id == user["id"] and req.status == "disabled":
        raise HTTPException(status_code=400, detail="不能禁用当前登录的管理员账号")
    cur = conn.cursor()
    cur.execute("SELECT id, username FROM users WHERE id = ?", (user_id,))
    target = cur.fetchone()
    if not target:
        raise HTTPException(status_code=404, detail="用户不存在")
    cur.execute("UPDATE users SET status = ? WHERE id = ?", (req.status, user_id))
    # 如果禁用/拒绝，强制该账号下线
    if req.status in ("disabled", "rejected"):
        cur.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    conn.commit()
    status_text = {"approved": "审核通过", "rejected": "审核拒绝", "disabled": "禁用"}.get(req.status, req.status)
    return {"success": True, "message": f"用户 {target['username']} 已{status_text}"}

# ---------- 批量删除用户 ----------
@app.post("/api/users/batch-delete")
def batch_delete_users(req: BatchDeleteRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除用户")
    ids = req.ids
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要删除的用户")
    if user["id"] in ids:
        raise HTTPException(status_code=400, detail="不能删除当前登录的账号")
    cur = conn.cursor()
    deleted = 0
    for uid in ids:
        cur.execute("SELECT id FROM users WHERE id=?", (uid,))
        if cur.fetchone():
            cur.execute("DELETE FROM users WHERE id=?", (uid,))
            cur.execute("DELETE FROM transactions WHERE user_id=?", (uid,))
            deleted += 1
    conn.commit()
    return {"success": True, "message": f"已删除 {deleted} 个用户"}

# ---------- 下载用户导入模板 ----------
@app.get("/api/users/template")
def download_user_template(user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以下载模板")
    output = BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "用户导入模板"
    # 表头
    headers = ["用户名*", "真实姓名", "部门", "届别", "电话", "邮箱", "初始密码"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = openpyxl.styles.Font(bold=True, color="FFFFFF")
        cell.fill = openpyxl.styles.PatternFill(start_color="667EEA", end_color="667EEA", fill_type="solid")
    # 示例数据
    examples = [
        ["zhangsan", "张三", "办公室", "第三届", "13800138000", "zhangsan@example.com", "123456"],
        ["lisi", "李四", "学习部", "第三届", "13900139000", "lisi@example.com", "123456"],
    ]
    for row_idx, row_data in enumerate(examples, 2):
        for col_idx, val in enumerate(row_data, 1):
            ws.cell(row=row_idx, column=col_idx, value=val)
    # 填写说明
    ws.cell(row=5, column=1, value="填写说明：").font = openpyxl.styles.Font(bold=True, color="FF0000")
    notes = [
        "1. 用户名必填，不能重复，支持中文或英文",
        "2. 真实姓名不填则与用户名相同",
        "3. 部门可选：办公室/学习部/体育部/文娱部/志工部/宣传部/马列部/组织部/权益部/社团部/主席团/副书记/教师",
        "4. 届别仅学生填写；部门选「教师」时不用填届别，学院自动归属城治学院",
        "5. 初始密码不填则默认123456",
        "6. 邮箱用于忘记密码找回，建议填写",
        "7. 带*为必填项",
    ]
    for i, note in enumerate(notes, 6):
        ws.cell(row=i, column=1, value=note)
    # 列宽
    widths = [15, 12, 12, 12, 15, 25, 12]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    wb.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=user_template.xlsx"}
    )

# ---------- 批量导入用户 ----------
@app.post("/api/users/import")
def import_users(file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以导入用户")
    if not file.filename.endswith(('.xlsx', '.xls')):
        raise HTTPException(status_code=400, detail="请上传 .xlsx 格式的 Excel 文件")
    try:
        content = file.file.read()
        wb = openpyxl.load_workbook(BytesIO(content))
        ws = wb.active
        cur = conn.cursor()
        imported = 0
        skipped = []
        for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
            if row_idx > 4:  # 跳过示例和说明行
                break
            username = str(row[0]).strip() if row[0] else ""
            if not username or username.startswith("填写说明") or username.startswith("1."):
                continue
            # 检查用户名是否已存在
            cur.execute("SELECT id FROM users WHERE username=?", (username,))
            if cur.fetchone():
                skipped.append(f"第{row_idx}行：{username}（已存在）")
                continue
            real_name = str(row[1]).strip() if row[1] else username
            department = normalize_department(str(row[2]).strip() if row[2] else "")
            cohort = str(row[3]).strip() if len(row) > 3 and row[3] else ""
            if is_teacher_department(department):
                cohort = ""
            college = TEACHER_COLLEGE if is_teacher_department(department) else ""
            phone = str(row[4]).strip() if len(row) > 4 and row[4] else ""
            email = str(row[5]).strip() if len(row) > 5 and row[5] else ""
            password = str(row[6]).strip() if len(row) > 6 and row[6] else "123456"
            user_id = str(uuid.uuid4())
            cur.execute("""
                INSERT INTO users (id, username, password_hash, real_name, phone, email, department, cohort, college, role, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'user', 'approved')
            """, (user_id, username, hash_password(password), real_name, phone, email, department, cohort, college))
            imported += 1
        # 继续读取后面的行（如果有更多数据）
        for row_idx, row in enumerate(ws.iter_rows(min_row=5, values_only=True), 5):
            username = str(row[0]).strip() if row[0] else ""
            if not username or username.startswith("填写说明") or username.startswith("1.") or username.startswith("2.") or username.startswith("3.") or username.startswith("4.") or username.startswith("5.") or username.startswith("6."):
                continue
            cur.execute("SELECT id FROM users WHERE username=?", (username,))
            if cur.fetchone():
                skipped.append(f"第{row_idx}行：{username}（已存在）")
                continue
            real_name = str(row[1]).strip() if row[1] else username
            department = normalize_department(str(row[2]).strip() if row[2] else "")
            cohort = str(row[3]).strip() if len(row) > 3 and row[3] else ""
            if is_teacher_department(department):
                cohort = ""
            college = TEACHER_COLLEGE if is_teacher_department(department) else ""
            phone = str(row[4]).strip() if len(row) > 4 and row[4] else ""
            email = str(row[5]).strip() if len(row) > 5 and row[5] else ""
            password = str(row[6]).strip() if len(row) > 6 and row[6] else "123456"
            user_id = str(uuid.uuid4())
            cur.execute("""
                INSERT INTO users (id, username, password_hash, real_name, phone, email, department, cohort, college, role, status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'user', 'approved')
            """, (user_id, username, hash_password(password), real_name, phone, email, department, cohort, college))
            imported += 1
        conn.commit()
        return {"success": True, "message": f"成功导入 {imported} 个用户", "imported": imported, "skipped": skipped}
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"导入失败：{str(e)}")

# ---------- 导出用户 ----------
@app.get("/api/users/export")
def export_users(conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以导出用户")
    cur = conn.cursor()
    cur.execute("""
        SELECT username, real_name, department, cohort, college, phone, email, role, created_at, position, grade, major, class_num
        FROM users ORDER BY created_at DESC
    """)
    users = cur.fetchall()
    output = BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "用户列表"
    headers = ["用户名", "真实姓名", "职位", "任职部门", "年级", "专业", "班号", "届别", "学院归属", "电话", "邮箱", "角色", "注册时间"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = openpyxl.styles.Font(bold=True, color="FFFFFF")
        cell.fill = openpyxl.styles.PatternFill(start_color="667EEA", end_color="667EEA", fill_type="solid")
    for row_idx, u in enumerate(users, 2):
        ws.cell(row=row_idx, column=1, value=u["username"])
        ws.cell(row=row_idx, column=2, value=u["real_name"])
        _is_t = is_teacher_department(u["department"])
        ws.cell(row=row_idx, column=3, value=(u["position"] or ('教师' if _is_t else '学生')))
        ws.cell(row=row_idx, column=4, value=normalize_department(u["department"]) or "无")
        ws.cell(row=row_idx, column=5, value=(u["grade"] + "级") if u["grade"] else "")
        ws.cell(row=row_idx, column=6, value=u["major"] or "")
        ws.cell(row=row_idx, column=7, value=(u["class_num"] + "班") if u["class_num"] else "")
        ws.cell(row=row_idx, column=8, value="" if _is_t else (u["cohort"] or ""))
        ws.cell(row=row_idx, column=9, value=TEACHER_COLLEGE_SHORT if (u["college"] or '') in (TEACHER_COLLEGE, TEACHER_COLLEGE_SHORT) or _is_t else (u["college"] or ""))
        ws.cell(row=row_idx, column=10, value=u["phone"] or "")
        ws.cell(row=row_idx, column=11, value=u["email"] or "")
        ws.cell(row=row_idx, column=12, value="管理员" if u["role"] == "admin" else ("教师" if _is_t else "普通用户"))
        ws.cell(row=row_idx, column=13, value=u["created_at"] or "")
    widths = [15, 12, 10, 12, 10, 24, 8, 12, 14, 15, 25, 10, 20]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w
    wb.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename=users_export.xlsx"}
    )

# ==================== 忘记密码（邮箱验证码）====================
class SendCodeRequest(BaseModel):
    email: str

class ResetPasswordRequest(BaseModel):
    email: str
    code: str
    new_password: str

def send_email(to_email: str, subject: str, content: str) -> bool:
    """发送邮件，返回是否成功"""
    if not SMTP_ENABLED:
        return False
    try:
        msg = MIMEMultipart()
        msg["From"] = SMTP_USER
        msg["To"] = to_email
        msg["Subject"] = subject
        msg.attach(MIMEText(content, "plain", "utf-8"))
        with smtplib.SMTP_SSL(SMTP_SERVER, SMTP_PORT) as server:
            server.login(SMTP_USER, SMTP_PASSWORD)
            server.sendmail(SMTP_USER, to_email, msg.as_string())
        return True
    except Exception as e:
        print(f"[邮件发送失败] {e}")
        return False

def send_borrow_notify_async(user_email: str, real_name: str, material_name: str, quantity: int, need_return: bool, activity_name: str = ""):
    """异步发送借出通知邮件（不阻塞接口）"""
    if not SMTP_ENABLED or not user_email:
        return
    def _send():
        try:
            subject = f"【物资领取通知】你已领取 {material_name} x{quantity}"
            lines = [
                f"{real_name} 你好：",
                "",
                f"你于 {datetime.now().strftime('%Y-%m-%d %H:%M')} 成功领取以下物资：",
                f"  · 物资名称：{material_name}",
                f"  · 领取数量：{quantity}",
            ]
            if activity_name:
                lines.append(f"  · 应用活动：{activity_name}")
            if need_return:
                lines += [
                    "",
                    "该物资需要归还，请在使用后及时办理归还手续。",
                    "超过 24 小时未归还将收到提醒邮件。",
                ]
            else:
                lines += [
                    "",
                    "本次领取标记为「已发放/消耗」，无需归还。",
                    "如后续有剩余物资需要归还，可在归还页面正常办理。",
                ]
            lines += ["", "—— 城治学生会物资管理系统"]
            send_email(user_email, subject, "\n".join(lines))
        except Exception as e:
            print(f"[借出通知邮件异常] {e}")
    threading.Thread(target=_send, daemon=True).start()

def send_overdue_remind_async(user_email: str, real_name: str, material_name: str, quantity: int, borrowed_at: str):
    """异步发送超期未归还提醒邮件"""
    if not SMTP_ENABLED or not user_email:
        return
    def _send():
        try:
            subject = f"【归还提醒】你借出的 {material_name} 已超过1天未归还"
            content = (
                f"{real_name} 你好：\n\n"
                f"你于 {borrowed_at[:16].replace('T', ' ')} 借出的 {material_name} x{quantity} 已超过 24 小时未归还。\n\n"
                f"请尽快办理归还手续。如已发放/消耗无需归还，请在记录中标记为「已发放」。\n\n"
                f"—— 城治学生会物资管理系统"
            )
            send_email(user_email, subject, content)
        except Exception as e:
            print(f"[超期提醒邮件异常] {e}")
    threading.Thread(target=_send, daemon=True).start()

@app.post("/api/send-register-code")
def send_register_code(req: SendCodeRequest, conn=Depends(get_db)):
    if not SMTP_ENABLED:
        raise HTTPException(status_code=400, detail="系统未配置邮箱，注册功能暂不可用，请联系管理员")
    email = req.email.strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="请输入邮箱")
    # 检查邮箱是否已被注册
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE email = ?", (email,))
    if cur.fetchone():
        raise HTTPException(status_code=400, detail="该邮箱已被注册")
    # 生成6位验证码
    code = ''.join(random.choices(string.digits, k=6))
    register_codes[email] = {"code": code, "expire": datetime.now() + timedelta(minutes=10)}
    # 发送邮件
    subject = "城治学生会物资管理系统 - 注册验证码"
    content = f"""您好！

您正在注册城治学生会物资管理系统账号。

邮箱：{email}

验证码：{code}

该验证码10分钟内有效，请勿泄露给他人。
如非本人操作，请忽略此邮件。

—— 城治学生会物资管理系统"""
    success = send_email(email, subject, content)
    if not success:
        raise HTTPException(status_code=500, detail="验证码发送失败，请检查邮箱配置或稍后重试")
    return {"success": True, "message": f"验证码已发送到 {email}，请注意查收（10分钟内有效）"}

@app.post("/api/send-reset-code")
def send_reset_code(req: SendCodeRequest, conn=Depends(get_db)):
    if not SMTP_ENABLED:
        raise HTTPException(status_code=400, detail="系统未配置邮箱，忘记密码功能暂不可用，请联系管理员")
    email = req.email.strip().lower()
    if not email:
        raise HTTPException(status_code=400, detail="请输入邮箱")
    # 检查邮箱是否绑定了账号
    cur = conn.cursor()
    cur.execute("SELECT id, real_name, username, department FROM users WHERE email = ?", (email,))
    user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=400, detail="该邮箱未绑定任何账号")
    # 生成6位验证码
    code = ''.join(random.choices(string.digits, k=6))
    reset_codes[email] = {"code": code, "expire": datetime.now() + timedelta(minutes=10)}
    # 发送邮件
    dept = user['department'] if user['department'] else '（未填写）'
    subject = "城治学生会物资管理系统 - 密码重置验证码"
    content = f"""您好，{user['real_name']}！

您正在重置城治学生会物资管理系统的登录密码。

账号：{user['username']}
部门：{dept}

验证码：{code}

该验证码10分钟内有效，请勿泄露给他人。
如非本人操作，请忽略此邮件。

—— 城治学生会物资管理系统"""
    success = send_email(email, subject, content)
    if not success:
        raise HTTPException(status_code=500, detail="验证码发送失败，请检查邮箱配置或稍后重试")
    return {"success": True, "message": f"验证码已发送到 {email}，请注意查收（10分钟内有效）"}

@app.post("/api/reset-password")
def reset_password(req: ResetPasswordRequest, conn=Depends(get_db)):
    email = req.email.strip().lower()
    code = req.code.strip()
    new_password = req.new_password
    if len(new_password) < 4:
        raise HTTPException(status_code=400, detail="新密码至少4位")
    # 验证验证码
    record = reset_codes.get(email)
    if not record:
        raise HTTPException(status_code=400, detail="请先获取验证码")
    if datetime.now() > record["expire"]:
        del reset_codes[email]
        raise HTTPException(status_code=400, detail="验证码已过期，请重新获取")
    if record["code"] != code:
        raise HTTPException(status_code=400, detail="验证码错误")
    # 重置密码
    cur = conn.cursor()
    cur.execute("SELECT id FROM users WHERE email = ?", (email,))
    user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=400, detail="该邮箱未绑定任何账号")
    new_hash = hash_password(new_password)
    cur.execute("UPDATE users SET password_hash = ? WHERE id = ?", (new_hash, user["id"]))
    conn.commit()
    # 删除已使用的验证码
    del reset_codes[email]
    return {"success": True, "message": "密码重置成功，请用新密码登录"}

@app.get("/api/email-config-status")
def email_config_status():
    return {"enabled": SMTP_ENABLED, "message": "邮箱已配置" if SMTP_ENABLED else "邮箱未配置，忘记密码功能不可用"}

# ---------- 物资管理 ----------
def get_material_locations(cur, material_id):
    """获取物资的所有位置及库存"""
    cur.execute("SELECT id, location, stock FROM material_locations WHERE material_id=? ORDER BY created_at", (material_id,))
    return [dict(r) for r in cur.fetchall()]

# ---------- 物资位置管理（增删改） ----------
class LocationRequest(BaseModel):
    location: str
    stock: int = 0

class CabinetCreate(BaseModel):
    room: str
    label: str
    category: Optional[str] = ""
    description: Optional[str] = ""
    sort_order: int = 0

class CabinetUpdate(BaseModel):
    room: Optional[str] = None
    label: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    sort_order: Optional[int] = None

@app.post("/api/materials/{material_id}/locations")
def add_material_location(material_id: str, req: LocationRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    if not req.location.strip():
        raise HTTPException(status_code=400, detail="位置名称不能为空")
    if req.stock < 0:
        raise HTTPException(status_code=400, detail="库存不能为负数")
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, total_stock, available_stock FROM materials WHERE id=?", (material_id,))
        mat = cur.fetchone()
        if not mat:
            raise HTTPException(status_code=404, detail="物资不存在")
        loc_id = str(uuid.uuid4())
        cur.execute("INSERT INTO material_locations (id, material_id, location, stock) VALUES (?, ?, ?, ?)",
                    (loc_id, material_id, req.location.strip(), req.stock))
        cur.execute("UPDATE materials SET total_stock=total_stock+?, available_stock=available_stock+? WHERE id=?",
                    (req.stock, req.stock, material_id))
        conn.commit()
        return {"success": True, "message": "位置已添加", "id": loc_id}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"添加失败：{str(e)}")

@app.put("/api/materials/{material_id}/locations/{loc_id}")
def update_material_location(material_id: str, loc_id: str, req: LocationRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    if not req.location.strip():
        raise HTTPException(status_code=400, detail="位置名称不能为空")
    if req.stock < 0:
        raise HTTPException(status_code=400, detail="库存不能为负数")
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, stock FROM material_locations WHERE id=? AND material_id=?", (loc_id, material_id))
        loc = cur.fetchone()
        if not loc:
            raise HTTPException(status_code=404, detail="位置不存在")
        old_stock = loc["stock"]
        diff = req.stock - old_stock
        # 检查可用库存是否足够（减少库存时不能低于已借出量）
        if diff < 0:
            cur.execute("SELECT available_stock FROM materials WHERE id=?", (material_id,))
            avail = cur.fetchone()["available_stock"]
            if avail + diff < 0:
                raise HTTPException(status_code=400, detail=f"库存不足：该位置最多可减少到 {old_stock + avail}")
        cur.execute("UPDATE material_locations SET location=?, stock=? WHERE id=?",
                    (req.location.strip(), req.stock, loc_id))
        cur.execute("UPDATE materials SET total_stock=total_stock+?, available_stock=available_stock+? WHERE id=?",
                    (diff, diff, material_id))
        conn.commit()
        return {"success": True, "message": "位置已更新"}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"更新失败：{str(e)}")

@app.delete("/api/materials/{material_id}/locations/{loc_id}")
def delete_material_location(material_id: str, loc_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    try:
        cur = conn.cursor()
        cur.execute("SELECT id, stock FROM material_locations WHERE id=? AND material_id=?", (loc_id, material_id))
        loc = cur.fetchone()
        if not loc:
            raise HTTPException(status_code=404, detail="位置不存在")
        cur.execute("SELECT available_stock FROM materials WHERE id=?", (material_id,))
        avail = cur.fetchone()["available_stock"]
        if avail - loc["stock"] < 0:
            raise HTTPException(status_code=400, detail="该位置有物资已被借出，无法删除")
        cur.execute("DELETE FROM material_locations WHERE id=?", (loc_id,))
        cur.execute("UPDATE materials SET total_stock=total_stock-?, available_stock=available_stock-? WHERE id=?",
                    (loc["stock"], loc["stock"], material_id))
        conn.commit()
        return {"success": True, "message": "位置已删除"}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"删除失败：{str(e)}")

def get_cabinet_dict(cur, cabinet_id):
    """获取物资所属板块（柜子）信息"""
    if not cabinet_id:
        return None
    cur.execute("SELECT id, room, label, category, description, sort_order FROM cabinets WHERE id=?", (cabinet_id,))
    row = cur.fetchone()
    return dict(row) if row else None

def cabinet_display_name(cab):
    if not cab:
        return ""
    return " · ".join([p for p in (cab.get("room"), cab.get("label")) if p])

@app.get("/api/cabinets")
def list_cabinets(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT ca.id, ca.room, ca.label, ca.category, ca.description, ca.sort_order,
               (SELECT COUNT(*) FROM materials m WHERE m.cabinet_id=ca.id) AS material_count
        FROM cabinets ca
        ORDER BY ca.room, ca.sort_order, ca.label
    """)
    return [dict(r) for r in cur.fetchall()]

@app.post("/api/cabinets")
def create_cabinet(req: CabinetCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    room = req.room.strip()
    label = req.label.strip()
    if not room or not label:
        raise HTTPException(status_code=400, detail="物资室与柜子编号不能为空")
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM cabinets WHERE room=? AND label=?", (room, label))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail=f"{room} 的 {label} 已存在")
        cab_id = str(uuid.uuid4())
        cur.execute("""
            INSERT INTO cabinets (id, room, label, category, description, sort_order)
            VALUES (?, ?, ?, ?, ?, ?)
        """, (cab_id, room, label, (req.category or "").strip(), (req.description or "").strip(), int(req.sort_order or 0)))
        conn.commit()
        return {"success": True, "message": "板块已添加", "id": cab_id}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"添加失败：{str(e)}")

@app.put("/api/cabinets/{cab_id}")
def update_cabinet(cab_id: str, req: CabinetUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    try:
        cur = conn.cursor()
        cur.execute("SELECT * FROM cabinets WHERE id=?", (cab_id,))
        cab = cur.fetchone()
        if not cab:
            raise HTTPException(status_code=404, detail="板块不存在")
        room = (req.room if req.room is not None else cab["room"]).strip()
        label = (req.label if req.label is not None else cab["label"]).strip()
        if not room or not label:
            raise HTTPException(status_code=400, detail="物资室与柜子编号不能为空")
        cur.execute("SELECT id FROM cabinets WHERE room=? AND label=? AND id!=?", (room, label, cab_id))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail=f"{room} 的 {label} 已存在")
        cur.execute("""
            UPDATE cabinets SET room=?, label=?, category=?, description=?, sort_order=? WHERE id=?
        """, (room, label,
              (req.category if req.category is not None else cab["category"] or "").strip(),
              (req.description if req.description is not None else cab["description"] or "").strip(),
              int(req.sort_order if req.sort_order is not None else cab["sort_order"] or 0), cab_id))
        new_label = f"{room} · {label}"
        cur.execute("UPDATE materials SET location=? WHERE cabinet_id=?", (new_label, cab_id))
        cur.execute("SELECT id FROM materials WHERE cabinet_id=?", (cab_id,))
        for (mid,) in cur.fetchall():
            cur.execute("""
                UPDATE material_locations SET location=?
                WHERE material_id=? AND id=(SELECT id FROM material_locations WHERE material_id=? ORDER BY created_at LIMIT 1)
            """, (new_label, mid, mid))
        conn.commit()
        return {"success": True, "message": "板块已更新"}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"更新失败：{str(e)}")

@app.delete("/api/cabinets/{cab_id}")
def delete_cabinet(cab_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    try:
        cur = conn.cursor()
        cur.execute("SELECT id FROM cabinets WHERE id=?", (cab_id,))
        if not cur.fetchone():
            raise HTTPException(status_code=404, detail="板块不存在")
        cur.execute("SELECT COUNT(*) FROM materials WHERE cabinet_id=?", (cab_id,))
        if tuple(cur.fetchone())[0] > 0:
            raise HTTPException(status_code=400, detail="该板块下还有物资，请先调整物资归属后再删除")
        cur.execute("DELETE FROM cabinets WHERE id=?", (cab_id,))
        conn.commit()
        return {"success": True, "message": "板块已删除"}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"删除失败：{str(e)}")

@app.get("/api/materials")
def list_materials(room: Optional[str] = None, cabinet_id: Optional[str] = None,
                   conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    where, args = [], []
    if cabinet_id:
        where.append("cabinet_id=?"); args.append(cabinet_id)
    elif room:
        where.append("location LIKE ?"); args.append(f"%{room}%")
    sql = """
        SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock,
               location, image, operator, created_at, cabinet_id, remark
        FROM materials
    """
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY created_at DESC"
    cur.execute(sql, tuple(args))
    materials = [dict(m) for m in cur.fetchall()]
    for m in materials:
        m["cabinet"] = get_cabinet_dict(cur, m.get("cabinet_id"))
        m["locations"] = get_material_locations(cur, m["id"])
        # 兼容旧图片路径
        if m.get("image") and m["image"].startswith("/static/uploads/"):
            m["image"] = m["image"].replace("/static/uploads/", "/uploads/")
    return materials

@app.get("/api/materials/search")
def search_materials(keyword: str = "", conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    if keyword:
        cur.execute("""
            SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image, operator, cabinet_id
            FROM materials
            WHERE name LIKE ? OR qr_code LIKE ? OR spec LIKE ? OR operator LIKE ? OR location LIKE ?
            ORDER BY name
        """, (f"%{keyword}%", f"%{keyword}%", f"%{keyword}%", f"%{keyword}%", f"%{keyword}%"))
    else:
        cur.execute("""
            SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image, operator, cabinet_id
            FROM materials ORDER BY name
        """)
    materials = [dict(m) for m in cur.fetchall()]
    for m in materials:
        m["cabinet"] = get_cabinet_dict(cur, m.get("cabinet_id"))
        m["locations"] = get_material_locations(cur, m["id"])
        # 兼容旧图片路径
        if m.get("image") and m["image"].startswith("/static/uploads/"):
            m["image"] = m["image"].replace("/static/uploads/", "/uploads/")
    return materials

@app.get("/api/materials/by-qr/{qr_code}")
def get_material_by_qr(qr_code: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image, operator
        FROM materials WHERE qr_code = ?
    """, (qr_code,))
    material = cur.fetchone()
    if not material:
        raise HTTPException(status_code=404, detail="未找到该物资")
    return dict(material)

# ---------- 物资二维码：返回 base64 PNG，小程序 <image> 可直接渲染 ----------
@app.get("/api/materials/{material_id}/qrcode")
def get_material_qrcode(material_id: str, size: int = 420,
                        conn=Depends(get_db), user=Depends(get_current_user)):
    """按物资编号生成二维码。

    内容就是 qr_code 本身（如 MAT-0002 / CZ-00001），与电脑端显示的一致，
    微信扫一扫识别后走 /api/materials/by-qr/{qr_code} 定位到该物资。
    """
    if not _HAS_QRCODE:
        raise HTTPException(status_code=501, detail="服务器未安装 qrcode 库，请执行 pip install qrcode")

    cur = conn.cursor()
    cur.execute("SELECT id, name, qr_code FROM materials WHERE id = ?", (material_id,))
    m = cur.fetchone()
    if not m:
        raise HTTPException(status_code=404, detail="未找到该物资")

    code = (m["qr_code"] or "").strip()
    if not code:
        raise HTTPException(status_code=400, detail="该物资尚未编号，无法生成二维码")

    try:
        px = max(160, min(int(size or 420), 1024))
    except (TypeError, ValueError):
        px = 420

    qr = _qrcode.QRCode(
        version=None,
        error_correction=_qrcode.constants.ERROR_CORRECT_M,
        box_size=10,
        border=2,
    )
    qr.add_data(code)
    qr.make(fit=True)
    img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
    if img.size[0] != px:
        img = img.resize((px, px), _PILImage.NEAREST)

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")

    return {
        "material_id": m["id"],
        "name": m["name"],
        "qr_code": code,
        "size": px,
        "data_url": "data:image/png;base64," + b64,
    }


# ---------- 整柜二维码 A4 拼版（打印后裁剪张贴） ----------
_A4_W, _A4_H = 2480, 3508  # A4 @ 300dpi


@app.get("/api/cabinets/{cabinet_id}/qrcodes")
def cabinet_qrcodes(cabinet_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    """把一个柜子下所有物资的二维码排成一页 A4，直接返回 PNG。

    用二进制而不是 base64：一页 A4 的 PNG 常常超过小程序 setData 的 1MB 上限，
    小程序侧用 wx.downloadFile 下载（可带 Authorization 头）再存相册。
    """
    if not _HAS_QRCODE:
        raise HTTPException(status_code=501, detail="服务器未安装 qrcode 库，请执行 pip install qrcode")
    if not _cjk_font_path():
        raise HTTPException(status_code=501,
                            detail="服务器缺少中文字体，无法生成打印版，请安装 fonts-wqy-zenhei")

    cur = conn.cursor()
    cur.execute("SELECT id, room, label, category FROM cabinets WHERE id = ?", (cabinet_id,))
    cab = cur.fetchone()
    if not cab:
        raise HTTPException(status_code=404, detail="未找到该板块")

    cur.execute("""
        SELECT name, qr_code FROM materials
        WHERE cabinet_id = ? AND qr_code IS NOT NULL AND TRIM(qr_code) != ''
        ORDER BY qr_code
    """, (cabinet_id,))
    items = [dict(r) for r in cur.fetchall()]
    if not items:
        raise HTTPException(status_code=400, detail="该板块下还没有物资，无法生成二维码")

    n = len(items)
    if n > 36:
        raise HTTPException(status_code=400,
                            detail="该板块有 %d 件物资，一页最多排 36 个，请分柜或分批打印" % n)

    if n <= 9:
        cols = 3
    elif n <= 16:
        cols = 4
    else:
        cols = 6
    rows = (n + cols - 1) // cols

    MX, MY, FOOT, GAP = 110, 380, 150, 34
    cell_w = (_A4_W - 2 * MX - (cols - 1) * GAP) / cols
    # 格子纵向按内容比例收紧（不然每格下半截大片留白），整块再垂直居中
    cell_h = min((_A4_H - MY - FOOT - (rows - 1) * GAP) / rows, cell_w * 1.42)
    block_h = rows * cell_h + (rows - 1) * GAP
    y0 = MY  # 内容紧跟页眉，剩余空白留到页脚上方

    canvas = _PILImage.new("RGB", (_A4_W, _A4_H), "white")
    draw = _PILDraw.Draw(canvas)

    # 页眉
    title = cab["room"] + " · " + cab["label"]
    if cab["category"]:
        title += " · " + cab["category"]
    tf = _font(58)
    if tf:
        draw.text((MX, 110), title, font=tf, fill="#111111")
    sf = _font(30)
    if sf:
        draw.text((MX, 196), "物资二维码 · 共 %d 件 · 用小程序首页「扫码」对准即可" % n,
                  font=sf, fill="#777777")
    draw.line([(MX, 268), (_A4_W - MX, 268)], fill="#E0E0E0", width=3)

    for idx, it in enumerate(items):
        r, c = divmod(idx, cols)
        x = MX + c * (cell_w + GAP)
        y = y0 + r * (cell_h + GAP)

        # 浅色虚线框，方便沿线裁剪
        draw.rectangle([x, y, x + cell_w, y + cell_h], outline="#DCDCDC", width=3)

        qs = int(min(cell_w - 90, cell_h - 150))  # 四周留够静区，贴上去也扫得出
        qs = max(180, min(900, qs))
        qr = _qrcode.QRCode(version=None, error_correction=_qrcode.constants.ERROR_CORRECT_M,
                            box_size=10, border=2)
        qr.add_data(it["qr_code"])
        qr.make(fit=True)
        qimg = qr.make_image(fill_color="black", back_color="white").convert("RGB")
        qimg = qimg.resize((qs, qs), _PILImage.NEAREST)

        qx = int(x + (cell_w - qs) / 2)
        qy = int(y + 24)
        canvas.paste(qimg, (qx, qy))

        nf = _font(max(24, min(42, int(qs * 0.082))))
        ty = qy + qs + 14
        if nf:
            nm = _fit_text(draw, it["name"], nf, cell_w - 40)
            tw = draw.textlength(nm, font=nf)
            draw.text((x + (cell_w - tw) / 2, ty), nm, font=nf, fill="#111111")

        cf = _font(max(20, min(32, int(qs * 0.062))))
        if cf:
            code = it["qr_code"]
            tw = draw.textlength(code, font=cf)
            draw.text((x + (cell_w - tw) / 2, ty + max(28, int(qs * 0.082)) + 8),
                      code, font=cf, fill="#444444")

    ff = _font(26)
    if ff:
        draw.text((MX, _A4_H - 96),
                  "生成时间 " + datetime.now().strftime("%Y-%m-%d %H:%M") + " · 城治团学一站通",
                  font=ff, fill="#9A9A9A")

    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    payload = buf.getvalue()

    return Response(
        content=payload,
        media_type="image/png",
        headers={
            "Content-Disposition": 'inline; filename="cabinet-qrcodes.png"',
            "Cache-Control": "no-store",
            "X-QR-Count": str(n),
        },
    )


# ---------- 下载导入模板（必须在 /api/materials/{material_id} 前面，否则会被当成ID） ----------
@app.get("/api/materials/template")
def download_material_template(user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以下载模板")

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "物资导入模板"

    # 表头
    headers = ["物资名称", "物资情况", "单位", "库存数量", "存放位置"]
    header_fill = openpyxl.styles.PatternFill(start_color="43A047", end_color="43A047", fill_type="solid")
    header_font = openpyxl.styles.Font(bold=True, color="FFFFFF", size=11)
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")

    # 示例数据（第2行）
    sample_data = ["笔记本电脑", "正常", "台", 5, "办公室A柜"]
    for col, value in enumerate(sample_data, 1):
        cell = ws.cell(row=2, column=col, value=value)
        cell.font = openpyxl.styles.Font(color="999999", italic=True)

    # 说明（第4行开始）
    notes = [
        "【填写说明】",
        "1. 第1行为表头，请勿修改或删除",
        "2. 第2行为示例数据，导入前请删除或替换",
        "3. 从第2行开始填写您的物资数据",
        "4. 物资名称为必填项，其他列可选填",
        "5. 单位默认值为「个」，库存数量默认值为0",
        "6. 同名物资导入时会自动累加库存",
    ]
    note_font = openpyxl.styles.Font(color="E53935", size=10)
    for i, note in enumerate(notes):
        cell = ws.cell(row=4 + i, column=1, value=note)
        cell.font = note_font

    # 调整列宽
    column_widths = [20, 25, 10, 12, 20]
    for col, width in enumerate(column_widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = width

    # 冻结首行
    ws.freeze_panes = "A2"

    output = BytesIO()
    wb.save(output)
    output.seek(0)

    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=material_template.xlsx; filename*=UTF-8''{quote('物资导入模板.xlsx')}"}
    )

# ---------- 导出物资为 Excel（必须在动态路由前面） ----------
@app.get("/api/materials/export")
def export_materials(conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以导出物资")
    cur = conn.cursor()
    cur.execute("""
        SELECT name, qr_code, spec, condition, unit, total_stock, available_stock, location, operator, created_at
        FROM materials ORDER BY created_at DESC
    """)
    materials = cur.fetchall()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "物资清单"

    # 表头
    headers = ["物资名称", "编号", "物资情况", "单位", "总库存", "可领取", "存放位置", "操作人", "创建时间"]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = openpyxl.styles.Font(bold=True)
        cell.fill = openpyxl.styles.PatternFill(start_color="E8EAF6", end_color="E8EAF6", fill_type="solid")

    # 数据
    for row, m in enumerate(materials, 2):
        ws.cell(row=row, column=1, value=m["name"])
        ws.cell(row=row, column=2, value=m["qr_code"])
        ws.cell(row=row, column=3, value=m["condition"] or m["spec"] or "正常")
        ws.cell(row=row, column=4, value=m["unit"] or "个")
        ws.cell(row=row, column=5, value=m["total_stock"])
        ws.cell(row=row, column=6, value=m["available_stock"])
        ws.cell(row=row, column=7, value=m["location"] or "")
        ws.cell(row=row, column=8, value=m["operator"] or "")
        ws.cell(row=row, column=9, value=m["created_at"] or "")

    # 调整列宽
    column_widths = [20, 15, 20, 8, 10, 10, 20, 12, 20]
    for col, width in enumerate(column_widths, 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = width

    # 保存到内存
    output = BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"物资清单_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=materials.xlsx; filename*=UTF-8''{quote(filename)}"}
    )

@app.get("/api/materials/{material_id}")
def get_material_detail(material_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image, operator, cabinet_id, remark
        FROM materials WHERE id = ?
    """, (material_id,))
    material = cur.fetchone()
    if not material:
        raise HTTPException(status_code=404, detail="未找到该物资")
    result = dict(material)
    result["cabinet"] = get_cabinet_dict(cur, result.get("cabinet_id"))
    result["locations"] = get_material_locations(cur, result["id"])
    # 兼容旧图片路径
    if result.get("image") and result["image"].startswith("/static/uploads/"):
        result["image"] = result["image"].replace("/static/uploads/", "/uploads/")
    return result

@app.post("/api/materials")
def create_material(req: MaterialCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    try:
        material_id = str(uuid.uuid4())
        cur = conn.cursor()
        # 编号：用户手动输入或自动生成 CZ-0000x 格式
        if req.qr_code and req.qr_code.strip():
            qr_code = req.qr_code.strip()
            cur.execute("SELECT id FROM materials WHERE qr_code=?", (qr_code,))
            if cur.fetchone():
                raise HTTPException(status_code=400, detail=f"编号 {qr_code} 已存在")
        else:
            # 查找当前最大编号，避免与已删除物资的编号冲突
            cur.execute("SELECT qr_code FROM materials WHERE qr_code LIKE 'CZ-%' ORDER BY qr_code DESC LIMIT 1")
            row = cur.fetchone()
            if row and row["qr_code"]:
                try:
                    next_num = int(row["qr_code"].replace("CZ-", "")) + 1
                except ValueError:
                    next_num = 1
            else:
                next_num = 1
            # 循环确保编号不重复
            while True:
                qr_code = f"CZ-{next_num:05d}"
                cur.execute("SELECT id FROM materials WHERE qr_code=?", (qr_code,))
                if not cur.fetchone():
                    break
                next_num += 1

        # 多位置处理
        locations = req.locations or []
        if locations:
            # 多位置模式：总库存 = 各位置数量之和
            total_stock = sum(int(loc.get("stock", 0)) for loc in locations if loc.get("location", "").strip())
            primary_location = locations[0].get("location", "") if locations else ""
        else:
            # 兼容旧模式
            total_stock = req.total_stock
            primary_location = req.location or ""
            locations = [{"location": primary_location, "stock": total_stock}] if primary_location and total_stock > 0 else []

        # 绑定物资室板块（柜子），自动生成规范存放位置
        cabinet_id = (req.cabinet_id or "").strip()
        cabinet = None
        if cabinet_id:
            cur.execute("SELECT id, room, label FROM cabinets WHERE id=?", (cabinet_id,))
            cabinet = cur.fetchone()
            if not cabinet:
                raise HTTPException(status_code=400, detail="所选板块不存在，请刷新后重试")
            cab_label = f"{cabinet['room']} · {cabinet['label']}"
            primary_location = cab_label
            if locations:
                locations[0]["location"] = cab_label
            else:
                locations = [{"location": cab_label, "stock": total_stock}]

        operator = user.get("real_name", "") or user.get("username", "")
        condition = (req.condition or "正常").strip()
        if condition not in ("全新", "正常", "损坏"):
            condition = "正常"
        cur.execute("""
            INSERT INTO materials (id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image, operator, cabinet_id, remark)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (material_id, req.name, qr_code, req.spec, condition, req.unit, total_stock, total_stock, primary_location, req.image, operator, cabinet_id, (req.remark or "").strip()[:500]))

        # 创建位置记录
        for loc in locations:
            loc_name = loc.get("location", "").strip()
            loc_stock = int(loc.get("stock", 0))
            if loc_name and loc_stock > 0:
                loc_id = str(uuid.uuid4())
                cur.execute("INSERT INTO material_locations (id, material_id, location, stock) VALUES (?, ?, ?, ?)",
                          (loc_id, material_id, loc_name, loc_stock))

        conn.commit()
        return {"id": material_id, "qr_code": qr_code, "message": "物资添加成功"}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"添加失败：{str(e)}")

# ---------- 公开物资查询（无需登录，用于登录页快速领取） ----------
@app.get("/api/public/materials")
def public_list_materials(conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute("""
        SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image
        FROM materials ORDER BY name
    """)
    return [dict(m) for m in cur.fetchall()]

@app.get("/api/public/materials/search")
def public_search_materials(keyword: str = "", conn=Depends(get_db)):
    cur = conn.cursor()
    if keyword:
        cur.execute("""
            SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image
            FROM materials
            WHERE name LIKE ? OR qr_code LIKE ? OR spec LIKE ? OR location LIKE ?
            ORDER BY name
        """, (f"%{keyword}%", f"%{keyword}%", f"%{keyword}%", f"%{keyword}%"))
    else:
        cur.execute("""
            SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image
            FROM materials ORDER BY name
        """)
    return [dict(m) for m in cur.fetchall()]

@app.get("/api/public/materials/by-qr/{qr_code}")
def public_get_material_by_qr(qr_code: str, conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute("""
        SELECT id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image
        FROM materials WHERE qr_code = ?
    """, (qr_code,))
    material = cur.fetchone()
    if not material:
        raise HTTPException(status_code=404, detail="未找到该物资")
    return dict(material)

# 公开查询用户未归还物资（需要账号密码验证）
@app.post("/api/public/my-borrowed")
def public_get_borrowed(req: LoginRequest, conn=Depends(get_db)):
    user = authenticate_user(req.username, req.password, conn)
    if not user:
        raise HTTPException(status_code=401, detail="账号或密码错误")
    cur = conn.cursor()
    cur.execute("""
        SELECT t.id, t.material_id, t.quantity, t.status,
               m.name as material_name, m.spec, m.unit, m.location as material_location
        FROM transactions t
        JOIN materials m ON t.material_id = m.id
        WHERE t.user_id = ? AND t.status = 'active' AND t.type = 'borrow'
        ORDER BY t.borrowed_at DESC
    """, (user["id"],))
    return [dict(r) for r in cur.fetchall()]

# ---------- 图片上传 ----------
@app.post("/api/upload")
async def upload_image(file: UploadFile = File(...), user=Depends(get_current_user)):
    raw = await file.read()
    if len(raw) > IMAGE_UPLOAD_LIMIT:
        raise HTTPException(status_code=413, detail=f"图片大小不能超过{IMAGE_UPLOAD_LIMIT // (1024 * 1024)}MB")
    ext = os.path.splitext(file.filename)[1] or ".jpg"
    return _save_uploaded_image(raw, ext)

# ---------- 领取 ----------
@app.post("/api/borrow")
def borrow_material(req: BorrowRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    if not (req.phone or "").strip():
        raise HTTPException(status_code=400, detail="请填写联系电话")
    try:
        cur = conn.cursor()
        # 从指定位置扣减库存
        if req.location:
            cur.execute("SELECT id, stock FROM material_locations WHERE material_id=? AND location=?", (req.material_id, req.location))
            loc = cur.fetchone()
            if not loc:
                raise HTTPException(status_code=400, detail=f"位置 {req.location} 不存在")
            if loc["stock"] < req.quantity:
                raise HTTPException(status_code=400, detail=f"位置 {req.location} 库存不足")
            cur.execute("UPDATE material_locations SET stock = stock - ? WHERE id=?", (req.quantity, loc["id"]))
        else:
            # 未指定位置，从第一个有库存的位置扣减
            cur.execute("SELECT id, stock, location FROM material_locations WHERE material_id=? AND stock >= ? ORDER BY stock DESC LIMIT 1", (req.material_id, req.quantity))
            loc = cur.fetchone()
            if not loc:
                raise HTTPException(status_code=400, detail="库存不足")
            cur.execute("UPDATE material_locations SET stock = stock - ? WHERE id=?", (req.quantity, loc["id"]))
            req.location = loc["location"]

        # 更新物资库存：消耗品(不归还)同时扣总库存和可用库存，借用只扣可用库存
        if req.need_return:
            cur.execute("""
                UPDATE materials SET available_stock = available_stock - ?
                WHERE id = ? AND available_stock >= ?
            """, (req.quantity, req.material_id, req.quantity))
        else:
            cur.execute("""
                UPDATE materials SET available_stock = available_stock - ?, total_stock = total_stock - ?
                WHERE id = ? AND available_stock >= ? AND total_stock >= ?
            """, (req.quantity, req.quantity, req.material_id, req.quantity, req.quantity))
        if cur.rowcount == 0:
            conn.rollback()
            raise HTTPException(status_code=400, detail="库存不足")

        cur.execute("SELECT name, available_stock, total_stock FROM materials WHERE id = ?", (req.material_id,))
        m = cur.fetchone()

        # 更新操作人
        operator = user.get("real_name", "") or user.get("username", "")
        cur.execute("UPDATE materials SET operator = ? WHERE id = ?", (operator, req.material_id))

        tx_id = str(uuid.uuid4())
        need_return = 1 if req.need_return else 0
        tx_status = 'active' if req.need_return else 'completed'
        returned_at = datetime.now().isoformat() if not req.need_return else None
        cur.execute("""
            INSERT INTO transactions (id, material_id, user_id, type, quantity, status,
                                      activity_name, phone, borrow_image, borrowed_at, borrow_location,
                                      need_return, returned_at)
            VALUES (?, ?, ?, 'borrow', ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (tx_id, req.material_id, user["id"], req.quantity, tx_status,
              req.activity_name, req.phone, req.borrow_image, datetime.now().isoformat(), req.location,
              need_return, returned_at))
        # 所有数据库操作在同一个事务中，一次性提交
        conn.commit()

        # 借出成功后异步发送邮件通知
        user_email = user.get("email", "")
        real_name = user.get("real_name", "") or user.get("username", "")
        send_borrow_notify_async(user_email, real_name, m["name"], req.quantity, req.need_return, req.activity_name)

        msg = f"领取成功！{m['name']} 剩余 {m['available_stock']}"
        if not req.need_return:
            msg = f"领取成功！{m['name']} x{req.quantity} 已标记为「已发放/消耗」，无需归还"
        return {"success": True, "message": msg,
                "material_name": m["name"], "remaining": m["available_stock"],
                "need_return": req.need_return}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"领取失败：{str(e)}")

# ---------- 归还 ----------
@app.post("/api/return")
def return_material(req: ReturnRequest, conn=Depends(get_db), user=Depends(get_current_user)):
    try:
        cur = conn.cursor()
        # 可归还数量 = 未归还(active) + 已发放(need_return=0,可退库)
        cur.execute("""
            SELECT COALESCE(SUM(quantity), 0) FROM transactions
            WHERE material_id = ? AND user_id = ? AND type = 'borrow'
              AND (status = 'active' OR (status = 'completed' AND need_return = 0 AND quantity > 0))
        """, (req.material_id, user["id"]))
        total_returnable = tuple(cur.fetchone())[0]
        if total_returnable <= 0:
            raise HTTPException(status_code=400, detail="你没有该物资的可归还记录")
        if req.quantity > total_returnable:
            raise HTTPException(status_code=400, detail=f"归还数量不能超过可归还数量（{total_returnable}）")

        # 归还到指定位置，不存在则新建
        return_loc = req.return_location.strip() if req.return_location else ""
        if return_loc:
            cur.execute("SELECT id, stock FROM material_locations WHERE material_id=? AND location=?", (req.material_id, return_loc))
            loc = cur.fetchone()
            if loc:
                cur.execute("UPDATE material_locations SET stock = stock + ? WHERE id=?", (req.quantity, loc["id"]))
            else:
                loc_id = str(uuid.uuid4())
                cur.execute("INSERT INTO material_locations (id, material_id, location, stock) VALUES (?, ?, ?, ?)",
                          (loc_id, req.material_id, return_loc, req.quantity))

        cur.execute("UPDATE materials SET available_stock = available_stock + ? WHERE id = ?",
                    (req.quantity, req.material_id))
        cur.execute("SELECT name, available_stock FROM materials WHERE id = ?", (req.material_id,))
        m = cur.fetchone()

        operator = user.get("real_name", "") or user.get("username", "")
        cur.execute("UPDATE materials SET operator = ? WHERE id = ?", (operator, req.material_id))

        # ===== 处理归还记录（支持部分归还 + 归还已发放物资）=====
        remaining = req.quantity
        now = datetime.now().isoformat()

        # 1. 优先处理 active 未归还记录（按借出时间升序）
        cur.execute("""
            SELECT id, quantity FROM transactions
            WHERE material_id = ? AND user_id = ? AND type = 'borrow' AND status = 'active'
            ORDER BY borrowed_at ASC
        """, (req.material_id, user["id"]))
        active_rows = cur.fetchall()
        for row in active_rows:
            if remaining <= 0:
                break
            tx_id, qty = row["id"], row["quantity"]
            if qty <= remaining:
                # 整条归还
                cur.execute("""
                    UPDATE transactions SET status='completed', returned_at=?,
                           return_time=?, return_location=?, return_image=?
                    WHERE id=?
                """, (now, req.return_time, req.return_location, req.return_image, tx_id))
                remaining -= qty
            else:
                # 部分归还：原记录扣减数量，新建一条已归还记录
                cur.execute("UPDATE transactions SET quantity = quantity - ? WHERE id=?", (remaining, tx_id))
                new_id = str(uuid.uuid4())
                cur.execute("""
                    INSERT INTO transactions (id, material_id, user_id, type, quantity, status,
                                              activity_name, phone, borrowed_at, returned_at,
                                              return_time, return_location, return_image, need_return)
                    SELECT ?, material_id, user_id, 'borrow', ?, 'completed',
                           activity_name, phone, borrowed_at, ?,
                           ?, ?, ?, 1
                    FROM transactions WHERE id=?
                """, (new_id, remaining, now, req.return_time, req.return_location, req.return_image, tx_id))
                remaining = 0

        # 2. active 不够时，处理已发放(need_return=0)记录的退库
        issued_touched = []
        issued_returned = 0  # 记录退库数量，用于恢复总库存
        if remaining > 0:
            cur.execute("""
                SELECT id, quantity FROM transactions
                WHERE material_id = ? AND user_id = ? AND type = 'borrow'
                  AND status = 'completed' AND need_return = 0 AND quantity > 0
                ORDER BY borrowed_at ASC
            """, (req.material_id, user["id"]))
            issued_rows = cur.fetchall()
            for row in issued_rows:
                if remaining <= 0:
                    break
                tx_id, qty = row["id"], row["quantity"]
                issued_touched.append(tx_id)
                if qty <= remaining:
                    cur.execute("UPDATE transactions SET quantity = 0 WHERE id=?", (tx_id,))
                    remaining -= qty
                    issued_returned += qty
                else:
                    cur.execute("UPDATE transactions SET quantity = quantity - ? WHERE id=?", (remaining, tx_id))
                    issued_returned += remaining
                    remaining = 0

            # 退库时恢复总库存
            if issued_returned > 0:
                cur.execute("UPDATE materials SET total_stock = total_stock + ? WHERE id=?",
                            (issued_returned, req.material_id))

            # 记录消耗数量到 remark
            if req.consumed_quantity > 0 and issued_touched:
                remark = f"消耗{req.consumed_quantity}个"
                cur.execute("UPDATE transactions SET remark = ? WHERE id = ?", (remark, issued_touched[0]))

        conn.commit()

        return {"success": True, "message": f"归还成功！{m['name']} 当前可领 {m['available_stock']}",
                "material_name": m["name"], "remaining": m["available_stock"]}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"归还失败：{str(e)}")

# ---------- 公开领取（登录信息+领取信息合并提交，无需预先登录） ----------
@app.post("/api/public/borrow")
def public_borrow(req: PublicBorrowRequest, conn=Depends(get_db)):
    # 先验证登录
    user = authenticate_user(req.username, req.password, conn)
    if not user:
        raise HTTPException(status_code=401, detail="账号或密码错误")
    if not (req.phone or "").strip():
        raise HTTPException(status_code=400, detail="请填写联系电话")
    try:
        cur = conn.cursor()
        # 从指定位置扣减库存
        if req.location:
            cur.execute("SELECT id, stock FROM material_locations WHERE material_id=? AND location=?", (req.material_id, req.location))
            loc = cur.fetchone()
            if not loc:
                raise HTTPException(status_code=400, detail=f"位置 {req.location} 不存在")
            if loc["stock"] < req.quantity:
                raise HTTPException(status_code=400, detail=f"位置 {req.location} 库存不足")
            cur.execute("UPDATE material_locations SET stock = stock - ? WHERE id=?", (req.quantity, loc["id"]))
        else:
            cur.execute("SELECT id, stock, location FROM material_locations WHERE material_id=? AND stock >= ? ORDER BY stock DESC LIMIT 1", (req.material_id, req.quantity))
            loc = cur.fetchone()
            if not loc:
                raise HTTPException(status_code=400, detail="库存不足")
            cur.execute("UPDATE material_locations SET stock = stock - ? WHERE id=?", (req.quantity, loc["id"]))
            req.location = loc["location"]

        # 更新物资库存：消耗品(不归还)同时扣总库存和可用库存，借用只扣可用库存
        if req.need_return:
            cur.execute("""
                UPDATE materials SET available_stock = available_stock - ?
                WHERE id = ? AND available_stock >= ?
            """, (req.quantity, req.material_id, req.quantity))
        else:
            cur.execute("""
                UPDATE materials SET available_stock = available_stock - ?, total_stock = total_stock - ?
                WHERE id = ? AND available_stock >= ? AND total_stock >= ?
            """, (req.quantity, req.quantity, req.material_id, req.quantity, req.quantity))
        if cur.rowcount == 0:
            conn.rollback()
            raise HTTPException(status_code=400, detail="库存不足")

        cur.execute("SELECT name, available_stock, total_stock FROM materials WHERE id = ?", (req.material_id,))
        m = cur.fetchone()

        operator = user.get("real_name", "") or user.get("username", "")
        cur.execute("UPDATE materials SET operator = ? WHERE id = ?", (operator, req.material_id))

        tx_id = str(uuid.uuid4())
        need_return = 1 if req.need_return else 0
        tx_status = 'active' if req.need_return else 'completed'
        returned_at = datetime.now().isoformat() if not req.need_return else None
        cur.execute("""
            INSERT INTO transactions (id, material_id, user_id, type, quantity, status,
                                      activity_name, phone, borrow_image, borrowed_at, borrow_location,
                                      need_return, returned_at)
            VALUES (?, ?, ?, 'borrow', ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (tx_id, req.material_id, user["id"], req.quantity, tx_status,
              req.activity_name, req.phone, req.borrow_image, datetime.now().isoformat(), req.location,
              need_return, returned_at))
        # 所有数据库操作在同一个事务中，一次性提交
        conn.commit()

        # 借出成功后异步发送邮件通知
        user_email = user.get("email", "")
        real_name = user.get("real_name", "") or user.get("username", "")
        send_borrow_notify_async(user_email, real_name, m["name"], req.quantity, req.need_return, req.activity_name)

        # 自动生成token返回，方便后续操作
        token = create_access_token({"sub": user["username"], "id": user["id"]})
        msg = f"领取成功！{m['name']} 剩余 {m['available_stock']}"
        if not req.need_return:
            msg = f"领取成功！{m['name']} x{req.quantity} 已标记为「已发放/消耗」，无需归还"
        return {"success": True, "message": msg,
                "material_name": m["name"], "remaining": m["available_stock"],
                "need_return": req.need_return,
                "token": token, "user": {"id": user["id"], "username": user["username"],
                                          "real_name": user["real_name"], "role": user["role"], "phone": user["phone"]}}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"领取失败：{str(e)}")

# ---------- 公开归还（登录信息+归还信息合并提交，无需预先登录） ----------
@app.post("/api/public/return")
def public_return(req: PublicReturnRequest, conn=Depends(get_db)):
    # 先验证登录
    user = authenticate_user(req.username, req.password, conn)
    if not user:
        raise HTTPException(status_code=401, detail="账号或密码错误")
    try:
        cur = conn.cursor()
        # 可归还数量 = 未归还(active) + 已发放(need_return=0,可退库)
        cur.execute("""
            SELECT COALESCE(SUM(quantity), 0) FROM transactions
            WHERE material_id = ? AND user_id = ? AND type = 'borrow'
              AND (status = 'active' OR (status = 'completed' AND need_return = 0 AND quantity > 0))
        """, (req.material_id, user["id"]))
        total_returnable = tuple(cur.fetchone())[0]
        if total_returnable <= 0:
            raise HTTPException(status_code=400, detail="你没有该物资的可归还记录")
        if req.quantity > total_returnable:
            raise HTTPException(status_code=400, detail=f"归还数量不能超过可归还数量（{total_returnable}）")

        # 归还到指定位置，不存在则新建
        return_loc = req.return_location.strip() if req.return_location else ""
        if return_loc:
            cur.execute("SELECT id, stock FROM material_locations WHERE material_id=? AND location=?", (req.material_id, return_loc))
            loc = cur.fetchone()
            if loc:
                cur.execute("UPDATE material_locations SET stock = stock + ? WHERE id=?", (req.quantity, loc["id"]))
            else:
                loc_id = str(uuid.uuid4())
                cur.execute("INSERT INTO material_locations (id, material_id, location, stock) VALUES (?, ?, ?, ?)",
                          (loc_id, req.material_id, return_loc, req.quantity))

        cur.execute("UPDATE materials SET available_stock = available_stock + ? WHERE id = ?",
                    (req.quantity, req.material_id))
        cur.execute("SELECT name, available_stock FROM materials WHERE id = ?", (req.material_id,))
        m = cur.fetchone()

        operator = user.get("real_name", "") or user.get("username", "")
        cur.execute("UPDATE materials SET operator = ? WHERE id = ?", (operator, req.material_id))

        # ===== 处理归还记录（支持部分归还 + 归还已发放物资）=====
        remaining = req.quantity
        now = datetime.now().isoformat()

        cur.execute("""
            SELECT id, quantity FROM transactions
            WHERE material_id = ? AND user_id = ? AND type = 'borrow' AND status = 'active'
            ORDER BY borrowed_at ASC
        """, (req.material_id, user["id"]))
        for row in cur.fetchall():
            if remaining <= 0: break
            tx_id, qty = row["id"], row["quantity"]
            if qty <= remaining:
                cur.execute("""
                    UPDATE transactions SET status='completed', returned_at=?,
                           return_time=?, return_location=?, return_image=?
                    WHERE id=?
                """, (now, req.return_time, req.return_location, req.return_image, tx_id))
                remaining -= qty
            else:
                cur.execute("UPDATE transactions SET quantity = quantity - ? WHERE id=?", (remaining, tx_id))
                new_id = str(uuid.uuid4())
                cur.execute("""
                    INSERT INTO transactions (id, material_id, user_id, type, quantity, status,
                                              activity_name, phone, borrowed_at, returned_at,
                                              return_time, return_location, return_image, need_return)
                    SELECT ?, material_id, user_id, 'borrow', ?, 'completed',
                           activity_name, phone, borrowed_at, ?,
                           ?, ?, ?, 1
                    FROM transactions WHERE id=?
                """, (new_id, remaining, now, req.return_time, req.return_location, req.return_image, tx_id))
                remaining = 0

        if remaining > 0:
            cur.execute("""
                SELECT id, quantity FROM transactions
                WHERE material_id = ? AND user_id = ? AND type = 'borrow'
                  AND status = 'completed' AND need_return = 0 AND quantity > 0
                ORDER BY borrowed_at ASC
            """, (req.material_id, user["id"]))
            issued_returned = 0
            for row in cur.fetchall():
                if remaining <= 0: break
                tx_id, qty = row["id"], row["quantity"]
                if qty <= remaining:
                    cur.execute("UPDATE transactions SET quantity = 0 WHERE id=?", (tx_id,))
                    remaining -= qty
                    issued_returned += qty
                else:
                    cur.execute("UPDATE transactions SET quantity = quantity - ? WHERE id=?", (remaining, tx_id))
                    issued_returned += remaining
                    remaining = 0
            # 退库时恢复总库存
            if issued_returned > 0:
                cur.execute("UPDATE materials SET total_stock = total_stock + ? WHERE id=?",
                            (issued_returned, req.material_id))

        conn.commit()

        token = create_access_token({"sub": user["username"], "id": user["id"]})
        return {"success": True, "message": f"归还成功！{m['name']} 当前可领 {m['available_stock']}",
                "material_name": m["name"], "remaining": m["available_stock"],
                "token": token, "user": {"id": user["id"], "username": user["username"],
                                          "real_name": user["real_name"], "role": user["role"], "phone": user["phone"]}}
    except HTTPException:
        raise
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"归还失败：{str(e)}")

# ---------- 我的记录 ----------
@app.get("/api/my-transactions")
def my_transactions(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT t.id, t.material_id, t.quantity, t.status, t.activity_name, t.phone, t.borrow_image,
               t.return_time, t.return_location, t.return_image, t.borrowed_at, t.returned_at,
               t.need_return, t.remark,
               m.name as material_name, m.spec, m.unit, m.image as material_image, m.location as material_location
        FROM transactions t
        JOIN materials m ON t.material_id = m.id
        WHERE t.user_id = ?
        ORDER BY t.borrowed_at DESC LIMIT 200
    """, (user["id"],))
    return [dict(r) for r in cur.fetchall()]

@app.get("/api/materials/{material_id}/my-borrowed")
def my_borrowed_of_material(material_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT COALESCE(SUM(quantity), 0) FROM transactions
        WHERE material_id = ? AND user_id = ? AND status = 'active' AND type = 'borrow'
    """, (material_id, user["id"]))
    return {"borrowed_quantity": tuple(cur.fetchone())[0]}

# ---------- 管理员：所有记录 ----------
@app.get("/api/transactions")
def all_transactions(conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以查看所有记录")
    cur = conn.cursor()
    cur.execute("""
        SELECT t.id, t.quantity, t.status, t.activity_name, t.phone, t.borrow_image,
               t.return_time, t.return_location, t.return_image, t.borrowed_at, t.returned_at,
               t.need_return, t.remark,
               m.name as material_name, m.spec, m.unit,
               u.real_name as user_name, u.role as user_role
        FROM transactions t
        JOIN materials m ON t.material_id = m.id
        JOIN users u ON t.user_id = u.id
        ORDER BY t.borrowed_at DESC LIMIT 500
    """)
    return [dict(r) for r in cur.fetchall()]

# ---------- 编辑物资 ----------
@app.put("/api/materials/{material_id}")
def update_material(material_id: str, req: MaterialUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以编辑物资")
    cur = conn.cursor()
    cur.execute("SELECT * FROM materials WHERE id=?", (material_id,))
    material = cur.fetchone()
    if not material:
        raise HTTPException(status_code=404, detail="物资不存在")
    
    updates = []
    params = []
    
    if req.name is not None:
        if not req.name.strip():
            raise HTTPException(status_code=400, detail="物资名称不能为空")
        updates.append("name=?")
        params.append(req.name.strip())
    
    if req.spec is not None:
        updates.append("spec=?")
        params.append(req.spec)

    if req.condition is not None:
        condition = req.condition.strip()
        if condition not in ("全新", "正常", "损坏"):
            condition = "正常"
        updates.append("condition=?")
        params.append(condition)
    
    if req.unit is not None:
        updates.append("unit=?")
        params.append(req.unit)
    
    if req.location is not None:
        updates.append("location=?")
        params.append(req.location)

    if req.cabinet_id is not None:
        cid = (req.cabinet_id or "").strip()
        if cid:
            cur.execute("SELECT id, room, label FROM cabinets WHERE id=?", (cid,))
            cab = cur.fetchone()
            if not cab:
                raise HTTPException(status_code=400, detail="所选板块不存在，请刷新后重试")
            updates.append("cabinet_id=?")
            params.append(cid)
            cab_label = f"{cab['room']} · {cab['label']}"
            updates.append("location=?")
            params.append(cab_label)
            cur.execute("""
                UPDATE material_locations SET location=?
                WHERE material_id=? AND id=(SELECT id FROM material_locations WHERE material_id=? ORDER BY created_at LIMIT 1)
            """, (cab_label, material_id, material_id))
        else:
            updates.append("cabinet_id=?")
            params.append("")

    if req.qr_code is not None:
        new_qr = req.qr_code.strip()
        if not new_qr:
            raise HTTPException(status_code=400, detail="物资编号不能为空")
        # 检查编号是否已被其他物资使用
        cur.execute("SELECT id FROM materials WHERE qr_code=? AND id != ?", (new_qr, material_id))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail=f"编号 {new_qr} 已被其他物资使用")
        updates.append("qr_code=?")
        params.append(new_qr)

    if req.image is not None:
        updates.append("image=?")
        params.append(req.image)

    if req.remark is not None:
        updates.append("remark=?")
        params.append((req.remark or "").strip()[:500])
    
    if req.total_stock is not None:
        if req.total_stock < 0:
            raise HTTPException(status_code=400, detail="库存数量不能为负数")
        old_total = material["total_stock"]
        old_available = material["available_stock"]
        diff = req.total_stock - old_total
        new_available = old_available + diff
        if new_available < 0:
            raise HTTPException(status_code=400, detail=f"库存调整后可用库存将为负数（当前可用{old_available}，最多可减少到{old_available}）")
        updates.append("total_stock=?")
        params.append(req.total_stock)
        updates.append("available_stock=?")
        params.append(new_available)
    
    if updates:
        params.append(material_id)
        cur.execute(f"UPDATE materials SET {', '.join(updates)} WHERE id=?", params)
        conn.commit()

    if req.image is not None and (material["image"] or "") != (req.image or "") and material["image"]:
        _auto_quarantine_urls([material["image"]], conn, "换物资图片后换下来的旧图")
    return {"success": True, "message": "物资更新成功"}

# ---------- 删除物资 ----------
@app.delete("/api/materials/{material_id}")
def delete_material(material_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除物资")
    cur = conn.cursor()
    # 检查是否有未归还的领用
    cur.execute("SELECT COALESCE(SUM(quantity),0) FROM transactions WHERE material_id=? AND status='active'", (material_id,))
    if tuple(cur.fetchone())[0] > 0:
        raise HTTPException(status_code=400, detail="该物资还有未归还的领用记录，无法删除")
    old_urls = [material_image[0]] if (material_image := cur.execute("SELECT image FROM materials WHERE id=?", (material_id,)).fetchone()) and material_image[0] else []
    for r in cur.execute("SELECT borrow_image, return_image FROM transactions WHERE material_id=?", (material_id,)).fetchall():
        old_urls.extend([v for v in r if v])
    cur.execute("DELETE FROM materials WHERE id=?", (material_id,))
    cur.execute("DELETE FROM material_locations WHERE material_id=?", (material_id,))
    cur.execute("DELETE FROM transactions WHERE material_id=?", (material_id,))
    conn.commit()
    _auto_quarantine_urls(old_urls, conn, "删除物资后不再使用的图片")
    return {"success": True, "message": "物资已删除"}

# ---------- 批量删除物资 ----------
@app.post("/api/materials/batch-delete")
def batch_delete_materials(req: dict, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除物资")
    ids = req.get("ids", [])
    if not ids:
        raise HTTPException(status_code=400, detail="请选择要删除的物资")
    cur = conn.cursor()
    deleted = 0
    skipped = []
    removed_urls = []
    for mid in ids:
        cur.execute("SELECT COALESCE(SUM(quantity),0) FROM transactions WHERE material_id=? AND status='active'", (mid,))
        if tuple(cur.fetchone())[0] > 0:
            skipped.append(mid)
            continue
        img_row = cur.execute("SELECT image FROM materials WHERE id=?", (mid,)).fetchone()
        if img_row and img_row[0]:
            removed_urls.append(img_row[0])
        for rr in cur.execute("SELECT borrow_image, return_image FROM transactions WHERE material_id=?", (mid,)).fetchall():
            removed_urls.extend([v for v in rr if v])
        cur.execute("DELETE FROM materials WHERE id=?", (mid,))
        cur.execute("DELETE FROM material_locations WHERE material_id=?", (mid,))
        cur.execute("DELETE FROM transactions WHERE material_id=?", (mid,))
        deleted += 1
    conn.commit()
    if removed_urls:
        _auto_quarantine_urls(removed_urls, conn, "批量删除物资后不再使用的图片")
    msg = f"成功删除 {deleted} 条"
    if skipped:
        msg += f"，{len(skipped)} 条因有未归还记录跳过"
    return {"success": True, "message": msg, "deleted": deleted, "skipped": len(skipped)}

# ---------- 更新物资图片 ----------
@app.post("/api/materials/{material_id}/image")
def update_material_image(material_id: str, file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以修改物资图片")
    raw = file.file.read()
    if len(raw) > IMAGE_UPLOAD_LIMIT:
        raise HTTPException(status_code=413, detail=f"图片大小不能超过{IMAGE_UPLOAD_LIMIT // (1024 * 1024)}MB")
    ext = os.path.splitext(file.filename)[1] or ".jpg"
    saved = _save_uploaded_image(raw, ext)
    cur = conn.cursor()
    old_row = cur.execute("SELECT image FROM materials WHERE id=?", (material_id,)).fetchone()
    if not old_row:
        raise HTTPException(status_code=404, detail="物资不存在")
    cur.execute("UPDATE materials SET image=? WHERE id=?", (saved["url"], material_id))
    conn.commit()
    if old_row["image"] and old_row["image"] != saved["url"]:
        _auto_quarantine_urls([old_row["image"]], conn, "直接换图后换下来的旧图")
    return {"success": True, "message": "图片更新成功", "image": saved["url"], "thumb_url": saved["thumb_url"]}

# ---------- 数据治理、孤儿巡检、安全备份恢复与文件回收区 ----------
_FILE_OP_LOCK = threading.RLock()
TRASH_RETENTION_DAYS = 30  # 回收站保留30天（原7天太短，误搬的图片容易被彻底清掉）
ORPHAN_GRACE_HOURS = 24
MAX_RESTORE_DB_SIZE = 2 * 1024 * 1024 * 1024  # 2GB，流式落临时文件，不整库读进内存
_URL_PATH_RE = re.compile(r"(?:/static/uploads|/uploads)/([A-Za-z0-9_\-./%]+)")


DATA_OWNER_USERNAME = "zhouxinyue"  # 仅“周新越”本人的管理员账号可使用文件与备份管理


def _require_admin(user):
    if not user or user.get("role") != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以执行数据管理操作")


def _require_data_owner(user):
    if not user or user.get("role") != "admin" or user.get("username") != DATA_OWNER_USERNAME:
        raise HTTPException(status_code=403, detail="只有周新越本人的管理员账号才能查看或操作文件与备份管理")


def _skill_dir_path():
    return globals().get("SKILL_DIR") or os.path.join(DATABASE_DIR_ABS, "skills")


def _managed_roots():
    """文件根白名单：所有隔离、还原、删除都只允许发生在这些目录内。"""
    roots = [
        ("uploads", os.path.realpath(UPLOAD_DIR), "主图片文件夹（含小图和活动附件）"),
    ]
    legacy = os.path.realpath(LEGACY_UPLOAD_DIR)
    if legacy != roots[0][1]:
        roots.append(("legacy_uploads", legacy, "以前的老图片文件夹（static/uploads）"))
    skills = os.path.realpath(_skill_dir_path())
    if skills not in [r[1] for r in roots]:
        roots.append(("skills", skills, "技能文档文件夹"))
    return roots


def _managed_root_map():
    return {k: (p, label) for k, p, label in _managed_roots()}


def _display_path(p):
    try:
        return os.path.relpath(p, PROJECT_ROOT).replace("\\", "/")
    except ValueError:
        return os.path.abspath(p)


def _safe_join(root, rel):
    rel = str(rel or "").replace("\\", "/").lstrip("/")
    candidate = os.path.realpath(os.path.abspath(os.path.join(root, rel)))
    root_real = os.path.realpath(os.path.abspath(root))
    if os.path.commonpath([candidate, root_real]) != root_real:
        raise ValueError("非法文件路径")
    return candidate


def _extract_upload_urls(value):
    """从字符串、字典、JSON 数组中递归提取本系统上传链接。"""
    found = []
    if isinstance(value, str):
        txt = value.strip()
        if not txt:
            return found
        if (txt.startswith("[") or txt.startswith("{")) and ("uploads" in txt):
            try:
                return _extract_upload_urls(json.loads(txt))
            except Exception:
                pass
        for m in _URL_PATH_RE.finditer(txt):
            found.append(m.group(0))
        if txt.startswith("/uploads/") or txt.startswith("/static/uploads/"):
            found.append(txt.split("?", 1)[0].split("#", 1)[0])
    elif isinstance(value, dict):
        for v in value.values():
            found.extend(_extract_upload_urls(v))
    elif isinstance(value, (list, tuple, set)):
        for v in value:
            found.extend(_extract_upload_urls(v))
    return found


def _upload_url_to_files(url):
    """URL 映射到所有上传目录（新 data/uploads、老 static/uploads、根目录 uploads）下的可能磁盘路径，防止误清理。"""
    try:
        clean = unquote(urlsplit(str(url)).path)
    except Exception:
        return []
    rel = ''
    if '/uploads/' in clean:
        rel = clean.split('/uploads/', 1)[1]
    elif '/static/uploads/' in clean:
        rel = clean.split('/static/uploads/', 1)[1]
    if not rel:
        return []
    out = []
    for root in (UPLOAD_DIR, LEGACY_UPLOAD_DIR, ROOT_UPLOAD_DIR):
        try:
            out.append(_safe_join(root, rel))
            norm_rel = rel.replace("\\", "/")
            if not norm_rel.startswith("thumbs/") and "/" not in norm_rel:
                stem = os.path.splitext(os.path.basename(rel))[0]
                out.append(os.path.join(root, "thumbs", stem + "_thumb.jpg"))
        except ValueError:
            continue
    return out


def _collect_referenced_files(conn):
    """全库文本字段扫描 + 技能文件 stored_name：宁可多保留，不可误删。"""
    refs = set()
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()]
    for t in tables:
        qt = '"' + str(t).replace('"', '""') + '"'
        cols = conn.execute(f"PRAGMA table_info({qt})").fetchall()
        text_cols = []
        for c in cols:
            ctype = (c[2] or "").upper()
            if any(k in ctype for k in ("TEXT", "CHAR", "CLOB")) or not ctype:
                text_cols.append('"' + c[1].replace('"', '""') + '"')
        if not text_cols:
            continue
        cur = conn.execute(f"SELECT {', '.join(text_cols)} FROM {qt}")
        while True:
            rows = cur.fetchmany(500)
            if not rows:
                break
            for row in rows:
                for v in row:
                    if isinstance(v, str) and ("uploads/" in v):
                        for u in _extract_upload_urls(v):
                            for p in _upload_url_to_files(u):
                                refs.add(os.path.normcase(os.path.realpath(p)))
    try:
        for r in conn.execute("SELECT stored_name FROM skill_files WHERE COALESCE(stored_name,'')<>''").fetchall():
            refs.add(os.path.normcase(os.path.realpath(os.path.join(_skill_dir_path(), r[0]))))
    except Exception:
        pass
    return refs


def _scan_managed_files(conn, min_age_hours=ORPHAN_GRACE_HOURS):
    refs = _collect_referenced_files(conn)
    now = time.time()
    root_map = _managed_root_map()
    files = []
    for root_key, root_path, _label in _managed_roots():
        if not os.path.isdir(root_path):
            continue
        for dp, dns, fns in os.walk(root_path):
            dns[:] = [d for d in dns if not os.path.islink(os.path.join(dp, d))]
            for fn in fns:
                full = os.path.realpath(os.path.join(dp, fn))
                if os.path.commonpath([full, root_path]) != root_path:
                    continue
                try:
                    st = os.stat(full)
                except OSError:
                    continue
                rel = os.path.relpath(full, root_path).replace("\\", "/")
                if root_key == "uploads":
                    if rel.startswith("activities/"):
                        bucket = "uploads_activities"
                    elif rel.startswith("thumbs/"):
                        bucket = "uploads_thumbs"
                    else:
                        bucket = "uploads_root"
                elif root_key == "legacy_uploads":
                    bucket = "legacy_uploads"
                else:
                    bucket = "skills"
                referenced = os.path.normcase(full) in refs
                age_hours = max(0.0, (now - st.st_mtime) / 3600.0)
                files.append({
                    "root_key": root_key, "rel_path": rel, "full_path": full,
                    "bucket": bucket, "size": st.st_size, "mtime": st.st_mtime,
                    "age_hours": age_hours, "referenced": referenced,
                    "cleanable": (not referenced and age_hours >= min_age_hours),
                    "protected_recent": (not referenced and age_hours < min_age_hours),
                })
    # 供体检汇总展示
    for f in files:
        f.pop("full_path", None)
    return files


BUCKET_META = [
    ("uploads_root", "主图片文件夹", "平时上传的物资图片大多直接放在这里"),
    ("uploads_thumbs", "列表小图", "为了让列表打开更快而自动生成的小图"),
    ("uploads_activities", "活动附件文件夹", "活动上传的压缩包、表格、文档等"),
    ("legacy_uploads", "以前的老图片文件夹", "旧版本留下的图片文件夹（static/uploads）"),
    ("skills", "技能文档文件夹", "技能分享板块上传的文档"),
]


# 关系巡检不依赖数据库是否声明 FK：旧表也能查。表不存在时自动跳过（后续就业表建好即自动纳入）。
ORPHAN_RELATION_RULES = [
    ("early_students", "class_id", "early_classes", "id", "学生名册里挂的班级", "去「早自习 · 班级管理」看看这个班是不是已经删了"),
    ("early_reports", "class_id", "early_classes", "id", "早自习上报里挂的班级", "确认是不是删班后留下的历史上报记录"),
    ("users", "class_id", "early_classes", "id", "学委账号绑定的班级", "去「学委账号」重新绑定班级或解除绑定"),
    ("materials", "cabinet_id", "cabinets", "id", "物资选择的柜子", "编辑这个物资，重新选柜子或清空柜号"),
    ("material_locations", "material_id", "materials", "id", "库位记录对应的物资", "物资已经删了留下的库位，可点上方「清理多余库位」"),
    ("transactions", "material_id", "materials", "id", "借用记录对应的物资", "这是历史借用凭证，先人工核对，不要直接删"),
    ("transactions", "user_id", "users", "id", "借用记录对应的人", "涉及历史凭证，先核对再处理"),
    ("sessions", "user_id", "users", "id", "登录状态对应的账号", "可点上方「清理已退出账号的登录」安全删除"),
    ("attendance", "activity_id", "activities", "id", "考勤记录对应的活动", "去活动中心核对这场活动是否已经删除"),
    ("activity_plans", "activity_id", "activities", "id", "活动计划对应的活动", "核对对应活动现在的状态"),
    ("emp_submissions", "user_id", "users", "id", "就业材料对应的上传人", "以后做就业板块时建议把离职人员账号改为停用，不直接删号"),
    ("emp_images", "submission_id", "emp_submissions", "id", "就业截图对应的材料", "核对这条截图对应的主材料是否还在"),
    ("emp_links", "submission_id", "emp_submissions", "id", "就业链接对应的材料", "核对这条链接对应的主材料是否还在"),
]


def _table_names(conn):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}


def _scan_orphan_relations(conn):
    existing = _table_names(conn)
    items = []
    for child, ccol, parent, pcol, label, advice in ORPHAN_RELATION_RULES:
        if child not in existing or parent not in existing:
            continue
        pks = [r[1] for r in conn.execute(f'PRAGMA table_info("{child}")').fetchall() if r[5]]
        pk = pks[0] if pks else "rowid"
        base_sql = (
            f'FROM "{child}" c LEFT JOIN "{parent}" p ON c."{ccol}" = p."{pcol}" '
            f'WHERE COALESCE(CAST(c."{ccol}" AS TEXT), \'\') <> \'\' AND p."{pcol}" IS NULL'
        )
        cnt = conn.execute(f"SELECT COUNT(*) {base_sql}").fetchone()[0]
        samples = []
        if cnt:
            for r in conn.execute(f'SELECT CAST(c."{pk}" AS TEXT), CAST(c."{ccol}" AS TEXT) {base_sql} LIMIT 5').fetchall():
                samples.append({"record_id": r[0], "ref_value": r[1]})
        items.append({
            "key": f"{child}.{ccol}->{parent}.{pcol}", "child_table": child, "parent_table": parent,
            "label": label, "count": cnt, "samples": samples, "advice": advice,
        })
    fk_rows = [list(r) for r in conn.execute("PRAGMA foreign_key_check").fetchall()]
    return {
        "relations": items,
        "business_orphan_count": sum(x["count"] for x in items),
        "declared_fk_violation_count": len(fk_rows),
        "declared_fk_samples": [{"table": r[0], "rowid": r[1], "parent_table": r[2]} for r in fk_rows[:20]],
        "checked_relation_rules": len(items),
    }


def _list_trash_batches():
    os.makedirs(FILE_TRASH_DIR, exist_ok=True)
    batches = []
    for name in os.listdir(FILE_TRASH_DIR):
        bp = os.path.join(FILE_TRASH_DIR, name)
        mp = os.path.join(bp, "manifest.json")
        if not os.path.isdir(bp) or not os.path.isfile(mp) or not re.match(r"^[0-9A-Za-z_\-]+$", name):
            continue
        try:
            with io.open(mp, "r", encoding="utf-8") as f:
                m = json.load(f)
            entries = m.get("entries", [])
            batches.append({
                "batch_id": name, "created_at": m.get("created_at", ""),
                "created_ts": m.get("created_ts", 0), "reason": m.get("reason", "手动放进回收站的文件"),
                "file_count": len(entries), "size_bytes": sum(e.get("size", 0) for e in entries),
            })
        except Exception:
            continue
    batches.sort(key=lambda x: x["created_ts"], reverse=True)
    return batches


def _write_trash_manifest(batch_dir, manifest):
    mp = os.path.join(batch_dir, "manifest.json")
    tmp = mp + ".tmp"
    with io.open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(json.dumps(manifest, ensure_ascii=False, indent=2))
    os.replace(tmp, mp)


def _purge_expired_trash_locked():
    cutoff = time.time() - TRASH_RETENTION_DAYS * 86400
    for b in _list_trash_batches():
        if b["created_ts"] and b["created_ts"] < cutoff:
            bp = os.path.realpath(os.path.join(FILE_TRASH_DIR, b["batch_id"]))
            if os.path.commonpath([bp, os.path.realpath(FILE_TRASH_DIR)]) == os.path.realpath(FILE_TRASH_DIR):
                shutil.rmtree(bp, ignore_errors=True)


def _quarantine_abs_files(abs_paths, reason, conn, min_age_hours=0):
    """把不再被数据库引用的文件移入回收区，不直接删除；返回统计。"""
    candidates = {}
    root_map = _managed_root_map()
    for p in abs_paths:
        if not p:
            continue
        rp = os.path.realpath(os.path.abspath(p))
        for rk, (rroot, _label) in root_map.items():
            if os.path.commonpath([rp, rroot]) == rroot and rp != rroot:
                rel = os.path.relpath(rp, rroot).replace("\\", "/")
                candidates[(rk, rel)] = (rp, rel)
                break
    stats = {"moved": 0, "bytes": 0, "skipped": 0, "batch_id": ""}
    if not candidates:
        return stats
    with _FILE_OP_LOCK:
        _purge_expired_trash_locked()
        refs = _collect_referenced_files(conn)
        now = time.time()
        verified = []
        for key, (full, rel) in candidates.items():
            if not os.path.isfile(full):
                stats["skipped"] += 1
                continue
            if os.path.normcase(full) in refs:
                stats["skipped"] += 1
                continue
            try:
                st = os.stat(full)
            except OSError:
                stats["skipped"] += 1
                continue
            if (now - st.st_mtime) / 3600.0 < min_age_hours:
                stats["skipped"] += 1
                continue
            verified.append((key[0], rel, full, st))
        if not verified:
            return stats
        batch_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + uuid.uuid4().hex[:6]
        batch_dir = os.path.join(FILE_TRASH_DIR, batch_id)
        manifest = {"batch_id": batch_id, "created_at": datetime.now().isoformat(timespec="seconds"),
                    "created_ts": now, "reason": reason, "entries": []}
        for rk, rel, full, st in verified:
            dest = _safe_join(os.path.join(batch_dir, "files", rk), rel)
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            try:
                shutil.move(full, dest)
            except OSError:
                stats["skipped"] += 1
                continue
            manifest["entries"].append({"root_key": rk, "rel_path": rel, "size": st.st_size, "mtime": st.st_mtime})
            stats["moved"] += 1
            stats["bytes"] += st.st_size
        if manifest["entries"]:
            _write_trash_manifest(batch_dir, manifest)
            stats["batch_id"] = batch_id
            # 清理因文件移走留下的空子目录（只限主上传目录内部，根目录保留）
            uploads_root = os.path.realpath(UPLOAD_DIR)
            for sub in ("thumbs", "activities"):
                sp = os.path.join(uploads_root, sub)
                # 非空时 rmdir 自动失败，不会删文件
                try:
                    os.rmdir(sp)
                except OSError:
                    pass
        else:
            shutil.rmtree(batch_dir, ignore_errors=True)
    return stats


def _auto_quarantine_urls(urls, conn, reason):
    paths = []
    for u in urls or []:
        paths.extend(_upload_url_to_files(u))
    if not paths:
        return {"moved": 0, "bytes": 0}
    return _quarantine_abs_files(paths, reason, conn, min_age_hours=0)


def _extract_files_urls(files_json):
    try:
        obj = json.loads(files_json) if isinstance(files_json, str) and files_json else (files_json or [])
    except Exception:
        obj = []
    return _extract_upload_urls(obj)


def _snapshot_database_to(dst_path):
    """用 SQLite Online Backup API 生成一致性快照，包含 WAL 中已提交事务。"""
    os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
    src_uri = "file:" + os.path.abspath(DATABASE_FILE).replace("\\", "/") + "?mode=ro"
    src = sqlite3.connect(src_uri, uri=True, timeout=30)
    dst = sqlite3.connect(dst_path, timeout=30)
    try:
        src.backup(dst, pages=1000, sleep=0.05)
        dst.execute("PRAGMA journal_mode=DELETE")
        ok = dst.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise RuntimeError(f"备份完整性检查未通过：{ok}")
    finally:
        dst.close()
        src.close()


def _cleanup_temp_tree(path):
    try:
        shutil.rmtree(path, ignore_errors=True)
    except Exception:
        pass


@app.get("/api/backup")
def backup_database(include_files: bool = Query(False), user=Depends(get_current_user)):
    """默认下载一致性数据库快照；include_files=true 时下载数据库+图片/附件完整包。"""
    _require_data_owner(user)
    if not os.path.exists(DATABASE_FILE):
        raise HTTPException(status_code=404, detail="数据库文件不存在")
    tmp_dir = tempfile.mkdtemp(prefix="material_backup_")
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    try:
        snap_path = os.path.join(tmp_dir, "material.db")
        _snapshot_database_to(snap_path)
        if not include_files:
            fname = f"台账数据备份_{stamp}.db"
            return FileResponse(snap_path, media_type="application/octet-stream", filename=fname,
                                background=BackgroundTask(_cleanup_temp_tree, tmp_dir))

        zip_path = os.path.join(tmp_dir, "full_backup.zip")
        manifest = {
            "format_version": 1, "created_at": datetime.now().isoformat(timespec="seconds"),
            "app_version": VERSION, "database_entry": "material.db",
            "note": "数据库台账备份文件为 material.db；上传文件在 data/uploads、data/skills、static/uploads 目录。",
        }
        seen_names = {"material.db", "manifest.json"}
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6, allowZip64=True) as zf:
            zf.write(snap_path, "material.db")
            for root_key, root_path, _label in _managed_roots():
                if not os.path.isdir(root_path):
                    continue
                arc_prefix = {"uploads": "data/uploads", "skills": "data/skills", "legacy_uploads": "static/uploads"}.get(root_key, root_key)
                for dp, dns, fns in os.walk(root_path):
                    dns[:] = [d for d in dns if not os.path.islink(os.path.join(dp, d))]
                    for fn in fns:
                        full = os.path.join(dp, fn)
                        rel = os.path.relpath(full, root_path).replace("\\", "/")
                        arc = f"{arc_prefix}/{rel}"
                        if arc not in seen_names and os.path.isfile(full):
                            seen_names.add(arc)
                            zf.write(full, arc)
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        fname = f"完整资料备份_{stamp}.zip"
        return FileResponse(zip_path, media_type="application/zip", filename=fname,
                            background=BackgroundTask(_cleanup_temp_tree, tmp_dir))
    except HTTPException:
        _cleanup_temp_tree(tmp_dir)
        raise
    except Exception as e:
        _cleanup_temp_tree(tmp_dir)
        raise HTTPException(status_code=500, detail=f"备份生成失败：{str(e)}")


def _stream_upload_to_temp(file, dst_path, limit_bytes):
    total = 0
    with open(dst_path, "wb") as out:
        while True:
            chunk = file.file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > limit_bytes:
                raise HTTPException(status_code=413, detail="上传的备份文件过大")
            out.write(chunk)
    return total


def _validate_restore_candidate(db_path):
    with open(db_path, "rb") as f:
        if not f.read(16).startswith(b"SQLite format 3"):
            raise HTTPException(status_code=400, detail="文件不是有效的 SQLite 数据库")
    c = sqlite3.connect(db_path)
    try:
        ok = c.execute("PRAGMA integrity_check").fetchone()[0]
        if ok != "ok":
            raise HTTPException(status_code=400, detail=f"备份库完整性检查失败：{ok}")
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if not {"users", "materials", "config"}.issubset(tables):
            raise HTTPException(status_code=400, detail="备份库缺少核心表（users/materials/config），不是本系统的数据库")
        fk_bad = len(c.execute("PRAGMA foreign_key_check").fetchall())
        if fk_bad:
            raise HTTPException(status_code=400, detail=f"备份库存在 {fk_bad} 条外键违规记录，已拒绝恢复")
        c.execute("PRAGMA journal_mode=DELETE")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"备份库无法读取：{str(e)}")
    finally:
        c.close()


@app.post("/api/restore")
def restore_database(file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
    """安全恢复：先释放本请求连接、验证备份、留恢复前快照，再独占换库并原子替换。"""
    _require_data_owner(user)
    fname = (file.filename or "").lower()
    if not (fname.endswith(".db") or fname.endswith(".zip")):
        raise HTTPException(status_code=400, detail="请上传系统下载的 .db 台账备份或 .zip 完整备份文件")

    tmp_dir = tempfile.mkdtemp(prefix="material_restore_")
    uploaded_path = os.path.join(tmp_dir, "uploaded" + (".zip" if fname.endswith(".zip") else ".db"))
    candidate_db = os.path.join(tmp_dir, "candidate.db")
    try:
        _stream_upload_to_temp(file, uploaded_path, MAX_RESTORE_DB_SIZE)
        is_zip = fname.endswith(".zip")
        if is_zip:
            with zipfile.ZipFile(uploaded_path, "r") as zf:
                infos = [i for i in zf.infolist() if i.filename == "material.db" and not i.is_dir()]
                if not infos:
                    raise HTTPException(status_code=400, detail="zip 包根目录中未找到 material.db（请使用本系统下载的完整备份包）")
                if infos[0].file_size > MAX_RESTORE_DB_SIZE:
                    raise HTTPException(status_code=413, detail="备份包内数据库超过 2GB")
                with zf.open(infos[0], "r") as src, open(candidate_db, "wb") as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
        else:
            shutil.copy2(uploaded_path, candidate_db)
        _validate_restore_candidate(candidate_db)
        # 预检空间：恢复前保险快照 + 暂存库 + 原库至少约 3 倍候选库体积
        candidate_size = os.path.getsize(candidate_db)
        free_now = shutil.disk_usage(DATABASE_DIR_ABS).free
        if free_now < candidate_size * 3 + 64 * 1024 * 1024:
            raise HTTPException(status_code=507, detail="磁盘剩余空间不足，无法安全完成备份与换库，请先清理空间")

        # 关键：本请求 conn 与 get_current_user 共用同一条连接，必须先主动释放，否则会等待自己。
        _release_request_db_connection(conn)
        os.makedirs(BACKUP_DIR, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safety_path = os.path.join(BACKUP_DIR, f"pre_restore_{stamp}.db")

        with _db_maintenance_guard(timeout=120):
            _snapshot_database_to(safety_path)
            staged = os.path.abspath(DATABASE_FILE) + ".restore_staged"
            if os.path.exists(staged):
                os.remove(staged)
            shutil.copy2(candidate_db, staged)
            for suffix in ("-wal", "-shm"):
                side = os.path.abspath(DATABASE_FILE) + suffix
                if os.path.exists(side):
                    os.remove(side)
            try:
                os.replace(staged, os.path.abspath(DATABASE_FILE))
                chk = sqlite3.connect(os.path.abspath(DATABASE_FILE), timeout=30)
                try:
                    ok = chk.execute("PRAGMA quick_check").fetchone()[0]
                    chk.execute("PRAGMA journal_mode=WAL")
                    if ok != "ok":
                        raise RuntimeError(ok)
                finally:
                    chk.close()
            except Exception:
                if os.path.exists(staged):
                    os.remove(staged)
                # 换回前自动回滚到恢复前快照
                rb_src = sqlite3.connect(safety_path)
                rb_dst = sqlite3.connect(os.path.abspath(DATABASE_FILE))
                try:
                    rb_src.backup(rb_dst)
                finally:
                    rb_dst.close()
                    rb_src.close()
                raise

        note = "（压缩包里的旧图片没有覆盖服务器上的新图片；如需找回旧文件请到回收站还原）" if is_zip else ""
        return {"success": True, "message": "数据库已安全恢复并通过完整性检查" + note,
                "pre_restore_backup": os.path.basename(safety_path)}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"恢复失败：{str(e)}")
    finally:
        _cleanup_temp_tree(tmp_dir)


@app.get("/api/admin/data-health")
def admin_data_health(conn=Depends(get_db), user=Depends(get_current_user)):
    _require_data_owner(user)
    rows = _scan_managed_files(conn)
    summaries = []
    for key, label, desc in BUCKET_META:
        sub = [r for r in rows if r["bucket"] == key]
        summaries.append({
            "key": key, "label": label, "desc": desc,
            "path": (_display_path(UPLOAD_DIR).rstrip("/") + ({"uploads_root": "", "uploads_thumbs": "/thumbs", "uploads_activities": "/activities"}.get(key, ""))) if key.startswith("uploads") else (_display_path(LEGACY_UPLOAD_DIR) if key == "legacy_uploads" else os.path.basename(DATABASE_DIR_ABS) + "/skills"),
            "file_count": len(sub), "size_bytes": sum(r["size"] for r in sub),
            "cleanable_count": sum(1 for r in sub if r["cleanable"]),
            "cleanable_bytes": sum(r["size"] for r in sub if r["cleanable"]),
            "protected_recent_count": sum(1 for r in sub if r["protected_recent"]),
        })
    cleanable = [r for r in rows if r["cleanable"]]
    cleanable.sort(key=lambda r: -r["size"])
    recent_unref = [r for r in rows if r["protected_recent"]]
    samples = []
    for r in cleanable[:60]:
        root_label = _managed_root_map().get(r["root_key"], ("", r["root_key"]))[1]
        samples.append({
            "root_key": r["root_key"], "rel_path": r["rel_path"],
            "label": f"{root_label} / {r['rel_path']}", "size_bytes": r["size"],
            "age_days": round(r["age_hours"] / 24.0, 1), "modified": datetime.fromtimestamp(r["mtime"]).strftime("%Y-%m-%d %H:%M"),
        })

    db_bytes = os.path.getsize(DATABASE_FILE) if os.path.exists(DATABASE_FILE) else 0
    wal_path = os.path.abspath(DATABASE_FILE) + "-wal"
    wal_bytes = os.path.getsize(wal_path) if os.path.exists(wal_path) else 0
    du = shutil.disk_usage(DATABASE_DIR_ABS)
    fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    jm = conn.execute("PRAGMA journal_mode").fetchone()[0]
    quick = conn.execute("PRAGMA quick_check").fetchone()[0]
    page_count = conn.execute("PRAGMA page_count").fetchone()[0]
    freelist = conn.execute("PRAGMA freelist_count").fetchone()[0]
    tcount = len(_table_names(conn) - {"sqlite_sequence"})
    trash = _list_trash_batches()
    orphans = _scan_orphan_relations(conn)
    return {
        "checked_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "db": {"size_bytes": db_bytes, "wal_bytes": wal_bytes, "journal_mode": jm, "foreign_keys": int(fk),
               "quick_check": quick, "business_table_count": tcount, "free_page_ratio": round(freelist / page_count * 100, 1) if page_count else 0},
        "disk": {"total_bytes": du.total, "used_bytes": du.used, "free_bytes": du.free,
                 "used_percent": round(du.used / du.total * 100, 1) if du.total else 0},
        "paths": {"database": os.path.basename(DATABASE_DIR_ABS) + "/" + os.path.basename(DATABASE_FILE),
                  "uploads": os.path.basename(os.path.dirname(UPLOAD_DIR.rstrip("\\/"))) + "/uploads",
                  "legacy_uploads": "static/uploads", "skills": os.path.basename(DATABASE_DIR_ABS) + "/skills",
                  "trash": os.path.basename(DATABASE_DIR_ABS) + "/file_trash"},
        "buckets": summaries,
        "totals": {
            "managed_files": len(rows), "managed_bytes": sum(r["size"] for r in rows),
            "cleanable_count": len(cleanable), "cleanable_bytes": sum(r["size"] for r in cleanable),
            "protected_recent_count": len(recent_unref), "protected_recent_bytes": sum(r["size"] for r in recent_unref),
            "trash_batches": len(trash), "trash_files": sum(b["file_count"] for b in trash),
            "trash_bytes": sum(b["size_bytes"] for b in trash),
            "orphan_sessions": next((x["count"] for x in orphans["relations"] if x["child_table"] == "sessions" and x["key"].startswith("sessions.user_id")), 0),
            "orphan_locations": next((x["count"] for x in orphans["relations"] if x["key"] == "material_locations.material_id->materials.id"), 0),
        },
        "cleanable_samples": samples, "trash": trash, "orphans": orphans,
        "policy": {"grace_hours": ORPHAN_GRACE_HOURS, "trash_days": TRASH_RETENTION_DAYS},
    }


@app.post("/api/admin/storage/quarantine")
def admin_storage_quarantine(req: dict = Body(default={}), conn=Depends(get_db), user=Depends(get_current_user)):
    _require_data_owner(user)
    if not isinstance(req, dict):
        raise HTTPException(status_code=400, detail="参数错误")
    move_all = bool(req.get("all", False))
    wanted = set()
    if not move_all:
        for it in req.get("items", [])[:500]:
            if isinstance(it, dict) and it.get("root_key") and it.get("rel_path"):
                wanted.add((str(it["root_key"]), str(it["rel_path"])))
    if not move_all and not wanted:
        raise HTTPException(status_code=400, detail="请先勾选要清理的文件")

    # 统一按 root_key/rel_path 从全量文件定位真实路径，绝不直接拼接客户端传来的任意路径
    rows = _scan_managed_files(conn)
    selected_abs = []
    for r in rows:
        if not r["cleanable"]:
            continue
        if move_all or (r["root_key"], r["rel_path"]) in wanted:
            root_path = _managed_root_map()[r["root_key"]][0]
            selected_abs.append(_safe_join(root_path, r["rel_path"]))
    st = _quarantine_abs_files(selected_abs, "在文件与备份页手动清理的旧文件", conn, min_age_hours=ORPHAN_GRACE_HOURS)
    return {"success": True, **st, "message": f"已把 {st['moved']} 个旧文件放进回收站（约 {round(st['bytes']/1024/1024,2)} MB），{TRASH_RETENTION_DAYS} 天内可以还原"}


def _valid_batch_dir(batch_id):
    if not re.match(r"^[0-9]{8}_[0-9]{6}_[0-9a-f]{6}$", str(batch_id or "")):
        raise HTTPException(status_code=400, detail="无效的回收批次编号")
    bp = os.path.realpath(os.path.join(FILE_TRASH_DIR, str(batch_id)))
    if os.path.commonpath([bp, os.path.realpath(FILE_TRASH_DIR)]) != os.path.realpath(FILE_TRASH_DIR) or not os.path.isdir(bp):
        raise HTTPException(status_code=404, detail="回收批次不存在")
    return bp


@app.post("/api/admin/storage/trash/restore")
def admin_trash_restore(req: dict = Body(...), user=Depends(get_current_user)):
    _require_data_owner(user)
    bp = _valid_batch_dir(req.get("batch_id") if isinstance(req, dict) else None)
    with _FILE_OP_LOCK:
        mp = os.path.join(bp, "manifest.json")
        try:
            with io.open(mp, "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception:
            raise HTTPException(status_code=400, detail="回收批次清单损坏")
        remaining, restored = [], 0
        root_map = _managed_root_map()
        for e in manifest.get("entries", []):
            rk, rel = e.get("root_key"), e.get("rel_path")
            if rk not in root_map:
                remaining.append(e)
                continue
            try:
                src = _safe_join(os.path.join(bp, "files", rk), rel)
                dst = _safe_join(root_map[rk][0], rel)
            except Exception:
                remaining.append(e)
                continue
            if os.path.exists(dst) or not os.path.isfile(src):
                remaining.append(e)
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.move(src, dst)
            restored += 1
        manifest["entries"] = remaining
        if remaining:
            _write_trash_manifest(bp, manifest)
        else:
            shutil.rmtree(bp, ignore_errors=True)
    return {"success": True, "restored": restored, "remaining": len(remaining), "message": f"已还原 {restored} 个文件" + (f"，{len(remaining)} 个因原位置已有同名文件跳过" if remaining else "")}


@app.post("/api/admin/storage/trash/purge")
def admin_trash_purge(req: dict = Body(...), user=Depends(get_current_user)):
    _require_data_owner(user)
    bp = _valid_batch_dir(req.get("batch_id") if isinstance(req, dict) else None)
    with _FILE_OP_LOCK:
        size = 0
        for dp, _dn, fns in os.walk(bp):
            for fn in fns:
                try:
                    size += os.path.getsize(os.path.join(dp, fn))
                except OSError:
                    pass
        shutil.rmtree(bp)
    return {"success": True, "freed_bytes": size, "message": "这一批文件已永久删除"}


@app.post("/api/admin/data-health/clean-orphan-locations")
def admin_clean_orphan_locations(conn=Depends(get_db), user=Depends(get_current_user)):
    _require_data_owner(user)
    cur = conn.cursor()
    cur.execute("DELETE FROM material_locations WHERE COALESCE(material_id,'')='' OR material_id NOT IN (SELECT id FROM materials)")
    n = cur.rowcount
    conn.commit()
    return {"success": True, "deleted": n, "message": f"已清理 {n} 条无主存放位置记录"}


@app.post("/api/admin/data-health/clean-orphan-sessions")
def admin_clean_orphan_sessions(conn=Depends(get_db), user=Depends(get_current_user)):
    _require_data_owner(user)
    cur = conn.cursor()
    cur.execute("DELETE FROM sessions WHERE COALESCE(user_id,'')='' OR user_id NOT IN (SELECT id FROM users)")
    n = cur.rowcount
    conn.commit()
    return {"success": True, "deleted": n, "message": f"已清理 {n} 条失效登录状态"}


# ---------- 从 Excel 导入物资 ----------
@app.post("/api/materials/import")
def import_materials(file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以导入物资")

    if not file.filename.endswith(('.xlsx', '.xls')):
        raise HTTPException(status_code=400, detail="请上传 Excel 文件（.xlsx 格式）")

    try:
        contents = file.file.read()
        wb = openpyxl.load_workbook(BytesIO(contents))
        ws = wb.active

        # 读取表头，确认列顺序
        headers = [cell.value for cell in ws[1]]
        # 找到各列的索引（支持中文表头）
        col_map = {}
        for idx, h in enumerate(headers):
            if h and ("名称" in str(h) or "物资" in str(h)):
                col_map["name"] = idx
            elif h and "规格" in str(h):
                col_map["spec"] = idx
            elif h and ("情况" in str(h) or "状态" in str(h)):
                col_map["condition"] = idx
            elif h and "单位" in str(h):
                col_map["unit"] = idx
            elif h and ("库存" in str(h) or "数量" in str(h)):
                col_map["stock"] = idx
            elif h and ("位置" in str(h) or "存放" in str(h)):
                col_map["location"] = idx

        if "name" not in col_map:
            raise HTTPException(status_code=400, detail="Excel 表头必须包含「物资名称」列")

        cur = conn.cursor()
        operator = user.get("real_name", "") or user.get("username", "")
        added_count = 0
        updated_count = 0
        error_rows = []

        for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
            try:
                name = row[col_map["name"]]
                if not name or str(name).strip() == "":
                    continue
                name = str(name).strip()
                spec = str(row[col_map.get("spec", -1)]).strip() if col_map.get("spec") is not None and row[col_map["spec"]] else ""
                unit = str(row[col_map.get("unit", -1)]).strip() if col_map.get("unit") is not None and row[col_map["unit"]] else "个"
                stock = int(row[col_map.get("stock", -1)]) if col_map.get("stock") is not None and row[col_map["stock"]] else 0
                location = str(row[col_map.get("location", -1)]).strip() if col_map.get("location") is not None and row[col_map["location"]] else ""
                condition = str(row[col_map.get("condition", -1)]).strip() if col_map.get("condition") is not None and row[col_map["condition"]] else "正常"
                if condition not in ("全新", "正常", "损坏"):
                    condition = "正常"

                # 检查物资是否已存在
                cur.execute("SELECT id, total_stock, available_stock FROM materials WHERE name = ?", (name,))
                existing = cur.fetchone()

                if existing:
                    # 更新已有物资：累加库存
                    new_total = existing["total_stock"] + stock
                    new_available = existing["available_stock"] + stock
                    cur.execute("""
                        UPDATE materials SET spec=?, condition=?, unit=?, total_stock=?, available_stock=?, location=?, operator=?
                        WHERE id=?
                    """, (spec, condition, unit, new_total, new_available, location, operator, existing["id"]))
                    updated_count += 1
                else:
                    # 新增物资
                    material_id = str(uuid.uuid4())
                    cur.execute("SELECT COUNT(*) FROM materials")
                    count = tuple(cur.fetchone())[0]
                    qr_code = f"MAT-{count + 1:06d}"
                    cur.execute("""
                        INSERT INTO materials (id, name, qr_code, spec, condition, unit, total_stock, available_stock, location, image, operator)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, (material_id, name, qr_code, spec, condition, unit, stock, stock, location, "", operator))
                    added_count += 1
            except Exception as e:
                error_rows.append({"row": row_idx, "error": str(e)})

        conn.commit()
        return {
            "success": True,
            "message": f"导入完成：新增 {added_count} 条，更新 {updated_count} 条",
            "added": added_count,
            "updated": updated_count,
            "errors": error_rows
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"导入失败：{str(e)}")

# ---------- 删除记录 ----------
@app.delete("/api/transactions/{tx_id}")
def delete_transaction(tx_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除记录")
    cur = conn.cursor()
    cur.execute("DELETE FROM transactions WHERE id=?", (tx_id,))
    conn.commit()
    return {"success": True, "message": "记录已删除"}

# ---------- 数据大屏统计 ----------
@app.get("/api/stats/overview")
def stats_overview(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()

    # 物资总数
    cur.execute("SELECT COUNT(*) as cnt, COALESCE(SUM(total_stock),0) as total, COALESCE(SUM(available_stock),0) as available FROM materials")
    m = cur.fetchone()
    material_count = m["cnt"]
    total_stock = m["total"]
    available_stock = m["available"]
    borrowed_stock = total_stock - available_stock

    # 领取总数
    cur.execute("SELECT COUNT(*) as cnt, COALESCE(SUM(quantity),0) as total FROM transactions WHERE type='borrow'")
    b = cur.fetchone()
    borrow_count = b["cnt"]
    borrow_total = b["total"]

    # 归还总数
    cur.execute("SELECT COUNT(*) as cnt, COALESCE(SUM(quantity),0) as total FROM transactions WHERE type='borrow' AND status='completed'")
    r = cur.fetchone()
    return_count = r["cnt"]
    return_total = r["total"]

    # 存放位置分布
    cur.execute("""
        SELECT COALESCE(NULLIF(location,''),'未分类') as loc, COUNT(*) as cnt
        FROM materials GROUP BY location ORDER BY cnt DESC
    """)
    location_dist = [dict(row) for row in cur.fetchall()]

    # 库存状态分布（充足/偏低/为零）
    cur.execute("SELECT COUNT(*) as cnt FROM materials WHERE available_stock > 5")
    stock_ok = cur.fetchone()["cnt"]
    cur.execute("SELECT COUNT(*) as cnt FROM materials WHERE available_stock > 0 AND available_stock <= 5")
    stock_low = cur.fetchone()["cnt"]
    cur.execute("SELECT COUNT(*) as cnt FROM materials WHERE available_stock = 0")
    stock_out = cur.fetchone()["cnt"]

    # 最近7天领取趋势
    trend = []
    for i in range(6, -1, -1):
        date = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        cur.execute("""
            SELECT COALESCE(SUM(quantity),0) as total FROM transactions
            WHERE type='borrow' AND DATE(borrowed_at) = ?
        """, (date,))
        trend.append({"date": date[5:], "count": cur.fetchone()["total"]})

    # ===== 全板块统计（活动/文档/考勤/用户） =====
    # 活动规划
    cur.execute("SELECT COUNT(*) as cnt FROM activity_plans")
    plan_total = cur.fetchone()["cnt"]
    cur.execute("SELECT COUNT(*) as cnt FROM activity_plans WHERE status='planned'")
    plan_planned = cur.fetchone()["cnt"]
    cur.execute("SELECT COUNT(*) as cnt FROM activity_plans WHERE status='confirmed'")
    plan_confirmed = cur.fetchone()["cnt"]
    cur.execute("SELECT COUNT(*) as cnt FROM activity_plans WHERE status='done'")
    plan_done = cur.fetchone()["cnt"]
    # 活动记录
    cur.execute("SELECT COUNT(*) as cnt FROM activities")
    activity_count = cur.fetchone()["cnt"]
    # 技能文档
    cur.execute("SELECT COUNT(*) as cnt FROM skill_files")
    skill_count = cur.fetchone()["cnt"]
    # 考勤
    cur.execute("SELECT COUNT(*) as cnt FROM attendance")
    attendance_count = cur.fetchone()["cnt"]
    # 用户
    cur.execute("SELECT COUNT(*) as cnt FROM users WHERE status='approved'")
    user_active = cur.fetchone()["cnt"]
    cur.execute("SELECT COUNT(*) as cnt FROM users WHERE role='admin'")
    user_admin = cur.fetchone()["cnt"]
    # 各部门人数分布
    cur.execute("""
        SELECT COALESCE(NULLIF(department,''),'未分配') as dept, COUNT(*) as cnt
        FROM users WHERE status='approved'
        GROUP BY department ORDER BY cnt DESC
    """)
    dept_dist = [dict(row) for row in cur.fetchall()]

    # 学委 / 学生会分开统计（小程序「成员分布」分板块展示）
    cur.execute("SELECT COUNT(*) AS n FROM users WHERE status='approved' AND role='class_admin'")
    tutor_count = cur.fetchone()["n"]
    cur.execute("SELECT COUNT(*) AS n FROM users WHERE status='approved' AND role IN ('admin','user')")
    member_count = cur.fetchone()["n"]
    try:
        cur.execute("SELECT COUNT(*) AS n FROM early_classes")
        class_total = cur.fetchone()["n"]
        cur.execute("""
            SELECT COUNT(DISTINCT class_id) AS n FROM users
            WHERE status='approved' AND role IN ('class_admin','admin') AND COALESCE(class_id,'') != ''
        """)
        class_covered = cur.fetchone()["n"]
        cur.execute("""
            SELECT COALESCE(NULLIF(c.grade,''),'未标注年级') AS grade, COUNT(*) AS cnt
            FROM users u JOIN early_classes c ON u.class_id = c.id
            WHERE u.status='approved' AND u.role='class_admin'
            GROUP BY c.grade ORDER BY c.grade DESC
        """)
        tutor_dist = [dict(r) for r in cur.fetchall()]
    except Exception:
        class_total = 0
        class_covered = 0
        tutor_dist = []
    cur.execute("""
        SELECT COALESCE(NULLIF(department,''),'未分配') AS dept, COUNT(*) AS cnt
        FROM users WHERE status='approved' AND role IN ('admin','user')
        GROUP BY department ORDER BY cnt DESC
    """)
    member_dept_dist = [dict(row) for row in cur.fetchall()]

    return {
        "material_count": material_count,
        "total_stock": total_stock,
        "available_stock": available_stock,
        "borrowed_stock": borrowed_stock,
        "borrow_count": borrow_count,
        "borrow_total": borrow_total,
        "return_count": return_count,
        "return_total": return_total,
        "location_dist": location_dist,
        "stock_status": {"ok": stock_ok, "low": stock_low, "out": stock_out},
        "borrow_trend": trend,
        "activity_plans": {"total": plan_total, "planned": plan_planned, "confirmed": plan_confirmed, "done": plan_done},
        "activity_count": activity_count,
        "skill_count": skill_count,
        "attendance_count": attendance_count,
        "users": {"active": user_active, "admin": user_admin,
                  "tutor": tutor_count, "member": member_count},
        "dept_dist": dept_dist,
        "member_dept_dist": member_dept_dist,
        "tutor_stat": {"classes": class_total, "covered": class_covered,
                       "missing": max(0, class_total - class_covered)},
        "tutor_dist": tutor_dist,
    }

# ==================== 活动记录 ====================
class ActivityCreate(BaseModel):
    title: str
    start_time: str = ""
    location: str = ""
    organizer: str = ""
    description: str = ""
    folder_link: str = ""
    files: list = []
    status: str = "planned"
    extra_fields: dict = {}

class ActivityUpdate(BaseModel):
    title: Optional[str] = None
    start_time: Optional[str] = None
    location: Optional[str] = None
    organizer: Optional[str] = None
    description: Optional[str] = None
    folder_link: Optional[str] = None
    files: Optional[list] = None
    status: Optional[str] = None
    extra_fields: Optional[dict] = None

@app.get("/api/activities")
def list_activities(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT a.*, u.real_name as creator_name, u.department as creator_dept, p.department as plan_dept
        FROM activities a
        LEFT JOIN users u ON a.creator_id = u.id
        LEFT JOIN activity_plans p ON p.activity_id = a.id
        ORDER BY a.start_time DESC
    """)
    result = []
    for a in cur.fetchall():
        item = dict(a)
        item["extra_fields"] = json.loads(item["extra_fields"]) if item.get("extra_fields") else {}
        item["dept_owner"] = (item.get("plan_dept") or item.get("creator_dept") or "")
        result.append(item)
    return result

# ---------- 活动记录一键导出（只导出文字信息，不含上传的附件文件） ----------
ACT_STATUS_CN = {"planned": "规划中", "confirmed": "已确定", "completed": "已完成", "done": "已完成"}

@app.get("/api/activities/export")
def export_activities(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT a.*, u.real_name as creator_name, u.department as creator_dept, p.department as plan_dept
        FROM activities a
        LEFT JOIN users u ON a.creator_id = u.id
        LEFT JOIN activity_plans p ON p.activity_id = a.id
        ORDER BY a.start_time DESC, a.created_at DESC
    """)
    acts = cur.fetchall()

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "活动记录"
    headers = ["序号", "活动名称", "活动时间", "活动地点", "组织部门", "活动说明",
               "状态", "自定义字段", "附件数量", "创建人", "创建时间"]
    head_fill = openpyxl.styles.PatternFill(start_color="667EEA", end_color="667EEA", fill_type="solid")
    head_font = openpyxl.styles.Font(bold=True, color="FFFFFF", size=11)
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = head_fill
        cell.font = head_font
        cell.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")

    for idx, a in enumerate(acts, 1):
        row = idx + 1
        try:
            extra = json.loads(a["extra_fields"]) if a["extra_fields"] else {}
        except Exception:
            extra = {}
        extra_txt = "；".join(f"{k}：{'' if v is None else v}" for k, v in extra.items()) if extra else ""
        try:
            files = json.loads(a["files"]) if a["files"] else []
        except Exception:
            files = []
        dept = a["plan_dept"] or a["organizer"] or a["creator_dept"] or ""
        vals = [idx, a["title"] or "", (a["start_time"] or "")[:10], a["location"] or "",
                dept, a["description"] or "",
                ACT_STATUS_CN.get((a["status"] or "").strip(), a["status"] or ""),
                extra_txt, len(files), a["creator_name"] or "", (a["created_at"] or "")[:19]]
        for col, v in enumerate(vals, 1):
            ws.cell(row=row, column=col, value=v)

    for col, width in enumerate([6, 28, 13, 20, 14, 42, 9, 26, 9, 12, 19], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = width
    ws.freeze_panes = "A2"
    for r in range(2, len(acts) + 2):
        ws.cell(row=r, column=6).alignment = openpyxl.styles.Alignment(wrap_text=True, vertical="top")

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    filename = f"活动记录_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=activities.xlsx; filename*=UTF-8''{quote(filename)}"}
    )

@app.get("/api/activities/{activity_id}")
def get_activity(activity_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT a.*, u.real_name as creator_name, u.department as creator_dept, p.department as plan_dept
        FROM activities a
        LEFT JOIN users u ON a.creator_id = u.id
        LEFT JOIN activity_plans p ON p.activity_id = a.id
        WHERE a.id = ?
    """, (activity_id,))
    activity = cur.fetchone()
    if not activity:
        raise HTTPException(status_code=404, detail="活动不存在")
    result = dict(activity)
    result["extra_fields"] = json.loads(result["extra_fields"]) if result.get("extra_fields") else {}
    result["dept_owner"] = (result.get("plan_dept") or result.get("creator_dept") or "")
    return result

@app.post("/api/activities")
def create_activity(req: ActivityCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    activity_id = str(uuid.uuid4())
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO activities (id, title, start_time, location, organizer, description, folder_link, files, status, creator_id, extra_fields)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (activity_id, req.title, req.start_time, req.location, req.organizer,
          req.description, req.folder_link, json.dumps(req.files, ensure_ascii=False), req.status, user["id"],
          json.dumps(req.extra_fields, ensure_ascii=False)))
    conn.commit()
    return {"success": True, "message": "活动创建成功", "id": activity_id}

@app.put("/api/activities/{activity_id}")
def update_activity(activity_id: str, req: ActivityUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT a.files as old_files, a.id, a.creator_id, p.department as plan_dept, u.department as creator_dept
        FROM activities a
        LEFT JOIN activity_plans p ON p.activity_id = a.id
        LEFT JOIN users u ON a.creator_id = u.id
        WHERE a.id = ?
    """, (activity_id,))
    act_row = cur.fetchone()
    if not act_row:
        raise HTTPException(status_code=404, detail="活动不存在")
    dept_owner = (act_row["plan_dept"] or act_row["creator_dept"] or "")
    if user["role"] != "admin" and act_row["creator_id"] != user["id"] \
            and (not dept_owner or not user.get("department") or user["department"] != dept_owner):
        raise HTTPException(status_code=403, detail="只有管理员或创建部门可以修改该活动")
    updates = []
    params = []
    if req.title is not None:
        updates.append("title=?"); params.append(req.title)
    if req.start_time is not None:
        updates.append("start_time=?"); params.append(req.start_time)
    if req.location is not None:
        updates.append("location=?"); params.append(req.location)
    if req.organizer is not None:
        updates.append("organizer=?"); params.append(req.organizer)
    if req.description is not None:
        updates.append("description=?"); params.append(req.description)
    if req.folder_link is not None:
        updates.append("folder_link=?"); params.append(req.folder_link)
    if req.files is not None:
        updates.append("files=?"); params.append(json.dumps(req.files, ensure_ascii=False))
    if req.status is not None:
        updates.append("status=?"); params.append(req.status)
    if req.extra_fields is not None:
        updates.append("extra_fields=?"); params.append(json.dumps(req.extra_fields, ensure_ascii=False))
    removed_file_urls = []
    if req.files is not None and act_row["old_files"]:
        old_set = set(_extract_files_urls(act_row["old_files"]))
        new_set = set(_extract_files_urls(req.files))
        removed_file_urls = list(old_set - new_set)
    if updates:
        params.append(activity_id)
        cur.execute(f"UPDATE activities SET {', '.join(updates)} WHERE id=?", params)
        conn.commit()
    if removed_file_urls:
        _auto_quarantine_urls(removed_file_urls, conn, "从活动里移除后不再使用的附件")
    return {"success": True, "message": "活动更新成功"}

@app.delete("/api/activities/{activity_id}")
def delete_activity(activity_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT a.id, a.creator_id, p.department as plan_dept, u.department as creator_dept
        FROM activities a
        LEFT JOIN activity_plans p ON p.activity_id = a.id
        LEFT JOIN users u ON a.creator_id = u.id
        WHERE a.id = ?
    """, (activity_id,))
    act_row = cur.fetchone()
    if not act_row:
        raise HTTPException(status_code=404, detail="活动不存在")
    dept_owner = (act_row["plan_dept"] or act_row["creator_dept"] or "")
    if user["role"] != "admin" and act_row["creator_id"] != user["id"] \
            and (not dept_owner or not user.get("department") or user["department"] != dept_owner):
        raise HTTPException(status_code=403, detail="只有管理员或创建部门可以删除该活动")
    # 联动删除：如果该活动记录来源于某个活动规划，同步删除对应规划
    cur.execute("SELECT plan_id FROM activities WHERE id=?", (activity_id,))
    row = cur.fetchone()
    linked_plan_id = (row["plan_id"] if row and row["plan_id"] else "")
    act_files_row = cur.execute("SELECT files FROM activities WHERE id=?", (activity_id,)).fetchone()
    removed_urls = _extract_files_urls(act_files_row["files"] if act_files_row else "")
    cur.execute("DELETE FROM activities WHERE id=?", (activity_id,))
    if linked_plan_id:
        cur.execute("DELETE FROM activity_plans WHERE id=?", (linked_plan_id,))
    conn.commit()
    _auto_quarantine_urls(removed_urls, conn, "删除活动后不再使用的附件")
    return {"success": True, "message": "活动已删除（已同步删除对应活动规划）" if linked_plan_id else "活动已删除"}

# 活动文件上传（上限500MB，流式写入，支持大文件）
@app.post("/api/activities/upload")
async def upload_activity_file(file: UploadFile = File(...), user=Depends(get_current_user)):
    if not file.filename:
        raise HTTPException(status_code=400, detail="请选择文件")
    # 确保上传目录存在
    upload_dir = os.path.join(UPLOAD_DIR, "activities")
    os.makedirs(upload_dir, exist_ok=True)
    # 生成唯一文件名
    ext = os.path.splitext(file.filename)[1]
    unique_name = f"{uuid.uuid4()}{ext}"
    file_path = os.path.join(upload_dir, unique_name)
    size = 0
    try:
        with open(file_path, "wb") as f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_SIZE:
                    raise HTTPException(status_code=413, detail=f"文件大小不能超过{MAX_UPLOAD_SIZE // (1024 * 1024)}MB")
                f.write(chunk)
    except HTTPException:
        if os.path.exists(file_path):
            os.remove(file_path)
        raise
    except Exception:
        if os.path.exists(file_path):
            os.remove(file_path)
        raise
    # 返回可访问的URL
    file_url = f"/uploads/activities/{unique_name}"
    return {"success": True, "url": file_url, "filename": file.filename, "size": size}

# ==================== 活动规划（部门时间线） ====================
class ActivityPlanCreate(BaseModel):
    title: str
    department: str = ""
    plan_date: str = ""
    location: str = ""
    description: str = ""
    status: str = "planned"
    plan_type: str = "activity"  # activity=活动, meeting=例会

class ActivityPlanUpdate(BaseModel):
    title: Optional[str] = None
    department: Optional[str] = None
    plan_date: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    plan_type: Optional[str] = None
    status: Optional[str] = None

@app.get("/api/activity-plans")
def list_activity_plans(department: str = "", conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    if department:
        cur.execute("""
            SELECT p.*, u.real_name as creator_name
            FROM activity_plans p
            LEFT JOIN users u ON p.creator_id = u.id
            WHERE p.department = ?
            ORDER BY p.plan_date ASC, p.created_at ASC
        """, (department,))
    else:
        cur.execute("""
            SELECT p.*, u.real_name as creator_name
            FROM activity_plans p
            LEFT JOIN users u ON p.creator_id = u.id
            ORDER BY p.plan_date ASC, p.created_at ASC
        """)
    return [dict(r) for r in cur.fetchall()]

@app.get("/api/activity-plans/departments")
def list_plan_departments(conn=Depends(get_db), user=Depends(get_current_user)):
    # 人员信息中提供的全部部门（与用户管理的部门列表一致）
    DEPARTMENTS = ["办公室", "学习部", "体育部", "文娱部", "志工部", "宣传部", "马列部",
                   "组织部", "权益部", "社团部", "主席团", "副书记", "教师"]
    cur = conn.cursor()
    cur.execute("SELECT DISTINCT department FROM users WHERE department != '' AND department IS NOT NULL")
    depts = list(DEPARTMENTS)
    for r in cur.fetchall():
        _dep = normalize_department(r["department"])
        if _dep not in depts:
            depts.append(_dep)
    cur.execute("SELECT DISTINCT department FROM activity_plans WHERE department != '' AND department IS NOT NULL")
    for r in cur.fetchall():
        _dep = normalize_department(r["department"])
        if _dep not in depts:
            depts.append(_dep)
    return depts

@app.post("/api/activity-plans")
def create_activity_plan(req: ActivityPlanCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    if not req.title.strip():
        raise HTTPException(status_code=400, detail="请输入活动名称")
    if not req.plan_date.strip():
        raise HTTPException(status_code=400, detail="请选择计划日期")
    plan_id = str(uuid.uuid4())
    plan_type = req.plan_type if req.plan_type in ("activity", "meeting") else "activity"
    # 部门未选择时，自动带出创建人所在部门（管理员可自由选择）
    dept = (req.department or "").strip() or (user.get("department") or "").strip()
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO activity_plans (id, title, department, plan_date, location, description, status, plan_type, creator_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (plan_id, req.title.strip(), dept, req.plan_date.strip(),
          req.location.strip(), req.description.strip(), req.status, plan_type, user["id"]))
    conn.commit()
    return {"success": True, "message": "活动规划已创建", "id": plan_id}

# ---------- 活动规划：导入模板 / 一键导入 ----------
def _plan_date_norm(v):
    """把 Excel 里的日期（datetime / 序列号 / 各种中文写法）统一成 YYYY-MM-DD"""
    import re as _re
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, (int, float)):
        try:
            return (datetime(1899, 12, 30) + timedelta(days=float(v))).strftime("%Y-%m-%d")
        except Exception:
            return ""
    s = str(v).strip()
    if not s:
        return ""
    m = _re.search(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})", s)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
    else:
        m = _re.search(r"(\d{1,2})\s*[-/.月]\s*(\d{1,2})", s)
        if not m:
            return ""
        y, mo, d = datetime.now().year, int(m.group(1)), int(m.group(2))
    try:
        return datetime(y, mo, d).strftime("%Y-%m-%d")
    except Exception:
        return ""


_PLAN_STATUS_IN = {"规划中": "planned", "未开始": "planned", "待定": "planned", "planned": "planned",
                   "已确定": "confirmed", "确定": "confirmed", "confirmed": "confirmed",
                   "已完成": "confirmed", "done": "confirmed", "completed": "confirmed"}

@app.get("/api/activity-plans/template")
def download_plan_template(user=Depends(get_current_user)):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "活动规划导入模板"
    headers = ["活动名称", "活动类型", "所属部门", "计划日期", "活动地点", "状态", "内容说明"]
    head_fill = openpyxl.styles.PatternFill(start_color="667EEA", end_color="667EEA", fill_type="solid")
    head_font = openpyxl.styles.Font(bold=True, color="FFFFFF", size=11)
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.fill = head_fill
        cell.font = head_font
        cell.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")

    sample = ["迎新晚会", "活动", (user.get("department") or "文娱部"), "2026-12-20",
              "学术报告厅", "规划中", "面向全院师生，含节目表演与互动环节"]
    for col, v in enumerate(sample, 1):
        cell = ws.cell(row=2, column=col, value=v)
        cell.font = openpyxl.styles.Font(color="999999", italic=True)

    notes = [
        "【填写说明】",
        "1. 第 1 行为表头，请勿修改或删除",
        "2. 第 2 行为示例，导入前请删除或替换成你的真实内容",
        "3. 活动名称、计划日期为必填；日期支持 2026-12-20 / 2026/12/20 / 2026年12月20日",
        "4. 活动类型填「活动」或「例会」，留空按「活动」处理",
        "5. 状态填「规划中」或「已确定」；要标记完成请导入后在页面上点「完成」，这样才会同步到活动记录",
        "6. 普通账号导入时，所属部门一律按你本人的部门写入（管理员可按表格里的部门导入）",
        "7. 同部门 + 同名称 + 同日期的规划会自动跳过，不会重复导入",
    ]
    for i, note in enumerate(notes):
        cell = ws.cell(row=4 + i, column=1, value=note)
        cell.font = openpyxl.styles.Font(color="E53935", size=10)

    for col, width in enumerate([24, 12, 14, 14, 20, 12, 44], 1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(col)].width = width
    ws.freeze_panes = "A2"

    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename=plan_template.xlsx; filename*=UTF-8''{quote('活动规划导入模板.xlsx')}"}
    )

@app.post("/api/activity-plans/import")
def import_activity_plans(file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
    if not (file.filename or "").lower().endswith((".xlsx", ".xls")):
        raise HTTPException(status_code=400, detail="请上传 Excel 文件（.xlsx 格式）")
    try:
        contents = file.file.read()
        wb = openpyxl.load_workbook(BytesIO(contents), data_only=True)
        ws = wb.active
        headers = [("" if c.value is None else str(c.value)).strip() for c in ws[1]]

        rules = [
            ("title", lambda h: ("名称" in h) or (h in ("活动", "活动名"))),
            ("plan_type", lambda h: "类型" in h),
            ("department", lambda h: "部门" in h),
            ("plan_date", lambda h: ("日期" in h) or ("时间" in h)),
            ("location", lambda h: ("地点" in h) or ("位置" in h) or ("场地" in h)),
            ("status", lambda h: "状态" in h),
            ("description", lambda h: ("说明" in h) or ("内容" in h) or ("描述" in h) or ("备注" in h)),
        ]
        col = {}
        used = set()
        for key, fn in rules:
            for i, h in enumerate(headers):
                if i in used or not h:
                    continue
                if fn(h):
                    col[key] = i
                    used.add(i)
                    break

        if "title" not in col:
            raise HTTPException(status_code=400, detail="表格里没找到「活动名称」列，请用导入模板的表头")
        if "plan_date" not in col:
            raise HTTPException(status_code=400, detail="表格里没找到「计划日期」列，请用导入模板的表头")

        is_admin = user["role"] == "admin"
        my_dept = (user.get("department") or "").strip()
        cur = conn.cursor()
        imported = 0
        skipped = 0
        notes = []
        seen = set()

        for row_idx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
            def cell(key):
                i = col.get(key)
                if i is None or i >= len(row):
                    return ""
                v = row[i]
                return "" if v is None else v

            title = str(cell("title")).strip()
            if not title:
                continue
            if title == "活动名称" or title.startswith("【填写说明"):
                continue

            plan_date = _plan_date_norm(cell("plan_date"))
            if not plan_date:
                notes.append({"row": row_idx, "level": "error",
                              "error": "计划日期没填或格式看不懂（例：2026-12-20），这一行没导入"})
                continue

            ptype_raw = str(cell("plan_type")).strip()
            plan_type = "meeting" if ("例会" in ptype_raw or "会议" in ptype_raw) else "activity"

            dept = str(cell("department")).strip()
            if not is_admin:
                dept = my_dept
            elif not dept:
                dept = my_dept

            status_raw = str(cell("status")).strip()
            status = _PLAN_STATUS_IN.get(status_raw, "planned")

            location = str(cell("location")).strip()
            desc = str(cell("description")).strip()

            key = (dept, title, plan_date)
            if key in seen:
                skipped += 1
                notes.append({"row": row_idx, "level": "skip", "error": "同一份表格里重复，已跳过"})
                continue
            seen.add(key)

            cur.execute("SELECT id FROM activity_plans WHERE title=? AND plan_date=? AND IFNULL(department,'')=?",
                        (title, plan_date, dept))
            if cur.fetchone():
                skipped += 1
                notes.append({"row": row_idx, "level": "skip", "error": "已存在同部门、同名称、同日期的规划，已跳过"})
                continue

            cur.execute("""
                INSERT INTO activity_plans (id, title, department, plan_date, location, description, status, plan_type, creator_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (str(uuid.uuid4()), title, dept, plan_date, location, desc, status, plan_type, user["id"]))
            imported += 1

            if status_raw in ("已完成", "done", "completed"):
                notes.append({"row": row_idx, "level": "warn",
                              "error": "「已完成」按「已确定」导入，请在页面上点「完成」以同步到活动记录"})

        conn.commit()
        msg = f"导入完成：新增 {imported} 条"
        if skipped:
            msg += f"，跳过 {skipped} 条"
        return {"success": True, "message": msg, "imported": imported, "skipped": skipped, "notes": notes}
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"导入失败：{e}")

@app.put("/api/activity-plans/{plan_id}")
def update_activity_plan(plan_id: str, req: ActivityPlanUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("SELECT * FROM activity_plans WHERE id=?", (plan_id,))
    plan = cur.fetchone()
    if not plan:
        raise HTTPException(status_code=404, detail="活动规划不存在")
    if user["role"] != "admin" and plan["creator_id"] != user["id"] \
            and (not plan["department"] or not user.get("department") or user["department"] != plan["department"]):
        raise HTTPException(status_code=403, detail="只有管理员或创建部门可以编辑该活动规划")
    updates = []
    params = []
    if req.title is not None:
        updates.append("title=?"); params.append(req.title.strip())
    if req.department is not None:
        updates.append("department=?"); params.append(req.department.strip())
    if req.plan_date is not None:
        updates.append("plan_date=?"); params.append(req.plan_date.strip())
    if req.location is not None:
        updates.append("location=?"); params.append(req.location.strip())
    if req.description is not None:
        updates.append("description=?"); params.append(req.description.strip())
    if req.status is not None:
        updates.append("status=?"); params.append(req.status)
    if req.plan_type is not None:
        if req.plan_type in ("activity", "meeting"):
            updates.append("plan_type=?"); params.append(req.plan_type)
    if updates:
        params.append(plan_id)
        cur.execute(f"UPDATE activity_plans SET {', '.join(updates)} WHERE id=?", params)
        # 状态从"已完成"改回其他状态：同步删除之前生成的活动记录与考勤记录
        if req.status is not None and plan["status"] == "done" and req.status != "done" \
                and dict(plan).get("synced", 0):
            linked_act_id = dict(plan).get("activity_id", "")
            if linked_act_id:
                cur.execute("DELETE FROM activities WHERE id=?", (linked_act_id,))
                cur.execute("DELETE FROM attendance WHERE activity_id=?", (linked_act_id,))
            cur.execute("UPDATE activity_plans SET synced=0, activity_id=NULL WHERE id=?", (plan_id,))
        conn.commit()
    return {"success": True, "message": "活动规划已更新"}

@app.delete("/api/activity-plans/{plan_id}")
def delete_activity_plan(plan_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("SELECT * FROM activity_plans WHERE id=?", (plan_id,))
    plan = cur.fetchone()
    if not plan:
        raise HTTPException(status_code=404, detail="活动规划不存在")
    if user["role"] != "admin" and plan["creator_id"] != user["id"] \
            and (not plan["department"] or not user.get("department") or user["department"] != plan["department"]):
        raise HTTPException(status_code=403, detail="只有管理员或创建部门可以删除该活动规划")
    # 联动删除：如果该规划已同步生成活动记录与考勤记录，一并同步删除
    linked_act_id = dict(plan).get("activity_id", "")
    cur.execute("DELETE FROM activity_plans WHERE id=?", (plan_id,))
    if linked_act_id:
        cur.execute("DELETE FROM attendance WHERE activity_id=?", (linked_act_id,))
        cur.execute("DELETE FROM activities WHERE id=?", (linked_act_id,))
    conn.commit()
    return {"success": True, "message": "活动规划已删除（已同步删除活动记录和考勤记录）" if linked_act_id else "活动规划已删除"}

class ActivityPlanComplete(BaseModel):
    title: Optional[str] = None
    location: Optional[str] = None
    description: Optional[str] = None
    plan_date: Optional[str] = None
    department: Optional[str] = None

# 活动规划标记完成并同步到活动记录（时间为规划的原始计划日期，可人为修改）
@app.post("/api/activity-plans/{plan_id}/complete")
def complete_activity_plan(plan_id: str, req: ActivityPlanComplete, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("SELECT * FROM activity_plans WHERE id=?", (plan_id,))
    plan = cur.fetchone()
    if not plan:
        raise HTTPException(status_code=404, detail="活动规划不存在")
    if plan["status"] == "done" and dict(plan).get("synced", 0):
        raise HTTPException(status_code=400, detail="该活动已完成并已同步到活动记录，请勿重复操作")
    if user["role"] != "admin" and (not plan["department"] or user["department"] != plan["department"]):
        raise HTTPException(status_code=403, detail="只有管理员或发起部门可以标记活动完成")
    # 确认框可修改的信息（未填写则沿用规划原值）
    title = (req.title or "").strip() or plan["title"]
    location = (req.location.strip() if req.location is not None else (plan["location"] or "")).strip()
    description = (req.description.strip() if req.description is not None else (plan["description"] or "")).strip()
    plan_date = (req.plan_date or "").strip() or plan["plan_date"]
    department = (req.department or "").strip() or (plan["department"] or "")
    # 1. 更新规划状态为已完成，保存修改后的信息，记录关联的活动记录ID
    act_id = str(uuid.uuid4())
    cur.execute("""UPDATE activity_plans SET status='done', title=?, location=?, description=?,
                   plan_date=?, department=?, synced=1, activity_id=? WHERE id=?""",
                (title, location, description, plan_date, department, act_id, plan_id))
    # 2. 生成活动记录，时间为规划本身的计划日期
    cur.execute("""
        INSERT INTO activities (id, title, start_time, location, organizer, description, status, creator_id, plan_id)
        VALUES (?, ?, ?, ?, ?, ?, 'completed', ?, ?)
    """, (act_id, title, plan_date, location, department, description, plan["creator_id"], plan_id))
    # 3. 同步生成考勤记录（活动/例会都会归纳到考勤记录，人员名单可后续在考勤记录中补录）
    plan_type = plan["plan_type"] if "plan_type" in plan.keys() else "activity"
    if plan_type not in ("activity", "meeting"):
        plan_type = "activity"
    att_id = str(uuid.uuid4())
    cur.execute("""
        INSERT INTO attendance (id, title, type, activity_id, date, attendees, absentees, leave, remark, creator_id)
        VALUES (?, ?, ?, ?, ?, '[]', '[]', '[]', ?, ?)
    """, (att_id, title, plan_type, act_id, plan_date,
          f"由活动规划自动同步（{department or '未填部门'} · {plan_date}）",
          plan["creator_id"]))
    conn.commit()
    return {"success": True, "message": "活动已标记完成，已同步到活动记录和考勤记录", "activity_id": act_id}

# ==================== 考勤记录 ====================
class AttendanceCreate(BaseModel):
    title: str
    type: str = "meeting"
    activity_id: Optional[str] = ""
    date: str
    attendees: list = []
    absentees: list = []
    leave: list = []
    remark: str = ""
    extra_fields: dict = {}

class AttendanceUpdate(BaseModel):
    title: Optional[str] = None
    type: Optional[str] = None
    activity_id: Optional[str] = None
    date: Optional[str] = None
    attendees: Optional[list] = None
    absentees: Optional[list] = None
    leave: Optional[list] = None
    remark: Optional[str] = None
    extra_fields: Optional[dict] = None

@app.get("/api/attendance")
def list_attendance(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT a.*, u.real_name as creator_name, act.title as activity_title
        FROM attendance a
        LEFT JOIN users u ON a.creator_id = u.id
        LEFT JOIN activities act ON a.activity_id = act.id
        ORDER BY a.date DESC, a.created_at DESC
    """)
    records = [dict(r) for r in cur.fetchall()]
    # real_name -> department 映射（用于部门参与统计）
    dept_map = {}
    for u in cur.execute("SELECT real_name, department, cohort FROM users").fetchall():
        # 考勤仅针对第三届成员，往届与教师不计入部门统计
        if (u["cohort"] or "") != "第三届":
            continue
        nm = (u["real_name"] or "").strip()
        if nm and nm not in dept_map:
            dept_map[nm] = (u["department"] or "").strip() or "未分组"

    def _names(arr):
        out = []
        for it in arr or []:
            out.append(it.get("name") if isinstance(it, dict) else str(it))
        return out

    # 解析参加、缺席、请假人员以及自定义字段
    for r in records:
        r["attendees"] = json.loads(r["attendees"]) if r["attendees"] else []
        r["absentees"] = json.loads(r["absentees"]) if r["absentees"] else []
        r["leave"] = json.loads(r["leave"]) if r.get("leave") else []
        r["extra_fields"] = json.loads(r["extra_fields"]) if r.get("extra_fields") else {}
        # 按部门聚合参与情况
        att_names, abs_names, lev_names = _names(r["attendees"]), _names(r["absentees"]), _names(r["leave"])
        agg = {}
        for nm in att_names:
            _dept = dept_map.get(nm)
            if not _dept:
                continue  # 往届/教师不计入考勤统计
            d = agg.setdefault(_dept, {"present": 0, "absent": 0, "leave": 0, "absent_names": [], "leave_names": [], "present_names": []})
            d["present"] += 1
            d["present_names"].append(nm)
        for nm in abs_names:
            _dept = dept_map.get(nm)
            if not _dept:
                continue
            d = agg.setdefault(_dept, {"present": 0, "absent": 0, "leave": 0, "absent_names": [], "leave_names": [], "present_names": []})
            d["absent"] += 1
            d["absent_names"].append(nm)
        for nm in lev_names:
            _dept = dept_map.get(nm)
            if not _dept:
                continue
            d = agg.setdefault(_dept, {"present": 0, "absent": 0, "leave": 0, "absent_names": [], "leave_names": [], "present_names": []})
            d["leave"] += 1
            d["leave_names"].append(nm)
        r["dept_stats"] = [dict({"dept": k}, **v) for k, v in agg.items()]
    return records

@app.get("/api/attendance/{attendance_id}")
def get_attendance(attendance_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("""
        SELECT a.*, u.real_name as creator_name, act.title as activity_title
        FROM attendance a
        LEFT JOIN users u ON a.creator_id = u.id
        LEFT JOIN activities act ON a.activity_id = act.id
        WHERE a.id = ?
    """, (attendance_id,))
    record = cur.fetchone()
    if not record:
        raise HTTPException(status_code=404, detail="考勤记录不存在")
    result = dict(record)
    result["attendees"] = json.loads(result["attendees"]) if result["attendees"] else []
    result["absentees"] = json.loads(result["absentees"]) if result["absentees"] else []
    result["leave"] = json.loads(result["leave"]) if result.get("leave") else []
    result["extra_fields"] = json.loads(result["extra_fields"]) if result.get("extra_fields") else {}
    return result

@app.post("/api/attendance")
def create_attendance(req: AttendanceCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    attendance_id = str(uuid.uuid4())
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO attendance (id, title, type, activity_id, date, attendees, absentees, leave, remark, creator_id, extra_fields)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (attendance_id, req.title, req.type, req.activity_id or None, req.date,
          json.dumps(req.attendees, ensure_ascii=False), json.dumps(req.absentees, ensure_ascii=False),
          json.dumps(req.leave, ensure_ascii=False), req.remark, user["id"], json.dumps(req.extra_fields, ensure_ascii=False)))
    conn.commit()
    return {"success": True, "message": "考勤记录创建成功", "id": attendance_id}

@app.put("/api/attendance/{attendance_id}")
def update_attendance(attendance_id: str, req: AttendanceUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("SELECT id FROM attendance WHERE id=?", (attendance_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="考勤记录不存在")
    updates = []
    params = []
    if req.title is not None:
        updates.append("title=?"); params.append(req.title)
    if req.type is not None:
        updates.append("type=?"); params.append(req.type)
    if req.activity_id is not None:
        updates.append("activity_id=?"); params.append(req.activity_id or None)
    if req.date is not None:
        updates.append("date=?"); params.append(req.date)
    if req.attendees is not None:
        updates.append("attendees=?"); params.append(json.dumps(req.attendees, ensure_ascii=False))
    if req.absentees is not None:
        updates.append("absentees=?"); params.append(json.dumps(req.absentees, ensure_ascii=False))
    if req.leave is not None:
        updates.append("leave=?"); params.append(json.dumps(req.leave, ensure_ascii=False))
    if req.remark is not None:
        updates.append("remark=?"); params.append(req.remark)
    if req.extra_fields is not None:
        updates.append("extra_fields=?"); params.append(json.dumps(req.extra_fields, ensure_ascii=False))
    if updates:
        params.append(attendance_id)
        cur.execute(f"UPDATE attendance SET {', '.join(updates)} WHERE id=?", params)
        conn.commit()
    return {"success": True, "message": "考勤记录更新成功"}

@app.delete("/api/attendance/{attendance_id}")
def delete_attendance(attendance_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除考勤记录")
    cur = conn.cursor()
    cur.execute("DELETE FROM attendance WHERE id=?", (attendance_id,))
    conn.commit()
    return {"success": True, "message": "考勤记录已删除"}

# ==================== 自定义字段配置 ====================
@app.get("/api/config/fields/{target}")
def get_custom_fields(target: str, conn=Depends(get_db), user=Depends(get_current_user)):
    """获取考勤或活动的自定义字段列表"""
    if target not in ["attendance", "activity"]:
        raise HTTPException(status_code=400, detail="目标类型错误")
    cur = conn.cursor()
    cur.execute("SELECT value FROM config WHERE key=?", (f"{target}_fields",))
    row = cur.fetchone()
    if row and row[0]:
        return json.loads(row[0])
    return []

@app.post("/api/config/fields/{target}")
def add_custom_field(target: str, req: dict, conn=Depends(get_db), user=Depends(get_current_user)):
    """添加自定义字段"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以添加字段")
    if target not in ["attendance", "activity"]:
        raise HTTPException(status_code=400, detail="目标类型错误")
    field_name = req.get("field_name", "").strip()
    if not field_name:
        raise HTTPException(status_code=400, detail="字段名称不能为空")
    cur = conn.cursor()
    cur.execute("SELECT value FROM config WHERE key=?", (f"{target}_fields",))
    row = cur.fetchone()
    fields = json.loads(row[0]) if row and row[0] else []
    if field_name in fields:
        raise HTTPException(status_code=400, detail="该字段已存在")
    fields.append(field_name)
    cur.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
                (f"{target}_fields", json.dumps(fields, ensure_ascii=False)))
    conn.commit()
    return {"success": True, "message": "字段添加成功", "fields": fields}

@app.delete("/api/config/fields/{target}/{field_name}")
def delete_custom_field(target: str, field_name: str, conn=Depends(get_db), user=Depends(get_current_user)):
    """删除自定义字段"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除字段")
    if target not in ["attendance", "activity"]:
        raise HTTPException(status_code=400, detail="目标类型错误")
    cur = conn.cursor()
    cur.execute("SELECT value FROM config WHERE key=?", (f"{target}_fields",))
    row = cur.fetchone()
    fields = json.loads(row[0]) if row and row[0] else []
    if field_name not in fields:
        raise HTTPException(status_code=404, detail="字段不存在")
    fields.remove(field_name)
    cur.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)",
                (f"{target}_fields", json.dumps(fields, ensure_ascii=False)))
    # 同时清除所有记录中该字段的值
    table = "attendance" if target == "attendance" else "activities"
    cur.execute(f"SELECT id, extra_fields FROM {table}")
    for row in cur.fetchall():
        if row[1]:
            extra = json.loads(row[1])
            if field_name in extra:
                del extra[field_name]
                cur.execute(f"UPDATE {table} SET extra_fields=? WHERE id=?",
                            (json.dumps(extra, ensure_ascii=False), row[0]))
    conn.commit()
    return {"success": True, "message": "字段已删除", "fields": fields}

# ==================== 技能文档（模板/技能文件，管理员上传，全员下载） ====================
SKILL_CATEGORIES = ["软件", "音乐", "视频", "文档", "图片", "压缩包", "其他"]
_CATEGORY_RULES = [
    (("exe","msi","apk","bat","cmd","sh","deb","rpm","dmg","iso","jar"), "软件"),
    (("mp3","wav","flac","aac","ogg","m4a","wma","mid","midi"), "音乐"),
    (("mp4","mkv","avi","mov","wmv","flv","webm","ts","m4v","3gp"), "视频"),
    (("pdf","doc","docx","xls","xlsx","ppt","pptx","txt","md","csv","xmind","wps","et","dps"), "文档"),
    (("png","jpg","jpeg","gif","svg","webp","bmp","ico","tif","tiff","psd"), "图片"),
    (("zip","rar","7z","tar","gz","bz2","xz","tgz"), "压缩包"),
]
def infer_skill_category(filename):
    ext = (os.path.splitext(filename or "")[1] or "").lstrip(".").lower()
    for exts, cat in _CATEGORY_RULES:
        if ext in exts:
            return cat
    return "其他"

SKILL_DIR = os.path.join(os.path.dirname(DATABASE_FILE), "skills")
os.makedirs(SKILL_DIR, exist_ok=True)

# ---------- 公告栏 ----------
@app.get("/api/announcements")
def get_announcements(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("SELECT content, updated_at FROM announcements WHERE id=1")
    row = cur.fetchone()
    manual = row["content"] if row else ""
    # 自动生成损坏物资提醒
    cur.execute("SELECT name, qr_code FROM materials WHERE condition='损坏'")
    damaged = [f"⚠️ 物资「{m['name']}」（{m['qr_code']}）已损坏，请及时处理" for m in cur.fetchall()]
    return {"manual": manual, "damaged": damaged}

@app.put("/api/announcements")
def update_announcement(req: dict = Body(...), conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可编辑公告")
    content = (req.get("content") or "") if isinstance(req, dict) else ""
    from datetime import datetime as _dt
    cur = conn.cursor()
    cur.execute("UPDATE announcements SET content=?, updated_at=? WHERE id=1",
                (content.strip(), _dt.now().strftime("%Y-%m-%d %H:%M:%S")))
    conn.commit()
    return {"success": True, "message": "公告已更新", "content": content.strip()}

@app.post("/api/skills/upload")
def upload_skill_file(
    file: UploadFile = File(...),
    title: str = Form(""),
    description: str = Form(""),
    category: str = Form(""),
    conn=Depends(get_db),
    user=Depends(get_current_user)
):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可上传文件")
    if not file.filename:
        raise HTTPException(status_code=400, detail="未选择文件")
    category = category.strip() if category.strip() else infer_skill_category(file.filename)
    if category not in SKILL_CATEGORIES:
        category = infer_skill_category(file.filename)
    ext = os.path.splitext(file.filename)[1] or ""
    stored_name = f"{uuid.uuid4().hex}{ext}"
    filepath = os.path.join(SKILL_DIR, stored_name)
    size = 0
    try:
        with open(filepath, "wb") as f:
            while True:
                chunk = file.file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_SIZE:
                    raise HTTPException(status_code=413, detail=f"文件大小不能超过{MAX_UPLOAD_SIZE // (1024 * 1024)}MB")
                f.write(chunk)
    except HTTPException:
        if os.path.exists(filepath):
            os.remove(filepath)
        raise
    except Exception:
        if os.path.exists(filepath):
            os.remove(filepath)
        raise
    file_id = str(uuid.uuid4())
    display_title = title.strip() if title.strip() else os.path.splitext(file.filename)[0]
    cur = conn.cursor()
    cur.execute("""
        INSERT INTO skill_files (id, title, original_name, stored_name, file_size, file_type, category, description, uploader, uploader_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (file_id, display_title, file.filename, stored_name, size, ext.lower(), category, description.strip(),
          user.get("real_name", "") or user.get("username", ""), user["id"]))
    conn.commit()
    return {"success": True, "message": "上传成功", "id": file_id, "title": display_title}

@app.get("/api/skills")
def list_skill_files(category: str = Query(""), conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    if category and category != "全部":
        cur.execute("""
            SELECT id, title, original_name, file_size, file_type, category, description, uploader, created_at
            FROM skill_files WHERE category=? ORDER BY created_at DESC
        """, (category,))
    else:
        cur.execute("""
            SELECT id, title, original_name, file_size, file_type, category, description, uploader, created_at
            FROM skill_files ORDER BY created_at DESC
        """)
    return [dict(r) for r in cur.fetchall()]

@app.get("/api/skills/{file_id}/download")
def download_skill_file(file_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("SELECT * FROM skill_files WHERE id=?", (file_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="文件不存在")
    filepath = os.path.join(SKILL_DIR, row["stored_name"])
    if not os.path.exists(filepath):
        raise HTTPException(status_code=404, detail="文件已丢失")
    from urllib.parse import quote
    filename = quote(row["original_name"])
    return FileResponse(
        filepath,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{filename}"}
    )

@app.delete("/api/skills/{file_id}")
def delete_skill_file(file_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可删除文件")
    cur = conn.cursor()
    cur.execute("SELECT * FROM skill_files WHERE id=?", (file_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="文件不存在")
    filepath = os.path.join(SKILL_DIR, row["stored_name"])
    cur.execute("DELETE FROM skill_files WHERE id=?", (file_id,))
    conn.commit()
    _quarantine_abs_files([filepath], "删除技能文档后放进回收站", conn, min_age_hours=0)
    return {"success": True, "message": "已删除（旧文件在回收站保留 7 天，可还原）"}

@app.put("/api/skills/{file_id}")
def update_skill_file(
    file_id: str,
    title: str = Form(None),
    description: str = Form(None),
    category: str = Form(None),
    file: UploadFile = File(None),
    conn=Depends(get_db),
    user=Depends(get_current_user)
):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可编辑文件")
    cur = conn.cursor()
    cur.execute("SELECT * FROM skill_files WHERE id=?", (file_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="文件不存在")
    old_file_to_clean = None
    try:
        updates = []
        params = []
        if title is not None and title.strip():
            updates.append("title=?")
            params.append(title.strip())
        if description is not None:
            updates.append("description=?")
            params.append(description.strip())
        if category is not None and category.strip():
            cat = category.strip()
            if cat not in SKILL_CATEGORIES:
                cat = infer_skill_category(row["original_name"])
            updates.append("category=?")
            params.append(cat)
        if file and file.filename:
            ext = os.path.splitext(file.filename)[1] or ""
            new_stored = f"{uuid.uuid4().hex}{ext}"
            new_path = os.path.join(SKILL_DIR, new_stored)
            size = 0
            try:
                with open(new_path, "wb") as f:
                    while True:
                        chunk = file.file.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_UPLOAD_SIZE:
                            raise HTTPException(status_code=413, detail=f"文件大小不能超过{MAX_UPLOAD_SIZE // (1024 * 1024)}MB")
                        f.write(chunk)
            except HTTPException:
                if os.path.exists(new_path):
                    os.remove(new_path)
                raise
            except Exception:
                if os.path.exists(new_path):
                    os.remove(new_path)
                raise
            old_file_to_clean = os.path.join(SKILL_DIR, row["stored_name"])
            updates.extend(["original_name=?", "stored_name=?", "file_size=?", "file_type=?"])
            params.extend([file.filename, new_stored, size, ext.lower()])
        if updates:
            params.append(file_id)
            cur.execute(f"UPDATE skill_files SET {', '.join(updates)} WHERE id=?", params)
            conn.commit()
        if old_file_to_clean:
            _quarantine_abs_files([old_file_to_clean], "技能文档换新版后留下的旧版", conn, min_age_hours=0)
        return {"success": True, "message": "已更新"}
    except Exception as e:
        conn.rollback()
        raise HTTPException(status_code=500, detail=f"更新失败：{str(e)}")

# ==================== 小工具分享 ====================
@app.get("/api/tool-links")
def list_tool_links(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    cur.execute("SELECT id, title, url, remark, creator_id, created_at FROM tool_links ORDER BY created_at DESC")
    rows = cur.fetchall()
    out = []
    for r in rows:
        d = dict(r)
        out.append({"id": d["id"], "title": d["title"], "url": d["url"],
                    "remark": d["remark"], "created_at": d["created_at"]})
    return out

class ToolLinkCreate(BaseModel):
    title: str
    url: str
    remark: str = ""

@app.post("/api/tool-links")
def create_tool_link(req: ToolLinkCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    # 所有登录用户均可添加小工具
    title = (req.title or "").strip()
    url = (req.url or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="请输入工具名称")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(status_code=400, detail="链接地址需以 http:// 或 https:// 开头")
    link_id = str(uuid.uuid4())
    cur = conn.cursor()
    cur.execute("INSERT INTO tool_links (id, title, url, remark, creator_id) VALUES (?,?,?,?,?)",
                (link_id, title, url, (req.remark or "").strip(), user["id"]))
    conn.commit()
    return {"success": True, "message": "小工具已添加", "id": link_id}

class ToolLinkUpdate(BaseModel):
    title: Optional[str] = None
    url: Optional[str] = None
    remark: Optional[str] = None

@app.put("/api/tool-links/{link_id}")
def update_tool_link(link_id: str, req: ToolLinkUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    # 所有登录用户均可编辑小工具
    cur = conn.cursor()
    cur.execute("SELECT * FROM tool_links WHERE id=?", (link_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="小工具不存在")
    updates = []
    params = []
    if req.title is not None:
        if not req.title.strip():
            raise HTTPException(status_code=400, detail="请输入工具名称")
        updates.append("title=?"); params.append(req.title.strip())
    if req.url is not None:
        if not req.url.strip().startswith(("http://", "https://")):
            raise HTTPException(status_code=400, detail="链接地址需以 http:// 或 https:// 开头")
        updates.append("url=?"); params.append(req.url.strip())
    if req.remark is not None:
        updates.append("remark=?"); params.append(req.remark.strip())
    if updates:
        params.append(link_id)
        cur.execute(f"UPDATE tool_links SET {', '.join(updates)} WHERE id=?", params)
        conn.commit()
    return {"success": True, "message": "小工具已更新"}

@app.delete("/api/tool-links/{link_id}")
def delete_tool_link(link_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    # 所有登录用户均可删除小工具
    cur = conn.cursor()
    cur.execute("SELECT * FROM tool_links WHERE id=?", (link_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="小工具不存在")
    cur.execute("DELETE FROM tool_links WHERE id=?", (link_id,))
    conn.commit()
    return {"success": True, "message": "小工具已删除"}

# ---------- 公共免登录查看：技能文档与小工具（只读）----------
_PUBLIC_INLINE_TYPES = {
    '.pdf': 'application/pdf',
    '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png',
    '.webp': 'image/webp', '.gif': 'image/gif',
    '.mp4': 'video/mp4', '.webm': 'video/webm',
    '.txt': 'text/plain; charset=utf-8', '.md': 'text/plain; charset=utf-8',
}

@app.get("/api/public/skills")
def public_list_skills(category: str = Query(""), q: str = Query(""), conn=Depends(get_db)):
    cur = conn.cursor()
    sql = """SELECT id, title, original_name, file_size, file_type, category, description, uploader, created_at
             FROM skill_files"""
    params = []
    conds = []
    if category and category != "全部":
        conds.append("category=?"); params.append(category)
    if q and q.strip():
        kw = '%' + q.strip() + '%'
        conds.append("(title LIKE ? OR original_name LIKE ? OR description LIKE ?)")
        params.extend([kw, kw, kw])
    if conds:
        sql += " WHERE " + " AND ".join(conds)
    sql += " ORDER BY created_at DESC"
    cur.execute(sql, tuple(params))
    return [dict(r) for r in cur.fetchall()]


@app.get("/api/public/skills/{file_id}/download")
def public_download_skill(file_id: str, inline: int = Query(0), conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute("SELECT * FROM skill_files WHERE id=?", (file_id,))
    row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="文件不存在")
    filepath = os.path.join(SKILL_DIR, row["stored_name"])
    if not os.path.isfile(filepath):
        raise HTTPException(status_code=404, detail="文件已丢失")
    from urllib.parse import quote
    ext = (row["file_type"] or os.path.splitext(row["original_name"])[1] or '').lower()
    disp = 'inline' if (inline and ext in _PUBLIC_INLINE_TYPES) else 'attachment'
    mt = _PUBLIC_INLINE_TYPES.get(ext, 'application/octet-stream') if disp == 'inline' else 'application/octet-stream'
    headers = {"Content-Disposition": "%s; filename*=UTF-8''%s" % (disp, quote(row["original_name"]))}
    return FileResponse(filepath, media_type=mt, headers=headers)


@app.get("/api/public/tool-links")
def public_list_tool_links(conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute("SELECT id, title, url, remark, created_at FROM tool_links ORDER BY created_at DESC")
    out = []
    for r in cur.fetchall():
        d = dict(r)
        if str(d.get('url') or '').startswith(('http://', 'https://')):
            out.append(d)
    return out


# ==================== 静态文件 ====================
class CachedStaticFiles(StaticFiles):
    """静态文件加浏览器缓存头，减少重复访问产生的公网流量"""

    def __init__(self, *args, max_age: int = 86400, **kwargs):
        self.max_age = max_age
        super().__init__(*args, **kwargs)

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        if response.status_code == 200:
            response.headers["Cache-Control"] = f"public, max-age={self.max_age}"
        return response


def _locate_upload_file(rel):
    """在新目录、老 static/uploads、项目根 uploads 三个目录中找文件；原图不在但小缩略图还在时自动用缩略图顶上。"""
    rel_clean = unquote(str(rel or '')).replace('\\', '/').lstrip('/')
    if not rel_clean or rel_clean.endswith('/'):
        return None
    for root in (UPLOAD_DIR, LEGACY_UPLOAD_DIR, ROOT_UPLOAD_DIR):
        try:
            p = _safe_join(root, rel_clean)
        except ValueError:
            continue
        if os.path.isfile(p):
            return p
    if not rel_clean.startswith('thumbs/'):
        stem = os.path.splitext(os.path.basename(rel_clean))[0]
        if stem:
            for root in (UPLOAD_DIR, LEGACY_UPLOAD_DIR, ROOT_UPLOAD_DIR):
                cand = os.path.join(root, 'thumbs', stem + '_thumb.jpg')
                if os.path.isfile(cand):
                    return cand
    return None


@app.get("/thumb/{filename}")
def get_thumbnail(filename: str):
    """列表缩略图：新、老两个上传目录都认；缓存统一写到新目录 thumbs。"""
    safe_name = os.path.basename(filename)
    if not safe_name or safe_name != filename:
        raise HTTPException(status_code=404, detail="文件不存在")
    src_path = _locate_upload_file(safe_name)
    if not src_path:
        raise HTTPException(status_code=404, detail="文件不存在")
    stem, _ = os.path.splitext(safe_name)
    thumb_dir = os.path.join(UPLOAD_DIR, "thumbs")
    thumb_path = os.path.join(thumb_dir, stem + "_thumb.jpg")
    need_build = (not os.path.exists(thumb_path)) or (os.path.getmtime(thumb_path) < os.path.getmtime(src_path))
    if need_build:
        os.makedirs(thumb_dir, exist_ok=True)
        generated = None
        if PILLOW_AVAILABLE:
            try:
                img = Image.open(src_path)
                img.load()
                img = ImageOps.exif_transpose(img)
                generated = _make_thumb_bytes(img)
            except Exception:
                generated = None
        if generated is None:
            return FileResponse(src_path, headers={"Cache-Control": "public, max-age=86400"})
        with open(thumb_path, "wb") as f:
            f.write(generated)
    return FileResponse(
        thumb_path,
        media_type="image/jpeg",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


app.mount("/static", CachedStaticFiles(directory="static", max_age=86400), name="static")

# 上传文件目录（UPLOAD_DIR 在顶部统一配置，支持环境变量覆盖）
os.makedirs(UPLOAD_DIR, exist_ok=True)
@app.get("/uploads/{file_path:path}")
def serve_upload_file(file_path: str):
    """统一提供上传文件访问：新目录找不到时自动到老上传目录 static/uploads 找，避免旧物资图片裂图。"""
    p = _locate_upload_file(file_path)
    if not p:
        raise HTTPException(status_code=404, detail="文件不存在")
    ext = os.path.splitext(p)[1].lower()
    mt = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.png': 'image/png', '.webp': 'image/webp',
          '.gif': 'image/gif', '.bmp': 'image/bmp'}.get(ext)
    headers = {"Cache-Control": "public, max-age=31536000"}
    return FileResponse(p, media_type=mt, headers=headers, filename=None)


app.mount("/uploads", CachedStaticFiles(directory=UPLOAD_DIR, max_age=31536000), name="uploads")

@app.get("/")
def index():
    return FileResponse("static/portal.html", headers={"Cache-Control": "no-cache"})

@app.get("/app")
def app_workspace():
    return FileResponse("static/index.html", headers={"Cache-Control": "no-cache"})

@app.get("/login")
def web_login():
    return FileResponse("static/login.html", headers={"Cache-Control": "no-cache"})


@app.get("/register")
def web_register():
    return FileResponse("static/login.html", headers={"Cache-Control": "no-cache"})


@app.get("/public")
@app.get("/public/{subpage}")
def public_hub(subpage: str = ""):
    if subpage not in ("", "skills", "tools", "zhiji"):
        raise HTTPException(status_code=404, detail="页面不存在")
    return FileResponse("static/public_hub.html", headers={"Cache-Control": "no-cache"})

@app.get("/dashboard")
def dashboard():
    return FileResponse("static/dashboard.html")

@app.get("/m/")
def mobile_index():
    return FileResponse("static/m/index.html")

@app.get("/m/admin")
def mobile_admin():
    return FileResponse("static/m/admin.html")

@app.get("/m/dashboard")
def mobile_dashboard():
    return FileResponse("static/m/dashboard.html")

@app.get("/m/login")
def mobile_login():
    return FileResponse("static/m/login.html")

@app.get("/m/scan.html")
def mobile_scan():
    return FileResponse("static/m/scan.html")


@app.get("/api/early/template")
def early_student_template(class_id: str = "", conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以下载模板")
    output = BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "学生名册"
    headers = ["姓名*", "学号"]
    for col, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=h)
        cell.font = openpyxl.styles.Font(bold=True, color="FFFFFF", size=11)
        cell.fill = openpyxl.styles.PatternFill(start_color="0EA5A4", end_color="0EA5A4", fill_type="solid")
        cell.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")
    ws.row_dimensions[1].height = 24
    ws.column_dimensions["A"].width = 20
    ws.column_dimensions["B"].width = 22
    ws.freeze_panes = "A2"

    ws2 = wb.create_sheet("填写说明")
    notes = [
        "早自习学生名册 · 填写说明",
        "",
        "1. 只在「学生名册」这张表的第 2 行往下填，一人一行。",
        "2. 姓名必填；学号选填，用于核对身份。",
        "3. 不要改动第 1 行表头，也不要删除本说明页。",
        "4. 一次可以填整班名单，导入后追加到该班名册，重复姓名会自动跳过。",
        "5. 导入后请到「班级管理」核对应到人数，必要时手动修改。",
    ]
    for i, n in enumerate(notes, 1):
        c = ws2.cell(row=i, column=1, value=n)
        if i == 1:
            c.font = openpyxl.styles.Font(bold=True, size=13)
    ws2.column_dimensions["A"].width = 62

    wb.save(output)
    output.seek(0)
    fname = quote("早自习学生名册模板.xlsx")
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + fname}
    )


@app.post("/api/early/classes/{class_id}/students/import")
def early_student_import(class_id: str, file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以导入名册")
    cur = conn.cursor()
    cur.execute("SELECT id, class_name FROM early_classes WHERE id = ?", (class_id,))
    cls = cur.fetchone()
    if not cls:
        raise HTTPException(status_code=404, detail="班级不存在")

    raw = file.file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="文件为空")
    name = (file.filename or "").lower()
    rows = []

    if name.endswith(".csv"):
        text = None
        for enc in ("utf-8-sig", "gbk", "utf-8"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise HTTPException(status_code=400, detail="CSV 编码无法识别，请另存为 UTF-8 或 xlsx")
        import csv as _csv
        rows = [list(r) for r in _csv.reader(io.StringIO(text))]
    elif name.endswith((".xlsx", ".xlsm")):
        try:
            wb = openpyxl.load_workbook(BytesIO(raw), read_only=True, data_only=True)
        except Exception:
            raise HTTPException(status_code=400, detail="Excel 文件无法解析，请确认未加密且格式正确")
        ws = wb["学生名册"] if "学生名册" in wb.sheetnames else wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
    else:
        raise HTTPException(status_code=400, detail="只支持 .xlsx 或 .csv 文件")

    cur.execute("SELECT name, student_no FROM early_students WHERE class_id = ?", (class_id,))
    existing = set()
    for r in cur.fetchall():
        existing.add((r["name"] or "").strip())
        if (r["student_no"] or "").strip():
            existing.add((r["name"] or "").strip() + "|" + (r["student_no"] or "").strip())

    added, duplicated, invalid = 0, 0, 0
    for idx, row in enumerate(rows, 1):
        if idx == 1:
            continue
        if not row:
            continue
        nm = str(row[0]).strip() if len(row) > 0 and row[0] is not None else ""
        no = str(row[1]).strip() if len(row) > 1 and row[1] is not None else ""
        if not nm:
            continue
        if nm.startswith("填写说明") or nm.startswith("早自习学生名册") or nm[0].isdigit() and len(nm) > 6:
            continue
        if len(nm) > 20:
            invalid += 1
            continue
        key = nm + ("|" + no if no else "")
        if nm in existing or key in existing:
            duplicated += 1
            continue
        cur.execute("INSERT INTO early_students (id, class_id, name, student_no) VALUES (?, ?, ?, ?)",
                    (str(uuid.uuid4()), class_id, nm, no))
        existing.add(nm)
        if no:
            existing.add(key)
        added += 1
        if added > 2000:
            break

    # 若班级应到人数为 0，用导入后的名册人数补齐
    if added:
        cur.execute("SELECT COUNT(*) AS c FROM early_students WHERE class_id = ? AND status != 'left'", (class_id,))
        total = cur.fetchone()["c"]
        cur.execute("SELECT headcount FROM early_classes WHERE id = ?", (class_id,))
        hc = cur.fetchone()["headcount"]
        if not hc:
            cur.execute("UPDATE early_classes SET headcount = ? WHERE id = ?", (total, class_id))
    conn.commit()
    return {"success": True, "added": added, "duplicated": duplicated,
            "invalid": invalid, "class_name": cls["class_name"]}


@app.get("/zaoxi")
def zaoxi_page():
    return FileResponse("static/zaoxi.html")

# ==================== 早自习检查模块 ====================
class EarlyClassCreate(BaseModel):
    class_name: str
    grade: str = ""
    major: str = ""
    counselor: str = ""
    headcount: int = 0


class EarlyClassUpdate(BaseModel):
    class_name: Optional[str] = None
    grade: Optional[str] = None
    major: Optional[str] = None
    counselor: Optional[str] = None
    headcount: Optional[int] = None


class EarlyClassBatchDelete(BaseModel):
    ids: List[str] = []


class EarlySetTutor(BaseModel):
    class_id: str
    name: str
    username: str = ""
    password: str = ""


class EarlyStudentsImport(BaseModel):
    students: List[dict] = []


class EarlyReportCreate(BaseModel):
    class_id: str
    report_date: str = ""
    actual_count: int = 0
    abnormal: List[dict] = []
    note: str = ""


EARLY_DEADLINE_CFG = "early_report_deadline"
EARLY_DEFAULT_DEADLINE = "08:00"


def _early_deadline(conn):
    """读取早自习上报截止时间（HH:MM），异常值回落到默认 08:00"""
    try:
        cur = conn.cursor()
        cur.execute("SELECT value FROM config WHERE key = ?", (EARLY_DEADLINE_CFG,))
        row = cur.fetchone()
        val = (row["value"] if row and row["value"] else EARLY_DEFAULT_DEADLINE)
        val = str(val).strip()
        if re.match(r"^\d{1,2}:\d{2}$", val):
            h, m = val.split(":")
            return "%02d:%02d" % (int(h), int(m))
    except Exception:
        pass
    return EARLY_DEFAULT_DEADLINE


def _early_flags(now, target, deadline):
    """返回 (is_late, is_makeup)。当天晚于截止时间=迟报，补往日日期=补报。"""
    today_s = now.strftime("%Y-%m-%d")
    is_makeup = 1 if target < today_s else 0
    is_late = 0
    if target == today_s and now.strftime("%H:%M") > deadline:
        is_late = 1
    return is_late, is_makeup


class EarlyReportAdminUpdate(BaseModel):
    class_id: str
    report_date: str = ""
    actual_count: int = 0
    abnormal: List[dict] = []
    note: str = ""
    status: str = "auto"   # auto / normal / late / makeup / none


def _early_class_scope(cur, user, class_id):
    """校验当前用户对该班级的访问权限，返回班级行"""
    cur.execute("SELECT * FROM early_classes WHERE id = ?", (class_id,))
    cls = cur.fetchone()
    if not cls:
        raise HTTPException(status_code=404, detail="班级不存在")
    role = user["role"]
    if role == "admin":
        return cls
    if role == "class_admin":
        if (user["class_id"] or "") != class_id:
            raise HTTPException(status_code=403, detail="只能查看本班数据")
        return cls
    if role == "user":
        return cls
    raise HTTPException(status_code=403, detail="无权访问")


@app.get("/api/early/classes")
def early_class_list(conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    if user["role"] == "class_admin":
        cur.execute("SELECT * FROM early_classes WHERE id = ?", (user["class_id"] or "",))
    else:
        cur.execute("SELECT * FROM early_classes ORDER BY grade DESC, class_name ASC")
    rows = [dict(r) for r in cur.fetchall()]
    today = datetime.now().strftime("%Y-%m-%d")
    for r in rows:
        cur.execute("SELECT should_count, actual_count, abnormal FROM early_reports WHERE class_id = ? AND report_date = ?", (r["id"], today))
        rep = cur.fetchone()
        r["today_reported"] = rep is not None
        r["today_should"] = rep["should_count"] if rep else r["headcount"]
        r["today_actual"] = rep["actual_count"] if rep else None
        try:
            r["today_abnormal"] = json.loads(rep["abnormal"]) if rep else []
        except Exception:
            r["today_abnormal"] = []
        cur.execute("SELECT COUNT(*) AS n FROM early_students WHERE class_id = ?", (r["id"],))
        r["student_count"] = cur.fetchone()["n"]
        cur.execute("""
            SELECT id, real_name, username, role FROM users
            WHERE class_id = ? AND role IN ('class_admin', 'admin')
            ORDER BY CASE role WHEN 'class_admin' THEN 0 ELSE 1 END LIMIT 1
        """, (r["id"],))
        t = cur.fetchone()
        r["tutor_name"] = t["real_name"] if t else ""
        r["tutor_username"] = t["username"] if t else ""
        r["tutor_role"] = t["role"] if t else ""
        r["tutor_id"] = t["id"] if t else ""
    return rows


@app.post("/api/early/classes")
def early_class_create(req: EarlyClassCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以建班")
    name = (req.class_name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写班级名称")
    cur = conn.cursor()
    cur.execute("SELECT id FROM early_classes WHERE class_name = ?", (name,))
    if cur.fetchone():
        raise HTTPException(status_code=400, detail="该班级已存在")
    cid = str(uuid.uuid4())
    cur.execute("INSERT INTO early_classes (id, class_name, grade, major, counselor, headcount) VALUES (?, ?, ?, ?, ?, ?)",
                (cid, name, req.grade, req.major, req.counselor.strip(), max(0, int(req.headcount))))
    conn.commit()
    return {"success": True, "id": cid}


@app.put("/api/early/classes/{class_id}")
def early_class_update(class_id: str, req: EarlyClassUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以修改班级")
    cur = conn.cursor()
    cur.execute("SELECT id FROM early_classes WHERE id = ?", (class_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="班级不存在")
    sets, params = [], []
    if req.class_name is not None:
        sets.append("class_name = ?")
        params.append(req.class_name.strip())
    if req.grade is not None:
        sets.append("grade = ?")
        params.append(req.grade)
    if req.major is not None:
        sets.append("major = ?")
        params.append(req.major)
    if req.counselor is not None:
        sets.append("counselor = ?")
        params.append(req.counselor.strip())
    if req.headcount is not None:
        sets.append("headcount = ?")
        params.append(max(0, int(req.headcount)))
    if sets:
        params.append(class_id)
        cur.execute("UPDATE early_classes SET " + ", ".join(sets) + " WHERE id = ?", params)
        conn.commit()
    return {"success": True}


@app.delete("/api/early/classes/{class_id}")
def early_class_delete(class_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除班级")
    cur = conn.cursor()
    cur.execute("DELETE FROM early_students WHERE class_id = ?", (class_id,))
    cur.execute("DELETE FROM early_reports WHERE class_id = ?", (class_id,))
    cur.execute("DELETE FROM early_classes WHERE id = ?", (class_id,))
    # 学委账号解绑，避免账号指向不存在的班级（账号本身保留）
    cur.execute("UPDATE users SET class_id = '' WHERE class_id = ? AND role = 'class_admin'", (class_id,))
    conn.commit()
    return {"success": True}


@app.post("/api/early/classes/batch_delete")
def early_class_batch_delete(req: EarlyClassBatchDelete, conn=Depends(get_db), user=Depends(get_current_user)):
    """批量删除班级（连带名册、上报记录），并解绑对应学委账号。"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以删除班级")
    ids = [i for i in (req.ids or []) if i]
    if not ids:
        raise HTTPException(status_code=400, detail="请先选择要删除的班级")
    cur = conn.cursor()
    ph = ",".join("?" for _ in ids)
    cur.execute("SELECT id, class_name FROM early_classes WHERE id IN (" + ph + ")", ids)
    found = [dict(r) for r in cur.fetchall()]
    if not found:
        raise HTTPException(status_code=404, detail="选中的班级不存在或已被删除")

    names = [f["class_name"] for f in found]
    fid = [f["id"] for f in found]
    ph2 = ",".join("?" for _ in fid)
    cur.execute("SELECT COUNT(*) AS n FROM early_students WHERE class_id IN (" + ph2 + ")", fid)
    stu_n = cur.fetchone()["n"]
    cur.execute("DELETE FROM early_students WHERE class_id IN (" + ph2 + ")", fid)
    cur.execute("DELETE FROM early_reports WHERE class_id IN (" + ph2 + ")", fid)
    cur.execute("DELETE FROM early_classes WHERE id IN (" + ph2 + ")", fid)
    cur.execute("UPDATE users SET class_id = '' WHERE class_id IN (" + ph2 + ") AND role = 'class_admin'", fid)
    unbound = cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    conn.commit()
    return {"success": True, "deleted": len(fid), "students": stu_n,
            "unbound_tutors": unbound, "class_names": names}


@app.post("/api/early/set_tutor")
def early_set_tutor(req: EarlySetTutor, conn=Depends(get_db), user=Depends(get_current_user)):
    """给单个班级设置学委：已有账号则复用，否则新建。"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以设置学委")
    name = (req.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="请填写学委姓名")
    cur = conn.cursor()
    cur.execute("SELECT id, class_name FROM early_classes WHERE id = ?", (req.class_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="班级不存在")

    cur.execute("SELECT username FROM users WHERE class_id = ? AND role = 'class_admin'", (req.class_id,))
    exist = cur.fetchone()
    if exist:
        raise HTTPException(status_code=400, detail=f"该班已有学委账号（{exist['username']}），如需更换请先解绑")

    cur.execute("""SELECT id, username, role, class_id FROM users WHERE real_name = ?
                   ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'user' THEN 1 ELSE 2 END""", (name,))
    cand = cur.fetchone()
    if cand:
        if cand["role"] == "class_admin" and (cand["class_id"] or "") not in ("", req.class_id):
            raise HTTPException(status_code=400, detail=f"「{name}」已是其他班级的学委，请先解绑")
        if cand["role"] == "admin":
            cur.execute("UPDATE users SET class_id = ? WHERE id = ?", (req.class_id, cand["id"]))
            note = "复用管理员账号，权限不变"
        elif cand["role"] == "class_admin":
            cur.execute("UPDATE users SET class_id = ? WHERE id = ?", (req.class_id, cand["id"]))
            note = "复用已有学委账号"
        else:
            cur.execute("UPDATE users SET role = 'class_admin', class_id = ? WHERE id = ?", (req.class_id, cand["id"]))
            note = "已有普通账号，已升级为学委"
        conn.commit()
        return {"success": True, "mode": "reused", "username": cand["username"],
                "password": "", "note": note}

    base = (req.username or "").strip() or name_to_username(name)
    if not base:
        raise HTTPException(status_code=400, detail="无法自动生成账号，请手动填写登录账号")
    cur.execute("SELECT id FROM users WHERE username = ?", (base,))
    username = unique_username(cur, base) if cur.fetchone() else base
    pwd = (req.password or "").strip() or "123456"
    cur.execute("""INSERT INTO users (id, username, password_hash, real_name, department, role, class_id, status)
                   VALUES (?,?,?,?,?,?,?, 'approved')""",
                (str(uuid.uuid4()), username, hash_password(pwd), name, "", "class_admin", req.class_id))
    conn.commit()
    return {"success": True, "mode": "created", "username": username, "password": pwd, "note": "新建账号"}


@app.get("/api/early/classes/{class_id}/students")
def early_student_list(class_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    _early_class_scope(cur, user, class_id)
    cur.execute("SELECT * FROM early_students WHERE class_id = ? AND status != 'left' ORDER BY name", (class_id,))
    return [dict(r) for r in cur.fetchall()]


@app.post("/api/early/classes/{class_id}/students")
def early_student_add(class_id: str, req: EarlyStudentsImport, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以维护名册")
    cur = conn.cursor()
    cur.execute("SELECT id FROM early_classes WHERE id = ?", (class_id,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="班级不存在")
    added = 0
    for item in req.students:
        name = (item.get("name") or "").strip()
        if not name:
            continue
        cur.execute("INSERT INTO early_students (id, class_id, name, student_no) VALUES (?, ?, ?, ?)",
                    (str(uuid.uuid4()), class_id, name, (item.get("student_no") or "").strip()))
        added += 1
    conn.commit()
    return {"success": True, "added": added}


@app.delete("/api/early/students/{student_id}")
def early_student_delete(student_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以维护名册")
    cur = conn.cursor()
    cur.execute("DELETE FROM early_students WHERE id = ?", (student_id,))
    conn.commit()
    return {"success": True}


@app.get("/api/early/report")
def early_report_get(class_id: str = "", date: str = "", conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    target = (date or datetime.now().strftime("%Y-%m-%d"))[:10]
    if class_id:
        cls = _early_class_scope(cur, user, class_id)
    else:
        if user["role"] != "class_admin":
            raise HTTPException(status_code=400, detail="请指定班级")
        cur.execute("SELECT * FROM early_classes WHERE id = ?", (user["class_id"] or "",))
        cls = cur.fetchone()
        if not cls:
            raise HTTPException(status_code=400, detail="该账号尚未绑定班级")
    cur.execute("SELECT * FROM early_reports WHERE class_id = ? AND report_date = ?", (cls["id"], target))
    rep = cur.fetchone()
    out = {"class": dict(cls), "date": target, "report": None, "deadline": _early_deadline(conn)}
    if rep:
        d = dict(rep)
        d["is_makeup"] = d.get("is_makeup") or 0
        try:
            d["abnormal"] = json.loads(d.get("abnormal") or "[]")
        except Exception:
            d["abnormal"] = []
        out["report"] = d
    return out


@app.post("/api/early/report")
def early_report_save(req: EarlyReportCreate, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] not in ("admin", "class_admin"):
        raise HTTPException(status_code=403, detail="只有管理员或学委可以上报")
    cur = conn.cursor()
    cls = _early_class_scope(cur, user, req.class_id)
    target = (req.report_date or datetime.now().strftime("%Y-%m-%d"))[:10]
    should = int(cls["headcount"] or 0)
    actual = max(0, int(req.actual_count))
    if should and actual > should:
        raise HTTPException(status_code=400, detail="实到人数不能大于应到人数")
    cur.execute("SELECT name FROM early_students WHERE class_id = ?", (req.class_id,))
    roster = set(r["name"] for r in cur.fetchall())
    abnormal = []
    for item in (req.abnormal or []):
        name = (item.get("name") or "").strip()
        typ = (item.get("type") or "").strip()
        if not name or not typ:
            continue
        if roster and name not in roster:
            raise HTTPException(status_code=400, detail="异常人员不在本班名册中：" + name)
        abnormal.append({"name": name, "type": typ})
    now = datetime.now()
    is_late, is_makeup = _early_flags(now, target, _early_deadline(conn))
    cur.execute("""
        INSERT INTO early_reports (id, class_id, report_date, should_count, actual_count, abnormal, note, submitter_id, submitter_name, is_late, is_makeup, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(class_id, report_date) DO UPDATE SET
            should_count = excluded.should_count,
            actual_count = excluded.actual_count,
            abnormal = excluded.abnormal,
            note = excluded.note,
            submitter_id = excluded.submitter_id,
            submitter_name = excluded.submitter_name,
            is_late = excluded.is_late,
            is_makeup = excluded.is_makeup,
            updated_at = CURRENT_TIMESTAMP
    """, (str(uuid.uuid4()), req.class_id, target, should, actual,
          json.dumps(abnormal, ensure_ascii=False), req.note or "",
          user["id"], user["real_name"], is_late, is_makeup))
    conn.commit()
    return {"success": True, "date": target, "is_late": is_late, "is_makeup": is_makeup,
            "deadline": _early_deadline(conn)}


@app.get("/api/early/settings")
def early_settings_get(conn=Depends(get_db), user=Depends(get_current_user)):
    return {"deadline": _early_deadline(conn)}


@app.put("/api/early/settings")
def early_settings_set(req: dict, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可修改")
    val = str((req or {}).get("deadline") or "").strip()
    if not re.match(r"^\d{1,2}:\d{2}$", val):
        raise HTTPException(status_code=400, detail="时间格式应为 HH:MM，如 08:00")
    h, m = val.split(":")
    if int(h) > 23 or int(m) > 59:
        raise HTTPException(status_code=400, detail="时间不合法")
    val = "%02d:%02d" % (int(h), int(m))
    conn.execute(
        "INSERT INTO config (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (EARLY_DEADLINE_CFG, val))
    conn.commit()
    return {"success": True, "deadline": val}


@app.put("/api/early/report/admin")
def early_report_admin_update(req: EarlyReportAdminUpdate, conn=Depends(get_db), user=Depends(get_current_user)):
    """管理员直接改某个班某天的上报状态与人员考勤"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="仅管理员可操作")
    cur = conn.cursor()
    cur.execute("SELECT * FROM early_classes WHERE id = ?", (req.class_id,))
    cls = cur.fetchone()
    if not cls:
        raise HTTPException(status_code=404, detail="班级不存在")
    target = (req.report_date or datetime.now().strftime("%Y-%m-%d"))[:10]
    status = (req.status or "auto").strip().lower()
    if status not in ("auto", "normal", "late", "makeup", "none"):
        raise HTTPException(status_code=400, detail="状态不合法")

    if status == "none":
        cur.execute("DELETE FROM early_reports WHERE class_id = ? AND report_date = ?", (req.class_id, target))
        conn.commit()
        return {"success": True, "status": "none", "date": target}

    should = int(cls["headcount"] or 0)
    actual = max(0, int(req.actual_count))
    if should and actual > should:
        raise HTTPException(status_code=400, detail="实到人数不能大于应到人数")
    cur.execute("SELECT name FROM early_students WHERE class_id = ?", (req.class_id,))
    roster = set(r["name"] for r in cur.fetchall())
    abnormal = []
    for item in (req.abnormal or []):
        name = (item.get("name") or "").strip()
        typ = (item.get("type") or "").strip()
        if not name or not typ or typ == "正常":
            continue
        if roster and name not in roster:
            raise HTTPException(status_code=400, detail="异常人员不在本班名册中：" + name)
        abnormal.append({"name": name, "type": typ})

    now = datetime.now()
    auto_late, auto_makeup = _early_flags(now, target, _early_deadline(conn))
    if status == "normal":
        is_late, is_makeup = 0, 0
    elif status == "late":
        is_late, is_makeup = 1, 0
    elif status == "makeup":
        is_late, is_makeup = 0, 1
    else:
        is_late, is_makeup = auto_late, auto_makeup

    cur.execute("SELECT id, submitter_id, submitter_name FROM early_reports WHERE class_id = ? AND report_date = ?",
                (req.class_id, target))
    old = cur.fetchone()
    sub_id = old["submitter_id"] if old else user["id"]
    sub_name = old["submitter_name"] if old else user["real_name"]

    cur.execute("""
        INSERT INTO early_reports (id, class_id, report_date, should_count, actual_count, abnormal, note, submitter_id, submitter_name, is_late, is_makeup, updated_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(class_id, report_date) DO UPDATE SET
            should_count = excluded.should_count,
            actual_count = excluded.actual_count,
            abnormal = excluded.abnormal,
            note = excluded.note,
            is_late = excluded.is_late,
            is_makeup = excluded.is_makeup,
            updated_at = CURRENT_TIMESTAMP
    """, (str(uuid.uuid4()), req.class_id, target, should, actual,
          json.dumps(abnormal, ensure_ascii=False), req.note or "",
          sub_id, sub_name, is_late, is_makeup))
    conn.commit()
    return {"success": True, "date": target, "is_late": is_late, "is_makeup": is_makeup}


@app.get("/api/early/history")
def early_history(days: int = 30, class_id: str = "", conn=Depends(get_db), user=Depends(get_current_user)):
    """早自习异常留存：按天返回各班上报与异常明细（学委只看本班）"""
    cur = conn.cursor()
    try:
        span = int(days or 30)
    except Exception:
        span = 30
    span = max(1, min(span, 365))
    end_d = datetime.now()
    end_s = end_d.strftime("%Y-%m-%d")
    start_s = (end_d - timedelta(days=span - 1)).strftime("%Y-%m-%d")
    where = ["r.report_date >= ?", "r.report_date <= ?"]
    params = [start_s, end_s]
    cid = (class_id or "").strip()
    if user["role"] == "class_admin":
        cid = user["class_id"] or ""
    if cid:
        where.append("r.class_id = ?")
        params.append(cid)
    cur.execute(
        "SELECT r.*, c.class_name, c.grade FROM early_reports r "
        "LEFT JOIN early_classes c ON c.id = r.class_id "
        "WHERE " + " AND ".join(where) + " "
        "ORDER BY r.report_date DESC, c.grade DESC, c.class_name ASC",
        params,
    )
    rows = [dict(x) for x in cur.fetchall()]

    day_map = {}
    order = []
    total_ab = 0
    total_absent = 0
    for r in rows:
        try:
            ab = json.loads(r.get("abnormal") or "[]")
        except Exception:
            ab = []
        if not isinstance(ab, list):
            ab = []
        items = [{"name": (a or {}).get("name", ""), "type": (a or {}).get("type", "")}
                 for a in ab if isinstance(a, dict) and (a.get("name") or "").strip()]
        absent_cnt = len([x for x in items if x["type"] == "缺勤"])
        total_ab += len(items)
        total_absent += absent_cnt
        d = r["report_date"]
        if d not in day_map:
            day_map[d] = {"date": d, "classes": 0, "abnormal": 0, "absent": 0, "items": []}
            order.append(d)
        g = day_map[d]
        g["classes"] += 1
        g["abnormal"] += len(items)
        g["absent"] += absent_cnt
        should_c = r.get("should_count") or 0
        actual_c = r.get("actual_count") or 0
        g["items"].append({
            "class_id": r["class_id"],
            "class_name": r.get("class_name") or "—",
            "should": should_c,
            "actual": actual_c,
            "rate": round(actual_c * 100.0 / should_c, 1) if should_c else None,
            "is_late": r.get("is_late") or 0,
            "is_makeup": r.get("is_makeup") or 0,
            "submitter_name": r.get("submitter_name") or "",
            "submit_time": r.get("updated_at") or "",
            "note": r.get("note") or "",
            "abnormal": items,
        })

    out = []
    for d in order:
        g = day_map[d]
        g["items"].sort(key=lambda x: (-len(x["abnormal"]), x["class_name"]))
        out.append(g)
    return {
        "start": start_s,
        "end": end_s,
        "days": span,
        "summary": {"days": len(out), "records": len(rows), "abnormal": total_ab, "absent": total_absent},
        "list": out,
    }

@app.get("/api/early/summary")
def early_summary(date: str = "", conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    target = (date or datetime.now().strftime("%Y-%m-%d"))[:10]
    if user["role"] == "class_admin":
        cur.execute("SELECT * FROM early_classes WHERE id = ?", (user["class_id"] or "",))
    else:
        cur.execute("SELECT * FROM early_classes ORDER BY grade DESC, class_name ASC")
    classes = [dict(c) for c in cur.fetchall()]
    d = datetime.strptime(target, "%Y-%m-%d")
    week_start = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
    out = []
    for c in classes:
        cur.execute("SELECT * FROM early_reports WHERE class_id = ? AND report_date = ?", (c["id"], target))
        rep = cur.fetchone()
        cur.execute("SELECT abnormal FROM early_reports WHERE class_id = ? AND report_date >= ? AND report_date <= ?",
                    (c["id"], week_start, target))
        week_absent = 0
        for w in cur.fetchall():
            try:
                week_absent += len(json.loads(w["abnormal"] or "[]"))
            except Exception:
                pass
        item = {
            "class_id": c["id"],
            "class_name": c["class_name"],
            "grade": c["grade"],
            "headcount": c["headcount"],
            "reported": rep is not None,
            "should": rep["should_count"] if rep else c["headcount"],
            "actual": rep["actual_count"] if rep else None,
            "rate": round(rep["actual_count"] * 100.0 / rep["should_count"], 1) if rep and rep["should_count"] else None,
            "is_late": rep["is_late"] if rep else None,
            "is_makeup": (rep["is_makeup"] if rep else None) or 0,
            "submit_time": rep["updated_at"] if rep else "",
            "note": (rep["note"] if rep else "") or "",
            "submitter_name": rep["submitter_name"] if rep else "",
            "abnormal": [],
            "week_absent": week_absent,
        }
        if rep:
            try:
                item["abnormal"] = json.loads(rep["abnormal"] or "[]")
            except Exception:
                item["abnormal"] = []
        out.append(item)
    return {"date": target, "week_start": week_start, "classes": out}


@app.get("/api/early/trend")
def early_trend(class_id: str = "", days: int = 7, conn=Depends(get_db), user=Depends(get_current_user)):
    cur = conn.cursor()
    if class_id:
        cls = _early_class_scope(cur, user, class_id)
    elif user["role"] == "class_admin":
        cur.execute("SELECT * FROM early_classes WHERE id = ?", (user["class_id"] or "",))
        cls = cur.fetchone()
        if not cls:
            raise HTTPException(status_code=400, detail="该账号尚未绑定班级")
    else:
        raise HTTPException(status_code=400, detail="请指定班级")
    days = max(1, min(60, int(days)))
    start = (datetime.now() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    cur.execute("SELECT report_date, should_count, actual_count FROM early_reports WHERE class_id = ? AND report_date >= ? ORDER BY report_date",
                (cls["id"], start))
    return [dict(r) for r in cur.fetchall()]


@app.get("/api/early/trend_all")
def early_trend_all(days: int = 14, conn=Depends(get_db), user=Depends(get_current_user)):
    """全院早自习出勤趋势：按天汇总所有班级的应到/实到。"""
    if user["role"] == "class_admin":
        raise HTTPException(status_code=403, detail="学委账号无权查看全院数据")
    days = max(1, min(60, int(days)))
    start_d = datetime.now() - timedelta(days=days - 1)
    start = start_d.strftime("%Y-%m-%d")
    cur = conn.cursor()
    cur.execute("""
        SELECT report_date, SUM(should_count) AS s, SUM(actual_count) AS a
        FROM early_reports WHERE report_date >= ?
        GROUP BY report_date ORDER BY report_date
    """, (start,))
    rows = {r["report_date"]: (r["s"] or 0, r["a"] or 0) for r in cur.fetchall()}
    out = []
    for i in range(days):
        d = (start_d + timedelta(days=i)).strftime("%Y-%m-%d")
        should, actual = rows.get(d, (0, 0))
        out.append({
            "date": d,
            "should": should,
            "actual": actual,
            "rate": round(actual * 100.0 / should, 1) if should else None,
        })
    return out


# ==================== 早自习 · 数据导出 ====================
EARLY_EXPORT_GROUPS = {"counselor": "辅导员", "grade": "年级", "class": "班级", "date": "日期"}
_EARLY_WEEK_CN = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
_EARLY_STATUS_COLOR = {
    "正常": ("E9F7EF", "1B7A46"),
    "迟报": ("FFF4E5", "B45309"),
    "补报": ("E8F1FE", "1D4ED8"),
    "未上报": ("FDECEC", "B42318"),
}


def _early_none_txt(m, limit=6):
    """把 {班级: 未报天数} 压成一行文字，用于汇总表。"""
    if not m:
        return ""
    items = sorted(m.items(), key=lambda x: (-x[1], x[0]))
    out = "、".join(("%s×%d" % (k, v)) if v > 1 else k for k, v in items[:limit])
    if len(items) > limit:
        out += " 等 %d 个班" % len(items)
    return out


def _early_ab_list(raw):
    """把 early_reports.abnormal 的 JSON 解析成 [{name,type}]，脏数据一律丢弃。"""
    try:
        data = json.loads(raw or "[]")
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    out = []
    for a in data:
        if isinstance(a, dict):
            nm = str(a.get("name") or "").strip()
            tp = str(a.get("type") or "").strip() or "缺勤"
            if nm:
                out.append({"name": nm, "type": tp})
    return out


@app.get("/api/early/export")
def early_export(start: str = "", end: str = "", group: str = "counselor",
                 class_id: str = "", conn=Depends(get_db), user=Depends(get_current_user)):
    """导出早自习考勤 Excel：默认按辅导员分类，可切换年级 / 班级 / 日期。"""
    if user["role"] == "class_admin":
        class_id = user["class_id"] or ""
        if not class_id:
            raise HTTPException(status_code=400, detail="该账号尚未绑定班级")

    grp = (group or "counselor").strip().lower()
    if grp not in EARLY_EXPORT_GROUPS:
        grp = "counselor"

    try:
        e_day = datetime.strptime((end or "").strip()[:10], "%Y-%m-%d").date()
    except Exception:
        e_day = datetime.now().date()
    try:
        s_day = datetime.strptime((start or "").strip()[:10], "%Y-%m-%d").date()
    except Exception:
        s_day = e_day - timedelta(days=6)
    if s_day > e_day:
        s_day, e_day = e_day, s_day
    if (e_day - s_day).days > 366:
        s_day = e_day - timedelta(days=366)
    start_s = s_day.strftime("%Y-%m-%d")
    end_s = e_day.strftime("%Y-%m-%d")

    cur = conn.cursor()
    if class_id:
        cur.execute("SELECT * FROM early_classes WHERE id = ?", (class_id,))
        one = cur.fetchone()
        classes = {one["id"]: dict(one)} if one else {}
    else:
        cur.execute("SELECT * FROM early_classes ORDER BY grade DESC, class_name ASC")
        classes = {c["id"]: dict(c) for c in cur.fetchall()}

    where = ["r.report_date >= ?", "r.report_date <= ?"]
    params = [start_s, end_s]
    if class_id:
        where.append("r.class_id = ?")
        params.append(class_id)
    cur.execute(
        "SELECT r.*, c.class_name, c.grade, c.major, c.counselor, c.headcount "
        "FROM early_reports r LEFT JOIN early_classes c ON c.id = r.class_id "
        "WHERE " + " AND ".join(where) + " "
        "ORDER BY r.report_date ASC, c.grade DESC, c.class_name ASC",
        params,
    )
    reports = [dict(x) for x in cur.fetchall()]
    rmap = {(r["report_date"], r["class_id"]): r for r in reports}

    # 只铺「当天有人上报」的日期，避免周末 / 假期导出一堆无意义的未上报行
    dates = sorted({r["report_date"] for r in reports})
    today_s = datetime.now().strftime("%Y-%m-%d")
    if start_s <= today_s <= end_s and today_s not in dates:
        dates.append(today_s)
        dates.sort()

    rows = []
    for d in dates:
        wd = _EARLY_WEEK_CN[datetime.strptime(d, "%Y-%m-%d").weekday()]
        for cid, c in classes.items():
            rep = rmap.get((d, cid))
            ab = _early_ab_list(rep.get("abnormal")) if rep else []
            cnt = {"缺勤": 0, "请假": 0, "迟到": 0}
            for x in ab:
                if x["type"] in cnt:
                    cnt[x["type"]] += 1
                elif "假" in x["type"]:
                    cnt["请假"] += 1
            should = (rep.get("should_count") if rep else c.get("headcount")) or 0
            actual = rep.get("actual_count") if rep else None
            if not rep:
                status = "未上报"
            elif rep.get("is_makeup"):
                status = "补报"
            elif rep.get("is_late"):
                status = "迟报"
            else:
                status = "正常"
            rows.append({
                "date": d, "week": wd,
                "grade": (c.get("grade") or "").strip(),
                "class_name": (c.get("class_name") or "").strip(),
                "major": (c.get("major") or "").strip(),
                "counselor": "" if (c.get("counselor") or "").strip() in ("", "__TMP__") else (c.get("counselor") or "").strip(),
                "should": int(should or 0),
                "actual": (int(actual) if actual is not None else None),
                "rate": (round(actual * 100.0 / should, 1) if (rep and should) else None),
                "status": status,
                "submitter": (rep.get("submitter_name") if rep else "") or "",
                "submit_time": (rep.get("updated_at") if rep else "") or "",
                "abnormal": ab,
                "absent": cnt["缺勤"], "leave": cnt["请假"], "late_p": cnt["迟到"],
                "note": (rep.get("note") if rep else "") or "",
                "cid": cid,
            })

    def gkey(r):
        if grp == "counselor":
            return r["counselor"] or "未设置辅导员"
        if grp == "grade":
            return r["grade"] or "未分年级"
        if grp == "class":
            return r["class_name"] or "未命名班级"
        return r["date"]

    agg = {}
    keys = []
    for r in rows:
        k = gkey(r)
        if k not in agg:
            agg[k] = {"name": k, "cls": set(), "should_n": 0, "reported": 0,
                      "normal": 0, "late_n": 0, "makeup": 0, "none": 0,
                      "should_p": 0, "actual_p": 0, "ab": 0,
                      "absent": 0, "leave": 0, "late_p": 0, "none_map": {}}
            keys.append(k)
        a = agg[k]
        a["cls"].add(r["cid"])
        a["should_n"] += 1
        if r["status"] == "未上报":
            a["none"] += 1
            nm = r["class_name"] or "未命名班级"
            a["none_map"][nm] = a["none_map"].get(nm, 0) + 1
        else:
            a["reported"] += 1
            if r["status"] == "正常":
                a["normal"] += 1
            elif r["status"] == "迟报":
                a["late_n"] += 1
            else:
                a["makeup"] += 1
        if r["status"] != "未上报":
            a["should_p"] += r["should"]
            if r["actual"] is not None:
                a["actual_p"] += r["actual"]
        a["ab"] += len(r["abnormal"])
        a["absent"] += r["absent"]
        a["leave"] += r["leave"]
        a["late_p"] += r["late_p"]

    keys.sort(key=lambda x: (x == "未设置辅导员", x))

    # ---------------- 生成 Excel ----------------
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter

    thin = Side(style="thin", color="DAE6EE")
    BD = Border(left=thin, right=thin, top=thin, bottom=thin)
    HEAD_FILL = PatternFill("solid", fgColor="12415A")
    HEAD_FONT = Font(name="微软雅黑", size=10, bold=True, color="FFFFFF")
    BODY_FONT = Font(name="微软雅黑", size=10, color="22333F")
    MUTE_FONT = Font(name="微软雅黑", size=9, color="6B7F8C")
    TOTAL_FILL = PatternFill("solid", fgColor="EEF5F9")

    def head(ws, row, cols):
        for i, t in enumerate(cols, start=1):
            c = ws.cell(row=row, column=i, value=t)
            c.fill = HEAD_FILL
            c.font = HEAD_FONT
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            c.border = BD
        ws.row_dimensions[row].height = 30
        ws.freeze_panes = ws.cell(row=row + 1, column=1)
        ws.auto_filter.ref = "A%d:%s%d" % (row, get_column_letter(len(cols)), row)

    def widths(ws, arr):
        for i, w in enumerate(arr, start=1):
            ws.column_dimensions[get_column_letter(i)].width = w

    def body(cell, align="center", bold=False, fill=None, color=None):
        cell.font = Font(name="微软雅黑", size=10, bold=bold, color=(color or "22333F"))
        cell.alignment = Alignment(horizontal=align, vertical="center")
        cell.border = BD
        if fill:
            cell.fill = PatternFill("solid", fgColor=fill)

    wb = Workbook()

    # ===== Sheet1 汇总 =====
    ws1 = wb.active
    ws1.title = "汇总"
    cols1 = ["分类", "班级数", "应报次数", "已上报", "正常", "迟报", "补报", "未上报",
             "应到人次", "实到人次", "出勤率", "异常人次", "缺勤", "请假", "迟到",
             "未上报班级（未报天数）"]
    ws1.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(cols1))
    t = ws1.cell(row=1, column=1, value="早自习考勤数据汇总")
    t.font = Font(name="微软雅黑", size=16, bold=True, color="0E2A38")
    t.alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[1].height = 32

    ws1.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(cols1))
    who = user.get("real_name") or user.get("username") or ""
    sub = ("统计区间：%s ~ %s　|　分类方式：按%s　|　班级数：%d　|　导出人：%s　|　生成时间：%s"
           "　|　出勤率仅统计已上报班级　|　未上报班级见「未上报清单」"
           % (start_s, end_s, EARLY_EXPORT_GROUPS[grp], len(classes), who,
              datetime.now().strftime("%Y-%m-%d %H:%M")))
    c2 = ws1.cell(row=2, column=1, value=sub)
    c2.font = MUTE_FONT
    c2.alignment = Alignment(horizontal="left", vertical="center")
    ws1.row_dimensions[2].height = 20

    head(ws1, 4, cols1)
    r_i = 5
    tot = {"cls": set(), "should_n": 0, "reported": 0, "normal": 0, "late_n": 0,
           "makeup": 0, "none": 0, "should_p": 0, "actual_p": 0, "ab": 0,
           "absent": 0, "leave": 0, "late_p": 0}
    tot_none = {}
    for k in keys:
        a = agg[k]
        for kk in ("should_n", "reported", "normal", "late_n", "makeup", "none",
                   "should_p", "actual_p", "ab", "absent", "leave", "late_p"):
            tot[kk] += a[kk]
        tot["cls"] |= a["cls"]
        for _nm, _ct in a["none_map"].items():
            tot_none[_nm] = tot_none.get(_nm, 0) + _ct
        rate = round(a["actual_p"] * 100.0 / a["should_p"], 1) if a["should_p"] else None
        vals = [a["name"], len(a["cls"]), a["should_n"], a["reported"], a["normal"],
                a["late_n"], a["makeup"], a["none"], a["should_p"], a["actual_p"],
                (rate / 100.0 if rate is not None else None),
                a["ab"], a["absent"], a["leave"], a["late_p"],
                _early_none_txt(a["none_map"])]
        for ci, v in enumerate(vals, start=1):
            cell = ws1.cell(row=r_i, column=ci, value=v)
            body(cell, align="left" if ci in (1, 16) else "center")
            if ci == 16:
                cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
            if ci == 11:
                cell.number_format = "0.0%"
                if rate is not None and rate < 85:
                    cell.font = Font(name="微软雅黑", size=10, bold=True, color="B42318")
        _nt = len(_early_none_txt(a["none_map"]))
        if _nt > 22:
            ws1.row_dimensions[r_i].height = max(18, 16 * ((_nt // 22) + 1))
        r_i += 1

    rate_all = round(tot["actual_p"] * 100.0 / tot["should_p"], 1) if tot["should_p"] else None
    vals = ["合计", len(tot["cls"]), tot["should_n"], tot["reported"], tot["normal"],
            tot["late_n"], tot["makeup"], tot["none"], tot["should_p"], tot["actual_p"],
            (rate_all / 100.0 if rate_all is not None else None),
            tot["ab"], tot["absent"], tot["leave"], tot["late_p"],
            _early_none_txt(tot_none)]
    for ci, v in enumerate(vals, start=1):
        cell = ws1.cell(row=r_i, column=ci, value=v)
        body(cell, align="left" if ci in (1, 16) else "center", bold=True, fill="EEF5F9")
        if ci == 16:
            cell.alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        if ci == 11:
            cell.number_format = "0.0%"
    widths(ws1, [22, 9, 11, 10, 9, 9, 9, 10, 11, 11, 10, 11, 9, 9, 9, 46])

    # ===== Sheet2 明细 =====
    ws2 = wb.create_sheet("班级明细")
    cols2 = ["日期", "星期", "年级", "班级", "专业", "辅导员", "应到", "实到",
             "出勤率", "上报状态", "上报人", "上报时间", "异常明细", "备注"]
    head(ws2, 1, cols2)
    r_i = 2
    for r in rows:
        ab_txt = "、".join("%s(%s)" % (x["name"], x["type"]) for x in r["abnormal"])
        vals = [r["date"], r["week"], r["grade"], r["class_name"], r["major"], r["counselor"] or "—",
                r["should"], ("—" if r["actual"] is None else r["actual"]),
                (r["rate"] / 100.0 if r["rate"] is not None else None),
                r["status"], r["submitter"], r["submit_time"][:16].replace("T", " "),
                ab_txt, r["note"]]
        _is_none = (r["status"] == "未上报")
        for ci, v in enumerate(vals, start=1):
            cell = ws2.cell(row=r_i, column=ci, value=v)
            body(cell, align="left" if ci in (3, 4, 5, 6, 11, 13, 14) else "center",
                 fill=("FDF2F1" if _is_none else None),
                 color=("7C8B98" if _is_none else None))
            if ci == 9:
                cell.number_format = "0.0%"
                if r["rate"] is not None and r["rate"] < 85:
                    cell.font = Font(name="微软雅黑", size=10, bold=True, color="B42318")
            if ci == 10:
                fill, color = _EARLY_STATUS_COLOR.get(r["status"], ("FFFFFF", "22333F"))
                cell.fill = PatternFill("solid", fgColor=fill)
                cell.font = Font(name="微软雅黑", size=10, bold=True, color=color)
        r_i += 1
    widths(ws2, [12, 7, 8, 26, 20, 12, 7, 7, 9, 10, 10, 17, 40, 22])

    # ===== Sheet3 异常人员 =====
    ws3 = wb.create_sheet("异常人员")
    cols3 = ["日期", "星期", "年级", "班级", "辅导员", "姓名", "类型", "备注"]
    head(ws3, 1, cols3)
    r_i = 2
    for r in rows:
        for x in r["abnormal"]:
            vals = [r["date"], r["week"], r["grade"], r["class_name"], r["counselor"] or "—",
                    x["name"], x["type"], r["note"]]
            for ci, v in enumerate(vals, start=1):
                cell = ws3.cell(row=r_i, column=ci, value=v)
                body(cell, align="left" if ci in (3, 4, 5, 6, 8) else "center")
                if ci == 7:
                    fill, color = _EARLY_STATUS_COLOR.get("未上报" if v == "缺勤" else "迟报",
                                                          ("FFFFFF", "22333F"))
                    cell.fill = PatternFill("solid", fgColor=fill)
                    cell.font = Font(name="微软雅黑", size=10, bold=True, color=color)
            r_i += 1
    if r_i == 2:
        ws3.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(cols3))
        cell = ws3.cell(row=2, column=1, value="该时间段没有登记异常人员")
        body(cell, align="center")
    widths(ws3, [12, 7, 8, 26, 12, 12, 9, 24])

    # ===== Sheet4 按天趋势 =====
    if grp != "date":
        ws4 = wb.create_sheet("按天趋势")
        cols4 = ["日期", "星期", "应报班级", "已上报", "上报率", "应到人次", "实到人次",
                 "出勤率", "异常人次", "缺勤", "请假", "迟到"]
        head(ws4, 1, cols4)
        day = {}
        for r in rows:
            d = r["date"]
            if d not in day:
                day[d] = {"should_n": 0, "reported": 0, "should_p": 0, "actual_p": 0,
                          "ab": 0, "absent": 0, "leave": 0, "late": 0, "week": r["week"]}
            a = day[d]
            a["should_n"] += 1
            if r["status"] != "未上报":
                a["reported"] += 1
                a["should_p"] += r["should"]
                if r["actual"] is not None:
                    a["actual_p"] += r["actual"]
            a["ab"] += len(r["abnormal"])
            a["absent"] += r["absent"]
            a["leave"] += r["leave"]
            a["late"] += r["late_p"]
        r_i = 2
        for d in sorted(day):
            a = day[d]
            up_rate = a["reported"] * 100.0 / a["should_n"] if a["should_n"] else None
            at_rate = a["actual_p"] * 100.0 / a["should_p"] if a["should_p"] else None
            vals = [d, a["week"], a["should_n"], a["reported"],
                    (up_rate / 100.0 if up_rate is not None else None),
                    a["should_p"], a["actual_p"],
                    (at_rate / 100.0 if at_rate is not None else None),
                    a["ab"], a["absent"], a["leave"], a["late"]]
            for ci, v in enumerate(vals, start=1):
                cell = ws4.cell(row=r_i, column=ci, value=v)
                body(cell, align="left" if ci == 1 else "center")
                if ci in (5, 8):
                    cell.number_format = "0.0%"
                    if ci == 8 and at_rate is not None and at_rate < 85:
                        cell.font = Font(name="微软雅黑", size=10, bold=True, color="B42318")
            r_i += 1
        widths(ws4, [12, 7, 10, 10, 9, 11, 11, 10, 10, 9, 9, 9])

        try:
            from openpyxl.chart import LineChart, Reference
            ch = LineChart()
            ch.title = "每日出勤率趋势"
            ch.style = 12
            ch.height = 7.5
            ch.width = 21
            ch.y_axis.numFmt = "0%"
            ch.y_axis.scaling.min = 0
            ch.y_axis.scaling.max = 1
            data = Reference(ws4, min_col=8, min_row=1, max_row=r_i - 1)
            cats = Reference(ws4, min_col=1, min_row=2, max_row=r_i - 1)
            ch.add_data(data, titles_from_data=True)
            ch.set_categories(cats)
            ws4.add_chart(ch, "A%d" % (r_i + 1))
        except Exception:
            pass

    # ===== Sheet5 未上报清单 =====
    all_days = []
    _d = s_day
    while _d <= e_day:
        all_days.append(_d.strftime("%Y-%m-%d"))
        _d += timedelta(days=1)
    date_set = set(dates)
    streak = {cid: 0 for cid in classes}
    streak_at = {}
    for _day in all_days:
        for _cid in classes:
            if (_day, _cid) in rmap:
                streak[_cid] = 0
            else:
                streak[_cid] += 1
            streak_at[(_day, _cid)] = streak[_cid]

    ws5 = wb.create_sheet("未上报清单")
    cols5 = ["日期", "星期", "年级", "班级", "专业", "辅导员", "应到", "连续未报天数", "说明"]
    head(ws5, 1, cols5)
    r_i = 2
    none_rows = 0
    for _day in all_days:
        _wd = _EARLY_WEEK_CN[datetime.strptime(_day, "%Y-%m-%d").weekday()]
        if _day not in date_set:
            _dow = datetime.strptime(_day, "%Y-%m-%d").weekday()
            _weekend = _dow >= 5
            tot_hc = sum(int(c.get("headcount") or 0) for c in classes.values())
            vals = [_day, _wd, "—", "全部 %d 个班" % len(classes), "—", "—", tot_hc, "—",
                    ("周末，通常不安排早自习" if _weekend else "该日全院无任何班级上报")]
            for ci, v in enumerate(vals, start=1):
                cell = ws5.cell(row=r_i, column=ci, value=v)
                body(cell, align="left" if ci in (3, 4, 5, 6, 9) else "center",
                     bold=not _weekend,
                     fill=("F2F5F7" if _weekend else "FDECEC"),
                     color=("8A9BA8" if _weekend else "B42318"))
            ws5.merge_cells(start_row=r_i, start_column=9, end_row=r_i, end_column=9)
            r_i += 1
            none_rows += 1
            continue
        for _cid, _c in classes.items():
            if (_day, _cid) in rmap:
                continue
            vals = [_day, _wd, (_c.get("grade") or "").strip(), (_c.get("class_name") or "").strip(),
                    (_c.get("major") or "").strip(),
                    "" if (_c.get("counselor") or "").strip() in ("", "__TMP__") else (_c.get("counselor") or "").strip(),
                    int(_c.get("headcount") or 0), streak_at.get((_day, _cid), 1), "未上报"]
            for ci, v in enumerate(vals, start=1):
                cell = ws5.cell(row=r_i, column=ci, value=v)
                body(cell, align="left" if ci in (3, 4, 5, 6) else "center",
                     fill="FDF2F1", color="7C8B98")
                if ci == 8 and isinstance(v, int) and v >= 3:
                    cell.font = Font(name="微软雅黑", size=10, bold=True, color="B42318")
            r_i += 1
            none_rows += 1
    if r_i == 2:
        ws5.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(cols5))
        cell = ws5.cell(row=2, column=1, value="区间内所有班级均已上报")
        body(cell, align="center", color="1B7A46", fill="E9F7EF")
    widths(ws5, [12, 7, 8, 26, 20, 12, 8, 13, 30])

    bio = BytesIO()
    wb.save(bio)
    bio.seek(0)
    fname = "早自习考勤_%s_%s_按%s.xlsx" % (start_s, end_s, EARLY_EXPORT_GROUPS[grp])
    headers = {
        "Content-Disposition": "attachment; filename=\"early_export_%s_%s.xlsx\"; filename*=UTF-8''%s"
                               % (start_s, end_s, quote(fname)),
        "Cache-Control": "no-store",
    }
    return StreamingResponse(
        bio,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers=headers,
    )



# ==================== 青春歌舞秀 · 现场投票 ====================
VOTE_EVENT = {
    "title": "新星闪耀 · 城治有戏",
    "sub": "重庆超大城市数字化治理学院 2026 年青春歌舞秀",
    "date": "2026年12月15日",
    "place": "B校区1115",
}
VOTE_ROUNDS = [
    {"key": 1, "name": "1~6", "en": "Stars Arise", "theme": "星启·初登场", "hint": "第一篇章 · 初见即惊艳"},
    {"key": 2, "name": "7~12", "en": "Stars Compete", "theme": "星竞·正当时", "hint": "第二篇章 · 此刻正高光"},
    {"key": 3, "name": "13~18", "en": "Stars Unite", "theme": "星合·满堂彩", "hint": "第三篇章 · 共赴满堂彩"},
]
VOTE_MAX_PICK = 4
VOTE_OPEN_CFG = "vote_open_round"
VOTE_CD_CFG = "vote_countdown_end"          # 旧版：绝对截止时间（已停用，仅保留清理）
VOTE_CD_START_CFG = "vote_countdown_start"  # 本次倒计时开始的服务器时间
VOTE_CD_MIN_CFG = "vote_countdown_min"      # 倒计时时长（分钟）
VOTE_CD_LABEL_CFG = "vote_countdown_label"
VOTE_CD_DEFAULT_LABEL = "距离 pick 截止"
VOTE_CD_OLD_LABEL = "距离投票截止"   # 旧默认文案，读到时自动换成新默认


def _vote_cfg_get(conn, key, default=""):
    cur = conn.cursor()
    cur.execute("SELECT value FROM config WHERE key = ?", (key,))
    row = cur.fetchone()
    return (row["value"] if row and row["value"] is not None else default)


def _vote_cfg_set(conn, key, value):
    conn.execute(
        "INSERT INTO config (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, str(value)))
    conn.commit()


def _vote_open_rounds(conn):
    """返回当前开放的轮次列表：[1, 2, 3] 表示全开，[] 表示全关。"""
    raw = str(_vote_cfg_get(conn, VOTE_OPEN_CFG, "0") or "0")
    out = []
    for part in raw.replace("\uff0c", ",").split(","):
        try:
            v = int(part.strip())
        except Exception:
            continue
        if v in (1, 2, 3) and v not in out:
            out.append(v)
    return sorted(out)


def _vote_open_round(conn):
    """兼容旧逻辑：只开一轮时返回该轮，全开或全关统一返回 0。"""
    rs = _vote_open_rounds(conn)
    return rs[0] if len(rs) == 1 else 0


def _vote_countdown(conn):
    """大屏倒计时：后台只填「几分钟」，从这里按「开始时间 + 分钟数」算出结束时刻。

    返回 end（绝对结束时间，空串表示不显示倒计时）、minutes、left（剩余秒，可为负）、label。
    倒计时只做展示，不影响投票开关。
    """
    label = str(_vote_cfg_get(conn, VOTE_CD_LABEL_CFG, "") or "").strip() or VOTE_CD_DEFAULT_LABEL
    if label == VOTE_CD_OLD_LABEL:      # 库里存着旧默认文案也直接换掉
        label = VOTE_CD_DEFAULT_LABEL
    try:
        minutes = int(float(str(_vote_cfg_get(conn, VOTE_CD_MIN_CFG, "0") or "0").strip() or 0))
    except Exception:
        minutes = 0
    start = str(_vote_cfg_get(conn, VOTE_CD_START_CFG, "") or "").strip()
    end, left = "", 0
    if minutes > 0 and start:
        try:
            st = datetime.strptime(start[:19], "%Y-%m-%d %H:%M:%S")
            ed = st + timedelta(minutes=minutes)
            end = ed.strftime("%Y-%m-%d %H:%M:%S")
            left = int((ed - datetime.now()).total_seconds())
        except Exception:
            end, left = "", 0
    return {"end": end, "start": start, "minutes": minutes, "left": left, "label": label}


def _vote_roster_count(conn):
    cur = conn.cursor()
    cur.execute("SELECT COUNT(*) FROM vote_roster")
    return int(cur.fetchone()[0])


def _vote_in_roster(conn, name):
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM vote_roster WHERE name = ?", (name,))
    return cur.fetchone() is not None


def _vote_norm_name(raw):
    """姓名归一化：全角转半角、去所有空白与常见分隔符，最长 20 字。

    用于「一个名字每轮只投一次」的比对，避免「张 三」「张三 」「張三」式绕过。
    """
    out = []
    for ch in ("" if raw is None else str(raw)):
        o = ord(ch)
        if o == 0x3000:
            continue
        if 0xFF01 <= o <= 0xFF5E:
            ch = chr(o - 0xFEE0)
        if ch.isspace():
            continue
        if ch in "·•・.。、,，;；:：\'\"\u201c\u201d\u2018\u2019()（）[]【】-_/":
            continue
        out.append(ch)
    return "".join(out)[:20]


def _vote_name_taken(conn, rnd, name, device_id):
    """返回 None 表示没投过；否则返回 ('self'|'other', 该记录 device_id)。"""
    cur = conn.cursor()
    cur.execute("SELECT id, device_id FROM vote_records WHERE round = ? AND voter_name = ?", (rnd, name))
    row = cur.fetchone()
    if row:
        return ("self" if (row["device_id"] or "") == (device_id or "") else "other")
    cur.execute("SELECT id, device_id FROM vote_records WHERE round = ? AND lower(voter_name) = ?", (rnd, name.lower()))
    row = cur.fetchone()
    if row:
        return ("self" if (row["device_id"] or "") == (device_id or "") else "other")
    return None


class VoteSubmit(BaseModel):
    round: int
    program_ids: List[int] = []
    device_id: str = ""
    voter_name: str = ""


def _vote_ip(request):
    fwd = request.headers.get("x-forwarded-for", "")
    if fwd:
        return fwd.split(",")[0].strip()[:64]
    return (request.client.host if request.client else "")[:64]


@app.get("/vote")
def vote_page():
    return FileResponse("static/vote.html")


@app.get("/vote-board")
def vote_board_page():
    return FileResponse("static/vote_board.html")


@app.get("/api/vote/meta")
def vote_meta(conn=Depends(get_db)):
    return {"event": VOTE_EVENT, "rounds": VOTE_ROUNDS, "max_pick": VOTE_MAX_PICK,
            "open_round": _vote_open_round(conn), "open_rounds": _vote_open_rounds(conn),
            "roster": _vote_roster_count(conn),
            "countdown": _vote_countdown(conn)}


@app.get("/api/vote/programs")
def vote_programs(round: int = 0, conn=Depends(get_db)):
    cur = conn.cursor()
    if round in (1, 2, 3):
        cur.execute("SELECT * FROM vote_programs WHERE round = ? ORDER BY seq", (round,))
    else:
        cur.execute("SELECT * FROM vote_programs ORDER BY seq")
    return [dict(r) for r in cur.fetchall()]


@app.get("/api/vote/status")
def vote_status(device_id: str = "", conn=Depends(get_db)):
    dev = (device_id or "").strip()[:64]
    if not dev:
        return {"rounds": {}}
    cur = conn.cursor()
    cur.execute("SELECT id, round FROM vote_records WHERE device_id = ?", (dev,))
    out = {}
    for r in cur.fetchall():
        cur2 = conn.cursor()
        cur2.execute("SELECT program_id FROM vote_items WHERE record_id = ?", (r["id"],))
        out[str(r["round"])] = [x["program_id"] for x in cur2.fetchall()]
    return {"rounds": out, "open_round": _vote_open_round(conn),
            "open_rounds": _vote_open_rounds(conn)}


@app.get("/api/vote/check_name")
def vote_check_name(name: str = "", round: int = 0, conn=Depends(get_db)):
    nm = _vote_norm_name(name)
    total = _vote_roster_count(conn)
    if len(nm) < 2:
        return {"ok": False, "msg": "请填写完整姓名", "roster": total, "voted": False}
    rnd = int(round or 0)
    voted = bool(rnd in (1, 2, 3) and _vote_name_taken(conn, rnd, nm, "-"))
    base = {"roster": total, "voted": voted, "round": rnd, "name": nm}
    if voted:
        base.update({"ok": False, "msg": "「%s」本章已经投过票了，一个名字每轮只能投一次" % nm})
        return base
    if total == 0:
        base.update({"ok": True, "msg": "名单未导入，可直接投票"})
        return base
    if _vote_in_roster(conn, nm):
        base.update({"ok": True, "msg": "核对通过"})
        return base
    base.update({"ok": False, "msg": "名单里没有找到，请核对姓名"})
    return base


@app.post("/api/vote/submit")
def vote_submit(payload: VoteSubmit, request: Request, conn=Depends(get_db)):
    rnd = int(payload.round)
    if rnd not in (1, 2, 3):
        raise HTTPException(status_code=400, detail="轮次不存在")

    ids = []
    for x in (payload.program_ids or []):
        try:
            x = int(x)
        except Exception:
            raise HTTPException(status_code=400, detail="节目参数有误")
        if x not in ids:
            ids.append(x)
    if not ids:
        raise HTTPException(status_code=400, detail="至少选择一个节目")
    if len(ids) > VOTE_MAX_PICK:
        raise HTTPException(status_code=400, detail="每轮最多选 %d 个节目" % VOTE_MAX_PICK)

    dev = (payload.device_id or "").strip()[:64]
    if not dev:
        raise HTTPException(status_code=400, detail="设备标识缺失，请刷新页面重试")

    name = _vote_norm_name(payload.voter_name)
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="请填写你的姓名，方便核对")

    if rnd not in _vote_open_rounds(conn):
        raise HTTPException(status_code=400, detail="该篇章的投票未开放或已结束")

    if _vote_roster_count(conn) > 0 and not _vote_in_roster(conn, name):
        raise HTTPException(status_code=400, detail="名单里没有找到「%s」，请核对姓名或联系工作人员" % name)

    cur = conn.cursor()
    q = ",".join("?" * len(ids))
    cur.execute("SELECT id FROM vote_programs WHERE round = ? AND id IN (%s)" % q, (rnd, *ids))
    valid = {r["id"] for r in cur.fetchall()}
    if len(valid) != len(ids):
        raise HTTPException(status_code=400, detail="所选节目不属于本轮")

    cur.execute("SELECT id FROM vote_records WHERE round = ? AND device_id = ?", (rnd, dev))
    if cur.fetchone():
        raise HTTPException(status_code=400, detail="本轮你已经投过票啦")

    # 一个名字每轮只能投一次：换手机、换网络、清缓存都不行
    taken = _vote_name_taken(conn, rnd, name, dev)
    if taken == "self":
        raise HTTPException(status_code=400, detail="本轮你已经投过票啦")
    if taken == "other":
        raise HTTPException(
            status_code=400,
            detail="「%s」本轮已经投过票了：一个名字每轮只能投一次（换手机也一样）；如确有重名，请联系现场工作人员" % name)

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rid = str(uuid.uuid4())
    try:
        conn.execute(
            "INSERT INTO vote_records (id, round, device_id, voter_name, ip, ua, created_at) VALUES (?,?,?,?,?,?,?)",
            (rid, rnd, dev, name, _vote_ip(request), (request.headers.get("user-agent", "") or "")[:200], now))
        conn.executemany(
            "INSERT INTO vote_items (record_id, round, program_id, created_at) VALUES (?,?,?,?)",
            [(rid, rnd, pid, now) for pid in ids])
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise HTTPException(status_code=400, detail="本轮你已经投过票啦（一台手机、一个名字，每轮只能投一次）")
    return {"ok": True, "round": rnd, "program_ids": ids}


@app.get("/api/vote/stats")
def vote_stats(conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute("SELECT id, round, seq, title, ptype, performers, classes FROM vote_programs ORDER BY seq")
    progs = [dict(r) for r in cur.fetchall()]
    cur.execute("SELECT round, program_id, COUNT(*) AS n FROM vote_items GROUP BY round, program_id")
    cnt = {(r["round"], r["program_id"]): r["n"] for r in cur.fetchall()}
    cur.execute("SELECT round, COUNT(*) AS n FROM vote_records GROUP BY round")
    voters = {r["round"]: r["n"] for r in cur.fetchall()}

    rounds = []
    for meta in VOTE_ROUNDS:
        k = meta["key"]
        items = []
        for p in progs:
            if p["round"] != k:
                continue
            item = dict(p)
            item["votes"] = cnt.get((k, p["id"]), 0)
            items.append(item)
        items.sort(key=lambda x: (-x["votes"], x["seq"]))
        rounds.append({
            "key": k, "name": meta["name"], "en": meta["en"],
            "theme": meta.get("theme", ""),
            "voters": voters.get(k, 0),
            "total_votes": sum(i["votes"] for i in items),
            "items": items,
        })
    return {"event": VOTE_EVENT, "rounds": rounds,
            "open_round": _vote_open_round(conn), "open_rounds": _vote_open_rounds(conn),
            "roster": _vote_roster_count(conn),
            "countdown": _vote_countdown(conn),
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


@app.get("/api/vote/qr.png")
def vote_qr(request: Request, r: int = 0):
    import qrcode
    host = (request.headers.get("host") or request.url.netloc or "").strip()
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "http").split(",")[0].strip()
    if ":" in host:
        parts = host.rsplit(":", 1)
        if parts[1] in ("80", "443"):
            host = parts[0]
    if host and not host.startswith(("127.0.0.1", "localhost", "0.0.0.0")) and proto == "http":
        proto = "https"
    base = ("%s://%s" % (proto, host)) if host else str(request.base_url).rstrip("/")
    url = base + "/vote" + ("?r=%d" % r if r in (1, 2, 3) else "")
    img = qrcode.make(url, box_size=8, border=2)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png",
                    headers={"Cache-Control": "no-store"})


@app.post("/api/vote/reset")
def vote_reset(round: int = 0, conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以清空投票")
    if round in (1, 2, 3):
        conn.execute("DELETE FROM vote_items WHERE round = ?", (round,))
        conn.execute("DELETE FROM vote_records WHERE round = ?", (round,))
    else:
        conn.execute("DELETE FROM vote_items")
        conn.execute("DELETE FROM vote_records")
    conn.commit()
    return {"ok": True}


# ==================== 投票管理后台 ====================
VOTE_ADMIN_CFG = "vote_admin_key"
VOTE_ADMIN_DEFAULT = "czxy2026"


def _vote_admin_key(conn):
    cur = conn.cursor()
    cur.execute("SELECT value FROM config WHERE key = ?", (VOTE_ADMIN_CFG,))
    row = cur.fetchone()
    val = (row["value"] if row else "") or ""
    return val or VOTE_ADMIN_DEFAULT


def _require_vote_admin(key, conn):
    real = _vote_admin_key(conn)
    if not key or str(key) != str(real):
        raise HTTPException(status_code=403, detail="管理口令不正确")


class VoteDelBody(BaseModel):
    record_id: str = ""
    key: str = ""


class VoteResetBody(BaseModel):
    key: str = ""
    round: int = 0


@app.get("/vote-admin")
def vote_admin_page():
    return FileResponse("static/vote_admin.html")


@app.get("/api/vote/admin/lookup")
def vote_admin_lookup(name: str = "", conn=Depends(get_db)):
    """按姓名查投票记录：看到投了哪几个节目、哪一轮、什么时候。"""
    nm = "".join((name or "").split())[:20]
    if len(nm) < 2:
        raise HTTPException(status_code=400, detail="请填写姓名（至少 2 个字）")
    cur = conn.cursor()
    cur.execute(
        "SELECT id, round, device_id, voter_name, ip, created_at FROM vote_records "
        "WHERE voter_name = ? ORDER BY round, created_at", (nm,))
    rows = [dict(r) for r in cur.fetchall()]
    out = []
    for r in rows:
        cur2 = conn.cursor()
        cur2.execute(
            "SELECT p.id, p.seq, p.title, p.ptype, p.performers FROM vote_items i "
            "JOIN vote_programs p ON p.id = i.program_id WHERE i.record_id = ? ORDER BY p.seq",
            (r["id"],))
        r["programs"] = [dict(x) for x in cur2.fetchall()]
        r["device_short"] = (r["device_id"] or "")[-6:]
        out.append(r)
    rounds = sorted({r["round"] for r in rows})
    return {"name": nm, "count": len(out), "rounds": rounds, "records": out}


@app.post("/api/vote/admin/delete")
def vote_admin_delete(payload: VoteDelBody, conn=Depends(get_db)):
    """删除某一条投票记录，该设备即可重新投这一轮。"""
    _require_vote_admin(payload.key, conn)
    rid = (payload.record_id or "").strip()
    if not rid:
        raise HTTPException(status_code=400, detail="缺少记录 ID")
    cur = conn.cursor()
    cur.execute("SELECT id FROM vote_records WHERE id = ?", (rid,))
    if not cur.fetchone():
        raise HTTPException(status_code=404, detail="记录不存在，可能已被删除")
    conn.execute("DELETE FROM vote_items WHERE record_id = ?", (rid,))
    conn.execute("DELETE FROM vote_records WHERE id = ?", (rid,))
    conn.commit()
    return {"ok": True, "record_id": rid}


class VoteRoundBody(BaseModel):
    key: str = ""
    round: int = 0
    all: bool = False
    on: Optional[bool] = None   # 传了就是「单独把这一轮开/关」，不动其他轮


# 「张三，李四」这种一行写两个名字的，按多姓名拆开；带班级信息的行不拆
ROSTER_CLASS_HINTS = ("班", "级", "专业", "院", "系")


def _roster_split_names(line):
    for sep in ("，", "、", ","):
        if sep in line:
            segs = [x.strip() for x in line.split(sep)]
            segs = [x for x in segs if x]
            if len(segs) >= 2 and all(
                    len(x) <= 4 and not any(h in x for h in ROSTER_CLASS_HINTS) for x in segs):
                return segs
    return [line]


class VoteRosterBody(BaseModel):
    key: str = ""
    text: str = ""
    mode: str = "skip"      # skip=同名跳过 / update=用新班级覆盖
    dry_run: bool = False   # 只预检不写库


@app.get("/api/vote/admin/state")
def vote_admin_state(conn=Depends(get_db)):
    """后台打开时取当前状态（免口令，只读）。"""
    return {"open_round": _vote_open_round(conn), "open_rounds": _vote_open_rounds(conn),
            "roster": _vote_roster_count(conn),
            "countdown": _vote_countdown(conn)}


@app.post("/api/vote/admin/round")
def vote_admin_round(payload: VoteRoundBody, conn=Depends(get_db)):
    """设置开放轮次：1/2/3 单开（其余自动关闭），0 全关，all=True 三个篇章全开。"""
    _require_vote_admin(payload.key, conn)
    if payload.all:
        _vote_cfg_set(conn, VOTE_OPEN_CFG, "1,2,3")
        rs = [1, 2, 3]
    elif payload.on is not None:
        # 三轮各自独立：只增删这一轮，其余保持原样
        rnd = int(payload.round or 0)
        if rnd not in (1, 2, 3):
            raise HTTPException(status_code=400, detail="轮次不存在")
        cur_set = set(_vote_open_rounds(conn))
        if payload.on:
            cur_set.add(rnd)
        else:
            cur_set.discard(rnd)
        rs = sorted(cur_set)
        _vote_cfg_set(conn, VOTE_OPEN_CFG, ",".join(str(x) for x in rs) if rs else "0")
    else:
        rnd = int(payload.round or 0)
        if rnd not in (0, 1, 2, 3):
            raise HTTPException(status_code=400, detail="轮次不存在")
        _vote_cfg_set(conn, VOTE_OPEN_CFG, rnd)
        rs = [rnd] if rnd else []
    return {"ok": True, "open_round": (rs[0] if len(rs) == 1 else 0), "open_rounds": rs}


class VoteCountdownBody(BaseModel):
    key: str = ""
    minutes: int = 0    # 倒计时几分钟，从「现在」开始算；0 或 clear=True 表示清除
    label: str = ""     # 大屏文案，如「距离本章投票截止」
    clear: bool = False


@app.post("/api/vote/admin/countdown")
def vote_admin_countdown(payload: VoteCountdownBody, conn=Depends(get_db)):
    """开始/清除大屏倒计时：只填分钟数，服务端按当前时间算出结束时刻。"""
    _require_vote_admin(payload.key, conn)
    label = "".join((payload.label or "").split())[:24]
    m = int(payload.minutes or 0)
    if m > 180:
        raise HTTPException(status_code=400, detail="倒计时最长 180 分钟")
    _vote_cfg_set(conn, VOTE_CD_LABEL_CFG, label)
    if payload.clear or m <= 0:
        _vote_cfg_set(conn, VOTE_CD_START_CFG, "")
        _vote_cfg_set(conn, VOTE_CD_MIN_CFG, "0")
        _vote_cfg_set(conn, VOTE_CD_CFG, "")
        return {"ok": True, "countdown": _vote_countdown(conn)}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    _vote_cfg_set(conn, VOTE_CD_START_CFG, now_str)
    _vote_cfg_set(conn, VOTE_CD_MIN_CFG, str(m))
    _vote_cfg_set(conn, VOTE_CD_CFG, "")
    return {"ok": True, "countdown": _vote_countdown(conn)}


@app.get("/api/vote/admin/roster")
def vote_admin_roster(conn=Depends(get_db)):
    cur = conn.cursor()
    cur.execute("SELECT name, cls FROM vote_roster ORDER BY id")
    rows = [dict(r) for r in cur.fetchall()]
    return {"count": len(rows), "items": rows}


@app.post("/api/vote/admin/roster/import")
def vote_admin_roster_import(payload: VoteRosterBody, conn=Depends(get_db)):
    """粘贴名单导入：每行一个「姓名」或「姓名,班级」「姓名 班级」。

    dry_run=True 时只做预检，返回会新增多少、哪些重复，不写库。
    重复只看姓名：名字相同即算重复，与班级无关。
    mode=skip 同名跳过；mode=update 同名时把班级更新为本次填写的值。
    """
    _require_vote_admin(payload.key, conn)
    text = (payload.text or "").replace("\r", "")
    mode = (payload.mode or "skip").lower()
    cur = conn.cursor()
    cur.execute("SELECT name, cls FROM vote_roster")
    exist = {r["name"]: (r["cls"] or "") for r in cur.fetchall()}

    plan = []
    seen = set()
    upd_map = {}
    dup_same, dup_in_text, invalid = [], [], []

    for raw in text.split("\n"):
        base = raw.strip()
        if not base:
            continue
        for line in _roster_split_names(base):
            for sep in ("\t", ",", "，", " ", "、"):
                if sep in line:
                    parts = [p.strip() for p in line.split(sep, 1)]
                    break
            else:
                parts = [line, ""]
            nm = "".join(parts[0].split())[:20]
            cls = (parts[1] if len(parts) > 1 else "").strip()[:40]
            if len(nm) < 2 or nm in ("姓名", "名字", "学生姓名"):
                invalid.append(line[:24])
                continue
            # 去重只看姓名，不看班级
            if nm in exist:
                if nm not in seen:
                    dup_same.append(nm)
                else:
                    dup_in_text.append(nm)
                seen.add(nm)
                if mode == "update" and cls:
                    upd_map[nm] = cls
                continue
            if nm in seen:
                dup_in_text.append(nm)
                continue
            seen.add(nm)
            plan.append(("add", nm, cls))

    cnt_add = len(plan)
    cnt_upd = len(upd_map)
    skipped = len(dup_same) + len(dup_in_text) + len(invalid)

    result = {
        "ok": True,
        "dry_run": bool(payload.dry_run),
        "added": cnt_add,
        "updated": cnt_upd,
        "skipped": skipped,
        "dup_same": dup_same[:80],
        "dup_in_text": dup_in_text[:80],
        "invalid": invalid[:20],
        "total": _vote_roster_count(conn),
    }
    if payload.dry_run:
        return result

    for _, nm, cls in plan:
        conn.execute("INSERT OR IGNORE INTO vote_roster (name, cls) VALUES (?, ?)", (nm, cls))
    for nm, cls in upd_map.items():
        conn.execute("UPDATE vote_roster SET cls = ? WHERE name = ?", (cls, nm))
    conn.commit()
    result["total"] = _vote_roster_count(conn)
    return result


class VoteRosterDelBody(BaseModel):
    key: str = ""
    names: List[str] = []


@app.post("/api/vote/admin/roster/delete")
def vote_admin_roster_delete(payload: VoteRosterDelBody, conn=Depends(get_db)):
    """从名单里删除指定姓名（支持一次删多个）。"""
    _require_vote_admin(payload.key, conn)
    names = []
    for raw in (payload.names or []):
        nm = "".join(str(raw or "").split())[:20]
        if nm and nm not in names:
            names.append(nm)
    if not names:
        raise HTTPException(status_code=400, detail="请指定要删除的姓名")
    cur = conn.cursor()
    removed = 0
    for nm in names:
        cur.execute("DELETE FROM vote_roster WHERE name = ?", (nm,))
        removed += cur.rowcount or 0
    conn.commit()
    return {"ok": True, "removed": removed, "names": names,
            "total": _vote_roster_count(conn)}


@app.post("/api/vote/admin/roster/clear")
def vote_admin_roster_clear(payload: VoteRoundBody, conn=Depends(get_db)):
    _require_vote_admin(payload.key, conn)
    conn.execute("DELETE FROM vote_roster")
    conn.commit()
    return {"ok": True, "total": 0}


@app.post("/api/vote/admin/reset")
def vote_admin_reset(payload: VoteResetBody, conn=Depends(get_db)):
    """清空投票：round=1/2/3 清空该轮，0 清空全部。"""
    _require_vote_admin(payload.key, conn)
    rnd = int(payload.round or 0)
    if rnd in (1, 2, 3):
        conn.execute("DELETE FROM vote_items WHERE round = ?", (rnd,))
        conn.execute("DELETE FROM vote_records WHERE round = ?", (rnd,))
    else:
        conn.execute("DELETE FROM vote_items")
        conn.execute("DELETE FROM vote_records")
    conn.commit()
    return {"ok": True, "round": rnd}


# ==================== 大屏分享链接（免登录只读） ====================
# 设计：只开放「早自习」视图的聚合数据，不返回学生姓名
DASH_SHARE_CFG = "dashboard_share_key"
PUBLIC_ROLE = {"role": "admin", "class_id": None}


def _dash_share_key(conn):
    cur = conn.cursor()
    cur.execute("SELECT value FROM config WHERE key = ?", (DASH_SHARE_CFG,))
    row = cur.fetchone()
    return (row["value"] if row else "") or ""


def _require_dash_share(k, conn):
    real = _dash_share_key(conn)
    if not real or not k or k != real:
        raise HTTPException(status_code=403, detail="分享链接无效或已失效")


@app.get("/api/public/early/summary")
def public_early_summary(k: str = "", date: str = "", conn=Depends(get_db)):
    """免登录读取早自习汇总；只保留异常类型，剥离学生姓名等明细。"""
    _require_dash_share(k, conn)
    data = early_summary(date=date, conn=conn, user=PUBLIC_ROLE)
    for c in data.get("classes", []):
        c["abnormal"] = [{"type": (a or {}).get("type", "")} for a in c.get("abnormal", [])]
        c.pop("submitter_name", None)
        c.pop("class_id", None)
    return data


@app.get("/api/public/early/trend_all")
def public_early_trend(k: str = "", days: int = 7, conn=Depends(get_db)):
    _require_dash_share(k, conn)
    return early_trend_all(days=days, conn=conn, user=PUBLIC_ROLE)


@app.get("/api/dashboard/share")
def get_dashboard_share(conn=Depends(get_db), user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以管理大屏分享链接")
    key = _dash_share_key(conn)
    return {"enabled": bool(key), "key": key}


@app.post("/api/dashboard/share")
def create_dashboard_share(conn=Depends(get_db), user=Depends(get_current_user)):
    """生成或重置分享码；重置后旧链接立即失效。"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以管理大屏分享链接")
    key = "".join(random.choice(string.ascii_lowercase + string.digits) for _ in range(12))
    conn.execute("INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)", (DASH_SHARE_CFG, key))
    conn.commit()
    return {"enabled": True, "key": key}


@app.delete("/api/dashboard/share")
def delete_dashboard_share(conn=Depends(get_db), user=Depends(get_current_user)):
    """关闭分享：之前发出的链接全部失效。"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以管理大屏分享链接")
    conn.execute("DELETE FROM config WHERE key = ?", (DASH_SHARE_CFG,))
    conn.commit()
    return {"enabled": False, "key": ""}


PLAN_CLASS_SHEET = "班级与学委"
PLAN_STUDENT_SHEET = "学生名册"


@app.get("/api/early/plan_template")
def early_plan_template(user=Depends(get_current_user)):
    """下载「班级 + 学委 + 全班名册」一体化导入模板。"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以下载导入模板")
    wb = openpyxl.Workbook()
    head_fill = openpyxl.styles.PatternFill(start_color="10B981", end_color="10B981", fill_type="solid")
    head_font = openpyxl.styles.Font(bold=True, color="FFFFFF")
    note_font = openpyxl.styles.Font(color="666666", size=10)

    ws = wb.active
    ws.title = PLAN_CLASS_SHEET
    head = ["班级名称*", "年级", "专业", "辅导员", "应到人数", "学委姓名", "学委账号（可空）", "初始密码（可空）"]
    ws.append(head)
    for c in ws[1]:
        c.fill = head_fill
        c.font = head_font
        c.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")
    widths = [26, 10, 22, 12, 10, 12, 18, 16]
    for i, w in enumerate(widths):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i + 1)].width = w
    ws.freeze_panes = "A2"

    ws2 = wb.create_sheet(PLAN_STUDENT_SHEET)
    head2 = ["班级名称*", "姓名*", "学号", "是否学委（是/否）"]
    ws2.append(head2)
    for c in ws2[1]:
        c.fill = head_fill
        c.font = head_font
        c.alignment = openpyxl.styles.Alignment(horizontal="center", vertical="center")
    for i, w in enumerate([26, 12, 16, 16]):
        ws2.column_dimensions[openpyxl.utils.get_column_letter(i + 1)].width = w
    ws2.freeze_panes = "A2"

    ws3 = wb.create_sheet("填写说明")
    lines = [
        ("早自习 · 班级与学委批量导入说明", True),
        ("", False),
        ("1. 「班级与学委」表：一行一个班级，班级名称必填；辅导员可填姓名（如：张老师）。", False),
        ("2. 「学生名册」表：一行一个学生，班级名称 + 姓名必填；可留空，后续在班级里单独导入。", False),
        ("3. 指定学委有两种方式，二选一即可：", False),
        ("   · 在「班级与学委」表填「学委姓名」；", False),
        ("   · 或在「学生名册」表把该学生的「是否学委」填「是」。", False),
        ("4. 学委账号留空时，系统按姓名自动生成拼音账号；初始密码留空默认 123456。", False),
        ("5. 如果学委本人已经是系统里的用户（比如管理员），会直接复用该账号，不再新建。", False),
        ("6. 班级名称重复时不会重复建班，只补充缺失信息；学生按姓名（或姓名+学号）去重。", False),
        ("", False),
        ("示例（请勿直接粘贴到数据表里）：", True),
        ("班级名称：24级大数据管理与应用1班 / 年级：24级 / 专业：大数据管理与应用 / 辅导员：张老师 / 应到人数：45 / 学委姓名：张三", False),
        ("学生名册：24级大数据管理与应用1班 / 张三 / 2024010101 / 是", False),
    ]
    for i, (text, bold) in enumerate(lines, start=1):
        ws3.cell(row=i, column=1, value=text)
        if bold:
            ws3.cell(row=i, column=1).font = openpyxl.styles.Font(bold=True, size=12, color="0F766E")
        else:
            ws3.cell(row=i, column=1).font = note_font
    ws3.column_dimensions["A"].width = 92

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    fname = "早自习_班级学委名册_导入模板.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": "attachment; filename*=UTF-8''" + quote(fname)},
    )


def _norm_cell(v):
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v).strip()


def _find_header(ws, must_any):
    """在前 12 行里找表头行，返回 (行号, 表头列表)。"""
    limit = min(12, ws.max_row or 1)
    for i in range(1, limit + 1):
        cells = [_norm_cell(ws.cell(row=i, column=j).value) for j in range(1, (ws.max_column or 1) + 1)]
        joined = "".join(cells)
        if all(k in joined for k in must_any):
            return i, cells
    return 0, []


def _map_cols(headers, mapping):
    m = {}
    used = set(m.values())
    for idx, h in enumerate(headers):
        for key, field in mapping:
            if key in h and field not in used:
                m[field] = idx
                used.add(field)
                break
    return m


def _cell(row, cols, field):
    idx = cols.get(field)
    if idx is None or idx >= len(row):
        return ""
    return _norm_cell(row[idx])


@app.post("/api/early/import_plan")
async def early_import_plan(file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
    """一次性导入：班级信息 + 全班名册 + 学委（自动建号或复用已有账号）。"""
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="只有管理员可以批量导入")

    raw = await file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="文件为空")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    except Exception:
        raise HTTPException(status_code=400, detail="无法解析文件，请使用下载的 .xlsx 模板")

    ws_class = None
    ws_stu = None
    for name in wb.sheetnames:
        if PLAN_CLASS_SHEET in name or ("班级" in name and "名册" not in name and "学生" not in name):
            ws_class = wb[name]
        elif "名册" in name or "学生" in name:
            ws_stu = wb[name]
    if ws_class is None and ws_stu is None:
        raise HTTPException(status_code=400, detail="没有找到「班级与学委」或「学生名册」工作表")

    cur = conn.cursor()
    today_iso = datetime.now().isoformat()

    classes_created = 0
    classes_existed = 0
    students_added = 0
    students_duplicated = 0
    errors = []
    warnings = []
    pending_tutor = {}   # class_name -> {name, username, password, source}
    class_headcount = {}  # class_name -> 应到
    seen_class = set()    # 已统计过的班级，避免名册每行重复计数

    def ensure_class(class_name, grade="", major="", headcount=0, counselor=""):
        nonlocal classes_created, classes_existed
        first = class_name not in seen_class
        seen_class.add(class_name)
        cur.execute("SELECT id, headcount, counselor FROM early_classes WHERE class_name = ?", (class_name,))
        row = cur.fetchone()
        if row:
            if first:
                classes_existed += 1
            updates, params = [], []
            if grade:
                updates.append("grade = ?"); params.append(grade)
            if major:
                updates.append("major = ?"); params.append(major)
            if counselor and counselor != (row["counselor"] if "counselor" in row.keys() else ""):
                updates.append("counselor = ?"); params.append(counselor)
            if headcount and headcount > (row["headcount"] or 0):
                updates.append("headcount = ?"); params.append(headcount)
            if updates:
                params.append(row["id"])
                cur.execute("UPDATE early_classes SET " + ", ".join(updates) + " WHERE id = ?", params)
            return row["id"], False
        cid = str(uuid.uuid4())
        cur.execute("INSERT INTO early_classes (id, class_name, grade, major, counselor, headcount) VALUES (?,?,?,?,?,?)",
                    (cid, class_name, grade, major, counselor, headcount or 0))
        if first:
            classes_created += 1
        return cid, True

    # ---------- 班级表 ----------
    if ws_class is not None:
        hrow, headers = _find_header(ws_class, ["班级"])
        if hrow:
            cols = _map_cols(headers, [
                ("班级名称", "class_name"), ("班级", "class_name"),
                ("年级", "grade"), ("专业", "major"), ("辅导员", "counselor"),
                ("应到", "headcount"), ("人数", "headcount"),
                ("学委姓名", "tutor_name"),
                ("学委账号", "tutor_username"), ("账号", "tutor_username"),
                ("密码", "tutor_password"),
                ("学委", "tutor_name"),
            ])
            for r in range(hrow + 1, (ws_class.max_row or hrow) + 1):
                row = [_norm_cell(ws_class.cell(row=r, column=j).value) for j in range(1, (ws_class.max_column or 1) + 1)]
                name = _cell(row, cols, "class_name")
                if not name or name.startswith("#"):
                    continue
                try:
                    hc = int(float(_cell(row, cols, "headcount") or 0))
                except Exception:
                    hc = 0
                cid, _ = ensure_class(name, _cell(row, cols, "grade"), _cell(row, cols, "major"), hc,
                                      _cell(row, cols, "counselor"))
                class_headcount[name] = hc
                tname = _cell(row, cols, "tutor_name")
                if tname:
                    pending_tutor[name] = {
                        "name": tname,
                        "username": _cell(row, cols, "tutor_username"),
                        "password": _cell(row, cols, "tutor_password"),
                        "source": "班级表",
                    }

    # ---------- 学生名册 ----------
    if ws_stu is not None:
        hrow, headers = _find_header(ws_stu, ["姓名"])
        if hrow:
            cols = _map_cols(headers, [
                ("班级", "class_name"), ("姓名", "name"), ("学号", "student_no"),
                ("是否学委", "is_tutor"), ("学委", "is_tutor"),
            ])
            for r in range(hrow + 1, (ws_stu.max_row or hrow) + 1):
                row = [_norm_cell(ws_stu.cell(row=r, column=j).value) for j in range(1, (ws_stu.max_column or 1) + 1)]
                cname = _cell(row, cols, "class_name")
                sname = _cell(row, cols, "name")
                sno = _cell(row, cols, "student_no")
                if not cname or not sname:
                    continue
                cid, _ = ensure_class(cname)
                if sno:
                    cur.execute("SELECT id FROM early_students WHERE class_id = ? AND name = ? AND student_no = ?",
                                (cid, sname, sno))
                else:
                    cur.execute("SELECT id FROM early_students WHERE class_id = ? AND name = ?", (cid, sname))
                if cur.fetchone():
                    students_duplicated += 1
                else:
                    cur.execute("INSERT INTO early_students (id, class_id, name, student_no, status, created_at) VALUES (?,?,?,?,?,?)",
                                (str(uuid.uuid4()), cid, sname, sno, "正常", today_iso))
                    students_added += 1
                flag = _cell(row, cols, "is_tutor").lower()
                if flag in ("是", "y", "yes", "1", "true", "√", "对"):
                    prev = pending_tutor.get(cname)
                    if prev and prev["name"] and prev["name"] != sname:
                        warnings.append(f"{cname}：班级表填的学委是「{prev['name']}」，名册里标的是「{sname}」，已按名册标记处理")
                    pending_tutor[cname] = {"name": sname, "username": "", "password": "", "source": "名册标记"}

    # 名册人数补齐应到
    cur.execute("SELECT class_id, COUNT(*) AS n FROM early_students GROUP BY class_id")
    counts = {r["class_id"]: r["n"] for r in cur.fetchall()}
    cur.execute("SELECT id, class_name, headcount FROM early_classes")
    for c in cur.fetchall():
        n = counts.get(c["id"], 0)
        if n and n > (c["headcount"] or 0):
            cur.execute("UPDATE early_classes SET headcount = ? WHERE id = ?", (n, c["id"]))

    # ---------- 学委建号 / 复用 ----------
    tutors = []
    for cname, info in pending_tutor.items():
        cur.execute("SELECT id FROM early_classes WHERE class_name = ?", (cname,))
        c = cur.fetchone()
        if not c:
            errors.append(f"{cname}：班级未建立，学委未处理")
            continue
        cid = c["id"]
        cur.execute("SELECT id FROM users WHERE class_id = ? AND role = 'class_admin'", (cid,))
        if cur.fetchone():
            tutors.append({"class_name": cname, "name": info["name"], "username": "",
                           "password": "", "mode": "skipped", "note": "该班已有学委账号，保持不变"})
            continue

        cur.execute("""SELECT id, username, role, class_id FROM users
                       WHERE real_name = ?
                       ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'user' THEN 1 ELSE 2 END""",
                    (info["name"],))
        cand = cur.fetchone()
        if cand:
            if cand["role"] == "class_admin" and (cand["class_id"] or "") not in ("", cid):
                tutors.append({"class_name": cname, "name": info["name"], "username": cand["username"],
                               "password": "", "mode": "conflict",
                               "note": "该用户已是其他班级学委，未改动"})
                continue
            if cand["role"] == "admin":
                cur.execute("UPDATE users SET class_id = ? WHERE id = ?", (cid, cand["id"]))
                note = "复用管理员账号，权限不变，仅绑定该班"
            elif cand["role"] == "class_admin":
                cur.execute("UPDATE users SET class_id = ? WHERE id = ?", (cid, cand["id"]))
                note = "复用已有学委账号"
            else:
                cur.execute("UPDATE users SET role = 'class_admin', class_id = ? WHERE id = ?", (cid, cand["id"]))
                note = "已有普通用户账号，已升级为学委"
            if info["username"] and info["username"] != cand["username"]:
                warnings.append(f"{cname}：模板里写的账号「{info['username']}」与「{info['name']}」已有账号「{cand['username']}」不同，已复用已有账号")
            tutors.append({"class_name": cname, "name": info["name"], "username": cand["username"],
                           "password": "", "mode": "reused", "note": note})
            continue

        base = info["username"] or name_to_username(info["name"])
        if not base:
            errors.append(f"{cname}：学委姓名为空，未创建账号")
            continue
        cur.execute("SELECT id FROM users WHERE username = ?", (base,))
        username = unique_username(cur, base) if cur.fetchone() else base
        pwd = info["password"] or "123456"
        cur.execute("""INSERT INTO users (id, username, password_hash, real_name, department, role, class_id, status)
                       VALUES (?,?,?,?,?,?,?, 'approved')""",
                    (str(uuid.uuid4()), username, hash_password(pwd), info["name"], "", "class_admin", cid))
        tutors.append({"class_name": cname, "name": info["name"], "username": username,
                       "password": pwd, "mode": "created", "note": "新建账号"})

    conn.commit()

    if not classes_created and not classes_existed and not ws_stu:
        errors.append("没有读到有效数据，请检查模板表头和内容")

    return {
        "success": True,
        "classes_created": classes_created,
        "classes_existed": classes_existed,
        "students_added": students_added,
        "students_duplicated": students_duplicated,
        "tutors": tutors,
        "warnings": warnings,
        "errors": errors,
    }


# ==================== 超期未归还提醒（后台定时任务） ====================
def _overdue_tick_once():
    with _db_session_guard():
        try:
            conn = sqlite3.connect(DATABASE_FILE)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA foreign_keys=ON")
                cur = conn.cursor()
                cutoff = (datetime.now() - timedelta(hours=24)).isoformat()
                cur.execute("""
                    SELECT t.id, t.material_id, t.quantity, t.borrowed_at, t.user_id,
                           t.reminded_at, m.name as material_name,
                           u.real_name, u.email
                    FROM transactions t
                    JOIN materials m ON t.material_id = m.id
                    JOIN users u ON t.user_id = u.id
                    WHERE t.type='borrow' AND t.status='active' AND t.need_return=1
                      AND t.borrowed_at < ?
                      AND (t.reminded_at = '' OR t.reminded_at IS NULL OR t.reminded_at < ?)
                      AND u.email != '' AND u.email IS NOT NULL
                """, (cutoff, cutoff))
                rows = cur.fetchall()
                for row in rows:
                    send_overdue_remind_async(
                        row["email"], row["real_name"] or "用户",
                        row["material_name"], row["quantity"], row["borrowed_at"]
                    )
                    cur.execute("UPDATE transactions SET reminded_at=? WHERE id=?",
                                (datetime.now().isoformat(), row["id"]))
                conn.commit()
            finally:
                conn.close()
            if rows:
                print(f"[超期提醒] 已发送 {len(rows)} 封提醒邮件")
        except Exception as e:
            print(f"[超期提醒任务异常] {e}")


def overdue_reminder_worker():
    """后台线程：每小时检查一次超期24小时未归还的记录，发邮件提醒"""
    while True:
        time.sleep(3600)
        if SMTP_ENABLED:
            _overdue_tick_once()


# 启动后台提醒线程（守护线程，随主进程退出）
_overdue_thread = threading.Thread(target=overdue_reminder_worker, daemon=True)
_overdue_thread.start()

# ==================== 启动 ====================
# ---------- 就业材料上报 + WPS 多维表格云端图片归档 ----------

EMP_SYNC_WORKER_DISABLE = os.environ.get('EMP_SYNC_WORKER_DISABLE', '') == '1'
_EMP_WORKER_STARTED = False
_EMP_WORKER_LOCK = threading.Lock()
_EMP_URL_CACHE = {}
EMP_MAX_FILES = 9
EMP_MAX_RAW_BYTES = 12 * 1024 * 1024
EMP_THUMB_KEEP_SECONDS = 30 * 24 * 3600


def _emp_connect():
    conn = sqlite3.connect(DATABASE_FILE, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    conn.execute('PRAGMA busy_timeout = 30000')
    return conn


def _emp_now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _emp_abs_from_url(u):
    prefix = '/uploads/'
    u = (u or '').strip().replace('\\', '/')
    if not u.startswith(prefix):
        return ''
    rel = u[len(prefix):].lstrip('/')
    if not rel.startswith('employment_pending/') and not rel.startswith('employment_thumbs/'):
        return ''
    base = os.path.realpath(UPLOAD_DIR)
    full = os.path.realpath(os.path.join(base, rel))
    if os.path.commonpath([base, full]) != base:
        return ''
    return full


def _emp_unlink(url):
    p = _emp_abs_from_url(url)
    if p and os.path.isfile(p):
        try:
            os.remove(p)
        except OSError:
            pass


def _emp_get_cfg(conn=None):
    own = conn is None
    c = conn or _emp_connect()
    try:
        keys = ('wps_emp_webhook', 'wps_emp_token', 'wps_emp_sheet', 'wps_emp_enabled', 'wps_emp_sheet_url')
        vals = {}
        for k in keys:
            r = c.execute('SELECT value FROM config WHERE key=?', (k,)).fetchone()
            vals[k] = (r[0] if r else '') or ''
        return {
            'webhook': vals['wps_emp_webhook'].strip() or os.environ.get('WPS_AIRSCRIPT_WEBHOOK', '').strip(),
            'token': vals['wps_emp_token'].strip() or os.environ.get('WPS_AIRSCRIPT_TOKEN', '').strip(),
            'sheet': vals['wps_emp_sheet'].strip() or os.environ.get('WPS_EMP_SHEET', '').strip() or '就业材料上报',
            'sheet_url': vals['wps_emp_sheet_url'].strip() or os.environ.get('WPS_EMP_SHEET_URL', '').strip(),
            'enabled': (vals['wps_emp_enabled'] if vals['wps_emp_enabled'] else ('1' if vals['wps_emp_webhook'] else '')) == '1',
        }
    finally:
        if own:
            c.close()


def _emp_validate_webhook(url):
    u = (url or '').strip()
    parts = urlsplit(u)
    host = (parts.hostname or '').lower()
    local_test = host in ('127.0.0.1', 'localhost')
    if not u or parts.username or parts.password:
        raise HTTPException(status_code=400, detail='webhook 地址格式不正确')
    if not local_test:
        if parts.scheme != 'https' or not (host == 'kdocs.cn' or host.endswith('.kdocs.cn') or host == 'wps.cn' or host.endswith('.wps.cn')):
            raise HTTPException(status_code=400, detail='请填写从 WPS 脚本编辑器复制的官方 https://www.kdocs.cn/... 地址')
        if '/script/' not in parts.path or not parts.path.rstrip('/').endswith('/sync_task'):
            raise HTTPException(status_code=400, detail='链接看起来不像「同步执行脚本」的 webhook 地址，请以 /sync_task 结尾')
    return u


def _wps_parse_result(payload):
    if not isinstance(payload, dict):
        raise RuntimeError('WPS 返回内容不是有效的 JSON 对象')
    status_val = payload.get('status')
    err = payload.get('error') or ''
    if status_val and status_val != 'finished':
        details = payload.get('error_details') or {}
        msg = err or details.get('msg') or status_val
        raise RuntimeError('WPS 脚本没有正常跑完：' + str(msg)[:300])
    if err:
        raise RuntimeError('WPS 脚本报错：' + str(err)[:300])
    data = payload.get('data')
    result = data.get('result') if isinstance(data, dict) else data
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except Exception:
            pass
        if isinstance(result, str):
            try:
                result = json.loads(result)
            except Exception:
                pass
    if not isinstance(result, dict):
        raise RuntimeError('WPS 脚本返回值格式不对（请确认脚本最后是 return JSON.stringify(...)）')
    if not result.get('ok'):
        raise RuntimeError(str(result.get('message') or 'WPS 脚本返回失败')[:400])
    return result


def _call_wps_script(cfg, argv, timeout=150):
    import socket
    url = _emp_validate_webhook(cfg.get('webhook'))
    token = (cfg.get('token') or '').strip()
    if not token:
        raise RuntimeError('还没有填写脚本令牌（AirScript-Token）')
    body = json.dumps({'Context': {'argv': dict(argv or {})}}, ensure_ascii=False).encode('utf-8')
    req = __import__('urllib.request', fromlist=['Request']).Request(
        url, data=body, method='POST',
        headers={'Content-Type': 'application/json', 'AirScript-Token': token}
    )
    try:
        with __import__('urllib.request', fromlist=['urlopen']).urlopen(req, timeout=timeout) as resp:
            raw = resp.read(12 * 1024 * 1024)
    except Exception as e:
        # HTTPError 也是文件类对象：把 WPS 返回的具体错误正文读出来，避免只看到“401”三个字
        code = getattr(e, 'code', None)
        if code is not None:
            detail_txt = ''
            try:
                raw_err = e.read(4000).decode('utf-8', 'ignore').strip()
                try:
                    j = json.loads(raw_err)
                    detail_txt = str(j.get('msg') or j.get('message') or j.get('error') or j.get('error_description') or raw_err)
                except Exception:
                    detail_txt = raw_err
            except Exception:
                pass
            detail_txt = ' '.join(str(detail_txt).split())[:260]
            if code in (401, 403):
                msg = 'WPS 拒绝了连接（HTTP ' + str(code) + '）：脚本令牌错误或已过期，或令牌不属于这个 webhook 对应的脚本。'
            elif code == 404:
                msg = 'WPS 地址不存在（HTTP 404）：请确认复制的是多维表格脚本的 webhook 地址。'
            else:
                msg = 'WPS 返回 HTTP ' + str(code) + ' 错误。'
            if detail_txt and detail_txt not in msg:
                msg += ' WPS 提示：' + detail_txt
            raise RuntimeError(msg)
        reason = getattr(e, 'reason', None)
        is_timeout = isinstance(e, (TimeoutError, socket.timeout)) or isinstance(reason, (TimeoutError, socket.timeout)) or 'timed out' in str(e).lower() or 'timeout' in str(e).lower()
        if is_timeout:
            raise RuntimeError('连接 WPS 超过 ' + str(timeout) + ' 秒没有回复：请确认脚本已保存、环境是 AirScript 1.0，以及服务器可以正常访问外网；本地原图不受影响。')
        raise RuntimeError('连接不到 WPS 服务器：' + (str(reason or e)[:200]) + '。请检查服务器外网网络和 webhook 地址。')
    try:
        parsed = json.loads(raw.decode('utf-8'))
    except Exception:
        raise RuntimeError('WPS 返回了无法识别的内容（请确认 webhook 地址来自多维表格脚本，且脚本没有被停用）')
    return _wps_parse_result(parsed)


def _wps_script_text():
    # 供用户粘贴到多维表格「文档共享脚本」；所有返回值统一 JSON.stringify，便于后端可靠解析
    return r"""// 城治就业材料上报 → WPS 多维表格同步脚本（AirScript 1.0）
// 使用位置：金山文档 → 新建多维表格 → 更多 → 脚本 → AirScript脚本 → 新建脚本（默认 1.0）
// 粘贴后保存，点「复制脚本 webhook」，并在脚本编辑器右上角令牌图标创建脚本令牌
function out(obj) { return JSON.stringify(obj); }
function txt(v) { return v === undefined || v === null ? '' : String(v); }

function findSheetInfo(name) {
  var list = Application.Sheet.GetSheets() || [];
  for (var i = 0; i < list.length; i++) {
    if (txt(list[i].name) === name) return { id: list[i].id, name: txt(list[i].name) };
  }
  return null;
}

function ensureSheet(name) {
  var info = findSheetInfo(name);
  if (!info) {
    Application.Sheet.CreateSheet({
      Name: name,
      Fields: [
        { name: '上报编号', type: 'MultiLineText' },
        { name: '填报人', type: 'MultiLineText' },
        { name: '登录账号', type: 'MultiLineText' },
        { name: '专业', type: 'MultiLineText' },
        { name: '材料类别', type: 'MultiLineText' },
        { name: '企业/单位', type: 'MultiLineText' },
        { name: '材料份数', type: 'Number' },
        { name: '相关链接', type: 'MultiLineText' },
        { name: '备注', type: 'MultiLineText' },
        { name: '上传时间', type: 'MultiLineText' },
        { name: '图片张数', type: 'Number' },
        { name: '材料图片', type: 'Attachment' }
      ],
      Views: [{ name: '表格视图', type: 'Grid' }]
    });
    info = findSheetInfo(name);
  }
  if (!info) throw new Error('未找到数据表：' + name);
  var defs = [
    ['上报编号', 'MultiLineText'], ['填报人', 'MultiLineText'], ['登录账号', 'MultiLineText'],
    ['专业', 'MultiLineText'], ['材料类别', 'MultiLineText'], ['企业/单位', 'MultiLineText'],
    ['材料份数', 'Number'], ['相关链接', 'MultiLineText'], ['备注', 'MultiLineText'],
    ['上传时间', 'MultiLineText'], ['图片张数', 'Number'], ['材料图片', 'Attachment']
  ];
  try {
    var existing = Application.Field.GetFields({ SheetId: info.id }) || [];
    var has = {};
    for (var i = 0; i < existing.length; i++) has[txt(existing[i].name)] = true;
    var add = [];
    for (var j = 0; j < defs.length; j++) {
      if (!has[defs[j][0]]) add.push({ name: defs[j][0], type: defs[j][1] });
    }
    if (add.length) Application.Field.CreateFields({ SheetId: info.id, Fields: add });
  } catch (e) {}
  return info;
}

function sheetObj(nameOrId) {
  try {
    var list = Application.Sheet.GetSheets() || [];
    for (var i = 0; i < list.length; i++) {
      if (txt(list[i].id) === txt(nameOrId) || txt(list[i].name) === txt(nameOrId)) {
        return Application.Sheets(txt(list[i].name));
      }
    }
  } catch (e) {}
  return Application.Sheets(nameOrId);
}

var curSheetName = '就业材料上报';
function attRange(recId, withAt) {
  var col = withAt ? '@材料图片' : '材料图片';
  return sheetObj(curSheetName).RecordRange(String(recId), col);
}

function writeAtt(recId, files) {
  if (!files || !files.length) return;
  var items = [];
  for (var i = 0; i < files.length; i++) {
    var f = files[i];
    items.push({
      fileData: f.data_url || ('data:' + (f.mime || 'image/jpeg') + ';base64,' + f.base64),
      fileName: f.name || ('image_' + i + '.jpg')
    });
  }
  var val = DBCellValue(items);
  try { attRange(recId, true).Value = val; }
  catch (e) { attRange(recId, false).Value = val; }
}

function collectAtt(v, result, depth) {
  if (!v || depth > 6) return;
  if (Object.prototype.toString.call(v) === '[object Array]') {
    for (var i = 0; i < v.length; i++) collectAtt(v[i], result, depth + 1);
    return;
  }
  if (typeof v === 'object') {
    var url = v.LinkUrl || v.linkUrl || '';
    if (url) {
      result.push({ name: txt(v.FileName || v.fileName || 'image.jpg'), url: txt(url) });
      return;
    }
    for (var k in v) {
      if (Object.prototype.hasOwnProperty.call(v, k)) collectAtt(v[k], result, depth + 1);
    }
  }
}

function readAtt(recId) {
  var raw;
  try { raw = attRange(recId, true).Value; }
  catch (e) { raw = attRange(recId, false).Value; }
  var result = [];
  collectAtt(raw, result, 0);
  return result;
}

function findBySubmissionId(sid, subId) {
  try {
    var r = Application.Record.GetRecords({
      SheetId: sid, MaxRecords: 2,
      Filter: { mode: 'AND', criteria: [{ field: '上报编号', op: 'Equals', values: [String(subId)] }] }
    });
    var arr = r && r.records ? r.records : [];
    if (arr.length) return txt(arr[0].id || arr[0].recordId);
  } catch (e) {}
  try {
    var r2 = Application.Record.GetRecords({ SheetId: sid, MaxRecords: 200, Fields: ['上报编号'] });
    var arr2 = r2 && r2.records ? r2.records : [];
    for (var i = 0; i < arr2.length; i++) {
      var f = arr2[i].fields || {};
      if (txt(f['上报编号']) === String(subId)) return txt(arr2[i].id);
    }
  } catch (e2) {}
  return '';
}

function extractNewId(res) {
  if (!res) return '';
  if (res.records && res.records[0]) return txt(res.records[0].id || res.records[0].recordId);
  if (Object.prototype.toString.call(res) === '[object Array]' && res[0]) return txt(res[0].id || res[0].recordId || res[0].Id);
  return txt(res.id || res.recordId || res.RecordId);
}

function handle() {
  var a = Context.argv || {};
  var sheetName = a.sheet_name || '就业材料上报';
  curSheetName = sheetName;
  if (a.action === 'ping') {
    var info0 = ensureSheet(sheetName);
    return { ok: true, message: '连接成功，工作表已准备好：' + sheetName, sheet_id: txt(info0.id), sheet_name: sheetName };
  }
  var subId = txt(a.submission_id);
  if (!subId) return { ok: false, message: '缺少上报编号 submission_id' };
  var info = ensureSheet(sheetName);
  curSheetName = info.name;

  if (a.action === 'urls') {
    var rid0 = txt(a.record_id);
    if (!rid0) return { ok: false, message: '缺少 WPS 记录编号 record_id' };
    return { ok: true, files: readAtt(rid0) };
  }

  if (a.action === 'sync') {
    var files = a.files || [];
    if (typeof files === 'string') files = JSON.parse(files);
    var fields = {
      '上报编号': subId,
      '填报人': txt(a.uploader_name),
      '登录账号': txt(a.uploader_username),
      '专业': txt(a.major),
      '材料类别': txt(a.category),
      '企业/单位': txt(a.company_name),
      '材料份数': Number(a.item_count || 1),
      '相关链接': txt(a.links),
      '备注': txt(a.remark),
      '上传时间': txt(a.created_at),
      '图片张数': files.length ? files.length : Number(a.image_count || 0)
    };
    var recId = findBySubmissionId(info.id, subId);
    if (recId) {
      Application.Record.UpdateRecords({ SheetId: info.id, Records: [{ id: recId, fields: fields }] });
    } else {
      var created = Application.Record.CreateRecords({ SheetId: info.id, Records: [{ fields: fields }] });
      recId = extractNewId(created) || findBySubmissionId(info.id, subId);
    }
    if (!recId) throw new Error('已提交新增命令，但没拿到记录编号；重试会按上报编号去重，不会产生重复行');
    writeAtt(recId, files);
    var saved = files.length ? readAtt(recId) : [];
    if (files.length && saved.length < files.length) {
      throw new Error('附件回读数量不一致：应传 ' + files.length + ' 张，WPS 读到 ' + saved.length + ' 张；服务器原图不删除');
    }
    return { ok: true, record_id: txt(recId), attachment_count: files.length ? saved.length : 0, sheet_name: curSheetName };
  }
  return { ok: false, message: '不支持的 action：' + txt(a.action) };
}

try {
  return out(handle());
} catch (e) {
  return out({ ok: false, message: txt(e && e.message ? e.message : e) });
}"""


def _emp_compress_image(raw, original_name):
    if len(raw) > EMP_MAX_RAW_BYTES:
        raise HTTPException(status_code=413, detail='单张图片不能超过 12MB：' + (original_name or ''))
    if not _HAS_QRCODE or _PILImage is None:
        raise HTTPException(status_code=500, detail='服务器未安装图片处理组件')
    try:
        from PIL import ImageOps
        im = _PILImage.open(io.BytesIO(raw))
        im.load()
        im = ImageOps.exif_transpose(im)
        im.thumbnail((1800, 1800), _PILImage.LANCZOS)
        if im.mode in ('RGBA', 'LA', 'P'):
            bg = _PILImage.new('RGB', im.size, (255, 255, 255))
            if im.mode == 'P':
                im = im.convert('RGBA')
            bg.paste(im, mask=im.split()[-1] if im.mode == 'RGBA' else None)
            im = bg
        elif im.mode != 'RGB':
            im = im.convert('RGB')
        quality = 84
        buf = io.BytesIO()
        while True:
            buf = io.BytesIO()
            im.save(buf, 'JPEG', quality=quality, optimize=True)
            if buf.tell() <= 1100 * 1024 or quality <= 55:
                break
            quality -= 8
        data = buf.getvalue()
        t = im.copy()
        t.thumbnail((360, 360), _PILImage.LANCZOS)
        tbuf = io.BytesIO()
        t.save(tbuf, 'JPEG', quality=70, optimize=True)
        base_name = os.path.splitext(os.path.basename(original_name or '图片'))[0][:60] or '图片'
        clean_name = re.sub(r'[\r\n"/\\<>]+', '_', base_name) + '.jpg'
        return data, tbuf.getvalue(), clean_name
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail='有文件不是可识别的图片格式：' + (original_name or ''))


def _emp_image_brief(row, token):
    return {
        'id': row['id'], 'name': row['original_name'], 'size_bytes': row['size_bytes'],
        'in_wps': bool(row['in_wps']), 'sort_order': row['sort_order'], 'has_local': bool((row['local_url'] or '').strip()),
        'thumb_api': f"/api/employment/images/{row['id']}/file?thumb=1&token={quote(token)}",
        'full_api': f"/api/employment/images/{row['id']}/file?token={quote(token)}",
    }


def _emp_sub_brief(conn, row, token, include_images=True):
    d = dict(row)
    cnt_row = conn.execute('SELECT COUNT(*) FROM emp_images WHERE submission_id=?', (d['id'],)).fetchone()
    d['image_count'] = cnt_row[0] if cnt_row else 0
    status_map = {
        'pending': '待转存到WPS', 'syncing': '正在转存到WPS',
        'synced': '已存入WPS', 'failed': '转存失败待重试', 'manual': 'Excel台账 · 无需转存图片'
    }
    d['wps_status_text'] = status_map.get(d.get('wps_sync_status'), d.get('wps_sync_status') or '')
    d['links_list'] = [x.strip() for x in (d.get('links') or '').splitlines() if x.strip()][:20]
    if include_images:
        rows = conn.execute('SELECT * FROM emp_images WHERE submission_id=? ORDER BY sort_order, created_at', (d['id'],)).fetchall()
        d['images'] = [_emp_image_brief(r, token) for r in rows]
    return d


def _emp_build_where(q='', major='', category='', date_from='', date_to='', sync_status='', review_status='', user_id=''):
    conds, params = [], []
    if major:
        conds.append('s.major = ?'); params.append(major)
    if category:
        conds.append('s.category = ?'); params.append(category)
    if review_status:
        conds.append('s.review_status = ?'); params.append(review_status)
    if sync_status:
        conds.append('s.wps_sync_status = ?'); params.append(sync_status)
    if user_id:
        conds.append('s.user_id = ?'); params.append(user_id)
    if date_from and re.match(r'^\d{4}-\d{2}-\d{2}$', date_from):
        conds.append('s.created_at >= ?'); params.append(date_from + ' 00:00:00')
    if date_to and re.match(r'^\d{4}-\d{2}-\d{2}$', date_to):
        try:
            end_dt = (datetime.strptime(date_to, '%Y-%m-%d') + timedelta(days=1)).strftime('%Y-%m-%d %H:%M:%S')
            conds.append('s.created_at < ?'); params.append(end_dt)
        except Exception:
            pass
    q = (q or '').strip()[:80]
    if q:
        like = '%' + q + '%'
        conds.append('(s.uploader_name LIKE ? OR s.uploader_username LIKE ? OR s.company_name LIKE ? OR s.remark LIKE ? OR s.department LIKE ?)')
        params.extend([like, like, like, like, like])
    return (' AND '.join(conds) if conds else '1=1'), params


@app.get('/api/employment/meta')
def emp_meta(conn=Depends(get_db), user=Depends(get_current_user)):
    cfg = _emp_get_cfg(conn)
    majors = [r[0] for r in conn.execute("SELECT DISTINCT major FROM emp_submissions WHERE major<>'' ORDER BY major LIMIT 100").fetchall()]
    cats = [r[0] for r in conn.execute("SELECT DISTINCT category FROM emp_submissions WHERE category<>'' ORDER BY category LIMIT 100").fetchall()]
    default_majors = ['计算机科学与技术', '软件工程', '大数据管理与应用', '物联网工程', '区块链工程', '数据科学与大数据技术', '城市管理', '数字媒体技术']
    default_cats = ['就业协议/三方协议', '劳动合同', 'Offer/录用截图', '实习转正材料', '灵活就业证明', '升学/考公证明', '其他就业材料']
    return {
        'wps_enabled': bool(cfg['enabled'] and cfg['webhook'] and cfg['token']),
        'wps_configured': bool(cfg['webhook'] and cfg['token']),
        'major_suggestions': list(dict.fromkeys(default_majors + majors)),
        'category_suggestions': list(dict.fromkeys(default_cats + cats)),
        'is_admin': user.get('role') == 'admin',
        'can_submit': can_submit_emp(user),
        'can_manage': can_submit_emp(user),
        'is_teacher': is_teacher_account(user),
        'college_name': TEACHER_COLLEGE,
        'college_short': TEACHER_COLLEGE_SHORT,
        'can_config_wps': bool(user.get('role') == 'admin' and user.get('username') == DATA_OWNER_USERNAME),
        'wps_sheet_url': cfg.get('sheet_url') or '',
    }


@app.post('/api/employment/submissions')
async def emp_create_submission(
    major: str = Form(...), category: str = Form(...),
    company_name: str = Form(''), item_count: int = Form(1),
    links: str = Form(''), remark: str = Form(''),
    files: List[UploadFile] = File(None),
    conn=Depends(get_db), user=Depends(get_current_user)
):
    if not can_submit_emp(user):
        raise HTTPException(status_code=403, detail='就业材料仅限教师或总管账号（周新越）上报；其他账号请查看相关记录')
    major = (major or '').strip()[:50]
    category = (category or '').strip()[:50]
    company_name = (company_name or '').strip()[:100]
    remark = (remark or '').strip()[:1000]
    if not major or not category:
        raise HTTPException(status_code=400, detail='专业和材料类别都要填写')
    if item_count < 1 or item_count > 99999:
        raise HTTPException(status_code=400, detail='材料份数请填写 1～99999 之间的数字')
    clean_links = []
    for line in (links or '').splitlines():
        line = line.strip()
        if not line:
            continue
        if len(line) > 600 or not line.lower().startswith(('http://', 'https://')):
            raise HTTPException(status_code=400, detail='材料链接每行一个，需以 http:// 或 https:// 开头')
        clean_links.append(line)
    if len(clean_links) > 20:
        raise HTTPException(status_code=400, detail='一次最多填写 20 条链接')
    real_files = [f for f in (files or []) if f and (f.filename or '').strip()]
    if len(real_files) > EMP_MAX_FILES:
        raise HTTPException(status_code=400, detail=f'一次最多上传 {EMP_MAX_FILES} 张图片')
    if not real_files and not clean_links:
        raise HTTPException(status_code=400, detail='请至少上传一张图片，或填写一条材料链接')

    sub_id = str(uuid.uuid4())
    now = _emp_now()
    pend_dir = os.path.join(UPLOAD_DIR, 'employment_pending')
    thumb_dir = os.path.join(UPLOAD_DIR, 'employment_thumbs')
    os.makedirs(pend_dir, exist_ok=True)
    os.makedirs(thumb_dir, exist_ok=True)
    saved_items, written_paths = [], []
    try:
        for idx, uf in enumerate(real_files):
            raw = await uf.read()
            jpg, thumb, clean_name = _emp_compress_image(raw, uf.filename)
            fid = str(uuid.uuid4())
            stored = f'{uuid.uuid4().hex}.jpg'
            lp = os.path.join(pend_dir, stored)
            tp = os.path.join(thumb_dir, fid + '.jpg')
            with open(lp, 'wb') as f:
                f.write(jpg)
            with open(tp, 'wb') as f:
                f.write(thumb)
            written_paths.extend([lp, tp])
            local_url = '/uploads/employment_pending/' + stored
            thumb_url = '/uploads/employment_thumbs/' + fid + '.jpg'
            saved_items.append((fid, clean_name, local_url, thumb_url, len(jpg), idx))
    except Exception:
        for p in written_paths:
            try: os.remove(p)
            except OSError: pass
        raise

    cfg = _emp_get_cfg(conn)
    wps_on = bool(cfg['enabled'] and cfg['webhook'] and cfg['token'])
    sync_msg = '已进入云端转存队列，本地原图在确认 WPS 收妥前不会删除' if wps_on else '已安全保存在服务器；管理员配置并开启 WPS 后会自动转存'
    try:
        cur = conn.cursor()
        uname = user.get('real_name') or user.get('username') or ''
        cur.execute('''INSERT INTO emp_submissions
            (id,user_id,uploader_name,uploader_username,department,major,category,company_name,item_count,links,remark,
             wps_sync_status,wps_sync_message,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
            (sub_id, user['id'], uname, user.get('username') or '', user.get('department') or '',
             major, category, company_name, item_count, '\n'.join(clean_links), remark,
             'pending', sync_msg, now, now))
        for fid, clean_name, local_url, thumb_url, sz, idx in saved_items:
            cur.execute('''INSERT INTO emp_images
                (id,submission_id,original_name,local_url,thumb_url,size_bytes,mime_type,sort_order,created_at)
                VALUES(?,?,?,?,?,?,?,?,?)''',
                (fid, sub_id, clean_name, local_url, thumb_url, sz, 'image/jpeg', idx, now))
        conn.commit()
    except Exception:
        for p in written_paths:
            try: os.remove(p)
            except OSError: pass
        raise

    if wps_on:
        threading.Thread(target=_sync_one_employment, args=(sub_id,), daemon=True).start()
    return {'success': True, 'id': sub_id, 'wps_queued': wps_on, 'message': '上报成功！' + sync_msg}


@app.get('/api/employment/my')
def emp_my(page: int = 1, page_size: int = 20, major: str = '', category: str = '',
           sync_status: str = '', conn=Depends(get_db), user=Depends(get_current_user)):
    _ensure_emp_worker()
    page = max(1, page); page_size = max(5, min(100, page_size))
    where, params = _emp_build_where(major=major, category=category, sync_status=sync_status, user_id=user['id'])
    total = conn.execute(f'SELECT COUNT(*) FROM emp_submissions s WHERE {where}', params).fetchone()[0]
    rows = conn.execute(f'SELECT * FROM emp_submissions s WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?',
                        params + [page_size, (page - 1) * page_size]).fetchall()
    token = ''
    try:
        token = str(user.get('token') or '')
    except Exception:
        pass
    # img URL 使用查询参数 token 由前端补当前登录 token；此处先返回 API 路径
    items = []
    for r in rows:
        d = _emp_sub_brief(conn, r, '', True)
        for im in d['images']:
            im['thumb_api'] = f"/api/employment/images/{im['id']}/file?thumb=1"
            im['full_api'] = f"/api/employment/images/{im['id']}/file"
        items.append(d)
    return {'items': items, 'total': total, 'page': page, 'page_size': page_size}


def _emp_admin_payload(conn, user, token, page, page_size, q, major, category, date_from, date_to, sync_status, review_status):
    page = max(1, int(page)); page_size = max(5, min(100, int(page_size)))
    base_where, base_params = _emp_build_where(q=q, major=major, category=category, date_from=date_from, date_to=date_to, review_status=review_status)
    full_where, full_params = _emp_build_where(q=q, major=major, category=category, date_from=date_from, date_to=date_to, sync_status=sync_status, review_status=review_status)
    total = conn.execute(f'SELECT COUNT(*) FROM emp_submissions s WHERE {full_where}', full_params).fetchone()[0]
    sums = conn.execute(f'''SELECT COALESCE(SUM(item_count),0), SUM(CASE WHEN wps_sync_status='synced' THEN 1 ELSE 0 END),
        SUM(CASE WHEN wps_sync_status IN ('pending','failed') THEN 1 ELSE 0 END)
        FROM emp_submissions s WHERE {full_where}''', full_params).fetchone()
    rows = conn.execute(f'SELECT * FROM emp_submissions s WHERE {full_where} ORDER BY created_at DESC LIMIT ? OFFSET ?',
                        full_params + [page_size, (page - 1) * page_size]).fetchall()
    items = []
    for r in rows:
        d = _emp_sub_brief(conn, r, '', False)
        imgs = conn.execute('SELECT id,original_name,size_bytes,in_wps FROM emp_images WHERE submission_id=? ORDER BY sort_order', (d['id'],)).fetchall()
        d['image_ids'] = [{'id': im['id'], 'name': im['original_name'], 'in_wps': bool(im['in_wps'])} for im in imgs]
        items.append(d)
    major_rows = [dict(r) for r in conn.execute(f'''SELECT major, COUNT(*) AS count, COALESCE(SUM(item_count),0) AS item_sum
        FROM emp_submissions s WHERE {base_where} GROUP BY major ORDER BY count DESC LIMIT 20''', base_params).fetchall()]
    cat_rows = [dict(r) for r in conn.execute(f'''SELECT category, COUNT(*) AS count, COALESCE(SUM(item_count),0) AS item_sum
        FROM emp_submissions s WHERE {base_where} GROUP BY category ORDER BY count DESC LIMIT 20''', base_params).fetchall()]
    uploader_rows = [dict(r) for r in conn.execute(f'''SELECT uploader_name, major, COUNT(*) AS count, COALESCE(SUM(item_count),0) AS item_sum,
        MAX(created_at) AS last_at FROM emp_submissions s WHERE {base_where}
        GROUP BY uploader_name, major ORDER BY last_at DESC LIMIT 30''', base_params).fetchall()]
    majors = [r[0] for r in conn.execute("SELECT DISTINCT major FROM emp_submissions WHERE major<>'' ORDER BY major LIMIT 100").fetchall()]
    cats = [r[0] for r in conn.execute("SELECT DISTINCT category FROM emp_submissions WHERE category<>'' ORDER BY category LIMIT 100").fetchall()]
    # 补当前页缩略图 URL（不在 list 返回大图列表，减少数据量）
    for it in items:
        it['thumbs'] = []
        for im in it['image_ids'][:4]:
            it['thumbs'].append({'id': im['id'], 'thumb_api': f"/api/employment/images/{im['id']}/file?thumb=1"})
    return {
        'items': items, 'total': total, 'page': page, 'page_size': page_size,
        'stats': {'count': total, 'item_sum': int(sums[0] or 0), 'synced': int(sums[1] or 0), 'pending_or_failed': int(sums[2] or 0)},
        'by_major': major_rows, 'by_category': cat_rows, 'by_uploader': uploader_rows,
        'majors': majors, 'categories': cats,
    }


@app.get('/api/employment/admin/list')
def emp_admin_list(page: int = 1, page_size: int = 20, q: str = '', major: str = '', category: str = '',
                   date_from: str = '', date_to: str = '', sync_status: str = '', review_status: str = '',
                   conn=Depends(get_db), user=Depends(get_current_user)):
    _ensure_emp_worker()
    out = _emp_admin_payload(conn, user, '', page, page_size, q, major, category, date_from, date_to, sync_status, review_status)
    out['can_manage'] = can_submit_emp(user)
    return out


@app.get('/api/employment/admin/export')
def emp_admin_export(q: str = '', major: str = '', category: str = '', date_from: str = '', date_to: str = '',
                     sync_status: str = '', review_status: str = '', scope: str = '',
                     conn=Depends(get_db), user=Depends(get_current_user)):
    # scope=mine 导出本人记录；全部台账导出仅教师或周新越本人
    if scope == 'mine':
        uid_filter = user['id']
    else:
        _require_emp_manage(user)
        uid_filter = ''
    where, params = _emp_build_where(q=q, major=major, category=category, date_from=date_from, date_to=date_to, sync_status=sync_status, review_status=review_status, user_id=uid_filter)
    rows = conn.execute(f'SELECT * FROM emp_submissions s WHERE {where} ORDER BY created_at DESC LIMIT 100000', params).fetchall()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '就业材料上报'
    ws.append(['序号', '填报人', '登录账号', '专业', '材料类别', '企业/单位', '材料份数', '图片张数', '相关链接', '备注', '上传时间', '审核状态', '审核说明', '云端存储状态', '最近存入WPS时间', '转存说明'])
    for row_no, r in enumerate(rows, 1):
        cnt = conn.execute('SELECT COUNT(*) FROM emp_images WHERE submission_id=?', (r['id'],)).fetchone()[0]
        status_text = {'pending': '待转存到WPS', 'syncing': '正在转存到WPS', 'synced': '已存入WPS', 'failed': '转存失败待重试', 'manual': 'Excel台账（无需转存图片）'}.get(r['wps_sync_status'], r['wps_sync_status'])
        ws.append([row_no, r['uploader_name'], r['uploader_username'], r['major'], r['category'], r['company_name'], r['item_count'], cnt,
                   (r['links'] or '').replace('\n', ' '), r['remark'], r['created_at'], r['review_status'], r['review_note'], status_text, r['last_sync_at'], r['wps_sync_message']])
    for col, w in {'A': 8, 'B': 12, 'C': 16, 'D': 20, 'E': 22, 'F': 24, 'G': 10, 'H': 10, 'I': 36, 'J': 30, 'K': 20, 'L': 12, 'M': 22, 'N': 20, 'O': 20, 'P': 42}.items():
        ws.column_dimensions[col].width = w
    tmpdir = tempfile.mkdtemp(prefix='emp_export_')
    path = os.path.join(tmpdir, 'emp.xlsx')
    wb.save(path)
    prefix_name = '我的就业材料上报_' if scope == 'mine' else '就业材料上报_'
    fname = quote(f"{prefix_name}{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx")
    return FileResponse(path, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        filename=f"emp_{datetime.now().strftime('%Y%m%d_%H%M')}.xlsx",
                        headers={'Content-Disposition': f"attachment; filename*=UTF-8''{fname}"},
                        background=BackgroundTask(lambda: shutil.rmtree(tmpdir, ignore_errors=True)))


def _emp_delete_record_core(conn, sub_id):
    r = conn.execute('SELECT * FROM emp_submissions WHERE id=?', (sub_id,)).fetchone()
    if not r:
        raise HTTPException(status_code=404, detail='这条记录已不存在（可能已被删除），刷新列表即可')
    imgs = conn.execute('SELECT local_url, thumb_url FROM emp_images WHERE submission_id=?', (sub_id,)).fetchall()
    freed, removed_files = 0, 0
    for im in imgs:
        for u in (im['local_url'], im['thumb_url']):
            if not u:
                continue
            p = _emp_abs_from_url(u)
            if p and os.path.isfile(p):
                try:
                    freed += os.path.getsize(p)
                    os.remove(p)
                    removed_files += 1
                except OSError:
                    pass
    conn.execute('DELETE FROM emp_images WHERE submission_id=?', (sub_id,))
    conn.execute('DELETE FROM emp_submissions WHERE id=?', (sub_id,))
    conn.commit()
    return r, freed, removed_files


@app.delete('/api/employment/submissions/{submission_id}')
def emp_delete_submission(submission_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    """仅教师或周新越本人账号可删除/管理就业记录；其他账号只读查看。"""
    r0 = conn.execute('SELECT user_id FROM emp_submissions WHERE id=?', (submission_id,)).fetchone()
    if not r0:
        raise HTTPException(status_code=404, detail='这条记录已不存在（可能已被删除），刷新列表即可')
    if not can_submit_emp(user):
        raise HTTPException(status_code=403, detail='就业材料仅教师或周新越本人账号可删除和管理记录，其他账号只能查看')
    r, freed, removed_files = _emp_delete_record_core(conn, submission_id)
    mb = round(freed / 1024 / 1024, 2)
    return {
        'success': True, 'id': submission_id, 'freed_bytes': freed, 'removed_files': removed_files,
        'message': f"已删除「{r['uploader_name']} - {r['category']}」记录" + (f"，并释放服务器空间 {mb} MB" if freed else ''),
        'wps_note': '若图片此前已存入 WPS 表格，WPS 表格里的那一行需到 WPS 中手动删除',
    }


EMP_IMPORT_HEADERS = ['填报人（登录账号或姓名）', '专业', '材料类别', '企业/单位', '材料份数', '上传日期(YYYY-MM-DD)', '材料链接（可空，多个用空格分开）', '审核状态（默认已提交）', '审核说明', '备注']


@app.get('/api/employment/admin/import-template')
def emp_import_template(user=Depends(get_current_user)):
    _require_emp_manage(user)
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = '就业材料导入'
    ws.append(EMP_IMPORT_HEADERS)
    widths = [24, 22, 22, 26, 10, 20, 36, 20, 22, 30]
    from openpyxl.styles import Font as _Font, PatternFill as _Fill
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + i)].width = w
        cell = ws.cell(1, i)
        cell.font = _Font(bold=True, color='FFFFFF')
        cell.fill = _Fill('solid', fgColor='4F46E5')
    ws.freeze_panes = 'A2'

    ws2 = wb.create_sheet('填写说明与示例')
    ws2.append(['填写项', '说明'])
    tips = [
        ('填报人（必填）', '优先填登录账号（如 liqing），也可填真实姓名；系统会自动匹配账号归属。匹配不到系统账号时，仍按你写的姓名记入台账。'),
        ('专业、材料类别（必填）', '这两列必须填写，例如：大数据管理与应用 / Offer/录用截图。留空的行会跳过并在结果里提示行号。'),
        ('企业/单位、材料份数', '选填；材料份数不填默认 1 份。'),
        ('上传日期', '选填，格式 2026-10-15；不填默认今天。适合把以前的历史材料补录成原日期。'),
        ('材料链接', '选填，http:// 或 https:// 开头，多个链接用空格或换行分开。'),
        ('审核状态', '只能填：已提交 / 已审核 / 已退回；不填默认「已提交」。'),
        ('关于图片与WPS', 'Excel 导入的是文字台账记录（不带服务器图片），云端状态统一标为「Excel台账·无需转存图片」，不会进入图片转存队列，也不会卡在“待转存”。'),
        ('防重复', '网页上默认勾选“跳过完全重复的记录”（同填报人、同专业、同类别、同单位、同日期视为重复）。导出的 Excel 也可以直接修改后再导入。'),
    ]
    for row in tips:
        ws2.append(list(row))
    ws2.append([])
    ws2.append(['示例数据（请不要放进“就业材料导入”页一起导入，正式导入页只从第2行填真实数据）'])
    ws2.append(EMP_IMPORT_HEADERS)
    ws2.append(['liqing', '大数据管理与应用', 'Offer/录用截图', '重庆示例科技公司', 1, '2026-12-20', 'https://example.com/offer', '已审核', '材料齐全', '示例行'])
    ws2.column_dimensions['A'].width = 26
    ws2.column_dimensions['B'].width = 95

    tmpdir = tempfile.mkdtemp(prefix='emp_tpl_')
    path = os.path.join(tmpdir, 'tpl.xlsx')
    wb.save(path)
    fname = quote('就业材料导入模板.xlsx')
    return FileResponse(path, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                        filename='emp_import_template.xlsx',
                        headers={'Content-Disposition': f"attachment; filename*=UTF-8''{fname}"},
                        background=BackgroundTask(lambda: shutil.rmtree(tmpdir, ignore_errors=True)))


@app.post('/api/employment/admin/import')
async def emp_import_excel(file: UploadFile = File(...), skip_duplicates: bool = Form(True),
                           conn=Depends(get_db), user=Depends(get_current_user)):
    _require_emp_manage(user)
    fn = (file.filename or '').lower()
    raw = await file.read()
    if len(raw) > 8 * 1024 * 1024:
        raise HTTPException(status_code=400, detail='文件不能超过 8MB')
    rows = []
    try:
        if fn.endswith(('.xlsx', '.xlsm')):
            wb = openpyxl.load_workbook(BytesIO(raw), data_only=True, read_only=True)
            ws = wb.active
            for idx, rvals in enumerate(ws.iter_rows(values_only=True)):
                if idx >= 2000:
                    break
                rows.append(list(rvals))
            wb.close()
        elif fn.endswith('.csv'):
            import csv as _csv
            try:
                text = raw.decode('utf-8-sig')
            except UnicodeDecodeError:
                text = raw.decode('gbk', errors='ignore')
            for rlist in _csv.reader(io.StringIO(text)):
                rows.append(rlist)
        else:
            raise HTTPException(status_code=400, detail='请上传 .xlsx 格式的 Excel 文件（或 .csv），老版 .xls 请先另存为 .xlsx')
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=400, detail='文件解析失败，请确认是下载的标准模板或导出的 Excel：' + str(e)[:100])

    hi, colmap = None, {}

    def _find_col(headers, keys, excludes=()):
        for i, hv in enumerate(headers):
            s = str(hv or '').strip()
            if not s:
                continue
            if any(k in s for k in keys) and not any(x in s for x in excludes):
                return i
        return None

    for idx, rvals in enumerate(rows[:8]):
        svals = [str(v or '').strip() for v in rvals]
        has_major = any('专业' in s for s in svals)
        has_cat = any('类别' in s for s in svals)
        if has_major and has_cat:
            hi = idx
            colmap['person'] = _find_col(rvals, ('填报人', '姓名'), ('审核',))
            colmap['login'] = _find_col(rvals, ('登录账号', '账号'))
            colmap['major'] = _find_col(rvals, ('专业',))
            colmap['cat'] = _find_col(rvals, ('类别',))
            colmap['company'] = _find_col(rvals, ('单位', '企业'), ('填报',))
            colmap['count'] = _find_col(rvals, ('份数', '数量'))
            colmap['date'] = _find_col(rvals, ('上传日期', '上传时间', '日期'), ('存入',))
            colmap['links'] = _find_col(rvals, ('链接',), ('WPS',))
            colmap['rev'] = _find_col(rvals, ('审核状态',))
            colmap['rev_note'] = _find_col(rvals, ('审核说明',))
            colmap['remark'] = _find_col(rvals, ('备注',))
            break
    if hi is None:
        raise HTTPException(status_code=400, detail='没找到表头行（需包含「专业」「材料类别」列），请使用页面提供的导入模板')

    def cell(rvals, key):
        ci = colmap.get(key)
        if ci is None or ci >= len(rvals):
            return ''
        v = rvals[ci]
        return '' if v is None else (v if isinstance(v, datetime) else str(v).strip())

    all_users = [dict(u) for u in conn.execute('SELECT id, username, real_name, department FROM users').fetchall()]
    by_login = {}
    by_rname = {}
    for u in all_users:
        by_login.setdefault(str(u['username'] or '').lower(), u)
        if u['real_name']:
            by_rname.setdefault(u['real_name'], []).append(u)

    now_str = _emp_now()
    importer_id = user['id']
    inserted, duplicates, err_count = 0, 0, 0
    error_samples, unmatched_map, seen_batch = [], {}, set()

    for ridx in range(hi + 1, len(rows)):
        rvals = rows[ridx]
        if not rvals or all((v is None or str(v).strip() == '') for v in rvals):
            continue
        excel_row_no = ridx + 1
        major = str(cell(rvals, 'major') or '')[:50]
        category = str(cell(rvals, 'cat') or '')[:50]
        if not major or not category:
            err_count += 1
            if len(error_samples) < 20:
                error_samples.append({'row': excel_row_no, 'reason': '专业或材料类别为空'})
            continue
        person_cell = str(cell(rvals, 'person') or '').strip()
        login_cell = str(cell(rvals, 'login') or '').strip()
        lookup_key = login_cell or person_cell
        if not lookup_key:
            err_count += 1
            if len(error_samples) < 20:
                error_samples.append({'row': excel_row_no, 'reason': '填报人为空'})
            continue
        mu = by_login.get(lookup_key.lower()) or None
        if not mu and person_cell:
            cands = by_rname.get(person_cell) or []
            if cands:
                mu = next((x for x in cands if str(x.get('department') or '').strip() in ('教师', '老师')), cands[0])
        if not mu and login_cell:
            cands2 = by_rname.get(login_cell) or []
            if cands2:
                mu = cands2[0]
        if mu:
            uid = mu['id']
            uname_disp = person_cell if (person_cell and person_cell != (mu["username"] or "")) else (mu["real_name"] or mu["username"])
            ulogin = mu['username']
            dept = mu['department'] or ''
        else:
            uid = importer_id
            uname_disp = person_cell or login_cell
            ulogin = ''
            dept = ''
            unmatched_map[uname_disp] = unmatched_map.get(uname_disp, 0) + 1

        company = str(cell(rvals, 'company') or '')[:100]
        cnt_raw = cell(rvals, 'count')
        try:
            item_count = int(float(str(cnt_raw))) if str(cnt_raw).strip() else 1
        except Exception:
            item_count = 1
        item_count = max(1, min(99999, item_count))

        dt_val = cell(rvals, 'date')
        created_at = now_str
        if isinstance(dt_val, datetime):
            created_at = dt_val.strftime('%Y-%m-%d %H:%M:%S')
        elif str(dt_val or '').strip():
            dm = re.search(r'(\d{4})[-/.年](\d{1,2})[-/.月](\d{1,2})', str(dt_val))
            if dm:
                yy, mm, dd = int(dm.group(1)), int(dm.group(2)), int(dm.group(3))
                try:
                    datetime(yy, mm, dd)
                    tm = re.search(r'(\d{1,2}):(\d{2})', str(dt_val))
                    hh_s = f'{int(tm.group(1)):02d}:{int(tm.group(2)):02d}:00' if tm else '12:00:00'
                    created_at = f'{yy:04d}-{mm:02d}-{dd:02d} {hh_s}'
                except ValueError:
                    pass

        link_raw = str(cell(rvals, 'links') or '').replace(',', ' ').replace('，', ' ').replace(';', ' ').replace('；', ' ')
        clean_links = []
        for tok_s in link_raw.split():
            if tok_s.lower().startswith(('http://', 'https://')) and len(tok_s) < 600:
                clean_links.append(tok_s)
        links_str = '\n'.join(list(dict.fromkeys(clean_links))[:20])

        rev = str(cell(rvals, 'rev') or '').strip()
        if rev not in ('已提交', '已审核', '已退回'):
            rev = '已提交'
        rev_note = str(cell(rvals, 'rev_note') or '').strip()[:500]
        remark = str(cell(rvals, 'remark') or '').strip()[:1000]

        day_key = created_at[:10]
        dup_key = (uname_disp, major, category, company, day_key)
        if skip_duplicates:
            if dup_key in seen_batch:
                duplicates += 1
                continue
            ex = conn.execute("SELECT 1 FROM emp_submissions WHERE uploader_name=? AND major=? AND category=? AND COALESCE(company_name,'')=? AND substr(created_at,1,10)=? LIMIT 1",
                              (uname_disp, major, category, company, day_key)).fetchone()
            if ex:
                duplicates += 1
                continue
        seen_batch.add(dup_key)

        sub_id = str(uuid.uuid4())
        conn.execute("""INSERT INTO emp_submissions
            (id,user_id,uploader_name,uploader_username,department,major,category,company_name,item_count,links,remark,
             review_status,review_note,wps_sync_status,wps_sync_message,created_at,updated_at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (sub_id, uid, uname_disp, ulogin, dept, major, category, company, item_count, links_str, remark,
             rev, rev_note, 'manual', 'Excel 导入的台账记录（无本地图片需要转存）', created_at, now_str))
        inserted += 1

    conn.commit()
    unmatched_list = sorted(unmatched_map.keys())
    parts = [f'成功导入 {inserted} 条']
    if duplicates:
        parts.append(f'自动跳过重复 {duplicates} 条')
    if err_count:
        parts.append(f'有 {err_count} 行因必填项缺失未导入')
    msg = '导入完成：' + '，'.join(parts) + '。导入的记录为纯文字台账，不会占用服务器图片空间。'
    return {
        'success': True, 'inserted': inserted, 'duplicates': duplicates, 'errors': err_count,
        'error_samples': error_samples, 'unmatched_names': unmatched_list[:30], 'message': msg,
    }


@app.get('/api/employment/wps-config')
def emp_wps_config(conn=Depends(get_db), user=Depends(get_current_user)):
    _require_data_owner(user)
    cfg = _emp_get_cfg(conn)
    return {
        'webhook': cfg['webhook'], 'sheet_name': cfg['sheet'], 'enabled': cfg['enabled'], 'sheet_url': cfg.get('sheet_url') or '',
        'has_token': bool(cfg['token']), 'token_hint': ('••••' + cfg['token'][-4:]) if cfg['token'] else '',
        'script_code': _wps_script_text(),
    }


@app.put('/api/employment/wps-config')
def emp_wps_save(payload: dict = Body(...), conn=Depends(get_db), user=Depends(get_current_user)):
    _require_data_owner(user)
    if not isinstance(payload, dict):
        raise HTTPException(status_code=400, detail='参数格式不对')
    webhook = _emp_validate_webhook(str(payload.get('webhook') or ''))
    sheet_name = str(payload.get('sheet_name') or '就业材料上报').strip()[:40] or '就业材料上报'
    sheet_url = str(payload.get('sheet_url') or '').strip()
    if sheet_url:
        su_low = sheet_url.lower()
        if len(sheet_url) > 500 or not su_low.startswith(('https://', 'http://')) or ('kdocs.cn' not in su_low and 'wps.cn' not in su_low):
            raise HTTPException(status_code=400, detail='WPS 表格直达链接请粘贴浏览器地址栏里的金山文档/WPS 网址（例如 https://www.kdocs.cn/l/...）')
    enabled = 1 if payload.get('enabled') else 0
    token = str(payload.get('token') or '').strip()
    cur = conn.cursor()
    cur.execute("INSERT INTO config(key,value) VALUES('wps_emp_webhook',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (webhook,))
    if token:
        if len(token) > 300:
            raise HTTPException(status_code=400, detail='脚本令牌长度异常')
        cur.execute("INSERT INTO config(key,value) VALUES('wps_emp_token',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (token,))
    cur.execute("INSERT INTO config(key,value) VALUES('wps_emp_sheet',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (sheet_name,))
    cur.execute("INSERT INTO config(key,value) VALUES('wps_emp_sheet_url',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (sheet_url,))
    cur.execute("INSERT INTO config(key,value) VALUES('wps_emp_enabled',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(enabled),))
    conn.commit()
    if enabled:
        conn.execute("UPDATE emp_submissions SET next_retry_at=0 WHERE wps_sync_status IN ('pending','failed')")
        conn.commit()
        _ensure_emp_worker(force_scan=True)
    return {'success': True, 'message': 'WPS 云端同步设置已保存' + ('，已开始唤醒待转存记录' if enabled else '（当前已暂停自动转存）')}


@app.post('/api/employment/wps-test')
def emp_wps_test(conn=Depends(get_db), user=Depends(get_current_user)):
    _require_data_owner(user)
    cfg = _emp_get_cfg(conn)
    if not cfg['webhook'] or not cfg['token']:
        raise HTTPException(status_code=400, detail='请先填写并保存 webhook 地址和脚本令牌')
    try:
        r = _call_wps_script(cfg, {'action': 'ping', 'sheet_name': cfg['sheet']}, timeout=45)
        return {'success': True, 'message': r.get('message') or '连接成功', 'detail': r}
    except RuntimeError as e:
        raise HTTPException(status_code=400, detail=str(e))


def _get_wps_urls_cached(record_id):
    key = str(record_id)
    hit = _EMP_URL_CACHE.get(key)
    now = time.time()
    if hit and hit[0] > now:
        return hit[1]
    conn = _emp_connect()
    try:
        cfg = _emp_get_cfg(conn)
    finally:
        conn.close()
    if not cfg['webhook'] or not cfg['token']:
        raise RuntimeError('云端图片的 WPS 连接配置已失效')
    r = _call_wps_script(cfg, {'action': 'urls', 'sheet_name': cfg['sheet'], 'record_id': key}, timeout=60)
    files = r.get('files') or []
    if len(_EMP_URL_CACHE) > 300:
        for k in list(_EMP_URL_CACHE.keys())[:80]:
            _EMP_URL_CACHE.pop(k, None)
    _EMP_URL_CACHE[key] = (now + 240, files)
    return files


@app.get('/api/employment/images/{image_id}/file')
def emp_image_file(image_id: str, thumb: int = 0, conn=Depends(get_db), user=Depends(get_current_user)):
    # 只读服务器本地图片（原图或几十 KB 的小缩略图），绝不反向下行拉取 WPS 原图
    r = conn.execute('''SELECT i.*, s.user_id FROM emp_images i JOIN emp_submissions s ON s.id=i.submission_id WHERE i.id=?''', (image_id,)).fetchone()
    if not r:
        raise HTTPException(status_code=404, detail='图片记录不存在')
    # 登录用户均可只读查看就业材料截图（配合只读查看台账）
    tpath = _emp_abs_from_url(r['thumb_url'])
    if thumb and tpath and os.path.isfile(tpath):
        return FileResponse(tpath, media_type='image/jpeg', headers={'Cache-Control': 'private, max-age=86400', 'X-Emp-Img-Kind': 'thumb'})
    lpath = _emp_abs_from_url(r['local_url'])
    if lpath and os.path.isfile(lpath):
        return FileResponse(lpath, media_type=r['mime_type'] or 'image/jpeg', headers={'Cache-Control': 'private, max-age=600', 'X-Emp-Img-Kind': 'full'})
    if tpath and os.path.isfile(tpath):
        return FileResponse(tpath, media_type='image/jpeg', headers={'Cache-Control': 'private, max-age=3600', 'X-Emp-Img-Kind': 'thumb'})
    raise HTTPException(status_code=404, detail='本地图片文件不存在（已归档的原图请前往 WPS 查看）')


@app.get('/api/employment/submissions/{submission_id}')
def emp_sub_detail(submission_id: str, conn=Depends(get_db), user=Depends(get_current_user)):
    r = conn.execute('SELECT * FROM emp_submissions WHERE id=?', (submission_id,)).fetchone()
    if not r:
        raise HTTPException(status_code=404, detail='上报记录不存在')
    cm = can_submit_emp(user)
    items = _emp_sub_brief(conn, r, '', True)
    for im in items['images']:
        im['thumb_api'] = f"/api/employment/images/{im['id']}/file?thumb=1"
        im['full_api'] = f"/api/employment/images/{im['id']}/file"
    items['can_sync'] = cm
    items['can_review'] = cm
    items['can_delete'] = cm
    return items


def _sync_one_employment(sub_id):
    conn = _emp_connect()
    claimed = False
    try:
        cfg = _emp_get_cfg(conn)
        if not cfg['enabled'] or not cfg['webhook'] or not cfg['token']:
            conn.execute("UPDATE emp_submissions SET wps_sync_message=? WHERE id=? AND wps_sync_status<>'synced'",
                         ('WPS 云端同步暂未配置或未开启，服务器原图已完整保留', sub_id))
            conn.commit()
            return False
        cur = conn.execute("""UPDATE emp_submissions SET wps_sync_status='syncing', wps_sync_message='正在把图片转存到 WPS…'
                              WHERE id=? AND wps_sync_status IN ('pending','failed') AND next_retry_at<=?""", (sub_id, time.time()))
        conn.commit()
        claimed = cur.rowcount == 1
        if not claimed:
            return False
        sub = conn.execute('SELECT * FROM emp_submissions WHERE id=?', (sub_id,)).fetchone()
        imgs = conn.execute('SELECT * FROM emp_images WHERE submission_id=? ORDER BY sort_order', (sub_id,)).fetchall()
        payload_files, missing = [], []
        for im in imgs:
            lp = _emp_abs_from_url(im['local_url'])
            if lp and os.path.isfile(lp):
                with open(lp, 'rb') as f:
                    b64 = base64.b64encode(f.read()).decode('ascii')
                payload_files.append({'name': im['original_name'], 'mime': im['mime_type'] or 'image/jpeg', 'base64': b64})
            else:
                missing.append(im['original_name'])
        if imgs and missing:
            raise RuntimeError('服务器本地原图不完整（缺 ' + str(len(missing)) + ' 张），已停止转存并保留剩余文件，请联系管理员检查备份')
        args = {
            'action': 'sync', 'sheet_name': cfg['sheet'], 'submission_id': sub_id,
            'uploader_name': sub['uploader_name'], 'uploader_username': sub['uploader_username'],
            'major': sub['major'], 'category': sub['category'], 'company_name': sub['company_name'],
            'item_count': sub['item_count'], 'links': sub['links'], 'remark': sub['remark'], 'created_at': sub['created_at'],
            'image_count': len(imgs), 'files': payload_files,
        }
        result = _call_wps_script(cfg, args, timeout=180)
        rec_id = str(result.get('record_id') or '').strip()
        att_count = int(result.get('attachment_count') or 0)
        if not rec_id:
            raise RuntimeError('WPS 返回成功，但没有返回记录编号，本地原图继续保留')
        if len(payload_files) > 0 and att_count < len(payload_files):
            raise RuntimeError(f'WPS 附件数量核对不符（应 {len(payload_files)} 张，返回 {att_count} 张），本地原图不删除')

        now_s = _emp_now()
        for im in imgs:
            conn.execute('UPDATE emp_images SET in_wps=1 WHERE id=?', (im['id'],))
        conn.execute("""UPDATE emp_submissions SET wps_record_id=?, wps_sync_status='synced',
                        wps_sync_message=?, last_sync_at=?, updated_at=?, next_retry_at=0
                        WHERE id=?""", (rec_id, f'已确认存入 WPS（{att_count} 张附件），服务器原图已清理', now_s, now_s, sub_id))
        conn.commit()
        # 数据库先确认落盘，再清理本地原图；小缩略图仅作 30 天缓存
        for im in imgs:
            _emp_unlink(im['local_url'])
            conn.execute("UPDATE emp_images SET local_url='' WHERE id=?", (im['id'],))
        conn.commit()
        _EMP_URL_CACHE.pop(rec_id, None)
        return True
    except Exception as e:
        try:
            conn.rollback()
            old = conn.execute('SELECT sync_attempts FROM emp_submissions WHERE id=?', (sub_id,)).fetchone()
            attempts = (old[0] if old else 0) + 1
            delays = [60, 180, 600, 1800, 3600]
            delay = delays[min(attempts - 1, len(delays) - 1)]
            msg = str(e)
            if isinstance(e, HTTPException):
                msg = str(e.detail)
            conn.execute("""UPDATE emp_submissions SET wps_sync_status='failed', wps_sync_message=?,
                            sync_attempts=?, next_retry_at=?, updated_at=? WHERE id=?""",
                         (('转存未完成，本地原图已保留：' + msg)[:450], attempts, time.time() + delay, _emp_now(), sub_id))
            conn.commit()
        except Exception:
            pass
        return False
    finally:
        conn.close()


@app.post('/api/employment/submissions/{submission_id}/sync')
def emp_retry_sync(submission_id: str, user=Depends(get_current_user)):
    conn = _emp_connect()
    try:
        r = conn.execute('SELECT user_id FROM emp_submissions WHERE id=?', (submission_id,)).fetchone()
    finally:
        conn.close()
    if not r:
        raise HTTPException(status_code=404, detail='上报记录不存在')
    if not can_submit_emp(user):
        raise HTTPException(status_code=403, detail='就业材料仅教师或周新越本人账号可操作转存')
    conn = _emp_connect()
    try:
        conn.execute('UPDATE emp_submissions SET next_retry_at=0 WHERE id=?', (submission_id,))
        conn.commit()
    finally:
        conn.close()
    ok = _sync_one_employment(submission_id)
    conn = _emp_connect()
    try:
        row = conn.execute('SELECT wps_sync_status, wps_sync_message FROM emp_submissions WHERE id=?', (submission_id,)).fetchone()
        status_v, msg = row[0], row[1]
    finally:
        conn.close()
    if not ok and status_v != 'synced':
        raise HTTPException(status_code=400, detail=msg or '转存未完成，请查看原因后重试')
    return {'success': True, 'message': msg or '已存入 WPS'}


def _emp_auto_review_check(conn, r):
    reasons = []
    if not str(r['category'] or '').strip():
        reasons.append('材料类别为空')
    if not str(r['major'] or '').strip():
        reasons.append('专业为空')
    if (r['item_count'] or 0) <= 0:
        reasons.append('材料份数为 0')
    img_cnt = conn.execute('SELECT COUNT(*) FROM emp_images WHERE submission_id=?', (r['id'],)).fetchone()[0]
    has_link = bool(str(r['links'] or '').strip())
    if img_cnt <= 0 and not has_link:
        reasons.append('既没有上传截图，也没有填材料链接')
    return (not reasons, '、'.join(reasons))


@app.post('/api/employment/admin/auto-review')
def emp_auto_review(payload: dict = Body(default=None), conn=Depends(get_db), user=Depends(get_current_user)):
    """就业管理账号（教师或周新越）自动审核：只处理/核对完整性，齐全自动标为「已审核」。"""
    _require_emp_manage(user)
    body = payload or {}
    sub_id = str(body.get('submission_id') or '').strip()
    scope = 'mine' if str(body.get('scope') or '') == 'mine' else 'all'
    auto_note = '自动审核通过：类别、专业、份数及截图/链接齐全'
    if sub_id:
        r = conn.execute('SELECT * FROM emp_submissions WHERE id=?', (sub_id,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail='上报记录不存在')
        ok, why = _emp_auto_review_check(conn, r)
        if ok:
            conn.execute("UPDATE emp_submissions SET review_status='已审核', review_note=?, updated_at=? WHERE id=?",
                         (auto_note, _emp_now(), sub_id))
            conn.commit()
            return {'success': True, 'single': True, 'passed': True, 'reviewed': 1, 'skipped': 0,
                    'message': '自动审核已通过，状态已更新为「已审核」'}
        return {'success': True, 'single': True, 'passed': False, 'reviewed': 0, 'skipped': 1, 'reason': why,
                'message': f'未自动通过（{why}），已保留原状态「{r["review_status"]}」，请人工核对后手动审核'}
    conds, params = ["review_status='已提交'"], []
    if scope == 'mine':
        conds.append('user_id=?')
        params.append(user['id'])
    rows = conn.execute(f"SELECT * FROM emp_submissions WHERE {' AND '.join(conds)} ORDER BY created_at ASC LIMIT 2000", params).fetchall()
    passed_ids, skipped_samples = [], []
    for r in rows:
        ok, why = _emp_auto_review_check(conn, r)
        if ok:
            passed_ids.append(r['id'])
        else:
            skipped_samples.append({'uploader_name': r['uploader_name'] or '', 'category': r['category'] or '', 'reason': why})
    now_s = _emp_now()
    for i in range(0, len(passed_ids), 300):
        chunk = passed_ids[i:i + 300]
        marks = ','.join('?' * len(chunk))
        conn.execute(f"UPDATE emp_submissions SET review_status='已审核', review_note=?, updated_at=? WHERE id IN ({marks})",
                     [auto_note, now_s] + chunk)
    conn.commit()
    msg = f'自动审核完成：本次检查待审记录 {len(rows)} 条，自动通过 {len(passed_ids)} 条，留待人工核对 {len(skipped_samples)} 条。'
    return {'success': True, 'single': False, 'scope': scope, 'scanned': len(rows), 'reviewed': len(passed_ids),
            'skipped': len(skipped_samples), 'skipped_samples': skipped_samples[:8], 'message': msg}


@app.put('/api/employment/admin/{submission_id}/review')
def emp_review(submission_id: str, payload: dict = Body(...), conn=Depends(get_db), user=Depends(get_current_user)):
    _require_emp_manage(user)
    st = str((payload or {}).get('review_status') or '').strip()
    note = str((payload or {}).get('review_note') or '').strip()[:300]
    if st not in ('已提交', '已审核', '已退回'):
        raise HTTPException(status_code=400, detail='审核状态只能是「已提交 / 已审核 / 已退回」')
    cur = conn.execute('UPDATE emp_submissions SET review_status=?, review_note=?, updated_at=? WHERE id=?', (st, note, _emp_now(), submission_id))
    conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail='上报记录不存在')
    return {'success': True, 'message': '审核状态已更新'}


def _emp_worker_tick(clean_thumbs=True):
    # 清理已同步成功但仍残留的本地原图 + 清理超过 30 天的小缩略图缓存（原件仍在 WPS）
    conn = _emp_connect()
    due_ids = []
    try:
        cfg = _emp_get_cfg(conn)
        if cfg['enabled'] and cfg['webhook'] and cfg['token']:
            now = time.time()
            due_ids = [r[0] for r in conn.execute("""SELECT id FROM emp_submissions
                WHERE wps_sync_status IN ('pending','failed') AND next_retry_at<=? ORDER BY created_at LIMIT 4""", (now,)).fetchall()]
        conn.execute("UPDATE emp_submissions SET wps_sync_status='failed', wps_sync_message='上次转存中途服务重启，已自动重新排队', next_retry_at=? WHERE wps_sync_status='syncing' AND updated_at<?", (time.time(), (datetime.now() - timedelta(minutes=10)).strftime('%Y-%m-%d %H:%M:%S')))
        conn.commit()
        leftover = conn.execute("SELECT id, local_url FROM emp_images WHERE in_wps=1 AND local_url<>'' LIMIT 100").fetchall()
        for r in leftover:
            _emp_unlink(r[0])
            conn.execute("UPDATE emp_images SET local_url='' WHERE id=?", (r[0],))
        conn.commit()
        old_thumbs = (conn.execute("""SELECT i.thumb_url, i.local_url, s.wps_sync_status FROM emp_images i
            JOIN emp_submissions s ON s.id=i.submission_id WHERE s.wps_sync_status='synced'""").fetchall() if clean_thumbs else [])
        cutoff = datetime.now() - timedelta(seconds=EMP_THUMB_KEEP_SECONDS)
        for r in old_thumbs:
            tp = _emp_abs_from_url(r['thumb_url'])
            if tp and os.path.isfile(tp) and datetime.fromtimestamp(os.path.getmtime(tp)) < cutoff:
                try: os.remove(tp)
                except OSError: pass
    finally:
        conn.close()
    for sid in due_ids:
        _sync_one_employment(sid)


def _emp_worker_loop():
    tick_no = 0
    while True:
        tick_no += 1
        try:
            _early_retention_daily_once('worker')
            _emp_worker_tick(clean_thumbs=(tick_no % 15 == 1))
        except Exception as e:
            print('[就业云端同步] 后台巡检异常：', str(e)[:150])
        time.sleep(20)


def _ensure_emp_worker(force_scan=False):
    global _EMP_WORKER_STARTED
    if EMP_SYNC_WORKER_DISABLE:
        return
    with _EMP_WORKER_LOCK:
        if not _EMP_WORKER_STARTED:
            _EMP_WORKER_STARTED = True
            t = threading.Thread(target=_emp_worker_loop, daemon=True, name='emp-wps-sync-worker')
            t.start()
    if force_scan:
        threading.Thread(target=_emp_worker_tick, daemon=True, name='emp-wps-wake').start()

# ==================== 自动维护：早自习保留 60 天 + 物资图片跨目录找回 ====================
EARLY_REPORT_KEEP_DAYS = 60
_EARLY_CLEAN_STATE = {'day': ''}


def _early_cleanup_60d(conn):
    """只保留最近 60 天（含今天）的早自习检查记录；更老记录先导出小 JSON 归档再删除，班级与学生名册不动。"""
    cutoff = (datetime.now().date() - timedelta(days=EARLY_REPORT_KEEP_DAYS - 1)).strftime('%Y-%m-%d')
    old_rows = conn.execute('SELECT * FROM early_reports WHERE substr(report_date,1,10) < ? ORDER BY report_date', (cutoff,)).fetchall()
    if not old_rows:
        return {'deleted': 0, 'cutoff': cutoff, 'archive_file': ''}
    arc_dir = os.path.join(os.path.dirname(os.path.abspath(DATABASE_FILE)) or 'data', 'backups', 'early_cleanup')
    os.makedirs(arc_dir, exist_ok=True)
    arc_path = os.path.join(arc_dir, 'early_reports_deleted_' + datetime.now().strftime('%Y%m%d_%H%M%S') + '.json')
    with io.open(arc_path, 'w', encoding='utf-8') as f:
        json.dump({'cutoff_date': cutoff, 'deleted_count': len(old_rows), 'rows': [dict(r) for r in old_rows]}, f, ensure_ascii=False)
    conn.execute('DELETE FROM early_reports WHERE substr(report_date,1,10) < ?', (cutoff,))
    conn.commit()
    try:
        arcs = sorted(fn for fn in os.listdir(arc_dir) if fn.startswith('early_reports_deleted_') and fn.endswith('.json'))
        for old_fn in arcs[:-3]:
            try:
                os.remove(os.path.join(arc_dir, old_fn))
            except OSError:
                pass
    except Exception:
        pass
    return {'deleted': len(old_rows), 'cutoff': cutoff, 'archive_file': arc_path}


def _early_retention_daily_once(reason='daily'):
    today_s = datetime.now().strftime('%Y-%m-%d')
    if _EARLY_CLEAN_STATE.get('day') == today_s:
        return
    _EARLY_CLEAN_STATE['day'] = today_s
    c = sqlite3.connect(DATABASE_FILE, timeout=30)
    c.row_factory = sqlite3.Row
    try:
        res = _early_cleanup_60d(c)
        if res['deleted']:
            print(f"[早自习60天自动清理] {reason}：已清理 {res['deleted']} 条早于 {res['cutoff']} 的历史记录")
    finally:
        c.close()


@app.post('/api/early/admin/cleanup-60d')
def early_admin_cleanup_60d(conn=Depends(get_db), user=Depends(get_current_user)):
    _require_admin(user)
    res = _early_cleanup_60d(conn)
    return {'success': True, **res, 'keep_days': EARLY_REPORT_KEEP_DAYS,
            'message': f"已清理 {res['deleted']} 条超过60天的早自习记录（保留 {res['cutoff']} 至今天，共60天）"}


def _recover_material_image_files(conn):
    """找回物资与借用归还图片：各老目录存在的复制到新目录；回收区（按清单或原路径）复制找回；仅原图丢失但有缩略图的单独标记。"""
    urls = set()
    mat_name_by_clean = {}
    try:
        for r in conn.execute("SELECT name, image FROM materials WHERE COALESCE(image,'')<>''").fetchall():
            urls.add(r['image'] if isinstance(r, sqlite3.Row) else r[1])
            nm = r['name'] if isinstance(r, sqlite3.Row) else r[0]
            raw_im = r['image'] if isinstance(r, sqlite3.Row) else r[1]
            try:
                cl = unquote(urlsplit(str(raw_im)).path)
                mat_name_by_clean[cl] = nm
            except Exception:
                pass
    except Exception:
        pass
    try:
        tcols = {c[1] for c in conn.execute("PRAGMA table_info(transactions)").fetchall()}
        for col in ('borrow_image', 'return_image'):
            if col in tcols:
                for r in conn.execute(f"SELECT {col} FROM transactions WHERE COALESCE({col},'')<>''").fetchall():
                    for u in _extract_upload_urls(r[0]):
                        urls.add(u)
    except Exception:
        pass
    checked, copied_legacy, restored_trash, thumb_only = 0, 0, 0, 0
    still_missing_list = []
    trash_root = os.path.realpath(FILE_TRASH_DIR)
    batch_dirs = []
    if os.path.isdir(trash_root):
        for bn in sorted(os.listdir(trash_root), reverse=True):
            bp = os.path.join(trash_root, bn)
            if os.path.isdir(bp):
                batch_dirs.append(bp)
    # 预读每批 manifest，建立 rel_path / 文件名 到物理文件的精确索引
    manifest_entries = []
    for bp in batch_dirs:
        mp = os.path.join(bp, 'manifest.json')
        if not os.path.isfile(mp):
            continue
        try:
            with io.open(mp, 'r', encoding='utf-8') as f:
                mdata = json.load(f)
            for ent in mdata.get('entries', []):
                rkey = str(ent.get('root_key', ''))
                rrel = str(ent.get('rel_path', '')).replace('\\', '/')
                fp = os.path.realpath(os.path.join(bp, 'files', rkey, rrel.replace('/', os.sep)))
                if fp.startswith(os.path.realpath(bp)) and os.path.isfile(fp):
                    manifest_entries.append((rrel, os.path.basename(rrel), fp))
        except Exception:
            continue

    for u in sorted(urls):
        try:
            clean = unquote(urlsplit(str(u)).path)
        except Exception:
            clean = str(u)
        if '/uploads/' not in clean:
            continue
        rel = clean.split('/uploads/', 1)[1]
        if not rel or rel.startswith('thumbs/'):
            continue
        if os.path.splitext(rel)[1].lower() not in ('.jpg', '.jpeg', '.png', '.webp', '.gif', '.bmp'):
            continue
        checked += 1
        try:
            dest_new = _safe_join(UPLOAD_DIR, rel)
        except ValueError:
            continue
        if os.path.isfile(dest_new):
            continue
        found_old = ''
        for root_old in (LEGACY_UPLOAD_DIR, ROOT_UPLOAD_DIR):
            try:
                p_old = _safe_join(root_old, rel)
            except ValueError:
                continue
            if os.path.isfile(p_old):
                found_old = p_old
                break
        if found_old:
            os.makedirs(os.path.dirname(dest_new), exist_ok=True)
            shutil.copy2(found_old, dest_new)
            copied_legacy += 1
            continue
        found_trash = ''
        for rrel, bname, fp in manifest_entries:
            if rrel == rel:
                found_trash = fp
                break
        if not found_trash and '/' not in rel:
            bn = os.path.basename(rel)
            matches = [fp for (_rr, nb, fp) in manifest_entries if nb == bn]
            if len(matches) == 1:
                found_trash = matches[0]
        if not found_trash:
            for bp in batch_dirs:
                for rk in ('uploads', 'uploads_root', 'legacy_uploads'):
                    cand = os.path.join(bp, 'files', rk, rel.replace('/', os.sep))
                    cand_rp = os.path.realpath(cand)
                    if cand_rp.startswith(os.path.realpath(bp)) and os.path.isfile(cand_rp):
                        found_trash = cand_rp
                        break
                if found_trash:
                    break
        if found_trash:
            os.makedirs(os.path.dirname(dest_new), exist_ok=True)
            shutil.copy2(found_trash, dest_new)
            restored_trash += 1
            continue
        if _locate_upload_file(rel):
            thumb_only += 1
        else:
            still_missing_list.append({'name': mat_name_by_clean.get(clean, ''), 'url': clean})
    return {'checked': checked, 'copied_legacy': copied_legacy, 'restored_trash': restored_trash,
            'thumb_only_count': thumb_only, 'still_missing_count': len(still_missing_list),
            'still_missing': [x['url'] for x in still_missing_list[:20]], 'missing_items': still_missing_list[:20]}


@app.post('/api/admin/material-images/recover')
def admin_recover_material_images(conn=Depends(get_db), user=Depends(get_current_user)):
    _require_admin(user)
    res = _recover_material_image_files(conn)
    res['success'] = True
    res['message'] = (f"检查图片记录 {res['checked']} 条：从老目录补齐 {res['copied_legacy']} 张、从回收区找回 {res['restored_trash']} 张、"
                      f"原图不在但有缩略图兜底 {res.get('thumb_only_count', 0)} 张；完全找不到文件的 {res['still_missing_count']} 张。")
    return res


try:
    _early_retention_daily_once('startup')
    _rc = sqlite3.connect(DATABASE_FILE, timeout=30)
    _rc.row_factory = sqlite3.Row
    try:
        _rstats = _recover_material_image_files(_rc)
        if _rstats['copied_legacy'] or _rstats['restored_trash']:
            print('[物资图片自动找回]', _rstats)
    finally:
        _rc.close()
except Exception as _e:
    print('[启动自动维护提示] ', str(_e)[:200])

# 第二课堂审核接入：反向代理（保持电脑浏览器标识与登录会话）+ 手机审核直达页
import ek_module as _ek_module
_ek_module.register_ek_routes(app, get_db, get_current_user, SECRET_KEY, DATABASE_FILE, DATA_OWNER_USERNAME)

# 公开宣传门户（城治数字空间）媒体槽位与素材覆盖管理
import portal_module as _portal_module
_portal_module.register_portal_routes(app, get_db, get_current_user, UPLOAD_DIR, DATA_OWNER_USERNAME, static_cls=CachedStaticFiles)

# 通用投票活动模板中心（多活动隔离、JSON 模板导入导出、自定义板块）
import vote_studio_module as _vote_studio_module
_vote_studio_module.register_vote_studio_routes(
    app, get_db, get_current_user, UPLOAD_DIR, DATA_OWNER_USERNAME,
    static_cls=CachedStaticFiles,
    legacy_info={'event': VOTE_EVENT, 'rounds': VOTE_ROUNDS, 'max_pick': VOTE_MAX_PICK},
)

if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    print("=" * 50)
    print("  城治学生会物资管理系统（升级版）启动中...")
    print(f"  服务端口: {port}")
    print("  API 文档: /docs")
    print("=" * 50)
    uvicorn.run(app, host="0.0.0.0", port=port)
