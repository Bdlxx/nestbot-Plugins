# -*- coding: utf-8 -*-
"""触发策略（A-1 阶段 6）：降频权重 / 随机累积 / 续接 / 护栏 / 指令白名单 / 运行时状态清理。

状态从 .state._STATE 读；会话键走 .session；主人判定走 .events；账号列表与配置走 utils。
"""
import random
import re
import time

from utils.config import get_config, get_bot_name
from utils.log import log as _log

from . import events as _events
from . import session as _session
from .state import _STATE


# ============ 护栏：本部署内 bot 之间不互相回话 ============
# 两个 bot 的伪人插件都会回复**任何私聊**，互发私聊就会无限回话、持续烧 AI 配额
# （2026-09-28 实测踩过：每 12 秒 4 条，一直不停）。名单取并集，任一命中即忽略：
#   1) persona_config.json 的 `ignore_private_from`（显式 QQ 名单，可选）
#   2) 同级实例目录里的 BOT_QQ（自动发现，新增账号自动生效）
# 任何异常都 fail-open（当作空集），绝不影响正常私聊。
def _own_bot_qqs():
    if _STATE._own_bot_cache is not None:
        return _STATE._own_bot_cache
    qqs = set()
    try:
        for v in (_STATE.CONFIG.get("ignore_private_from") or []):
            if v:
                qqs.add(str(v))
    except Exception:
        pass
    try:
        try:
            from utils.account import all_accounts
            for _a in all_accounts():
                if getattr(_a, "qq", ""):
                    qqs.add(str(_a.qq))
        except Exception:
            pass
    except Exception:
        pass
    _STATE._own_bot_cache = qqs
    _log('info', '护栏名单（本部署 bot QQ，私聊将被忽略）: %s' % (sorted(qqs) or '空'))
    return qqs


def _is_own_bot(user_id):
    """私聊发送者是不是本部署的某个 bot 自己（防 bot 互通回环）"""
    try:
        return str(user_id) in _own_bot_qqs()
    except Exception:
        return False


_LAST_REPLY_MAX = 3


def _mark_replied(event, user_id):
    """记下"刚回过谁"（保留最近 3 人），续接窗口靠它"""
    try:
        key = _session.get_session_key(event)
        uid = str(user_id)
        ts = time.time()
        with _STATE._last_reply_lock:
            rec = [(u, t) for u, t in _STATE._last_reply.get(key, []) if u != uid]
            rec.insert(0, (uid, ts))
            _STATE._last_reply[key] = rec[:_LAST_REPLY_MAX]
    except Exception:
        pass


def _is_followup(event):
    """续接窗口：最近回复过的这个人还在窗口内 → 这条也回（不用 @/叫名字）"""
    if event.get("message_type") != "group":
        return False
    window = float(_STATE.CONFIG.get("followup_window_sec", 120) or 0)
    if window <= 0:
        return False
    try:
        key = _session.get_session_key(event)
        uid = str(event.get("user_id"))
        now = time.time()
        with _STATE._last_reply_lock:
            rec = list(_STATE._last_reply.get(key, []))
        if not rec:
            return False
        return any(u == uid and now - float(ts) <= window for u, ts in rec)
    except Exception:
        return False


_PRUNE_INTERVAL = 60.0


# ============ 自适应降频（滑动窗口 + 自增自减权重）============
# 为什么要它：伪人模式下 AI 之间会「@/叫名字/被回复」互相踢（线上实测一段 26 回合）。
# 这里给每个「会话 + 人」维护一个**可自定义步长的浮点权重**：
#   · 窗口内触发次数超过 free_n → 每次再触发就 w -= step（默认 0.03，可改到 0.001 级别）
#   · 他的节奏缓下来（窗口内次数回落到 free_n 以内）→ 每次触发 w += recover
#   · 长时间不说话 → 每 recover_sec 秒自动 w += recover
# 权重夹在 [floor, 1.0]；主人下限抬高到 max(floor, 0.5)，仍受降频约束。
# 为什么不再用「1 - step×(n-free_n)」那种一次算到位的式子：那等于每多一次触发就一次性掉
# 好几分（0.85→0.70→0.55），降得太狠、也不可细调；增量式每次只动一个小浮点，平滑得多。
def _throttle_params():
    """(free_n, window_sec, step, floor, gap_base, recover, recover_sec)"""
    try:
        free_n = int(_STATE.CONFIG.get("free_n", 6) or 0)
        window = float(_STATE.CONFIG.get("window_sec", 300) or 300)
        step = float(_STATE.CONFIG.get("step", 0.03) or 0.03)
        floor = float(_STATE.CONFIG.get("floor", 0.2) or 0.0)
        gap_base = float(_STATE.CONFIG.get("gap_base", 20) or 0)
        recover = float(_STATE.CONFIG.get("recover", 0.02) or 0.02)
        recover_sec = float(_STATE.CONFIG.get("recover_sec", 60) or 60)
    except Exception:
        free_n, window, step, floor, gap_base, recover, recover_sec = 6, 300.0, 0.03, 0.2, 20.0, 0.02, 60.0
    return (max(0, free_n), max(30.0, window),
            min(0.5, max(0.001, step)), min(1.0, max(0.0, floor)),
            max(0.0, gap_base),
            min(0.5, max(0.001, recover)), max(5.0, recover_sec))


def _window_count(key, user_id, window, now=None):
    now = now or time.time()
    with _STATE._recent_triggers_lock:
        arr = list((_STATE._recent_triggers.get(key) or {}).get(str(user_id)) or [])
    return sum(1 for t in arr if now - t <= window)


def _note_trigger(event, user_id):
    """记一次触发，并**自减/自增**权重。返回 (当前权重, 窗口内触发次数)。"""
    try:
        key = _session.get_session_key(event)
        now = time.time()
        free_n, window, step, floor, _gap, recover, recover_sec = _throttle_params()
        with _STATE._recent_triggers_lock:
            d = _STATE._recent_triggers.setdefault(key, {})
            arr = d.setdefault(str(user_id), [])
            arr.append(now)
            cut = now - max(window * 2, 600)
            while arr and arr[0] < cut:
                arr.pop(0)
            if len(arr) > 500:
                del arr[:-250]
            n = sum(1 for t in arr if now - t <= window)
            wd = _STATE._weights.setdefault(key, {})
            cur = wd.get(str(user_id))
            w = float(cur[0]) if cur else 1.0
            last = float(cur[1]) if cur else now
            # 长时间没触发：每 recover_sec 秒自动回升一点
            if recover_sec > 0 and now - last >= recover_sec:
                w = min(1.0, w + recover * int((now - last) // recover_sec))
            # 这次触发本身：超阈值就自减，回到阈值内就自增
            if n > free_n:
                w = max(floor, w - step)
            else:
                w = min(1.0, w + recover)
            _eff_floor = max(floor, 0.5) if _events.is_master(event) else floor
            w = max(_eff_floor, min(1.0, w))
            wd[str(user_id)] = [w, now]
            return w, n
    except Exception:
        return 1.0, 0


def _weight_for(event, user_id):
    """只读当前权重（会先按"多久没触发"补上时间回升；主人下限 0.5，仍受降频约束）。"""
    try:
        free_n, window, _step, floor, _gap, recover, recover_sec = _throttle_params()
        key = _session.get_session_key(event)
        now = time.time()
        n = _window_count(key, user_id, window, now)
        with _STATE._recent_triggers_lock:
            cur = (_STATE._weights.get(key) or {}).get(str(user_id))
            w = float(cur[0]) if cur else 1.0
            last = float(cur[1]) if cur else now
            if recover_sec > 0 and now - last >= recover_sec:
                w = min(1.0, w + recover * int((now - last) // recover_sec))
                _STATE._weights.setdefault(key, {})[str(user_id)] = [w, now]
        _eff_floor = max(floor, 0.5) if _events.is_master(event) else floor
        return max(_eff_floor, min(1.0, w)), n
    except Exception:
        return 1.0, 0


def _reply_gap_required(weight):
    """已降频时两次回复至少要隔多久：gap_base ÷ 权重（权重越低越慢）"""
    _, _, _, _, gap_base, _, _ = _throttle_params()
    if gap_base <= 0 or weight >= 1.0:
        return 0.0
    return gap_base / max(0.05, weight)


def _last_reply_of(event, user_id=None):
    """上一次回这个人（或本会话最近一次）的时间戳，没有就 None"""
    try:
        with _STATE._last_reply_lock:
            rec = _STATE._last_reply.get(_session.get_session_key(event)) or []
        if user_id is not None:
            for u, t in rec:
                if u == str(user_id):
                    return float(t)
            return None
        return float(rec[0][1]) if rec else None
    except Exception:
        return None


def _strip_peer_names(text, event):
    """降频时把回复里的「别人名字 / @别人」去掉。

    AI 互踢主要靠「艾特」和「叫名字」唤醒对方（线上实测：我方 403 条里有 42 条直接喊 Claude 名字）。
    只在降频状态调用，正常聊天照常点名。
    """
    if not text or not bool(_STATE.CONFIG.get("strip_peer_names", True)):
        return text
    try:
        bot_name = (_STATE.CONFIG.get("bot_name") or get_bot_name() or "").strip()
        masters = set()
        raw_masters = get_config("MASTER_QQ", []) or []
        if not isinstance(raw_masters, (list, tuple, set)):
            raw_masters = [raw_masters]
        masters = {str(m).strip() for m in raw_masters}
        with _STATE._recent_speakers_lock:
            buf = list(_STATE._recent_speakers.get(_session.get_session_key(event)) or [])
        names = {str(n).strip() for uid, n, _ts in buf
                 if n and str(n).strip() and str(uid) not in masters}
    except Exception:
        return text
    for n in names:
        if not n or n == bot_name or len(n) < 2:
            continue
        text = re.sub(r"[（(]\s*@?" + re.escape(n) + r"\s*[）)]", "", text)   # (@Claude) / （Claude）
        text = re.sub(r"@\s*" + re.escape(n), "", text)                          # @Claude
        text = text.replace(n, "")                                               # 直呼名字
    return re.sub(r"\s{2,}", " ", text).strip()


def _bump_acc(event):
    """每条真人消息累加一个随机浮点；累计到阈值就返回 True 并归零（相当于"攒够了，插一句"）。

    咸鱼的做法：每条消息生成一个 random（0~1 浮点）存进记录，累加（.sum）到 1 就发言并重新累积。
    """
    if not _STATE.CONFIG.get("random_reply_probability", True):   # 开关关掉就完全不累积
        return False
    thr = float(_STATE.CONFIG.get("random_reply_acc_threshold", 1.0) or 1.0)
    gain_max = float(_STATE.CONFIG.get("random_reply_acc_max", 0.1) or 0.1)
    if thr <= 0 or gain_max <= 0:
        return False
    key = _session.get_session_key(event)
    now = time.time()
    _prune_runtime_state(now)
    gain = random.uniform(0, gain_max)
    with _STATE._acc_lock:
        if now - _STATE._acc_ts.get(key, now) > 3600:
            cur = 0.0                    # 超过 1 小时没消息：重新累积，避免深夜被白天攒的值突然插话
        else:
            cur = float(_STATE._acc.get(key, 0.0))
        cur += gain
        if cur < thr:
            _STATE._acc[key] = cur
            _STATE._acc_ts[key] = now
            return False
        _STATE._acc[key] = 0.0               # 触发后归零，重新累积
        _STATE._acc_ts[key] = now
        _STATE._acc_refund[key] = min(thr * 0.95, max(0.0, cur - thr))
        return True


def _refund_acc(event):
    """随机接话命中却被降频跳过：把累积值退还，下一轮不用从 0 重攒。"""
    try:
        with _STATE._acc_lock:
            val = _STATE._acc_refund.pop(_session.get_session_key(event), None)
            if val is not None:
                _STATE._acc[_session.get_session_key(event)] = val
    except Exception:
        pass


def _consume_acc_refund(event):
    """随机接话真的进入回复队列：丢掉退款快照。"""
    try:
        with _STATE._acc_lock:
            _STATE._acc_refund.pop(_session.get_session_key(event), None)
    except Exception:
        pass


def _reset_acc(event):
    try:
        with _STATE._acc_lock:
            key = _session.get_session_key(event)
            _STATE._acc[key] = 0.0
            _STATE._acc_ts[key] = time.time()
            _STATE._acc_refund.pop(key, None)
    except Exception:
        pass


def _prune_runtime_state(now=None, force=False):
    """清理伪人运行时过期会话（累积/续接/降频），避免内存字典无界增长。"""
    now = now or time.time()
    if not force and now - _STATE._LAST_PRUNE[0] < _PRUNE_INTERVAL:
        return
    _STATE._LAST_PRUNE[0] = now
    try:
        with _STATE._acc_lock:
            for k, ts in list(_STATE._acc_ts.items()):
                if now - float(ts) > 3600:
                    _STATE._acc.pop(k, None)
                    _STATE._acc_ts.pop(k, None)
                    _STATE._acc_refund.pop(k, None)
            if len(_STATE._acc) > 2000:
                for k in list(_STATE._acc)[:len(_STATE._acc) - 1000]:
                    _STATE._acc.pop(k, None)
                    _STATE._acc_ts.pop(k, None)
                    _STATE._acc_refund.pop(k, None)
        with _STATE._last_reply_lock:
            for k, rec in list(_STATE._last_reply.items()):
                kept = [(u, t) for u, t in rec if now - float(t) <= 3600]
                if kept:
                    _STATE._last_reply[k] = kept
                else:
                    _STATE._last_reply.pop(k, None)
        with _STATE._recent_triggers_lock:
            for k, wd in list(_STATE._weights.items()):
                if all(now - float(v[1]) > 7200 for v in wd.values()):
                    _STATE._weights.pop(k, None)
            for k, td in list(_STATE._recent_triggers.items()):
                alive = {u: [t for t in arr if now - float(t) <= 7200]
                         for u, arr in td.items()}
                alive = {u: arr for u, arr in alive.items() if arr}
                if alive:
                    _STATE._recent_triggers[k] = alive
                else:
                    _STATE._recent_triggers.pop(k, None)
    except Exception as e:
        print(f"[AI对话] 伪人状态清理失败: {e}")


def _reset_session_runtime(key=None):
    """清历史时同步归零伪人累积/续接/降频状态，并丢弃该会话排队中的旧触发。"""
    try:
        with _STATE._acc_lock:
            if key:
                _STATE._acc.pop(key, None)
                _STATE._acc_ts.pop(key, None)
                _STATE._acc_refund.pop(key, None)
            else:
                _STATE._acc.clear()
                _STATE._acc_ts.clear()
                _STATE._acc_refund.clear()
        with _STATE._last_reply_lock:
            if key:
                _STATE._last_reply.pop(key, None)
            else:
                _STATE._last_reply.clear()
        with _STATE._recent_triggers_lock:
            if key:
                _STATE._recent_triggers.pop(key, None)
                _STATE._weights.pop(key, None)
            else:
                _STATE._recent_triggers.clear()
                _STATE._weights.clear()
        import queue as _queue
        with _STATE._session_workers_lock:
            recs = [_STATE._session_workers.get(key)] if key else list(_STATE._session_workers.values())
            for rec in recs:
                if not rec:
                    continue
                q = rec["q"]
                while True:
                    try:
                        q.get_nowait()
                    except _queue.Empty:
                        break
    except Exception as e:
        print(f"[AI对话] 重置伪人状态失败: {e}")


# ============ 指令白名单：命令类消息不交给 AI ============
# 别家插件里写死的指令（不读配置）
_CMD_WH_FIXED = {
    # 视频解析
    "开启视频解析", "关闭视频解析", "B站登录", "b站登录", "看视频", "清理视频缓存",
    # JM
    "jm", "jm详情", "jm更新", "开启jm下载", "关闭jm下载",
    # 结婚（marry_config.json 的 commands 常为空，取的是插件内默认值）
    "开启结婚", "关闭结婚", "设置结婚概率", "设置离婚CD",
    "娶群友", "嫁群友", "娶", "嫁", "闹离婚", "我的对象",
    # 状态 / 绑定
    "#状态", "绑定群号", "绑定QQ", "我的ID",
    # 本插件自己的指令（正常会被更早的 registry.dispatch 吃掉，这里兜底）
    "开启AI对话", "关闭AI对话", "开启伪人模式", "关闭伪人模式",
    "切换模式", "切换模型", "模型列表", "模型", "查看模型", "当前模型",
    "清历史", "清空历史", "记住", "忘记", "查看我的记忆", "我的记忆",
}


def _cmd_wh_files():
    import os
    from utils.paths import data_dir as _dd, instance_dir as _id
    return [os.path.join(_dd(), f) for f in
            ("wordlib_config.json", "marry_config.json", "jm_downloader_config.json")], \
           os.path.join(_id(), "config.json")


def _cmd_wh_words():
    """从各插件配置实时拼白名单（缓存按文件 mtime 失效）。"""
    import os
    import json
    data_files, cfg_file = _cmd_wh_files()
    key = []
    for f in data_files + [cfg_file]:
        try:
            st = os.stat(f)
            key.append((f, st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((f, 0, 0))
    key = tuple(key)
    if _STATE._CMD_WH_CACHE["key"] == key:
        return _STATE._CMD_WH_CACHE["words"]
    words = set(_CMD_WH_FIXED)
    for f in data_files:
        try:
            with open(f, encoding="utf-8") as fh:
                cmds = (json.load(fh) or {}).get("commands") or {}
        except Exception:
            continue
        if isinstance(cmds, dict):
            for v in cmds.values():
                if isinstance(v, str) and v.strip():
                    words.add(v.strip())
    try:
        with open(cfg_file, encoding="utf-8") as fh:
            cfg = json.load(fh) or {}
        st = str(cfg.get("STATUS_COMMAND") or "").strip()
        if st:
            words.add(st)
    except Exception:
        pass
    # 面板里手动追加的
    extra = _STATE.CONFIG.get("command_whitelist") or []
    if isinstance(extra, str):
        extra = [x for x in extra.replace("，", ",").split(",") if x.strip()]
    if isinstance(extra, (list, tuple, set)):
        for v in extra:
            if isinstance(v, str) and v.strip():
                words.add(v.strip())
    words = frozenset(words)
    _STATE._CMD_WH_CACHE.update(key=key, words=words)
    return words


def _is_command_whitelisted(text):
    t = (text or "").strip().lstrip("/")
    if not t:
        return False
    for w in _cmd_wh_words():
        if not w:
            continue
        if t == w or t.startswith(w + " ") or t.startswith(w + "：") \
                or t.startswith(w + "@") or t.startswith(w + "/"):
            return True
    return False
