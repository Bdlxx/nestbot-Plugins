# -*- coding: utf-8 -*-
"""音乐解析插件：点歌 → markdown 列表卡片（按钮选歌）→ QQ 音乐卡片 / 语音。

指令（默认词，设置页可改）：
  点歌 <歌名> [歌手]           默认平台（settings.default_platform）
  网易云点歌 / QQ音乐点歌 / 酷狗音乐点歌（别名 酷狗点歌） <歌名> [歌手]
  点歌选 <token> <n>          列表卡片上的按钮回调
  刷新列表 <token>            列表卡片底部的「刷新列表」按钮
  <数字>                      同一会话最近一次列表，直接回序号选歌
  开启点歌 / 关闭点歌          仅主人；群内=本群 plugin_toggle，私聊=全局 settings.enabled

接口：apii.xianyuw.cn 的 163/qq/kugou-music-search + qq-musicark（签名 QQ 音乐 Ark 卡片）。
数据：data/music_parser_config.json（DEFAULT_CONFIG 合并，面板设置页由 __config_schema__ 生成）。
"""

import base64
import json
import os
import re
import shutil
import secrets
import subprocess
import threading
import time
import urllib.parse

import requests

from utils.api import send_message
from utils.command_registry import CommandRegistry
from utils.config import get_config
from utils.plugin_toggle import is_enabled as _pt_enabled, set_enabled as _pt_set
from utils.textcmd import command_text
from utils.timeutil import stamp as _tz_stamp


# ========== 插件元数据（SDK 规范）==========
__plugin_name_cn__ = "音乐解析"
__plugin_name_en__ = "music_parser"
__plugin_version__ = "1.0.1"
__plugin_desc__ = "点歌：网易云/QQ音乐/酷狗搜索 → markdown 列表卡片（按钮选歌）→ QQ音乐分享卡片 / 语音"
__plugin_author__ = "NestBot"
__supported_modes__ = ["napcat", "dual", "official"]
__required_capabilities__ = ["voice", "markdown"]      # 列表卡/按钮仅官方，NapCat-only 降级文本+语音



# ========== 可配置项声明（面板据此自动生成设置页）==========
__config_schema__ = {
    # ---------------- 指令 ----------------
    "cmd_search": {
        "type": "text", "label": "点歌（通用）", "group": "指令",
        "path": "commands.search", "default": "点歌",
        "help": "前缀匹配：点歌 <歌名> [歌手]；用 settings.default_platform 选平台",
    },
    "cmd_search_163": {
        "type": "text", "label": "网易云点歌（可多前缀）", "group": "指令",
        "path": "commands.search_163", "default": "网易云点歌|网易云音乐点歌",
        "help": "前缀匹配，多个触发词用 | 分隔：网易云点歌|网易云音乐点歌 <歌名> [歌手]",
    },
    "cmd_search_qq": {
        "type": "text", "label": "QQ音乐点歌（可多前缀）", "group": "指令",
        "path": "commands.search_qq", "default": "QQ音乐点歌|QQ点歌|qq点歌|qq音乐点歌",
        "help": "前缀匹配，多个触发词用 | 分隔：QQ音乐点歌|QQ点歌|qq点歌|qq音乐点歌 <歌名> [歌手]",
    },
    "cmd_search_kugou": {
        "type": "text", "label": "酷狗音乐点歌（可多前缀）", "group": "指令",
        "path": "commands.search_kugou", "default": "酷狗音乐点歌|酷狗点歌",
        "help": "前缀匹配，多个触发词用 | 分隔：酷狗音乐点歌|酷狗点歌 <歌名> [歌手]",
    },
    "cmd_search_kugou_alias": {
        "type": "text", "label": "酷狗点歌（别名）", "group": "指令",
        "path": "commands.kugou_alias", "default": "酷狗点歌",
        "help": "酷狗音乐点歌 的同义指令",
    },
    "cmd_enable": {
        "type": "text", "label": "开启点歌", "group": "指令",
        "path": "commands.enable", "default": "开启点歌",
        "help": "后缀匹配，仅主人：群内=开本群，私聊=开全局",
    },
    "cmd_disable": {
        "type": "text", "label": "关闭点歌", "group": "指令",
        "path": "commands.disable", "default": "关闭点歌",
        "help": "后缀匹配，仅主人：群内=关本群，私聊=关全局",
    },
    "cmd_qq_login": {
        "type": "text", "label": "QQ 音乐扫码登录", "group": "指令", "advanced": True,
        "path": "commands.qq_login", "default": "QQ音乐登录|QQ音乐扫码登录",
        "help": "主人私聊：发 QQ 音乐登录二维码（官方通道也能发）→ 扫码后自动更新 cookie_qq（所有账号）",
    },
    "cmd_refresh_prefix": {
        "type": "text", "label": "刷新列表按钮前缀", "group": "指令", "advanced": True,
        "path": "commands.refresh_prefix", "default": "刷新列表",
        "help": "列表卡片底部「刷新列表」按钮的回调前缀（一般不用改）",
    },
    "cmd_pick_prefix": {
        "type": "text", "label": "选歌按钮前缀", "group": "指令", "advanced": True, "readonly": True,
        "path": "commands.pick_prefix", "default": "点歌选",
        "help": "列表卡片上选歌按钮的回调前缀；改了旧卡片的按钮就失效，建议别动",
    },

    "cmd_voice_prefix": {
        "type": "text", "label": "语音按钮前缀", "group": "指令", "advanced": True,
        "path": "commands.voice_prefix", "default": "点歌语音",
        "help": "每首歌下方「语音N」蓝色文字的回调前缀（一般不用改）",
    },
    "cmd_download_prefix": {
        "type": "text", "label": "下载按钮前缀", "group": "指令", "advanced": True,
        "path": "commands.download_prefix", "default": "点歌下载",
        "help": "每首歌下方「下载N」蓝色文字的回调前缀（一般不用改）",
    },

    # ---------------- 点歌 ----------------
    "setting_one_click_first": {
        "type": "bool", "label": "一键选歌（直接选第1首）", "group": "点歌",
        "path": "settings.one_click_first", "default": False,
        "help": "开=搜索后直接选第 1 首（不发列表）；关=发列表卡片，点按钮或回序号选",
    },
    "setting_default_platform": {
        "type": "select", "label": "默认点歌平台", "group": "点歌",
        "path": "settings.default_platform",
        "options": [{"label": "网易云音乐", "value": "netease"},
                    {"label": "QQ音乐", "value": "qq"},
                    {"label": "酷狗音乐", "value": "kugou"}],
        "default": "netease",
        "help": "只影响「点歌」这个词；带平台的点歌指令按词定平台",
    },
    "setting_max_results": {
        "type": "number", "label": "列表最多显示几条", "group": "点歌",
        "path": "settings.max_results", "default": 10, "min": 1, "max": 20, "step": 1, "unit": "条",
        "help": "接口一次给 10 条；按钮上限是 5 行 × 5 列，这里最多 20（留一行给「刷新列表」）",
    },
    "setting_quality": {
        "type": "select", "label": "音质", "group": "点歌",
        "path": "settings.quality",
        "options": [{"label": "标准音质", "value": "standard"},
                    {"label": "无损音质", "value": "hires"}],
        "default": "standard",
        "help": "详情接口的 br 参数：standard / hires",
    },
    "setting_session_ttl_sec": {
        "type": "number", "label": "列表/按钮有效期", "group": "点歌",
        "path": "settings.session_ttl_sec", "default": 300, "min": 30, "max": 1800, "step": 30, "unit": "秒",
        "help": "过期后点按钮/回序号会提示重新点歌",
    },
    "setting_min_interval_sec": {
        "type": "number", "label": "同一会话最小间隔", "group": "点歌", "advanced": True,
        "path": "settings.min_interval_sec", "default": 1, "min": 0, "max": 60, "step": 1, "unit": "秒",
        "help": "防刷/防限速；0=不限",
    },

    # ---------------- 发送 ----------------
    "setting_enabled": {
        "type": "bool", "label": "插件总开关", "group": "发送",
        "path": "settings.enabled", "default": True,
        "help": "全局总闸；关=所有群不响应（分群开关见「群组管理」）",
    },
    "setting_send_card": {
        "type": "bool", "label": "发送 QQ 音乐卡片", "group": "发送",
        "path": "settings.send_card", "default": True,
        "help": "选中后发 qq-musicark 签的 Ark 卡片（走 NapCat 直发；失败回退文本链接）",
    },
    "setting_voice_seconds": {
        "type": "number", "label": "语音时长（0=整首）", "group": "发送",
        "path": "settings.voice_seconds", "default": 0, "min": 0, "max": 3600, "step": 1, "unit": "秒",
        "help": "0=发送完整音频（默认）；>0=只截前 N 秒。太大自动降码率压缩（48→32→24→16kbps）保证官方 base64 ≤5MB",
    },
    "setting_voice_start_sec": {
        "type": "number", "label": "语音起始秒", "group": "发送", "advanced": True,
        "path": "settings.voice_start_sec", "default": 0, "min": 0, "max": 3600, "step": 1, "unit": "秒",
        "help": "从第几秒开始截（默认从头）",
    },

    # ---------------- 接口 ----------------
    "setting_api_key": {
        "type": "password", "label": "API Token", "group": "接口",
        "path": "settings.api_key", "default": "",
        "help": "apii.xianyuw.cn 用户令牌 sk-…（请求头 Authorization: Bearer）",
    },
    "setting_api_base": {
        "type": "text", "label": "API 地址", "group": "接口", "advanced": True,
        "path": "settings.api_base", "default": "https://apii.xianyuw.cn",
        "help": "换域名/代理用",
    },
    "setting_timeout_sec": {
        "type": "number", "label": "接口超时", "group": "接口", "advanced": True,
        "path": "settings.timeout_sec", "default": 20, "min": 5, "max": 120, "step": 1, "unit": "秒",
        "help": "搜索 / 详情 / 签名 统一超时",
    },
    "setting_cookie_163": {
        "type": "password", "label": "网易云 Cookie（可选）", "group": "接口", "advanced": True,
        "path": "settings.cookie_163", "default": "",
        "help": "有就传给 cookie= 参数，优先用它取直链",
    },
    "setting_cookie_qq": {
        "type": "password", "label": "QQ 音乐 Cookie（可选）", "group": "接口", "advanced": True,
        "path": "settings.cookie_qq", "default": "",
        "help": "有就传给 cookie= 参数，优先用它取直链",
    },
    "setting_cookie_kugou": {
        "type": "password", "label": "酷狗 Cookie（可选）", "group": "接口", "advanced": True,
        "path": "settings.cookie_kugou", "default": "",
        "help": "有就传给 cookie= 参数，优先用它取直链",
    },
    "setting_detail_cache_sec": {
        "type": "number", "label": "直链缓存", "group": "接口", "advanced": True,
        "path": "settings.detail_cache_sec", "default": 600, "min": 0, "max": 7200, "step": 60, "unit": "秒",
        "help": "同（平台,id,音质）的详情/直链缓存，少扣配额；0=不缓存",
    },

    # ---------------- 回复模板 ----------------
    "msg_usage": {
        "type": "textarea", "label": "用法提示", "group": "回复模板", "rows": 6,
        "path": "messages.usage",
        "help": "点歌没带关键词时显示；无占位符",
        "default": "🎵 点歌用法：\n点歌 <歌名> [歌手]\n网易云点歌 <歌名> [歌手]\nQQ音乐点歌 <歌名> [歌手]\n酷狗音乐点歌 <歌名> [歌手]\n例：点歌 晴天 周杰伦",
    },
    "msg_not_found": {
        "type": "text", "label": "没搜到", "group": "回复模板",
        "path": "messages.not_found",
        "help": "占位符：{keyword}",
        "default": "😥 没搜到「{keyword}」相关的歌",
    },
    "msg_no_key": {
        "type": "text", "label": "未配置 Token", "group": "回复模板",
        "path": "messages.no_key",
        "help": "没有填 settings.api_key 时显示；无占位符",
        "default": "⚠️ 还没配置 API Token：请在面板「音乐解析」设置页填 API Token",
    },
    "msg_api_error": {
        "type": "text", "label": "接口出错", "group": "回复模板",
        "path": "messages.api_error",
        "help": "占位符：{err}",
        "default": "❌ 点歌接口出错：{err}",
    },
    "msg_no_url": {
        "type": "textarea", "label": "没有直链", "group": "回复模板", "rows": 3,
        "path": "messages.no_url",
        "help": "占位符：{title} {notice} {link}",
        "default": "⚠️ 没拿到《{title}》的直链：{notice}\n{link}",
    },
    "msg_expired": {
        "type": "text", "label": "列表过期", "group": "回复模板",
        "path": "messages.expired",
        "help": "无占位符",
        "default": "⌛ 这个列表过期了，请重新点歌",
    },
    "msg_voice_fail": {
        "type": "text", "label": "语音失败", "group": "回复模板",
        "path": "messages.voice_fail",
        "help": "语音发送失败时提示",
        "default": "语音发送失败（卡片已发）",
    },
    "msg_download_fail": {
        "type": "text", "label": "下载失败", "group": "回复模板",
        "path": "messages.download_fail",
        "help": "音频文件发送失败时提示",
        "default": "音频文件发送失败，请稍后再试",
    },
    "msg_list_header": {
        "type": "text", "label": "列表副标题", "group": "回复模板",
        "path": "messages.list_header",
        "help": "占位符：{count}",
        "default": "✨ 为你找到以下歌曲（共 {count} 首）",
    },
    "msg_usage_hint": {
        "type": "text", "label": "列表底部提示", "group": "回复模板",
        "path": "messages.usage_hint",
        "help": "占位符：{ttl}",
        "default": "点歌名下方的蓝字选歌（就这首 / 语音 / 下载）· 也可直接回序号 · {ttl} 秒内有效",
    },
    "msg_throttle": {
        "type": "text", "label": "太频繁", "group": "回复模板",
        "path": "messages.throttle",
        "help": "同一会话两次点歌间隔太短时提示",
        "default": "⏳ 慢点，等会儿再点歌",
    },
    "msg_text_hint": {
        "type": "text", "label": "文本列表底部提示", "group": "回复模板",
        "path": "messages.text_hint",
        "help": "只有普通机器人（无官方）时的列表底部提示；占位符：{count} {ttl}",
        "default": "发送「序号1」~「序号{count}」选歌 · 发送「语音1」~「语音{count}」只发语音 · 发送「下载1」~「下载{count}」发音频文件 · {ttl} 秒内有效",
    },
}


DEFAULT_CONFIG = {
    "commands": {
        "search": "点歌",
        "search_163": "网易云点歌|网易云音乐点歌",
        "search_qq": "QQ音乐点歌|QQ点歌|qq点歌|qq音乐点歌",
        "search_kugou": "酷狗音乐点歌|酷狗点歌",
        "kugou_alias": "酷狗点歌",
        "enable": "开启点歌",
        "disable": "关闭点歌",
        "qq_login": "QQ音乐登录|QQ音乐扫码登录",
        "refresh_prefix": "刷新列表",
        "pick_prefix": "点歌选",
        "voice_prefix": "点歌语音",
        "download_prefix": "点歌下载",
    },
    "settings": {
        "enabled": True,
        "one_click_first": False,
        "default_platform": "netease",
        "max_results": 10,
        "quality": "standard",
        "send_card": True,
        "voice_seconds": 0,
        "voice_start_sec": 0,
        "session_ttl_sec": 300,
        "min_interval_sec": 1,
        "api_key": "",
        "api_base": "https://apii.xianyuw.cn",
        "timeout_sec": 20,
        "cookie_163": "",
        "cookie_qq": "",
        "cookie_kugou": "",
        "detail_cache_sec": 600,
    },
    "messages": {
        "usage": "🎵 点歌用法：\n点歌 <歌名> [歌手]\n网易云点歌 <歌名> [歌手]\nQQ音乐点歌 <歌名> [歌手]\n酷狗音乐点歌 <歌名> [歌手]\n例：点歌 晴天 周杰伦",
        "not_found": "😥 没搜到「{keyword}」相关的歌",
        "no_key": "⚠️ 还没配置 API Token：请在面板「音乐解析」设置页填 API Token",
        "api_error": "❌ 点歌接口出错：{err}",
        "no_url": "⚠️ 没拿到《{title}》的直链：{notice}\n{link}",
        "expired": "⌛ 这个列表过期了，请重新点歌",
        "voice_fail": "语音发送失败（卡片已发）",
        "download_fail": "音频文件发送失败，请稍后再试",
        "list_header": "✨ 为你找到以下歌曲（共 {count} 首）",
        "usage_hint": "点歌名下方的蓝字选歌（就这首 / 语音 / 下载）· 也可直接回序号 · {ttl} 秒内有效",
        "throttle": "⏳ 慢点，等会儿再点歌",
        "text_hint": "发送「序号1」~「序号{count}」选歌 · 发送「语音1」~「语音{count}」只发语音 · 发送「下载1」~「下载{count}」发音频文件 · {ttl} 秒内有效",
    },
}


# ========== 路径 / 配置 ==========
PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
try:
    from utils.paths import instance_dir as _pd_instance_dir, data_dir as _pd_data_dir
    BASE_DIR = _pd_instance_dir()
    DATA_DIR = _pd_data_dir()
except Exception:
    BASE_DIR = os.path.dirname(PLUGIN_DIR)
    DATA_DIR = os.path.join(BASE_DIR, "data")
CONFIG_FILE = os.path.join(DATA_DIR, "music_parser_config.json")
TMP_DIR = os.path.join(DATA_DIR, "music_parser_tmp")

_CONFIG = {}


def _deep_merge(base, cur):
    out = dict(base)
    for k, v in (cur or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _load_config():
    global _CONFIG
    try:
        with open(CONFIG_FILE, encoding="utf-8") as f:
            raw = json.load(f) or {}
    except Exception:
        raw = {}
    _CONFIG = _deep_merge(DEFAULT_CONFIG, raw)
    return _CONFIG


def _save_config():
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = CONFIG_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_CONFIG, f, ensure_ascii=False, indent=2)
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
        os.replace(tmp, CONFIG_FILE)
    except Exception as e:
        print(f"[音乐解析] 保存配置失败: {e}")


def _s(key, default=None):
    v = (_CONFIG.get("settings") or {}).get(key, default)
    return default if v is None else v


def _m(key, default=""):
    v = (_CONFIG.get("messages") or {}).get(key)
    if v in (None, ""):
        v = (DEFAULT_CONFIG.get("messages") or {}).get(key, default)
    return str(v or default)


def _f(key, **kw):
    tmpl = _m(key)
    try:
        return tmpl.format(**kw)
    except Exception:
        return tmpl


def _cmdword(key, default=""):
    return str((_CONFIG.get("commands") or {}).get(key) or default or "").strip()


def _cmdwords(key, default=""):
    """触发词可写多个：字符串用 | 或 , 分隔（或传列表）；返回去重后的列表。"""
    v = (_CONFIG.get("commands") or {}).get(key)
    if v in (None, ""):
        v = default
    if isinstance(v, (list, tuple)):
        parts = list(v)
    else:
        parts = re.split(r"[|｜,，]", str(v))
    out = []
    for x in parts:
        t = str(x).strip()
        if t and t not in out:
            out.append(t)
    return out or ([default] if default else [])


# ========== 平台 / 接口 ==========
PLATFORMS = {
    "netease": {"api": "163-music-search", "label": "网易云音乐", "badge": "网易云", "format": "netease"},
    "qq": {"api": "qq-music-search", "label": "QQ音乐", "badge": "QQ", "format": "qq"},
    "kugou": {"api": "kugou-music-search", "label": "酷狗音乐", "badge": "酷狗", "format": "kugou"},
}


class MusicApiError(Exception):
    pass


def _cookie(platform):
    key = "cookie_163" if platform == "netease" else "cookie_" + platform
    return str(_s(key, "") or "").strip()


def _api_get(path, params):
    """调 apii.xianyuw.cn；失败抛 MusicApiError（message 已可直接给用户看）。"""
    base = str(_s("api_base", "https://apii.xianyuw.cn") or "").rstrip("/")
    key = str(_s("api_key", "") or "").strip()
    if not key:
        raise MusicApiError("未配置 API Token")
    p = dict(params or {})
    try:
        timeout = float(_s("timeout_sec", 20) or 20)
    except Exception:
        timeout = 20.0
    try:
        r = requests.get(base + "/api/v1/" + path, params=p,
                         headers={"Authorization": "Bearer " + key,
                                  "User-Agent": "NestBot-MusicParser/1.0"},
                         timeout=timeout)
    except Exception as e:
        raise MusicApiError(f"网络错误 {type(e).__name__}")
    try:
        data = r.json()
    except Exception:
        raise MusicApiError(f"HTTP {r.status_code} 非 JSON 响应")
    code = data.get("code") if isinstance(data, dict) else None
    if r.status_code >= 400 or (code not in (200, "200", 0, "0", None)):
        msg = ""
        if isinstance(data, dict):
            msg = str(data.get("msg") or data.get("message") or "")
        raise MusicApiError(msg or f"HTTP {r.status_code}")
    return data


def _search(platform, keyword):
    p = PLATFORMS.get(platform) or PLATFORMS["netease"]
    params = {"msg": keyword}
    ck = _cookie(platform)
    if ck:
        params["cookie"] = ck
    data = _api_get(p["api"], params).get("data")
    if isinstance(data, dict):
        data = [data]
    return [x for x in (data or []) if isinstance(x, dict)]


_DETAIL_CACHE = {}
_DETAIL_CACHE_LOCK = threading.Lock()


def _detail(platform, song_id):
    p = PLATFORMS.get(platform) or PLATFORMS["netease"]
    br = str(_s("quality", "standard") or "standard")
    ck_key = (platform, str(song_id), br)
    try:
        ttl = float(_s("detail_cache_sec", 600) or 0)
    except Exception:
        ttl = 0
    if ttl > 0:
        with _DETAIL_CACHE_LOCK:
            hit = _DETAIL_CACHE.get(ck_key)
        if hit and time.time() - hit[0] <= ttl:
            return hit[1]
    params = {"id": str(song_id), "br": br}
    ck = _cookie(platform)
    if ck:
        params["cookie"] = ck
    data = _api_get(p["api"], params).get("data")
    if not isinstance(data, dict):
        data = {}
    if ttl > 0 and data:
        with _DETAIL_CACHE_LOCK:
            _DETAIL_CACHE[ck_key] = (time.time(), data)
            if len(_DETAIL_CACHE) > 500:          # P2-12：容量上限，避免长期缓慢增长
                for _k in sorted(_DETAIL_CACHE, key=lambda k: _DETAIL_CACHE[k][0])[:100]:
                    _DETAIL_CACHE.pop(_k, None)
    return data


def _make_ark(platform, detail):
    p = PLATFORMS.get(platform) or PLATFORMS["netease"]
    params = {
        "url": str(detail.get("url") or ""),
        "song": str(detail.get("title") or ""),
        "singer": str(detail.get("author") or ""),
        "cover": str(detail.get("cover") or ""),
        "jump": _norm_link(detail.get("link")),
        "format": p["format"],
    }
    data = _api_get("qq-musicark", params).get("data")
    return data if isinstance(data, dict) else None


# ========== 会话（token → 搜索列表） ==========
_SESSIONS = {}
_LAST = {}          # (聊天键, uid) -> token：纯数字选歌用
_LAST_API_AT = {}   # 会话键 -> 上次点歌时间（限速）
_LOCK = threading.RLock()


def _session_scope(event):
    if event.get("message_type") == "group":
        return "group", str(event.get("group_id") or "")
    return "private", str(event.get("user_id") or "")


def _chat_key(event):
    kind, val = _session_scope(event)
    return f"{kind}:{val}"


def _new_token():
    alphabet = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    return "".join(secrets.choice(alphabet) for _ in range(6))


def _expired(sess, now=None):
    now = time.time() if now is None else now
    try:
        ttl = float(_s("session_ttl_sec", 300) or 300)
    except Exception:
        ttl = 300.0
    return now - float(sess.get("ts") or 0) > ttl


def _scope_match(sess, event):
    kind, val = _session_scope(event)
    if kind != sess.get("scope_kind"):
        return False
    return val == str(sess.get("scope_val") or "")


def _allow_api(skey):
    try:
        gap = float(_s("min_interval_sec", 1) or 0)
    except Exception:
        gap = 0.0
    now = time.time()
    with _LOCK:
        last = _LAST_API_AT.get(skey, 0.0)
        if gap > 0 and now - last < gap:
            return False
        _LAST_API_AT[skey] = now
        if len(_LAST_API_AT) > 2000:
            for k in list(_LAST_API_AT)[:1000]:
                _LAST_API_AT.pop(k, None)
    return True


# ========== 文案 / 卡片 ==========
def _norm_link(link):
    """网易云的链接写成 music.163.com/song?id=…（去掉 /#/）。

    video_parser 的 ncm 解析器会匹配 music.163.com/#/song?id=… 并把我们的列表卡片当
    链接去解析（实机踩到：列表卡片一发，video_parser 回「⚠️ 视频解析失败」）。
    去掉 /#/ 后那个正则不命中，链接仍可打开（网易云会自己跳）。
    """
    s = str(link or "").strip()
    if "music.163.com/#/song" in s:
        s = s.replace("music.163.com/#/song", "music.163.com/song")
    return s


def _link_for(platform, item):
    link = _norm_link(item.get("link"))
    if link:
        return link
    sid = str(item.get("id") or "").strip()
    if not sid:
        return ""
    if platform == "qq":
        return f"https://i.y.qq.com/v8/playsong.html?songmid={sid}&type=0"
    if platform == "kugou":
        return f"https://www.kugou.com/song/#hash={sid}"
    return ""


def _fmt_duration(item):
    s = str(item.get("duration_str") or "").strip()
    if s:
        return s
    try:
        sec = int(float(item.get("duration") or 0))
        if sec > 0:
            return f"{sec // 60:02d}:{sec % 60:02d}"
    except Exception:
        pass
    return ""


def _cmd_input(text, show):
    """QQ 官方 markdown 的「参数指令」蓝色可点文字：点击把 text 填进输入框。

    群聊不支持 qqbot-cmd-enter（回车直接发），只有 qqbot-cmd-input（填入输入框）；
    官方要求 text/show 属性值 urlencode。
    """
    from urllib.parse import quote
    return ('<qqbot-cmd-input text="%s" show="%s" reference="false" />'
            % (quote(str(text), safe=""), quote(str(show), safe="")))


def build_list_md(platform, keyword, items, token="", napcat_ok=True):
    """列表 markdown：只显示 歌名 - 歌手；每首下方蓝色指令文字「就这首」「语音」「下载」。"""
    p = PLATFORMS.get(platform) or PLATFORMS["netease"]
    lines = [f"### ♫ {p['badge']}点歌 ♫",
             _f("list_header", count=len(items)),
             ""]
    prefix = _cmdword("pick_prefix", "点歌选")
    vprefix = _cmdword("voice_prefix", "点歌语音")
    dprefix = _cmdword("download_prefix", "点歌下载")
    for i, it in enumerate(items, 1):
        title = str(it.get("title") or "").strip() or "（未知歌曲）"
        author = str(it.get("author") or "").strip()
        lines.append(f"{i:02d}. {title}" + (f" - {author}" if author else ""))
        if token:
            if napcat_ok:
                pick = _cmd_input(f"{prefix} {i}", "就这首")
                voice = _cmd_input(f"{vprefix} {i}", "语音")
                dl = _cmd_input(f"{dprefix} {i}", "下载")
                lines.append(f"    {pick} | {voice} | {dl}")
            else:
                # 普通机器人不在群：官方发不了 QQ 音乐卡片 → 只留「就这首」，点了直接发语音
                pick = _cmd_input(f"{vprefix} {i}", "就这首")
                lines.append(f"    {pick}")
        lines.append("")
    lines.append("────────────")
    lines.append(_f("usage_hint", ttl=int(_s("session_ttl_sec", 300) or 300)))
    return "\n".join(lines)


def build_list_text(platform, keyword, items):
    """NapCat-only 群的纯文本列表（markdown 会被降级成文本，cmd-input 标签会露出来）。"""
    p = PLATFORMS.get(platform) or PLATFORMS["netease"]
    lines = [f"♫ {p['badge']}点歌 ♫", _f("list_header", count=len(items)), ""]
    for i, it in enumerate(items, 1):
        title = str(it.get("title") or "").strip() or "（未知歌曲）"
        author = str(it.get("author") or "").strip()
        lines.append(f"{i:02d}. {title}" + (f" - {author}" if author else ""))
        lines.append(f"    序号{i} | 语音{i} | 下载{i}")
    lines.append("")
    lines.append(_f("text_hint", count=len(items), ttl=int(_s("session_ttl_sec", 300) or 300)))
    return "\n".join(lines)


def _use_card(event):
    """官方通道在这个群才发 markdown 卡片；NapCat-only 群发纯文本列表。"""
    if event.get("message_type") != "group":
        return False
    try:
        from utils.group_state import official_in_group
        return bool(official_in_group(str(event.get("group_id") or "")))
    except Exception:
        return False


_NAPCAT_IDS_CACHE = {"ts": 0.0, "ids": set()}


def _napcat_in(event):
    """普通机器人（NapCat）在不在这个群。未知/过期 → 兜底问一次 get_group_list。

    官方单通道的群发不了 QQ 音乐 Ark 卡片（json 会被降级文本），只能发语音；
    所以列表卡片要先看 napcat_in_group：不在群就只显示一个「就这首」= 点歌语音。
    """
    if event.get("message_type") != "group":
        return True
    gid = str(event.get("group_id") or "")
    if not gid:
        return False
    try:
        from utils.group_state import napcat_in_group
        cached = napcat_in_group(gid)          # 15 分钟内有效；未知 None
        if cached is not None:
            return bool(cached)
    except Exception:
        pass
    now = time.time()
    try:
        if not _NAPCAT_IDS_CACHE["ts"] or now - _NAPCAT_IDS_CACHE["ts"] > 60:
            ids = set()
            try:
                from utils.api import http_get
                _mode = str((event.get("_canonical") or {}).get("mode") or "")
                if _mode == "official" or (not _mode and event.get("_qq_official")):
                    return False
                d = http_get("get_group_list", {"group_id": gid}) or {}
                if d.get("status") == "ok":
                    ids = {str(g.get("group_id")) for g in (d.get("data") or []) if g.get("group_id")}
            except Exception:
                ids = set()
            _NAPCAT_IDS_CACHE["ts"] = now
            _NAPCAT_IDS_CACHE["ids"] = ids
        if _NAPCAT_IDS_CACHE["ids"]:
            return gid in _NAPCAT_IDS_CACHE["ids"]
    except Exception:
        pass
    return False


# ========== 送达 ==========
def _send_napcat_json(event, ark):
    """QQ 音乐 Ark JSON 通过统一 send_message 发；投递器只把它交给支持 JSON 的 NapCat。"""
    try:
        seg = {"type": "json", "data": {"data": json.dumps(ark, ensure_ascii=False)}}
        ret = send_message(event, [seg])
        if ret is False:
            print("[音乐解析] 发送音乐卡片失败")
            return False
        return True
    except Exception as e:
        print(f"[音乐解析] 发卡片异常: {type(e).__name__}: {e}")
    return False


def _text_fallback(event, detail, platform):
    title = str(detail.get("title") or "").strip()
    author = str(detail.get("author") or "").strip()
    link = _norm_link(detail.get("link")) or str(detail.get("url") or "")
    head = f"🎵 《{title}》" + (f" - {author}" if author else "")
    send_message(event, head + ("\n" + link if link else ""))


def _send_card(event, platform, detail):
    try:
        ark = _make_ark(platform, detail)
    except Exception as e:
        print(f"[音乐解析] qq-musicark 失败: {type(e).__name__}: {e}")
        ark = None
    if ark and _send_napcat_json(event, ark):
        return True
    _text_fallback(event, detail, platform)
    return False


def _send_voice(event, detail):
    """下载直链 → ffmpeg 转 mp3(16k mono) → base64 record；失败返回 False。

    2026-12-25：官方 voice 上传不是 60s 上限（90s 成功）；限制在「file_data 是 base64
    ≤5MB」。默认 voice_seconds=0 → 发**整首**；整首太大时逐级降码率（48→32→24→16kbps）
    压缩到 base64 塞得下为止。
    """
    url = str(detail.get("url") or "").strip()
    if not url:
        return False
    os.makedirs(TMP_DIR, exist_ok=True)
    stem = f"voice_{int(time.time() * 1000)}"
    src = os.path.join(TMP_DIR, stem + ".src")
    out = os.path.join(TMP_DIR, stem + ".mp3")
    try:
        try:
            timeout = float(_s("timeout_sec", 20) or 20)
        except Exception:
            timeout = 20.0
        with requests.get(url, stream=True, timeout=max(20.0, timeout * 2), headers={
                "User-Agent": "Mozilla/5.0 NestBot-MusicParser/1.0"}) as r:
            if r.status_code >= 400:
                print(f"[音乐解析] 下载歌曲失败 HTTP {r.status_code}")
                return False
            total = 0
            with open(src, "wb") as f:
                for chunk in r.iter_content(64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > 80 * 1024 * 1024:
                        print("[音乐解析] 歌曲文件过大，放弃语音")
                        return False
                    f.write(chunk)
        try:
            secs = int(_s("voice_seconds", 0) or 0)
            start = int(_s("voice_start_sec", 0) or 0)
        except Exception:
            secs, start = 0, 0
        # 官方 file_data 是 base64 ≤5MB → 二进制要 ≤ ~3.75MB。整首太大就逐级降码率压缩。
        max_b64 = 5 * 1024 * 1024
        encoded = False
        for bitrate in (48, 32, 24, 16):
            cmd = ["ffmpeg", "-y", "-ss", str(start), "-i", src]
            if secs > 0:
                cmd += ["-t", str(secs)]
            cmd += ["-vn", "-ac", "1", "-ar", "16000",
                    "-c:a", "libmp3lame", "-b:a", f"{bitrate}k", out]
            rr = subprocess.run(cmd, capture_output=True, timeout=300)
            if rr.returncode != 0 or not os.path.exists(out) or os.path.getsize(out) == 0:
                print(f"[音乐解析] ffmpeg 转换失败: {str(rr.stderr or b'')[-200:]}")
                return False
            size = os.path.getsize(out)
            print(f"[音乐解析] 语音编码 {bitrate}k → {size / 1024:.0f}KB"
                  + ("（整首）" if secs <= 0 else f"（截 {secs}s）"))
            if size * 4 // 3 + 16 <= max_b64:
                encoded = True
                break
        if not encoded:
            print("[音乐解析] 语音压到 16k 后 base64 仍超过 5MB，跳过")
            return False
        with open(out, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        send_message(event, [{"type": "record", "data": {"file": "base64://" + b64}}])
        return True
    except Exception as e:
        print(f"[音乐解析] 语音失败: {type(e).__name__}: {e}")
        return False
    finally:
        for p in (src, out):
            try:
                os.remove(p)
            except Exception:
                pass


def _deliver(event, platform, item):
    """选中的歌：详情 → QQ 音乐卡片（官方单通道发不了卡片 → 只发语音）。"""
    sid = str(item.get("id") or "").strip()
    if not sid:
        send_message(event, _f("api_error", err="歌曲 id 为空"))
        return False
    try:
        detail = _detail(platform, sid)
    except MusicApiError as e:
        send_message(event, _f("api_error", err=str(e)))
        return False
    def _has_url(d):
        return bool(str(d.get("url") or "").strip())
    if not _has_url(detail):
        rep = str(detail.get("replacementId") or "").strip()
        if rep and rep != sid:
            try:
                detail2 = _detail(platform, rep)
            except Exception:
                detail2 = {}
            if _has_url(detail2):
                detail = detail2
    if not _has_url(detail):
        notice = str(detail.get("notice") or "").strip() or "接口没有返回直链（可能需要 Cookie）"
        link = _norm_link(detail.get("link")) or _link_for(platform, item) or ""
        title = str(detail.get("title") or item.get("title") or "")
        send_message(event, _f("no_url", title=title, notice=notice, link=link))
        _qqm_check_expired(platform)
        return False
    # 「就这首」只发 QQ 音乐卡片；语音要点「语音」按钮（点歌语音）单独发。
    # 官方单通道（NapCat 不在群）发不了卡片 → 「就这首」退化为只发语音。
    if bool(_s("send_card", True)) and _napcat_in(event):
        try:
            _send_card(event, platform, detail)
        except Exception as e:
            print(f"[音乐解析] 发卡片失败: {type(e).__name__}: {e}")
        return True
    try:
        if not _send_voice(event, detail):
            send_message(event, _m("voice_fail"))
    except Exception as e:
        print(f"[音乐解析] 发语音失败: {type(e).__name__}: {e}")
        try:
            send_message(event, _m("voice_fail"))
        except Exception:
            pass
    return True


# ========== 搜索 / 选歌 worker ==========
def _do_search(event, platform, keyword):
    try:
        items = _search(platform, keyword)
    except MusicApiError as e:
        msg = str(e)
        if msg == "未配置 API Token":
            send_message(event, _m("no_key"))
        else:
            send_message(event, _f("api_error", err=msg))
        return
    except Exception as e:
        send_message(event, _f("api_error", err=f"{type(e).__name__}: {e}"))
        return
    try:
        n = int(_s("max_results", 10) or 10)
    except Exception:
        n = 10
    items = items[: max(1, min(20, n))]
    if not items:
        send_message(event, _f("not_found", keyword=keyword))
        return
    if bool(_s("one_click_first", False)):
        _deliver(event, platform, items[0])
        return
    token = _new_token()
    kind, val = _session_scope(event)
    uid = str(event.get("user_id") or "")
    sess = {"token": token, "ts": time.time(), "platform": platform, "keyword": keyword,
            "items": items, "scope_kind": kind, "scope_val": val, "uid": uid}
    with _LOCK:
        now = time.time()
        for k in [k for k, v in _SESSIONS.items() if now - float(v.get("ts") or 0) > 7200]:
            _SESSIONS.pop(k, None)
        _SESSIONS[token] = sess
        _LAST[(f"{kind}:{val}", uid)] = token
        if len(_LAST) > 2000:
            for k in list(_LAST)[:1000]:
                _LAST.pop(k, None)
    if _use_card(event):
        try:
            content = build_list_md(platform, keyword, items, token, napcat_ok=_napcat_in(event))
            send_message(event, [{"type": "markdown", "data": {"content": content}}])
        except Exception as e:
            print(f"[音乐解析] 发列表卡片失败，回退文本: {type(e).__name__}: {e}")
            try:
                send_message(event, build_list_text(platform, keyword, items))
            except Exception:
                pass
    else:
        try:
            send_message(event, build_list_text(platform, keyword, items))
        except Exception as e:
            print(f"[音乐解析] 发列表文本失败: {type(e).__name__}: {e}")


def _latest_token(event):
    """这个会话（群/私聊）里最近一次未过期列表的 token —— 不带 token 的指令（点歌选 1）用它。"""
    best_tok, best_ts = None, 0.0
    with _LOCK:
        sessions = list(_SESSIONS.items())
    for tok, sess in sessions:
        try:
            if _expired(sess) or not _scope_match(sess, event):
                continue
            ts = float(sess.get("ts") or 0)
        except Exception:
            continue
        if ts > best_ts:
            best_ts, best_tok = ts, tok
    return best_tok


def _do_pick(event, token, idx):
    with _LOCK:
        sess = _SESSIONS.get(token)
    if not sess:
        return
    if _expired(sess):
        with _LOCK:
            _SESSIONS.pop(token, None)
        send_message(event, _m("expired"))
        return
    if not _scope_match(sess, event):
        return
    try:
        idx = int(idx)
    except Exception:
        return
    items = sess.get("items") or []
    if idx < 1 or idx > len(items):
        return
    # 选中后不消费 session：TTL 内还能再点「语音」/别的歌（之前 pop 掉导致点完就点不了语音）
    _deliver(event, sess.get("platform") or "netease", items[idx - 1])


def _do_voice(event, token, idx):
    """点「语音N」：只发这一首的语音（不消费 session，之后还能点序号）。"""
    with _LOCK:
        sess = _SESSIONS.get(token)
    if not sess:
        return
    if _expired(sess):
        with _LOCK:
            _SESSIONS.pop(token, None)
        send_message(event, _m("expired"))
        return
    if not _scope_match(sess, event):
        return
    try:
        idx = int(idx)
    except Exception:
        return
    items = sess.get("items") or []
    if idx < 1 or idx > len(items):
        return
    platform = sess.get("platform") or "netease"
    item = items[idx - 1]
    sid = str(item.get("id") or "").strip()
    if not sid:
        return
    try:
        detail = _detail(platform, sid)
    except MusicApiError as e:
        send_message(event, _f("api_error", err=str(e)))
        return
    if not str(detail.get("url") or "").strip():
        rep = str(detail.get("replacementId") or "").strip()
        if rep and rep != sid:
            try:
                detail = _detail(platform, rep) or detail
            except Exception:
                pass
    if not str(detail.get("url") or "").strip():
        notice = str(detail.get("notice") or "").strip() or "接口没有返回直链（可能需要 Cookie）"
        link = _norm_link(detail.get("link")) or _link_for(platform, item) or ""
        title = str(detail.get("title") or item.get("title") or "")
        send_message(event, _f("no_url", title=title, notice=notice, link=link))
        _qqm_check_expired(platform)
        return
    if not _send_voice(event, detail):
        send_message(event, _m("voice_fail"))


def _safe_file_stem(name):
    """音频文件名：去掉文件系统不接受的字符并限长。"""
    s = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", str(name or ""))
    s = re.sub(r"\s+", " ", s).strip(" .")
    return s[:80] or "song"


def _audio_ext(url, content_type=""):
    from urllib.parse import urlparse
    path = urlparse(str(url or "")).path.lower()
    for e in (".mp3", ".flac", ".m4a", ".ogg", ".wav", ".aac"):
        if path.endswith(e):
            return e
    ct = str(content_type or "").lower()
    if "flac" in ct:
        return ".flac"
    if "mpeg" in ct or "mp3" in ct:
        return ".mp3"
    if "mp4" in ct or "m4a" in ct:
        return ".m4a"
    if "ogg" in ct:
        return ".ogg"
    return ".mp3"


def _audio_share_target():
    """「下载」的文件落地：返回 (宿主机写入目录, 发给 NapCat 的路径前缀) 或 None。

    Linux+Docker：写 NAPCAT_CACHE_HOST（= napcat/cache/images 挂载点）下 music_dl/，
                   发给 NapCat 的是容器内路径 /app/cache/images/music_dl/…
    Windows 原生：写本机目录，发的就是本机路径本身。
    """
    try:
        host = str(get_config("NAPCAT_CACHE_HOST", "") or "").strip()
    except Exception:
        host = ""
    if not host:
        host = os.path.join(os.path.expanduser("~"), "napcat", "cache", "images")
    host_dir = os.path.join(host, "music_dl")
    try:
        os.makedirs(host_dir, exist_ok=True)
    except Exception as e:
        print(f"[音乐解析] 创建音频共享目录失败: {e}")
        return None
    if os.name == "nt":
        return host_dir, host_dir
    return host_dir, "/app/cache/images/music_dl"


def _send_audio_file(event, detail):
    """「下载」：下载原音频文件 → 放进 NapCat 能读的共享目录 → 发 file 段到群里。"""
    url = str(detail.get("url") or "").strip()
    if not url:
        return False
    target = _audio_share_target()
    if not target:
        return False
    host_dir, send_prefix = target
    try:
        timeout = float(_s("timeout_sec", 20) or 20)
    except Exception:
        timeout = 20.0
    os.makedirs(TMP_DIR, exist_ok=True)
    tmp = os.path.join(TMP_DIR, f"dl_{int(time.time() * 1000)}.part")
    try:
        ctype = ""
        with requests.get(url, stream=True, timeout=max(20.0, timeout * 2), headers={
                "User-Agent": "Mozilla/5.0 NestBot-MusicParser/1.0"}) as r:
            if r.status_code >= 400:
                print(f"[音乐解析] 下载音频失败 HTTP {r.status_code}")
                return False
            ctype = str(r.headers.get("Content-Type") or "")
            total = 0
            with open(tmp, "wb") as f:
                for chunk in r.iter_content(64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > 200 * 1024 * 1024:
                        print("[音乐解析] 音频文件过大（>200MB），放弃下载")
                        return False
                    f.write(chunk)
        if not os.path.exists(tmp) or os.path.getsize(tmp) == 0:
            print("[音乐解析] 下载音频为空")
            return False
        title = str(detail.get("title") or "").strip() or "song"
        author = str(detail.get("author") or "").strip()
        stem = _safe_file_stem(f"{title} - {author}" if author else title)
        fname = stem + _audio_ext(url, ctype)
        dest = os.path.join(host_dir, fname)
        try:
            os.replace(tmp, dest)
        except OSError:
            shutil.copyfile(tmp, dest)
        send_path = (send_prefix + "\\" + fname) if os.name == "nt" else (send_prefix + "/" + fname)
        send_message(event, [{"type": "file", "data": {"file": send_path}}])
        print(f"[音乐解析] 下载音频已发送: {send_path}")
        return True
    except Exception as e:
        print(f"[音乐解析] 下载音频失败: {type(e).__name__}: {e}")
        return False
    finally:
        try:
            os.remove(tmp)
        except Exception:
            pass


def _do_download(event, token, idx):
    """点「下载N」：把这一首的原音频文件直接发到群里（不消费 session）。"""
    with _LOCK:
        sess = _SESSIONS.get(token)
    if not sess:
        return
    if _expired(sess):
        with _LOCK:
            _SESSIONS.pop(token, None)
        send_message(event, _m("expired"))
        return
    if not _scope_match(sess, event):
        return
    try:
        idx = int(idx)
    except Exception:
        return
    items = sess.get("items") or []
    if idx < 1 or idx > len(items):
        return
    platform = sess.get("platform") or "netease"
    item = items[idx - 1]
    sid = str(item.get("id") or "").strip()
    if not sid:
        return
    try:
        detail = _detail(platform, sid)
    except MusicApiError as e:
        send_message(event, _f("api_error", err=str(e)))
        return
    if not str(detail.get("url") or "").strip():
        rep = str(detail.get("replacementId") or "").strip()
        if rep and rep != sid:
            try:
                detail = _detail(platform, rep) or detail
            except Exception:
                pass
    if not str(detail.get("url") or "").strip():
        notice = str(detail.get("notice") or "").strip() or "接口没有返回直链（可能需要 Cookie）"
        link = _norm_link(detail.get("link")) or _link_for(platform, item) or ""
        title = str(detail.get("title") or item.get("title") or "")
        send_message(event, _f("no_url", title=title, notice=notice, link=link))
        _qqm_check_expired(platform)
        return
    if not _send_audio_file(event, detail):
        send_message(event, _m("download_fail"))


def _do_refresh(event, token):
    with _LOCK:
        sess = _SESSIONS.get(token)
    if not sess:
        return
    if _expired(sess):
        with _LOCK:
            _SESSIONS.pop(token, None)
        send_message(event, _m("expired"))
        return
    if not _scope_match(sess, event):
        return
    _do_search(event, sess.get("platform") or "netease", sess.get("keyword") or "")


def _spawn(target, *args):
    """统一后台线程入口：daemon + 兜底异常只打日志。

    收线程（handle）只做解析/建线程，立刻返回；联网、下载、ffmpeg 全在后台跑，
    异步任务的异常不能冒泡到分发循环、也不能让别的插件/指令等它。
    """
    def _run():
        try:
            target(*args)
        except Exception as e:
            print(f"[音乐解析] 后台任务异常: {type(e).__name__}: {e}")
    t = threading.Thread(target=_run, daemon=True)
    t.start()
    return t


def _start_pick(event, token, idx):
    _spawn(_do_pick, event, token, idx)
    return True


def _start_voice(event, token, idx):
    _spawn(_do_voice, event, token, idx)
    return True


def _start_download(event, token, idx):
    _spawn(_do_download, event, token, idx)
    return True


def _start_refresh(event, token):
    _spawn(_do_refresh, event, token)
    return True


# ========== 开关 / 权限 ==========
def is_master(user_id):
    ml = get_config("MASTER_QQ", []) or []
    if not isinstance(ml, (list, tuple, set)):
        ml = [ml]
    return str(user_id) in [str(m) for m in ml]


def _cmd_enable(event, raw, kw):
    if event.get("message_type") == "group":
        _pt_set(event.get("group_id"), "music_parser", True)
        send_message(event, "✅ 点歌已在本群开启")
    else:
        _CONFIG.setdefault("settings", {})["enabled"] = True
        _save_config()
        send_message(event, "✅ 点歌已开启（全局）")
    return True


def _cmd_disable(event, raw, kw):
    if event.get("message_type") == "group":
        _pt_set(event.get("group_id"), "music_parser", False)
        send_message(event, "✅ 点歌已在本群关闭")
    else:
        _CONFIG.setdefault("settings", {})["enabled"] = False
        _save_config()
        send_message(event, "✅ 点歌已关闭（全局）")
    return True


# ========== 注册表 ==========
registry = CommandRegistry("音乐解析")


def _setup_commands():
    registry.clear()
    registry.register("开启点歌", [_cmdword("enable", "开启点歌")], "开启点歌（群内=本群，私聊=全局）",
                      _cmd_enable, master_only=True, kind="suffix")
    registry.register("关闭点歌", [_cmdword("disable", "关闭点歌")], "关闭点歌（群内=本群，私聊=全局）",
                      _cmd_disable, master_only=True, kind="suffix")
    registry.register("QQ音乐扫码登录", _cmdwords("qq_login", "QQ音乐登录|QQ音乐扫码登录"),
                      "QQ 音乐扫码登录（主人私聊，官方通道可发二维码）",
                      _cmd_qqm_login, master_only=True, kind="suffix")
    registry.register("网易云点歌", _cmdwords("search_163", "网易云点歌"),
                      "网易云音乐搜索点歌", _cmd_search_163, kind="prefix")
    registry.register("QQ音乐点歌", _cmdwords("search_qq", "QQ音乐点歌"),
                      "QQ音乐搜索点歌", _cmd_search_qq, kind="prefix")
    _kg = list(dict.fromkeys(_cmdwords("search_kugou", "酷狗音乐点歌") + _cmdwords("kugou_alias", "酷狗点歌")))
    registry.register("酷狗音乐点歌", _kg, "酷狗音乐搜索点歌", _cmd_search_kugou, kind="prefix")
    registry.register("点歌", [_cmdword("search", "点歌")], "点歌 <歌名> [歌手]（默认平台）",
                      _cmd_search_generic, kind="prefix")


def _start_search(event, platform, keyword):
    if not keyword.strip():
        send_message(event, _m("usage"))
        return True
    skey = _chat_key(event)
    if not _allow_api(skey):
        send_message(event, _m("throttle"))
        return True
    _spawn(_do_search, event, platform, keyword.strip())
    return True


def _cmd_search_generic(event, raw, kw):
    plat = str(_s("default_platform", "netease") or "netease")
    if plat not in PLATFORMS:
        plat = "netease"
    rest = raw[len(kw):].strip() if raw.startswith(kw) else raw.strip()
    return _start_search(event, plat, rest)


def _cmd_search_163(event, raw, kw):
    return _start_search(event, "netease", raw[len(kw):].strip() if raw.startswith(kw) else raw.strip())


def _cmd_search_qq(event, raw, kw):
    return _start_search(event, "qq", raw[len(kw):].strip() if raw.startswith(kw) else raw.strip())


def _cmd_search_kugou(event, raw, kw):
    return _start_search(event, "kugou", raw[len(kw):].strip() if raw.startswith(kw) else raw.strip())


def _pick_re():
    # 不带 token：点歌选 1 → 用本会话最近一次列表；旧卡仍兼容 点歌选 <token> 1
    return re.compile(re.escape(_cmdword("pick_prefix", "点歌选")) + r"\s+(?:([A-Za-z0-9_-]{4,})\s+)?(\d{1,2})(?!\d)")


def _voice_re():
    # 不带 token：点歌语音 1 → 用本会话最近一次列表；旧卡仍兼容 点歌语音 <token> 1
    return re.compile(re.escape(_cmdword("voice_prefix", "点歌语音")) + r"\s+(?:([A-Za-z0-9_-]{4,})\s+)?(\d{1,2})(?!\d)")


def _download_re():
    # 不带 token：点歌下载 1 → 用本会话最近一次列表；旧卡仍兼容 点歌下载 <token> 1
    return re.compile(re.escape(_cmdword("download_prefix", "点歌下载")) + r"\s+(?:([A-Za-z0-9_-]{4,})\s+)?(\d{1,2})(?!\d)")


def _refresh_re():
    return re.compile(re.escape(_cmdword("refresh_prefix", "刷新列表")) + r"\s+([A-Za-z0-9_-]{4,})")



# ========== QQ 音乐扫码登录（2026-12-27）==========
# 主人私聊「QQ音乐登录」→ 官方通道发 QQ 登录二维码 → 手机 QQ 扫码确认 →
# 换到 QQ 音乐 musickey → 写成 cookie_qq 写回所有账号。
# 协议参照 L-1124/QQMusicApi 的 QQ 扫码链路：
#   ptqrshow → ptqrlogin → check_sig(p_skey) → graph.qq.com/oauth2.0/authorize(code)
#   → QQConnectLogin.LoginServer.QQLogin → musickey
_QQM_APPID = "716027609"
_QQM_DAID = "383"
_QQM_AID = "100497308"
_QQM_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
_QQM_RE = re.compile(r"ptuiCB\((.*?)\)")
_QQM_ARGS_RE = re.compile(r"'((?:\\.|[^'])*)'")
_QQM_LOCK = threading.Lock()
_QQM_ACTIVE = {"on": False}
_QQM_POLL_SEC = 2.5
_QQM_TTL = 300.0
_QQM_MAX_REFRESH = 2
_COOKIE_ALERT_LOCK = threading.Lock()


def _qqm_hash33(text, seed=0):
    h = int(seed or 0)
    for ch in str(text or ""):
        h = (h + ((h << 5) + ord(ch))) & 0x7fffffff
    return h


def _qqm_parse(text):
    """解析 ptuiCB('code','sub','url','x','msg','nick') → dict（失败 None）。"""
    m = _QQM_RE.search(str(text or ""))
    if not m:
        return None
    args = _QQM_ARGS_RE.findall(m.group(1))
    if not args:
        return None
    return {"code": args[0],
            "url": args[2] if len(args) > 2 else "",
            "msg": args[4] if len(args) > 4 else "",
            "nick": args[5] if len(args) > 5 else ""}


def _qqm_new_qr(sess=None):
    """取一张 QQ 登录二维码 → (requests.Session, qrsig, png)。"""
    import requests
    s = sess if sess is not None else requests.Session()
    s.headers["User-Agent"] = _QQM_UA
    r = s.get("https://ssl.ptlogin2.qq.com/ptqrshow", params={
        "appid": _QQM_APPID, "e": "2", "l": "M", "s": "3", "d": "72", "v": "4",
        "t": str(time.time()), "daid": _QQM_DAID, "pt_3rd_aid": _QQM_AID,
    }, headers={"Referer": "https://xui.ptlogin2.qq.com/"}, timeout=15)
    if r.status_code != 200 or not bytes(r.content or b"").startswith(b"\x89PNG"):
        raise RuntimeError(f"ptqrshow HTTP {r.status_code}")
    qrsig = s.cookies.get("qrsig") or ""
    if not qrsig:
        raise RuntimeError("ptqrshow 没返回 qrsig")
    return s, qrsig, r.content


def _qqm_poll(sess, qrsig):
    params = {
        "u1": "https://graph.qq.com/oauth2.0/login_jump",
        "ptqrtoken": str(_qqm_hash33(qrsig)),
        "ptredirect": "0", "h": "1", "t": "1", "g": "1", "from_ui": "1",
        "ptlang": "2052", "action": f"0-0-{int(time.time() * 1000)}",
        "js_ver": "20102616", "js_type": "1",
        "pt_uistyle": "40", "aid": _QQM_APPID, "daid": _QQM_DAID,
        "pt_3rd_aid": _QQM_AID, "has_onekey": "1",
    }
    r = sess.get("https://ssl.ptlogin2.qq.com/ptqrlogin", params=params,
                 headers={"Referer": "https://xui.ptlogin2.qq.com/"},
                 cookies={"qrsig": qrsig}, timeout=15)
    if r.status_code != 200:
        return None
    return _qqm_parse(r.text)


def _qqm_exchange(sess, redirect_url):
    """扫码确认后：check_sig → 拿 p_skey → oauth code → QQLogin → 凭证 dict。"""
    mu = re.search(r"(?:\?|&)uin=(.+?)&service", redirect_url or "")
    ms = re.search(r"(?:\?|&)ptsigx=(.+?)&s_url", redirect_url or "")
    if not (mu and ms):
        raise RuntimeError("确认地址缺 uin/ptsigx")
    r = sess.get("https://ssl.ptlogin2.graph.qq.com/check_sig", params={
        "uin": mu.group(1), "pttype": "1", "service": "ptqrlogin",
        "nodirect": "0", "ptsigx": ms.group(1),
        "s_url": "https://graph.qq.com/oauth2.0/login_jump",
        "ptlang": "2052", "ptredirect": "100", "aid": _QQM_APPID,
        "daid": _QQM_DAID, "j_later": "0", "low_login_hour": "0",
        "regmaster": "0", "pt_login_type": "3", "pt_aid": "0",
        "pt_aaid": "16", "pt_light": "0", "pt_3rd_aid": _QQM_AID,
    }, headers={"Referer": "https://xui.ptlogin2.qq.com/"}, timeout=15,
        allow_redirects=False)
    p_skey = sess.cookies.get("p_skey") or r.cookies.get("p_skey") or ""
    if not p_skey:
        raise RuntimeError("check_sig 没拿到 p_skey")
    g_tk = str(_qqm_hash33(p_skey, 5381))
    data = {
        "response_type": "code", "client_id": _QQM_AID,
        "redirect_uri": "https://y.qq.com/portal/wx_redirect.html?login_type=1&surl=https://y.qq.com/",
        "scope": "get_user_info,get_app_friends", "state": "state", "switch": "",
        "from_ptlogin": "1", "src": "1", "update_auth": "1", "openapi": "1010_1030",
        "g_tk": g_tk, "auth_time": str(int(time.time()) * 1000),
        "ui": secrets.token_hex(16),
    }
    r2 = sess.post("https://graph.qq.com/oauth2.0/authorize", data=data,
                   headers={"Referer": "https://xui.ptlogin2.qq.com/"}, timeout=15,
                   allow_redirects=False)
    loc = r2.headers.get("Location") or ""
    mc = re.search(r"(?:[?&])code=([^&]+)", loc)
    if not mc:
        raise RuntimeError("oauth authorize 没拿到 code")
    code = urllib.parse.unquote(mc.group(1))
    payload = {
        "comm": {"ct": "24", "cv": "4747474", "platform": "yqq.json", "chid": "0",
                 "uin": "0", "g_tk": "5381", "g_tk_new_20200303": "5381",
                 "format": "json", "inCharset": "utf-8", "outCharset": "utf-8",
                 "notice": "0", "need_new_code": "1", "tmeLoginType": "2"},
        "req_0": {"module": "QQConnectLogin.LoginServer", "method": "QQLogin",
                  "param": {"code": code}},
    }
    r3 = sess.post("https://u.y.qq.com/cgi-bin/musicu.fcg", json=payload, timeout=20)
    try:
        j = r3.json()
    except Exception:
        raise RuntimeError(f"QQLogin 非 JSON（HTTP {r3.status_code}）")
    d = ((j.get("req_0") or {}).get("data") or {}) if isinstance(j, dict) else {}
    if not isinstance(d, dict) or not d.get("musickey"):
        raise RuntimeError(f"QQLogin 未返回 musickey: {str(j)[:200]}")
    return d


def _qqm_cookie_of(cred):
    uin = str(cred.get("str_musicid") or cred.get("musicid") or "").strip()
    key = str(cred.get("musickey") or "").strip()
    if not uin or not key:
        raise RuntimeError("QQ 音乐凭证缺 uin/musickey")
    return f"uin={uin}; qqmusic_uin={uin}; qm_keyst={key}; qqmusic_key={key}"


def _qqm_cookie_alert_path():
    try:
        from utils.paths import home_dir
        return os.path.join(home_dir(), "data", "music_parser_cookie_alert.json")
    except Exception:
        return os.path.join(DATA_DIR, "music_parser_cookie_alert.json")


def _qqm_request_account_reload():
    """只通知当前账号重载配置（多账号单进程下不能对全进程发 SIGUSR1）。"""
    try:
        from utils.paths import home_dir
        qq = str(get_config("BOT_QQ", "") or "").strip()
        if not qq:
            return False
        sock_path = (os.environ.get("ACCOUNT_CTL_SOCK")
                     or os.path.join(home_dir(), "data", "account_ctl.sock"))
        import socket as _socket
        req = (json.dumps({"cmd": "reload", "qq": qq}, ensure_ascii=False) + "\n").encode("utf-8")
        if hasattr(_socket, "AF_UNIX"):
            s = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
            addr = sock_path
        else:
            s = _socket.socket(_socket.AF_INET, _socket.SOCK_STREAM)
            with open(sock_path + ".port", encoding="utf-8") as pf:
                addr = ("127.0.0.1", int(pf.read().strip()))
        try:
            s.settimeout(3)
            s.connect(addr)
            s.sendall(req)
        finally:
            s.close()
        return True
    except Exception as e:
        print(f"[音乐解析] 通知当前账号重载失败: {type(e).__name__}: {e}")
        return False


def _qqm_save_cookie(cookie):
    """写 cookie_qq 到「所有账号」的 music_parser_config.json + 当前内存。"""
    paths = []
    try:
        from utils.paths import home_dir
        acc = os.path.join(home_dir(), "accounts")
        for nm in sorted(os.listdir(acc)):
            p = os.path.join(acc, nm, "data", "music_parser_config.json")
            if os.path.isfile(p):
                paths.append(p)
    except Exception:
        pass
    for p in paths:
        try:
            with open(p, encoding="utf-8") as f:
                raw = json.load(f) or {}
            raw.setdefault("settings", {})["cookie_qq"] = cookie
            tmp = p + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(raw, f, ensure_ascii=False, indent=2)
            os.replace(tmp, p)
        except Exception as e:
            print(f"[音乐解析] 写 {p} 的 cookie_qq 失败: {e}")
    try:
        _CONFIG.setdefault("settings", {})["cookie_qq"] = cookie
    except Exception:
        pass
    if CONFIG_FILE not in paths:
        try:
            _save_config()
        except Exception:
            pass
    try:
        os.remove(_qqm_cookie_alert_path())
    except Exception:
        pass
    _qqm_request_account_reload()


def _qqm_notify_expired():
    """QQ 音乐 cookie 可能过期 → 私聊主人。全账号共用 30 分钟节流（文件）。"""
    now = time.time()
    path = _qqm_cookie_alert_path()
    with _COOKIE_ALERT_LOCK:
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f) or {}
        except Exception:
            d = {}
        if now - float(d.get("at") or 0) < 1800:
            return False
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"at": now}, f)
            os.replace(tmp, path)
        except Exception:
            pass
    text = ("【点歌】QQ 音乐的登录 Cookie 可能已过期 —— 点歌拿不到直链了。\n"
            "请私聊我发「QQ音乐登录」，用手机 QQ 扫码重新登录。")
    try:
        qqs = get_config("MASTER_QQ", []) or []
        if not isinstance(qqs, (list, tuple, set)):
            qqs = [qqs]
        for qq in qqs:
            try:
                _uid = int(qq) if str(qq).isdigit() else str(qq)   # 官方 openid 也可作目标
                send_message({"message_type": "private", "user_id": _uid}, text)
            except Exception as e:
                print(f"[音乐解析] 私聊主人失败: {e}")
    except Exception:
        pass
    return True


def _qqm_check_expired(platform):
    """QQ 音乐配了 cookie 却拿不到直链 → 当作可能过期，私聊主人。"""
    if platform != "qq":
        return
    try:
        if not _cookie("qq"):
            return
        _qqm_notify_expired()
    except Exception:
        pass


def _qqm_say(event, text):
    try:
        send_message(event, text)
    except Exception as e:
        print(f"[音乐解析] QQ 音乐登录消息发送失败: {e}")


def _qqm_send_png(event, png):
    seg = [{"type": "image", "data": {
        "file": "base64://" + base64.b64encode(bytes(png)).decode("ascii")}}]
    try:
        send_message(event, seg)
        return True
    except Exception as e:
        print(f"[音乐解析] 发 QQ 音乐登录二维码失败: {e}")
        return False


def _qqm_run(event):
    try:
        sess, qrsig, png = _qqm_new_qr()
    except Exception as e:
        _qqm_say(event, f"❌ 获取 QQ 音乐登录二维码失败：{type(e).__name__}: {e}")
        return
    _qqm_send_png(event, png)
    _qqm_say(event, "请用手机 QQ 扫码登录 QQ 音乐（和在网页登录 QQ 音乐同一套流程）。\n"
                    "二维码约 2 分钟有效，过期会自动刷新（最多 2 次）。")
    deadline = time.time() + _QQM_TTL
    scanned = 0
    refreshed = 0
    while time.time() < deadline:
        time.sleep(_QQM_POLL_SEC)
        st = _qqm_poll(sess, qrsig)
        if not st:
            continue
        code = str(st.get("code") or "")
        if code == "0":
            try:
                cred = _qqm_exchange(sess, st.get("url") or "")
                cookie = _qqm_cookie_of(cred)
                _qqm_save_cookie(cookie)
                nick = st.get("nick") or cred.get("nick") or ""
                _qqm_say(event, f"✅ QQ 音乐登录成功{('：' + nick) if nick else ''}。\n"
                                "cookie 已更新到所有账号，可以直接点歌了。")
            except Exception as e:
                _qqm_say(event, f"❌ QQ 音乐登录失败：{type(e).__name__}: {e}")
            return
        if code == "67":
            if not scanned:
                scanned = 1
                _qqm_say(event, "✅ 已扫码，请在手机 QQ 上点击确认登录。")
            continue
        if code == "68":
            _qqm_say(event, "❌ 你在手机上拒绝登录了。")
            return
        if code == "65":
            if refreshed >= _QQM_MAX_REFRESH:
                _qqm_say(event, "二维码已过期，请重新发送「QQ音乐登录」。")
                return
            refreshed += 1
            scanned = 0
            try:
                sess, qrsig, png = _qqm_new_qr(sess)
            except Exception as e:
                _qqm_say(event, f"❌ 刷新 QQ 音乐登录二维码失败：{type(e).__name__}: {e}")
                return
            _qqm_send_png(event, png)
            _qqm_say(event, f"二维码过期，已刷新（第 {refreshed} 次），请重新扫码。")
            continue
    _qqm_say(event, "QQ 音乐登录超时，请重新发送「QQ音乐登录」。")


def _cmd_qqm_login(event, raw, kw):
    """主人私聊「QQ音乐登录」→ 起后台线程发二维码并轮询。群聊不响应。"""
    if event.get("message_type") != "private":
        return False
    with _QQM_LOCK:
        if _QQM_ACTIVE["on"]:
            _qqm_say(event, "⏳ 上一次 QQ 音乐扫码登录还在进行中，请先完成或等它过期。")
            return True
        _QQM_ACTIVE["on"] = True

    def run():
        try:
            _qqm_run(event)
        except Exception as e:
            _qqm_say(event, f"❌ QQ 音乐扫码登录异常：{type(e).__name__}: {e}")
        finally:
            with _QQM_LOCK:
                _QQM_ACTIVE["on"] = False

    threading.Thread(target=run, name="qqmusic-login", daemon=True).start()
    return True


# ========== 主入口 ==========
def handle(event):
    try:
        if event.get("post_type") != "message":
            return False
        raw = command_text(event).strip()
        if not raw:
            return False
        uid = event.get("user_id", 0)

        # 主人开关命令（不受 enabled / 分群开关影响）
        if registry.dispatch(event, raw, is_master(uid), master_cmds_only=True):
            return True

        if not bool(_s("enabled", True)):
            return False
        if event.get("message_type") == "group" and not _pt_enabled(event.get("group_id"), "music_parser"):
            return False

        # 蓝色指令文字/按钮回调（官方会 @ 机器人 → 用正则找，不用 startswith）
        m = _voice_re().search(raw)
        if m:
            token = m.group(1) or _latest_token(event)
            if token:
                return _start_voice(event, token, int(m.group(2)))
            return False
        m = _download_re().search(raw)
        if m:
            token = m.group(1) or _latest_token(event)
            if token:
                return _start_download(event, token, int(m.group(2)))
            return False
        m = _pick_re().search(raw)
        if m:
            token = m.group(1) or _latest_token(event)
            if token:
                return _start_pick(event, token, int(m.group(2)))
            return False
        m = _refresh_re().search(raw)
        if m:
            return _start_refresh(event, m.group(1))

        # 搜索指令（注册表：三个平台前缀 + 通用「点歌」）
        if registry.dispatch(event, raw, is_master(uid)):
            return True

        # 手动回序号（同一会话最近一次列表，TTL 内）
        if raw.isdigit():
            token = _latest_token(event)
            if token:
                return _start_pick(event, token, int(raw))
            return False
        # 普通机器人单通道（纯文本列表）：发「序号2」选歌 / 「语音2」只发语音
        m = re.fullmatch(r"序号\s*(\d{1,2})", raw)
        if m:
            token = _latest_token(event)
            if token:
                return _start_pick(event, token, int(m.group(1)))
            return False
        m = re.fullmatch(r"语音\s*(\d{1,2})", raw)
        if m:
            token = _latest_token(event)
            if token:
                return _start_voice(event, token, int(m.group(1)))
            return False
        m = re.fullmatch(r"下载\s*(\d{1,2})", raw)
        if m:
            token = _latest_token(event)
            if token:
                return _start_download(event, token, int(m.group(1)))
            return False
        return False
    except Exception as e:
        print(f"[音乐解析] handle 异常: {type(e).__name__}: {e}")
        return False


def reload_config():
    """Web 端保存配置后（SIGUSR1）重新加载 —— 指令词也一起重建。"""
    _load_config()
    _setup_commands()


# ========== 模块加载 ==========
def _init_on_load():
    _load_config()
    _setup_commands()


_init_on_load()
