# -*- coding: utf-8 -*-
"""好感度/代币标记解析与落账（A-1 阶段 6）：_extract_favor / _apply_favor / _wordlib_module。

真正的配额与落盘在 wordlib 插件（同进程模块）；防 bot 互刷走 .policy._is_own_bot。
"""
import re

from . import policy as _policy


# ============ 好感度：AI 自己判断加不加，这里只给配额 + 兜底削平 ============
# 取分标记：`[代币：QQ号，+N]`（对模型只说"代币"，不提"好感度"，避免它把记账和感情绑定）
#   兼容：[好感：QQ,+N] / [QQ,+N] / 裸的 `QQ,+N`（须自成一段）/ 旧式 [好感:+2]（无 QQ）
_FAVOR_TAG_RE = re.compile(
    r"[\[【(]\s*(?:好感(?:度)?|代币)?\s*[:：]?\s*(\d{5,12})\s*[,，]\s*([+-]?\d{1,2})\s*[\]】)]"
    r"|(?:^|[\s|])(\d{5,12})\s*[,，]\s*([+-]?\d{1,2})(?=$|[\s|])"
    r"|[\[【(]\s*(?:好感(?:度)?|代币)\s*[:：]?\s*([+-]?\d{1,2})\s*[\]】)]",
    re.MULTILINE)


_FAVOR_OLD_RE = re.compile(r"[\[【（(]\s*好感(?:度)?\s*[:：]?\s*([+-]?\d{1,2})\s*[\]】）)]")


def _wordlib_module():
    """拿到同进程里的 wordlib 模块（它负责好感度落盘与上限）"""
    try:
        import sys as _sys
        return _sys.modules.get("wordlib") or _sys.modules.get("plugins.wordlib")
    except Exception:
        return None


def _extract_favor(text):
    """抽出取分标记并删掉。返回 (干净文本, [(qq, 分数)])；旧写法 [好感:+N] 的 qq 为 None。"""
    if not text:
        return text, []
    try:
        out = []
        clean = text
        for m in _FAVOR_TAG_RE.finditer(text):
            if m.group(5) is not None:            # 旧写法 [好感:+2]：没有 QQ
                qq, n = None, int(m.group(5))
            elif m.group(1) is not None:          # [好感：QQ，+N]
                qq, n = m.group(1), int(m.group(2))
            else:                                  # 裸的 QQ,+N
                qq, n = m.group(3), int(m.group(4))
            if n > 0:
                out.append((qq, n))
        if not out:
            return text, []
        clean = _FAVOR_TAG_RE.sub("", text)
        clean = re.sub(r"[ \t]+\n", "\n", clean)
        clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
        return clean, out
    except Exception:
        return text, []


def _apply_favor(event, user_id, delta):
    """落实好感度加分（wordlib 会再按单次/每日上限削一次）"""
    if not delta or user_id is None:
        return 0
    try:
        if _policy._is_own_bot(user_id):
            return 0
        # 主人也照常能拿好感度（只是不会被当成刷分），所以这里不豁免主人
        wl = _wordlib_module()
        if wl is None or not hasattr(wl, "award_favor"):
            return 0
        added = wl.award_favor(user_id, delta, reason="AI判断")
        if added:
            print(f"[AI对话] 好感度 +{added}（AI 申请 {delta}）：{user_id}")
        # 没加成（配额已满 / 被单次上限削成 0）属正常兜底，不刷日志
        return added
    except Exception as e:
        print(f"[AI对话] 好感度处理失败: {e}")
        return 0
