# -*- coding: utf-8 -*-
"""配置读写（A-1 阶段 3）+ 消息文案（阶段 6）：load_config / reload_config / save_config /
_dump_config / 原子写 / _MESSAGES_FILE / _load_messages / msg / cmd。

状态统一从 .state._STATE 读。`reload_config` / `save_config` 需要的模型库规范化在 .models（函数内延迟
import 防环），表情库重载在 .media（同样延迟 import）。
"""
import json
import os
import threading

from utils.plugin_toggle import is_enabled as _pt_enabled

from .state import _STATE

try:
    from utils.paths import data_dir as _pd_data_dir
except Exception:
    def _pd_data_dir():
        return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data")

def _atomic_write_json(path, data):
    """原子写 JSON 且权限 0600（P1-12：含 API Key，不能被截断/同机他人读）。"""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = f"{path}.tmp.{os.getpid()}.{threading.get_ident()}"
    try:
        with open(tmp, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
            fp.flush()
            try:
                os.fsync(fp.fileno())
            except Exception:
                pass
        try:
            os.chmod(tmp, 0o600)
        except Exception:
            pass
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except Exception:
            pass
    finally:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass


def _chmod_private(path):
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


def _dump_config():
    """把 CONFIG 落盘。**不能依赖 save_config()**：迁移发生在模块导入期，
    那时 save_config 还没定义（本轮踩过 NameError 导致迁移没写进文件）。"""
    try:
        path = os.path.join(_pd_data_dir(), "persona_config.json")
        no_save = ("free_n", "window_sec", "step", "recover", "recover_sec",
                   "floor", "gap_base", "strip_peer_names")
        out = {k: v for k, v in _STATE.CONFIG.items() if k != "persona" and k not in no_save}
        _atomic_write_json(path, out)
        return True
    except Exception as e:
        print(f"[AI对话] 写配置失败: {e}")
        return False


def load_config():
    try:
        import os
        config_path = os.path.join(_pd_data_dir(), "persona_config.json")
        if os.path.exists(config_path):
            _chmod_private(config_path)
            with open(config_path, "r", encoding="utf-8") as f:
                loaded = json.load(f)
                _STATE.CONFIG.update(loaded)
                print(f"[AI对话] 配置加载成功，当前模型: {_STATE.CONFIG.get('current_model')}")
                # chat_mode 为空 = 普通模式：只认 @ 与唤醒词，**被回复触发/随机接话都不生效**。
                # 线上踩过（2026-11-01）：命令行开了伪人模式，后来面板保存把 chat_mode 写回空串，
                # 重启后静默退回普通模式，群友回复机器人完全没反应，日志里也看不出来。
                _STATE.CONFIG.setdefault("group_chat_modes", {})
                _cm = (_STATE.CONFIG.get("chat_mode") or "").strip().lower()
                _gm = _STATE.CONFIG.get("group_chat_modes") or {}
                _pseudo_on = [g for g, v in _gm.items()
                              if str(v).strip().lower() == "pseudo" and _pt_enabled(g, "pseudo")]
                _pseudo_off = [g for g, v in _gm.items()
                               if str(v).strip().lower() == "pseudo" and not _pt_enabled(g, "pseudo")]
                if _pseudo_on or _pseudo_off:
                    print(f"[AI对话] 按群伪人：生效 {len(_pseudo_on)} 个{_pseudo_on}；"
                          f"开关未开不生效 {len(_pseudo_off)} 个{_pseudo_off}（群内先「开启AI对话」）")
                if _cm != "pseudo":
                    if _pseudo_on:
                        print(f"[AI对话] 全局对话模式 = {_cm or '(空=普通模式)'}，按群伪人生效 {len(_pseudo_on)} 个")
                    else:
                        print(f"[AI对话] ⚠ 对话模式 = {_cm or '(空=普通模式)'}："
                              f"「被回复 / 随机接话 / 续接窗口」**都不生效**，只认 @ 与唤醒词"
                              f"（要这几种触发就在面板「对话模式」选伪人模式）")
    except Exception as e:
        print(f"[AI对话] 加载配置失败: {e}")


def reload_config():
    """Web 端保存配置后由主程序（SIGUSR1）通知调用，立即重新加载配置"""
    from . import models as _models   # 函数内延迟 import：config ← models 顶层互不形成环
    _STATE._own_bot_cache = None          # 名单可能刚在配置里改过，重新探测
    load_config()
    if _models._ensure_models():           # 面板若手改了配置，缺 models 时补迁移
        _dump_config()
    if _models._ensure_providers():        # 运营商预设补主键/去重名
        _dump_config()
    try:
        from . import media as _media
        _media._load_stickers(force=True)   # 面板改完表情库/开关后立刻生效
    except Exception:
        pass


def save_config():
    """保存配置到文件（系统补充指令 persona 为硬编码，不写入/覆盖配置）"""
    import os
    config_path = os.path.join(_pd_data_dir(), "persona_config.json")
    # 降频参数是"代码设定"的：面板只读显示、插件自己保存时也不落盘，
    # 免得哪天调了代码默认值却被文件里的旧值压住（本轮就踩过 step 停在 0.15）
    _NO_SAVE = ("free_n", "window_sec", "step", "recover", "recover_sec",
                "floor", "gap_base", "strip_peer_names")
    from . import models as _models
    _models._unique_model_names(_STATE.CONFIG.get("models") or [])
    _out = {k: v for k, v in _STATE.CONFIG.items() if k != "persona" and k not in _NO_SAVE}
    _atomic_write_json(config_path, _out)


# ============ 消息文本配置（与 persona_config.json 合并）============
_MESSAGES_FILE = os.path.join(_pd_data_dir(), "persona_config.json")


def _load_messages():
    try:
        if os.path.exists(_MESSAGES_FILE):
            with open(_MESSAGES_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            _STATE._MESSAGES = data.get("messages", {})
    except Exception:
        _STATE._MESSAGES = {}


def msg(k, d=''):
    return _STATE._MESSAGES.get(k, d)


def cmd(k, d=None):
    """从配置文件读指令关键词，和 msg 同样模式"""
    try:
        cmds = _STATE.CONFIG.get('commands', {})
        return cmds.get(k) or d
    except Exception:
        return d
