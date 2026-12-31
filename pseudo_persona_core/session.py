# -*- coding: utf-8 -*-
"""会话与历史落盘（A-1 阶段 6）：会话键 / 历史去抖 writer / atexit 刷盘 / 会话 worker 队列。

状态从 .state._STATE 读；历史落盘走 .config._atomic_write_json。
顶层装配：`bind_module(...)` 传入顶层模块身份（atexit 旧回调保护）；`set_processor(getter)`
注册返回当前 `_process_ai_item` 的 getter（延迟解析：测试替换 / reload 后仍取最新函数）。
"""
import copy
import json
import os
import sys as _sys
import threading
import time

from .config import _atomic_write_json
from .state import _STATE

try:
    from utils.paths import data_dir as _pd_data_dir
except Exception:
    def _pd_data_dir():
        return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data")

_HOST_MODULE_NAME = None
_HOST_MODULE = None
_PROCESSOR_GETTER = None


def bind_module(module_name, module_obj):
    """顶层在 import 期调用：传入顶层模块名与模块对象（atexit 重载保护用）。"""
    global _HOST_MODULE_NAME, _HOST_MODULE
    _HOST_MODULE_NAME = module_name
    _HOST_MODULE = module_obj


def set_processor(getter):
    """顶层在定义 `_process_ai_item` 后调用：传入返回该函数的 getter（延迟解析）。"""
    global _PROCESSOR_GETTER
    _PROCESSOR_GETTER = getter


def _run_process_item(*item):
    fn = _PROCESSOR_GETTER() if _PROCESSOR_GETTER is not None else None
    if fn is None:
        raise RuntimeError("session: 未注册 AI 条目处理器（顶层 set_processor 未调用）")
    return fn(*item)


# 分群独立记忆（带线程锁）
_HISTORY_FILE = os.path.join(_pd_data_dir(), "ai_history.json")


def _load_history_file():
    try:
        with open(_HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return {str(k): v for k, v in data.items() if isinstance(v, list)}
    except Exception:
        pass
    return {}


def _write_history_snapshot(snapshot):
    try:
        _atomic_write_json(_HISTORY_FILE, snapshot)
    except Exception as e:
        print(f"[AI对话] 保存历史失败: {e}")


def _save_history_file():
    """立即把当前 message_history 落盘（显式刷盘/测试/退出时用）。"""
    with _STATE._history_lock:
        snapshot = copy.deepcopy(_STATE.message_history)
    _write_history_snapshot(snapshot)


def _mark_history_dirty():
    _STATE._HISTORY_FLUSH_EVT.set()


def _history_writer_loop():
    """去抖 + 后台写：add_to_history 不再在收线程/锁内整份 dump（S1-2）。"""
    while not _STATE._PLUGIN_STOP.is_set():
        if not _STATE._HISTORY_FLUSH_EVT.wait(0.5):
            continue
        if _STATE._PLUGIN_STOP.is_set():
            break
        time.sleep(0.25)
        if _STATE._PLUGIN_STOP.is_set():
            break
        with _STATE._history_lock:
            snapshot = copy.deepcopy(_STATE.message_history)
            _STATE._HISTORY_FLUSH_EVT.clear()
        _write_history_snapshot(snapshot)


def _atexit_flush_history():
    """只有当前仍是本账号在册的模块才落盘；重载后的旧回调必须空操作。"""
    if _HOST_MODULE is None or _sys.modules.get(_HOST_MODULE_NAME) is not _HOST_MODULE:
        return
    _save_history_file()


# 每会话处理锁，防止同一会话并发回复错乱
def get_session_key(event):
    msg_type = event.get("message_type")
    if msg_type == "group":
        return f"group_{event.get('group_id')}"
    return f"private_{event.get('user_id')}"


# ============ 会话级 AI 后台队列（不阻塞主消息循环） ============
def _session_worker_loop(session_key, rec):
    """同会话串行处理；空闲超时自动退出并清理 _session_workers（S1-3）。"""
    import queue as _queue
    q = rec["q"]
    while True:
        if rec.get("closing") or _STATE._PLUGIN_STOP.is_set():
            break
        try:
            idle = max(1, int(_STATE.CONFIG.get("session_idle_sec", 300) or 300))
        except Exception:
            idle = 300
        try:
            item = q.get(timeout=idle)
        except _queue.Empty:
            with _STATE._session_workers_lock:
                if _STATE._session_workers.get(session_key) is rec and q.empty():
                    _STATE._session_workers.pop(session_key, None)
                    return
            continue
        if item is None:
            break
        rec["last_active"] = time.time()
        try:
            _run_process_item(*item)
        except Exception:
            import traceback
            traceback.print_exc()
    with _STATE._session_workers_lock:
        if _STATE._session_workers.get(session_key) is rec:
            _STATE._session_workers.pop(session_key, None)


def _ensure_session_worker(session_key):
    """同会话(FIFO)单 worker：AI 调用在后台线程串行处理，
    主消息循环不再被同步请求阻塞；连续多条消息按到达顺序处理。"""
    with _STATE._session_workers_lock:
        if session_key in _STATE._session_workers:
            rec = _STATE._session_workers[session_key]
            if rec.get("t") is not None and rec["t"].is_alive():
                return rec
        import queue as _queue
        try:
            maxsize = max(1, int(_STATE.CONFIG.get("session_queue_max", 8) or 8))
        except Exception:
            maxsize = 8
        q = _queue.Queue(maxsize=maxsize)
        rec = {"q": q, "t": None, "last_active": time.time()}
        t = threading.Thread(target=_session_worker_loop, args=(session_key, rec),
                             daemon=True, name=f"pseudo-{session_key[:20]}")
        rec["t"] = t
        _STATE._session_workers[session_key] = rec
        t.start()
        return rec


def _enqueue_session_item(session_key, item):
    """有界入队：满了丢最旧的一条并记录（S1-3：模型慢时不无限堆积）。"""
    import queue as _queue
    with _STATE._session_workers_lock:
        rec = _ensure_session_worker(session_key)
        q = rec["q"]
        dropped = False
        try:
            q.put_nowait(item)
        except _queue.Full:
            try:
                q.get_nowait()          # 丢最旧，保留最新触发
                dropped = True
            except _queue.Empty:
                pass
            try:
                q.put_nowait(item)
            except _queue.Full:
                print(f"[AI对话] 会话队列已满，丢弃新消息: {session_key}")
                return False
        rec["last_active"] = time.time()
        if dropped:
            print(f"[AI对话] 会话队列已满，丢弃最旧排队消息: {session_key}")
        return True
