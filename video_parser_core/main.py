# main.py — 解析插件主入口（NapCat 适配版）
# 复刻自 astrbot_plugin_parser，适配本项目 handle(event) 插件模式。
# 使用方式：本文件由 video_parser.py 的 handle() 调用（或直接作为独立插件）。

import asyncio
import os
import re
import sys
import time
from pathlib import Path

# 确保本包可导入
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from astrbot.core.platform.astr_message_event import AstrMessageEvent
from astrbot.core.message.components import Json, Plain

from .config import PluginConfig
from .debounce import Debouncer
from .exception import ParseFallbackError, SkipParseException
from .download import Downloader
from .parsers import FAILED_IMPORTS, BaseParser
from .render import Renderer
from .sender import MessageSender, _setup_sender, segs_to_cq
from .utils import extract_json_url


class ParserPlugin:
    """解析插件（复刻 astrbot_plugin_parser 核心）"""

    def __init__(self, send_fn=None, container_path_fn=None, cache_dir=None, video_config_path=None):
        self.cfg = PluginConfig(config_dir=cache_dir)
        self._video_config_path = video_config_path
        self.renderer = Renderer(self.cfg)
        self.debouncer = Debouncer(self.cfg)
        self.sender = None  # 延迟创建（需事件循环）
        self.downloader = None
        self.parser_map: dict[str, BaseParser] = {}
        self.key_pattern_list: list[tuple[str, re.Pattern]] = []

        # 注入发送能力
        _setup_sender(send_fn, container_path_fn)
        self._send_fn = send_fn

    def _init_async(self):
        """在事件循环内初始化异步组件（Downloader/MessageSender）"""
        if self.downloader is not None:
            return
        # 从 video_parser_config.json 加载用户配置（web 面板可调参数）
        if self._video_config_path and os.path.exists(self._video_config_path):
            try:
                self.cfg.load_from_video_config(self._video_config_path)
            except Exception as e:
                print(f"[解析器] 加载视频解析配置失败: {e}")
        # 2026-12-27：Debouncer 在 __init__ 里按默认 30s 固定了 interval（当时配置还没加载）
        # → 这里 load 完同步一次，debounce_seconds 才真的生效。
        try:
            self.debouncer.interval = self.cfg.debounce_interval
        except Exception:
            pass
        self.downloader = Downloader(self.cfg)
        self.sender = MessageSender(self.cfg, self.renderer)
        self._register_parser()

    async def _init_async_async(self):
        """供持久 loop 中调用"""
        self._init_async()
        return True

    # ---------- 注册解析器 ----------
    def _register_parser(self):
        all_subclass = BaseParser.get_all_subclass()
        enabled_platforms = set(self.cfg.parser.enabled_platforms())
        enabled_classes = []
        enabled_names = []
        for cls in all_subclass:
            platform_name = cls.platform.name
            if platform_name not in enabled_platforms:
                continue
            enabled_classes.append(cls)
            enabled_names.append(platform_name)
            parser = cls(self.cfg, self.downloader)
            for keyword, _ in cls._key_patterns:
                self.parser_map[keyword] = parser

        patterns = []
        for cls in enabled_classes:
            for kw, pat in cls._key_patterns:
                patterns.append((kw, re.compile(pat) if isinstance(pat, str) else pat))
        patterns.sort(key=lambda x: -len(x[0]))
        self.key_pattern_list = patterns
        print(f"[解析器] 已启用平台: {'、'.join(enabled_names)}")
        # 某个平台 import 失败不再拖垮整包，但**不能静默**：这里明确报出来
        for _mod, _err in sorted(FAILED_IMPORTS.items()):
            print(f"[解析器] 平台 {_mod} 未能加载（已跳过，其它平台不受影响）: {_err}")

    # ---------- 解析入口 ----------
    async def _parse_and_send(self, event: dict, text: str):
        """从消息文本匹配链接并解析发送"""
        self._init_async()
        keyword = ""
        searched = None
        for kw, pat in self.key_pattern_list:
            if kw not in text:
                continue
            m = pat.search(text)
            if m:
                keyword, searched = kw, m
                break
        if searched is None:
            return False

        # 确认命中受支持链接（即将开始下载/解析）→ 通知宿主（如回表情"已开始"）
        if _react_fn is not None:
            try:
                _react_fn(event)
            except Exception as _e:
                print(f"[解析器] 解析开始回调异常: {_e}")

        aev = AstrMessageEvent(event, send_fn=self._send_fn)

        # 链接防抖：命中视为已处理（防止 fallback 旧逻辑导致双重解析）
        link = searched.group(0)
        umo = aev.unified_msg_origin()
        if self.debouncer.hit_link(umo, link):
            print(f"[解析器] 链接防抖: {link}")
            return True

        # 解析
        try:
            parse_res = await self.parser_map[keyword].parse(keyword, searched)
        except SkipParseException as e:
            print(f"[解析器] 按规则跳过：{e}")
            return True
        except Exception as e:
            # 抛给上层：新核心解析失败 → 转旧逻辑（并提示切换）
            raise ParseFallbackError(f"新核心解析失败 [{keyword}]: {e}")

        # 资源防抖
        try:
            resource_id = parse_res.get_resource_id()
            if self.debouncer.hit_resource(umo, resource_id):
                print(f"[解析器] 资源防抖: {resource_id[:8]}")
                return True
        except Exception:
            pass

        # 「在线观看」按钮需要一个链接：解析器没给 result.url 时用命中的原始链接兜底
        try:
            if not getattr(parse_res, "url", None):
                parse_res.url = link
            if parse_res.url and not str(parse_res.url).startswith(("http://", "https://")):
                parse_res.url = "https://" + str(parse_res.url)
        except Exception:
            pass

        # 发送
        try:
            await self.sender.send_parse_result(aev, parse_res)
        except Exception as e:
            print(f"[解析器] 发送失败: {e}")
        return True

    # ---------- B4 直发：只解析+下载，不发卡片 ----------
    async def parse_direct(self, event: dict, text: str):
        """直发（B4）：解析链接并把视频下载到本地，**不发送任何消息**。

        点击「解析视频」按钮后由 video_parser 的直发线程调用；拿到 paths 后
        由宿主（_deliver_pending）用原有的发送逻辑发出（含官方单通道降级）。
        返回：{"ok": bool, "paths": [str], "title": str, "error": str}
        """
        self._init_async()
        keyword = ""
        searched = None
        for kw, pat in self.key_pattern_list:
            if kw not in text:
                continue
            m = pat.search(text)
            if m:
                keyword, searched = kw, m
                break
        if searched is None:
            return {"ok": False, "error": "no_match"}

        try:
            parse_res = await self.parser_map[keyword].parse(keyword, searched)
        except SkipParseException as e:
            print(f"[解析器] 按规则跳过：{e}")
            return {"ok": True, "paths": [], "skipped": True}
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

        from .data import VideoContent

        paths = []
        try:
            for cont in self.sender._iter_contents(parse_res):
                if isinstance(cont, VideoContent):
                    p = await cont.get_path()
                    if p:
                        paths.append(str(p))
        except Exception as e:
            return {"ok": False, "error": f"{type(e).__name__}: {e}",
                    "title": str(getattr(parse_res, "title", "") or "")}
        if not paths:
            # 图文动态等没有视频的结果：直接走普通发送流程（发图 / 合并转发），
            # 不再二次解析（二次解析会重复下载同名文件 → FileNotFound 竞争）。
            try:
                aev = AstrMessageEvent(event, send_fn=self._send_fn)
                await self.sender.send_parse_result(aev, parse_res)
            except Exception as e:
                return {"ok": False, "error": f"{type(e).__name__}: {e}",
                        "title": str(getattr(parse_res, "title", "") or "")}
            return {"ok": True, "paths": [], "sent": True,
                    "title": str(getattr(parse_res, "title", "") or "")}
        return {"ok": True, "paths": paths,
                "title": str(getattr(parse_res, "title", "") or ""),
                "url": str(getattr(parse_res, "url", "") or "")}

    async def handle_event(self, event: dict) -> bool:
        """处理 OneBot 消息事件，返回是否消费"""
        if event.get("post_type") != "message":
            return False

        # 黑名单（统一会话简化）
        umo = f"{event.get('message_type')}:{event.get('group_id') or event.get('user_id')}"
        if umo in self.cfg.blacklist:
            return False

        # 组装文本：raw_message + JSON 卡片 URL
        text = event.get("raw_message", "") or ""
        chain = event.get("message", []) or []
        for seg in chain:
            if seg.get("type") == "json":
                url = extract_json_url(seg.get("data", {}))
                if url:
                    text = url
                    break

        if not text:
            return False

        return await self._parse_and_send(event, text)


# ---------- 解析开始回调（宿主可注入：命中链接、即将开始下载时触发）----------
# 用途：给触发消息回一个"表情回应"之类的即时反馈（下载/去水印要几秒到几十秒）。
# 未注入时行为与以前完全一致。
_react_fn = None


def _setup_react(fn):
    """注入"解析开始"回调：fn(event_dict) —— 在确认命中受支持链接后立即调用"""
    global _react_fn
    _react_fn = fn


# ---------- 同步入口（供非 asyncio 环境调用）----------
_plugin_instance = None
_loop = None
_loop_thread = None


def _start_loop():
    """后台持久事件循环线程：避免每次 asyncio.run 重建 loop 导致 aiohttp session 失效"""
    global _loop
    import threading
    _loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_loop)

    def _run():
        asyncio.set_event_loop(_loop)
        _loop.run_forever()

    t = threading.Thread(target=_run, daemon=True, name="parser_loop")
    t.start()
    return t


def get_plugin(send_fn=None, container_path_fn=None, cache_dir=None, video_config_path=None) -> ParserPlugin:
    global _plugin_instance, _loop_thread
    if _plugin_instance is None:
        if _loop_thread is None:
            _loop_thread = _start_loop()
        # 在持久 loop 中初始化异步组件
        _plugin_instance = ParserPlugin(send_fn=send_fn, container_path_fn=container_path_fn,
                                        cache_dir=cache_dir, video_config_path=video_config_path)
        fut = asyncio.run_coroutine_threadsafe(_plugin_instance._init_async_async(), _loop)
        fut.result(timeout=30)
    else:
        # 更新发送能力（send_fn 每次可能不同——绑定当前事件）
        _plugin_instance._send_fn = send_fn
        _setup_sender(send_fn, container_path_fn)
    return _plugin_instance


# 解析+下载+合并+发送 的总时长上限（秒）。
# ⚠️ 写死 120 的教训（2026-10-10 依星线上）：到 B站 CDN 的单连接速度只有 65 kB/s，
#    28MB 的 1080p 要 7.4 分钟 → 任何 >7MB 的视频都在**精确 120 秒**报「解析失败」。
#    宿主通过 set_parse_timeout() 按配置调整（见 video_parser.py 的 parse_timeout）。
_PARSE_TIMEOUT: int = 120


def set_parallel_connections(n) -> None:
    """按宿主配置设置分段下载并发段数（1 = 关闭；转给下载器）"""
    from .download import set_parallel_connections as _set

    _set(n)


def set_parse_timeout(seconds) -> None:
    """按宿主配置设置"解析+下载+合并+发送"的总时长上限"""
    global _PARSE_TIMEOUT
    try:
        sec = int(seconds)
    except (TypeError, ValueError):
        return
    if sec >= 10:
        _PARSE_TIMEOUT = sec


def handle_event_sync(event: dict, send_fn=None, container_path_fn=None, cache_dir=None):
    """同步包装：供 video_parser.py 的 handle() 调用。
    返回：True=已消费；False=未匹配；'fallback'=解析失败需转旧逻辑"""
    # 绑定当前事件：send_fn(segs) 使用传入的 event
    bound_send = (lambda segs: send_fn(event, segs)) if send_fn else None
    plugin = get_plugin(send_fn=bound_send, container_path_fn=container_path_fn, cache_dir=cache_dir)
    fut = asyncio.run_coroutine_threadsafe(plugin.handle_event(event), _loop)
    try:
        return fut.result(timeout=_PARSE_TIMEOUT)
    except TimeoutError:
        # 注意：超时**不会**取消后台任务（下载/合并可能仍在继续）——所以现象常常是
        # "群里先报解析失败，过一会儿视频又发出来了"。这里必须把原因说清楚。
        print(f"[解析器] 解析超时：{_PARSE_TIMEOUT}s 内未完成"
              f"（视频过大或到 CDN 的速度过慢；可在插件配置里调大 parse_timeout）")
        return "fallback"
    except ParseFallbackError as e:
        print(f"[解析器] {e}")
        return "fallback"
    except Exception as e:
        print(f"[解析器] 处理异常: {e}")
        return "fallback"


def parse_direct_sync(event: dict, send_fn=None, container_path_fn=None, cache_dir=None) -> dict:
    """B4 直发同步包装：解析 event['raw_message'] 里的链接并下载，**不发送**。

    返回 {"ok": bool, "paths": [...], "title": "...", "error": "..."}；
    宿主拿到 paths 后自己走原有发送逻辑（_deliver_pending）。
    """
    bound_send = (lambda segs: send_fn(event, segs)) if send_fn else None
    plugin = get_plugin(send_fn=bound_send, container_path_fn=container_path_fn, cache_dir=cache_dir)
    fut = asyncio.run_coroutine_threadsafe(
        plugin.parse_direct(event, event.get("raw_message", "") or ""), _loop)
    try:
        return fut.result(timeout=_PARSE_TIMEOUT)
    except TimeoutError:
        print(f"[解析器] 直发解析超时：{_PARSE_TIMEOUT}s 内未完成")
        return {"ok": False, "error": "timeout"}
    except Exception as e:
        print(f"[解析器] 直发解析异常: {e}")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
