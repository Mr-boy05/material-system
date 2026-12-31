# -*- coding: utf-8 -*-
"""宣传门户（城治数字空间）媒体槽位管理：
- 10 张首屏轮播横幅 + 3 张风采卡 + 12 张团学影像照片位 + 1 个宣传视频位；替换时同名覆盖清理旧文件，磁盘永不累积垃圾
- 横幅/卡片图片压缩至最长边 1920px JPEG，影像集照片压缩至 1200px 更省空间；视频限制默认 500MB 且支持 Range 播放
- 公开读取无需登录；上传/恢复默认仅限管理员或总管本人账号
"""
import io
import os
import json
import re
import time
import shutil
from datetime import datetime

from fastapi import Depends, Header, Query, HTTPException, UploadFile, File
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from typing import Any, Dict, List, Optional

MEDIA_DIR_NAME = 'portal_media'
CFG_KEY = 'portal_media_overrides'
TEXT_CFG_KEY = 'portal_text_overrides'
SITE_TEXT_CFG_KEY = 'portal_site_text_overrides'
QR_SLOTS = ('qr_mini', 'qr_mp')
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
    'qr_mini': {'kind': 'image', 'url': '/static/portal_assets/qr_mini.jpg', 'label': '志记助手小程序码'},
    'qr_mp': {'kind': 'image', 'url': '/static/portal_assets/qr_mp.jpg', 'label': '微信公众号二维码'},
    'video_main': {'kind': 'placeholder', 'url': '/static/portal_assets/video_poster.jpg', 'label': '平台宣传视频'},
}
SLOT_LABELS = {k: v['label'] for k, v in DEFAULT_SLOTS.items()}


SITE_TEXT_DEFAULTS = {
    "brand_name": "城治数字空间",
    "brand_sub": "CHENGZHI DIGITAL SPACE",
    "header_cta": "进入个人空间",
    "hero_1_eyebrow": "CHENGZHI DIGITAL SPACE",
    "hero_2_eyebrow": "DIGITAL EMPOWERMENT",
    "hero_3_eyebrow": "STUDENT-BUILT INNOVATION",
    "hero_4_eyebrow": "YOUTH SPORTS",
    "hero_5_eyebrow": "RUN FOR PASSION",
    "hero_6_eyebrow": "VOLUNTEER SERVICE",
    "hero_7_eyebrow": "CAMPUS CULTURE",
    "hero_8_eyebrow": "LEARNING & GROWTH",
    "hero_9_eyebrow": "MOUNTAINS & DREAMS",
    "hero_10_eyebrow": "FUTURE TOGETHER",
    "quick_1_icon": "📚",
    "quick_1_title": "技能文档",
    "quick_1_sub": "公共资料库 · 分类查找下载 · 无需登录",
    "quick_2_icon": "🧰",
    "quick_2_title": "小工具",
    "quick_2_sub": "实用工具与常用网站 · 免登录即点即用",
    "quick_3_icon": "📱",
    "quick_3_title": "志记助手",
    "quick_3_sub": "小程序功能与使用指南 · 免登录了解",
    "quick_4_icon": "📱",
    "quick_4_title": "志记助手小程序",
    "quick_4_sub": "微信扫码进入，移动审核随手处理",
    "about_en": "About the Platform",
    "about_title": "平台概览",
    "about_h3": "以数字化思维，重塑校园事务协作方式",
    "about_p1": "「城治数字空间」是我们面向校园日常事务管理自主打造的一站式数字服务门户。它把原本分散在纸质台账、群聊接龙与多个表格里的工作，收拢到统一的账号权限与数据体系中，让信息流转更顺畅、责任分工更清楚。",
    "about_p2": "平台由学生团队独立设计前后端架构、数据库与交互界面，并自主开发微信小程序「志记助手」，在一套云端服务之上实现电脑网页与移动端的实时协同。我们也十分注重轻量化运维：原图云端归档、小图本地预览、历史数据按期精简，让系统越用越轻盈。",
    "about_tag_1": "学生自主开发",
    "about_tag_2": "网页 + 小程序双端",
    "about_tag_3": "多角色权限保护",
    "about_tag_4": "云端协同归档",
    "about_tag_5": "轻量存储设计",
    "stat_1_num": "7",
    "stat_1_unit": "+",
    "stat_1_label": "核心业务功能板块",
    "stat_2_num": "2",
    "stat_2_unit": "端",
    "stat_2_label": "电脑网页与微信小程序同步",
    "stat_3_num": "24",
    "stat_3_unit": "h",
    "stat_3_label": "云服务器全天候稳定在线",
    "stat_4_num": "4",
    "stat_4_unit": "类",
    "stat_4_label": "管理员 / 教师 / 学委 / 普通用户分权",
    "news_en": "Latest Updates",
    "news_title": "动态足迹",
    "news_hint": "持续倾听使用反馈 · 小步快跑迭代",
    "gal_en": "Highlights",
    "gal_title": "平台风采",
    "gal_hint": "点击图片可放大查看，视频可直接播放",
    "card_1_title": "物资全生命周期管理",
    "card_1_desc": "从入库建档、领用审批到归还核销与库存预警，电子台账清晰可查，支持 Excel 批量导入导出。",
    "card_2_title": "考勤与早自习数字化",
    "card_2_desc": "告别纸质点名表，移动端扫码签到与早自习检查记录实时汇总，异常数据一目了然。",
    "card_3_title": "就业材料在线协同",
    "card_3_desc": "规范材料上报流程与审核状态，原图云端归档、本地只留轻量索引，兼顾查阅速度与服务器空间。",
    "vid_en": "Video Presentation",
    "vid_title": "平台视频",
    "vid_hint": "滑入视频区域自动播放 · 支持替换 MP4 / WebM 视频",
    "feat_en": "Core Capabilities",
    "feat_title": "核心功能",
    "feat_1_icon": "📦",
    "feat_1_num": "01",
    "feat_1_title": "物资精细化管理",
    "feat_1_desc": "物资入库、多条件检索、借还流转登记、低库存预警、图片留存与 Excel 导入导出全覆盖。",
    "feat_2_icon": "🕒",
    "feat_2_num": "02",
    "feat_2_title": "考勤与早自习检查",
    "feat_2_desc": "支持个人考勤签到与班级早自习检查台账，自动汇总迟到、请假、缺勤数据，按期滚动清理节省存储。",
    "feat_3_icon": "💼",
    "feat_3_num": "03",
    "feat_3_title": "就业材料上报归档",
    "feat_3_desc": "教师与指定管理账号上报和管理台账，其他账号只读查看；支持在线审核、自动校验与 WPS 云盘归档。",
    "feat_4_icon": "📲",
    "feat_4_num": "04",
    "feat_4_title": "第二课堂移动审核",
    "feat_4_desc": "把电脑审核后台按比例缩小装进手机浏览器，密码自动保存、独立会话隔离，随时随地处理审核任务。",
    "feat_5_icon": "📊",
    "feat_5_num": "05",
    "feat_5_title": "数据大屏与统计分析",
    "feat_5_desc": "将库存、考勤、人员、就业材料进度汇总成可视化图表大屏，辅助负责人快速把握整体运行状态。",
    "feat_6_icon": "🔐",
    "feat_6_num": "06",
    "feat_6_title": "多角色权限与通讯录",
    "feat_6_desc": "管理员、教师、学委、普通成员分级授权；紧凑通讯录展示师生联系方式，学委身份自动标注一目了然。",
    "mom_en": "Moments of Youth",
    "mom_title": "团学影像 · 精彩瞬间",
    "mom_hint": "定格团学工作里的热爱与担当 · 点击任意照片可放大翻阅全部",
    "qr_title": "扫码连接 · 把精彩装进口袋",
    "qr_desc": "使用微信小程序处理移动事务、查看通知与记录；\n关注微信公众号，第一时间获取团学活动与青春故事。",
    "qr_1_name": "志记助手 · 小程序",
    "qr_1_desc": "微信扫一扫或长按识别\n随时随地移动办公",
    "qr_2_name": "微信公众号",
    "qr_2_desc": "微信扫一扫或长按识别\n关注团学最新动态",
    "guide_title": "三步开启你的数字个人空间",
    "step_1_b": "点击进入个人空间",
    "step_1_t": "，前往专属登录页（已登录用户直接进入后台工作台）。",
    "step_2_b": "使用账号密码登录",
    "step_2_t": "；首次使用或忘记密码请联系系统管理员开通或重置。",
    "step_3_b": "电脑手机双端同步",
    "step_3_t": "：电脑使用网页后台深度办公，微信搜索小程序「志记助手」随时处理移动事务。",
    "guide_mp_icon": "🤖",
    "guide_mp_name": "志记助手 · 小程序",
    "guide_mp_desc": "微信搜索「志记助手」即可找到\n与网页版共用账号体系与云端数据",
    "guide_mp_btn": "立即进入个人空间 →",
    "footer_desc1": "面向校园事务场景的自主数字化工具平台。从线下台账出发，用代码连接师生需求，让管理服务更简单、更有温度。",
    "footer_desc2": "本平台由学生团队自主设计、开发与维护，为独立项目展示与服务门户，非学院官方门户网站；页面品牌名称不作为官方机构名称使用。",
    "footer_copy1": "© 2026 城治数字空间 CHENGZHI DIGITAL SPACE · 学生自主开发与运营团队",
    "footer_copy2": ""
}

class SiteTextIn(BaseModel):
    texts: Optional[Dict[str, str]] = None
    news: Optional[List[Dict[str, Any]]] = None


class SiteTextResetIn(BaseModel):
    keys: Optional[List[str]] = None
    reset_news: bool = False


def _validate_site_texts(texts):
    if not isinstance(texts, dict):
        raise ValueError('文本数据格式不正确')
    out = {}
    for k, v in texts.items():
        if k not in SITE_TEXT_DEFAULTS:
            continue
        if not isinstance(v, str):
            raise ValueError('文本字段格式不正确')
        v = v.strip()
        if k.startswith(('stat_', 'feat_')) and k.endswith('_num'):
            if not re.fullmatch(r'\d{1,4}', v):
                raise ValueError('数字项需填写 1～4 位纯数字（如 7、24）')
        limit = 1200 if k in ('about_p1', 'about_p2') else 400
        if len(v) > limit:
            raise ValueError('单段文字不能超过 %d 个字' % limit)
        out[k] = v
    return out


def _validate_news(items):
    if not isinstance(items, list) or not (1 <= len(items) <= 8):
        raise ValueError('动态足迹需保留 1～8 条记录')
    res = []
    for it in items:
        if not isinstance(it, dict):
            raise ValueError('动态条目格式不正确')
        title = str(it.get('title') or '').strip()
        if not title or len(title) > 80:
            raise ValueError('每条动态的标题需填写且不超过 80 个字')
        ps = it.get('ps') or []
        if isinstance(ps, str):
            ps = [x.strip() for x in ps.splitlines() if x.strip()]
        ps = [str(x).strip() for x in ps if str(x).strip()][:8]
        day = str(it.get('day') or '').strip()[:4] or '01'
        ym = str(it.get('ym') or '').strip()[:12] or '2026-12'
        date_text = str(it.get('dateText') or '').strip()[:30]
        if not date_text:
            try:
                date_text = '%s年%s月%d日' % (ym.split('-')[0], ym.split('-')[1], int(day))
            except Exception:
                date_text = ym + '-' + day
        sub = str(it.get('sub') or '').strip()[:150]
        res.append({
            'day': day, 'ym': ym, 'dateText': date_text,
            'tag': (str(it.get('tag') or '').strip()[:20] or '动态'),
            'title': title, 'sub': sub, 'ps': ps or [sub or title],
        })
    return res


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

    max_video_mb = int(os.environ.get('PORTAL_MAX_VIDEO_MB', '500') or '500')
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

    def _site_effective(conn):
        try:
            raw = json.loads(_cfg_get(conn, SITE_TEXT_CFG_KEY, '{}'))
            if not isinstance(raw, dict):
                raw = {}
        except Exception:
            raw = {}
        merged = dict(SITE_TEXT_DEFAULTS)
        saved_t = raw.get('texts') if isinstance(raw.get('texts'), dict) else {}
        for k, v in saved_t.items():
            if k in merged and isinstance(v, str):
                merged[k] = v
        news = raw.get('news') if isinstance(raw.get('news'), list) and raw.get('news') else None
        return merged, news

    @app.get('/api/portal/site-text')
    def portal_site_text_get(conn=Depends(get_db)):
        merged, news = _site_effective(conn)
        return JSONResponse({'success': True, 'texts': merged, 'news': news}, headers={'Cache-Control': 'no-cache'})

    @app.get('/api/public/portal-mini')
    def portal_public_mini(conn=Depends(get_db)):
        data = _payload(conn, False)
        slots = data.get('slots') or {}
        texts, _news = _site_effective(conn)
        heroes = []
        for i in range(1, 11):
            s = slots.get('hero_%d' % i) or {}
            if s.get('kind') == 'image' and s.get('url'):
                heroes.append({
                    'url': s['url'], 'title': s.get('title') or '',
                    'desc': s.get('desc') or '',
                    'pos_x': s.get('pos_x', 50.0), 'pos_y': s.get('pos_y', 50.0)
                })
        moments = []
        for i in range(1, 10):
            s = slots.get('moment_%d' % i) or {}
            if s.get('kind') == 'image' and s.get('url'):
                moments.append({'url': s['url'], 'title': s.get('title') or '', 'desc': s.get('desc') or ''})
        qr_mini = (slots.get('qr_mini') or {}).get('url') or '/static/portal_assets/qr_mini.jpg'
        qr_mp = (slots.get('qr_mp') or {}).get('url') or '/static/portal_assets/qr_mp.jpg'
        return JSONResponse({
            'success': True,
            'brand': texts.get('brand_name') or '城治数字空间',
            'brand_sub': texts.get('brand_sub') or 'CHENGZHI DIGITAL SPACE',
            'cta_text': texts.get('header_cta') or '进入个人空间',
            'heroes': heroes,
            'quick': [
                {'key': 'skills', 'icon': texts.get('quick_1_icon') or '📚', 'title': texts.get('quick_1_title') or '技能文档', 'sub': texts.get('quick_1_sub') or ''},
                {'key': 'tools', 'icon': texts.get('quick_2_icon') or '🧰', 'title': texts.get('quick_2_title') or '小工具', 'sub': texts.get('quick_2_sub') or ''},
                {'key': 'zhiji', 'icon': texts.get('quick_3_icon') or '📱', 'title': texts.get('quick_3_title') or '志记助手', 'sub': texts.get('quick_3_sub') or ''}
            ],
            'about_title': texts.get('about_title') or '平台概览',
            'about_h3': texts.get('about_h3') or '',
            'about_p1': texts.get('about_p1') or '',
            'tags': [texts.get('about_tag_%d' % i) or '' for i in range(1, 6) if texts.get('about_tag_%d' % i)],
            'moments': moments,
            'qr_mini': qr_mini if str(qr_mini).startswith('/') else '/static/portal_assets/qr_mini.jpg',
            'qr_mp': qr_mp if str(qr_mp).startswith('/') else '/static/portal_assets/qr_mp.jpg',
            'qr_mini_label': (slots.get('qr_mini') or {}).get('label') or '志记助手小程序码',
            'qr_mp_label': (slots.get('qr_mp') or {}).get('label') or '微信公众号二维码'
        }, headers={'Cache-Control': 'no-cache'})

    @app.put('/api/portal/site-text')
    def portal_site_text_put(body: SiteTextIn, conn=Depends(get_db), user=Depends(get_current_user)):
        if not _can_manage(user):
            raise HTTPException(status_code=403, detail='仅管理员或周新越本人账号可修改门户板块内容')
        try:
            clean_t = _validate_site_texts(body.texts or {}) if body.texts is not None else None
            clean_news = _validate_news(body.news) if body.news is not None else None
        except ValueError as ve:
            raise HTTPException(status_code=400, detail=str(ve))
        try:
            raw = json.loads(_cfg_get(conn, SITE_TEXT_CFG_KEY, '{}'))
            if not isinstance(raw, dict):
                raw = {}
        except Exception:
            raw = {}
        ov_t = raw.get('texts') if isinstance(raw.get('texts'), dict) else {}
        if clean_t is not None:
            for k, v in clean_t.items():
                if v == SITE_TEXT_DEFAULTS[k]:
                    ov_t.pop(k, None)
                else:
                    ov_t[k] = v
        raw['texts'] = ov_t
        if clean_news is not None:
            raw['news'] = clean_news
        _cfg_set(conn, SITE_TEXT_CFG_KEY, json.dumps(raw, ensure_ascii=False))
        merged, news = _site_effective(conn)
        return {'success': True, 'texts': merged, 'news': news, 'message': '板块内容已保存，访客刷新即可看到'}

    @app.post('/api/portal/site-text/reset')
    def portal_site_text_reset(body: SiteTextResetIn, conn=Depends(get_db), user=Depends(get_current_user)):
        if not _can_manage(user):
            raise HTTPException(status_code=403, detail='仅管理员可恢复默认文字')
        try:
            raw = json.loads(_cfg_get(conn, SITE_TEXT_CFG_KEY, '{}'))
            if not isinstance(raw, dict):
                raw = {}
        except Exception:
            raw = {}
        ov_t = raw.get('texts') if isinstance(raw.get('texts'), dict) else {}
        for k in (body.keys or []):
            ov_t.pop(k, None)
        raw['texts'] = ov_t
        if body.reset_news:
            raw.pop('news', None)
        _cfg_set(conn, SITE_TEXT_CFG_KEY, json.dumps(raw, ensure_ascii=False))
        merged, news = _site_effective(conn)
        return {'success': True, 'texts': merged, 'news': news, 'message': '已恢复本板块默认内容'}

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
        if slot in QR_SLOTS and is_vid:
            raise HTTPException(status_code=400, detail='二维码位置请上传清晰的图片文件，不支持视频')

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
                raise HTTPException(status_code=507, detail='服务器剩余磁盘空间不足：当前剩余 %.2fGB，本次替换视频还需至少 %.2fGB 安全余量，请先清理服务器存储后再上传' % (free_b / 1073741824, (written * 2 + 80 * 1024 * 1024) / 1073741824))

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
                if slot in QR_SLOTS:
                    max_side, quality, max_bytes = 1000, 94, 2 * 1024 * 1024
                elif slot in TEXT_SLOTS:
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
