# -*- coding: utf-8 -*-
"""宣传门户（城治数字空间）媒体槽位管理：
- 7 个固定槽位，替换时同名覆盖并清理旧扩展名文件，磁盘占用有硬上限、永不累积垃圾文件
- 图片统一压缩至最长边 1920px JPEG（约 150~400KB），视频限制默认 40MB 且支持 Range 分段播放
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

MEDIA_DIR_NAME = 'portal_media'
CFG_KEY = 'portal_media_overrides'
TEXT_CFG_KEY = 'portal_text_overrides'
TEXT_SLOTS = ('hero_1', 'hero_2', 'hero_3')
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
}
TEXT_LIMITS = {'title_max': 50, 'desc_max': 200}

DEFAULT_SLOTS = {
    'hero_1': {'kind': 'image', 'url': '/static/portal_assets/hero_1.jpg', 'label': '首屏主横幅 1'},
    'hero_2': {'kind': 'image', 'url': '/static/portal_assets/hero_2.jpg', 'label': '首屏主横幅 2'},
    'hero_3': {'kind': 'image', 'url': '/static/portal_assets/hero_3.jpg', 'label': '首屏主横幅 3'},
    'card_1': {'kind': 'image', 'url': '/static/portal_assets/card_1.jpg', 'label': '风采展示卡片 1'},
    'card_2': {'kind': 'image', 'url': '/static/portal_assets/card_2.jpg', 'label': '风采展示卡片 2'},
    'card_3': {'kind': 'image', 'url': '/static/portal_assets/card_3.jpg', 'label': '风采展示卡片 3'},
    'video_main': {'kind': 'placeholder', 'url': '/static/portal_assets/video_poster.jpg', 'label': '平台宣传视频'},
}
SLOT_LABELS = {k: v['label'] for k, v in DEFAULT_SLOTS.items()}


class PortalTextIn(BaseModel):
    title: str = ''
    desc: str = ''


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
                        'orig_name': o.get('orig_name') or '',
                        'updated_at': o.get('updated_at') or '',
                    }
            if k in DEFAULT_HERO_TEXTS:
                t_ov = text_ov.get(k) or {}
                def_t = DEFAULT_HERO_TEXTS[k]
                item['title'] = t_ov.get('title') or def_t['title']
                item['desc'] = t_ov.get('desc') if t_ov.get('desc') is not None else def_t['desc']
                item['default_title'] = def_t['title']
                item['default_desc'] = def_t['desc']
                item['has_custom_text'] = bool(isinstance(t_ov, dict) and ('title' in t_ov or 'desc' in t_ov))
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
            raise HTTPException(status_code=403, detail='仅管理员或周新越本人账号可修改横幅文字')
        if slot not in TEXT_SLOTS:
            raise HTTPException(status_code=400, detail='仅首屏三张横幅支持修改标题与介绍文案')
        title = (body.title or '').strip()
        desc = (body.desc or '').strip()
        if not title or len(title) > TEXT_LIMITS['title_max']:
            raise HTTPException(status_code=400, detail='主标题需填写且不超过 %d 个字' % TEXT_LIMITS['title_max'])
        if len(desc) > TEXT_LIMITS['desc_max']:
            raise HTTPException(status_code=400, detail='介绍文案不超过 %d 个字' % TEXT_LIMITS['desc_max'])

        try:
            t_ov = json.loads(_cfg_get(conn, TEXT_CFG_KEY, '{}'))
            if not isinstance(t_ov, dict):
                t_ov = {}
        except Exception:
            t_ov = {}
        def_t = DEFAULT_HERO_TEXTS[slot]
        if title == def_t['title'] and desc == def_t['desc']:
            t_ov.pop(slot, None)
        else:
            t_ov[slot] = {'title': title, 'desc': desc}
        _cfg_set(conn, TEXT_CFG_KEY, json.dumps(t_ov, ensure_ascii=False))
        out = _payload(conn, True)
        out['message'] = '横幅标题与介绍已保存，所有访客刷新即可看到'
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
                max_side = 1920
                if max(im.size) > max_side:
                    ratio = max_side / float(max(im.size))
                    im = im.resize((int(im.size[0] * ratio), int(im.size[1] * ratio)), Image.Resampling.LANCZOS)
                final_ext = '.jpg'
                final_path = os.path.join(media_dir, slot + final_ext)
                # 先写临时目标文件再原子替换，避免写一半中断损坏正在展示的旧图
                safe_tmp_final = final_path + '.tmp.jpg'
                im.save(safe_tmp_final, format='JPEG', quality=82, optimize=True, progressive=True)
                if os.path.getsize(safe_tmp_final) > 1600 * 1024:
                    im.save(safe_tmp_final, format='JPEG', quality=68, optimize=True, progressive=True)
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
