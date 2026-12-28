# -*- coding: utf-8 -*-
"""宣传门户（城治数字空间）媒体槽位管理：
- 10 张首屏轮播横幅 + 3 张风采卡 + 12 张团学影像照片位 + 1 个宣传视频位；替换时同名覆盖清理旧文件，磁盘永不累积垃圾
- 横幅/卡片图片压缩至最长边 1920px JPEG，影像集照片压缩至 1200px 更省空间；视频限制默认 40MB 且支持 Range 播放
- 公开读取无需登录；上传/恢复默认仅限管理员或总管本人账号
"""
import io
import os
import json
import time
import shutil
from datetime import datetime

from fastapi import Depends, Header, Query, HTTPException, UploadFile, File
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Optional

MEDIA_DIR_NAME = 'portal_media'
CFG_KEY = 'portal_media_overrides'
TEXT_CFG_KEY = 'portal_text_overrides'
TEXT_SLOTS = tuple('hero_%d' % i for i in range(1, 11))
MOMENT_SLOTS = tuple('moment_%d' % i for i in range(1, 21))
IMG_EXTS = {'.jpg', '.jpeg', '.png', '.webp', '.bmp'}
VID_EXTS = {'.mp4', '.webm'}
ALL_SLOT_EXTS = ('.jpg', '.mp4', '.webm')


def _atomic_move(src, dst):
    """原子替换文件；Windows 杀毒/索引短暂锁文件时做退避重试，最后兜底 copyfile 覆盖。"""
    for attempt in range(10):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            time.sleep(0.12 * (attempt + 1))
    for attempt in range(5):
        try:
            shutil.copyfile(src, dst)
            try:
                os.remove(src)
            except Exception:
                pass
            return
        except PermissionError:
            time.sleep(0.2)

TEXT_LIMITS = {'title_max': 50, 'desc_max': 200}

DEFAULT_HERO_TEXTS = {
    'hero_1': {
        'title': '从一本台账，走向数字协同',
        'desc': '城治数字空间汇聚物资管理、考勤早自习、就业材料归档与移动审核工具，让学生会的每一项日常事务清晰、规范、可追溯。',
    },
    'hero_2': {
        'title': '让数据多跑路，让同学少跑腿',
        'desc': '电脑网页深度处理，微信小程序「志记助手」随身协同。物资借用归还、考勤记录查询与活动信息审核，一部手机随时掌握。',
    },
    'hero_3': {
        'title': '用专业所长，做有温度的数字化工具',
        'desc': '由学生团队结合大数据管理与应用专业实践自主设计、开发与持续运维，把课堂知识转化为服务集体的真实能力。',
    },
    'hero_4': {
        'title': '赛场逐梦，燃动青春力量',
        'desc': '田径赛场上的全力冲刺、篮球场边的呐喊助威——镜头定格的不只是比分，更是少年意气与并肩作战的情谊。',
    },
    'hero_5': {
        'title': '迎风奔跑，让热爱奔赴远方',
        'desc': '每一次起跑都是对自我的挑战，每一声加油都凝聚着集体的温度。在这里，速度与力量共同写下青春的注脚。',
    },
    'hero_6': {
        'title': '微光成炬，志愿同行在路上',
        'desc': '社区服务、赛事保障、迎新引导……哪里有需要，哪里就有志愿者的身影，用行动把温暖送到更多角落。',
    },
    'hero_7': {
        'title': '以热爱为名，赴一场青春之约',
        'desc': '舞台灯光亮起的那一刻，所有的排练与打磨都化作掌声。校园文艺与社团活动，让每一种才华都被看见。',
    },
    'hero_8': {
        'title': '在交流碰撞中，解锁成长新思路',
        'desc': '从主题团日到经验分享会，从专题研讨到技能训练营，让思想在交流中碰撞，让成长在分享中加速。',
    },
    'hero_9': {
        'title': '向上攀登，山顶自有好风景',
        'desc': '像登山一样做学生工作：一步一个脚印，翻过陡坡与难关，站在更高处看见更辽阔的风景。',
    },
    'hero_10': {
        'title': '星辰大海，与你共赴下一程',
        'desc': '记录走过的每一个脚印，也期待下一段旅程的同行者。城治数字空间，持续为每一份热爱留档发光。',
    },
}
DEFAULT_MOMENT_TEXTS = {
    'moment_1': {
        'title': '骨干领航 · 智汇未来',
        'desc': '一纸聘书，一份沉甸甸的担当。新一届学生骨干正式接棒，向着新目标出发。',
    },
    'moment_2': {
        'title': '青衿之志 · 艺彩飞扬',
        'desc': '校园文化艺术节开幕式上的笑脸与盛装，把青春最绚烂的一面留在舞台中央。',
    },
    'moment_3': {
        'title': '同心同行 · 团学一家亲',
        'desc': '定格下属于我们的集体大合影，镜头里的每一张笑脸都是并肩前行的底气。',
    },
    'moment_4': {
        'title': '城治集结 · 燃动赛场',
        'desc': '迎风扬起的蓝色「城治」大旗与满场呐喊，是运动会场上最振奋人心的画面。',
    },
    'moment_5': {
        'title': '数字青年领袖训练营',
        'desc': '在培训与历练中汲取成长养分，带着新理念与新本领回到学生工作一线。',
    },
    'moment_6': {
        'title': '荣耀时刻 · 收获满满',
        'desc': '把奖牌举过头顶，把汗水化作掌声。集体的荣誉，属于每一个拼过的人。',
    },
    'moment_7': {
        'title': '华灯初上 · 欢聚一堂',
        'desc': '礼堂里灯光璀璨、笑声满堂，一场属于我们自己的文艺盛宴温暖了冬夜。',
    },
    'moment_8': {
        'title': '蓝色方阵 · 青春定格',
        'desc': '蓝色旗帜在看台前迎风招展，整齐的队伍与笑容定格下团结的模样。',
    },
    'moment_9': {
        'title': '数绘新篇 · 接力前行',
        'desc': '换届与表彰不是终点，而是下一段征程的起点，愿我们继续携手向前。',
    },
    'moment_10': {
        'title': '团学精彩瞬间 10',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_11': {
        'title': '团学精彩瞬间 11',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_12': {
        'title': '团学精彩瞬间 12',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_13': {
        'title': '团学精彩瞬间 13',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_14': {
        'title': '团学精彩瞬间 14',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_15': {
        'title': '团学精彩瞬间 15',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_16': {
        'title': '团学精彩瞬间 16',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_17': {
        'title': '团学精彩瞬间 17',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_18': {
        'title': '团学精彩瞬间 18',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_19': {
        'title': '团学精彩瞬间 19',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
    'moment_20': {
        'title': '团学精彩瞬间 20',
        'desc': '记录团学工作与校园活动中的闪光时刻。',
    },
}

BUILTIN_MOMENT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'portal_moments')


def _builtin_moment_url(idx):
    fn = 'm_%02d.jpg' % idx
    if os.path.isfile(os.path.join(BUILTIN_MOMENT_DIR, fn)):
        return '/static/portal_moments/' + fn
    return ''


DEFAULT_SLOTS = {
    'hero_1': {'kind': 'image', 'url': '/static/portal_assets/hero_1.jpg', 'label': '首屏主横幅 1'},
    'hero_2': {'kind': 'image', 'url': '/static/portal_assets/hero_2.jpg', 'label': '首屏主横幅 2'},
    'hero_3': {'kind': 'image', 'url': '/static/portal_assets/hero_3.jpg', 'label': '首屏主横幅 3'},
    'hero_4': {'kind': 'image', 'url': '/static/portal_assets/hero_4.jpg', 'label': '首屏主横幅 4'},
    'hero_5': {'kind': 'image', 'url': '/static/portal_assets/hero_5.jpg', 'label': '首屏主横幅 5'},
    'hero_6': {'kind': 'image', 'url': '/static/portal_assets/hero_6.jpg', 'label': '首屏主横幅 6'},
    'hero_7': {'kind': 'image', 'url': '/static/portal_assets/hero_7.jpg', 'label': '首屏主横幅 7'},
    'hero_8': {'kind': 'image', 'url': '/static/portal_assets/hero_8.jpg', 'label': '首屏主横幅 8'},
    'hero_9': {'kind': 'image', 'url': '/static/portal_assets/hero_9.jpg', 'label': '首屏主横幅 9'},
    'hero_10': {'kind': 'image', 'url': '/static/portal_assets/hero_10.jpg', 'label': '首屏主横幅 10'},
    'card_1': {'kind': 'image', 'url': '/static/portal_assets/card_1.jpg', 'label': '风采展示卡片 1'},
    'card_2': {'kind': 'image', 'url': '/static/portal_assets/card_2.jpg', 'label': '风采展示卡片 2'},
    'card_3': {'kind': 'image', 'url': '/static/portal_assets/card_3.jpg', 'label': '风采展示卡片 3'},
    'moment_1': {'kind': 'image', 'url': '/static/portal_moments/m_01.jpg', 'label': '团学影像 1'},
    'moment_2': {'kind': 'image', 'url': '/static/portal_moments/m_02.jpg', 'label': '团学影像 2'},
    'moment_3': {'kind': 'image', 'url': '/static/portal_moments/m_03.jpg', 'label': '团学影像 3'},
    'moment_4': {'kind': 'image', 'url': '/static/portal_moments/m_04.jpg', 'label': '团学影像 4'},
    'moment_5': {'kind': 'image', 'url': '/static/portal_moments/m_05.jpg', 'label': '团学影像 5'},
    'moment_6': {'kind': 'image', 'url': '/static/portal_moments/m_06.jpg', 'label': '团学影像 6'},
    'moment_7': {'kind': 'image', 'url': '/static/portal_moments/m_07.jpg', 'label': '团学影像 7'},
    'moment_8': {'kind': 'image', 'url': '/static/portal_moments/m_08.jpg', 'label': '团学影像 8'},
    'moment_9': {'kind': 'image', 'url': '/static/portal_moments/m_09.jpg', 'label': '团学影像 9'},
    'moment_10': {'kind': 'image', 'url': '', 'label': '团学影像 10'},
    'moment_11': {'kind': 'image', 'url': '', 'label': '团学影像 11'},
    'moment_12': {'kind': 'image', 'url': '', 'label': '团学影像 12'},
    'moment_13': {'kind': 'image', 'url': '', 'label': '团学影像 13'},
    'moment_14': {'kind': 'image', 'url': '', 'label': '团学影像 14'},
    'moment_15': {'kind': 'image', 'url': '', 'label': '团学影像 15'},
    'moment_16': {'kind': 'image', 'url': '', 'label': '团学影像 16'},
    'moment_17': {'kind': 'image', 'url': '', 'label': '团学影像 17'},
    'moment_18': {'kind': 'image', 'url': '', 'label': '团学影像 18'},
    'moment_19': {'kind': 'image', 'url': '', 'label': '团学影像 19'},
    'moment_20': {'kind': 'image', 'url': '', 'label': '团学影像 20'},
    'video_main': {'kind': 'placeholder', 'url': '/static/portal_assets/video_poster.jpg', 'label': '平台宣传视频'},
}
SLOT_LABELS = {k: v['label'] for k, v in DEFAULT_SLOTS.items()}


class PortalTextIn(BaseModel):
    title: Optional[str] = None
    desc: Optional[str] = None
    pos_x: Optional[float] = None
    pos_y: Optional[float] = None
    text_y: Optional[float] = None


def register_portal_routes(app, get_db, get_current_user, upload_dir, data_owner_username='zhouxinyue', static_cls=None):
    media_dir = os.path.join(upload_dir, MEDIA_DIR_NAME)
    os.makedirs(media_dir, exist_ok=True)

    if static_cls is not None:
        # Starlette StaticFiles 原生支持视频 Range 请求与拖动进度条，缓存 1 小时并由 URL ?v= 时间戳防旧缓存
        app.mount('/portal-media', static_cls(directory=media_dir, max_age=3600), name='portal-media-static')

    max_video_mb = int(os.environ.get('PORTAL_MAX_VIDEO_MB', '40') or '40')
    max_video_bytes = max_video_mb * 1024 * 1024
    max_img_raw_bytes = 20 * 1024 * 1024

    def _cfg_get(conn, key, default=''):
        try:
            r = conn.execute('SELECT value FROM config WHERE key=?', (key,)).fetchone()
            return r['value'] if r else default
        except Exception:
            return default

    def _cfg_set(conn, key, value):
        conn.execute('INSERT OR REPLACE INTO config (key, value) VALUES (?, ?)', (key, str(value)))
        conn.commit()

    def _overrides(conn):
        try:
            d = json.loads(_cfg_get(conn, CFG_KEY, '{}'))
            return d if isinstance(d, dict) else {}
        except Exception:
            return {}

    def _can_manage(user):
        return bool(user and (user.get('role') == 'admin' or user.get('username') == data_owner_username))

    def _payload(conn, can_edit=False):
        ov = _overrides(conn)
        try:
            text_ov = json.loads(_cfg_get(conn, TEXT_CFG_KEY, '{}'))
            if not isinstance(text_ov, dict):
                text_ov = {}
        except Exception:
            text_ov = {}
        slots = {}
        for k, d in DEFAULT_SLOTS.items():
            item = dict(d)
            o = ov.get(k)
            custom_loaded = False
            if isinstance(o, dict) and o.get('ext') in ('jpg', 'mp4', 'webm'):
                fn = '%s.%s' % (k, o['ext'])
                fp = os.path.join(media_dir, fn)
                if os.path.isfile(fp):
                    item = {
                        'kind': 'video' if o['ext'] in ('mp4', 'webm') else 'image',
                        'url': '/portal-media/%s?v=%s' % (fn, o.get('v') or int(os.path.getmtime(fp))),
                        'label': d['label'],
                        'is_custom': True,
                        'bytes': int(o.get('bytes') or os.path.getsize(fp)),
                        'orig_name': o.get('orig_name') or fn,
                        'updated_at': o.get('updated_at') or '',
                    }
                    custom_loaded = True
            if k in MOMENT_SLOTS:
                if not custom_loaded:
                    if item.get('url') and os.path.isfile(os.path.join(BUILTIN_MOMENT_DIR, os.path.basename(item['url']))):
                        item['kind'] = 'image'
                        item['is_custom'] = False
                    else:
                        item['kind'] = 'placeholder'
                        item['url'] = ''
                        item['is_custom'] = False
                        item['is_empty_slot'] = True
            t_ov = text_ov.get(k) or {}
            if not isinstance(t_ov, dict):
                t_ov = {}
            item['pos_x'] = float(t_ov.get('pos_x', 50.0))
            item['pos_y'] = float(t_ov.get('pos_y', 50.0))
            if k in DEFAULT_HERO_TEXTS:
                def_t = DEFAULT_HERO_TEXTS[k]
                item['title'] = t_ov.get('title') or def_t['title']
                item['desc'] = t_ov.get('desc') if t_ov.get('desc') is not None else def_t['desc']
                item['default_title'] = def_t['title']
                item['default_desc'] = def_t['desc']
                item['text_y'] = float(t_ov.get('text_y', 0.0))
                item['has_custom_text'] = bool('title' in t_ov or 'desc' in t_ov)
            elif k in DEFAULT_MOMENT_TEXTS:
                def_t = DEFAULT_MOMENT_TEXTS[k]
                item['title'] = t_ov.get('title') or def_t['title']
                item['desc'] = t_ov.get('desc') if t_ov.get('desc') is not None else def_t['desc']
                item['default_title'] = def_t['title']
                item['default_desc'] = def_t['desc']
                item['has_custom_text'] = bool('title' in t_ov or 'desc' in t_ov)
            slots[k] = item
        return {
            'success': True,
            'brand': '城治数字空间',
            'slots': slots,
            'can_edit': can_edit,
            'limits': {'video_mb': max_video_mb, 'img_max_px': 1920},
            'text_limits': TEXT_LIMITS,
        }

    @app.get('/api/portal/media')
    def portal_media_list(authorization: str = Header(None), token: str = Query(None), conn=Depends(get_db)):
        user = None
        if authorization or token:
            try:
                user = get_current_user(authorization=authorization, token=token, conn=conn)
            except Exception:
                user = None
        return JSONResponse(_payload(conn, _can_manage(user)), headers={'Cache-Control': 'no-cache'})

    @app.put('/api/portal/slot/{slot}')
    def portal_slot_text_update(slot: str, body: PortalTextIn, conn=Depends(get_db), user=Depends(get_current_user)):
        if not _can_manage(user):
            raise HTTPException(status_code=403, detail='仅管理员或周新越本人账号可修改宣传位设置')
        is_hero = slot in TEXT_SLOTS
        is_card = slot in ('card_1', 'card_2', 'card_3')
        is_moment = slot in MOMENT_SLOTS
        if not (is_hero or is_card or is_moment):
            raise HTTPException(status_code=400, detail='该宣传位不支持自定义文案或图片位置')

        try:
            t_ov = json.loads(_cfg_get(conn, TEXT_CFG_KEY, '{}'))
            if not isinstance(t_ov, dict):
                t_ov = {}
        except Exception:
            t_ov = {}
        cur = dict(t_ov.get(slot) or {})

        if body.title is not None or body.desc is not None:
            if not (is_hero or is_moment):
                raise HTTPException(status_code=400, detail='仅首屏横幅与团学影像集支持修改标题与介绍文案')
            defs = DEFAULT_HERO_TEXTS[slot] if is_hero else DEFAULT_MOMENT_TEXTS[slot]
            t_max = TEXT_LIMITS['title_max'] if is_hero else 30
            d_max = TEXT_LIMITS['desc_max'] if is_hero else 90
            cur_title = (body.title if body.title is not None else cur.get('title') or defs['title']).strip()
            cur_desc = (body.desc if body.desc is not None else cur.get('desc', defs['desc'])).strip()
            if not cur_title or len(cur_title) > t_max:
                raise HTTPException(status_code=400, detail='主标题需填写且不超过 %d 个字' % t_max)
            if len(cur_desc) > d_max:
                raise HTTPException(status_code=400, detail='介绍文案不超过 %d 个字' % d_max)
            cur['title'] = cur_title
            cur['desc'] = cur_desc

        if body.text_y is not None:
            if not is_hero:
                raise HTTPException(status_code=400, detail='仅首屏横幅支持调整文字上下位置')
            if not (-40 <= float(body.text_y) <= 40):
                raise HTTPException(status_code=400, detail='文字位置微调范围需在 -40 到 +40 像素之间')
            cur['text_y'] = round(float(body.text_y), 1)

        for pk, val in (('pos_x', body.pos_x), ('pos_y', body.pos_y)):
            if val is not None:
                fv = float(val)
                if not (0 <= fv <= 100):
                    raise HTTPException(status_code=400, detail='图片水平/垂直位置取值范围需在 0 到 100 之间')
                cur[pk] = round(float(fv), 1)

        slim = {}
        if is_hero or is_moment:
            defs = DEFAULT_HERO_TEXTS[slot] if is_hero else DEFAULT_MOMENT_TEXTS[slot]
            if cur.get('title', defs['title']) != defs['title']:
                slim['title'] = cur.get('title', defs['title'])
            if cur.get('desc', defs['desc']) != defs['desc']:
                slim['desc'] = cur.get('desc', defs['desc'])
        if is_hero and float(cur.get('text_y', 0)) != 0.0:
            slim['text_y'] = float(cur['text_y'])
        if float(cur.get('pos_x', 50.0)) != 50.0:
            slim['pos_x'] = float(cur['pos_x'])
        if float(cur.get('pos_y', 50.0)) != 50.0:
            slim['pos_y'] = float(cur['pos_y'])

        if slim:
            t_ov[slot] = slim
        else:
            t_ov.pop(slot, None)
        _cfg_set(conn, TEXT_CFG_KEY, json.dumps(t_ov, ensure_ascii=False))
        out = _payload(conn, True)
        out['message'] = '文字与显示位置已保存，所有访客刷新即可看到'
        return out

    @app.post('/api/portal/media/{slot}')
    def portal_media_upload(slot: str, file: UploadFile = File(...), conn=Depends(get_db), user=Depends(get_current_user)):
        if not _can_manage(user):
            raise HTTPException(status_code=403, detail='宣传素材由管理员统一维护；如需更换请联系周新越或管理员')
        if slot not in DEFAULT_SLOTS:
            raise HTTPException(status_code=404, detail='未知的宣传位编号')

        orig_name = os.path.basename(file.filename or 'upload')
        ext = os.path.splitext(orig_name)[1].lower()
        if ext == '.jpeg':
            ext_norm = '.jpg'
        else:
            ext_norm = ext

        is_img = ext in IMG_EXTS
        is_vid = ext in VID_EXTS
        if not (is_img or is_vid):
            raise HTTPException(status_code=400, detail='仅支持图片（JPG/PNG/WebP）或视频（MP4 / WebM，H.264 编码 MP4 兼容性最好）')
        if slot in MOMENT_SLOTS and is_vid:
            raise HTTPException(status_code=400, detail='团学影像集为照片墙，仅支持上传图片文件')

        media_dir = os.path.join(upload_dir, MEDIA_DIR_NAME)
        os.makedirs(media_dir, exist_ok=True)
        tmp_path = os.path.join(media_dir, '.uploading_%s_%d%s' % (slot, int(time.time() * 1000), ext_norm))

        try:
            # 1. 流式落临时文件，边写边卡大小上限，绝不把整段视频读进内存
            written = 0
            with open(tmp_path, 'wb') as out:
                while True:
                    chunk = file.file.read(1024 * 1024)
                    if not chunk:
                        break
                    written += len(chunk)
                    limit = max_video_bytes if is_vid else max_img_raw_bytes
                    if written > limit:
                        out.close()
                        try:
                            os.remove(tmp_path)
                        except Exception:
                            pass
                        if is_vid:
                            raise HTTPException(status_code=400, detail='视频超过大小上限（最大 %dMB）。建议先压缩为 720p 的 MP4 再上传，更清晰也更省服务器空间' % max_video_mb)
                        else:
                            raise HTTPException(status_code=400, detail='图片原文件不能超过 20MB')
                    out.write(chunk)
            if written == 0:
                raise HTTPException(status_code=400, detail='上传文件为空，请重新选择')

            # 2. 磁盘剩余空间保护：至少预留 80MB 富余，防止占满系统盘
            free_b = shutil.disk_usage(media_dir).free
            if free_b < written * 2 + 80 * 1024 * 1024:
                raise HTTPException(status_code=507, detail='服务器剩余磁盘空间不足（不足 80MB 安全余量），请先清理服务器存储后再上传')

            # 3. 生成固定槽位目标文件：替换即覆盖，其他扩展名旧文件一并删除
            if is_img:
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
                # 封面横幅按高清画质保存：最长边 2560px + 4:4:4 无色度抽样，避免大屏文字/色块边缘发虚
                if slot in TEXT_SLOTS:
                    max_side, quality, max_bytes = 2560, 90, 4200 * 1024
                elif slot in MOMENT_SLOTS:
                    max_side, quality, max_bytes = 1600, 88, 2200 * 1024
                else:
                    max_side, quality, max_bytes = 1920, 90, 2500 * 1024
                if max(im.size) > max_side:
                    ratio = max_side / float(max(im.size))
                    im = im.resize((int(im.size[0] * ratio), int(im.size[1] * ratio)), Image.Resampling.LANCZOS)
                final_ext = '.jpg'
                final_path = os.path.join(media_dir, slot + final_ext)
                # 先写临时目标文件再原子替换，避免写一半中断损坏正在展示的旧图
                safe_tmp_final = final_path + '.tmp.jpg'
                im.save(safe_tmp_final, format='JPEG', quality=quality, subsampling=0, optimize=True, progressive=True)
                if os.path.getsize(safe_tmp_final) > max_bytes:
                    im.save(safe_tmp_final, format='JPEG', quality=84, subsampling=0, optimize=True, progressive=True)
                _atomic_move(safe_tmp_final, final_path)
                kind = 'image'
            else:
                final_ext = ext_norm
                final_path = os.path.join(media_dir, slot + final_ext)
                _atomic_move(tmp_path, final_path)
                kind = 'video'

            # 清理该槽位的其他扩展名旧文件与临时文件
            for old_ext in ALL_SLOT_EXTS + ('.tmp.jpg',):
                cand = os.path.join(media_dir, slot + old_ext)
                if cand != final_path and os.path.isfile(cand):
                    try:
                        os.remove(cand)
                    except Exception:
                        pass

            ov = _overrides(conn)
            ov[slot] = {
                'kind': kind, 'ext': final_ext.lstrip('.'),
                'bytes': os.path.getsize(final_path), 'v': int(time.time()),
                'orig_name': orig_name[:120],
                'updated_at': datetime.now().strftime('%Y-%m-%d %H:%M'),
            }
            _cfg_set(conn, CFG_KEY, json.dumps(ov, ensure_ascii=False))
            out_data = _payload(conn, True)
            out_data['message'] = '已替换并压缩完成' if is_img else '视频已上传并替换完成'
            return out_data
        finally:
            if os.path.isfile(tmp_path):
                try:
                    os.remove(tmp_path)
                except Exception:
                    pass

    @app.delete('/api/portal/media/{slot}')
    def portal_media_reset(slot: str, conn=Depends(get_db), user=Depends(get_current_user)):
        if not _can_manage(user):
            raise HTTPException(status_code=403, detail='仅管理员可恢复默认宣传素材')
        if slot not in DEFAULT_SLOTS:
            raise HTTPException(status_code=404, detail='未知的宣传位编号')
        media_dir = os.path.join(upload_dir, MEDIA_DIR_NAME)
        for old_ext in ALL_SLOT_EXTS + ('.tmp.jpg',):
            cand = os.path.join(media_dir, slot + old_ext)
            if os.path.isfile(cand):
                try:
                    os.remove(cand)
                except Exception:
                    pass
        ov = _overrides(conn)
        ov.pop(slot, None)
        _cfg_set(conn, CFG_KEY, json.dumps(ov, ensure_ascii=False))
        out_data = _payload(conn, True)
        out_data['message'] = '已恢复默认素材'
        return out_data
