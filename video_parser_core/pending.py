"""视频解析卡片「在线观看」的待发送缓存。

卡片只发标题/封面/按钮，视频等用户点按钮（官方指令按钮）后再由普通机器人发出。

时效：默认 **10 分钟**内**同群任何人都可以点、而且可以反复点**（每点一次重发一次），
到点才过期——不是一次性 token（用户 2026-12-01 要求）。

**落盘**：登记内容会写进 `<实例>/data/pending_videos.json`，重启进程不会丢
（2026-12-01：之前只在内存里，改代码重启一次，旧卡片按钮就全失效）。
TTL 可用环境变量 `WATCH_TOKEN_TTL` 或 config.json 的 `WATCH_TOKEN_TTL` 覆盖（秒）。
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


TTL = _ttl()
_lock = threading.Lock()
_items: dict[str, dict] = {}

# <实例>/plugins/video_parser_core/pending.py → <实例>/data/pending_videos.json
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
                if now - float(v.get("ts") or 0) <= TTL and v.get("paths"):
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
            if now - v["ts"] > TTL:
                _items.pop(k, None)
        _items[token] = {"paths": [str(p) for p in paths if p],
                         "group": str(group_id or ""), "title": title,
                         "url": str(url or ""), "ts": now}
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
        if now - item["ts"] > TTL:
            _items.pop(key, None)
            expired = True
            item = None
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
        return {"known": True, "age": int(time.time() - float(item.get("ts") or 0)),
                "group": item.get("group") or "",
                "paths": len(item.get("paths") or [])}


_load()
