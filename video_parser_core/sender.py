# sender.py — NapCat 适配版消息发送器
# 保留原版发送策略（light/heavy 分组、阈值合并转发、失败回退文本），
# 将 AstrBot 组件转换为 OneBot CQ 消息段后经 WebSocket 发送。

import re
import time
from itertools import chain
from pathlib import Path

_TAG_RE = re.compile(r"[#＃][^\s#＃]+")


def _callback_buttons() -> bool:
    """是否用「回调按钮」（type=1）。读实例 config.json 的 QQ_CALLBACK_BUTTONS。"""
    try:
        from utils.config import get_config
        return bool(get_config("QQ_CALLBACK_BUTTONS", False))
    except Exception:
        return False


def split_tags(text: str):
    """把正文里的 #标签 摘出来：返回（去掉标签的正文, [标签…]）。

    抖音/推特的「标题」其实就是正文，标签是正文的一部分。markdown 卡片里标签要
    单独一行、比主标题小，所以先摘出来（用户 2026-12-01 反馈）。
    """
    text = text or ""
    tags = []

    def _take(m):
        t = m.group(0)
        if t not in tags:
            tags.append(t)
        return " "

    clean = " ".join(_TAG_RE.sub(_take, text).split())
    return clean, tags

from astrbot.api import logger
from astrbot.core.message.components import (
    BaseMessageComponent,
    File,
    Image,
    Node,
    Nodes,
    Plain,
    Record,
    Video,
)

from .config import PluginConfig
from .data import (
    AudioContent,
    DynamicContent,
    FileContent,
    GraphicsContent,
    ImageContent,
    ParseResult,
    SendGroup,
    TextContent,
    VideoContent,
)
from .exception import (
    DownloadException,
    DownloadLimitException,
    DurationLimitException,
    SizeLimitException,
    ZeroSizeException,
)
from .render import Renderer
from . import pending

# 导入我们的 NapCat 发送工具（由主入口注入）
_ws_send = None
_container_path_fn = None


def _setup_sender(send_fn, container_path_fn=None):
    """主入口注入发送能力"""
    global _ws_send, _container_path_fn
    _ws_send = send_fn
    _container_path_fn = container_path_fn


def _to_container_path(path: Path) -> str:
    """宿主机路径 → NapCat 容器内路径（若注入转换函数）"""
    if _container_path_fn:
        cp = _container_path_fn(str(path))
        if cp:
            return cp
    return str(path)


def _seg_to_cq(seg: BaseMessageComponent) -> dict:
    """消息组件 → OneBot CQ 段"""
    if isinstance(seg, Plain):
        return {"type": "text", "data": {"text": seg.text}}
    if isinstance(seg, Image):
        return {"type": "image", "data": {"file": _to_container_path(Path(seg.path or seg.file))}}
    if isinstance(seg, Video):
        return {"type": "video", "data": {"file": _to_container_path(Path(seg.path or seg.file))}}
    if isinstance(seg, Record):
        return {"type": "record", "data": {"file": _to_container_path(Path(seg.path or seg.file))}}
    if isinstance(seg, File):
        return {"type": "file", "data": {"file": _to_container_path(Path(seg.file)), "name": seg.name}}
    if isinstance(seg, Node):
        content = [_seg_to_cq(c) for c in (seg.content or [])]
        return {"type": "node", "data": {"uin": seg.uin, "name": seg.name, "content": content}}
    if isinstance(seg, Nodes):
        nodes = []
        for node in seg.nodes:
            if isinstance(node, Node):
                content = [_seg_to_cq(c) for c in (node.content or [])]
                nodes.append({"type": "node", "data": {"uin": node.uin, "name": node.name, "content": content}})
        data = {"messages": nodes}
        # 自定义外显 news（NapCat ForwardMsgBuilder 支持，控制合并转发卡片每行文字）
        if getattr(seg, "news", None):
            data["news"] = seg.news
        return {"type": "forward", "data": data}
    # 兜底
    try:
        return seg.to_cq()
    except Exception:
        return {"type": "text", "data": {"text": str(seg)}}


def segs_to_cq(segs: list) -> list[dict]:
    """消息组件列表 → CQ 段列表；已经是 dict 的段（如 markdown 卡）原样透传。"""
    out = []
    for seg in segs:
        if isinstance(seg, dict):
            out.append(seg)
        elif isinstance(seg, Nodes):
            out.append(_seg_to_cq(seg))
        elif isinstance(seg, list):
            out.extend(segs_to_cq(seg))
        else:
            out.append(_seg_to_cq(seg))
    return out


class MessageSender:
    """消息发送器（NapCat 适配版，保留原版策略）"""

    def __init__(self, config: PluginConfig, renderer: Renderer):
        self.cfg = config
        self.renderer = renderer

    def _to_file_uri(self, path: Path) -> str:
        if not path.is_absolute():
            path = path.resolve()
        return path.as_uri()

    @staticmethod
    def _image_from_path(path: Path) -> Image:
        return Image.fromFileSystem(str(path))

    @staticmethod
    def _video_from_path(path: Path) -> Video:
        return Video.fromFileSystem(str(path))

    @staticmethod
    def _record_from_path(path: Path) -> Record:
        return Record.fromFileSystem(str(path))

    @staticmethod
    def _iter_contents(result: ParseResult):
        return chain(result.contents, result.repost.contents if result.repost else ())

    def _build_send_plan(self, result, contents=None, *, force_merge_override=None, render_card_override=None) -> dict:
        light, heavy = [], []
        iterable = contents if contents is not None else self._iter_contents(result)
        for cont in iterable:
            if isinstance(cont, (ImageContent, GraphicsContent, TextContent)):
                light.append(cont)
            elif isinstance(cont, (VideoContent, AudioContent, FileContent, DynamicContent)):
                heavy.append(cont)
            else:
                light.append(cont)

        # 视频+图文混合（如抖音实况图）：视频直发为主体，图片单独合并转发，
        # 避免把所有内容塞进一条 forward 导致图片以合并形式发送、视频丢失主体地位
        has_video = any(isinstance(c, VideoContent) for c in heavy)
        has_images = bool(light)
        split_media = has_video and has_images

        is_single_heavy = len(heavy) == 1 and not light
        render_card = is_single_heavy and self.cfg.single_heavy_render_card
        if render_card_override is not None:
            render_card = render_card_override
        seg_count = len(light) + len(heavy) + (1 if render_card else 0)

        # 有图片（图文/实况图）时总是合并转发：外显 3 行 news 卡片（平台/@作者/简介）；
        # 纯单视频保持普通消息直发（视频+文字）
        # 推特平台：所有解析（含单视频）都合并转发，外显 3 行卡片
        is_twitter = bool(
            result.platform and result.platform.name == "twitter"
        )
        force_merge = (
            seg_count >= self.cfg.forward_threshold or has_images or is_twitter
        )
        if force_merge_override is not None:
            force_merge = force_merge_override

        return {
            "light": light,
            "heavy": heavy,
            "render_card": render_card,
            "preview_card": render_card and not force_merge,
            "force_merge": force_merge,
            # 视频+图片混合：视频直发，图片拆分为独立合并转发（不占用主消息段数）
            "split_media": split_media,
        }

    async def _send_preview_card(self, event, result, plan):
        if not plan["preview_card"]:
            return
        if image_path := await self.renderer.render_card(result):
            await event.send(event.chain_result([self._image_from_path(image_path)]))

    async def _build_segments(self, result, plan, only=None) -> list[BaseMessageComponent]:
        """构建消息段；only='light'/'heavy' 时只构建对应分组（用于视频+图片分流）"""
        segs = []
        if plan["render_card"] and plan["force_merge"] and only is None:
            if image_path := await self.renderer.render_card(result):
                segs.append(self._image_from_path(image_path))

        if only in (None, 'light'):
            for cont in plan["light"]:
                if isinstance(cont, TextContent):
                    if cont.text:
                        segs.append(Plain(cont.text))
                    continue
                try:
                    path: Path = await cont.get_path()
                except (DownloadLimitException, ZeroSizeException):
                    continue
                except DownloadException:
                    if self.cfg.show_download_fail_tip:
                        segs.append(Plain("此项媒体下载失败"))
                    continue
                if isinstance(cont, ImageContent):
                    segs.append(self._image_from_path(path))
                elif isinstance(cont, GraphicsContent):
                    segs.append(self._image_from_path(path))
                    if cont.text:
                        segs.append(Plain(cont.text))
                    if cont.alt:
                        segs.append(Plain(cont.alt))

        if only in (None, 'heavy'):
            for cont in plan["heavy"]:
                try:
                    path: Path = await cont.get_path()
                except (SizeLimitException, DurationLimitException) as exc:
                    if self.cfg.show_download_fail_tip:
                        message = "此项媒体超过时长限制" if isinstance(exc, DurationLimitException) else "此项媒体超过大小限制"
                        segs.append(Plain(message))
                    continue
                except DownloadException:
                    if self.cfg.show_download_fail_tip:
                        segs.append(Plain("此项媒体下载失败"))
                    continue
                if isinstance(cont, (VideoContent, DynamicContent)):
                    segs.append(self._video_from_path(path))
                elif isinstance(cont, AudioContent):
                    segs.append(File(name=path.name, file=self._to_file_uri(path)) if self.cfg.audio_to_file else self._record_from_path(path))
                elif isinstance(cont, FileContent):
                    segs.append(File(name=path.name, file=self._to_file_uri(path)))

        return segs

    def _merge_segments_if_needed(self, event, segs, force_merge, result=None):
        """合并转发：按类型分组节点（视频/音频/文件节点 + 图片/文字节点）+ 自定义 news。

        实测（NapCat ForwardMsgBuilder）：
        - API 的 news 参数直接决定合并转发卡片外显每一行文字；点开显示节点实际内容；
        - QQ 单条消息不支持「视频+图片」混合，同节点只渲染第一个媒体，
          因此视频/音频/文件与图片必须分节点；图片可多张同节点（外显固定 1 行）。
        """
        if not force_merge or not segs:
            return segs
        nodes = Nodes([])
        self_id = event.get_self_id()
        # 点开合并转发的头像 = 触发者（请求解析的用户）QQ 头像：
        # NapCat 按 node 的 uin 从 q.qlogo.cn 拉头像，uin 设触发者 QQ 即显示其头像
        trigger_uin = ""
        try:
            trigger_uin = str(event.event.get("user_id") or "")
        except Exception:
            pass
        node_uin = trigger_uin or self_id
        # 发送者名称 = 作者用户名（显示名优先，其次账号/昵称）：
        # 点开合并转发后每条节点显示为作者身份（外显 news 不受影响）
        node_name = "视频解析"
        if result is not None and result.author:
            try:
                nm = result.author.description or result.author.name
                if nm:
                    node_name = nm
            except Exception:
                pass
        # 重媒体（视频/音频/文件）与轻媒体（图片/文字）分节点
        heavy = [s for s in segs if isinstance(s, (Video, Record, File))]
        light = [s for s in segs if isinstance(s, (Image, Plain))]
        if heavy:
            nodes.nodes.append(Node(uin=node_uin, name=node_name, content=heavy))
        if light:
            nodes.nodes.append(Node(uin=node_uin, name=node_name, content=light))
        # 帖子信息文字节点：author.description 存显示名（用户名）且 ≠ 账号时，
        # 点开合并转发可见完整「用户名(账号) + 正文」（外显 news 不受影响）
        info_lines = []
        if result is not None:
            try:
                if (
                    result.author
                    and result.author.description
                    and result.author.description != result.author.name
                ):
                    info_lines.append(
                        f"{result.author.description} (@{result.author.name})"
                    )
                    body = (result.title or result.text or "").strip()
                    if body:
                        info_lines.append(body)
            except Exception:
                pass
        if info_lines:
            nodes.nodes.insert(
                0,
                Node(
                    uin=node_uin,
                    name="帖子信息",
                    content=[Plain("\n".join(info_lines))],
                ),
            )
        # 卡片外显 news：平台 / @作者 / 简介
        news = []
        if result is not None:
            try:
                if result.platform and result.platform.display_name:
                    news.append({"text": result.platform.display_name})
                if result.author and result.author.name:
                    news.append({"text": f"@{result.author.name}"})
                if result.title:
                    news.append({"text": result.title[:30]})
            except Exception:
                pass
        if not news:
            news = [{"text": "视频解析"}]
        nodes.news = news
        return [nodes]

    @staticmethod
    def _build_text_fallback(result):
        lines = []
        if result.header:
            lines.append(result.header)
        if result.text:
            lines.append(result.text)
        elif result.extra.get("info"):
            lines.append(str(result.extra["info"]))
        text = "\n".join(line for line in lines if line).strip()
        return [Plain(text)] if text else []

    def _resolve_groups(self, result):
        if result.send_groups:
            return result.send_groups
        return [SendGroup(contents=list(MessageSender._iter_contents(result)))]

    @staticmethod
    def _publish_cover(url: str, local_path: str = "") -> str:
        """把公网封面下载后转成 720px JPEG 放到面板静态目录，返回自家公网 URL。

        为什么不直接嵌原图：抖音等 CDN 有防盗链/有效期，官方拉不到就显示 alt 文本；
        qqbot-media:// 又会过期。放自己面板域名下最稳（同机、无外链依赖）。
        """
        try:
            import hashlib
            import os
            import requests
            from PIL import Image
            from io import BytesIO
            from utils.config import get_config

            data = b""
            last_err = None
            for _try in range(2):
                try:
                    resp = requests.get(str(url), timeout=20, headers={
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
                        "Referer": "https://www.douyin.com/",
                    })
                    resp.raise_for_status()
                    data = resp.content
                    break
                except Exception as e:
                    last_err = e
            if not data:
                # 抖音 CDN 偶尔超时/防盗链：退回解析器已下载到本地的封面
                if local_path:
                    try:
                        with open(local_path, "rb") as f:
                            data = f.read()
                    except Exception:
                        data = b""
            if not data:
                raise last_err or RuntimeError("封面下载为空")
            # 封面**先落到面板自己的公网图床**：同机、无外链依赖、不过期。
            # 官方素材（upload_markdown_image → qqbot-media://…）会过期，手机上会显示「资源过期」，
            # 所以只当作图床不可用时的兜底（用户 2026-12-01 反馈）。
            digest = hashlib.md5(data).hexdigest()[:16]
            root = os.path.dirname(os.path.dirname(os.path.dirname(
                os.path.dirname(os.path.abspath(__file__)))))
            outdir = os.path.join(root, "web", "panel", "covers")
            panel_ok = False
            w = h = 0
            try:
                os.makedirs(outdir, exist_ok=True)
                try:
                    os.chmod(outdir, 0o755)
                except Exception:
                    pass
                out = os.path.join(outdir, digest + ".jpg")
                if not os.path.isfile(out):
                    im = Image.open(BytesIO(data)).convert("RGB")
                    im.thumbnail((540, 540))     # 封面够看即可，别传几 MB 原图
                    w, h = im.size
                    im.save(out, "JPEG", quality=80, optimize=True)
                    try:
                        os.chmod(out, 0o644)
                    except Exception:
                        pass
                if not (w and h):
                    try:
                        im = Image.open(out)
                        w, h = im.size
                    except Exception:
                        pass
                now = time.time()
                for name in os.listdir(outdir):
                    fp = os.path.join(outdir, name)
                    try:
                        if now - os.path.getmtime(fp) > 7 * 86400:
                            os.remove(fp)
                    except Exception:
                        pass
                panel_ok = bool(w and h)
            except Exception as e:
                logger.warning(f"封面写面板图床失败，改用官方素材：{e}")

            if panel_ok:
                # 统一用**压缩后的面板图床**（540px JPEG q80，几十到一百多 KB），
                # 不再嵌抖音原图（几 MB，还带签名会过期）
                base = str(get_config("PANEL_PUBLIC_URL", "") or "https://bot.bdlxx.com").rstrip("/")
                return f"{base}/panel/covers/{digest}.jpg", int(w), int(h)

            # 兜底：官方素材（有有效期，卡片旧了会显示「资源过期」）
            try:
                im0 = Image.open(BytesIO(data))
                w0, h0 = im0.size
                from utils.api import upload_markdown_image
                ref = upload_markdown_image(data)
                if ref:
                    return ref, int(w0), int(h0)
            except Exception as e:
                logger.warning(f"官方素材上传失败：{e}")
            return "", 0, 0
        except Exception as e:
            logger.warning(f"封面转存失败：{e}")
            return "", 0, 0

    async def _prepare_pending(self, token: str, videos) -> None:
        """后台把视频落盘，就绪后回填 pending 路径（卡片不等它）。"""
        paths = []
        try:
            for c in videos:
                p = await c.get_path()
                if p:
                    paths.append(str(p))
        except Exception as e:
            logger.warning(f"视频准备失败（token={token}）：{e}")
        if paths:
            pending.set_paths(token, paths)
            logger.info(f"卡片视频已就绪 token={token}（{len(paths)} 个文件）")
        else:
            logger.warning(f"卡片视频未就绪 token={token}：下载失败，点按钮会提示重试")

    @staticmethod
    def _cover_url(result) -> str:
        try:
            for c in MessageSender._iter_contents(result):
                u = str(getattr(c, "cover_url", "") or "")
                if u.startswith(("http://", "https://")):
                    return u
        except Exception:
            pass
        return ""

    async def _build_markdown_card(self, event, result):
        """视频解析的官方 Markdown 卡（标题/作者/时长/平台/封面/简介 + 「在线观看」按钮）。

        只在装了投递器（双接入）时返回；NapCat-only 实例返回 None，保持原发送方式。
        封面是本地文件：先上传到官方素材库拿 `qqbot-media://` 引用再内嵌。
        """
        try:
            from utils.api import (has_send_router, upload_media, prefer_transport,
                                   official_bound)
        except Exception:
            return None
        if not has_send_router() or result is None or not result.title:
            return None
        # 只有「这条消息来自官方接入」的群才发 markdown 卡片。
        # 没有官方机器人的群（事件来自 NapCat）必须走原来的自动发视频逻辑，
        # 否则卡片会尝试从官方账号发到一个官方不在的群 → 发送失败 → 插件报解析失败。
        raw = getattr(event, "event", {}) or {}
        if not official_bound(raw) or prefer_transport(raw) != "official":
            return None
        videos = [c for c in self._iter_contents(result) if isinstance(c, VideoContent)]
        if not videos:
            return None
        try:
            group_id = str((getattr(event, "event", {}) or {}).get("group_id") or "")
        except Exception:
            group_id = ""
        # 先登记 token（路径留空），**卡片立刻发**；视频在后台下载，就绪后回填路径。
        # 以前这里是 await 视频落盘再发卡片：实测 11.6MB 的抖音视频下载用了 500 秒，
        # 卡片跟着被拖到 8 分钟后才出现（用户 2026-12-01 反馈"有官方账号的卡片都没发出来"）。
        token = pending.put([], group_id=group_id, title=str(result.title or ""),
                            url=str(getattr(result, "url", "") or ""))
        try:
            import asyncio
            asyncio.ensure_future(self._prepare_pending(token, videos))
        except Exception as e:
            logger.warning(f"视频后台准备启动失败：{e}")
        # 封面优先用解析结果里的公网 URL（不会过期）；拿不到就宁可不带图，
        # 也不上传临时素材（qqbot-media:// 很快过期，手机上会显示「资源过期」）。
        cover_ref = ""
        cover_w = cover_h = 0
        cover_url = self._cover_url(result)
        cover_path = ""
        if cover_url:
            try:
                for c in MessageSender._iter_contents(result):
                    if getattr(c, "cover", None) is not None and hasattr(c, "get_cover_path"):
                        p = await c.get_cover_path()
                        if p:
                            cover_path = str(p)
                            break
            except Exception as e:
                logger.warning(f"本地封面获取失败：{e}")
            cover_ref, cover_w, cover_h = self._publish_cover(cover_url, cover_path)
        meta = []
        if result.author and result.author.name:
            meta.append(f"@{result.author.name}")
        try:
            dur = videos[0].display_duration.replace("时长:", "").strip()
            if dur:
                meta.append(dur)
        except Exception:
            pass
        if result.platform and result.platform.display_name:
            meta.append(result.platform.display_name)
        # 标题别用 H1：太大、占地方。正文里的 #标签 单独一行、比标题小，
        # 不能和主标题混在一行（用户 2026-12-01 反馈）。
        title_text, tags = split_tags(str(result.title or ""))
        head = title_text[:50] + ("…" if len(title_text) > 50 else "")
        lines = [f"### {head or '视频'}"]
        if tags:
            # 标签跟「@作者 · 时长 · 平台」同一档（引用块），比标题小一号。
            # 行首不能是 #：官方渲染器会把 "> #知更鸟" 当成标题（实测标签和标题一样大），
            # 所以前面垫「标签：」两个字，既避开标题语法又不影响标签本身的 # 前缀。
            lines.append("> 标签：" + " ".join(tags[:6]))
        if meta:
            lines.append("> " + " · ".join(meta))
        if cover_ref and cover_w and cover_h:
            # 官方 markdown 图片必须带尺寸标签；按原图比例给尺寸，竖屏不会被压扁
            logger.info(f"卡片封面：{str(cover_ref)[:100]} ({cover_w}x{cover_h})")
            lines.append(f"![封面 #{cover_w}px #{cover_h}px]({cover_ref})")
        desc = split_tags(" ".join((result.text or "").split()))[0]
        if desc and desc != title_text:
            # 简介也走引用块：跟作者/时长同一档，正文大小太占地方
            lines.append("> " + desc[:90])
        # 提示也用引用块（小字号）：正文大小会占两行（用户 2026-12-01 反馈）
        lines.append("> 点下方「在线观看」后按发送，即可收到视频")
        # 「在线观看」= 指令按钮：点了自动 @机器人 并发送「看视频 <token>」，
        # 由 video_parser 收到后用普通机器人（NapCat）把视频发出来；不点就不发。
        # 按钮有两种：
        #   type=2 指令按钮：点了往群里发一条「@机器人 看视频 <token>」，由消息链路补发视频；
        #   type=1 回调按钮：点了平台推 INTERACTION_CREATE，直接回调按钮数据、群里不刷消息。
        # 后者要机器人有 INTERACTION(1<<26) 权限，且 QQ_INTENTS 里要包含该 intent，
        # 所以用配置 QQ_CALLBACK_BUTTONS 控制，默认仍是稳定的指令按钮。
        action = ({"type": 1, "data": f"watch:{token}"}
                  if _callback_buttons() else
                  {"type": 2, "data": f"看视频 {token}", "enter": True})
        action["permission"] = {"type": 2}
        # 按钮 id 必须**每张卡片都不同**：之前所有卡片都用 id="watch"，
        # 客户端会把同 id 按钮的回调数据按旧值回填，点新卡片却发出旧卡片的 token
        # （2026-12-01 实测：21:01 的新卡片，点出来的是 20:31 那张卡的 token）。
        keyboard = {"content": {"rows": [{"buttons": [{
            "id": f"watch_{token}",
            "render_data": {"label": "在线观看", "style": 1},
            "action": action,
        }]}]}}
        return {"type": "markdown",
                "data": {"content": "\n\n".join(lines), "keyboard": keyboard}}

    async def _send_group(self, event, result, group) -> bool:
        plan = self._build_send_plan(
            result, group.contents,
            force_merge_override=group.force_merge,
            render_card_override=group.render_card,
        )
        await self._send_preview_card(event, result, plan)

        # 视频+图片混合（实况图/图文带视频）：单条合并转发，视频在前、图片在后
        # （与旧逻辑一致：聊天记录卡片上方视频、下方图片）
        if plan.get("split_media"):
            heavy_segs = await self._build_segments(result, plan, only='heavy')
            light_segs = await self._build_segments(result, plan, only='light')
            card = await self._build_markdown_card(event, result)
            sent_ok = False
            if card:
                try:
                    await event.send(event.chain_result([card]))
                    sent_ok = True
                except Exception as e:
                    logger.error(f"发送 markdown 卡片失败： error={e}")
                # 视频已进 pending，等用户点按钮再发；这里只发图片/文字
                if light_segs:
                    try:
                        await event.send(event.chain_result(light_segs))
                    except Exception as e:
                        logger.error(f"发送图片失败： error={e}")
                return sent_ok
            all_segs = heavy_segs + light_segs
            if all_segs:
                all_segs = self._merge_segments_if_needed(event, all_segs, True, result)
                try:
                    await event.send(event.chain_result(all_segs))
                    sent_ok = True
                except Exception as e:
                    logger.error(f"发送混合内容失败： error={e}")
            return sent_ok

        segs = await self._build_segments(result, plan)
        card = await self._build_markdown_card(event, result)
        if card:
            cover_url = self._cover_url(result)
        if card:
            # 视频交给按钮按需发送；其余段（文字/图片）照常
            segs = [s for s in segs if not isinstance(s, Video)]
        segs = self._merge_segments_if_needed(event, segs, plan["force_merge"], result)
        card_sent = False
        if card:
            try:
                await event.send(event.chain_result([card]))
                card_sent = True
            except Exception as e:
                logger.error(f"发送 markdown 卡片失败： error={e}")

        if not segs:
            return card_sent
        try:
            await event.send(event.chain_result(segs))
            return True
        except Exception as e:
            logger.error(f"发送解析结果失败： error={e}")
            return False

    async def send_parse_result(self, event, result):
        groups = self._resolve_groups(result)
        sent = False
        for group in groups:
            sent = await self._send_group(event, result, group) or sent

        if not sent:
            segs = self._build_text_fallback(result)
            if not segs:
                logger.warning("发送结果为空，不执行发送")
                return
            try:
                await event.send(event.chain_result(segs))
            except Exception as e:
                logger.error(f"发送解析结果失败： error={e}")
