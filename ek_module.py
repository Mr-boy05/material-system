# -*- coding: utf-8 -*-
"""
第二课堂（https://ek.ccibe.edu.cn）网页审核接入模块：
1. 服务器统一持有登录 Cookie 会话，并伪装成电脑 Chrome 浏览器请求对方服务器；
   因此手机浏览器通过本系统代理访问时，不会再收到「请用电脑浏览器」的拦截。
2. 支持统一身份认证（CAS）验证码登录：账号密码只需首次录入一次并保存在服务端 config 表，
   之后会话过期时用户只需手动输入一次 4 位图形验证码。
3. 支持粘贴浏览器已登录的 Cookie（PHPSESSID）秒连恢复会话。
4. 反向代理 /ekp/ 负责清洗 iframe 防嵌套代码、改写站内链接并注入 XHR/fetch 路径拦截器。
"""
import base64
import copy
import contextlib
import hashlib
import hmac
import http.cookiejar
import json
import os
import posixpath
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

from fastapi import Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

PC_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36'
EK_ORIGIN = os.environ.get('EK_UPSTREAM_ORIGIN', 'https://ek.ccibe.edu.cn').rstrip('/')
SSO_ORIGIN = os.environ.get('EK_SSO_ORIGIN', 'https://sso.ccibe.edu.cn').rstrip('/')
MY_ORIGIN = os.environ.get('EK_MY_ORIGIN', 'https://my.ccibe.edu.cn').rstrip('/')
CAS_SERVICE = os.environ.get('EK_CAS_SERVICE', MY_ORIGIN + '/api/login')
EK_CHECK_PATH = '/Activity/Activity/checkList.html'
EK_ROLE_PATH = '/Admin/Index/selRole.html'
EK_HOST = urllib.parse.urlparse(EK_ORIGIN).hostname or 'ek.ccibe.edu.cn'
PROXY_PREFIX = '/ekp'
_PROXY_COOKIE = 'ek_pauth'

# CAS 前端 checkForm() 中公开的 AES-CBC 参数（密码传输加密用，非本站密钥）
_CAS_AES_KEY = b'45ryu230a@n2x302'
_CAS_AES_IV = b'0312032293271340'

_SSL_CTX = ssl._create_unverified_context()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _build_opener(jar):
    return urllib.request.build_opener(
        _NoRedirect(),
        urllib.request.HTTPCookieProcessor(jar),
        urllib.request.HTTPSHandler(context=_SSL_CTX),
    )


def _http(opener, method, url, data=None, headers=None, timeout=25):
    hdrs = {
        'User-Agent': PC_UA,
        'Accept-Language': 'zh-CN,zh;q=0.9',
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,*/*;q=0.8',
        'Accept-Encoding': 'identity',
    }
    body = None
    if isinstance(data, dict):
        body = urllib.parse.urlencode(data).encode('utf-8')
        hdrs['Content-Type'] = 'application/x-www-form-urlencoded'
        hdrs['Origin'] = url.split('/', 3)[0] + '//' + url.split('/', 3)[2]
    elif data is not None:
        body = data if isinstance(data, bytes) else str(data).encode('utf-8')
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method.upper())
    try:
        with opener.open(req, timeout=timeout) as resp:
            return resp.status, resp.headers, resp.read()
    except urllib.error.HTTPError as e:
        try:
            raw = e.read()
        except Exception:
            raw = b''
        return e.code, e.headers, raw


def _http_follow(opener, url, method='GET', data=None, max_hops=8, timeout=25, headers=None):
    cur_url, cur_m, cur_d = url, method, data
    status, hdrs, raw = 0, {}, b''
    for _ in range(max_hops + 1):
        status, hdrs, raw = _http(opener, cur_m, cur_url, cur_d, headers=headers, timeout=timeout)
        if status in (301, 302, 303, 307, 308) and hdrs.get('Location'):
            loc = urllib.parse.urljoin(cur_url, hdrs.get('Location'))
            if status in (301, 302, 303):
                cur_m, cur_d = 'GET', None
            cur_url = loc
            continue
        return status, hdrs, raw, cur_url
    return status, hdrs, raw, cur_url


def _aes_encrypt_b64(plain_text):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives import padding
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plain_text.encode('utf-8')) + padder.finalize()
    enc = Cipher(algorithms.AES(_CAS_AES_KEY), modes.CBC(_CAS_AES_IV)).encryptor()
    ct = enc.update(padded) + enc.finalize()
    return base64.b64encode(ct).decode('ascii')


def _extract_hidden(html_text, name):
    for m in re.finditer(r'<input\b[^>]*>', html_text, re.I):
        tag = m.group(0)
        nm = re.search(r'name\s*=\s*["\']' + re.escape(name) + r'["\']', tag, re.I)
        if nm:
            vm = re.search(r'value\s*=\s*["\']([^"\']*)["\']', tag, re.I)
            return vm.group(1) if vm else ''
    return ''


def _extract_cas_error(html_text):
    m = re.search(r'<(?:div|span|p)[^>]*id=["\']msg["\'][^>]*>([\s\S]*?)</(?:div|span|p)>', html_text, re.I)
    msg = ''
    if m:
        msg = re.sub(r'<[^>]+>', ' ', m.group(1))
        msg = re.sub(r'\s+', ' ', msg).strip()
    low = html_text.lower()
    if '验证码' in msg:
        if '密码' in msg and '不正确' not in msg:
            pass
        return msg or '验证码不正确或已过期，请点击验证码图片刷新后重试'
    if msg:
        return msg
    if 'captcha' in low and ('error' in low or 'incorrect' in low):
        return '验证码不正确或已过期，请刷新验证码后重试'
    return '登录未通过（可能是验证码错误、密码错误或触发安全限制），请核对后重试'


def _jar_cookie_map(jar, domain_suffix):
    out = []
    for c in jar:
        if (c.domain or '').find(domain_suffix) >= 0:
            out.append(c)
    return out


def _replace_domain_cookies(dst_jar, src_jar, domain_suffix):
    old = _jar_cookie_map(dst_jar, domain_suffix)
    for c in old:
        try:
            dst_jar.clear(c.domain, c.path, c.name)
        except Exception:
            pass
    for c in src_jar:
        if (c.domain or '').find(domain_suffix) >= 0:
            dst_jar.set_cookie(copy.copy(c))


class _EkState:
    def __init__(self, db_file, secret, owner_key='zhouxinyue'):
        self.lock = threading.RLock()
        self.secret = secret
        self.owner_key = owner_key or 'zhouxinyue'
        base_dir = os.path.dirname(os.path.abspath(db_file)) if db_file else os.path.join(os.getcwd(), 'data')
        os.makedirs(base_dir, exist_ok=True)
        self.jar_path = os.path.join(base_dir, 'ek_session_cookies.lwp')
        self.base_jar_path = self.jar_path
        self.jar = http.cookiejar.LWPCookieJar(self.jar_path)
        if os.path.isfile(self.jar_path):
            try:
                self.jar.load(self.jar_path, ignore_discard=True, ignore_expires=True)
            except Exception:
                pass
        self.opener = _build_opener(self.jar)
        self.pending = None  # {'jar': ..., 'opener': ..., 'execution': ..., 'ts': ..., 'service': ...}
        self.last_status = {'logged_in': False, 'checked_at': '', 'msg': '尚未检查'}
        self.ctxs = {
            self.owner_key: {'jar': self.jar, 'opener': self.opener, 'pending': self.pending,
                             'last_status': self.last_status, 'jar_path': self.jar_path}
        }
        self._active_key = self.owner_key

    def _new_user_ctx(self, key):
        if key == self.owner_key:
            p = self.base_jar_path
        else:
            h = hashlib.sha256(key.encode('utf-8')).hexdigest()[:14]
            p = os.path.join(os.path.dirname(self.base_jar_path), 'ek_session_cookies_u_%s.lwp' % h)
        jar = http.cookiejar.LWPCookieJar(p)
        if os.path.isfile(p):
            try:
                jar.load(p, ignore_discard=True, ignore_expires=True)
            except Exception:
                pass
        return {'jar': jar, 'opener': _build_opener(jar), 'pending': None,
                'last_status': {'logged_in': False, 'checked_at': '', 'msg': '尚未检查'}, 'jar_path': p}

    @contextlib.contextmanager
    def use_user(self, key):
        """把底层 self.jar/self.opener/self.pending 切到指定系统账号独立的会话上下文中，退出自动保存。"""
        target = str(key or self.owner_key)
        with self.lock:
            cur = self._active_key
            if cur != target:
                self.ctxs[cur] = {'jar': self.jar, 'opener': self.opener, 'pending': self.pending,
                                  'last_status': self.last_status, 'jar_path': self.jar_path}
                if target not in self.ctxs:
                    self.ctxs[target] = self._new_user_ctx(target)
                c = self.ctxs[target]
                self.jar, self.opener, self.pending = c['jar'], c['opener'], c['pending']
                self.last_status, self.jar_path = c['last_status'], c['jar_path']
                self._active_key = target
            try:
                yield self
            finally:
                self.ctxs[target] = {'jar': self.jar, 'opener': self.opener, 'pending': self.pending,
                                     'last_status': self.last_status, 'jar_path': self.jar_path}

    def _save_jar(self):
        try:
            self.jar.save(self.jar_path, ignore_discard=True, ignore_expires=True)
            try:
                os.chmod(self.jar_path, 0o600)
            except Exception:
                pass
        except Exception:
            pass

    def _is_ek_logged_in_html(self, status, text):
        if status != 200:
            return False
        if "window.location.href='/Admin/Index/login.html'" in text or '/Admin/Index/login.html' in text[:300]:
            return False
        if len(text.strip()) < 500:
            return False
        # 后台首页（含左侧「活动管理/系统管理」菜单的框架页）或审核列表正文均视为已登录
        if '第二课堂' in text and ('活动管理' in text or '系统管理' in text or '当前位置' in text):
            return True
        if '/cas/login' in text[:600]:
            return False
        return True

    def probe_session_ok(self, opener=None):
        """优先用后台首页判断会话（部分环境直接访问 checkList 会被踢去角色页）。"""
        op = opener or self.opener
        try:
            st1, _, raw1 = _http(op, 'GET', EK_ORIGIN + '/', timeout=15)
            if self._is_ek_logged_in_html(st1, raw1.decode('utf-8', 'ignore')):
                return True
        except Exception:
            pass
        try:
            st2, _, raw2 = _http(op, 'GET', EK_ORIGIN + EK_CHECK_PATH, timeout=15)
            return self._is_ek_logged_in_html(st2, raw2.decode('utf-8', 'ignore'))
        except Exception:
            return False

    def check_status(self):
        with self.lock:
            try:
                ok = self.probe_session_ok()
                msg = '已连接第二课堂后台（服务器保持登录状态）' if ok else '未登录或会话已过期，请验证登录或导入 Cookie'
                self.last_status = {'logged_in': ok, 'checked_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'), 'msg': msg}
                self._save_jar()
                return self.last_status
            except Exception as e:
                self.last_status = {'logged_in': False, 'checked_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                                    'msg': '连接第二课堂超时或失败：' + str(e)[:80]}
                return self.last_status

    def _auto_pick_role(self):
        """已登录后若停留在选角色页，自动选中「二级学院管理员」提交；返回提示。"""
        try:
            # 已经能打开后台首页（角色已选好），跳过角色页避免无谓 Cookie 轮换/覆盖
            if self.probe_session_ok():
                return '已进入第二课堂后台（角色已生效）'
            st, hdrs, raw, final_url = _http_follow(self.opener, EK_ORIGIN + EK_ROLE_PATH, timeout=15)
            txt = raw.decode('utf-8', 'ignore')
            opts = re.findall(r'<option[^>]*value=["\']([^"\'>]*)["\'][^>]*>([\s\S]*?)</option>', txt, re.I)
            opts = [(v, re.sub(r'<[^>]+>', '', t).strip()) for v, t in opts if v.strip()]
            target = None
            for v, label in opts:
                if '二级学院管理员' in label:
                    target = v
                    break
            if not opts:
                # 页面上选项若为空，说明角色已在会话中或列表由登录态接口渲染；再验证一次审核列表
                if self.probe_session_ok():
                    return '已进入审核后台'
                return '已进入后台，如提示选角色请点页面上方「确认角色页」手动选一次'
            if target is None:
                target = opts[0][0]
            st3, _, _, _ = _http_follow(self.opener, EK_ORIGIN + EK_ROLE_PATH, method='POST',
                                        data={'LoginRole': target},
                                        headers={'Referer': EK_ORIGIN + EK_ROLE_PATH}, timeout=20)
            self._save_jar()
            if self.probe_session_ok():
                return '已登录并自动确认「二级学院管理员」角色'
            return '角色已提交，若列表提示权限可点上方「确认角色页」手动点一次确定'
        except Exception as e:
            return '登录成功，自动确认角色未完成（' + str(e)[:60] + '），可在页面点「确认角色页」'

    def make_captcha(self):
        with self.lock:
            login_url = SSO_ORIGIN + '/cas/login?service=' + urllib.parse.quote(CAS_SERVICE, safe='')
            jar = http.cookiejar.LWPCookieJar()
            opener = _build_opener(jar)
            st, hdrs, raw = _http(opener, 'GET', login_url, timeout=20)
            html_text = raw.decode('utf-8', 'ignore')
            execution = _extract_hidden(html_text, 'execution')
            if not execution:
                raise HTTPException(status_code=502, detail='获取统一认证登录页失败，请稍后重试（状态码 %s）' % st)
            st_c, hdrs_c, img = _http(opener, 'GET', SSO_ORIGIN + '/cas/captcha.jpg?ts=' + str(time.time()),
                                      headers={'Referer': login_url}, timeout=20)
            if st_c != 200 or not img:
                raise HTTPException(status_code=502, detail='获取图形验证码失败，请稍后重试')
            self.pending = {'jar': jar, 'opener': opener, 'execution': execution, 'ts': time.time(), 'service': CAS_SERVICE}
            return Response(content=img, media_type='image/jpeg', headers={'Cache-Control': 'no-store, max-age=0'})

    def _jump_ek_via_portal(self, opener, jar):
        """完全复刻大厅点「第二课堂」卡片：拉取 pc/list 找第二课堂 -> 取 applyUrl / getThreeTicketUrl -> 跟随跳转拿 ek Cookie"""
        notes = []
        try:
            st, hdrs, raw = _http(opener, 'GET', MY_ORIGIN + '/api/manager/sys/sysapplyinfo/pc/list', timeout=20)
            data = json.loads(raw.decode('utf-8', 'ignore'))
            if str(data.get('code')) not in ('0', '200') and data.get('code') is not None:
                notes.append('大厅应用列表 code=' + str(data.get('code')))
            items = []
            def walk(node):
                if isinstance(node, dict):
                    if (node.get('applyName') or node.get('name')) and (node.get('applyUrl') or node.get('id')):
                        items.append(node)
                    for v in node.values():
                        walk(v)
                elif isinstance(node, list):
                    for v in node:
                        walk(v)
            walk(data.get('data'))
            target = None
            for it in items:
                nm = str(it.get('applyName') or it.get('name') or '')
                if '第二课堂' in nm:
                    target = it
                    break
            if not target:
                notes.append('大厅应用列表中未找到「第二课堂」(' + str(len(items)) + '项)')
                return False, '；'.join(notes)
            jump_url = str(target.get('applyUrl') or '').strip()
            tid = str(target.get('id') or '')
            if str(target.get('urlType')) == '2':
                try:
                    _, _, raw2 = _http(opener, 'GET', MY_ORIGIN + '/api/manager/sys/sysapplyinfo/pc/getThreeTicketUrl?id=' + urllib.parse.quote(tid), timeout=20)
                    j2 = json.loads(raw2.decode('utf-8', 'ignore'))
                    if j2.get('data'):
                        jump_url = str(j2['data']).strip()
                except Exception as e:
                    notes.append('三方票据接口异常:' + str(e)[:40])
            if jump_url.startswith('/'):
                jump_url = MY_ORIGIN + jump_url
            if not jump_url:
                return False, '第二课堂应用没有可用跳转地址'
            if tid:
                try:
                    _http(opener, 'GET', MY_ORIGIN + '/api/manager/sys/sysapplyinfo/updateUseNum?id=' + urllib.parse.quote(tid), timeout=8)
                except Exception:
                    pass
            st3, hdrs3, raw3, final_url = _http_follow(opener, jump_url, max_hops=10, timeout=25)
            _replace_domain_cookies(self.jar, jar, EK_HOST)
            self._save_jar()
            if self.probe_session_ok():
                return True, '已通过大厅「第二课堂」入口跳转成功'
            if EK_ROLE_PATH in final_url or b'LoginRole' in raw3:
                note = self._auto_pick_role()
                if self.probe_session_ok():
                    return True, '已通过大厅入口跳转并确认角色'
                notes.append('角色确认:' + note[:40])
            notes.append('大厅跳转后未建立会话(末跳 ' + final_url[:60] + ')')
        except Exception as e:
            notes.append('大厅跳转异常:' + str(e)[:80])
        return False, '；'.join(notes)

    def cas_login(self, username, password, captcha):
        with self.lock:
            if not self.pending or time.time() - self.pending.get('ts', 0) > 300:
                raise HTTPException(status_code=400, detail='验证码已过期，请点验证码图片换一张新的再输入')
            p = self.pending
            login_url = SSO_ORIGIN + '/cas/login?service=' + urllib.parse.quote(p['service'], safe='')
            enc_pwd = urllib.parse.quote(_aes_encrypt_b64(password), safe='')
            form = {
                'username': username.strip(),
                'password': enc_pwd,
                'captcha': captcha.strip(),
                'execution': p['execution'],
                '_eventId': 'submit',
                'geolocation': '',
                'type': '1',
            }
            st, hdrs, raw = _http(p['opener'], 'POST', login_url, data=form,
                                  headers={'Referer': login_url, 'Origin': SSO_ORIGIN}, timeout=25)
            loc = hdrs.get('Location') or ''
            if st not in (301, 302, 303) or not loc:
                err = _extract_cas_error(raw.decode('utf-8', 'ignore'))
                self.pending = None
                return {'success': False, 'message': err}

            # 1) 完成统一认证回跳大厅，拿到 my 域会话
            try:
                _http_follow(p['opener'], urllib.parse.urljoin(login_url, loc), max_hops=10, timeout=25)
            except Exception as e:
                notes_tmp = str(e)
            # CASTGC 同步到主 jar 备用
            for c in p['jar']:
                if (c.domain or '').find('sso.') >= 0 or (c.domain or '').endswith('ccibe.edu.cn'):
                    try:
                        self.jar.set_cookie(copy.copy(c))
                    except Exception:
                        pass

            # 2) 优先照真实手动路径：走大厅应用列表里的「第二课堂」跳转地址
            ok, note_portal = self._jump_ek_via_portal(p['opener'], p['jar'])
            if not ok:
                # 3) 备用：再尝试 CAS service 直接给 ek 换 ticket
                self.pending = None
                for svc in [EK_ORIGIN + '/', EK_ORIGIN + '/Admin/Index/index.html']:
                    cas_svc_url = SSO_ORIGIN + '/cas/login?service=' + urllib.parse.quote(svc, safe='')
                    try:
                        tmp_jar = p['jar']
                        _http_follow(tmp_jar and self.opener or self.opener, cas_svc_url, max_hops=6, timeout=18)
                        self._save_jar()
                        if self.probe_session_ok():
                            ok = True
                            break
                    except Exception:
                        continue
                if not ok:
                    return {'success': False, 'message': '账号密码验证通过，但未成功进入第二课堂（' + note_portal + '）。可展开下方「备用 Cookie 导入」粘贴电脑已登录的 Cookie 秒连。'}

            self.pending = None
            note = self._auto_pick_role()
            st_fin = self.check_status()
            if not st_fin['logged_in']:
                return {'success': False, 'message': '登录信息已获取，但后台会话确认未通过：' + note}
            return {'success': True, 'message': '已进入第二课堂审核后台', 'status': st_fin}

    def import_cookie(self, raw_cookie):
        s = (raw_cookie or '').strip()
        m = re.search(r'PHPSESSID\s*=\s*([A-Za-z0-9\-_,]+)', s)
        sess_id = m.group(1) if m else (s if re.match(r'^[A-Za-z0-9\-_,]{10,80}$', s) else '')
        if not sess_id:
            raise HTTPException(status_code=400, detail='没找到 PHPSESSID，请粘贴完整的 Cookie 字符串（含 PHPSESSID=...）或只粘贴值')
        with self.lock:
            jar = http.cookiejar.CookieJar()
            ck = http.cookiejar.Cookie(
                version=0, name='PHPSESSID', value=sess_id, port=None, port_specified=False,
                domain=EK_HOST, domain_specified=False, domain_initial_dot=False,
                path='/', path_specified=True, secure=False, expires=None, discard=True,
                comment=None, comment_url=None, rest={}, rfc2109=False)
            jar.set_cookie(ck)
            opener = _build_opener(jar)
            st, hdrs, raw = _http(opener, 'GET', EK_ORIGIN + EK_CHECK_PATH, timeout=15)
            if not self._is_ek_logged_in_html(st, raw.decode('utf-8', 'ignore')):
                # 也可能停在选角色页
                st2, _, raw2, fu = _http_follow(opener, EK_ORIGIN + EK_ROLE_PATH, timeout=15)
                if st2 == 200 and 'LoginRole' in raw2.decode('utf-8', 'ignore'):
                    # 把会话导入主 jar 后自动选角色
                    _replace_domain_cookies(self.jar, jar, EK_HOST)
                    self.opener = _build_opener(self.jar)
                    note = self._auto_pick_role()
                    ok = self.check_status()['logged_in']
                    if ok:
                        return {'success': True, 'message': 'Cookie 导入成功：' + note, 'status': self.last_status}
                raise HTTPException(status_code=400, detail='这份 Cookie 已失效或登录态已过期。请在电脑浏览器重新进入第二课堂后再复制一次 Cookie')
            _replace_domain_cookies(self.jar, jar, EK_HOST)
            self.opener = _build_opener(self.jar)
            self._save_jar()
            note = self._auto_pick_role()
            ok = self.check_status()['logged_in']
            if ok:
                return {'success': True, 'message': 'Cookie 导入成功：' + note, 'status': self.last_status}
            raise HTTPException(status_code=400, detail='导入后验证未通过：' + note)


_PROXY_SCRIPT = (
    '<script>(function(){'
    'function rw(u){if(typeof u!=="string")return u;if(u.indexOf("/")===0&&u.indexOf("//")!==0&&u.indexOf("/ekp/")!==0&&u!=="/ekp")return "/ekp"+u;return u;}'
    'var _o=XMLHttpRequest.prototype.open;XMLHttpRequest.prototype.open=function(m,u){var a=Array.prototype.slice.call(arguments);a[1]=rw(u);return _o.apply(this,a);};'
    'if(window.fetch){var _f=window.fetch;window.fetch=function(u,o){if(typeof u==="string")u=rw(u);return _f.call(this,u,o);};}'
    'var _w=window.open;window.open=function(u){var a=Array.prototype.slice.call(arguments);a[0]=rw(u);return _w.apply(window,a);};'
    '})();</script>'
)


def _rewrite_html(html_text):
    if '<' not in html_text:
        return html_text.replace(EK_ORIGIN, '')
    t = html_text.replace(EK_ORIGIN, '').replace('https://ek.ccibe.edu.cn', '').replace('http://ek.ccibe.edu.cn', '')
    t = re.sub(r'<base\b[^>]*>', '', t, flags=re.I)
    for attr in ('href', 'src', 'action'):
        t = re.sub(r'(' + attr + r'\s*=\s*["\'])/(?![/])', r'\1/ekp/', t, flags=re.I)
    t = re.sub(r'url\(\s*([\'"]?)/(?![/])', r'url(\1/ekp/', t, flags=re.I)
    t = re.sub(r'(["\'])/(Admin|Activity|Public|Index|Home|Uploads|uploads|static|index\.php)(?=[/"\'?])', r'\1/ekp/\2', t)
    t = re.sub(r'if\s*\(\s*window\s*!=\s*top\s*\)', 'if (false)', t)
    t = t.replace('top.location.href = location.href', 'void(0)').replace('top.location.replace(location.href)', 'void(0)')
    low_raw = html_text[:2000].lower()
    if '<head' in low_raw or '<html' in low_raw or '<body' in low_raw:
        m = re.search(r'<head[^>]*>', t, re.I)
        if m:
            t = t[:m.end()] + _PROXY_SCRIPT + t[m.end():]
        else:
            t = _PROXY_SCRIPT + t
    return t


def _rewrite_css(css_text):
    t = css_text.replace('https://ek.ccibe.edu.cn', '').replace('http://ek.ccibe.edu.cn', '')
    t = re.sub(r'url\(\s*([\'"]?)/(?![/])', r'url(\1/ekp/', t, flags=re.I)
    return t


def _make_proxy_cookie_val(secret, uname):
    uname = str(uname or '')
    u_enc = urllib.parse.quote(uname, safe='')
    exp_s = str(int(time.time()) + 7 * 86400)
    sig = hmac.new(secret.encode(), ('ekp2:' + uname + ':' + exp_s).encode(), hashlib.sha256).hexdigest()[:32]
    return u_enc + '.' + exp_s + '.' + sig


def _parse_proxy_cookie(val, secret):
    if not val:
        return None
    parts = val.split('.')
    if len(parts) != 3:
        return None
    u_enc, exp_s, sig = parts
    if not exp_s.isdigit() or int(exp_s) < int(time.time()):
        return None
    try:
        uname = urllib.parse.unquote(u_enc)
    except Exception:
        return None
    if not uname:
        return None
    good = hmac.new(secret.encode(), ('ekp2:' + uname + ':' + exp_s).encode(), hashlib.sha256).hexdigest()[:32]
    return uname if hmac.compare_digest(sig, good) else None


def _valid_proxy_cookie(val, secret):
    return _parse_proxy_cookie(val, secret) is not None


def _cfg_get(conn, key, default=''):
    r = conn.execute('SELECT value FROM config WHERE key=?', (key,)).fetchone()
    return (r[0] if r and r[0] is not None else default) or default


def _cfg_set(conn, key, value):
    conn.execute('INSERT OR REPLACE INTO config (key, value) VALUES (?,?)', (key, value))


def register_ek_routes(app, get_db, get_current_user, secret_key, database_file, data_owner_username='zhouxinyue'):
    state = _EkState(database_file, secret_key, data_owner_username)
    html_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'ek_mobile.html')
    preview_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static', 'ek_preview.html')

    def _is_admin_or_owner(u):
        return (u or {}).get('role') == 'admin' or (u or {}).get('username') == data_owner_username

    def _ukey_of(u):
        return str((u or {}).get('username') or data_owner_username)

    def _cred_keys(sys_username):
        if sys_username == data_owner_username:
            return 'ek_sso_username', 'ek_sso_password'
        suffix = hashlib.sha256(str(sys_username).encode('utf-8')).hexdigest()[:16]
        return 'ek_sso_username__' + suffix, 'ek_sso_password__' + suffix

    def _auth_any(request: Request, authorization: str = Header(None), token: str = Query(None), conn=Depends(get_db)):
        # 只要前端带了当前系统登录令牌（Bearer/query token），必须优先认当前登录人，绝不能沿用旧代理 Cookie 的账号
        has_bearer = bool((authorization and authorization.strip()) or (token and token.strip()))
        if not has_bearer:
            ck_uname = _parse_proxy_cookie(request.cookies.get(_PROXY_COOKIE, ''), secret_key)
            if ck_uname:
                return {'username': ck_uname, 'role': 'admin', 'id': 'ek_proxy'}
        u = get_current_user(authorization=authorization, token=token, conn=conn)
        if not _is_admin_or_owner(u):
            raise HTTPException(status_code=403, detail='二课审核仅限管理员使用')
        return u

    def _auth_bearer_only(authorization: str = Header(None), token: str = Query(None), conn=Depends(get_db)):
        u = get_current_user(authorization=authorization, token=token, conn=conn)
        if not _is_admin_or_owner(u):
            raise HTTPException(status_code=403, detail='二课审核仅限管理员使用')
        return u

    def _proxy_auth_response(resp, request, uname):
        https = (request.url.scheme == 'https') or (request.headers.get('x-forwarded-proto', '').lower() == 'https')
        resp.set_cookie(_PROXY_COOKIE, _make_proxy_cookie_val(secret_key, uname), max_age=7 * 86400,
                        httponly=True, samesite='lax', path='/', secure=https)
        return resp

    @app.post('/api/ek/proxy-auth')
    def ek_proxy_auth(request: Request, user=Depends(_auth_bearer_only)):
        resp = JSONResponse({'success': True, 'entry': PROXY_PREFIX + EK_CHECK_PATH})
        return _proxy_auth_response(resp, request, _ukey_of(user))

    @app.get('/api/ek/status')
    def ek_status(refresh: bool = True, user=Depends(_auth_any), conn=Depends(get_db)):
        ukey = _ukey_of(user)
        uk_key, pk_key = _cred_keys(ukey)
        with state.use_user(ukey):
            st = state.check_status() if refresh else dict(state.last_status)
        saved_u = _cfg_get(conn, uk_key, '20240582028' if ukey == data_owner_username else '')
        has_pwd = bool(_cfg_get(conn, pk_key, ''))
        return {
            **st,
            'is_owner': ukey == data_owner_username,
            'session_user': ukey,
            'source_url': EK_ORIGIN + EK_CHECK_PATH,
            'home_url': EK_ORIGIN + '/',
            'role_url': EK_ORIGIN + EK_ROLE_PATH,
            'proxy_entry': PROXY_PREFIX + EK_CHECK_PATH,
            'saved_username': saved_u,
            'has_saved_password': has_pwd,
        }

    @app.get('/api/ek/saved-credentials')
    def ek_saved_credentials(user=Depends(_auth_bearer_only), conn=Depends(get_db)):
        """供管理员本人浏览器自动回填账号与密码（仅限 Bearer 令牌，代理 Cookie 不可读）。"""
        ukey = _ukey_of(user)
        uk_key, pk_key = _cred_keys(ukey)
        return {
            'username': _cfg_get(conn, uk_key, '20240582028' if ukey == data_owner_username else ''),
            'password': _cfg_get(conn, pk_key, ''),
        }

    @app.get('/api/ek/captcha')
    def ek_captcha(user=Depends(_auth_any)):
        with state.use_user(_ukey_of(user)):
            return state.make_captcha()

    @app.post('/api/ek/login')
    def ek_login(payload: dict, user=Depends(_auth_any), conn=Depends(get_db)):
        captcha = str((payload or {}).get('captcha') or '').strip()
        if not captcha:
            raise HTTPException(status_code=400, detail='请输入图形验证码')
        ukey = _ukey_of(user)
        uk_key, pk_key = _cred_keys(ukey)
        username = str((payload or {}).get('username') or '').strip() or _cfg_get(conn, uk_key, '20240582028' if ukey == data_owner_username else '')
        password = str((payload or {}).get('password') or '') or _cfg_get(conn, pk_key, '')
        if not username:
            raise HTTPException(status_code=400, detail='请填写统一身份认证账号（学号/工号）')
        if not password:
            raise HTTPException(status_code=400, detail='请输入统一身份认证密码（每位用户使用各自保存的密码，不共用他人密码）')
        with state.use_user(ukey):
            res = state.cas_login(username, password, captcha)
        if res.get('success'):
            _cfg_set(conn, uk_key, username)
            _cfg_set(conn, pk_key, password)
            conn.commit()
        code = 200 if res.get('success') else 400
        # 用 200 + success:false 返回前端可读原因，避免 fetch 只抛笼统 detail
        return JSONResponse(res, status_code=200 if res.get('success') else 200)

    @app.post('/api/ek/import-cookie')
    def ek_import_cookie(payload: dict, user=Depends(_auth_any)):
        try:
            with state.use_user(_ukey_of(user)):
                return state.import_cookie(str((payload or {}).get('cookie') or ''))
        except HTTPException as e:
            return {'success': False, 'message': str(e.detail)}

    def _mint_mobile_ticket(conn, by_user=''):
        now = int(time.time())
        raw = _cfg_get(conn, 'ek_mobile_tickets', '[]')
        try:
            items = [x for x in json.loads(raw) if x.get('exp', 0) > now + 60]
        except Exception:
            items = []
        tok = hashlib.sha256((secret_key + str(time.time())).encode()).hexdigest()[:28]
        items.append({'t': tok, 'exp': now + 24 * 3600, 'by': by_user or data_owner_username})
        items = items[-4:]
        _cfg_set(conn, 'ek_mobile_tickets', json.dumps(items))
        conn.commit()
        return tok, now + 24 * 3600

    def _check_mobile_ticket(conn, tok):
        if not tok:
            return False
        try:
            items = json.loads(_cfg_get(conn, 'ek_mobile_tickets', '[]'))
        except Exception:
            items = []
        return any(x.get('t') == tok and x.get('exp', 0) > time.time() for x in items)

    def _mobile_ticket_owner(conn, tok):
        try:
            items = json.loads(_cfg_get(conn, 'ek_mobile_tickets', '[]'))
        except Exception:
            items = []
        for x in items:
            if x.get('t') == tok and x.get('exp', 0) > time.time():
                return x.get('by') or data_owner_username
        return data_owner_username

    @app.post('/api/ek/mobile-ticket')
    def ek_mobile_ticket(request: Request, rotate: bool = False, user=Depends(_auth_bearer_only), conn=Depends(get_db)):
        if rotate:
            _cfg_set(conn, 'ek_mobile_tickets', '[]')
            conn.commit()
        tok, exp = _mint_mobile_ticket(conn, user.get("username") or data_owner_username)
        scheme = request.headers.get('x-forwarded-proto', '').split(',')[0].strip() or request.url.scheme
        host = request.headers.get('x-forwarded-host', '').split(',')[0].strip() or request.headers.get('host') or 'firsturl.top'
        if host in ('localhost', '127.0.0.1') or host.startswith('127.0.0.1:'):
            base = 'https://firsturl.top'
        else:
            base = f'{scheme}://{host}'
        mobile_url = f'{base}/ek-mobile?ekmt={tok}'
        qr_data = ''
        try:
            import qrcode
            import io as _io
            img = qrcode.make(mobile_url)
            bio = _io.BytesIO()
            img.save(bio, format='PNG')
            qr_data = 'data:image/png;base64,' + base64.b64encode(bio.getvalue()).decode('ascii')
        except Exception:
            qr_data = ''
        return {
            'success': True, 'mobile_url': mobile_url, 'qr_data_url': qr_data,
            'expire_at': datetime.fromtimestamp(exp).strftime('%Y-%m-%d %H:%M'),
            'source_url': EK_ORIGIN + EK_CHECK_PATH,
        }

    @app.get('/api/ek/mobile-auth-check')
    def ek_mobile_auth_check(request: Request, user=Depends(_auth_any)):
        return {'success': True}

    @app.get('/ek-mobile')
    def ek_mobile_page(ekmt: str = '', request: Request = None, conn=Depends(get_db)):
        if ekmt:
            if not _check_mobile_ticket(conn, ekmt):
                return HTMLResponse('<!doctype html><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><body style="font-family:sans-serif;padding:40px 22px;text-align:center;color:#334155;background:#f8fafc;"><h3>链接已过期或失效</h3><p style="font-size:14px;color:#64748b;">请回到小程序「二课审核」页，重新复制最新的审核链接。</p></body>', status_code=410)
            resp = RedirectResponse(url='/ek-mobile', status_code=302)
            resp.headers['Cache-Control'] = 'no-cache'
            return _proxy_auth_response(resp, request, _mobile_ticket_owner(conn, ekmt))
        return FileResponse(html_path, headers={'Cache-Control': 'no-cache'})

    @app.get('/ek-preview')
    def ek_preview_page():
        return FileResponse(preview_path, headers={'Cache-Control': 'no-cache'})

    @app.get('/ek-review')
    def ek_review_redirect():
        return RedirectResponse(url='/ek-mobile', status_code=302)

    @app.api_route('/ekp', methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS', 'HEAD'])
    @app.api_route('/ekp/{full_path:path}', methods=['GET', 'POST', 'PUT', 'DELETE', 'PATCH', 'OPTIONS', 'HEAD'])
    async def ek_reverse_proxy(full_path: str = '', request: Request = None):
        p_uname = _parse_proxy_cookie(request.cookies.get(_PROXY_COOKIE, ''), secret_key)
        if not p_uname:
            return HTMLResponse('<!doctype html><meta charset="utf-8"><p style="font-family:sans-serif;padding:30px;color:#475569;">访问授权已失效，请回到「二课审核」页面刷新重进。</p><script>try{parent.postMessage({type:"ek-auth-expired"},"*")}catch(e){}</script>', status_code=401)

        norm = posixpath.normpath('/' + (full_path or '')).lstrip('/')
        if norm == '.':
            norm = ''
        query = request.url.query or ''
        upstream_url = EK_ORIGIN + '/' + norm + (('?' + query) if query else '')

        body = await request.body() if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') else None
        fwd_headers = {
            'User-Agent': PC_UA,
            'Accept': request.headers.get('accept', '*/*'),
            'Accept-Language': request.headers.get('accept-language', 'zh-CN,zh;q=0.9'),
            'Accept-Encoding': 'identity',
        }
        for hk in ('content-type', 'x-requested-with', 'origin'):
            hv = request.headers.get(hk)
            if hv:
                fwd_headers[hk] = EK_ORIGIN if hk == 'origin' else hv
        ref = request.headers.get('referer')
        if ref and PROXY_PREFIX in ref:
            pos = ref.find(PROXY_PREFIX)
            tail = ref[pos + len(PROXY_PREFIX):] or '/'
            fwd_headers['Referer'] = EK_ORIGIN + tail

        with state.use_user(p_uname):
            st, hdrs, raw = _http(state.opener, request.method, upstream_url, data=body, headers=fwd_headers, timeout=45)
            ctype = (hdrs.get('Content-Type') or '').lower()
            if 'text/html' in ctype or 'javascript' in ctype or st in (301, 302, 303, 307, 308):
                state._save_jar()

        out_headers = {}
        for k, v in hdrs.items():
            lk = k.lower()
            if lk in ('content-type', 'cache-control', 'last-modified'):
                out_headers[k] = v
        out_headers.pop('Content-Length', None)
        # 去掉 X-Frame-Options / CSP，让页面能在我们的审核框中显示

        loc = hdrs.get('Location')
        if loc:
            if loc.startswith(EK_ORIGIN):
                loc = loc[len(EK_ORIGIN):]
            if loc.startswith('/'):
                loc = PROXY_PREFIX + loc
            out_headers['Location'] = loc

        if st in (301, 302, 303, 307, 308):
            return Response(content=b'', status_code=st, headers=out_headers)

        # 未登录时被 ek 踢回空白 login.html：直接通知外层弹出验证码面板，避免 iframe 白屏
        if b"window.location.href='/Admin/Index/login.html'" in raw and len(raw) < 400:
            expired_html = ('<!doctype html><meta charset="utf-8">'
                            '<script>try{parent.postMessage({type:"ek-session-expired"},"*")}catch(e){}location.replace("/ek-preview?expired=1");</script>'
                            '<body style="margin:0;background:#f3f6fb;"></body>')
            return HTMLResponse(expired_html, headers={'Cache-Control': 'no-store'})

        media_type = hdrs.get('Content-Type') or 'application/octet-stream'
        if 'text/html' in media_type:
            charset = 'utf-8'
            m = re.search(r'charset=([\w-]+)', media_type, re.I)
            if m:
                charset = m.group(1)
            txt = raw.decode(charset, 'replace')
            txt = _rewrite_html(txt)
            return HTMLResponse(content=txt, status_code=st, headers={k: v for k, v in out_headers.items() if k.lower() not in ('content-type',)})
        if 'text/css' in media_type:
            txt = raw.decode('utf-8', 'replace')
            txt = _rewrite_css(txt)
            return Response(content=txt.encode('utf-8'), status_code=st, media_type=media_type,
                            headers={k: v for k, v in out_headers.items() if k.lower() not in ('content-type', 'content-length')})
        return Response(content=raw, status_code=st, media_type=media_type,
                        headers={k: v for k, v in out_headers.items() if k.lower() not in ('content-type', 'content-length')})
