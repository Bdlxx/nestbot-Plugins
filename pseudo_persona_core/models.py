# -*- coding: utf-8 -*-
"""模型库 / 模型调用 / 回退 / 用量计量与预算（A-1 阶段 3）。

状态统一从 .state._STATE 读；配置落盘在 .config；通知走 .notify。
搜索（.search）、提示词（.prompts）、昵称（.memory）与 media 存在 import 环，统一在函数内延迟 import。
"""
import contextvars
import datetime
import json
import os
import re
import time

import requests

from . import notify as _notify
from .config import _chmod_private
from .state import _STATE

try:
    from utils.paths import data_dir as _pd_data_dir
except Exception:
    def _pd_data_dir():
        return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "data")

_CURRENT_TRIGGER = contextvars.ContextVar("pseudo_trigger", default="")

# ---------------------------------------------------------------- 模型库
# 2026-11-03：把写死的 glm/gemini 两槽位换成**模型库**（persona_config.json 的 models 数组）。
# 每条记录：{id, name, model, url, key, vision, enabled, protocol}
#   id      自动生成 m1/m2…，current_model 存它（改名/重排不影响"当前是哪个"）
#   name    显示名，**唯一**，群里「切换模型 <显示名>」用它
#   url     可填完整 chat/completions 地址，也可只填到 /v1（自动补）
#   vision  是否支持识图；带图的消息只发给 vision=true 的模型
# 旧字段 glm.* / gemini.* / gemini_fallback_models 保留在文件里但**不再读取**（迁移一次）。
DEFAULT_MODEL_COOLDOWN_SEC = 120


def _norm_endpoint(url):
    """地址智能补全：完整端点原样用；只给到 /v1 或域名则补 /chat/completions"""
    u = (url or "").strip()
    if not u:
        return ""
    if re.search(r"/chat/completions/?$", u):
        return u
    u = u.rstrip("/")
    if re.search(r"/v\d+$", u):
        return u + "/chat/completions"
    return u + "/v1/chat/completions"


def _providers_raw():
    raw = _STATE.CONFIG.get("providers")
    return raw if isinstance(raw, list) else []


def _resolve_preset(m):
    """模型记录里的 preset（运营商预设 id）→ 预设记录；没设置/找不到返回 None"""
    pid = str(m.get("preset") or "").strip()
    if not pid:
        return None
    for p in _providers_raw():
        if isinstance(p, dict) and str(p.get("id") or "") == pid:
            return p
    print(f"[AI对话] 运营商预设 {pid!r} 不存在（模型 {m.get('name') or m.get('model')}），"
          f"改用模型行自己的地址/密钥")
    return None


def _ensure_providers():
    """运营商预设：补主键（p1/p2…）/ 名称去重；返回 True 表示改过（调用方负责落盘）"""
    provs = _providers_raw()
    if not provs:
        return False
    changed = False
    used = {str(p.get("id")) for p in provs if isinstance(p, dict) and p.get("id")}
    seen = set()
    for p in provs:
        if not isinstance(p, dict):
            continue
        if not p.get("id"):
            i = 1
            while f"p{i}" in used:
                i += 1
            p["id"] = f"p{i}"
            used.add(p["id"])
            changed = True
        base = str(p.get("name") or "运营商").strip() or "运营商"
        name, n = base, 2
        while name in seen:
            name = f"{base}-{n}"
            n += 1
        seen.add(name)
        if p.get("name") != name:
            p["name"] = name
            changed = True
    return changed


def _models_raw():
    raw = _STATE.CONFIG.get("models")
    return raw if isinstance(raw, list) else []


def _norm_model(m):
    """把一条库记录归一化成运行时用的配置；缺 model/url/key 的返回 None"""
    if not isinstance(m, dict):
        return None
    model = str(m.get("model") or "").strip()
    proto = str(m.get("protocol") or "openai").strip().lower()
    prov = str(m.get("provider") or "").strip().lower()
    pre = _resolve_preset(m)      # 运营商预设：kind/url/key 优先，模型行留空即可
    if pre:
        prov = str(pre.get("kind") or prov).strip().lower()
    if prov == "gemini":          # 运营商选 Google → 必须走原生协议
        proto = "gemini"
    if proto == "gemini" and not prov:
        prov = "gemini"
    raw_url = ((str(pre.get("url") or "").strip() if pre else "")
               or str(m.get("url") or "").strip())
    raw_key = ((str(pre.get("key") or "").strip() if pre else "")
               or str(m.get("key") or "").strip())
    # gemini 原生协议的地址不套 OpenAI 的 /chat/completions 补全（_gemini_endpoint 自己拼）
    url = (raw_url.rstrip("/") if proto == "gemini" else _norm_endpoint(raw_url))
    key = raw_key
    if not (model and url and key):
        return None
    _tb = m.get("thinking_budget")
    return {
        "id": str(m.get("id") or ""),
        "name": str(m.get("name") or model),
        "model": model,
        "url": url,
        "key": key,
        "vision": bool(m.get("vision", True)),
        "enabled": bool(m.get("enabled", True)),
        "protocol": proto,
        "provider": prov,
        "thinking": str(m.get("thinking") or "").strip().lower(),
        "thinking_budget": "" if _tb in (None, "") else str(_tb).strip(),
        "reasoning_effort": "" if m.get("reasoning_effort") in (None, "")
                            else str(m.get("reasoning_effort")).strip(),
    }


def _models(include_disabled=False):
    """可用模型（按数组顺序）；默认只给启用的"""
    out = []
    for m in _models_raw():
        n = _norm_model(m)
        if not n:
            continue
        if not include_disabled and not n["enabled"]:
            continue
        out.append(n)
    return out


def _model_by_id(mid):
    for m in _models():
        if m["id"] == str(mid):
            return m
    return None


def _current_model():
    """当前模型（含失效回落：配置里的 id 不在库里 → 取第一条启用的并提醒一次）"""
    models = _models()
    if not models:
        return None
    cur = str(_STATE.CONFIG.get("current_model") or "")
    for m in models:
        if m["id"] == cur:
            return m
    if cur and not _STATE._FALLBACK_WARNED[0]:
        _STATE._FALLBACK_WARNED[0] = True
        print(f"[AI对话] 当前模型 {cur!r} 不在模型库里（被删或禁用），自动改用 {models[0]['name']}")
    return models[0]


def _model_cooldown_sec():
    try:
        return float(_STATE.CONFIG.get("model_fail_cooldown_sec", DEFAULT_MODEL_COOLDOWN_SEC) or 0)
    except (TypeError, ValueError):
        return DEFAULT_MODEL_COOLDOWN_SEC


def _model_cooling(mid):
    until = _STATE._MODEL_COOLDOWN.get(str(mid)) or 0
    return until > time.time()


def _mark_model_fail(mid):
    cd = _model_cooldown_sec()
    if cd > 0 and mid:
        _STATE._MODEL_COOLDOWN[str(mid)] = time.time() + cd


def _mark_model_ok(mid):
    if mid:
        _STATE._MODEL_COOLDOWN.pop(str(mid), None)


def _ensure_models():
    """迁移：没有 models 数组时，把旧的 glm/gemini 两槽位转成两条记录。

    返回 True 表示做了迁移（调用方应 save_config 落盘）。只在“确实没有 models”时动手，
    模型库被用户清空后不会反复写回旧数据。
    """
    if _models_raw():
        return False
    out, legacy_map = [], {}
    for idx, (slot, label) in enumerate((("glm", "GLM"), ("gemini", "Gemini")), start=1):
        cfg = _STATE.CONFIG.get(slot) or {}
        model = str(cfg.get("model") or "").strip()
        if not model:
            continue
        mid = f"m{idx}"
        legacy_map[slot] = mid
        out.append({
            "id": mid, "name": label, "model": model,
            "url": str(cfg.get("api_url") or ""), "key": str(cfg.get("api_key") or ""),
            "vision": True, "enabled": True, "protocol": "openai",
        })
    if not out:
        return False
    _STATE.CONFIG["models"] = out
    cur = str(_STATE.CONFIG.get("current_model") or "")
    if cur in legacy_map:
        _STATE.CONFIG["current_model"] = legacy_map[cur]
    elif cur not in {m["id"] for m in out}:
        _STATE.CONFIG["current_model"] = out[0]["id"]
    print(f"[AI对话] 已迁移模型库：{', '.join(m['name'] + '/' + m['model'] for m in out)}"
          f"（当前 {_STATE.CONFIG['current_model']}）")
    return True


def _unique_model_names(models):
    """补 id + 显示名去重（面板保存/插件保存都走这里）。

    - 缺 id 的记录补一个没用过的 m<N>（面板"新增一条"时前端不给 id）
    - 显示名重复的自动加 -2/-3 后缀（群内「切换模型 <显示名>」要求唯一）
    """
    used_ids = {str(m.get("id")) for m in models if isinstance(m, dict) and m.get("id")}
    for m in models:
        if not isinstance(m, dict):
            continue
        if not m.get("id"):
            i = 1
            while f"m{i}" in used_ids:
                i += 1
            m["id"] = f"m{i}"
            used_ids.add(m["id"])
        if not m.get("protocol"):
            m["protocol"] = "openai"
    seen = set()
    for m in models:
        base = str(m.get("name") or m.get("model") or "模型").strip() or "模型"
        name, i = base, 2
        while name in seen:
            name = f"{base}-{i}"
            i += 1
        seen.add(name)
        m["name"] = name
    return models



# ============ 用量计量与日预算（A-5：ai_usage.jsonl，按账号 0600，保留 7 天）============
_USAGE_FILE = os.path.join(_pd_data_dir(), "ai_usage.jsonl")


_USAGE_KEEP_DAYS = 7


def _usage_day_key(ts=None):
    """北京时间（UTC+8）自然日序号。"""
    dt = datetime.datetime.fromtimestamp(
        ts if ts is not None else time.time(),
        datetime.timezone(datetime.timedelta(hours=8)))
    return dt.toordinal()


def _usage_read_today(now=None):
    """读取今日请求次数，并顺带清理 7 天前的旧记录。"""
    now = now or time.time()
    day = _usage_day_key(now)
    try:
        with _STATE._usage_lock:
            if _STATE._usage_today[0] == day:
                return _STATE._usage_today[1]
            cnt, total, kept = 0, 0, []
            cutoff = now - _USAGE_KEEP_DAYS * 86400
            if os.path.isfile(_USAGE_FILE):
                with open(_USAGE_FILE, "r", encoding="utf-8") as f:
                    for line in f:
                        total += 1
                        try:
                            ts = float((json.loads(line) or {}).get("ts") or 0)
                        except Exception:
                            continue
                        if ts < cutoff:
                            continue
                        kept.append(line)
                        if _usage_day_key(ts) == day:
                            cnt += 1
                if len(kept) < total:
                    tmp = _USAGE_FILE + ".tmp"
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.writelines(kept)
                    os.replace(tmp, _USAGE_FILE)
                    _chmod_private(_USAGE_FILE)
            _STATE._usage_today[0], _STATE._usage_today[1] = day, cnt
            return cnt
    except Exception:
        return 0


def _record_usage(model_id, trigger="", prompt_chars=0, completion_chars=0,
                  status="ok", latency_ms=0, error=""):
    """追加一条用量记录；失败不影响对话。"""
    if not _STATE.CONFIG.get("ai_usage_log", True):
        return
    rec = {"ts": int(time.time()), "model": str(model_id or ""),
           "trigger": str(trigger or ""), "prompt_chars": int(prompt_chars or 0),
           "completion_chars": int(completion_chars or 0),
           "status": str(status or "ok"), "latency_ms": int(latency_ms or 0)}
    if error:
        rec["error"] = str(error)[:120]
    try:
        with _STATE._usage_lock:
            os.makedirs(os.path.dirname(_USAGE_FILE), exist_ok=True)
            with open(_USAGE_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            _chmod_private(_USAGE_FILE)
            if _STATE._usage_today[0] == _usage_day_key(rec["ts"]):
                _STATE._usage_today[1] += 1
    except Exception as e:
        print(f"[AI对话] 用量记录失败: {type(e).__name__}: {e}")


def _usage_budget_exceeded():
    """今日请求数是否已达 ai_daily_budget（0=不限）。"""
    try:
        budget = int(_STATE.CONFIG.get("ai_daily_budget", 0) or 0)
    except (TypeError, ValueError):
        budget = 0
    return budget > 0 and _usage_read_today() >= budget


def _notify_budget_exceeded():
    """预算触顶通知主人（1 小时节流一次）。"""
    now = time.time()
    if now - _STATE._BUDGET_NOTIFY_AT[0] < 3600:
        return
    _STATE._BUDGET_NOTIFY_AT[0] = now
    try:
        _notify._notify_master("今日 AI 用量已达上限（ai_daily_budget），已暂停自动触发；"
                       "主人发言仍可用，或在面板调高上限。")
    except Exception:
        pass



# ============ 模型容错状态（运行时不写入文件）============
_HEALTH_CHECK_INTERVAL = 1800 # 30 分钟健康检查间隔


def _health_check():
    """模型库版本的健康检查：只清理到期的冷却记录。

    以前这里是"测主模型 → 可用则切回另一个槽位"；现在 _targets() 每次都会把
    「当前模型」排在最前、只把**冷却中**的模型排到最后，冷却一过期就自然回到当前模型，
    所以不需要额外探测请求（省 token 也不打扰中转）。
    """
    now = time.time()
    for mid, until in list(_STATE._MODEL_COOLDOWN.items()):
        if until <= now:
            _STATE._MODEL_COOLDOWN.pop(mid, None)


def _health_check_loop():
    """后台循环：定期清掉过期冷却（很轻，纯内存操作）"""
    while not _STATE._PLUGIN_STOP.wait(
            max(int(_STATE.CONFIG.get("health_check_interval", _HEALTH_CHECK_INTERVAL) or 1800), 60)):
        try:
            _health_check()
        except Exception as e:
            print(f"[AI对话] 冷却清理异常: {e}")


def _primary_model_name():
    """当前模型的显示名（日志/提示用）"""
    m = _current_model()
    return m["name"] if m else "未配置"


def _targets(need_vision=False):
    """尝试顺序 [(标签, 模型配置)]：上次成功的 → 当前模型 → 其余按数组顺序，冷却中的排最后"""
    models = _models()
    if not models:
        return []
    by_id = {m["id"]: m for m in models}
    order, seen = [], set()

    with _STATE._model_lock:
        active = _STATE._active_model
    cur = _current_model()
    for m in ([by_id[active]] if active in by_id else []) + ([cur] if cur else []):
        if m and m["id"] not in seen:
            seen.add(m["id"])
            order.append(m)
    for m in models:
        if m["id"] not in seen:
            seen.add(m["id"])
            order.append(m)

    fresh = [m for m in order if not _model_cooling(m["id"])]
    cooling = [m for m in order if _model_cooling(m["id"])]
    out = []
    for m in fresh + cooling:
        if need_vision and not m["vision"]:
            continue
        out.append((m["name"], m))
    return out



# ============ 官方 Gemini 原生协议（protocol=gemini）============
_GEMINI_DEFAULT_BASE = "https://generativelanguage.googleapis.com/v1beta"


def _gemini_endpoint(mc):
    """模型记录 → 原生 generateContent 地址（三种 url 写法都认）"""
    url = (mc.get("url") or "").strip()
    # 兜底：模型库归一化时可能被补成 OpenAI 端点（.../v1/chat/completions），这里剥掉
    url = re.sub(r"/(v\d+[a-z0-9]*)?/?chat/completions/?$", "", url).rstrip("/")
    url = url or _GEMINI_DEFAULT_BASE
    if ":generateContent" in url:
        return url
    model = (mc.get("model") or "").strip()
    return f"{url}/models/{model}:generateContent"


def _openai_messages_to_gemini(messages):
    """把 OpenAI 风格 messages 转成 Gemini 原生 contents/systemInstruction（支持 base64 图片）"""
    system_parts, contents = [], []
    for m in messages or []:
        role = m.get("role")
        content = m.get("content")
        if role == "system":
            if isinstance(content, str) and content.strip():
                system_parts.append({"text": content})
            continue
        parts = []
        if isinstance(content, str):
            if content:
                parts.append({"text": content})
        elif isinstance(content, list):
            for seg in content:
                if not isinstance(seg, dict):
                    continue
                if seg.get("type") == "text":
                    parts.append({"text": seg.get("text") or ""})
                elif seg.get("type") == "image_url":
                    u = ((seg.get("image_url") or {}).get("url") or "")
                    if u.startswith("data:"):
                        head, _, b64 = u.partition(",")
                        mime = (head[5:].split(";")[0] or "image/jpeg").strip()
                        if b64:
                            parts.append({"inlineData": {"mimeType": mime, "data": b64}})
        if parts:
            contents.append({"role": "model" if role == "assistant" else "user", "parts": parts})
    body = {"contents": contents}
    if system_parts:
        body["systemInstruction"] = {"parts": system_parts}
    return body


def _gemini_parse(resp):
    """原生响应取文本；被拦/空回复返回 (None, 原因)"""
    try:
        d = resp.json()
    except Exception:
        return None, f"响应不是 JSON: {(resp.text or '')[:60]}"
    err = d.get("error")
    if err:
        return None, f"{(err.get('status') or '')} {err.get('message') or ''}".strip()[:120]
    fb = d.get("promptFeedback") or {}
    cands = d.get("candidates") or []
    if cands:
        parts = (cands[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text") or "" for p in parts if isinstance(p, dict))
        if text.strip():
            return text, None
        return None, f"空回复（finishReason={cands[0].get('finishReason')}"
    return None, f"没有候选（blockReason={fb.get('blockReason')}）"



# ============ 思考等级（面板可选：关闭 / 最低 / 中等 / 高 / 最高）============
_THINK_LEVELS = ("off", "low", "medium", "high", "max")


_GEMINI_BUDGET = {"off": 0, "low": 512, "medium": 2048, "high": 8192, "max": 24576}


def _thinking_payload(mc, proto):
    """把「思考等级」换算成请求体参数；未设置/无法识别返回 None（不传，走服务端默认）。"""
    lvl = str(mc.get("thinking") or "").strip().lower()
    if lvl not in _THINK_LEVELS:
        return None
    prov = str(mc.get("provider") or "").strip().lower()
    if proto == "gemini":
        budget = _GEMINI_BUDGET.get(lvl)
        return {"thinkingBudget": budget} if budget is not None else None
    if prov == "glm":
        if lvl == "off":
            print("[AI对话] 智谱 GLM 不支持关闭思考，已按「最低」处理")
        return {"reasoning_effort": {"off": "low", "low": "low", "medium": "high",
                                     "high": "high", "max": "max"}[lvl]}
    # deepseek / 通用 OpenAI 兼容
    return {"reasoning_effort": {"off": "none", "low": "low", "medium": "medium",
                                 "high": "high", "max": "max"}[lvl]}


def _post_model(mc, api_key, messages, attempt, proto, extra=None,
                temperature=None, max_tokens=None, timeout=None):
    """单次模型 HTTP 请求（含瞬时故障重试一次）。extra 追加到 OpenAI 请求体。
    返回 requests.Response；彻底失败时抛异常。"""
    _TRANSIENT = (429, 500, 502, 503, 504)
    _RETRY_DELAY = 1.2
    _timeout = (timeout if timeout is not None else
                (_STATE.CONFIG.get("api_timeout", 90)
                 if attempt == _primary_model_name()
                 else min(_STATE.CONFIG.get("api_timeout", 90), 30)))
    _temp = _STATE.CONFIG.get("temperature", 0.8) if temperature is None else temperature
    _max_tok = _STATE.CONFIG.get("max_tokens", 500) if max_tokens is None else max_tokens
    resp = None
    for _try in range(2):
        _start = time.time()
        try:
            if proto == "gemini":
                _gb = _openai_messages_to_gemini(messages)
                _gb["generationConfig"] = {
                    "temperature": _temp,
                    "maxOutputTokens": _max_tok,
                }
                _think = _thinking_payload(mc, "gemini")
                if _think:
                    _gb["generationConfig"]["thinkingConfig"] = _think
                else:
                    _tb = mc.get("thinking_budget")
                    if _tb not in (None, ""):
                        try:
                            _gb["generationConfig"]["thinkingConfig"] = {"thinkingBudget": int(_tb)}
                        except (TypeError, ValueError):
                            pass
                resp = requests.post(
                    _gemini_endpoint(mc),
                    headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
                    json=_gb, timeout=_timeout)
            else:
                _ob = {"model": mc["model"], "messages": messages,
                       "temperature": _temp,
                       "max_tokens": _max_tok}
                _think = _thinking_payload(mc, "openai")
                if _think:
                    _ob.update(_think)
                else:
                    _eff = str(mc.get("reasoning_effort") or "").strip()
                    if _eff:
                        _ob["reasoning_effort"] = _eff
                if extra:
                    _ob.update(extra)
                resp = requests.post(
                    mc["url"],
                    headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
                    json=_ob, timeout=_timeout)
        except Exception as _e:
            if _try == 0:
                print(f"[AI对话] {attempt} 连接异常，{_RETRY_DELAY}s 后重试一次: {_e}")
                time.sleep(_RETRY_DELAY)
                continue
            raise
        _elapsed = time.time() - _start
        print(f"[AI对话] 返回耗时: {_elapsed:.1f}s, 状态码: {resp.status_code}" + ("（重试）" if _try else ""))
        _trig = _CURRENT_TRIGGER.get()
        if _trig != "memory":
            _prompt_chars = 0
            for m in (messages or []):
                if not isinstance(m, dict):
                    continue
                c = m.get("content")
                _prompt_chars += (len(json.dumps(c, ensure_ascii=False))
                                  if isinstance(c, list) else len(str(c or "")))
            _comp_chars = 0
            if resp.status_code == 200:
                try:
                    _d = resp.json()
                    if "choices" in _d:
                        _comp_chars = len(str(((_d.get("choices") or [{}])[0]
                                               .get("message") or {}).get("content") or ""))
                    elif "candidates" in _d:
                        _parts = (((_d.get("candidates") or [{}])[0].get("content") or {})
                                  .get("parts") or [])
                        _comp_chars = len("".join(p.get("text") or "" for p in _parts if isinstance(p, dict)))
                except Exception:
                    pass
            _record_usage(mc.get("id"), _trig, _prompt_chars, _comp_chars,
                          "ok" if resp.status_code == 200 else str(resp.status_code),
                          int(_elapsed * 1000))
        if resp.status_code in _TRANSIENT and _try == 0:
            print(f"[AI对话] {attempt} 返回 {resp.status_code}，{_RETRY_DELAY}s 后重试一次")
            time.sleep(_RETRY_DELAY)
            continue
        break
    return resp


def _openai_message(resp):
    """OpenAI 协议 200 响应 → message 字典（含 content / tool_calls）"""
    return resp.json()["choices"][0]["message"]


def _plain_reply(mc, api_key, messages, attempt, proto,
                 temperature=None, max_tokens=None, timeout=None):
    """不带工具的单次调用（原行为）。返回 (text, error)；text 可能为空串。"""
    try:
        resp = _post_model(mc, api_key, messages, attempt, proto,
                           temperature=temperature, max_tokens=max_tokens, timeout=timeout)
    except Exception as e:
        return None, f"{attempt} 调用失败: {e}"
    if resp.status_code != 200:
        return None, f"{attempt} API 错误: {resp.status_code}"
    if proto == "gemini":
        _text, _gerr = _gemini_parse(resp)
        if _text is None:
            return None, f"{attempt} 官方 Gemini 不可用: {_gerr}"
        return _text, None
    try:
        return (_openai_message(resp).get("content") or "") or "", None
    except Exception as e:
        return None, f"{attempt} 响应解析失败: {e}"


def _call_model(messages, *, need_vision=False, web_search=False, tools=None,
                temperature=None, max_tokens=None, timeout=None,
                record_health=False, max_targets=None):
    """统一模型调用口：按 _targets（上次成功→当前→其余，冷却靠后）依次尝试。

    record_health=False 时不更新冷却与粘性（供记忆抽取等后台短调用复用，不污染对话状态）。
    tools 可为 True（注册表全部工具）或 schema 列表；web_search=True 走联网搜索路径。
    返回 (text, error)；全部失败返回 (None, last_error)。
    """
    from . import search as _search   # 函数内延迟 import：search 顶层 import models，避免环
    targets = _targets(need_vision=need_vision)
    if max_targets is not None:
        targets = targets[:max(1, int(max_targets))]
    tool_schemas = None
    if tools is True:
        tool_schemas = _search._TOOLS.schemas()
    elif isinstance(tools, (list, tuple)):
        tool_schemas = list(tools)
    last_error = None
    for attempt, mc in targets:
        api_key = (mc.get("key") or "").strip()
        if not api_key:
            last_error = f"{attempt} 未配置 API Key"
            continue
        proto = (mc.get("protocol") or "openai").strip().lower()
        try:
            if web_search:
                _text, _err = _search._search_reply(mc, api_key, messages, attempt,
                                            temperature=temperature, max_tokens=max_tokens,
                                            timeout=timeout)
            elif tool_schemas:
                _text, _err = _search._tool_reply(mc, api_key, messages, attempt,
                                          tool_schemas=tool_schemas,
                                          temperature=temperature, max_tokens=max_tokens,
                                          timeout=timeout)
            else:
                _text, _err = _plain_reply(mc, api_key, messages, attempt, proto,
                                           temperature=temperature, max_tokens=max_tokens,
                                           timeout=timeout)
            if _text is not None:
                if record_health:
                    _mark_model_ok(mc.get("id"))
                    with _STATE._model_lock:
                        if _STATE._active_model != mc.get("id"):
                            _STATE._active_model = mc.get("id")
                return _text, None
            if record_health:
                _mark_model_fail(mc.get("id"))
            last_error = _err
            if _err:
                print(f"[AI对话] {_err}")
        except Exception as e:
            if record_health:
                _mark_model_fail(mc.get("id"))
            last_error = f"{attempt} 调用失败: {e}"
            print(f"[AI对话] {attempt} 调用异常，试下一个: {e}")
    return None, last_error


def call_ai(prompt, context, images, user_id=None, event=None, trigger=None, mentions=None,
            prev_name=None, mode=None, web_search=False):
    """调用 AI API，带自动容错：上次成功的 → 当前模型 → 其余按模型库顺序（都失败返回 None）"""
    from . import memory as _memory     # prompts/memory/search 都直接或间接触发 models 顶层 import，
    from . import prompts as _prompts   # 放函数内延迟 import 避免环
    from . import search as _search
    targets = _targets(need_vision=bool(images))
    # A-5：随机接话 / 续接窗口优先用低成本模型，失败仍按原回退链继续
    _cheap = str(_STATE.CONFIG.get("ai_cheap_model") or "").strip()
    if _cheap and trigger in ("random", "followup"):
        by_id = {m["id"]: m for _, m in targets}
        if _cheap in by_id:
            m = by_id[_cheap]
            targets = [(m["name"], m)] + [(n, c) for n, c in targets if c["id"] != _cheap]
    _trig_tok = _CURRENT_TRIGGER.set(str(trigger or ""))

    # 收集上下文中的其他用户ID用于记忆
    additional_ids = set()
    for ctx in context:
        if ctx["role"] == "user" and "(" in ctx.get("content", "") and ")" in ctx["content"]:
            m = re.search(r'\((\d+)\):', ctx["content"])
            if m:
                additional_ids.add(m.group(1))

    last_error = None
    try:
      for attempt, model_config in targets:
        api_key = (model_config.get("key") or "").strip()
        if not api_key:
            last_error = f"{attempt} 未配置 API Key"
            continue

        try:
            system_prompt = _prompts.build_system_prompt(user_id=user_id, event=event,
                                                additional_user_ids=list(additional_ids),
                                                context=context,
                                                trigger=trigger, mentions=mentions,
                                                prev_name=prev_name, mode=mode)
            messages = [{"role": "system", "content": system_prompt}]
            messages.extend(context)

            # 当前发送者的昵称和QQ
            caller_nick = _memory.get_nickname(user_id) if user_id else None
            if not caller_nick and event:
                sender = event.get("sender", {})
                caller_nick = sender.get("card") or sender.get("nickname") or ""
            caller_name = f"{caller_nick}({user_id})" if caller_nick and user_id else (f"u{user_id}" if user_id else None)

            if images:
                from . import media as _media
                user_content = []
                for img_url in images:
                    img_base64 = _media.download_image_as_base64(img_url)
                    if img_base64:
                        user_content.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{img_base64}"}})
                # 发送者身份嵌入文本而非 name 字段
                if prompt:
                    text_content = f"{caller_name}: {prompt}" if caller_name else prompt
                elif caller_name:
                    text_content = f"{caller_name}: 发了一张图片"
                else:
                    text_content = "发了一张图片"
                user_content.append({"type": "text", "text": text_content})
                msg = {"role": "user", "content": user_content}
                messages.append(msg)
            else:
                content = f"{caller_name}: {prompt}" if caller_name else prompt
                msg = {"role": "user", "content": content}
                messages.append(msg)

            print(f"[AI对话] 尝试模型: {attempt}, 消息: {len(messages)}, 图片: {len(images)}")

            _proto = (model_config.get("protocol") or "openai").strip().lower()
            if web_search:
                _text, _err = _search._search_reply(model_config, api_key, messages, attempt)
            else:
                _text, _err = _plain_reply(model_config, api_key, messages, attempt, _proto)
            if _text is not None:
                _mark_model_ok(model_config.get("id"))
                with _STATE._model_lock:
                    if _STATE._active_model != model_config.get("id"):
                        _STATE._active_model = model_config.get("id")
                        if _current_model() and _STATE._active_model != _current_model()["id"]:
                            print(f"[AI对话] 当前模型不可用，暂用「{attempt}」（成功后继续用它，直到手动切换）")
                return _text, None
            _mark_model_fail(model_config.get("id"))
            last_error = _err
            if _err:
                print(f"[AI对话] {_err}")
        except Exception as e:
            _mark_model_fail(model_config.get("id"))
            last_error = f"{attempt} 调用失败: {e}"
            print(f"[AI对话] {attempt} 调用异常，试下一个: {e}")

      return None, last_error
    finally:
        _CURRENT_TRIGGER.reset(_trig_tok)
