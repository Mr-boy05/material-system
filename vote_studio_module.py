# -*- coding: utf-8 -*-
"""通用投票活动模板模块（与旧「青春歌舞秀」投票完全隔离）：
- 每场活动独立使用 vs_* 表，互不影响投票人姓名唯一约束、设备记录、名单和轮次开关
- 支持 JSON 模板文件（内置模板 + 下载/导入任意活动配置 + 我的云端模板）
- 支持活动背景图（最长边 1920px JPEG 固定文件名原子覆盖，不累积旧文件，可调位置与遮罩深浅）
- 支持自定义板块（图文说明 / 海报图片 / 链接按钮，可开关、排序、放在投票列表上方或下方）
- 投票管理支持「平台管理员 Token」或「本场活动独立管理口令」双通道
"""
import csv
import io
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from fastapi import Depends, File, Header, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

MODULE_DIR = os.path.dirname(os.path.abspath(__file__))
TEMPLATES_DIR = os.path.join(MODULE_DIR, 'static', 'vote_templates')
CUSTOM_TPL_CFG = 'vs_custom_templates'
IMG_EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
THEMES = ('gold', 'red', 'blue', 'teal', 'purple')
SEC_TYPES = ('text', 'image', 'link')

SCHEMA_SQL = [
    """CREATE TABLE IF NOT EXISTS vs_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL DEFAULT '投票活动',
        subtitle TEXT DEFAULT '',
        brand TEXT DEFAULT '重庆超大城市数字化治理学院',
        date_text TEXT DEFAULT '',
        place_text TEXT DEFAULT '',
        title_img TEXT DEFAULT '',
        item_label TEXT DEFAULT '节目',
        theme TEXT DEFAULT 'gold',
        bg_image TEXT DEFAULT '',
        bg_pos_x REAL DEFAULT 50,
        bg_pos_y REAL DEFAULT 50,
        bg_dim REAL DEFAULT 0.72,
        max_pick INTEGER DEFAULT 4,
        require_name INTEGER DEFAULT 1,
        use_roster INTEGER DEFAULT 1,
        show_result INTEGER DEFAULT 1,
        vote_tip TEXT DEFAULT '',
        admin_key TEXT DEFAULT 'czxy2026',
        open_rounds TEXT DEFAULT '[]',
        cd_start TEXT DEFAULT '',
        cd_min INTEGER DEFAULT 0,
        cd_label TEXT DEFAULT '',
        marquee TEXT DEFAULT '',
        qr_caption TEXT DEFAULT '扫码投票 · 为 TA 助力',
        created_by TEXT DEFAULT '',
        created_at TEXT DEFAULT '',
        updated_at TEXT DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS vs_rounds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL,
        seq INTEGER NOT NULL DEFAULT 1,
        name TEXT NOT NULL DEFAULT '',
        theme TEXT DEFAULT '',
        en TEXT DEFAULT '',
        max_pick INTEGER DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS idx_vs_rounds_ev ON vs_rounds(event_id, seq)",
    """CREATE TABLE IF NOT EXISTS vs_options (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL,
        round_id INTEGER NOT NULL,
        seq INTEGER NOT NULL DEFAULT 1,
        title TEXT NOT NULL DEFAULT '',
        tag TEXT DEFAULT '',
        people TEXT DEFAULT '',
        org TEXT DEFAULT ''
    )""",
    "CREATE INDEX IF NOT EXISTS idx_vs_opt_ev ON vs_options(event_id, round_id, seq)",
    """CREATE TABLE IF NOT EXISTS vs_sections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL,
        seq INTEGER NOT NULL DEFAULT 1,
        type TEXT NOT NULL DEFAULT 'text',
        title TEXT DEFAULT '',
        body TEXT DEFAULT '',
        image TEXT DEFAULT '',
        link TEXT DEFAULT '',
        btn_text TEXT DEFAULT '',
        place TEXT DEFAULT 'bottom',
        enabled INTEGER DEFAULT 1
    )""",
    "CREATE INDEX IF NOT EXISTS idx_vs_sec_ev ON vs_sections(event_id, seq)",
    """CREATE TABLE IF NOT EXISTS vs_votes (
        id TEXT PRIMARY KEY,
        event_id INTEGER NOT NULL,
        round_id INTEGER NOT NULL,
        device_id TEXT NOT NULL,
        voter_name TEXT DEFAULT '',
        ip TEXT DEFAULT '',
        ua TEXT DEFAULT '',
        created_at TEXT DEFAULT ''
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_vs_vote_dev ON vs_votes(event_id, round_id, device_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS uq_vs_vote_name ON vs_votes(event_id, round_id, voter_name) WHERE voter_name <> ''",
    """CREATE TABLE IF NOT EXISTS vs_vote_items (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        record_id TEXT NOT NULL,
        event_id INTEGER NOT NULL,
        round_id INTEGER NOT NULL,
        option_id INTEGER NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS idx_vs_vi_rec ON vs_vote_items(record_id)",
    "CREATE INDEX IF NOT EXISTS idx_vs_vi_stat ON vs_vote_items(event_id, round_id, option_id)",
    """CREATE TABLE IF NOT EXISTS vs_roster (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL,
        name TEXT NOT NULL,
        cls TEXT DEFAULT '',
        UNIQUE(event_id, name)
    )""",
]

EVENT_FIELDS = (
    'title', 'subtitle', 'brand', 'date_text', 'place_text', 'title_img', 'item_label', 'theme',
    'bg_pos_x', 'bg_pos_y', 'bg_dim', 'max_pick', 'require_name', 'use_roster', 'show_result',
    'vote_tip', 'admin_key', 'marquee', 'qr_caption', 'cd_label',
)
INT_FIELDS = ('max_pick', 'require_name', 'use_roster', 'show_result')
TEXT_LIMITS = {
    'title': 60, 'subtitle': 100, 'brand': 60, 'date_text': 40, 'place_text': 40,
    'title_img': 200, 'item_label': 12, 'vote_tip': 200, 'admin_key': 40,
    'marquee': 300, 'qr_caption': 40, 'cd_label': 30,
}


def _now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def _clean_str(v, maxlen=120):
    s = '' if v is None else str(v)
    s = s.replace('\x00', '').strip()
    return s[:maxlen]


def _to_float(v, default, lo, hi):
    try:
        f = float(v)
    except Exception:
        return float(default)
    return max(lo, min(hi, f))


def _to_int(v, default, lo, hi):
    try:
        n = int(v)
    except Exception:
        return int(default)
    return max(lo, min(hi, n))


def _atomic_move(src, dst):
    for attempt in range(8):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(0.1 * (attempt + 1))
    shutil.copyfile(src, dst)
    try:
        os.remove(src)
    except Exception:
        pass


def _split_names(line):
    hints = ('班', '级', '专业', '院', '系')
    for sep in ('，', '、', ','):
        if sep in line:
            segs = [x.strip() for x in line.split(sep) if x.strip()]
            if len(segs) >= 2 and all(len(x) <= 4 and not any(h in x for h in hints) for x in segs):
                return segs
    return [line]


class SaveEventBody(BaseModel):
    data: Dict[str, Any] = {}


class OpsKeyBody(BaseModel):
    key: str = ""


class RoundOpsBody(BaseModel):
    key: str = ""
    round_id: int = 0
    on: Optional[bool] = None
    all_open: bool = False
    all_close: bool = False


class CdOpsBody(BaseModel):
    key: str = ""
    minutes: int = 0
    label: str = ""
    clear: bool = False


class RosterImportBody(BaseModel):
    key: str = ""
    text: str = ""
    mode: str = "skip"
    dry_run: bool = False


class RosterDelBody(BaseModel):
    key: str = ""
    names: List[str] = []


class VoteDelBody(BaseModel):
    key: str = ""
    record_id: str = ""


class VoteResetBody(BaseModel):
    key: str = ""
    round_id: int = 0


class TemplateSaveBody(BaseModel):
    name: str = ""
    desc: str = ""
    event_id: int = 0


def register_vote_studio_routes(app, get_db, get_current_user, upload_dir,
                                data_owner_username='zhouxinyue', static_cls=None,
                                legacy_info=None):
    media_dir = os.path.join(upload_dir, 'vote_studio_media')
    os.makedirs(media_dir, exist_ok=True)
    os.makedirs(TEMPLATES_DIR, exist_ok=True)

    if static_cls is not None:
        app.mount('/vs-media', static_cls(directory=media_dir, max_age=3600), name='vs-media-static')
    else:
        app.mount('/vs-media', StaticFiles(directory=media_dir), name='vs-media-static')

    _schema_ready = {'ok': False}

    def _ensure_schema(conn):
        if _schema_ready['ok']:
            return
        for sql in SCHEMA_SQL:
            conn.execute(sql)
        conn.commit()
        _schema_ready['ok'] = True

    def _get_ev(conn, eid):
        _ensure_schema(conn)
        r = conn.execute('SELECT * FROM vs_events WHERE id=?', (eid,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail='投票活动不存在或已被删除')
        return dict(r)

    def _can_manage(user):
        if not user:
            return False
        role = user['role'] if 'role' in user.keys() else ''
        uname = user['username'] if 'username' in user.keys() else ''
        return role == 'admin' or uname == data_owner_username

    def _require_studio_admin(conn, user):
        if not _can_manage(user):
            raise HTTPException(status_code=403, detail='仅管理员可管理投票模板与活动配置')

    def _ops_allowed(conn, eid, key, authorization):
        ev = _get_ev(conn, eid)
        k = (key or '').strip()
        if k and ev.get('admin_key') and k == ev['admin_key']:
            return True
        if authorization and authorization.startswith('Bearer '):
            try:
                u = get_current_user(authorization=authorization, token=None, conn=conn)
                if _can_manage(u):
                    return True
            except Exception:
                pass
        raise HTTPException(status_code=403, detail='管理口令不正确，或管理员登录已过期')

    def _open_list(ev):
        try:
            arr = json.loads(ev.get('open_rounds') or '[]')
            if isinstance(arr, list):
                return [int(x) for x in arr]
        except Exception:
            pass
        return []

    def _countdown(ev):
        mins = int(ev.get('cd_min') or 0)
        st = ev.get('cd_start') or ''
        label = ev.get('cd_label') or '距离投票截止'
        if not st or mins <= 0:
            return {'end': '', 'label': label, 'minutes': 0}
        try:
            t0 = datetime.strptime(st[:19], '%Y-%m-%d %H:%M:%S')
            end = (t0 + timedelta(minutes=mins)).strftime('%Y-%m-%d %H:%M:%S')
            return {'end': end, 'label': label, 'minutes': mins}
        except Exception:
            return {'end': '', 'label': label, 'minutes': 0}

    def _bg_url(ev):
        bg = ev.get('bg_image') or ''
        if not bg:
            return ''
        fn = os.path.basename(bg.split('?')[0])
        fp = os.path.join(media_dir, fn)
        if os.path.isfile(fp):
            return '/vs-media/%s?v=%d' % (fn, int(os.path.getmtime(fp)))
        return ''

    def _sec_url(sec):
        img = sec.get('image') or ''
        if not img:
            return ''
        fn = os.path.basename(img.split('?')[0])
        fp = os.path.join(media_dir, fn)
        if os.path.isfile(fp):
            return '/vs-media/%s?v=%d' % (fn, int(os.path.getmtime(fp)))
        return ''

    def _rounds_with_options(conn, eid):
        rounds = [dict(r) for r in conn.execute('SELECT * FROM vs_rounds WHERE event_id=? ORDER BY seq, id', (eid,)).fetchall()]
        opts = [dict(r) for r in conn.execute('SELECT * FROM vs_options WHERE event_id=? ORDER BY round_id, seq, id', (eid,)).fetchall()]
        cnt_map = {r[0]: r[1] for r in conn.execute('SELECT option_id, COUNT(*) FROM vs_vote_items WHERE event_id=? GROUP BY option_id', (eid,)).fetchall()}
        by_r = {}
        for o in opts:
            o['votes'] = cnt_map.get(o['id'], 0)
            by_r.setdefault(o['round_id'], []).append(o)
        for r in rounds:
            r['options'] = by_r.get(r['id'], [])
        return rounds

    def _sections_list(conn, eid, only_enabled=False):
        sql = 'SELECT * FROM vs_sections WHERE event_id=?'
        if only_enabled:
            sql += ' AND enabled=1'
        sql += ' ORDER BY seq, id'
        out = []
        for r in conn.execute(sql, (eid,)).fetchall():
            d = dict(r)
            d['image'] = _sec_url(d)
            out.append(d)
        return out

    def _event_public_cfg(ev):
        return {
            'id': ev['id'], 'title': ev['title'], 'subtitle': ev['subtitle'],
            'brand': ev['brand'], 'date_text': ev['date_text'], 'place_text': ev['place_text'],
            'title_img': ev.get('title_img') or '', 'item_label': ev['item_label'] or '节目',
            'theme': ev['theme'] if ev['theme'] in THEMES else 'gold',
            'bg_image': _bg_url(ev), 'bg_pos_x': ev['bg_pos_x'], 'bg_pos_y': ev['bg_pos_y'], 'bg_dim': ev['bg_dim'],
            'max_pick': int(ev['max_pick'] or 4), 'require_name': int(ev['require_name'] if ev['require_name'] is not None else 1),
            'use_roster': int(ev['use_roster'] if ev['use_roster'] is not None else 1),
            'show_result': int(ev['show_result'] if ev['show_result'] is not None else 1),
            'vote_tip': ev['vote_tip'] or '', 'marquee': ev['marquee'] or '',
            'qr_caption': ev['qr_caption'] or '扫码投票 · 为 TA 助力',
        }

    def _admin_detail(conn, eid):
        ev = _get_ev(conn, eid)
        d = dict(ev)
        d['bg_image_url'] = _bg_url(ev)
        d['bg_image'] = ev.get('bg_image') or ''
        d['open_round_list'] = _open_list(ev)
        d['countdown'] = _countdown(ev)
        d['rounds'] = _rounds_with_options(conn, eid)
        d['sections'] = _sections_list(conn, eid)
        d['roster_count'] = conn.execute('SELECT COUNT(*) FROM vs_roster WHERE event_id=?', (eid,)).fetchone()[0]
        d['vote_count'] = conn.execute('SELECT COUNT(*) FROM vs_votes WHERE event_id=?', (eid,)).fetchone()[0]
        return d

    def _normalize_package(pkg):
        cfg = dict(pkg.get('config') or pkg.get('event') or {})
        clean = {}
        for k in EVENT_FIELDS:
            if k in cfg:
                v = cfg[k]
                if k in INT_FIELDS:
                    lo, hi = (1, 50) if k == 'max_pick' else (0, 1)
                    clean[k] = _to_int(v, 1 if k == 'max_pick' else 1, lo, hi)
                elif k in ('bg_pos_x', 'bg_pos_y'):
                    clean[k] = _to_float(v, 50, 0, 100)
                elif k == 'bg_dim':
                    clean[k] = _to_float(v, 0.72, 0.0, 0.95)
                else:
                    clean[k] = _clean_str(v, TEXT_LIMITS.get(k, 120))
        clean.setdefault('title', '新投票活动')
        clean.setdefault('max_pick', 4)
        clean.setdefault('item_label', '节目')
        if clean.get('theme') not in THEMES:
            clean['theme'] = 'gold'
        clean['admin_key'] = clean.get('admin_key') or 'czxy2026'
        rounds = []
        for i, r in enumerate(pkg.get('rounds') or [], start=1):
            opts = []
            for j, o in enumerate(r.get('options') or [], start=1):
                t = _clean_str(o.get('title'), 80)
                if not t:
                    continue
                opts.append({
                    'seq': j, 'title': t, 'tag': _clean_str(o.get('tag'), 40),
                    'people': _clean_str(o.get('people'), 120), 'org': _clean_str(o.get('org'), 80),
                })
            name = _clean_str(r.get('name'), 30) or ('第%d组' % i)
            rounds.append({'name': name, 'theme': _clean_str(r.get('theme'), 40), 'en': _clean_str(r.get('en'), 50),
                           'max_pick': _to_int(r.get('max_pick', 0), 0, 0, 50), 'options': opts})
        if not rounds:
            rounds = [{'name': '第1组', 'theme': '', 'en': '', 'max_pick': 0,
                       'options': [{'seq': 1, 'title': '示例选项1', 'tag': '', 'people': '', 'org': ''}]}]
        secs = []
        for i, s in enumerate(pkg.get('sections') or [], start=1):
            stype = s.get('type') if s.get('type') in SEC_TYPES else 'text'
            secs.append({
                'type': stype, 'title': _clean_str(s.get('title'), 80), 'body': _clean_str(s.get('body'), 2000),
                'link': _clean_str(s.get('link'), 300), 'btn_text': _clean_str(s.get('btn_text'), 30),
                'place': 'top' if s.get('place') == 'top' else 'bottom',
                'enabled': 1 if s.get('enabled', 1) else 0,
            })
        return clean, rounds, secs

    def _create_from_package(conn, pkg, username=''):
        clean, rounds, secs = _normalize_package(pkg)
        now = _now()
        cols = [k for k in EVENT_FIELDS if k in clean] + ['created_by', 'created_at', 'updated_at']
        vals = [clean[k] for k in EVENT_FIELDS if k in clean] + [username, now, now]
        cur = conn.cursor()
        cur.execute('INSERT INTO vs_events (%s) VALUES (%s)' % (','.join(cols), ','.join('?' * len(cols))), vals)
        eid = cur.lastrowid
        for ri, r in enumerate(rounds, start=1):
            cur.execute('INSERT INTO vs_rounds (event_id, seq, name, theme, en, max_pick) VALUES (?,?,?,?,?,?)',
                        (eid, ri, r['name'], r['theme'], r['en'], r['max_pick']))
            rid = cur.lastrowid
            for oi, o in enumerate(r['options'], start=1):
                cur.execute('INSERT INTO vs_options (event_id, round_id, seq, title, tag, people, org) VALUES (?,?,?,?,?,?,?)',
                            (eid, rid, oi, o['title'], o['tag'], o['people'], o['org']))
        for si, s in enumerate(secs, start=1):
            cur.execute('INSERT INTO vs_sections (event_id, seq, type, title, body, link, btn_text, place, enabled) VALUES (?,?,?,?,?,?,?,?,?)',
                        (eid, si, s['type'], s['title'], s['body'], s['link'], s['btn_text'], s['place'], s['enabled']))
        # 如果模板指定了已有的背景图 URL，复制一份独立副本给新活动
        raw_bg = str((pkg.get('config') or pkg.get('event') or {}).get('bg_image') or '')
        if raw_bg.startswith('/vs-media/'):
            src_fn = os.path.basename(raw_bg.split('?')[0])
            src_fp = os.path.join(media_dir, src_fn)
            if os.path.isfile(src_fp):
                dst_fp = os.path.join(media_dir, 'bg_%d.jpg' % eid)
                try:
                    shutil.copyfile(src_fp, dst_fp)
                    conn.execute('UPDATE vs_events SET bg_image=? WHERE id=?', ('bg_%d.jpg' % eid, eid))
                except Exception:
                    pass
        conn.commit()
        return eid

    def _builtin_templates():
        out = []
        if os.path.isdir(TEMPLATES_DIR):
            for fn in sorted(os.listdir(TEMPLATES_DIR)):
                if not fn.endswith('.json'):
                    continue
                fp = os.path.join(TEMPLATES_DIR, fn)
                try:
                    with open(fp, 'r', encoding='utf-8') as f:
                        d = json.load(f)
                    d['key'] = 'file:' + fn[:-5]
                    d['builtin'] = True
                    d['name'] = d.get('name') or fn[:-5]
                    d['desc'] = d.get('desc') or ''
                    out.append(d)
                except Exception:
                    continue
        return out

    def _custom_templates(conn):
        _ensure_schema(conn)
        r = conn.execute('SELECT value FROM config WHERE key=?', (CUSTOM_TPL_CFG,)).fetchone()
        try:
            arr = json.loads(r[0]) if r and r[0] else []
            return arr if isinstance(arr, list) else []
        except Exception:
            return []

    def _save_custom_templates(conn, arr):
        conn.execute('INSERT OR REPLACE INTO config (key, value) VALUES (?,?)', (CUSTOM_TPL_CFG, json.dumps(arr, ensure_ascii=False)))
        conn.commit()

    def _find_template(conn, tkey):
        if tkey.startswith('file:'):
            fn = tkey[5:] + '.json'
            fp = os.path.join(TEMPLATES_DIR, os.path.basename(fn))
            if os.path.isfile(fp):
                with open(fp, 'r', encoding='utf-8') as f:
                    d = json.load(f)
                d['key'] = tkey
                return d
        for t in _custom_templates(conn):
            if t.get('key') == tkey:
                return t
        return None

    def _package_of_event(conn, eid):
        ev = _get_ev(conn, eid)
        cfg = {k: ev.get(k) for k in EVENT_FIELDS}
        if ev.get('bg_image'):
            cfg['bg_image'] = '/vs-media/' + os.path.basename(ev['bg_image'])
        rounds = []
        for r in _rounds_with_options(conn, eid):
            rounds.append({
                'name': r['name'], 'theme': r['theme'], 'en': r['en'], 'max_pick': r['max_pick'],
                'options': [{'title': o['title'], 'tag': o['tag'], 'people': o['people'], 'org': o['org']} for o in r['options']],
            })
        secs = [{'type': s['type'], 'title': s['title'], 'body': s['body'], 'link': s['link'],
                 'btn_text': s['btn_text'], 'place': s['place'], 'enabled': s['enabled']} for s in _sections_list(conn, eid)]
        return {'name': ev['title'] + ' 模板', 'desc': '从投票活动导出的可复用模板', 'config': cfg, 'rounds': rounds, 'sections': secs}

    def _json_download(obj, filename):
        payload = json.dumps(obj, ensure_ascii=False, indent=2)
        ascii_name = re.sub(r'[^A-Za-z0-9_.-]', '_', filename) or 'vote-template.json'
        from urllib.parse import quote
        return Response(
            content=payload.encode('utf-8-sig'),
            media_type='application/json',
            headers={'Content-Disposition': "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_name, quote(filename))},
        )

    # ==================== 页面路由 ====================
    @app.get('/vote-studio')
    def vote_studio_page():
        return FileResponse(os.path.join(MODULE_DIR, 'static', 'vote_studio.html'))

    @app.get('/vote/e/{eid}')
    def vote_activity_page(eid: int):
        return FileResponse(os.path.join(MODULE_DIR, 'static', 'vote_activity.html'))

    @app.get('/vote/board/{eid}')
    def vote_activity_board_page(eid: int):
        return FileResponse(os.path.join(MODULE_DIR, 'static', 'vote_activity_board.html'))

    # ==================== 模板接口 ====================
    @app.get('/api/vs/templates')
    def vs_templates(conn=Depends(get_db)):
        _ensure_schema(conn)
        arr = _builtin_templates()
        for t in _custom_templates(conn):
            out = {k: t.get(k) for k in ('key', 'name', 'desc', 'config', 'rounds', 'sections', 'builtin')}
            out['builtin'] = False
            arr.append(out)
        return {'templates': arr}

    @app.get('/api/vs/templates/{tkey:path}/download')
    def vs_template_download(tkey: str, conn=Depends(get_db)):
        _ensure_schema(conn)
        t = _find_template(conn, tkey)
        if not t:
            raise HTTPException(status_code=404, detail='模板不存在')
        obj = {'name': t.get('name'), 'desc': t.get('desc'), 'config': t.get('config') or {}, 'rounds': t.get('rounds') or [], 'sections': t.get('sections') or []}
        return _json_download(obj, '投票模板-%s.json' % t.get('name', 'template'))

    @app.post('/api/vs/templates/save')
    def vs_template_save(body: TemplateSaveBody, conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        name = _clean_str(body.name, 40) or '未命名模板'
        if body.event_id:
            pkg = _package_of_event(conn, body.event_id)
        else:
            pkg = {}
        pkg['name'] = name
        pkg['desc'] = _clean_str(body.desc, 160) or '自定义保存的投票模板'
        arr = [t for t in _custom_templates(conn) if t.get('name') != name]
        key = 'u_' + uuid.uuid4().hex[:10]
        pkg['key'] = key
        arr.insert(0, pkg)
        arr = arr[:40]
        _save_custom_templates(conn, arr)
        return {'ok': True, 'key': key}

    @app.delete('/api/vs/templates/{tkey:path}')
    def vs_template_delete(tkey: str, conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        if tkey.startswith('file:'):
            raise HTTPException(status_code=400, detail='内置模板文件不可删除，可自行下载修改')
        arr = [t for t in _custom_templates(conn) if t.get('key') != tkey]
        _save_custom_templates(conn, arr)
        return {'ok': True}

    # ==================== 活动管理接口 ====================
    @app.get('/api/vs/events')
    def vs_events_list(conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _ensure_schema(conn)
        out = []
        for r in conn.execute('SELECT * FROM vs_events ORDER BY id DESC').fetchall():
            ev = dict(r)
            eid = ev['id']
            out.append({
                'id': eid, 'title': ev['title'], 'subtitle': ev['subtitle'], 'theme': ev['theme'],
                'open_rounds': len(_open_list(ev)), 'bg_image': _bg_url(ev),
                'vote_count': conn.execute('SELECT COUNT(*) FROM vs_votes WHERE event_id=?', (eid,)).fetchone()[0],
                'option_count': conn.execute('SELECT COUNT(*) FROM vs_options WHERE event_id=?', (eid,)).fetchone()[0],
                'created_at': ev['created_at'], 'date_text': ev['date_text'],
            })
        return {'events': out}

    @app.post('/api/vs/events')
    def vs_event_create(payload: Dict[str, Any], conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _ensure_schema(conn)
        uname = user['username'] if 'username' in user.keys() else ''
        if payload.get('template_key'):
            t = _find_template(conn, str(payload.get('template_key')))
            if not t:
                raise HTTPException(status_code=404, detail='所选模板不存在')
            pkg = {'config': t.get('config') or {}, 'rounds': t.get('rounds') or [], 'sections': t.get('sections') or []}
        elif isinstance(payload.get('template_json'), dict):
            pkg = payload['template_json']
        else:
            pkg = payload.get('config') and {'config': payload.get('config'), 'rounds': payload.get('rounds') or [], 'sections': payload.get('sections') or []}
        if not pkg:
            raise HTTPException(status_code=400, detail='缺少模板内容')
        eid = _create_from_package(conn, pkg, uname)
        return {'ok': True, 'id': eid}

    @app.post('/api/vs/events/import-legacy')
    def vs_import_legacy(payload: Dict[str, Any], conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _ensure_schema(conn)
        info = legacy_info or {}
        ve = info.get('event') or {'title': '青春歌舞秀', 'sub': '观众投票', 'date': '', 'place': ''}
        vr = info.get('rounds') or []
        max_pick = int(info.get('max_pick') or 4)
        progs = [dict(r) for r in conn.execute('SELECT * FROM vote_programs ORDER BY round, seq').fetchall()]
        cfg = {
            'title': _clean_str(payload.get('title'), 60) or (ve.get('title') or '歌舞秀投票') + '（新活动）',
            'subtitle': ve.get('sub') or '', 'brand': '重庆超大城市数字化治理学院',
            'date_text': ve.get('date') or '', 'place_text': ve.get('place') or '',
            'title_img': '/static/img/vote_title_cn_900.png',
            'item_label': '节目', 'theme': 'gold', 'max_pick': max_pick,
            'require_name': 1, 'use_roster': 1 if payload.get('include_roster', True) else 0,
            'vote_tip': '各篇章均可投一次，投出即生效。',
            'qr_caption': '扫码投票 · 为喜欢的节目打 call',
            'marquee': '✦ 每个篇章均可投一次 · 投票结果实时更新 ✦ 感谢每一位观众的热情参与 ✦',
        }
        rounds = []
        for r in vr:
            k = r['key']
            opts = [{'title': p['title'], 'tag': p.get('ptype') or '', 'people': p.get('performers') or '', 'org': p.get('classes') or ''}
                    for p in progs if p['round'] == k]
            rounds.append({'name': r.get('theme') or r.get('name') or ('第%d篇章' % k), 'theme': ('节目 ' + r['name']) if r.get('name') else '',
                           'en': r.get('en') or '', 'max_pick': 0, 'options': opts})
        pkg = {'config': cfg, 'rounds': rounds, 'sections': [
            {'type': 'text', 'title': '投票须知', 'body': '1. 每个篇章均可投一次，投出后不可修改。\n2. 请填写本人真实姓名核对，一个姓名每轮只能投一次。\n3. 票数实时同步至现场大屏，最终结果以主办方公布为准。',
             'link': '', 'btn_text': '', 'place': 'bottom', 'enabled': 1}
        ]}
        eid = _create_from_package(conn, pkg, user['username'] if 'username' in user.keys() else '')
        if payload.get('include_roster', True):
            try:
                rows = conn.execute('SELECT name, cls FROM vote_roster').fetchall()
                for r in rows:
                    conn.execute('INSERT OR IGNORE INTO vs_roster (event_id, name, cls) VALUES (?,?,?)', (eid, r['name'], r['cls'] or ''))
                conn.commit()
            except Exception:
                pass
        return {'ok': True, 'id': eid}

    @app.get('/api/vs/events/{eid}')
    def vs_event_detail(eid: int, conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        return _admin_detail(conn, eid)

    @app.put('/api/vs/events/{eid}')
    def vs_event_update(eid: int, body: SaveEventBody, conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _get_ev(conn, eid)
        data = body.data or {}
        sets, vals = [], []
        for k in EVENT_FIELDS:
            if k not in data:
                continue
            v = data[k]
            if k in INT_FIELDS:
                lo, hi = (1, 50) if k == 'max_pick' else (0, 1)
                v = _to_int(v, 1 if k == 'max_pick' else 1, lo, hi)
            elif k in ('bg_pos_x', 'bg_pos_y'):
                v = _to_float(v, 50, 0, 100)
            elif k == 'bg_dim':
                v = _to_float(v, 0.72, 0.0, 0.95)
            elif k == 'title':
                v = _clean_str(v, 60) or '未命名投票'
            else:
                v = _clean_str(v, TEXT_LIMITS.get(k, 120))
            sets.append(k + '=?')
            vals.append(v)
        sets.append('updated_at=?')
        vals.append(_now())
        vals.append(eid)
        conn.execute('UPDATE vs_events SET %s WHERE id=?' % ','.join(sets), vals)

        # 同步轮次与选项（按 id 原地更新，保留已有票数）
        if isinstance(data.get('rounds'), list):
            ev_existing = {r['id']: r for r in conn.execute('SELECT id FROM vs_rounds WHERE event_id=?', (eid,)).fetchall()}
            keep_rids = []
            for idx, r in enumerate(data['rounds'][:30], start=1):
                rid = r.get('id')
                try:
                    rid = int(rid) if rid else 0
                except Exception:
                    rid = 0
                name = _clean_str(r.get('name'), 30) or ('第%d组' % idx)
                theme = _clean_str(r.get('theme'), 40)
                en = _clean_str(r.get('en'), 50)
                rmax = _to_int(r.get('max_pick', 0), 0, 0, 50)
                if rid and rid in ev_existing:
                    conn.execute('UPDATE vs_rounds SET seq=?, name=?, theme=?, en=?, max_pick=? WHERE id=? AND event_id=?',
                                 (idx, name, theme, en, rmax, rid, eid))
                else:
                    cur = conn.execute('INSERT INTO vs_rounds (event_id, seq, name, theme, en, max_pick) VALUES (?,?,?,?,?,?)',
                                       (eid, idx, name, theme, en, rmax))
                    rid = cur.lastrowid
                keep_rids.append(rid)
                if isinstance(r.get('options'), list):
                    exist_opts = {o['id'] for o in conn.execute('SELECT id FROM vs_options WHERE round_id=?', (rid,)).fetchall()}
                    keep_oids = []
                    for oi, o in enumerate(r['options'][:300], start=1):
                        oid = o.get('id')
                        try:
                            oid = int(oid) if oid else 0
                        except Exception:
                            oid = 0
                        title = _clean_str(o.get('title'), 80)
                        if not title:
                            continue
                        tag = _clean_str(o.get('tag'), 40)
                        people = _clean_str(o.get('people'), 120)
                        org = _clean_str(o.get('org'), 80)
                        if oid and oid in exist_opts:
                            conn.execute('UPDATE vs_options SET seq=?, title=?, tag=?, people=?, org=? WHERE id=? AND event_id=?',
                                         (oi, title, tag, people, org, oid, eid))
                        else:
                            c2 = conn.execute('INSERT INTO vs_options (event_id, round_id, seq, title, tag, people, org) VALUES (?,?,?,?,?,?,?)',
                                              (eid, rid, oi, title, tag, people, org))
                            oid = c2.lastrowid
                        keep_oids.append(oid)
                    if keep_oids:
                        q = ','.join('?' * len(keep_oids))
                        conn.execute('DELETE FROM vs_vote_items WHERE event_id=? AND round_id=? AND option_id NOT IN (%s)' % q, [eid, rid] + keep_oids)
                        conn.execute('DELETE FROM vs_options WHERE event_id=? AND round_id=? AND id NOT IN (%s)' % q, [eid, rid] + keep_oids)
                    else:
                        conn.execute('DELETE FROM vs_vote_items WHERE event_id=? AND round_id=?', (eid, rid))
                        conn.execute('DELETE FROM vs_options WHERE event_id=? AND round_id=?', (eid, rid))
            # 删除被移除的轮次
            removed = [rid for rid in ev_existing if rid not in keep_rids]
            for rid in removed:
                rids_votes = [x[0] for x in conn.execute('SELECT id FROM vs_votes WHERE event_id=? AND round_id=?', (eid, rid)).fetchall()]
                for vid in rids_votes:
                    conn.execute('DELETE FROM vs_vote_items WHERE record_id=?', (vid,))
                conn.execute('DELETE FROM vs_votes WHERE event_id=? AND round_id=?', (eid, rid))
                conn.execute('DELETE FROM vs_options WHERE event_id=? AND round_id=?', (eid, rid))
                conn.execute('DELETE FROM vs_rounds WHERE id=? AND event_id=?', (rid, eid))
            # 清理已删除轮次的开放状态
            cur_open = [x for x in _open_list(_get_ev(conn, eid)) if x in keep_rids]
            conn.execute('UPDATE vs_events SET open_rounds=? WHERE id=?', (json.dumps(cur_open), eid))

        # 同步自定义板块（保留 id，已删板块的图片一并从磁盘清理）
        if isinstance(data.get('sections'), list):
            old_secs = {s['id']: s for s in _sections_list(conn, eid)}
            keep_sids = []
            for si, s in enumerate(data['sections'][:40], start=1):
                sid = s.get('id')
                try:
                    sid = int(sid) if sid else 0
                except Exception:
                    sid = 0
                stype = s.get('type') if s.get('type') in SEC_TYPES else 'text'
                title = _clean_str(s.get('title'), 80)
                body_txt = _clean_str(s.get('body'), 2000)
                link = _clean_str(s.get('link'), 300)
                if link and not re.match(r'^https?://', link, re.I):
                    link = ''
                btn_text = _clean_str(s.get('btn_text'), 30)
                place = 'top' if s.get('place') == 'top' else 'bottom'
                enabled = 1 if s.get('enabled', 1) else 0
                if sid and sid in old_secs:
                    conn.execute('UPDATE vs_sections SET seq=?, type=?, title=?, body=?, link=?, btn_text=?, place=?, enabled=? WHERE id=? AND event_id=?',
                                 (si, stype, title, body_txt, link, btn_text, place, enabled, sid, eid))
                else:
                    cur = conn.execute('INSERT INTO vs_sections (event_id, seq, type, title, body, link, btn_text, place, enabled) VALUES (?,?,?,?,?,?,?,?,?)',
                                       (eid, si, stype, title, body_txt, link, btn_text, place, enabled))
                    sid = cur.lastrowid
                keep_sids.append(sid)
            for sid in old_secs:
                if sid not in keep_sids:
                    conn.execute('DELETE FROM vs_sections WHERE id=? AND event_id=?', (sid, eid))
                    for fn in os.listdir(media_dir):
                        if fn.startswith('sec_%d.' % sid):
                            try:
                                os.remove(os.path.join(media_dir, fn))
                            except Exception:
                                pass
        conn.commit()
        return _admin_detail(conn, eid)

    @app.delete('/api/vs/events/{eid}')
    def vs_event_delete(eid: int, conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _get_ev(conn, eid)
        sids = [s['id'] for s in conn.execute('SELECT id FROM vs_sections WHERE event_id=?', (eid,)).fetchall()]
        for sql in ('DELETE FROM vs_vote_items WHERE event_id=?', 'DELETE FROM vs_votes WHERE event_id=?',
                    'DELETE FROM vs_roster WHERE event_id=?', 'DELETE FROM vs_options WHERE event_id=?',
                    'DELETE FROM vs_rounds WHERE event_id=?', 'DELETE FROM vs_sections WHERE event_id=?',
                    'DELETE FROM vs_events WHERE id=?'):
            conn.execute(sql, (eid,))
        conn.commit()
        for fn in os.listdir(media_dir):
            if fn.startswith('bg_%d.' % eid) or any(fn.startswith('sec_%d.' % s) for s in sids):
                try:
                    os.remove(os.path.join(media_dir, fn))
                except Exception:
                    pass
        return {'ok': True}

    def _save_pil_image(tmp_path, final_stem, max_side, quality):
        from PIL import Image, ImageOps
        try:
            im = Image.open(tmp_path)
            im.load()
            im = ImageOps.exif_transpose(im)
            if im.mode in ('RGBA', 'P', 'LA'):
                bg = Image.new('RGB', im.size, (255, 255, 255))
                rgba = im.convert('RGBA')
                bg.paste(rgba, mask=rgba.split()[-1])
                im = bg
            else:
                im = im.convert('RGB')
        except Exception:
            raise HTTPException(status_code=400, detail='图片文件损坏或格式无法识别')
        if max(im.size) > max_side:
            ratio = max_side / float(max(im.size))
            im = im.resize((int(im.size[0] * ratio), int(im.size[1] * ratio)), Image.Resampling.LANCZOS)
        final_path = os.path.join(media_dir, final_stem + '.jpg')
        tmp_out = final_path + '.tmp.jpg'
        im.save(tmp_out, format='JPEG', quality=quality, subsampling=1, optimize=True, progressive=True)
        if os.path.getsize(tmp_out) > 1600 * 1024:
            im.save(tmp_out, format='JPEG', quality=80, subsampling=1, optimize=True, progressive=True)
        _atomic_move(tmp_out, final_path)
        for ext in ('.png', '.webp', '.jpeg', '.bmp', '.tmp.jpg'):
            cand = os.path.join(media_dir, final_stem + ext)
            if cand != final_path and os.path.isfile(cand):
                try:
                    os.remove(cand)
                except Exception:
                    pass
        return final_path

    async def _read_img_upload(file):
        ext = os.path.splitext(file.filename or '')[1].lower()
        if ext not in IMG_EXTS:
            raise HTTPException(status_code=400, detail='请上传 JPG / PNG / WebP 格式的图片')
        tmp_path = os.path.join(media_dir, '.upload_%s.tmp' % uuid.uuid4().hex[:10])
        written = 0
        try:
            with open(tmp_path, 'wb') as out:
                while True:
                    chunk = await file.read(1024 * 512)
                    if not chunk:
                        break
                    written += len(chunk)
                    if written > 15 * 1024 * 1024:
                        raise HTTPException(status_code=400, detail='原图不能超过 15MB')
                    out.write(chunk)
            if written == 0:
                raise HTTPException(status_code=400, detail='上传文件为空')
            return tmp_path, written
        except Exception:
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
            raise

    @app.post('/api/vs/events/{eid}/bg')
    async def vs_upload_bg(eid: int, file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _get_ev(conn, eid)
        tmp_path, _ = await _read_img_upload(file)
        try:
            fp = _save_pil_image(tmp_path, 'bg_%d' % eid, 1920, 88)
        finally:
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
        size_b = os.path.getsize(fp)
        conn.execute('UPDATE vs_events SET bg_image=?, updated_at=? WHERE id=?', ('bg_%d.jpg' % eid, _now(), eid))
        conn.commit()
        return {'ok': True, 'url': _bg_url(_get_ev(conn, eid)), 'bytes': size_b}

    @app.delete('/api/vs/events/{eid}/bg')
    def vs_clear_bg(eid: int, conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _get_ev(conn, eid)
        for fn in os.listdir(media_dir):
            if fn.startswith('bg_%d.' % eid):
                try:
                    os.remove(os.path.join(media_dir, fn))
                except Exception:
                    pass
        conn.execute('UPDATE vs_events SET bg_image=\'\' WHERE id=?', (eid,))
        conn.commit()
        return {'ok': True}

    @app.post('/api/vs/events/{eid}/sections/{sid}/image')
    async def vs_upload_sec_img(eid: int, sid: int, file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _get_ev(conn, eid)
        r = conn.execute('SELECT id FROM vs_sections WHERE id=? AND event_id=?', (sid, eid)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail='自定义板块不存在，请先保存板块再上传图片')
        tmp_path, _ = await _read_img_upload(file)
        try:
            fp = _save_pil_image(tmp_path, 'sec_%d' % sid, 1280, 86)
        finally:
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass
        conn.execute('UPDATE vs_sections SET image=? WHERE id=? AND event_id=?', ('sec_%d.jpg' % sid, sid, eid))
        conn.commit()
        return {'ok': True, 'url': '/vs-media/sec_%d.jpg?v=%d' % (sid, int(os.path.getmtime(fp)))}

    @app.delete('/api/vs/events/{eid}/sections/{sid}/image')
    def vs_del_sec_img(eid: int, sid: int, conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        _get_ev(conn, eid)
        for fn in os.listdir(media_dir):
            if fn.startswith('sec_%d.' % sid):
                try:
                    os.remove(os.path.join(media_dir, fn))
                except Exception:
                    pass
        conn.execute('UPDATE vs_sections SET image=\'\' WHERE id=? AND event_id=?', (sid, eid))
        conn.commit()
        return {'ok': True}

    @app.get('/api/vs/events/{eid}/export')
    def vs_event_export(eid: int, conn=Depends(get_db), user=Depends(get_current_user)):
        _require_studio_admin(conn, user)
        return _json_download(_package_of_event(conn, eid), '投票活动模板-%d.json' % eid)

    # ==================== 现场运营（平台管理员 Token 或活动口令） ====================
    def _admin_state(conn, eid):
        ev = _get_ev(conn, eid)
        rounds = []
        for r in conn.execute('SELECT id, seq, name, theme FROM vs_rounds WHERE event_id=? ORDER BY seq, id', (eid,)).fetchall():
            rounds.append({
                'id': r['id'], 'seq': r['seq'], 'name': r['name'], 'theme': r['theme'],
                'voters': conn.execute('SELECT COUNT(*) FROM vs_votes WHERE event_id=? AND round_id=?', (eid, r['id'])).fetchone()[0],
            })
        return {'open_rounds': _open_list(ev), 'countdown': _countdown(ev),
                'roster': conn.execute('SELECT COUNT(*) FROM vs_roster WHERE event_id=?', (eid,)).fetchone()[0],
                'rounds': rounds}

    @app.post('/api/vs/events/{eid}/ops/auth')
    def vs_ops_auth(eid: int, body: OpsKeyBody, authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, body.key, authorization)
        return {'ok': True, 'state': _admin_state(conn, eid)}

    @app.get('/api/vs/events/{eid}/ops/state')
    def vs_ops_state(eid: int, key: str = '', authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, key, authorization)
        return _admin_state(conn, eid)

    @app.post('/api/vs/events/{eid}/ops/round')
    def vs_ops_round(eid: int, body: RoundOpsBody, authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, body.key, authorization)
        ev = _get_ev(conn, eid)
        valid_ids = [r[0] for r in conn.execute('SELECT id FROM vs_rounds WHERE event_id=?', (eid,)).fetchall()]
        cur = set(_open_list(ev))
        if body.all_open:
            cur = set(valid_ids)
        elif body.all_close:
            cur = set()
        else:
            if body.round_id not in valid_ids:
                raise HTTPException(status_code=400, detail='该轮次不存在')
            if body.on is None:
                body.on = body.round_id not in cur
            if body.on:
                cur.add(body.round_id)
            else:
                cur.discard(body.round_id)
        # 按轮次顺序输出
        ordered = [r[0] for r in conn.execute('SELECT id FROM vs_rounds WHERE event_id=? ORDER BY seq, id', (eid,)).fetchall() if r[0] in cur]
        conn.execute('UPDATE vs_events SET open_rounds=?, updated_at=? WHERE id=?', (json.dumps(ordered), _now(), eid))
        conn.commit()
        return {'ok': True, 'open_rounds': ordered}

    @app.post('/api/vs/events/{eid}/ops/countdown')
    def vs_ops_countdown(eid: int, body: CdOpsBody, authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, body.key, authorization)
        _get_ev(conn, eid)
        m = int(body.minutes or 0)
        if m > 180:
            raise HTTPException(status_code=400, detail='倒计时最长 180 分钟')
        label = _clean_str(body.label, 30) or '距离投票截止'
        if body.clear or m <= 0:
            conn.execute("UPDATE vs_events SET cd_start='', cd_min=0, cd_label=? WHERE id=?", (label, eid))
        else:
            conn.execute('UPDATE vs_events SET cd_start=?, cd_min=?, cd_label=? WHERE id=?', (_now(), m, label, eid))
        conn.commit()
        return {'ok': True, 'countdown': _countdown(_get_ev(conn, eid))}

    @app.get('/api/vs/events/{eid}/ops/roster')
    def vs_ops_roster(eid: int, key: str = '', authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, key, authorization)
        items = [{'name': r['name'], 'cls': r['cls']} for r in conn.execute('SELECT name, cls FROM vs_roster WHERE event_id=? ORDER BY id', (eid,)).fetchall()]
        return {'count': len(items), 'items': items}

    @app.post('/api/vs/events/{eid}/ops/roster/import')
    def vs_ops_roster_import(eid: int, body: RosterImportBody, authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, body.key, authorization)
        _get_ev(conn, eid)
        text = (body.text or '').replace('\r', '')[:200000]
        mode = 'update' if (body.mode or '').lower() == 'update' else 'skip'
        exist = {r['name']: r['cls'] for r in conn.execute('SELECT name, cls FROM vs_roster WHERE event_id=?', (eid,)).fetchall()}
        plan, seen, upd_map = [], set(), {}
        dup_same, dup_text, invalid = [], [], []
        for raw in text.split('\n'):
            base = raw.strip()
            if not base:
                continue
            for line in _split_names(base):
                for sep in ('\t', ',', '，', ' ', '、'):
                    if sep in line:
                        parts = [p.strip() for p in line.split(sep, 1)]
                        break
                else:
                    parts = [line, '']
                nm = ''.join(parts[0].split())[:20]
                cls = (parts[1] if len(parts) > 1 else '').strip()[:40]
                if len(nm) < 2 or nm in ('姓名', '名字', '学生姓名'):
                    invalid.append(line[:24])
                    continue
                if nm in exist or nm in seen:
                    if nm in exist and nm not in seen:
                        dup_same.append(nm)
                    elif nm in seen:
                        dup_text.append(nm)
                    seen.add(nm)
                    if mode == 'update' and cls:
                        upd_map[nm] = cls
                    continue
                seen.add(nm)
                plan.append((nm, cls))
        total_now = conn.execute('SELECT COUNT(*) FROM vs_roster WHERE event_id=?', (eid,)).fetchone()[0]
        res = {'ok': True, 'dry_run': bool(body.dry_run), 'added': len(plan), 'updated': len(upd_map),
               'skipped': len(dup_same) + len(dup_text) + len(invalid),
               'dup_same': dup_same[:80], 'dup_in_text': dup_text[:80], 'invalid': invalid[:20], 'total': total_now}
        if body.dry_run:
            return res
        for nm, cls in plan:
            conn.execute('INSERT OR IGNORE INTO vs_roster (event_id, name, cls) VALUES (?,?,?)', (eid, nm, cls))
        for nm, cls in upd_map.items():
            conn.execute('UPDATE vs_roster SET cls=? WHERE event_id=? AND name=?', (cls, eid, nm))
        conn.commit()
        res['total'] = conn.execute('SELECT COUNT(*) FROM vs_roster WHERE event_id=?', (eid,)).fetchone()[0]
        return res

    @app.post('/api/vs/events/{eid}/ops/roster/delete')
    def vs_ops_roster_delete(eid: int, body: RosterDelBody, authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, body.key, authorization)
        names = []
        for raw in (body.names or [])[:200]:
            nm = ''.join(str(raw or '').split())[:20]
            if nm and nm not in names:
                names.append(nm)
        for nm in names:
            conn.execute('DELETE FROM vs_roster WHERE event_id=? AND name=?', (eid, nm))
        conn.commit()
        total = conn.execute('SELECT COUNT(*) FROM vs_roster WHERE event_id=?', (eid,)).fetchone()[0]
        return {'ok': True, 'total': total}

    @app.post('/api/vs/events/{eid}/ops/roster/clear')
    def vs_ops_roster_clear(eid: int, body: OpsKeyBody, authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, body.key, authorization)
        conn.execute('DELETE FROM vs_roster WHERE event_id=?', (eid,))
        conn.commit()
        return {'ok': True, 'total': 0}

    @app.get('/api/vs/events/{eid}/ops/lookup')
    def vs_ops_lookup(eid: int, name: str = '', key: str = '', authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, key, authorization)
        nm = ''.join((name or '').split())[:20]
        if len(nm) < 2:
            raise HTTPException(status_code=400, detail='请填写完整姓名（至少 2 个字）')
        rows = [dict(r) for r in conn.execute(
            'SELECT id, round_id, device_id, voter_name, ip, created_at FROM vs_votes WHERE event_id=? AND voter_name=? ORDER BY created_at DESC',
            (eid, nm)).fetchall()]
        rnames = {r['id']: r['name'] for r in conn.execute('SELECT id, name FROM vs_rounds WHERE event_id=?', (eid,)).fetchall()}
        for r in rows:
            r['round_name'] = rnames.get(r['round_id'], str(r['round_id']))
            r['device_short'] = (r['device_id'] or '')[-6:]
            r['programs'] = [dict(x) for x in conn.execute(
                'SELECT o.id, o.seq, o.title, o.tag FROM vs_vote_items vi JOIN vs_options o ON o.id=vi.option_id WHERE vi.record_id=? ORDER BY o.seq',
                (r['id'],)).fetchall()]
        return {'name': nm, 'count': len(rows), 'records': rows}

    @app.post('/api/vs/events/{eid}/ops/delete')
    def vs_ops_vote_delete(eid: int, body: VoteDelBody, authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, body.key, authorization)
        rid = (body.record_id or '').strip()
        r = conn.execute('SELECT id FROM vs_votes WHERE id=? AND event_id=?', (rid, eid)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail='投票记录不存在或已删除')
        conn.execute('DELETE FROM vs_vote_items WHERE record_id=?', (rid,))
        conn.execute('DELETE FROM vs_votes WHERE id=? AND event_id=?', (rid, eid))
        conn.commit()
        return {'ok': True}

    @app.post('/api/vs/events/{eid}/ops/reset')
    def vs_ops_vote_reset(eid: int, body: VoteResetBody, authorization: str = Header(None), conn=Depends(get_db)):
        _ops_allowed(conn, eid, body.key, authorization)
        _get_ev(conn, eid)
        rid = int(body.round_id or 0)
        if rid:
            vids = [x[0] for x in conn.execute('SELECT id FROM vs_votes WHERE event_id=? AND round_id=?', (eid, rid)).fetchall()]
            for v in vids:
                conn.execute('DELETE FROM vs_vote_items WHERE record_id=?', (v,))
            conn.execute('DELETE FROM vs_votes WHERE event_id=? AND round_id=?', (eid, rid))
        else:
            conn.execute('DELETE FROM vs_vote_items WHERE event_id=?', (eid,))
            conn.execute('DELETE FROM vs_votes WHERE event_id=?', (eid,))
        conn.commit()
        return {'ok': True, 'round_id': rid}

    @app.get('/api/vs/events/{eid}/export-csv')
    def vs_export_csv(eid: int, key: str = '', authorization: str = Header(None), token: str = Query(None), conn=Depends(get_db)):
        ok = False
        ev = _get_ev(conn, eid)
        if key and key == ev.get('admin_key'):
            ok = True
        if not ok:
            try:
                u = get_current_user(authorization=authorization, token=token, conn=conn)
                ok = _can_manage(u)
            except Exception:
                ok = False
        if not ok:
            raise HTTPException(status_code=403, detail='请先登录管理员账号或携带正确口令')
        rounds = [dict(r) for r in conn.execute('SELECT id, seq, name FROM vs_rounds WHERE event_id=? ORDER BY seq, id', (eid,)).fetchall()]
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['轮次/分组', '序号', '名称', '标签/类别', '表演者/作者', '班级/单位', '得票数'])
        for r in rounds:
            opts = conn.execute('SELECT * FROM vs_options WHERE round_id=? ORDER BY seq, id', (r['id'],)).fetchall()
            for o in opts:
                cnt = conn.execute('SELECT COUNT(*) FROM vs_vote_items WHERE event_id=? AND option_id=?', (eid, o['id'])).fetchone()[0]
                w.writerow([r['name'], o['seq'], o['title'], o['tag'], o['people'], o['org'], cnt])
        data = buf.getvalue().encode('utf-8-sig')
        return Response(content=data, media_type='text/csv', headers={
            'Content-Disposition': 'attachment; filename="vote_result_%d.csv"' % eid})

    # ==================== 公共投票接口（免登录） ====================
    def _roster_count(conn, eid):
        return conn.execute('SELECT COUNT(*) FROM vs_roster WHERE event_id=?', (eid,)).fetchone()[0]

    @app.get('/api/vs/public/{eid}/meta')
    def vs_public_meta(eid: int, conn=Depends(get_db)):
        ev = _get_ev(conn, eid)
        rounds = [{'id': r['id'], 'name': r['name'], 'theme': r['theme'], 'en': r['en'], 'max_pick': r['max_pick']}
                  for r in conn.execute('SELECT id, name, theme, en, max_pick FROM vs_rounds WHERE event_id=? ORDER BY seq, id', (eid,)).fetchall()]
        open_ids = _open_list(ev)
        return {'event': _event_public_cfg(ev), 'rounds': rounds, 'open_rounds': open_ids,
                'open_round': open_ids[0] if len(open_ids) == 1 else 0,
                'roster': _roster_count(conn, eid), 'countdown': _countdown(ev),
                'sections': _sections_list(conn, eid, only_enabled=True)}

    @app.get('/api/vs/public/{eid}/options')
    def vs_public_options(eid: int, round_id: int = 0, conn=Depends(get_db)):
        _get_ev(conn, eid)
        if round_id:
            rows = conn.execute('SELECT id, round_id, seq, title, tag, people, org FROM vs_options WHERE event_id=? AND round_id=? ORDER BY seq, id', (eid, round_id)).fetchall()
        else:
            rows = conn.execute('SELECT id, round_id, seq, title, tag, people, org FROM vs_options WHERE event_id=? ORDER BY seq, id', (eid,)).fetchall()
        return [dict(r) for r in rows]

    @app.get('/api/vs/public/{eid}/status')
    def vs_public_status(eid: int, device_id: str = '', conn=Depends(get_db)):
        _get_ev(conn, eid)
        dev = (device_id or '').strip()[:64]
        out = {}
        if dev:
            for v in conn.execute('SELECT id, round_id FROM vs_votes WHERE event_id=? AND device_id=?', (eid, dev)).fetchall():
                items = [x[0] for x in conn.execute('SELECT option_id FROM vs_vote_items WHERE record_id=?', (v['id'],)).fetchall()]
                out[str(v['round_id'])] = items
        return {'rounds': out}

    def _name_taken(conn, eid, rid, nm, dev):
        r = conn.execute('SELECT device_id FROM vs_votes WHERE event_id=? AND round_id=? AND voter_name=?', (eid, rid, nm)).fetchone()
        if not r:
            return ''
        return 'self' if r['device_id'] == dev else 'other'

    @app.get('/api/vs/public/{eid}/check_name')
    def vs_public_check_name(eid: int, name: str = '', round_id: int = 0, device_id: str = '', conn=Depends(get_db)):
        _get_ev(conn, eid)
        nm = ''.join((name or '').split())[:20]
        total = _roster_count(conn, eid)
        rid = int(round_id or 0)
        dev = (device_id or '').strip()[:64] or '-'
        taken = _name_taken(conn, eid, rid, nm, dev) == 'other' if nm else False
        base = {'roster': total, 'voted': taken, 'name': nm}
        if len(nm) < 2:
            base.update({'ok': False, 'msg': '请填写完整姓名'})
        elif taken:
            base.update({'ok': False, 'msg': '「%s」本轮已经投过票了' % nm})
        elif total == 0:
            base.update({'ok': True, 'msg': '可直接投票'})
        elif _vote_in_vs_roster(conn, eid, nm):
            base.update({'ok': True, 'msg': '核对通过'})
        else:
            base.update({'ok': False, 'msg': '名单里没有找到，请核对姓名'})
        return base

    def _vote_in_vs_roster(conn, eid, nm):
        return conn.execute('SELECT 1 FROM vs_roster WHERE event_id=? AND name=?', (eid, nm)).fetchone() is not None

    @app.post('/api/vs/public/{eid}/submit')
    def vs_public_submit(eid: int, payload: Dict[str, Any], request: Request, conn=Depends(get_db)):
        ev = _get_ev(conn, eid)
        try:
            rid = int(payload.get('round_id') or 0)
        except Exception:
            rid = 0
        valid_rids = [r[0] for r in conn.execute('SELECT id FROM vs_rounds WHERE event_id=?', (eid,)).fetchall()]
        if rid not in valid_rids:
            raise HTTPException(status_code=400, detail='投票分组不存在')
        if rid not in _open_list(ev):
            raise HTTPException(status_code=400, detail='该组投票未开放或已结束')

        ids = []
        for x in (payload.get('option_ids') or []):
            try:
                x = int(x)
            except Exception:
                raise HTTPException(status_code=400, detail='选项参数有误')
            if x not in ids:
                ids.append(x)
        max_pick = int(ev['max_pick'] or 4)
        rrow = conn.execute('SELECT max_pick FROM vs_rounds WHERE id=?', (rid,)).fetchone()
        if rrow and rrow['max_pick']:
            max_pick = int(rrow['max_pick'])
        max_pick = max(1, min(50, max_pick))
        if not ids:
            raise HTTPException(status_code=400, detail='请至少选择 1 个选项')
        if len(ids) > max_pick:
            raise HTTPException(status_code=400, detail='本轮最多选择 %d 项' % max_pick)

        dev = str(payload.get('device_id') or '').strip()[:64]
        if not dev:
            raise HTTPException(status_code=400, detail='设备标识缺失，请刷新页面重试')
        require_name = int(ev['require_name'] if ev['require_name'] is not None else 1)
        name = ''.join(str(payload.get('voter_name') or '').split())[:20]
        if require_name and len(name) < 2:
            raise HTTPException(status_code=400, detail='请填写你的姓名（至少 2 个字）')
        use_roster = int(ev['use_roster'] if ev['use_roster'] is not None else 1)
        if use_roster and name and _roster_count(conn, eid) > 0 and not _vote_in_vs_roster(conn, eid, name):
            raise HTTPException(status_code=400, detail='名单里没有找到「%s」，请核对姓名' % name)

        q = ','.join('?' * len(ids))
        valid_opts = {r[0] for r in conn.execute('SELECT id FROM vs_options WHERE event_id=? AND round_id=? AND id IN (%s)' % q, [eid, rid] + ids).fetchall()}
        if len(valid_opts) != len(ids):
            raise HTTPException(status_code=400, detail='所选选项不属于本轮投票')

        cur = conn.cursor()
        if cur.execute('SELECT id FROM vs_votes WHERE event_id=? AND round_id=? AND device_id=?', (eid, rid, dev)).fetchone():
            raise HTTPException(status_code=400, detail='本轮你已经投过票啦')
        if name:
            t = _name_taken(conn, eid, rid, name, dev)
            if t == 'self':
                raise HTTPException(status_code=400, detail='本轮你已经投过票啦')
            if t == 'other':
                raise HTTPException(status_code=400, detail='「%s」本轮已经投过票了，如确有重名请联系工作人员' % name)

        now = _now()
        vid = str(uuid.uuid4())
        try:
            conn.execute('INSERT INTO vs_votes (id, event_id, round_id, device_id, voter_name, ip, ua, created_at) VALUES (?,?,?,?,?,?,?,?)',
                         (vid, eid, rid, dev, name if require_name else '', _vote_ip(request), (request.headers.get('user-agent') or '')[:200], now))
            conn.executemany('INSERT INTO vs_vote_items (record_id, event_id, round_id, option_id) VALUES (?,?,?,?)',
                             [(vid, eid, rid, pid) for pid in ids])
            conn.commit()
        except sqlite3.IntegrityError:
            conn.rollback()
            raise HTTPException(status_code=400, detail='本轮你已经投过票啦')
        return {'ok': True, 'round_id': rid, 'option_ids': ids}

    @app.get('/api/vs/public/{eid}/stats')
    def vs_public_stats(eid: int, conn=Depends(get_db)):
        ev = _get_ev(conn, eid)
        open_ids = _open_list(ev)
        cnt_map = {row[0]: row[1] for row in conn.execute('SELECT option_id, COUNT(*) FROM vs_vote_items WHERE event_id=? GROUP BY option_id', (eid,)).fetchall()}
        voters_map = {row[0]: row[1] for row in conn.execute('SELECT round_id, COUNT(*) FROM vs_votes WHERE event_id=? GROUP BY round_id', (eid,)).fetchall()}
        all_opts = conn.execute('SELECT id, round_id, seq, title, tag, people, org FROM vs_options WHERE event_id=? ORDER BY seq, id', (eid,)).fetchall()
        by_r = {}
        for o in all_opts:
            by_r.setdefault(o['round_id'], []).append(o)
        rounds = []
        for r in conn.execute('SELECT * FROM vs_rounds WHERE event_id=? ORDER BY seq, id', (eid,)).fetchall():
            rid = r['id']
            items = []
            for o in by_r.get(rid, []):
                d = dict(o)
                d['votes'] = cnt_map.get(o['id'], 0)
                items.append(d)
            voters = voters_map.get(rid, 0)
            rounds.append({'id': rid, 'key': rid, 'name': r['name'], 'theme': r['theme'], 'en': r['en'], 'seq': r['seq'],
                           'voters': voters, 'total_votes': sum(i['votes'] for i in items), 'items': items})
        return {'event': _event_public_cfg(ev), 'rounds': rounds, 'open_rounds': open_ids,
                'open_round': open_ids[0] if len(open_ids) == 1 else 0,
                'countdown': _countdown(ev), 'updated_at': _now()}

    @app.get('/api/vs/public/{eid}/qr.png')
    def vs_public_qr(eid: int, request: Request, r: int = 0, conn=Depends(get_db)):
        _get_ev(conn, eid)
        import qrcode
        host = (request.headers.get('host') or request.url.netloc or '').strip()
        proto = (request.headers.get('x-forwarded-proto') or request.url.scheme or 'http').split(',')[0].strip()
        if ':' in host:
            hp = host.rsplit(':', 1)
            if hp[1] in ('80', '443'):
                host = hp[0]
        if host and not host.startswith(('127.0.0.1', 'localhost', '0.0.0.0')) and proto == 'http':
            proto = 'https'
        base = ('%s://%s' % (proto, host)) if host else str(request.base_url).rstrip('/')
        url = base + '/vote/e/%d' % eid + ('?r=%d' % r if r else '')
        img = qrcode.make(url, box_size=8, border=2)
        buf = io.BytesIO()
        img.save(buf, format='PNG')
        return Response(content=buf.getvalue(), media_type='image/png', headers={'Cache-Control': 'no-store'})


def _vote_ip(request):
    fwd = (request.headers.get('x-forwarded-for') or '').split(',')[0].strip()
    if fwd:
        return fwd[:45]
    return (request.client.host if request.client else '') or ''
