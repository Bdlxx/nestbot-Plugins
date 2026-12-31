# -*- coding: utf-8 -*-
"""表情包 / TTS 语音 / 分段发送 / 引用解析 / 图片下载（A-1 阶段 5）。

状态统一从 .state._STATE 读；判图用 .models；配置落盘用 .config（`_atomic_write_json`）；
仍留在顶层的会话键 `get_session_key` 经 `bind(host_globals)` + `_h("name")` 注入。
"""
import base64
import hashlib
import io
import json
import os
import random
import re
import subprocess
import tempfile
import threading
import time

import requests

from utils.api import send_message, ws_send, ws_delete_msg, http_get

from . import models as _models
from .config import _atomic_write_json
from .state import _STATE

try:
    from utils.paths import data_dir as _pd_data_dir
except Exception:
    def _pd_data_dir():
        return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data")

_HOST = None


def bind(host):
    """顶层 pseudo_persona 在 import 期调用，传入 globals()。"""
    global _HOST
    _HOST = host


def _h(name):
    try:
        return _HOST[name]
    except Exception as e:
        raise RuntimeError(f"media: 未注入的顶层 helper {name}") from e


# ============ 表情包（本地库 → [表情:标签]，daemon 无关，纯插件内） ============
_STICKER_DIR = os.path.join(_pd_data_dir(), "stickers")


_STICKER_INDEX = os.path.join(_STICKER_DIR, "stickers.json")   # 索引跟图放在一起，目录自成一体


_STICKER_ROT_FILE = os.path.join(_STICKER_DIR, "sticker_rot.json")  # 轮转/近期记录（独立于索引，避免与自动入库互相覆盖）


_STICKER_MAX_KB = 400          # 单张上限：base64 帧别太大（1.37 倍膨胀）


_STICKER_RECENT_MAX = 30


def _load_sticker_rot():
    """首次使用时载入持久化轮转/近期记录（重启后接着上次的下一张）。"""
    if _STATE._sticker_rot_loaded[0]:
        return _STATE._sticker_state
    _STATE._sticker_rot_loaded[0] = True
    try:
        with open(_STICKER_ROT_FILE, "r", encoding="utf-8") as f:
            sessions = (json.load(f) or {}).get("sessions") or {}
        if isinstance(sessions, dict):
            for k, v in sessions.items():
                if isinstance(v, dict):
                    _STATE._sticker_state[str(k)] = {
                        "last": float(v.get("last") or 0),
                        "rot": dict(v.get("rot") or {}),
                        "recent": list(v.get("recent") or []),
                    }
    except Exception:
        pass
    return _STATE._sticker_state


def _save_sticker_rot():
    """原子写回轮转/近期记录；失败只打日志，不影响发送。"""
    try:
        now = time.time()
        out = {}
        for k, v in _STATE._sticker_state.items():
            if not isinstance(v, dict):
                continue
            last = float(v.get("last") or 0)
            if now - last > 7 * 86400:      # 7 天不活跃的会话不再持久化
                continue
            out[str(k)] = {
                "last": last,
                "rot": dict(v.get("rot") or {}),
                "recent": list(v.get("recent") or []),
            }
        _atomic_write_json(_STICKER_ROT_FILE, {"version": 1, "sessions": out})
    except Exception as e:
        print(f"[AI对话] 表情轮转持久化失败: {e}")



# ============ 语音（本地 TTS，piper）============
_TTS_WORKER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tts_worker.py")


_TTS_TMP = os.path.join(_pd_data_dir(), "tts_cache")


_VOICE_MAX_KB = 1024



try:
    os.makedirs(_TTS_TMP, exist_ok=True)
except Exception:
    _TTS_TMP = os.path.join(_pd_data_dir())
def _load_stickers(force=False):
    """读 data/stickers/stickers.json（{"tags": {标签: [相对路径]}}）；按 mtime 热更新，失败则视为空库"""
    try:
        mtime = os.path.getmtime(_STICKER_INDEX)
    except Exception:
        _STATE._sticker_tags, _STATE._sticker_mtime = {}, 0
        return _STATE._sticker_tags
    if not force and mtime == _STATE._sticker_mtime:
        return _STATE._sticker_tags
    tags = {}
    try:
        with open(_STICKER_INDEX, "r", encoding="utf-8") as f:
            raw = json.load(f)
        for tag, files in (raw.get("tags") or {}).items():
            good = []
            for rel in files or []:
                p = os.path.normpath(os.path.join(_STICKER_DIR, rel))
                try:
                    if os.path.isfile(p) and os.path.getsize(p) <= _STICKER_MAX_KB * 1024:
                        good.append(p)
                except Exception:
                    continue
            if good:
                tags[str(tag)] = good
    except Exception as e:
        print(f"[AI对话] 表情库读取失败: {e}")
        return _STATE._sticker_tags
    _STATE._sticker_tags, _STATE._sticker_mtime = tags, mtime
    print(f"[AI对话] 表情库就绪: {len(tags)} 个标签 / {sum(len(v) for v in tags.values())} 张")
    return tags


def _sticker_pick(tag, session_key):
    """按标签**持久化轮转**取图：首次随机起点，之后顺序推进并跳过近期发过的图。

    轮转与近期记录写在 data/stickers/sticker_rot.json，重启后接着上次的下一张；
    冷却期跳过的那些**不推进**计数，下次仍从这张开始。
    """
    files = (_load_stickers() or {}).get(tag) or []
    if not files:
        print(f"[AI对话] 表情标签不存在: {tag}")
        return None
    _load_sticker_rot()
    with _STATE._sticker_lock:
        st = _STATE._sticker_state.setdefault(session_key, {"last": 0.0, "rot": {}, "recent": []})
        now = time.time()
        cool = float(_STATE.CONFIG.get("sticker_cooldown_sec", 30) or 0)
        if cool > 0 and (now - float(st.get("last") or 0)) < cool:
            print(f"[AI对话] 表情冷却中，跳过: {tag}")
            return None
        rot = st.get("rot")
        if not isinstance(rot, dict):
            rot = st["rot"] = {}
        recent = st.get("recent")
        if not isinstance(recent, list):
            recent = st["recent"] = []
        win = max(0, int(_STATE.CONFIG.get("sticker_recent_window_sec", 1800) or 0))
        recent = [[str(e[0]), float(e[1])] for e in recent
                  if isinstance(e, (list, tuple)) and len(e) >= 2
                  and (win <= 0 or now - float(e[1]) <= win)]
        st["recent"] = recent
        recent_paths = {p for p, _ in recent}
        n = len(files)
        if tag in rot:
            idx = int(rot[tag]) % n
        else:
            idx = random.randrange(n)     # 新会话 / 首次使用：随机起点，不总从第 1 张开始
        pick, chosen = None, idx
        for off in range(n):
            cand = (idx + off) % n
            if files[cand] not in recent_paths:
                pick, chosen = files[cand], cand
                break
        if pick is None:
            pick, chosen = files[idx], idx   # 窗口内全用过：仍发轮转到的那张
        rot[tag] = (chosen + 1) % n          # 从选中的下一张继续
        st["last"] = now
        st["recent"] = (recent + [[pick, now]])[-_STICKER_RECENT_MAX:]
        st["rot"] = rot
        _save_sticker_rot()
        print(f"[AI对话] 表情轮转: {tag} 第 {chosen + 1}/{n} 张 → {pick}")
    return pick


def _tts_available():
    """TTS 是否可用：开关 + 对应后端的依赖

    piper 要解释器/模型/worker；doujin 要接口地址/密钥/音色（不依赖本地 piper）。
    """
    if not _STATE.CONFIG.get("tts_enabled", True):
        return False
    if _tts_backends() == ["doujin"]:
        return bool((_STATE.CONFIG.get("tts_doujin_url") or "").strip()
                    and (_STATE.CONFIG.get("tts_doujin_key") or "").strip()
                    and (_STATE.CONFIG.get("tts_doujin_voice") or "").strip())
    m = (_STATE.CONFIG.get("tts_model") or "").strip()
    py = (_STATE.CONFIG.get("tts_python") or "").strip()
    return bool(m and py and os.path.isfile(m) and os.path.isfile(py) and os.path.isfile(_TTS_WORKER))


def _tts_backends():
    """按配置给出尝试顺序：auto → [edge, piper]；指定则只有一个（doujin=同人语音 API）"""
    b = (_STATE.CONFIG.get("tts_backend") or "auto").strip().lower()
    if b == "edge":
        return ["edge"]
    if b == "piper":
        return ["piper"]
    if b in ("doujin", "api", "doujin_api"):
        return ["doujin"]
    return ["edge", "piper"]


def _tts_synth(text):
    """按后端顺序合成，返回 (音频路径, 错误)。edge 失败会自动回退 piper（auto 模式）。"""
    text = (text or "").strip()
    if not text:
        return None, "空文本"
    limit = int(_STATE.CONFIG.get("tts_max_chars", 40) or 40)
    if len(text) > limit:
        return None, f"太长({len(text)}>{limit}字)"
    try:
        import subprocess
        import tempfile
        fd, txt = tempfile.mkstemp(suffix=".txt", dir=_TTS_TMP)
        os.close(fd)
        with open(txt, "w", encoding="utf-8") as f:
            f.write(text)
        err = "未知错误"
        for backend in _tts_backends():
            if backend == "doujin":
                _t0 = time.time()
                out, derr = _tts_doujin_synth(text)
                if out:
                    try:
                        os.remove(txt)
                    except Exception:
                        pass
                    print(f"[AI对话] 语音合成(doujin): {len(text)}字 {time.time()-_t0:.1f}s "
                          f"-> {os.path.getsize(out)//1024}KB")
                    return out, None
                err = derr or "未知错误"
                print(f"[AI对话] TTS doujin 失败，试下一个: {err}")
                continue
            out = os.path.join(_TTS_TMP, f"tts_{int(time.time()*1000)}_{random.randint(1000,9999)}"
                                           + (".mp3" if backend == "edge" else ".wav"))
            args = [_STATE.CONFIG.get("tts_python"), _TTS_WORKER, "--backend", backend,
                    "--text-file", txt, "--out", out]
            if backend == "edge":
                args += ["--voice", (_STATE.CONFIG.get("tts_voice") or "zh-CN-XiaoyiNeural")]
            else:
                args += ["--model", _STATE.CONFIG.get("tts_model")]
            _t0 = time.time()
            try:
                r = subprocess.run(args, capture_output=True, text=True,
                                   timeout=max(5, int(_STATE.CONFIG.get("tts_timeout", 60) or 60)))
            except Exception as e:
                err = f"{backend} {type(e).__name__}"
                print(f"[AI对话] TTS {backend} 异常: {e}")
                continue
            if r.returncode == 0 and os.path.exists(out):
                try:
                    os.remove(txt)
                except Exception:
                    pass
                print(f"[AI对话] 语音合成({backend}): {len(text)}字 {time.time()-_t0:.1f}s "
                      f"-> {os.path.getsize(out)//1024}KB")
                return out, None
            err = (r.stderr or r.stdout or "未知错误").strip().splitlines()[-1][:120]
            print(f"[AI对话] TTS {backend} 失败，试下一个: {err}")
        try:
            os.remove(txt)
        except Exception:
            pass
        return None, err
    except Exception as e:
        return None, f"{type(e).__name__}: {e}"



# ============ 语音：同人 AI 语音 API（异步任务：创建 → 轮询 → 下载）============
_TTS_DOUJIN_MIN_GAP = 6.6       # 单次请求最小间隔（秒）；≈9 次/分，给限速留余量


def _doujin_call(url, key, payload, timeout=45):
    """调一次接口（带全局限速）。返回 (http_code, dict)"""
    import requests
    gap = _TTS_DOUJIN_MIN_GAP - (time.time() - _STATE._TTS_DOUJIN_LAST[0])
    if gap > 0:
        time.sleep(gap)          # 主动排队：宁可慢，也不要 429 把整个后端废掉
    _STATE._TTS_DOUJIN_LAST[0] = time.time()
    r = requests.post(url, json=payload, timeout=timeout,
                      headers={"Content-Type": "application/json",
                               "Authorization": f"Bearer {key}"})
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, {"raw": (r.text or "")[:200]}


def _tts_doujin_synth(text):
    """同人语音 API 合成：建任务 → 轮询 → 下载音频。返回 (音频路径, 错误)"""
    import requests
    url = (_STATE.CONFIG.get("tts_doujin_url") or "").strip()
    key = (_STATE.CONFIG.get("tts_doujin_key") or "").strip()
    voice = (_STATE.CONFIG.get("tts_doujin_voice") or "").strip()
    if not url:
        return None, "同人语音未配置接口地址"
    if not key:
        return None, "同人语音未配置密钥"
    if not voice:
        return None, "同人语音未配置音色"
    model = (_STATE.CONFIG.get("tts_doujin_model") or "").strip()
    prompt = (_STATE.CONFIG.get("tts_doujin_prompt") or "").strip()
    poll = max(5, int(_STATE.CONFIG.get("tts_doujin_poll_sec", 7) or 7))
    total = max(30, int(_STATE.CONFIG.get("tts_doujin_timeout", 150) or 150))

    payload = {"text": text, "voice": voice}
    if model:
        payload["model"] = model
    if prompt:
        payload["prompt"] = prompt
    try:
        code, d = _doujin_call(url, key, payload)
    except Exception as e:
        return None, f"建任务异常 {type(e).__name__}"
    # 注意：建任务成功返回的是 HTTP 202（body 里 code 也是 202），别当失败
    if code not in (200, 202) or not isinstance(d, dict):
        return None, f"建任务失败 HTTP {code} {str(d)[:80]}"
    tid = (d.get("data") or {}).get("task_id")
    if not tid:
        return None, f"没有 task_id：{d.get('msg') or str(d)[:80]}"

    t0 = time.time()
    while time.time() - t0 < total:
        time.sleep(poll)
        try:
            code, d = _doujin_call(url, key, {"task_id": tid})
        except Exception as e:
            return None, f"轮询异常 {type(e).__name__}"
        data = d.get("data") or {}
        status = data.get("status")
        if status == "completed":
            audio = (data.get("result") or {}).get("audio_url")
            if not audio:
                return None, "任务完成但没有音频地址"
            try:
                from utils import safe_http
                ext = os.path.splitext(audio.split("?")[0])[1].lower()
                if ext not in (".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac", ".opus", ".silk"):
                    ext = ".mp3"       # 扩展名白名单：禁止 ../ 目录穿越
                body, _ct = safe_http.fetch_bytes(
                    audio, timeout=60, max_bytes=20 * 1024 * 1024,
                    allowed_types=["audio/*", "video/*", "application/octet-stream"])
                out = os.path.join(_TTS_TMP, f"tts_doujin_{int(time.time()*1000)}_"
                                              f"{random.randint(1000, 9999)}{ext}")
                os.makedirs(_TTS_TMP, exist_ok=True)
                with open(out, "wb") as f:
                    f.write(body or b"")
                if not os.path.getsize(out):
                    return None, "下载到空音频"
                return out, None
            except Exception as e:
                return None, f"下载音频失败 {type(e).__name__}"
        if status == "failed":
            msg = data.get("msg") or d.get("msg") or "任务失败"
            return None, str(msg)
    return None, f"超时（{total}s 未完成）"


_TTS_EMOJI_RE = re.compile(
    "[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\uFE0F\u200D\u2190-\u21FF\u2300-\u23FF]")


_TTS_KEEP_RE = re.compile(r"[^\u4e00-\u9fff\u3040-\u30ffA-Za-z0-9，。！？、；：]")


def _tts_clean(text):
    """把要念的内容洗干净：去掉颜文字 / emoji / 括注 / 符号噪音。

    TTS 念到 "(?′ω`)""(◕‿◕)" 这类颜文字会读出怪音甚至断句，所以语音内容只保留
    「汉字 + 假名 + 数字字母 + 中文标点」。**只洗语音**：普通文本消息里的颜文字是人设，不动。
    """
    t = text or ""
    # 括注 / 方括号 / 未闭合的括号（颜文字常带半个括号，比如 (?′ω`?)
    t = re.sub(r"\([^)]{0,40}\)|（[^）]{0,40}）|\[[^\]]{0,40}\]|【[^】]{0,40}】", "", t)
    t = re.sub(r"\([^)]*$|（[^）]*$", "", t)
    t = _TTS_EMOJI_RE.sub("", t)
    t = _TTS_KEEP_RE.sub("", t)                     # 剩下的符号（′ω`^~_*|など）一律丢
    t = re.sub(r"([，。！？、；：])\1+", r"\1", t)     # 标点堆叠收敛：！！！→！
    t = re.sub(r"\s+", " ", t).strip(" ，。！？、；：")
    return t.strip()


def _voice_segment(text):
    """[语音](文本) → record 段（base64 wav；NapCat 自己转 silk）"""
    raw = (text or "").strip()
    spoken = _tts_clean(raw)
    if spoken != raw:
        print(f"[AI对话] 语音内容已清洗: {raw[:30]!r} -> {spoken[:30]!r}")
    if len(spoken) < 2:
        print(f"[AI对话] 语音未发送: 清洗后没有可念的内容({raw[:20]!r})")
        return None
    path, err = _tts_synth(spoken)
    if not path:
        print(f"[AI对话] 语音未发送: {err}")
        return None
    try:
        if os.path.getsize(path) > _VOICE_MAX_KB * 1024:
            print(f"[AI对话] 语音过大({os.path.getsize(path)//1024}KB)，跳过")
            return None
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        return {"type": "record", "data": {"file": "base64://" + b64}}
    except Exception as e:
        print(f"[AI对话] 语音编码失败: {e}")
        return None
    finally:
        try:
            os.remove(path)
        except Exception:
            pass


def _sticker_segment(path):
    """图片消息段（sub_type=1 表示表情/动画表情）；走 base64:// 免去宿主机→容器路径映射"""
    try:
        if os.path.getsize(path) > _STICKER_MAX_KB * 1024:
            print(f"[AI对话] 表情过大，跳过: {path}")
            return None
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        return {"type": "image", "data": {"file": "base64://" + b64,
                                          "sub_type": 1, "summary": "[动画表情]"}}
    except Exception as e:
        print(f"[AI对话] 表情编码失败: {e}")
        return None



# ---------- 表情包自动入库（AI 看过的图 → 模型判定/打标 → 存进本地表情库）----------
# 只在「AI 真的看过这张图并回了话」之后、由后台线程做，不拖慢回复。
# 边界：只放**现有标签**（不新建标签，避免标签爆炸）；模型判定不适合就丢；
# 压成 JPEG（长边 ≤512、≤380KB，对齐 _STICKER_MAX_KB=400 的发送上限）；
# 按内容 sha1 去重；逐标签限量；动图/破图直接跳过。
_STICKER_AUTO_PROMPT = (
    "你是表情包管理员。判断这张图片是否适合当聊天表情包："
    "适合=卡通/梗图/表情脸/二次元，能表达情绪；"
    "不适合=真人照片、聊天截图、以文字为主、广告、二维码、低俗或血腥内容。"
    "如果适合，**优先**从给定标签里选一个最贴切的；"
    "如果给定标签都不合适，可以新建一个 1~4 个汉字的标签（只描述情绪/动作/氛围，"
    "不能是专有名词、不能带标点或编号）。"
    '只输出一行 JSON：{"ok":true,"tag":"标签","desc":"不超过20字的描述","new":true或false} 或 {"ok":false}。'
)


def _sticker_valid_tag(tag):
    """新标签合法性：2~6 个字符，只允许汉字/字母/数字（拒绝标点、空格、emoji、编号）"""
    t = str(tag or "").strip()
    return bool(re.fullmatch(r"[\u4e00-\u9fa5A-Za-z0-9]{1,6}", t))


def _sticker_tag_count():
    """已有标签数（按目录算，含空目录，避免"删空图但目录还在"导致上限被绕过）"""
    try:
        return sum(1 for n in os.listdir(_STICKER_DIR)
                   if os.path.isdir(os.path.join(_STICKER_DIR, n)) and not n.startswith("."))
    except Exception:
        return 0


def _sticker_auto_collect_async(images):
    """后台尝试把 AI 看过的图收进表情库（每消息最多 N 张、同时只跑一个任务）"""
    try:
        if not images or not _STATE.CONFIG.get("sticker_enabled", True):
            return
        if not _STATE.CONFIG.get("sticker_autocollect", False):
            return
        limit = int(_STATE.CONFIG.get("sticker_autocollect_max_per_msg", 2) or 0)
        if limit <= 0:
            return
        if _STATE._STICKER_AUTO_BUSY[0]:
            print("[AI对话] 表情自动入库：上一个任务还在跑，跳过")
            return
        todo = [u for u in list(images)[:limit] if u]
        if not todo:
            return
        _STATE._STICKER_AUTO_BUSY[0] = True

        def _worker():
            try:
                for url in todo:
                    _sticker_try_ingest(url)
            except Exception as e:
                print(f"[AI对话] 表情自动入库异常: {type(e).__name__} {e}")
            finally:
                _STATE._STICKER_AUTO_BUSY[0] = False

        threading.Thread(target=_worker, daemon=True, name="sticker-auto").start()
    except Exception as e:
        print(f"[AI对话] 表情自动入库启动失败: {type(e).__name__}")


def _sticker_normalize(raw):
    """把任意图片压成适合发送的 JPEG；动图/破图/压不下返回 None"""
    try:
        from PIL import Image
        im = Image.open(io.BytesIO(raw))
        im.load()
        if getattr(im, "n_frames", 1) > 1 or getattr(im, "is_animated", False):
            return None
        if im.mode != "RGB":
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, (255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[-1])
            im = bg
        max_edge = int(_STATE.CONFIG.get("sticker_autocollect_max_edge", 512) or 512)
        if max(im.size) > max_edge:
            im.thumbnail((max_edge, max_edge))
        cap = int(_STATE.CONFIG.get("sticker_autocollect_max_kb", 380) or 380) * 1024
        for quality in (88, 80, 70):
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=quality, optimize=True)
            if buf.tell() <= cap:
                return buf.getvalue()
        return None
    except Exception:
        return None


def _sticker_known_sigs():
    """索引里已收的自动表情 sha1 前缀集合（文件名 auto_<sha1前12>）"""
    sigs = set()
    try:
        with open(_STICKER_INDEX, "r", encoding="utf-8") as f:
            idx = json.load(f) or {}
        for files in (idx.get("tags") or {}).values():
            for rel in files or []:
                base = os.path.basename(str(rel))
                if base.startswith("auto_") and "." in base:
                    sigs.add(base[5:base.rfind(".")])
    except Exception:
        pass
    return sigs


def _sticker_store(sig, jpeg, tag, desc):
    """落盘 + 更新索引（原子写）；重复/超限返回 False"""
    try:
        tag = str(tag or "").strip()
        if not tag:
            return False
        rel = f"{tag}/auto_{sig[:12]}.jpg"
        with _STATE._STICKER_AUTO_LOCK:
            try:
                with open(_STICKER_INDEX, "r", encoding="utf-8") as f:
                    idx = json.load(f) or {}
            except Exception:
                idx = {}
            tags_map = idx.setdefault("tags", {})
            files = tags_map.setdefault(tag, [])
            if rel in files:
                return False
            cap = int(_STATE.CONFIG.get("sticker_autocollect_max_per_tag", 60) or 0)
            auto_cnt = sum(1 for x in files if os.path.basename(str(x)).startswith("auto_"))
            if cap and auto_cnt >= cap:
                print(f"[AI对话] 表情自动入库：标签「{tag}」已满 {cap} 张，跳过")
                return False
            os.makedirs(os.path.join(_STICKER_DIR, tag), exist_ok=True)
            with open(os.path.join(_STICKER_DIR, rel), "wb") as f:
                f.write(jpeg)
            files.append(rel)
            if desc:
                idx.setdefault("descs", {})[rel] = str(desc)[:30]
            tmp = _STICKER_INDEX + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(idx, f, ensure_ascii=False, indent=2)
            os.replace(tmp, _STICKER_INDEX)
        return True
    except Exception as e:
        print(f"[AI对话] 表情自动入库写盘失败: {type(e).__name__}")
        return False


def _sticker_classify(jpeg):
    """让当前可用（且支持识图）的模型判图并选标签；返回 (tag, desc) 或 None"""
    tags = [t for t, v in (_load_stickers() or {}).items() if v]
    if not tags:
        return None
    data_url = "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()
    messages = [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": data_url}},
        {"type": "text", "text": _STICKER_AUTO_PROMPT + "\n可选标签：" + "、".join(tags)},
    ]}]
    deadline = time.time() + 60          # 整体上限：判图是后台任务，别无限重试
    for _attempt, mc in _models._targets(True):
        if time.time() > deadline:
            break
        try:
            api_key = str(mc.get("key") or "").strip()
            if not api_key:
                continue
            proto = str(mc.get("protocol") or "openai").strip().lower()
            if proto == "gemini":
                body = _models._openai_messages_to_gemini(messages)
                body["generationConfig"] = {"temperature": 0, "maxOutputTokens": 200,
                                            "thinkingConfig": {"thinkingBudget": 0}}
                r = requests.post(_models._gemini_endpoint(mc),
                                  headers={"Content-Type": "application/json",
                                           "x-goog-api-key": api_key},
                                  json=body, timeout=20)
                if r.status_code != 200:
                    continue
                text, _err = _models._gemini_parse(r)
            else:
                body = {"model": mc.get("model"), "messages": messages,
                        "temperature": 0, "max_tokens": 200}
                _think = _models._thinking_payload(mc, "openai")
                if _think:
                    body.update(_think)
                r = requests.post(mc["url"],
                                  headers={"Content-Type": "application/json",
                                           "Authorization": f"Bearer {api_key}"},
                                  json=body, timeout=20)
                if r.status_code != 200:
                    continue
                text = ((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or ""
            if not text:
                continue
            m = re.search(r"\{.*?\}", text, re.S)
            if not m:
                continue
            obj = json.loads(m.group(0))
            if not obj.get("ok"):
                return None
            tag = str(obj.get("tag") or "").strip()
            desc = str(obj.get("desc") or "").strip()[:30]
            if tag in tags:
                return tag, desc
            # 不在现有标签里 → 只有开了「允许新建标签」才接受，并且要有上限
            if not _sticker_valid_tag(tag):
                print(f"[AI对话] 表情自动入库：标签「{tag}」不合法（2~6 个汉字/字母数字），跳过")
                return None
            if not _STATE.CONFIG.get("sticker_autocollect_new_tag", True):
                print(f"[AI对话] 表情自动入库：标签「{tag}」不在现有清单（未开启新建标签），跳过")
                return None
            cap_tags = int(_STATE.CONFIG.get("sticker_autocollect_max_tags", 40) or 0)
            if cap_tags and _sticker_tag_count() >= cap_tags:
                print(f"[AI对话] 表情自动入库：标签已达上限 {cap_tags} 个，跳过新标签「{tag}」")
                return None
            print(f"[AI对话] 表情自动入库：新建标签「{tag}」")
            return tag, desc
        except Exception as e:
            print(f"[AI对话] 表情自动入库：{_attempt} 判图失败 {type(e).__name__}")
            continue
    return None


def _sticker_try_ingest(url):
    """下载 → 压缩 → 去重 → 判定 → 入库；异常一律吞掉并打日志"""
    try:
        from utils import safe_http
        raw, _ct = safe_http.fetch_bytes(url, timeout=15, max_bytes=8 * 1024 * 1024,
                                         allowed_types=["image/*"])
        if not raw:
            return
        jpeg = _sticker_normalize(raw)
        if not jpeg:
            return
        sig = hashlib.sha1(jpeg).hexdigest()
        if sig[:12] in _sticker_known_sigs():
            print("[AI对话] 表情自动入库：已有同款（sha1 重复），跳过")
            return
        got = _sticker_classify(jpeg)
        if not got:
            return
        tag, desc = got
        if _sticker_store(sig, jpeg, tag, desc):
            print(f"[AI对话] 表情自动入库: {tag}/auto_{sig[:12]}.jpg（{len(jpeg)//1024}KB）{desc}")
    except Exception as e:
        print(f"[AI对话] 表情自动入库失败: {type(e).__name__}")


def _voice_tail(text, k):
    """[语音] 后面没跟圆括号时的兜底：把本行剩下的内容当成要念的话。

    模型偶尔漏括号（线上 21:59：`[语音]星汐发给人家的是一张猫咪…`）——
    只靠提示词管不住，解析这层必须能救回来，否则 "[语音]" 会当字面量发进群。
    遇到换行 / [表情:…] / [@QQ] / 下一个 [语音] 就截断。返回 (content, end)。
    """
    rest = (text or "")[k:]
    stop = len(rest)
    for _sep in ("\n", "\r", "[表情:", "[@", "[语音]"):
        _p = rest.find(_sep)
        if 0 <= _p < stop:
            stop = _p
    return rest[:stop].strip(), k + stop


def _split_voice_tokens(text):
    """把 [语音](…) 扫出来，**括号成对匹配**。

    为什么不能用一个正则：语音内容里常有颜文字 `(?′ω`?)`，它自带半个 `)`，
    非贪婪正则会在这里提前截断 → 剩下的 `?))` 变成一条纯标点消息发到群里（真实踩过）。
    返回 [(start, end, content), ...]，content 是括号内原文。
    """
    out, i, n = [], 0, len(text or "")
    while i < n:
        j = text.find("[语音]", i)
        if j < 0:
            break
        k = j + len("[语音]")
        if k >= n or text[k] not in "(（：:":
            # 模型偶尔会漏圆括号（线上 21:59 真实出现：`[语音]星汐发给人家的是一张…`）——
            # 这时别把 "[语音]" 字面量当普通文字发进群里，把本行剩下的内容当作要念的话。
            content, end = _voice_tail(text, k)
            if content:
                out.append((j, end, content))
                i = end
            else:
                i = j + len("[语音]")
            continue
        if text[k] in "：:":
            k += 1
            if k >= n or text[k] not in "(（":
                content, end = _voice_tail(text, k)     # `[语音]：内容` 这种也照此兜底
                if content:
                    out.append((j, end, content))
                    i = end
                else:
                    i = k
                continue
        k += 1                      # 跳过开括号（半角/全角）
        depth, start = 1, k
        while k < n and depth:
            c = text[k]
            if c in "(（":
                depth += 1
            elif c in ")）":
                depth -= 1
            k += 1
        content = text[start:(k - 1) if depth == 0 else n]
        out.append((j, k if depth == 0 else n, content))
        i = k if depth == 0 else n
    return out


def _build_segments(text, session_key="", budget=None, allowed_at=None):
    """把文本拆成消息段：[@QQ] → at 段，[表情:标签] → image 段（表情），其余为文本。

    永远返回段数组：NapCat 只对**字符串** message 做 CQ 码解析，发数组等于顺手
    堵掉"AI 或群友诱导输出 [CQ:...] 直接生效"的注入面。
    """
    if budget is None:
        budget = {"left": int(_STATE.CONFIG.get("sticker_max_per_reply", 1) or 0), "voice": 1}
    # 模型有时会把占位符原样吐出来（[@QQ] / [@用户]），这类非数字的 @ 直接丢掉
    text = re.sub(r"\[@\s*(?!\d+\])\S{1,6}?\]", "", text or "")
    # 已废弃的语法（提示词里已删，但历史上下文里还留着，模型会模仿）：剥掉
    # 注：[语音](…) 不再剥离 —— 本地 TTS 上线后它是**有效**语法
    text = re.sub(r"!\[[^\]]{0,24}\]\([^)]{0,400}\)", "", text)   # ![名称](地址)
    # 语音 token 先抠出来（括号配对），换成占位符，交给后面的单遍解析统一定位
    _voices = _split_voice_tokens(text)
    if _voices:
        buf, _last = [], 0
        for _idx, (_s, _e, _c) in enumerate(_voices):
            buf.append(text[_last:_s])
            buf.append(f"\x00V{_idx}\x00")
            _last = _e
        buf.append(text[_last:])
        text = "".join(buf)
    segs, last = [], 0
    for m in _TOKEN_RE.finditer(text):
        if m.start() > last:
            segs.append({"type": "text", "data": {"text": text[last:m.start()]}})
        if m.group(1):
            _qq = str(m.group(1))
            if allowed_at is not None and _qq not in {str(x) for x in allowed_at}:
                # 不在本会话参与者里的 @ 降级为普通文本，不允许模型任意 @ 陌生人
                segs.append({"type": "text", "data": {"text": m.group(0)}})
            else:
                segs.append({"type": "at", "data": {"qq": _qq}})
        elif m.group(3) is not None:
            _raw = _voices[int(m.group(3))][2] if int(m.group(3)) < len(_voices) else ""
            if int(budget.get("voice", 1)) <= 0:
                seg = None
                print("[AI对话] 语音已用过一条，其余转文本")
            else:
                seg = _voice_segment(_raw) if _tts_available() else None
                if seg:
                    budget["voice"] = int(budget.get("voice", 1)) - 1
            if seg:
                segs.append(seg)
            else:
                print(f"[AI对话] 语音未发送: {_tts_clean(_raw)[:20] or '(无可念内容)'}")
                _txt = _tts_clean(_raw)
                if _txt:
                    segs.append({"type": "text", "data": {"text": _txt}})   # 合成失败就把话当文本发
        else:
            tag = (m.group(2) or "").strip()
            seg = None
            if budget.get("left", 0) > 0:
                path = _sticker_pick(tag, session_key)
                if path:
                    seg = _sticker_segment(path)
            if seg:
                segs.append(seg)
                budget["left"] = int(budget.get("left", 0)) - 1
            else:
                print(f"[AI对话] 表情未发送: {tag}")
        last = m.end()
    if last < len(text):
        segs.append({"type": "text", "data": {"text": text[last:]}})
    # 纯标点 / 颜文字残渣（如 "?))"、"..."）不发：它们只会变成群里的噪声消息
    def _has_word(s):
        return bool(re.search(r"[\u4e00-\u9fffA-Za-z0-9]", s or ""))
    keep = [s for s in segs
            if not (s["type"] == "text" and not _has_word(s["data"].get("text")))]
    # 兜底：任何残留的语音占位符都不许当文本发出去
    for _s in keep:
        if _s["type"] == "text":
            _s["data"]["text"] = re.sub(r"\x00V\d+\x00", "", _s["data"]["text"]).strip()
    keep = [s for s in keep if not (s["type"] == "text" and not _has_word(s["data"].get("text")))]
    return keep   # 全空（只吐了个语法/颜文字）→ 返回 []，一条都不发


_TOKEN_RE = re.compile(r"\[@(\d+)\]|\[表情\s*[:：]\s*([^\]\s]{1,12})\]|\x00V(\d+)\x00")


def _split_messages(segs):
    """把一段回复拆成"一条条消息"：**表情（image）必须单独成条**，绝不和文本混发。

    QQ 里头像表情和文字塞在同一条消息里会被客户端当成普通图片/排版错乱，
    所以文本+at 合并成一条，每个 image 段各自独占一条，顺序保持原样。
    """
    msgs, buf = [], []
    for s in segs or []:
        if s.get("type") in ("image", "record"):
            if buf:
                msgs.append(buf)
                buf = []
            msgs.append([s])
        else:
            buf.append(s)
    if buf:
        msgs.append(buf)
    return msgs or [segs]


def _send_one(event, segs):
    """发一条消息；顺手记下 message_id（判"被回复"用），开启自动撤回时再延迟撤回"""
    if not bool(_STATE.CONFIG.get("auto_recall_pseudo", False)):
        try:
            ws_send(event, segs, on_ok=lambda d: _remember_own_msg(
                ((d or {}).get("data") or {}).get("message_id") or (d or {}).get("message_id")))
        except Exception:
            send_message(event, segs)
        return
    delay = int(_STATE.CONFIG.get("recall_delay_sec", 60) or 60)

    def _on_ok(data):
        try:
            d = data or {}
            mid = (d.get("data") or {}).get("message_id") or d.get("message_id")
            if not mid:
                return

            def _later():
                time.sleep(max(5, delay))
                try:
                    ws_delete_msg(mid)
                    print(f"[AI对话] 已撤回消息: {mid}")
                except Exception as e:
                    print(f"[AI对话] 撤回失败: {e}")

            threading.Thread(target=_later, daemon=True).start()
        except Exception as e:
            print(f"[AI对话] 撤回调度失败: {e}")

    ws_send(event, segs, on_ok=_on_ok)


def _send_segments(event, segs):
    """按"表情单独成条"把回复逐条发出；条与条之间留一点人味间隔"""
    msgs = [m for m in _split_messages(segs) if m]
    for i, one in enumerate(msgs):
        if i > 0:
            time.sleep(random.uniform(0.5, 1.2))
        _send_one(event, one)
        print(f"[AI对话] 发出第 {i+1}/{len(msgs)} 条: {[s.get('type') for s in one]}")


_QUOTED_IMAGES_MAX = 2                # 引用消息最多带几张原图（防止把上下文塞爆）


def _quoted_content(event, limit=200):
    """取被引用消息的正文（只取一层），让模型看懂"他这句话是接着哪条说的"。

    返回 {"name","qq","text","images","has_image"} 或 None。任何失败都返回 None
    —— 引用解析绝不能影响正常回复。
    取法两段：① NapCat get_msg（短 id → 正文，覆盖最近的群消息）
             ② 本地历史里按 message_id 兜底（只覆盖记过的消息，如机器人自己发的）

    `images` 是被引用消息里图片段的 url（原图）。旧实现只把图片折成文字 "[图片]"，
    于是「引用一张图 + 问这是什么」时模型只看到这四个字，只能回「没看到图」
    （2026-11-14 依星线上实测 11 次）。调用方须把这些 url 并进 call_ai 的 images。
    """
    rid = ""
    for seg in (event.get("message") or []):
        if seg.get("type") == "reply":
            rid = str((seg.get("data") or {}).get("id") or "").strip()
            break
    if not rid:
        return None
    # ① 统一走 utils.api.http_get（双接入分流 / 纯官方缓存 / 纯 NapCat）
    try:
        r = http_get("get_msg", {"message_id": rid}) or {}
        if r.get("status") == "ok":
            d = r.get("data") or {}
            if d:
                texts, has_img, imgs = [], False, []
                for seg in (d.get("message") or []):
                    t = seg.get("type")
                    data = seg.get("data") or {}
                    if t == "text":
                        texts.append(data.get("text", ""))
                    elif t in ("image", "mface"):
                        has_img = True
                        u = str(data.get("url") or "").strip()
                        if u and len(imgs) < _QUOTED_IMAGES_MAX:
                            imgs.append(u)
                body = "".join(texts).strip()
                if has_img:
                    body = (body + " [图片]").strip()
                if body or imgs:
                    s = d.get("sender") or {}
                    return {"name": s.get("card") or s.get("nickname") or "某人",
                            "qq": d.get("user_id") or "",
                            "text": (body or "[图片]")[:limit],
                            "images": imgs, "has_image": has_img}
    except Exception as e:
        print(f"[AI对话] 取引用消息失败(get_msg): {e}")
    # ② 本地历史兜底（历史只存文本，拿不到图片 url）
    try:
        with _STATE._history_lock:
            _hist_snap = list(_STATE.message_history.get(_h("get_session_key")(event)) or [])
        for rec in reversed(_hist_snap):
            if str(rec.get("msg_id") or "") == rid and rec.get("role") == "user":
                return {"name": rec.get("sender_name") or "某人",
                        "qq": rec.get("user_id") or "",
                        "text": (rec.get("content") or "")[:limit],
                        "images": [], "has_image": bool(rec.get("has_image"))}
    except Exception:
        pass
    return None


def _remember_own_msg(message_id):
    """记下自己发出的消息 id（只留最近 200 条），用于识别"有人回复机器人" """
    try:
        mid = str(message_id)
    except Exception:
        return
    if not mid or mid == "None":
        return
    now = time.time()
    with _STATE._own_msg_lock:
        _STATE._own_msg_ids[mid] = now
        print(f"[AI对话] 记住自己发的消息 id={mid}（被回复触发要用）")
        if len(_STATE._own_msg_ids) > 200:
            for k, _ts in sorted(_STATE._own_msg_ids.items(), key=lambda kv: kv[1])[:50]:
                _STATE._own_msg_ids.pop(k, None)


def download_image_as_base64(url):
    try:
        from utils import safe_http
        body, _ct = safe_http.fetch_bytes(url, timeout=10, max_bytes=8 * 1024 * 1024,
                                          allowed_types=["image/*"])
        if body:
            return base64.b64encode(body).decode("utf-8")
        print(f"[AI对话] 下载图片为空（{str(url)[:60]}…）")
    except Exception as e:
        print(f"[AI对话] 下载图片失败: {e}")
    return None
