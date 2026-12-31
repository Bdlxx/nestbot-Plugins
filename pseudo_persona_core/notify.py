# -*- coding: utf-8 -*-
"""失败通知与脱敏（A-1 阶段 6）：_notify_master / _redact_secrets。

状态从 .state._STATE 读；私聊发送走 utils.api.send_message。
"""
import re
import time

from utils.api import send_message

from .state import _STATE


def _redact_secrets(text):
    """P2-22：错误原文里可能带回显的 API Key / Bearer / Cookie，转发前脱敏。"""
    s = str(text or "")
    s = re.sub(r"sk-[A-Za-z0-9_-]{8,}", "sk-***", s)
    s = re.sub(r"(?i)(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}", r"\1***", s)
    s = re.sub(r"(?i)((?:SESSDATA|sessionid|sid_tt|bili_jct|passport_mfa_token|api[_-]?key|access_token|secret)\s*[=:]\s*)[^;\s\"']+", r"\1***", s)
    return s


def _notify_master(text, key=""):
    """把失败信息私聊转发主人（绝不发群里）；同一会话 5 分钟最多一条"""
    if not _STATE.CONFIG.get("error_forward_to_master", True):
        return
    now = time.time()
    with _STATE._fail_notice_lock:
        if now - float(_STATE._fail_notice.get(key) or 0) < 300:
            return
        _STATE._fail_notice[key] = now
    try:
        from utils.config import get_master_qq
        qqs = get_master_qq() or []
        if not isinstance(qqs, (list, tuple, set)):
            qqs = [qqs]
        for qq in qqs:
            try:
                _uid = int(qq) if str(qq).isdigit() else str(qq)
                send_message({"message_type": "private", "user_id": _uid},
                             f"[AI对话] {_redact_secrets(text)}")
            except Exception as e:
                print(f"[AI对话] 转发主人失败: {e}")
    except Exception:
        pass
