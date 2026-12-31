# -*- coding: utf-8 -*-
"""事件解析与权限判定（A-1 阶段 6）：extract_* / is_at_me / 回复判定 / 权限 / 名片解析 / split_msg。

状态从 .state._STATE 读；会话键走 .session；昵称走 .memory；配置/HTTP 走 utils。
"""
import re
import threading
import time

from utils.api import send_message, http_get
from utils.config import get_config

from . import memory as _memory
from . import session as _session
from .state import _STATE


def is_master(event):
    """检查是否是主人：ID 一律按字符串比较（纯官方 openid 不能 int）。"""
    user_id = str(event.get("user_id", "") or "").strip()
    master_list = get_config("MASTER_QQ", [])
    if not isinstance(master_list, list):
        master_list = [master_list]
    master_ids = {str(m).strip() for m in master_list if str(m).strip()}
    return user_id in master_ids


def _admin_qqs():
    """全插件通用的管理员（面板「设置」→ 管理员 QQ → config.json 的 ADMIN_QQ）"""
    try:
        raw = get_config("ADMIN_QQ", []) or []
    except Exception:
        raw = []
    if not isinstance(raw, (list, tuple, set)):
        raw = [raw]
    return {str(x).strip() for x in raw if str(x).strip()}


def is_admin(event):
    return str(event.get("user_id", "")).strip() in _admin_qqs()


def is_privileged(event):
    """主人或管理员（伪人插件没有主人专属指令）"""
    return is_master(event) or is_admin(event)


def _fetch_group_admins(gid):
    """后台拉群成员列表写缓存（收线程不联网）。"""
    try:
        data = http_get("get_group_member_list", {"group_id": gid}) or {}
        members = data.get("data") or [] if data.get("status") == "ok" else []
        _STATE._GROUP_ADMIN_CACHE[gid] = (time.time(), members)
        if len(_STATE._GROUP_ADMIN_CACHE) > 200:
            for _k in list(_STATE._GROUP_ADMIN_CACHE)[:100]:
                _STATE._GROUP_ADMIN_CACHE.pop(_k, None)
    except Exception:
        pass
    finally:
        with _STATE._GROUP_ADMIN_LOCK:
            _STATE._GROUP_ADMIN_FETCHING.discard(gid)


def is_group_admin(event):
    """本群群主/管理员也算有权限（NapCat 成员列表，缓存 60 秒）。

    收线程不联网——缓存过期就用旧值并后台刷新（没缓存时先 False，刷新完下一条生效）。
    """
    if is_privileged(event):
        return True
    if event.get("message_type") != "group":
        return False
    gid = str(event.get("group_id") or "")
    uid = str(event.get("user_id") or "")
    if not gid or not uid:
        return False
    now = time.time()
    hit = _STATE._GROUP_ADMIN_CACHE.get(gid)
    if (not hit) or now - hit[0] > 60:
        with _STATE._GROUP_ADMIN_LOCK:
            if gid not in _STATE._GROUP_ADMIN_FETCHING:
                _STATE._GROUP_ADMIN_FETCHING.add(gid)
                try:
                    threading.Thread(target=_fetch_group_admins, args=(gid,), daemon=True,
                                     name="pseudo-admin").start()
                except Exception:
                    _STATE._GROUP_ADMIN_FETCHING.discard(gid)
        if not hit:
            return False
    for m in (hit[1] or []):
        if str(m.get("user_id") or "") == uid:
            return str(m.get("role") or "") in ("owner", "admin")
    return False


def _require_group_admin(event) -> bool:
    if is_group_admin(event):
        return True
    send_message(event, "只有主人、管理员或本群群主/管理员可以操作这个开关。")
    return True


def _self_ids(event=None):
    """本账号在双接入下的全部自家 ID：NapCat QQ + 官方群内 QQ + 事件 self_id。"""
    ids = set()
    for v in ((event or {}).get("self_id"),
              get_config("BOT_QQ", ""),
              get_config("QQ_AUTOBIND_SELF_QQ", "")):
        s = str(v or "").strip()
        if s:
            ids.add(s)
    return ids


def is_at_me(event):
    """@ 命中本账号任意一个自家 ID 即算触发（双接入下官方号与 NapCat 号都认）。"""
    own = _self_ids(event)
    for seg in event.get("message", []):
        if isinstance(seg, dict) and seg.get("type") == "at":
            data = seg.get("data") or {}
            v = str(data.get("qq") or data.get("user_id") or data.get("id") or "").strip()
            if v and v in own:
                return True
    return False


def _reply_is_from_bot(mid, own_ids, timeout=3):
    """问 NapCat：这条被回复的消息是不是本账号自家号码发的（**收线程不联网**）。

    命中缓存直接返回；没缓存 → 起后台线程去查并缓存，本次先当 False（下一条生效）。
    为什么要问：`_own_msg_ids` 只活在内存里 —— 进程重启后清空，而群友往往回复的
    是重启前那条消息。
    """
    ids = ({str(own_ids)} if isinstance(own_ids, (str, int))
           else {str(x).strip() for x in (own_ids or []) if str(x).strip()})
    key = str(mid)
    with _STATE._reply_owner_lock:
        if key in _STATE._reply_owner_cache:
            return _STATE._reply_owner_cache[key]
    _kick_reply_owner_lookup(key, ",".join(sorted(ids)), timeout)
    return False


def _kick_reply_owner_lookup(key, own_ids_csv, timeout=3):
    with _STATE._reply_owner_lock:
        if key in _STATE._reply_owner_cache or key in _STATE._reply_owner_pending:
            return
        _STATE._reply_owner_pending.add(key)
    own_ids = {x for x in str(own_ids_csv or "").split(",") if x}

    def _run():
        try:
            r = http_get("get_msg", {"message_id": key}) or {}
            d = r.get("data") or {} if r.get("status") == "ok" else {}
            if not d:
                return                     # 查不到（消息太旧/被删）：不缓存
            uid = str((d.get("sender") or {}).get("user_id") or "")
            ok = bool(uid) and uid in own_ids
            with _STATE._reply_owner_lock:
                _STATE._reply_owner_cache[key] = ok
            if ok:
                print(f"[AI对话] 被回复的消息 {key} 是机器人自己发的（已向 NapCat 核对）")
        except Exception:
            pass
        finally:
            with _STATE._reply_owner_lock:
                _STATE._reply_owner_pending.discard(key)

    threading.Thread(target=_run, daemon=True, name="pseudo-reply-owner").start()


def _is_reply_to_me(event):
    """消息是不是**回复机器人自己的消息**。

    判定顺序：① 本进程发过的 id（O(1)）→ ② 问 NapCat 那条消息的发送者是否在自家 ID 集合。
    自家 ID = _self_ids(event)（NapCat QQ + 官方群内 QQ + 事件 self_id），双接入都认。
    旧实现只要看到 reply 段就 True —— 别人回复别人也算，伪人模式下会乱插话；
    但另一种反向失效也踩过（2026-11-01）：实例 main.py 缺 echo 分发 → 自己发过的 id
    一条都没记住 → 「被回复触发」永远不成立，群友回复机器人等于石沉大海。
    """
    own = _self_ids(event)
    with _STATE._own_msg_lock:
        known = tuple(_STATE._own_msg_ids.keys())
    for seg in event.get("message", []):
        if seg.get("type") != "reply":
            continue
        mid = str((seg.get("data") or {}).get("id") or "")
        if not mid:
            continue
        if mid in known:
            return True
        if _reply_is_from_bot(mid, own):
            return True
    return False


def is_reply_to_me(event):
    """兼容旧名：宽松版（有 reply 段就算），仅用于"这条消息与该机器人相关"的记录判断"""
    for seg in event.get("message", []):
        if seg.get("type") == "reply":
            return True
    return False


def extract_text(event):
    texts = []
    for seg in event.get("message", []):
        if seg.get("type") == "text":
            texts.append(seg.get("data", {}).get("text", ""))
    return "".join(texts).strip()


def extract_images(event):
    images = []
    for seg in event.get("message", []):
        if seg.get("type") == "image":
            url = seg.get("data", {}).get("url", "")
            if url:
                images.append(url)
    return images


def extract_mentions(event):
    """本条消息 @ 了谁（**排除机器人自己**）：[(qq, 名字)]。

    为什么必须单独取出来：`extract_text` 只拼 text 段，at 段整段被丢掉 ——
    「@Claude 还不睡啊」到模型那里只剩「还不睡啊」，于是它以为这话是在问自己。
    随机接话时这个坑最明显：谁都没叫它，它却抢着回答别人之间的对话，认错对象。
    名字优先用 at 段自带的 name（NapCat 一般会给），没有就留空，落地时再解析。
    """
    bot_qq = str(event.get("self_id", get_config("BOT_QQ", "")))
    out = []
    for seg in (event.get("message") or []):
        if seg.get("type") != "at":
            continue
        data = seg.get("data") or {}
        qq = str(data.get("qq") or "").strip()
        if not qq or qq == bot_qq:
            continue
        if qq in (q for q, _ in out):
            continue
        out.append((qq, str(data.get("name") or "").strip()))
    return out


def _fmt_mentions(mentions):
    """[(qq, 名字)] -> "Claude(3072662368)、Α(2840771765)"；没解析出名字就只写 QQ 号"""
    parts = []
    for qq, name in (mentions or []):
        qq = str(qq or "").strip()
        if not qq:
            continue
        name = (name or "").strip()
        parts.append(f"{name}({qq})" if name else qq)
    return "、".join(parts)


def _text_with_mentions(text, mentions):
    """把「@ 了谁」写进正文 —— 历史记录与模型提示都要看得见这句是说给谁的。
    没有 @ 别人时原样返回（绝大多数消息走这条路，行为与改动前一致）。"""
    label = _fmt_mentions(mentions)
    if not label:
        return text
    return f"（@了 {label}）{text}" if text else f"（@了 {label}）"


_MEMBER_NAME_TTL = 1800


def _resolve_person_name(qq, event=None):
    """给一个 QQ 找可用称呼：wordlib 自设昵称 → 群名片/昵称 → 陌生人昵称 → u<qq> 兜底。

    只在 AI worker 线程里调用（可能发一次 NapCat 查询），失败一律返回 "u<qq>"，绝不抛。
    """
    qq = str(qq or "").strip()
    if not qq:
        return ""
    try:
        nick = _memory.get_nickname(qq)                     # data/user_data.json（wordlib 的昵称）
        if nick:
            return nick
    except Exception:
        pass
    gid = str((event or {}).get("group_id") or "")
    key = (gid, qq)
    now = time.time()
    with _STATE._member_name_lock:
        cached = _STATE._member_name_cache.get(key)
        if cached and now - cached[1] < _MEMBER_NAME_TTL:
            return cached[0]
    name = ""
    try:
        if gid:
            d = (http_get("get_group_member_info",
                          {"group_id": gid, "user_id": str(qq)}) or {}).get("data") or {}
            name = (d.get("card") or d.get("nickname") or "").strip()
        if not name:
            d = (http_get("get_stranger_info", {"user_id": str(qq)}) or {}).get("data") or {}
            name = (d.get("nickname") or d.get("nick") or "").strip()
    except Exception:
        name = ""
    with _STATE._member_name_lock:
        _STATE._member_name_cache[key] = (name, now)
        if len(_STATE._member_name_cache) > 500:
            for _k in list(_STATE._member_name_cache)[:250]:
                _STATE._member_name_cache.pop(_k, None)
    return name


def _remember_speaker(event):
    """记下「这句是谁说的」（不记内容、不进 AI 上下文、不落盘）。

    为什么需要：群聊的消息默认只有"触发了机器人的"才进历史，别人之间的对话留不下，
    于是「上一条是谁说的」查不到 —— 而这恰恰是没有 @ 时判断对话对象最靠谱的线索。
    """
    try:
        if event.get("message_type") != "group":
            return
        uid = str(event.get("user_id") or "")
        if not uid:
            return
        sender = event.get("sender") or {}
        name = (sender.get("card") or sender.get("nickname") or "").strip()
        key = _session.get_session_key(event)
        with _STATE._recent_speakers_lock:
            buf = _STATE._recent_speakers.get(key)
            if buf is None:
                import collections
                buf = collections.deque(maxlen=8)
                _STATE._recent_speakers[key] = buf
            buf.append((uid, name, time.time()))
    except Exception:
        pass


def _previous_speaker(event, current_uid, window=120):
    """这条消息之前最后一条**别人**的消息是谁说的：返回 (qq, 名字) 或 None。

    线上 21:01 的真实一例：Α 说「好无聊」，紧接着 Claude 说「无聊就去睡嘛」——
    这句是 Claude 在回 Α，机器人却当成在跟自己说，回了「才不无聊呢」。
    """
    try:
        key = _session.get_session_key(event)
        with _STATE._recent_speakers_lock:
            buf = list(_STATE._recent_speakers.get(key) or [])
        now = time.time()
        cur = str(current_uid or "")
        for uid, name, ts in reversed(buf):
            if uid == cur:
                continue
            if now - float(ts) > window:
                return None
            return uid, name
        return None
    except Exception:
        return None


def split_msg(text):
    # 清理不可见字符（移除所有 Zero-Width / 控制字符，保留可见文本）
    text = re.sub(r'[​-‏ - ⁠-⁤﻿­͏؜ᅟᅠ឴឵᠎ -   　ﾠ]', '', text)
    text = text.strip().strip('|').strip()
    if not text:
        return ["唔..."]

    if _STATE.CONFIG["split_count"] <= 0:
        return [text]

    # 仅按 |#|#| 分段，超限时丢弃末尾多余分段（避免强行拼接破坏语义）
    if "|#|#|" in text:
        parts = [p.strip() for p in text.split("|#|#|") if p.strip()]
        if len(parts) > _STATE.CONFIG["split_count"]:
            parts = parts[:_STATE.CONFIG["split_count"]]
        return parts
    return [text]


def _build_at_segments(text):
    """将文本中的 [@数字] 转换为 OneBot @ 消息段，其余保持文本"""
    segments = []
    last = 0
    for m in re.finditer(r'\[@(\d+)\]', text):
        if m.start() > last:
            segments.append({"type": "text", "data": {"text": text[last:m.start()]}})
        segments.append({"type": "at", "data": {"qq": int(m.group(1))}})
        last = m.end()
    if last < len(text):
        segments.append({"type": "text", "data": {"text": text[last:]}})
    return segments


def _gid_key(event):
    gid = event.get("group_id")
    return "" if gid is None else str(gid)
