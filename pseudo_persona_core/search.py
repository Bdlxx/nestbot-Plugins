# -*- coding: utf-8 -*-
"""自建搜索服务与工具调用（A-1 阶段 2）：SearchService / ToolRegistry / 工具循环 / 预取。

状态统一从 .state._STATE 读（搜索缓存 `_SEARCH_CACHE` 在 State 上，按账号隔离）。
仍留在顶层的模型调用 helper（`_post_model` / `_plain_reply` / `_openai_message`）通过
`bind(host_globals)` + `_h("name")` 注入；阶段 3 它们搬进 models.py 后再改直接相对导入。
"""
import json
import re
import time

import requests

from .state import _STATE

_HOST = None


def bind(host):
    """顶层 pseudo_persona 在 import 期调用，传入 globals()。"""
    global _HOST
    _HOST = host


def _h(name):
    try:
        return _HOST[name]
    except Exception as e:
        raise RuntimeError(f"search: 未注入的顶层 helper {name}") from e


# ============ 自建联网搜索服务（SearXNG；不使用任何模型厂商服务端搜索工具）============
_WEB_SEARCH_TOOL = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": "搜索互联网获取最新信息。当你需要当前事实、新闻、价格、天气等"
                       "超出训练数据的内容时调用；可以一次提交多个查询词。",
        "parameters": {
            "type": "object",
            "properties": {
                "queries": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "1~3 个搜索查询词",
                    "maxItems": 3,
                }
            },
            "required": ["queries"],
        },
    },
}

_SEARCH_CACHE_MAX = 200


class SearchService:
    """自建搜索服务：封装 SearXNG JSON API，提供缓存、去重、截断与提示词格式化。"""

    TIMEOUT = 15
    SNIPPET_MAX = 300

    @property
    def base_url(self):
        return (_STATE.CONFIG.get("web_search_base_url") or "").strip() or "http://127.0.0.1:8888/search"

    @property
    def cache_sec(self):
        try:
            return max(0, int(_STATE.CONFIG.get("web_search_cache_sec", 300) or 0))
        except (TypeError, ValueError):
            return 300

    @property
    def max_results(self):
        try:
            return max(1, int(_STATE.CONFIG.get("web_search_max_results", 12) or 12))
        except (TypeError, ValueError):
            return 12

    def _single(self, q):
        key = (self.base_url, q)
        ttl = self.cache_sec
        if ttl > 0:
            with _STATE._SEARCH_CACHE_LOCK:
                hit = _STATE._SEARCH_CACHE.get(key)
                if hit and time.time() - hit[0] < ttl:
                    return list(hit[1])
        try:
            r = requests.get(self.base_url, params={"q": q, "format": "json"},
                             timeout=self.TIMEOUT)
            if r.status_code != 200:
                return []
            results = (r.json() or {}).get("results") or []
        except Exception as e:
            print(f"[AI对话] 自建搜索 {q!r} 失败: {e}")
            return []
        items = []
        for it in results:
            if not isinstance(it, dict):
                continue
            title = str(it.get("title") or "").strip()
            url = str(it.get("url") or "").strip()
            content = str(it.get("content") or "").strip()[:self.SNIPPET_MAX]
            if not title and not url:
                continue
            items.append({"title": title or "(无标题)", "url": url, "content": content})
        if items and ttl > 0:
            with _STATE._SEARCH_CACHE_LOCK:
                if len(_STATE._SEARCH_CACHE) >= _SEARCH_CACHE_MAX:
                    _STATE._SEARCH_CACHE.clear()
                _STATE._SEARCH_CACHE[key] = (time.time(), list(items))
        return items

    def search(self, queries):
        """完整查询 → 去重后的 [{title,url,content}]，最多 max_results 条。"""
        if isinstance(queries, str):
            queries = [queries]
        qs = [str(q).strip()[:100] for q in (queries or []) if str(q).strip()][:3]
        out, seen = [], set()
        for q in qs:
            for it in self._single(q):
                key = (it["url"] or it["title"])[:120]
                if key in seen:
                    continue
                seen.add(key)
                out.append(it)
                if len(out) >= self.max_results:
                    return out
        return out

    @staticmethod
    def format(items):
        """结果列表 → 给模型看的提示词文本块。"""
        if not items:
            return "[搜索失败] 未获取到任何结果"
        lines = []
        for i, it in enumerate(items, 1):
            line = f"{i}. {it.get('title') or '(无标题)'}"
            if it.get("url"):
                line += f"\n{it['url']}"
            if it.get("content"):
                line += f"\n{it['content']}"
            lines.append(line)
        return "以下是自建搜索服务（SearXNG）的最新结果（供参考，请据此作答）：\n" + "\n\n".join(lines)


_SEARCH_SERVICE = SearchService()



def _searxng_search(queries):
    """兼容入口：调自建搜索服务并返回格式化文本。"""
    return _SEARCH_SERVICE.format(_SEARCH_SERVICE.search(queries))


class ToolRegistry:
    """function 工具注册表：新增工具只需 register(name, schema, handler)。"""

    def __init__(self):
        self._tools = {}

    def register(self, name, schema, handler):
        self._tools[name] = (schema, handler)

    def schemas(self):
        return [s for s, _ in self._tools.values()]

    def call(self, name, args):
        entry = self._tools.get(name)
        if not entry:
            return f"[未知工具] {name}"
        try:
            return entry[1](args)
        except Exception as e:
            print(f"[AI对话] 工具 {name} 执行失败: {e}")
            return f"[工具失败] {name}: {e}"


_TOOLS = ToolRegistry()

_TOOLS.register("web_search", _WEB_SEARCH_TOOL,
                lambda args: _searxng_search((args or {}).get("queries")
                                             if isinstance(args, dict) else None))


_SEARCH_CUE_RE = re.compile(
    r"(今天|今日|现在|最新|最近|今年|明年|昨天|明天|几号|几点|天气|气温|价格|多少钱|"
    r"新闻|热搜|发布|上线|比赛|比分|汇率|股价|股票|赛程|20\d\d年|latest|news|weather|price)",
    re.I)



def _needs_web_search(text):
    """预取模式的轻量触发判断（时新/事实类提问或问句才查自建搜索）。"""
    t = str(text or "").strip()
    if len(t) < 3:
        return False
    return bool(_SEARCH_CUE_RE.search(t)) or t.endswith(("?", "？"))


def _guess_search_queries(text):
    """从用户最后一条消息提取 1~3 个自建搜索查询词。"""
    t = re.sub(r"\[@\d+\]|@[^\s]+", " ", str(text or ""))
    t = re.sub(r"^[/／]?\s*", "", t)
    t = re.sub(r"\s+", " ", t).strip(" ，。,.!！?？、;；:：")
    if len(t) < 3:
        return []
    parts = [p.strip() for p in re.split(r"[？?；;]+", t) if len(p.strip()) >= 3]
    out = []
    for p in (parts or [t])[:3]:
        q = p[:80].strip()
        if q and q not in out:
            out.append(q)
    return out


def _call_opts(temperature=None, max_tokens=None, timeout=None):
    """只把显式传入的调用参数下沉到 _post_model（保持默认调用路径兼容）。"""
    return {k: v for k, v in (("temperature", temperature),
                              ("max_tokens", max_tokens),
                              ("timeout", timeout)) if v is not None}


def _prefetch_search_reply(mc, api_key, messages, attempt,
                           temperature=None, max_tokens=None, timeout=None):
    """预取自建搜索结果注入消息后普通调用（Gemini 原生 / 不支持 function 工具时使用）。"""
    last_user = ""
    for m in reversed(messages or []):
        if m.get("role") == "user":
            c = m.get("content")
            if isinstance(c, str):
                last_user = c
                break
            if isinstance(c, list):
                last_user = "".join(s.get("text") or ""
                                    for s in c if isinstance(s, dict) and s.get("type") == "text")
                break
    if _needs_web_search(last_user):
        queries = _guess_search_queries(last_user)
        block = _SEARCH_SERVICE.format(_SEARCH_SERVICE.search(queries)) if queries else ""
        if block and "[搜索失败]" not in block:
            print(f"[AI对话] {attempt} 预取自建搜索：{queries}")
            messages = list(messages) + [{"role": "system", "content": block}]
    return _h("_plain_reply")(mc, api_key, messages, attempt,
                        (mc.get("protocol") or "openai").strip().lower(),
                        **_call_opts(temperature, max_tokens, timeout))


def _tool_reply(mc, api_key, messages, attempt, tool_schemas=None,
                temperature=None, max_tokens=None, timeout=None):
    """OpenAI function 工具循环（工具由 ToolRegistry 执行并回填）。"""
    schemas = tool_schemas if tool_schemas is not None else _TOOLS.schemas()
    opts = _call_opts(temperature, max_tokens, timeout)
    max_rounds = max(1, int(_STATE.CONFIG.get("web_search_max_rounds", 3) or 3))
    loop_msgs = list(messages)
    for _round in range(max_rounds + 1):
        try:
            resp = _h("_post_model")(mc, api_key, loop_msgs, attempt, "openai",
                               extra={"tools": schemas}, **opts)
        except Exception as e:
            return None, f"{attempt} 调用失败: {e}"
        if resp.status_code != 200:
            # 端点不认识 tools（400）→ 退化：不带工具重发一次普通请求
            if resp.status_code == 400 and _round == 0:
                print(f"[AI对话] {attempt} 不支持 function 工具（400），降级为预取自建搜索")
                return _prefetch_search_reply(mc, api_key, messages, attempt,
                                              **opts)
            return None, f"{attempt} API 错误: {resp.status_code}"
        try:
            msg = _h("_openai_message")(resp)
        except Exception as e:
            return None, f"{attempt} 响应解析失败: {e}"
        tool_calls = msg.get("tool_calls") or []
        if not tool_calls:
            return (msg.get("content") or "") or "", None
        # 执行工具并回填
        loop_msgs.append({"role": "assistant",
                          "content": msg.get("content"),
                          "tool_calls": tool_calls})
        for tc in tool_calls:
            fn = (tc.get("function") or {})
            name = fn.get("name")
            args = fn.get("arguments") or "{}"
            try:
                args = json.loads(args) if isinstance(args, str) else (args or {})
            except Exception:
                args = {}
            result = _TOOLS.call(name, args if isinstance(args, dict) else {})
            loop_msgs.append({"role": "tool",
                              "tool_call_id": tc.get("id") or "",
                              "content": result})
        print(f"[AI对话] {attempt} 工具轮 {_round + 1}：执行 {len(tool_calls)} 个工具调用")
    return None, f"{attempt} 达到最大工具轮数（{max_rounds}）仍未结束"


def _search_reply(mc, api_key, messages, attempt,
                  temperature=None, max_tokens=None, timeout=None):
    """走自建 SearXNG 搜索服务的调用（不依赖任何厂商服务端搜索工具）。"""
    proto = (mc.get("protocol") or "openai").strip().lower()
    if proto == "gemini":
        return _prefetch_search_reply(mc, api_key, messages, attempt,
                                      temperature=temperature, max_tokens=max_tokens,
                                      timeout=timeout)
    return _tool_reply(mc, api_key, messages, attempt,
                       **_call_opts(temperature, max_tokens, timeout))

