# -*- coding: utf-8 -*-
"""
早自习模块 · 测试数据生成 / 清理工具

用法（在项目根目录执行）：
    python seed_zaoxi_test.py           # 生成 5 个「自习测试数据」班级（名册 + 学委账号 + 近 7 天上报）
    python seed_zaoxi_test.py --clean   # 一键清空上面所有测试数据（学委账号一并删除）

说明：
  * 只操作班级名以「自习测试数据」开头的数据，不会碰真实班级；
  * 重复执行会先清理旧测试数据再重建，结果固定（seed 固定）；
  * 学委账号统一密码 123456，首次登录后可在 /zaoxi 页面自行修改。
"""
import argparse
import json
import os
import random
import sqlite3
import sys
import uuid
from datetime import date, timedelta

BASE = os.path.dirname(os.path.abspath(__file__))
DB = os.path.join(BASE, "data", "material.db")
PREFIX = "自习测试数据"
TUTOR_PWD = "123456"

try:
    import bcrypt
except ImportError:
    sys.exit("缺少 bcrypt：pip install bcrypt")

try:
    from pypinyin import lazy_pinyin
except ImportError:
    lazy_pinyin = None


# ---------------------------------------------------------------- 基础工具
def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def name_to_username(name: str) -> str:
    if not lazy_pinyin:
        return "".join((name or "").split())
    py = "".join(lazy_pinyin(name or ""))
    return "".join(ch for ch in py if ch.isalnum()).lower()


def unique_username(cur, base: str) -> str:
    base = base or "student"
    uname, i = base, 1
    while cur.execute("SELECT 1 FROM users WHERE username = ?", (uname,)).fetchone():
        i += 1
        uname = f"{base}{i}"
    return uname


def ensure_class_id(cur, name, grade, major, counselor, headcount) -> str:
    row = cur.execute("SELECT id FROM early_classes WHERE class_name = ?", (name,)).fetchone()
    if row:
        cur.execute(
            "UPDATE early_classes SET grade=?, major=?, counselor=?, headcount=? WHERE id=?",
            (grade, major, counselor, headcount, row[0]),
        )
        return row[0]
    cid = str(uuid.uuid4())
    cur.execute(
        "INSERT INTO early_classes (id, class_name, grade, major, counselor, headcount) VALUES (?,?,?,?,?,?)",
        (cid, name, grade, major, counselor, headcount),
    )
    return cid


# ---------------------------------------------------------------- 数据素材
SURNAMES = "王李张刘陈杨赵黄周吴徐孙胡朱高林何郭马罗梁宋郑谢韩唐冯于董萧程曹袁邓许傅沈曾彭吕苏卢蒋蔡贾丁魏薛叶阎余潘杜戴夏钟汪田任姜范方石姚谭廖邹熊金陆郝孔白崔康毛邱秦江史顾侯邵孟龙万段雷钱汤尹黎易常武乔贺赖龚文"
GIVEN = "子涵雨欣宇轩浩然思远嘉怡若曦明轩雨桐佳宁俊杰欣怡梓涵晨曦语晨书航雅静天佑博文一诺清越舒畅振宇晓峰明哲思琪薇薇锦程海洋书瑶梦园新雨亦凡"


def make_names(n, rng):
    seen, out = set(), []
    while len(out) < n:
        nm = rng.choice(SURNAMES) + rng.choice(GIVEN)
        if nm not in seen:
            seen.add(nm)
            out.append(nm)
    return out


# 班级配置：名称, 年级, 专业, 辅导员, 应到人数
CLASSES = [
    (f"{PREFIX}-24级大数据1班", "2024", "大数据管理与应用", "张明", 45),
    (f"{PREFIX}-24级大数据2班", "2024", "大数据管理与应用", "张明", 43),
    (f"{PREFIX}-25级统计学1班", "2025", "统计学", "李静", 40),
    (f"{PREFIX}-25级区块链1班", "2025", "区块链工程", "王海", 38),
    (f"{PREFIX}-24级城市管理1班", "2024", "城市管理", "赵敏", 42),
]
# 各班基础出勤率（越高越好看）
BASE_RATE = [0.982, 0.921, 0.872, 0.991, 0.943]
# 近 7 天的全院波动（让折线有起伏：周中查得严、周一普遍偏低）
DAY_FACTOR = [0.004, -0.007, 0.009, -0.038, 0.001, 0.006, -0.012]
ABNORMAL_TYPES = ["病假", "事假", "公假", "缺勤", "迟到"]


# ---------------------------------------------------------------- 清理
def clean(conn):
    cur = conn.cursor()
    rows = cur.execute(
        "SELECT id, class_name FROM early_classes WHERE class_name LIKE ?", (PREFIX + "%",)
    ).fetchall()
    if not rows:
        print("没有找到测试数据，跳过清理。")
        return 0
    ids = [r[0] for r in rows]
    qs = ",".join("?" * len(ids))
    n_stu = cur.execute(f"SELECT COUNT(*) FROM early_students WHERE class_id IN ({qs})", ids).fetchone()[0]
    n_rep = cur.execute(f"SELECT COUNT(*) FROM early_reports WHERE class_id IN ({qs})", ids).fetchone()[0]
    tut = cur.execute(
        f"SELECT id, username, real_name FROM users WHERE class_id IN ({qs})", ids
    ).fetchall()
    cur.execute(f"DELETE FROM early_students WHERE class_id IN ({qs})", ids)
    cur.execute(f"DELETE FROM early_reports  WHERE class_id IN ({qs})", ids)
    cur.execute(f"DELETE FROM early_classes  WHERE id IN ({qs})", ids)
    for uid, uname, rname in tut:
        cur.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))
        cur.execute("DELETE FROM users WHERE id = ?", (uid,))
    conn.commit()
    print(f"已清理：{len(ids)} 个班级 / {n_stu} 名学生 / {n_rep} 条上报 / {len(tut)} 个学委账号")
    for _, name in rows:
        print("  -", name)
    for _, uname, rname in tut:
        print(f"  - 学委账号 {uname}（{rname}）已删除")
    return len(ids)


# ---------------------------------------------------------------- 生成
def seed(conn):
    rng = random.Random(20261210)
    cur = conn.cursor()

    # 老库兼容
    cols = [r[1] for r in cur.execute("PRAGMA table_info(users)").fetchall()]
    for col, ddl in (("class_id", "TEXT DEFAULT ''"), ("status", "TEXT DEFAULT 'approved'"),
                     ("cohort", "TEXT DEFAULT ''"), ("department", "TEXT DEFAULT ''")):
        if col not in cols:
            cur.execute(f"ALTER TABLE users ADD COLUMN {col} {ddl}")

    today = date.today()
    days = [today - timedelta(days=i) for i in range(6, -1, -1)]

    total_stu = total_rep = total_tutor = 0
    print(f"生成测试数据（{days[0]} ~ {days[-1]}）：")

    for idx, (cname, grade, major, counselor, headcount) in enumerate(CLASSES):
        cid = ensure_class_id(cur, cname, grade, major, counselor, headcount)

        # 学生名册
        names = make_names(headcount, rng)
        学委 = names[0]
        for i, nm in enumerate(names, 1):
            exists = cur.execute(
                "SELECT 1 FROM early_students WHERE class_id = ? AND name = ?", (cid, nm)
            ).fetchone()
            if exists:
                continue
            cur.execute(
                "INSERT INTO early_students (id, class_id, name, student_no, status) VALUES (?,?,?,?,?)",
                (str(uuid.uuid4()), cid, nm, f"{grade}{2000 + idx}{i:03d}", "active"),
            )
            total_stu += 1

        # 学委账号（一个班一个）
        trow = cur.execute(
            "SELECT id, username FROM users WHERE real_name = ? AND class_id = ?", (学委, cid)
        ).fetchone()
        if not trow:
            old = cur.execute("SELECT id FROM users WHERE real_name = ?", (学委,)).fetchone()
            if old:
                cur.execute(
                    "UPDATE users SET role='class_admin', class_id=? WHERE id=? AND role NOT IN ('admin')",
                    (cid, old[0]),
                )
                trow = cur.execute("SELECT id, username FROM users WHERE id = ?", (old[0],)).fetchone()
            else:
                uname = unique_username(cur, name_to_username(学委))
                tid = str(uuid.uuid4())
                cur.execute(
                    """INSERT INTO users (id, username, password_hash, real_name, role, status, class_id)
                       VALUES (?,?,?,?,?,?,?)""",
                    (tid, uname, hash_password(TUTOR_PWD), 学委, "class_admin", "approved", cid),
                )
                trow = (tid, uname)
                total_tutor += 1
        tutor_id, tutor_name = trow[0], 学委

        # 近 7 天上报
        for di, d in enumerate(days):
            if d == today and idx == 2:          # 3 班今天还没上报 → 大屏出现「未上报」
                continue
            base = BASE_RATE[idx] + DAY_FACTOR[di] + rng.uniform(-0.012, 0.010)
            absent_n = max(0, round(headcount * (1 - base)))
            absent_n = min(absent_n, 7)
            picked = rng.sample(names[1:] or names, min(absent_n, len(names) - 1))
            abnormal = [{"name": nm, "type": rng.choice(ABNORMAL_TYPES[:4])} for nm in picked]
            # 偶尔再来一个迟到（不影响实到）
            if rng.random() < 0.45 and len(names) > len(picked) + 1:
                late = rng.choice([n for n in names if n not in picked])
                abnormal.append({"name": late, "type": "迟到"})
            actual = max(0, headcount - absent_n)
            is_late = 1 if (d == today and idx == 4) else 0
            cur.execute(
                """INSERT INTO early_reports
                   (id, class_id, report_date, should_count, actual_count, abnormal, note,
                    submitter_id, submitter_name, is_late, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
                   ON CONFLICT(class_id, report_date) DO UPDATE SET
                     should_count=excluded.should_count, actual_count=excluded.actual_count,
                     abnormal=excluded.abnormal, note=excluded.note,
                     submitter_id=excluded.submitter_id, submitter_name=excluded.submitter_name,
                     is_late=excluded.is_late, updated_at=CURRENT_TIMESTAMP""",
                (str(uuid.uuid4()), cid, d.isoformat(), headcount, actual,
                 json.dumps(abnormal, ensure_ascii=False), "",
                 tutor_id, tutor_name, is_late),
            )
            total_rep += 1

        print(f"  ✓ {cname}  应到 {headcount}  学委 {学委}({trow[1]})")

    conn.commit()
    print(f"\n完成：新增 {len(CLASSES)} 个班 / {total_stu} 名学生 / {total_rep} 条上报 / {total_tutor} 个学委账号")
    print(f"学委账号密码统一为 {TUTOR_PWD}，一个班一个，登录后自动进入 /zaoxi")
    print("清理命令： python seed_zaoxi_test.py --clean")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--clean", action="store_true", help="删除全部「自习测试数据」")
    args = ap.parse_args()

    if not os.path.exists(DB):
        sys.exit(f"找不到数据库：{DB}")

    conn = sqlite3.connect(DB)
    try:
        if args.clean:
            clean(conn)
        else:
            clean(conn)          # 幂等：先清后建
            seed(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()