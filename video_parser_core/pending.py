"""视频解析卡片「在线观看」的待发送缓存。

卡片只发标题/封面/按钮，视频等用户点按钮（官方指令按钮）后再由普通机器人发出。

时效：默认 **10 分钟**内**同群任何人都可以点、而且可以反复点**（每点一次重发一次），
到点才过期——不是一次性 token（用户 2026-12-01 要求）。

**落盘**：登记内容会写进 `<实例>/data/pending_videos.json`，重启进程不会丢
（2026-12-01：之前只在内存里，改代码重启一次，旧卡片按钮就全失效）。
TTL 可用环境变量 `WATCH_TOKEN_TTL` 或 config.json 的 `WATCH_TOKEN_TTL` 覆盖（秒）。

2026-12-23（B4）：新增 `kind="url"` 条目（B站推送卡片上的「解析视频」按钮）：
  - `put_url(url, group_id=..., title=...)` 登记「待解析」的 URL（paths 先空着）；
  - 有效期 **24 小时**（`WATCH_URL_TTL` 可覆盖），因为推送卡片可能过很久才被点；
  - 群绑定：`get(..., group_id=...)` 时群不符返回 None（别的群点不到）；
  - 点按钮 → 解析下载 → `set_paths(token, paths)` 回填（之后与「待发视频」一样可反复点）。
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time


def _ttl() -> int:
    try:
        from utils.config import get_config
        v = int(get_config("WATCH_TOKEN_TTL", 0) or 0)
        if v > 0:
            return v
    except Exception:
        pass
    try:
        v = int(os.environ.get("WATCH_TOKEN_TTL", "0") or 0)
        if v > 0:
            return v
    except Exception:
        pass
    return 600


def _url_ttl() -> int:
    """URL 待解析 token 的有效期（B4，默认 24 小时）。"""
    try:
        from utils.config import get_config
        v = int(get_config("WATCH_URL_TTL", 0) or 0)
        if v > 0:
            return v
    except Exception:
        pass
    try:
        v = int(os.environ.get("WATCH_URL_TTL", "0") or 0)
        if v > 0:
            return v
    except Exception:
        pass
    return 24 * 3600


TTL = _ttl()
URL_TTL = _url_ttl()
_lock = threading.Lock()
_items: dict[str, dict] = {}


def _item_ttl(item: dict) -> int:
    """按条目类型取有效期（URL 待解析 24h / 待发视频 10 分钟）。"""
    return URL_TTL if str((item or {}).get("kind") or "") == "url" else TTL

# 落盘路径：按当前账号的 data_dir（单进程多账号 → accounts/<QQ>/data/pending_videos.json；
# 每账号一份模块实例，若再共用一个文件，_items 内存互不可见 → 后保存的会把别的账号新登记的 token 覆盖掉）。
# 旧单实例 / 无账号上下文（测试）→ 沿旧规则 <实例>/data/pending_videos.json。
try:
    from utils.paths import data_dir as _acct_data_dir
    _DATA = os.path.join(_acct_data_dir(), "pending_videos.json")
except Exception:
    _DATA = os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        "data", "pending_videos.json")


def _load() -> None:
    """启动时把上次没发完的登记读回来（只留没过期的）。"""
    try:
        with open(_DATA, encoding="utf-8") as f:
            raw = json.load(f) or {}
    except Exception:
        return
    now = time.time()
    with _lock:
        for k, v in (raw.get("items") or {}).items():
            if not isinstance(v, dict):
                continue
            try:
                v.setdefault("kind", "video")
                keep = now - float(v.get("ts") or 0) <= _item_ttl(v)
                if keep and (v.get("paths") or v.get("kind") == "url"):
                    _items[str(k)] = v
            except Exception:
                continue


def _save() -> None:
    try:
        os.makedirs(os.path.dirname(_DATA), exist_ok=True)
        tmp = _DATA + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"items": _items}, f, ensure_ascii=False)
        os.replace(tmp, _DATA)
        try:
            os.chmod(_DATA, 0o644)
        except Exception:
            pass
    except Exception:
        pass


def put(paths: list[str], *, group_id: str = "", title: str = "", url: str = "") -> str:
    token = secrets.token_urlsafe(5)[:8]
    now = time.time()
    with _lock:
        # 顺手清过期项，避免无限增长
        for k, v in list(_items.items()):
            if now - float(v.get("ts") or 0) > _item_ttl(v):
                _items.pop(k, None)
        _items[token] = {"paths": [str(p) for p in paths if p],
                         "group": str(group_id or ""), "title": title,
                         "url": str(url or ""), "ts": now, "kind": "video"}
    _save()
    return token


def put_url(url: str, *, group_id: str = "", title: str = "") -> str:
    """登记一个「待解析」的 URL（B4：B站推送卡片上的「解析视频」按钮）。

    与「待发视频」共用同一份落盘文件，但 kind="url"、TTL 24h、按群绑定；
    点按钮后由 video_parser 直发解析，下载完成再 set_paths 回填。
    """
    token = secrets.token_urlsafe(5)[:8]
    now = time.time()
    with _lock:
        for k, v in list(_items.items()):
            if now - float(v.get("ts") or 0) > _item_ttl(v):
                _items.pop(k, None)
        _items[token] = {"paths": [], "group": str(group_id or ""),
                         "title": str(title or ""), "url": str(url or ""),
                         "ts": now, "kind": "url"}
    _save()
    return token


def set_paths(token: str, paths: list[str]) -> None:
    """后台下载完成后回填路径（并把计时起点刷新为"就绪时刻"）。

    卡片现在不等视频下载完就先发出去（实测 11.6MB 的抖音视频下载要 500 秒，
    以前会把卡片一起拖到几分钟后才出现）。
    """
    key = str(token or "")
    rows = [str(p) for p in (paths or []) if p]
    if not rows:
        return
    with _lock:
        item = _items.get(key)
        if not item:
            return
        item["paths"] = rows
        item["ts"] = time.time()
    _save()


def get(token: str, *, group_id: str = "") -> dict | None:
    """取缓存项，**不删除**：TTL 内同一个 token 可以被反复取用（每次点按钮都重发）。

    只有超过 TTL 才清除并返回 None。
    """
    key = str(token or "")
    now = time.time()
    expired = False
    with _lock:
        item = _items.get(key)
        if not item:
            return None
        if now - float(item.get("ts") or 0) > _item_ttl(item):
            _items.pop(key, None)
            expired = True
            item = None
        elif (str(item.get("kind") or "") == "url" and item.get("group")
              and group_id and str(item["group"]) != str(group_id)):
            # URL 待解析 token 按群绑定：别的群拿到 token 也点不了
            return None
    if expired:
        _save()
        return None
    return dict(item)


def meta(token: str) -> dict:
    """排错用：这个 token 认不认识、登记了多久（不返回文件路径）。"""
    with _lock:
        item = _items.get(str(token or ""))
        if not item:
            return {"known": False}
        return {"known": True, "kind": str(item.get("kind") or "video"),
                "age": int(time.time() - float(item.get("ts") or 0)),
                "group": item.get("group") or "",
                "paths": len(item.get("paths") or [])}


_load()
