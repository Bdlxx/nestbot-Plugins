import hashlib
import json
import re
import os
import random
import time
import threading
import requests
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
try:
    from utils.paths import data_dir as _pd_data_dir, home_dir as _pd_home_dir
except Exception:
    def _pd_data_dir():
        return os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

    def _pd_home_dir():
        return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from utils.api import (send_message, prefer_transport, official_bound,
                       upload_markdown_image)
from utils.config import get_config, get_master_qq, get_napcat_http, get_access_token
from utils.timeutil import today_key as _tz_today
from utils.plugin_toggle import is_enabled as _pt_enabled, set_enabled as _pt_set
from utils.command_registry import CommandRegistry

# ========== 头像缓存（规避 NapCat 下载 qlogo 超时）==========
_CACHE_DIR = None


def plog(level, msg):
    """分级日志（plugin_log 失败时兜底 print；别递归调用自己）"""
    try:
        from utils.log import plugin_log
        plugin_log("结婚", level, msg)
    except Exception:
        print(f"[结婚] {msg}")


def _is_windows() -> bool:
    """本机是否 Windows（独立函数便于测试替换）"""
    return os.name == "nt"


def _get_cache_dir():
    global _CACHE_DIR
    if _CACHE_DIR:
        return _CACHE_DIR
    bot_qq = str(get_config("BOT_QQ", 0))
    # 显式配置优先（与 astercore/compat/paths.py 用的是同一个键）
    explicit = str(get_config("NAPCAT_CACHE_HOST", "") or "").strip()
    if explicit:
        _CACHE_DIR = explicit
    # Linux+Docker 时代的老路径：**只在非 Windows 上采用**。
    # Windows 上 "/root/napcat/..." 会被当成本盘根目录，makedirs 与写文件都会
    # "成功"，头像实际落在 C:\root\...，而发送用的 /app/cache/images/... 会被
    # 映射到 %USERPROFILE%\napcat\cache\images\... → 头像永远发不出去。
    elif _is_windows() or bot_qq not in ("740979632", "2551736206"):
        _CACHE_DIR = os.path.expanduser("~/napcat/cache/images")
    elif bot_qq == "740979632":
        _CACHE_DIR = "/root/napcat/cache/images"
    else:
        _CACHE_DIR = "/root/napcat2/cache/images"
    os.makedirs(_CACHE_DIR, exist_ok=True)
    return _CACHE_DIR

def _public_avatar(avatar_url, qq):
    """把头像下载到面板静态目录，返回自家公网 URL（官方拉 qlogo 不稳时用）。"""
    try:
        import os as _os
        root = _pd_home_dir()
        outdir = _os.path.join(root, "web", "panel", "covers")
        _os.makedirs(outdir, exist_ok=True)
        out = _os.path.join(outdir, f"avatar_{qq}.jpg")
        need = True
        try:
            from PIL import Image
            if _os.path.isfile(out):
                with Image.open(out) as im:
                    need = min(im.size) < 100 or (im.format or "") != "JPEG"
            if need:
                r = requests.get(avatar_url, timeout=10,
                                 headers={"User-Agent": "Mozilla/5.0"})
                r.raise_for_status()
                from io import BytesIO
                im = Image.open(BytesIO(r.content)).convert("RGB")
                im.thumbnail((300, 300))
                im.save(out, "JPEG", quality=90)
                try:
                    _os.chmod(out, 0o644)
                except Exception:
                    pass
        except Exception:
            if need:
                r = requests.get(avatar_url, timeout=10,
                                 headers={"User-Agent": "Mozilla/5.0"})
                r.raise_for_status()
                with open(out, "wb") as f:
                    f.write(r.content)
        base = str(get_config("PANEL_PUBLIC_URL", "") or "https://bot.bdlxx.com").rstrip("/")
        return f"{base}/panel/covers/avatar_{qq}.jpg"
    except Exception as e:
        plog("warn", f"头像转存失败，直接用原 URL: {e}")
        return avatar_url


def _marry_keyboard():
    """卡片下方两个指令按钮：点后把「@依星 娶群友/闹离婚」填进输入框，按发送执行。

    2026-12-27：按钮文案/发出去的命令都跟 commands.* 走（之前写死 → 改了触发词按钮就失效）。
    """
    def btn(bid, label, command):
        return {"id": bid,
                "render_data": {"label": label, "style": 1},
                "action": {"type": 2, "data": command, "enter": True,
                           "permission": {"type": 2}}}
    mo = cmd("my_object", "我的对象")
    mt = cmd("marry_t", "娶")
    mft = cmd("marry_ft", "嫁")
    mg = cmd("marry", "娶群友")
    dv = cmd("divorce", "闹离婚")
    return {"content": {"rows": [
        {"buttons": [btn("my_object", mo, mo),
                     btn("marry_at", mt + "@", mt + " "),
                     btn("marry_at_f", mft + "@", mft + " ")]},
        {"buttons": [btn("marry", mg, mg),
                     btn("divorce", dv, dv)]}]}}


def _send_marry_card(event, text, avatar_url=""):
    """官方可主动发送时发一条 markdown 卡（文字+可选头像+两个按钮）；否则返回 False。"""
    try:
        if not official_bound(event) or prefer_transport(event) != "official":
            return False
        content = str(text)
        sender = event.get("sender") or {}
        nick = str(sender.get("card") or sender.get("nickname") or "").strip()
        if nick:
            content = f"@{nick}\n{content}"
        if avatar_url:
            qq = ""
            try:
                m = re.search(r"nk=(\d+)", avatar_url)
                qq = m.group(1) if m else ""
            except Exception:
                pass
            img = _public_avatar(avatar_url, qq) if qq else avatar_url
            # 官方素材上传：qqbot-media://image/v1/... 90 天滑动有效，避免外链过期
            if qq and img.startswith("http"):
                try:
                    import os as _os
                    root = _pd_home_dir()
                    fp = _os.path.join(root, "web", "panel", "covers", f"avatar_{qq}.jpg")
                    with open(fp, "rb") as f:
                        ref = upload_markdown_image(f.read())
                    if ref:
                        img = ref
                except Exception as e:
                    plog("warn", f"头像上传官方素材失败，继续用面板图床: {e}")
            content += f"\n\n![头像 #200px #200px]({img})"
        send_message(event, [{"type": "markdown",
                              "data": {"content": content,
                                       "keyboard": _marry_keyboard()}}])
        return True
    except Exception as e:
        plog("warn", f"发送结婚 markdown 卡失败，回退普通消息: {e}")
        return False


def _reply(event, message):
    """结婚插件所有回复：官方可发时统一走带按钮的 markdown 卡片，否则原样发送。"""
    if isinstance(message, str) and prefer_transport(event) == "official":
        try:
            if _send_marry_card(event, message):
                return True
        except Exception as e:
            plog("warn", f"结婚卡片发送失败，回退普通消息: {e}")
    return send_message(event, message)


def cache_avatar(avatar_url, qq):
    """下载头像到 NapCat 缓存目录，返回容器内路径；失败则返回原 URL"""
    try:
        cache_dir = _get_cache_dir()
        url_hash = hashlib.md5(avatar_url.encode()).hexdigest()
        filename = url_hash + ".jpg"
        filepath = os.path.join(cache_dir, filename)
        container_path = f"/app/cache/images/{filename}"

        # 已有缓存直接用
        if os.path.exists(filepath) and os.path.getsize(filepath) > 1024:
            return container_path

        # 下载头像
        headers = {'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36'}
        r = requests.get(avatar_url, headers=headers, timeout=8)
        if r.status_code == 200 and len(r.content) > 1024:
            with open(filepath, 'wb') as f:
                f.write(r.content)
            return container_path
        return avatar_url
    except Exception as e:
        print(f"[结婚] 头像缓存失败: {e}")
        return avatar_url
# ========== 插件元数据（SDK 规范）==========
__plugin_name_cn__ = "结婚插件"
__plugin_name_en__ = "marry"
__plugin_version__ = "1.0.1"
__plugin_desc__ = "群内每日结婚/离婚系统"
__plugin_author__ = "NestBot"
__supported_modes__ = ["napcat", "dual", "official"]
__required_capabilities__ = ["image"]                  # 头像图（官方走 markdown 图，NapCat 走 image 段）


# ============================================================================
# 可配置项声明（面板据此**自动生成表单**，见 web/config_schema.py）
#   · 字段名 → 控件类型；path 是值在配置文件里的位置（settings.foo / commands.bar）
#   · label/help/group 是面板上直接显示的中文；advanced 折叠进「高级选项」
#   · 纯元数据，不改变插件任何行为；未声明的插件面板会按当前值自动推断
# ============================================================================

__config_schema__ = {
    # ---------------- 指令关键词（commands.*）----------------
    "cmd_enable": {
        "type": "text", "label": "开启结婚", "group": "指令",
        "path": "commands.enable", "default": "开启结婚",
        "help": "触发词：后缀匹配，仅主人可用；群内=开本群，私聊=开全局",
    },
    "cmd_disable": {
        "type": "text", "label": "关闭结婚", "group": "指令",
        "path": "commands.disable", "default": "关闭结婚",
        "help": "触发词：后缀匹配，仅主人可用；群内=关本群，私聊=关全局",
    },
    "cmd_set_prob": {
        "type": "text", "label": "设置结婚概率", "group": "指令",
        "path": "commands.set_prob", "default": "设置结婚概率",
        "help": "触发词：前缀匹配，仅主人可用，用法「设置结婚概率 80」",
    },
    "cmd_set_cd": {
        "type": "text", "label": "设置离婚CD", "group": "指令",
        "path": "commands.set_cd", "default": "设置离婚CD",
        "help": "触发词：前缀匹配，仅主人可用，用法「设置离婚CD 24」",
    },
    "cmd_marry": {
        "type": "text", "label": "娶群友", "group": "指令",
        "path": "commands.marry", "default": "娶群友",
        "help": "触发词：整条消息全等，随机娶一位群友",
    },
    "cmd_marry_f": {
        "type": "text", "label": "嫁群友", "group": "指令",
        "path": "commands.marry_f", "default": "嫁群友",
        "help": "触发词：整条消息全等，随机嫁给一位群友",
    },
    "cmd_marry_t": {
        "type": "text", "label": "指定娶", "group": "指令",
        "path": "commands.marry_t", "default": "娶",
        "help": "触发词：前缀匹配，后面必须 @ 一个人（如「娶 @某人」）",
    },
    "cmd_marry_ft": {
        "type": "text", "label": "指定嫁", "group": "指令",
        "path": "commands.marry_ft", "default": "嫁",
        "help": "触发词：前缀匹配，后面必须 @ 一个人（如「嫁 @某人」）",
    },
    "cmd_divorce": {
        "type": "text", "label": "闹离婚", "group": "指令",
        "path": "commands.divorce", "default": "闹离婚",
        "help": "触发词：整条消息全等",
    },
    "cmd_my_object": {
        "type": "text", "label": "我的对象", "group": "指令",
        "path": "commands.my_object", "default": "我的对象",
        "help": "触发词：整条消息全等，查看今天的对象（带头像）",
    },

    # ---------------- 参数（settings.*）----------------
    "setting_enabled": {
        "type": "bool", "label": "插件总开关", "group": "参数",
        "path": "settings.enabled",
        "help": "全局总开关，关闭后所有群都不再响应（分群开关见「群组管理」）",
        "default": True,
    },
    "setting_success_rate": {
        "type": "number", "label": "结婚成功率", "group": "参数",
        "path": "settings.success_rate", "default": 80,
        "min": 0, "max": 100, "step": 1, "unit": "%",
        "help": "0=永远失败，100=必定成功；当前配置文件里没有这一项，属默认值",
    },
    "setting_divorce_cd_hours": {
        "type": "number", "label": "离婚冷却", "group": "参数",
        "path": "settings.divorce_cd_hours", "min": 0, "max": 720, "unit": "小时",
        "help": "离婚后要等多久才能再次离婚；允许小数（如 0.25 = 15 分钟），故未设置步长",
        "default": 0.25,
    },

    # ---------------- 回复模板（replies.*）----------------
    "reply_only_group": {
        "type": "text", "label": "仅群内可用", "group": "回复模板",
        "path": "replies.only_group", "default": "该功能只能在群内使用。", "help": "无占位符",
    },
    "reply_no_members": {
        "type": "text", "label": "取不到群成员", "group": "回复模板",
        "path": "replies.no_members", "default": "无法获取群成员列表，请稍后再试。", "help": "无占位符",
    },
    "reply_already_married": {
        "type": "text", "label": "今天已有对象", "group": "回复模板",
        "path": "replies.already_married", "default": "你今天已经有对象了，不能再次结婚。", "help": "无占位符",
    },
    "reply_no_one_left": {
        "type": "text", "label": "群内无人可选", "group": "回复模板",
        "path": "replies.no_one_left", "default": "群内所有其他成员今天都有对象了，明天再试吧。", "help": "无占位符",
    },
    "reply_self_marry": {
        "type": "text", "label": "不能娶嫁自己", "group": "回复模板",
        "path": "replies.self_marry", "default": "不能娶/嫁自己哦。", "help": "无占位符",
    },
    "reply_not_in_group": {
        "type": "text", "label": "对方不在本群", "group": "回复模板",
        "path": "replies.not_in_group", "default": "对方不在本群，无法结婚。", "help": "无占位符",
    },
    "reply_target_married": {
        "type": "text", "label": "对方已有对象", "group": "回复模板",
        "path": "replies.target_married", "default": "对方今天已经有对象了，不能娶/嫁。", "help": "无占位符",
    },
    "reply_failed": {
        "type": "text", "label": "表白失败", "group": "回复模板",
        "path": "replies.failed", "default": "表白失败，对方拒绝了你的求婚。", "help": "无占位符",
    },
    "reply_just_married": {
        "type": "text", "label": "你刚结过婚", "group": "回复模板",
        "path": "replies.just_married", "default": "你刚刚已经结婚了，请稍后再试。", "help": "无占位符",
    },
    "reply_target_just_married": {
        "type": "text", "label": "对方刚结过婚", "group": "回复模板",
        "path": "replies.target_just_married", "default": "对方刚刚有了对象，请稍后再试。", "help": "无占位符",
    },
    "reply_divorce_cooldown": {
        "type": "text", "label": "离婚冷却中", "group": "回复模板",
        "path": "replies.divorce_cooldown", "default": "你刚刚离过婚，请等待 {hours} 小时 {minutes} 分钟后再离婚。",
        "help": "占位符：{hours} 剩余小时、{minutes} 剩余分钟（花括号写法，勿改成方括号）",
    },
    "reply_no_divorce": {
        "type": "text", "label": "今天没有对象", "group": "回复模板",
        "path": "replies.no_divorce", "default": "你今天都没有对象，离什么婚？", "help": "无占位符",
    },
    "reply_divorce_success": {
        "type": "text", "label": "离婚成功", "group": "回复模板",
        "path": "replies.divorce_success", "default": "离婚成功，你可以重新开始新的恋情了。", "help": "无占位符",
    },
    "reply_no_object": {
        "type": "text", "label": "今天还没有对象", "group": "回复模板",
        "path": "replies.no_object", "default": "你今天还没有对象哦。", "help": "无占位符",
    },
    "reply_master_only": {
        "type": "text", "label": "仅主人（概率）", "group": "回复模板",
        "path": "replies.master_only", "default": "只有主人或管理员才能设置概率。", "help": "无占位符",
    },
    "reply_master_only_cd": {
        "type": "text", "label": "仅主人（CD）", "group": "回复模板",
        "path": "replies.master_only_cd", "default": "只有主人或管理员才能设置CD。", "help": "无占位符",
    },
    "reply_format_prob": {
        "type": "text", "label": "概率格式错误", "group": "回复模板",
        "path": "replies.format_prob", "default": "格式错误：设置结婚概率 数字", "help": "无占位符",
    },
    "reply_prob_range": {
        "type": "text", "label": "概率超出范围", "group": "回复模板",
        "path": "replies.prob_range", "default": "概率必须在0-100之间。", "help": "无占位符",
    },
    "reply_prob_set": {
        "type": "text", "label": "概率设置成功", "group": "回复模板",
        "path": "replies.prob_set", "default": "结婚成功率已设置为 {rate}%",
        "help": "占位符：{rate} 新概率（花括号写法）",
    },
    "reply_format_cd": {
        "type": "text", "label": "CD格式错误", "group": "回复模板",
        "path": "replies.format_cd", "default": "格式错误：设置离婚CD 小时", "help": "无占位符",
    },
    "reply_cd_non_neg": {
        "type": "text", "label": "CD不能为负", "group": "回复模板",
        "path": "replies.cd_non_neg", "default": "CD必须是非负数。", "help": "无占位符",
    },
    "reply_cd_set": {
        "type": "text", "label": "CD设置成功", "group": "回复模板",
        "path": "replies.cd_set", "default": "离婚CD已设置为 {hours} 小时",
        "help": "占位符：{hours} 新的冷却小时数（花括号写法）",
    },
    "reply_not_number": {
        "type": "text", "label": "请输入数字", "group": "回复模板",
        "path": "replies.not_number", "default": "请输入数字。", "help": "设置概率/CD 时输入非法共用一个模板",
    },

    "reply_marry_success": {
        "type": "text", "label": "结婚成功（娶）", "group": "回复模板",
        "path": "replies.marry_success",
        "help": "占位符：{nick} 对方昵称、{qq} 对方 QQ",
        "default": "恭喜你！今天你娶了老婆 {nick}({qq})，祝你们幸福！",
    },
    "reply_marry_f_success": {
        "type": "text", "label": "结婚成功（嫁）", "group": "回复模板",
        "path": "replies.marry_f_success",
        "help": "占位符：{nick} 对方昵称、{qq} 对方 QQ",
        "default": "恭喜你！今天你嫁给了老公 {nick}({qq})，祝你们幸福！",
    },
    "reply_object_display": {
        "type": "text", "label": "我的对象显示", "group": "回复模板",
        "path": "replies.object_display",
        "help": "占位符：{role} 老婆/老公、{nick} 对方昵称、{qq} 对方 QQ",
        "default": "今天你的{role}是 {nick}({qq})",
    },
    "reply_enable_group": {
        "type": "text", "label": "本群开启回执", "group": "回复模板",
        "path": "replies.enable_group", "help": "无占位符", "default": "结婚已在本群开启",
    },
    "reply_enable_global": {
        "type": "text", "label": "全局开启回执", "group": "回复模板",
        "path": "replies.enable_global", "help": "无占位符", "default": "结婚已开启",
    },
    "reply_disable_group": {
        "type": "text", "label": "本群关闭回执", "group": "回复模板",
        "path": "replies.disable_group", "help": "无占位符", "default": "结婚已在本群关闭",
    },
    "reply_disable_global": {
        "type": "text", "label": "全局关闭回执", "group": "回复模板",
        "path": "replies.disable_global", "help": "无占位符", "default": "结婚已关闭",
    },

    # ---------------- 元数据（自动生成/只读）----------------
    "command_labels": {
        "type": "json", "label": "指令标签映射", "group": "其它",
        "path": "command_labels", "advanced": True, "readonly": True, "rows": 6,
        "help": "插件启动时自动写入的「触发词 → 指令中文名」映射，供面板显示可读名称；只读",
        "default": {"开启结婚": "开启结婚", "关闭结婚": "关闭结婚", "设置结婚概率": "设置结婚概率", "设置离婚CD": "设置离婚CD", "娶群友": "娶群友", "嫁群友": "嫁群友", "娶": "指定娶", "嫁": "指定嫁", "闹离婚": "闹离婚", "我的对象": "我的对象"},
    },
}

# ===========================================


# ========== 可配置命令和回复 ==========
_CFG_FILE = os.path.join(_pd_data_dir(), "marry_config.json")
_CFG = {}


def _load_cfg():
    """从配置文件加载配置到内存"""
    global _CFG
    try:
        if os.path.exists(_CFG_FILE):
            with open(_CFG_FILE, 'r', encoding='utf-8') as fh:
                _CFG = json.load(fh)
        else:
            _CFG = {}
    except Exception:
        pass  # 解析失败保留旧配置


def _l():
    """读取内存中的配置（热更新由后台定时器完成，处理消息零开销）"""
    return _CFG


# 配置热更新：每 5 秒检查配置文件，变化自动重载（保存后自动生效）
_CFG_MTIME = 0


def _ensure_fresh():
    global _CFG_MTIME
    try:
        mtime = os.stat(_CFG_FILE).st_mtime_ns
        if mtime != _CFG_MTIME:
            _CFG_MTIME = mtime
            _load_cfg()
    except Exception:
        pass


def reload_config():
    """Web 端保存配置后由主程序（SIGUSR1）通知调用，立即重新加载配置"""
    _load_cfg()

_load_cfg()

def cmd(k, d=None):
    return _CFG.get('commands', {}).get(k) or d

def rep(k, d='', **kw):
    r = _CFG.get('replies', {}).get(k) or d
    if r and kw:
        try:
            return r.format(**kw)
        except Exception:
            return r
    return r or d

def setting(k, d=None):
    v = _CFG.get('settings', {}).get(k)
    return v if v is not None else d

def _save():
    with open(_CFG_FILE, "w", encoding="utf-8") as f:
        json.dump(_CFG, f, ensure_ascii=False, indent=2)
    try:
        os.chmod(_CFG_FILE, 0o600)
    except Exception:
        pass


MASTER_QQ = get_master_qq()
NAPCAT_HTTP = get_napcat_http()
ACCESS_TOKEN = get_access_token()

DATA_DIR = _pd_data_dir()
os.makedirs(DATA_DIR, exist_ok=True)

MARRIAGE_FILE = os.path.join(DATA_DIR, "marriage.json")
CD_FILE = os.path.join(DATA_DIR, "marriage_cd.json")


def _write_json(path, data):
    """写入 JSON，保留文件中原有的 _note 备注"""
    note = None
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                note = json.load(f).get("_note")
        except Exception:
            pass
    if note:
        data["_note"] = note
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)

def _purge_old_days(data):
    today = get_today_key()
    for group_key in list(data.keys()):
        if group_key == "_note":
            continue
        days = data.get(group_key, {})
        for date_key in list(days.keys()):
            if date_key != today:
                del days[date_key]
        if not days:
            del data[group_key]
        else:
            data[group_key] = days
    return data

def load_marriage():
    if not os.path.exists(MARRIAGE_FILE):
        return {}
    try:
        with open(MARRIAGE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        data.pop("_note", None)
        _purge_old_days(data)
        return data
    except Exception as e:
        plog("error", f"加载婚姻数据失败: {e}")
        return {}

def save_marriage(data):
    _purge_old_days(data)
    _write_json(MARRIAGE_FILE, data)

def load_cd():
    if os.path.exists(CD_FILE):
        try:
            with open(CD_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                data.pop("_note", None)
                return data
        except Exception:
            return {}
    return {}

def save_cd(data):
    _write_json(CD_FILE, data)

def get_today_key():
    # 2026-12-04：统一走 utils.timeutil（北京时间；无 tzdata 也能用）
    return _tz_today()

def get_group_members(group_id):
    try:
        from utils.api import http_get
        data = http_get("get_group_member_list", {"group_id": str(group_id)}) or {}
        if data.get("status") == "ok" and data.get("retcode") == 0:
            return data.get("data", [])
        return []
    except Exception as e:
        plog("error", f"获取群成员失败: {e}")
        return []

def is_master(user_id):
    """主人（每次实时读 config.json）"""
    try:
        ml = get_master_qq() or []
    except Exception:
        ml = []
    if not isinstance(ml, (list, tuple, set)):
        ml = [ml]
    return str(user_id) in {str(m).strip() for m in ml}


def _admin_qqs():
    """全插件通用的管理员（面板「设置」→ 管理员 QQ → config.json 的 ADMIN_QQ）"""
    try:
        raw = get_config("ADMIN_QQ", []) or []
    except Exception:
        raw = []
    if not isinstance(raw, (list, tuple, set)):
        raw = [raw]
    return {str(x).strip() for x in raw if str(x).strip()}


def is_admin(user_id):
    return str(user_id) in _admin_qqs()


def is_privileged(user_id):
    """主人或管理员"""
    return is_master(user_id) or is_admin(user_id)

def extract_at(event):
    """取第一个「被 @ 的人」；跳过机器人自己（官方/NapCat 都会把机器人放进 at 段）。"""
    skip = {"all", "0"}
    try:
        skip.add(str(event.get("self_id") or ""))
    except Exception:
        pass
    for key in ("BOT_QQ",):
        try:
            v = get_config(key, "")
            if v:
                skip.add(str(v))
        except Exception:
            pass
    # 双接入：官方机器人 QQ / NapCat 机器人 QQ 按当前账号配置动态跳过（P2-14）
    for key in ("QQ_AUTOBIND_SELF_QQ", "BOT_QQ"):
        try:
            v = get_config(key, "")
            if v:
                skip.add(str(v))
        except Exception:
            pass
    for seg in event.get("message", []):
        if seg.get("type") != "at":
            continue
        qq = str((seg.get("data") or {}).get("qq") or "")
        if not qq or qq in skip:
            continue
        return qq
    return None

def handle_marriage(event, target_qq=None, mode="娶"):
    if event.get("message_type") != "group":
        _reply(event, rep("only_group", "该功能只能在群内使用。"))
        return True

    user_id = str(event.get("user_id") or "")
    group_id = event.get("group_id")

    members = get_group_members(group_id)
    if not members:
        _reply(event, rep("no_members", "无法获取群成员列表，请稍后再试。"))
        return True

    marriage_data = load_marriage()
    today = get_today_key()
    group_key = str(group_id)
    if group_key not in marriage_data:
        marriage_data[group_key] = {}
    if today not in marriage_data[group_key]:
        marriage_data[group_key][today] = {}

    if str(user_id) in marriage_data[group_key][today]:
        _reply(event, rep("already_married", "你今天已经有对象了，不能再次结婚。"))
        return True

    if target_qq is None:
        occupied = set(marriage_data[group_key][today].keys())
        available = [m for m in members
                     if str(m.get("user_id")) != user_id
                     and str(m.get("user_id")) not in occupied]
        if not available:
            _reply(event, rep("no_one_left", "群内所有其他成员今天都有对象了，明天再试吧。"))
            return True
        target = random.choice(available)
        target_qq = target.get("user_id")
        target_nick = target.get("nickname", "")
    else:
        if str(target_qq) == str(user_id):
            _reply(event, rep("self_marry", "不能娶/嫁自己哦。"))
            return True
        target_info = next((m for m in members if str(m.get("user_id")) == str(target_qq)), None)
        if not target_info:
            _reply(event, rep("not_in_group", "对方不在本群，无法结婚。"))
            return True
        target_nick = target_info.get("nickname", "")
        if str(target_qq) in marriage_data[group_key][today]:
            _reply(event, rep("target_married", "对方今天已经有对象了，不能娶/嫁。"))
            return True

    success_rate = setting("success_rate", 80)
    if random.randint(1, 100) > success_rate:
        _reply(event, rep("failed", "表白失败，对方拒绝了你的求婚。"))
        return True

    marriage_data = load_marriage()
    marriage_data.setdefault(group_key, {}).setdefault(today, {})

    if str(user_id) in marriage_data[group_key][today]:
        _reply(event, rep("just_married", "你刚刚已经结婚了，请稍后再试。"))
        return True
    if str(target_qq) in marriage_data[group_key][today]:
        _reply(event, rep("target_just_married", "对方刚刚有了对象，请稍后再试。"))
        return True

    marriage_data[group_key][today][str(user_id)] = {"qq": target_qq, "mode": mode}
    inverse_mode = "嫁" if mode == "娶" else "娶"
    marriage_data[group_key][today][str(target_qq)] = {"qq": user_id, "mode": inverse_mode}
    save_marriage(marriage_data)

    avatar_url = f"https://q1.qlogo.cn/g?b=qq&nk={target_qq}&s=640"
    avatar_file = cache_avatar(avatar_url, target_qq)
    if mode == "娶":
        line = rep("marry_success",
                   "恭喜你！今天你娶了老婆 {nick}({qq})，祝你们幸福！",
                   nick=target_nick, qq=target_qq)
    else:
        line = rep("marry_f_success",
                   "恭喜你！今天你嫁给了老公 {nick}({qq})，祝你们幸福！",
                   nick=target_nick, qq=target_qq)
    if _send_marry_card(event, line, avatar_url):
        return True
    msg_segments = [
        {"type": "at", "data": {"qq": str(user_id)}},
        {"type": "text", "data": {"text": f" {line} "}},
        {"type": "image", "data": {"file": avatar_file}},
    ]
    _reply(event, msg_segments)
    return True

def handle_divorce(event):
    user_id = event.get("user_id")
    group_id = event.get("group_id")
    if not group_id:
        _reply(event, rep("only_group", "该功能只能在群内使用。"))
        return True

    cd_data = load_cd()
    user_cd = cd_data.get(str(user_id))
    if user_cd and user_cd > time.time():
        remaining = user_cd - time.time()
        hours = int(remaining // 3600)
        minutes = int((remaining % 3600) // 60)
        _reply(event, rep("divorce_cooldown", "你刚刚离过婚，请等待 {hours} 小时 {minutes} 分钟后再离婚。", hours=hours, minutes=minutes))
        return True

    marriage_data = load_marriage()
    today = get_today_key()
    group_key = str(group_id)
    if group_key not in marriage_data or today not in marriage_data[group_key]:
        _reply(event, rep("no_divorce", "你今天都没有对象，离什么婚？"))
        return True

    if str(user_id) not in marriage_data[group_key][today]:
        _reply(event, rep("no_divorce", "你今天都没有对象，离什么婚？"))
        return True

    partner = marriage_data[group_key][today][str(user_id)]
    partner_qq = partner.get("qq") if isinstance(partner, dict) else partner
    del marriage_data[group_key][today][str(user_id)]
    if str(partner_qq) in marriage_data[group_key][today]:
        del marriage_data[group_key][today][str(partner_qq)]
    save_marriage(marriage_data)

    cd_data[str(user_id)] = time.time() + setting("divorce_cd_hours", 24) * 3600
    save_cd(cd_data)

    divorce_text = rep("divorce_success", "离婚成功，你可以重新开始新的恋情了。")
    _reply(event, divorce_text)
    return True

def handle_my_object(event):
    user_id = event.get("user_id")
    group_id = event.get("group_id")
    if not group_id:
        _reply(event, rep("only_group", "该功能只能在群内使用。"))
        return True

    marriage_data = load_marriage()
    today = get_today_key()
    group_key = str(group_id)
    if group_key not in marriage_data or today not in marriage_data[group_key] or str(user_id) not in marriage_data[group_key][today]:
        _reply(event, rep("no_object", "你今天还没有对象哦。"))
        return True

    target_qq = marriage_data[group_key][today][str(user_id)]
    if isinstance(target_qq, dict):
        mode = target_qq.get("mode", "娶")
        target_qq = target_qq["qq"]
    else:
        mode = "娶"
    members = get_group_members(group_id)
    target_info = next((m for m in members
                        if str(m.get("user_id")) == str(target_qq)), None)
    target_nick = target_info.get("nickname", "") if target_info else "未知"

    caller_role = "老公" if mode == "娶" else "老婆"
    partner_role = "老婆" if mode == "娶" else "老公"

    avatar_url = f"https://q1.qlogo.cn/g?b=qq&nk={target_qq}&s=640"
    avatar_file = cache_avatar(avatar_url, target_qq)
    line = rep("object_display", "今天你的{role}是 {nick}({qq})",
               role=partner_role, nick=target_nick, qq=target_qq)
    if _send_marry_card(event, line, avatar_url):
        return True
    msg_segments = [
        {"type": "at", "data": {"qq": str(user_id)}},
        {"type": "text", "data": {"text": f" {line} "}},
        {"type": "image", "data": {"file": avatar_file}}
    ]
    _reply(event, msg_segments)
    return True

def handle_set_prob(event):
    if not is_privileged(event.get("user_id")):
        _reply(event, rep("master_only", "只有主人或管理员才能设置概率。"))
        return True
    parts = event.get("raw_message", "").split()
    if len(parts) != 2:
        _reply(event, rep("format_prob", "格式错误：设置结婚概率 数字"))
        return True
    try:
        rate = int(parts[1])
        if 0 <= rate <= 100:
            _l()
            _CFG.setdefault("settings", {})["success_rate"] = rate
            _save()
            _reply(event, rep("prob_set", "结婚成功率已设置为 {rate}%", rate=rate))
        else:
            _reply(event, rep("prob_range", "概率必须在0-100之间。"))
    except Exception:
        _reply(event, rep("not_number", "请输入数字。"))
    return True

def handle_set_cd(event):
    if not is_privileged(event.get("user_id")):
        _reply(event, rep("master_only_cd", "只有主人或管理员才能设置CD。"))
        return True
    parts = event.get("raw_message", "").split()
    if len(parts) != 2:
        _reply(event, rep("format_cd", "格式错误：设置离婚CD 小时"))
        return True
    try:
        hours = float(parts[1])
        if hours >= 0:
            _l()
            _CFG.setdefault("settings", {})["divorce_cd_hours"] = hours
            _save()
            _reply(event, rep("cd_set", "离婚CD已设置为 {hours} 小时", hours=hours))
        else:
            _reply(event, rep("cd_non_neg", "CD必须是非负数。"))
    except Exception:
        _reply(event, rep("not_number", "请输入数字。"))
    return True

# ============ 指令注册表（集中定义，一眼可读）============
registry = CommandRegistry("结婚")


_MARRY_LOCK = threading.Lock()   # 后台线程串行：结婚数据是读-改-写 JSON，原来同步调用天然串行


def _spawn(target, *args):
    """daemon 后台线程：异常只记日志（收线程不阻塞）；用 _MARRY_LOCK 串行保数据一致"""
    def _run():
        try:
            with _MARRY_LOCK:
                target(*args)
        except Exception as e:
            plog("error", f"后台任务异常: {type(e).__name__}: {e}")
    threading.Thread(target=_run, daemon=True).start()


def _cmd_enable(event, raw, kw):
    if event.get("message_type") == "group":
        _pt_set(event.get("group_id"), "marry", True)
        _reply(event, rep("enable_group", "结婚已在本群开启"))
    else:
        _CFG.setdefault("settings", {})["enabled"] = True
        _save()
        _reply(event, rep("enable_global", "结婚已开启"))
    return True


def _cmd_disable(event, raw, kw):
    if event.get("message_type") == "group":
        _pt_set(event.get("group_id"), "marry", False)
        _reply(event, rep("disable_group", "结婚已在本群关闭"))
    else:
        _CFG.setdefault("settings", {})["enabled"] = False
        _save()
        _reply(event, rep("disable_global", "结婚已关闭"))
    return True


def _cmd_set_prob(event, raw, kw):
    return handle_set_prob(event)


def _cmd_set_cd(event, raw, kw):
    return handle_set_cd(event)


def _cmd_marry(event, raw, kw):
    _spawn(handle_marriage, event)             # 要拉群成员/头像：后台线程
    return True


def _cmd_marry_f(event, raw, kw):
    _spawn(handle_marriage, event, None, "嫁")
    return True


def _cmd_marry_t(event, raw, kw):
    at_qq = extract_at(event)
    if at_qq is None:
        return False
    _spawn(handle_marriage, event, at_qq, "娶")
    return True


def _cmd_marry_ft(event, raw, kw):
    at_qq = extract_at(event)
    if at_qq is None:
        return False
    _spawn(handle_marriage, event, at_qq, "嫁")
    return True


def _cmd_divorce(event, raw, kw):
    _spawn(handle_divorce, event)              # 也会发 _reply 卡片（写图/上传素材）
    return True


def _cmd_my_object(event, raw, kw):
    _spawn(handle_my_object, event)           # 拉群成员+头像：后台线程
    return True


# 注册指令：名称 / 触发词 / 描述 / 处理函数 / 权限 / 匹配方式
registry.register("开启结婚", [cmd("enable", "开启结婚")], "开启结婚系统（群内=本群，私聊=全局）", _cmd_enable, master_only=True, kind="suffix")
registry.register("关闭结婚", [cmd("disable", "关闭结婚")], "关闭结婚系统（群内=本群，私聊=全局）", _cmd_disable, master_only=True, kind="suffix")
registry.register("设置结婚概率", [cmd("set_prob", "设置结婚概率")], "设置结婚成功率（如：设置结婚概率 80）", _cmd_set_prob, master_only=True, kind="prefix")
registry.register("设置离婚CD", [cmd("set_cd", "设置离婚CD")], "设置离婚冷却时间（如：设置离婚CD 24）", _cmd_set_cd, master_only=True, kind="prefix")
registry.register("娶群友", [cmd("marry", "娶群友")], "在群里娶群友", _cmd_marry)
registry.register("嫁群友", [cmd("marry_f", "嫁群友")], "在群里嫁群友", _cmd_marry_f)
registry.register("指定娶", [cmd("marry_t", "娶")], "娶指定的人（如：娶 @某人）", _cmd_marry_t, kind="prefix")
registry.register("指定嫁", [cmd("marry_ft", "嫁")], "嫁给指定的人（如：嫁 @某人）", _cmd_marry_ft, kind="prefix")
registry.register("闹离婚", [cmd("divorce", "闹离婚")], "与对象离婚", _cmd_divorce)
registry.register("我的对象", [cmd("my_object", "我的对象")], "查看当前对象", _cmd_my_object)

# 同步指令中文名到配置（Web 面板展示可读指令名）
_CFG.setdefault("command_labels", {}).update(registry.labels())
_save()


def handle(event):
    if event.get("post_type") != "message" or event.get("message_type") != "group":
        return False

    raw_msg = event.get("raw_message", "").strip()
    # 按钮点后是「@依星 娶群友」，去掉开头的 @机器人 再匹配指令
    # 官方/NapCat 的 raw_message 里 @ 可能是 [CQ:at,qq=...] 文本，不是真 at 段
    raw_msg = re.sub(r"^(?:\[CQ:at,[^\]]+\]\s*)+", "", raw_msg).strip()
    raw_msg = re.sub(r"^@\S+\s*", "", raw_msg).strip()
    if any(k in raw_msg for k in ("我的对象", "娶", "嫁", "离婚")):
        plog("info", f"收到命令 raw={raw_msg!r} gid={event.get('group_id')} uid={event.get('user_id')}")
    user_id = event.get("user_id")

    _l()
    # 特权指令（开关/设置：主人 + 管理员，注册表统一分发）
    if registry.dispatch(event, raw_msg, is_privileged(user_id), master_cmds_only=True):
        return True

    if not setting("enabled", True):
        return False
    # 分群检查
    if event.get("message_type") == "group" and not _pt_enabled(event.get("group_id"), "marry"):
        return False

    # 玩家指令（娶/嫁/离婚/我的对象，注册表统一分发）
    if registry.dispatch(event, raw_msg, is_privileged(user_id)):
        return True
    if any(k in raw_msg for k in ("我的对象", "娶", "嫁", "离婚")):
        plog("warn", f"命令未匹配 raw={raw_msg!r}")
    return False
