# -*- coding: utf-8 -*-
"""群内/私聊指令处理（A-1 阶段 6）：全部 _cmd_* 与对话模式/模型切换/记忆指令。

注册表在顶层 pseudo_persona.py（registry.register(...) 引用这些函数）；状态从 .state._STATE 读；
事件/权限走 .events；历史与记忆走 .memory；模型库走 .models；配置保存与消息文案走 .config。
"""
import base64
import os

from utils.api import send_message
from utils.plugin_toggle import is_enabled as _pt_enabled, set_enabled as _pt_set

from . import events as _events
from . import memory as _memory
from . import models as _models
from .config import msg, save_config
from .state import _STATE


def _cmd_enable(event, raw, kw):
    if not _events.is_group_admin(event):
        return _events._require_group_admin(event)
    if event.get("message_type") == "group":
        _pt_set(event.get("group_id"), "pseudo", True)
        send_message(event, "AI 对话已在本群开启")
    else:
        _STATE.CONFIG["enabled"] = True
        save_config()
        send_message(event, "AI 对话已开启")
    return True


def _cmd_disable(event, raw, kw):
    if not _events.is_group_admin(event):
        return _events._require_group_admin(event)
    if event.get("message_type") == "group":
        gid = str(event.get("group_id"))
        _pt_set(gid, "pseudo", False)
        gm = dict(_STATE.CONFIG.get("group_chat_modes") or {})
        if str(gm.get(gid) or "").strip().lower() == "pseudo":
            gm[gid] = "normal"
            _STATE.CONFIG["group_chat_modes"] = gm
            save_config()
        send_message(event, "AI 对话已在本群关闭")
    else:
        _STATE.CONFIG["enabled"] = False
        save_config()
        send_message(event, "AI 对话已关闭")
    return True


def _model_list_lines():
    """模型列表的数据（图片与文字兜底共用）"""
    models = _models._models(include_disabled=True)
    cur = _STATE.CONFIG.get("current_model")
    rows = []
    for m in models:
        if cur is None and m["enabled"] and not any(r["cur"] for r in rows):
            cur = m["id"]           # 当前值失效时的展示回落
        tags = []
        if m["id"] == cur:
            tags.append("当前")
        tags.append("识图" if m["vision"] else "纯文本")
        if not m["enabled"]:
            tags.append("已关闭")
        rows.append({"name": m["name"], "model": m["model"], "tags": tags,
                     "cur": m["id"] == cur, "on": m["enabled"]})
    return rows


def _cmd_model_list(event, raw, kw):
    """模型列表：渲染成图片（渲染失败退纯文本）"""
    rows = _model_list_lines()
    if not rows:
        send_message(event, "模型库里还没有模型，去面板「插件配置 → AI 对话 → 模型管理」添加。")
        return True
    cur = next((r["name"] for r in rows if r["cur"]), "未设置")
    subtitle = f"{len(rows)} 个模型 · 当前 {cur}"
    try:
        import utils.model_card as _mc
        path = _mc.render_model_list(rows, subtitle)
        try:
            with open(path, "rb") as fp:
                b64 = base64.b64encode(fp.read()).decode()
        finally:
            try:
                os.remove(path)      # 临时卡片图读完即删（避免 data/status_img 膨胀）
            except Exception:
                pass
        send_message(event, [{"type": "image", "data": {"file": "base64://" + b64}}])
        return True
    except Exception as e:
        print(f"[AI对话] 模型列表渲染失败，回退文字: {e}")
    lines = ["📋 模型列表"]
    for r in rows:
        lines.append(("▶ " if r["cur"] else "· ") + r["name"]
                     + f"（{r['model']}）" + ("｜" + "/".join(r["tags"]) if r["tags"] else ""))
    send_message(event, "\n".join(lines))
    return True


def _cmd_switch_model(event, raw, kw):
    """切换模型 <显示名>"""
    arg = (raw or "")[len(kw):].strip()
    models = _models._models()
    if not models:
        send_message(event, "模型库是空的，先去面板添加模型。")
        return True
    if not arg:
        names = " / ".join(m["name"] for m in models)
        send_message(event, f"用法：切换模型 <显示名>\n可用：{names}")
        return True
    target = next((m for m in models if m["name"] == arg), None)
    if target is None:
        target = next((m for m in models if m["name"].lower() == arg.lower()), None)
    if target is None:
        names = " / ".join(m["name"] for m in models)
        send_message(event, f"没有叫「{arg}」的模型。可用：{names}")
        return True
    _STATE.CONFIG["current_model"] = target["id"]
    save_config()
    with _STATE._model_lock:
        _STATE._active_model = None
    msg_tpl = msg("switch_model", "已切换到 {model}")
    send_message(event, msg_tpl.format(model=target["name"], id=target["model"]))
    return True


def _chat_mode_for(event):
    """本会话实际生效的对话模式：群设置（需本群 AI 开关开）→ 全局 chat_mode → normal"""
    if event.get("message_type") == "group":
        gm = _STATE.CONFIG.get("group_chat_modes") or {}
        gid = _events._gid_key(event)
        v = str(gm.get(gid) or "").strip().lower()
        if v in ("normal", "pseudo") and (v != "pseudo" or _pt_enabled(gid, "pseudo")):
            return v
    return (_STATE.CONFIG.get("chat_mode") or "normal").strip().lower()


def _set_chat_mode(event, mode):
    """群聊里改本群；私聊里改全局默认。返回作用范围（"本群"/"全局"）"""
    mode = "pseudo" if str(mode).lower() == "pseudo" else "normal"
    if event.get("message_type") == "group":
        gm = dict(_STATE.CONFIG.get("group_chat_modes") or {})
        gm[_events._gid_key(event)] = mode
        _STATE.CONFIG["group_chat_modes"] = gm
        save_config()
        return "本群"
    _STATE.CONFIG["chat_mode"] = mode
    save_config()
    return "全局"


def _cmd_mode_pseudo(event, raw, kw):
    """开启伪人模式（群聊=本群，私聊=全局）"""
    if not _events.is_group_admin(event):
        return _events._require_group_admin(event)
    scope = _set_chat_mode(event, "pseudo")
    send_message(event, msg("mode_on", "已开启伪人模式：被 @、叫名字、被回复、随机接话都会回") + f"（{scope}）")
    return True


def _cmd_mode_normal(event, raw, kw):
    """关闭伪人模式（群聊=本群，私聊=全局）"""
    if not _events.is_group_admin(event):
        return _events._require_group_admin(event)
    scope = _set_chat_mode(event, "normal")
    send_message(event, msg("mode_off", "已切回普通模式：只认 @ 和叫名字") + f"（{scope}）")
    return True


def _cmd_set_mode(event, raw, kw):

    """切换模式 普通 / 切换模式 伪人"""
    arg = (raw or "")[len(kw):].strip().lower()
    if not arg:
        send_message(event, f"当前模式：{_chat_mode_for(event)}。用法：切换模式 普通 / 切换模式 伪人")
        return True
    if arg in ("普通", "normal", "ai", "对话"):
        mode = "normal"
    elif arg in ("伪人", "pseudo", "装人"):
        mode = "pseudo"
    else:
        send_message(event, "用法：切换模式 普通 / 切换模式 伪人")
        return True
    scope = _set_chat_mode(event, mode)
    tip = "（只认 @ 与唤醒词）" if mode == "normal" else "（+被回复+随机接话+续接）"
    send_message(event, f"已切换到{'普通' if mode == 'normal' else '伪人'}模式{tip}（{scope}）")
    return True


def _cmd_current_model(event, raw, kw):
    m = _models._current_model()
    if not m:
        send_message(event, "模型库是空的，先去面板添加模型。")
        return True
    others = [x["name"] for x in _models._models() if x["id"] != m["id"]]
    tip = f"（备选：{'/'.join(others)}）" if others else ""
    send_message(event, msg("current_model", "当前模型: {model}").format(
        model=f"{m['name']} · {m['model']}{tip}"))
    return True


def _cmd_clear_history(event, raw, kw):
    _memory.clear_history(event)
    send_message(event, msg("history_cleared", "已清除当前会话历史"))
    return True


def _cmd_clear_all(event, raw, kw):
    _memory.clear_history()
    send_message(event, msg("all_history_cleared", "已清除所有历史"))
    return True


def _cmd_remember(event, raw, kw):
    content = (raw or "")[len(kw):].strip(" ：:，,")
    if not content:
        send_message(event, "用法：记住 <内容>，例如：记住 我喜欢猫")
        return True
    _memory.remember_fact(event.get("user_id"), content, kind="fact",
                  scope=_memory._memory_scope(event), source="command")
    send_message(event, "记住了：" + content[:80])
    return True


def _cmd_forget(event, raw, kw):
    content = (raw or "")[len(kw):].strip(" ：:，,")
    n = _memory.forget_user_memories(event.get("user_id"), content)
    if n:
        send_message(event, f"已忘记 {n} 条记忆。")
    else:
        send_message(event, "没有找到匹配的记忆。")
    return True


def _cmd_my_memory(event, raw, kw):
    entries = _memory.get_user_memories(event.get("user_id"), scope=_memory._memory_scope(event))
    if not entries:
        send_message(event, "我还没有记住关于你的事情。")
        return True
    lines = [f"关于你的记忆（{len(entries)} 条）："]
    for e in entries[-15:]:
        lines.append("· " + e["text"])
    send_message(event, "\n".join(lines))
    return True
