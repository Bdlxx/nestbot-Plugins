# -*- coding: utf-8 -*-
"""pseudo_persona 每账号可变状态（A-1 阶段 0）。

为什么独立成 state.py：
- utils/plugin_loader.py 按账号以独立虚拟包加载 pseudo_persona → 本模块随包各有一份，
  `_STATE` 天然按账号隔离；
- 后续拆到各子模块时统一 `from .state import _STATE`，拿的是同一个对象引用，
  不会再出现「各子模块各持一份全局、跨模块读到不同状态」。
"""
import threading


class State:
    """单个账号的 pseudo_persona 全部可变运行时状态。"""

    def __init__(self):
        self._sticker_tags = {}
        self._sticker_mtime = 0
        self._sticker_lock = threading.Lock()
        self._sticker_state = {}
        self._sticker_rot_loaded = [False]
        self._TTS_DOUJIN_LAST = [0.0]
        self._STICKER_AUTO_LOCK = threading.Lock()
        self._STICKER_AUTO_BUSY = [False]
        self._fail_notice = {}
        self._fail_notice_lock = threading.Lock()
        self._nickname_cache = None
        self._nickname_mtime = 0
        self._memory_cache = None
        self._memory_mtime = 0
        self._memory_lock = threading.RLock()
        self._MEMORY_LLM_AT = {}
        self._MEMORY_LLM_LOCK = threading.Lock()
        self._MESSAGES = {}
        self.CONFIG = {
            # 模型库（2026-11-03）：[{id,name,model,url,key,vision,enabled,protocol}]
            # 旧字段 glm/gemini 只为"首次迁移"保留，迁移后不再读取
            "models": [],
            "model_fail_cooldown_sec": 120,
            # 当前模型：存模型库里的 id（旧版本是 "glm"/"gemini"，会自动迁移）
            "current_model": "",
            
            # 旧 glm/gemini 槽位仅保留空壳用于首次迁移（_ensure_models 读取用户已有旧配置）；
            # 不再预置任何第三方中转地址，避免新实例落盘带上外站 URL
            "glm": {"api_url": "", "api_key": "", "model": ""},
            "gemini": {"api_url": "", "api_key": "", "model": ""},
            
            # 回复配置
            "split_count": 3,
            "split_delay_min": 1,
            "split_delay_max": 3,
            
            # 对话模式：normal=只认 @ 与唤醒词；pseudo=normal + 被回复触发 + 随机接话
            "chat_mode": "normal",
        
            # 触发配置（random_* 只在伪人模式生效）
            "reply_probability": 1.0,
            # 自适应降频（方案 A：滑动窗口）。权重 = 1 - step*(窗口内触发次数 - free_n)，夹在 [floor, 1]
            # 同一群里同一个人刷得越快，权重越低；消息滑出窗口后自动回升；主人在任何时候都不降频
            "free_n": 6,
            "window_sec": 300,
            "step": 0.03,                  # 每次超阈值触发，权重 -= step（可细到 0.001，越小越平滑）
            "recover": 0.02,               # 节奏缓下来后每次触发 +recover；长时间没动静也按它回升
            "recover_sec": 60,             # 完全没动静时，每这么久自动 +recover(秒)
            "floor": 0.2,
            "gap_base": 20,                # 已降频时的最小回复间隔 = gap_base ÷ 权重（秒）
            "strip_peer_names": True,      # 降频时在回复里去掉别人的名字/@，掐断对方的休眠词触发
            "random_reply_probability": True,          # 随机接话总开关（咸鱼那边填 0/1）
            # 随机接话（随机累积制，同咸鱼那套）：
            #   每来一条真人消息累加一个浮点（0 ~ random_reply_acc_max 的均匀随机），
            #   累计到 random_reply_acc_threshold 就插一句话、然后归零重新累积
            "random_reply_acc_max": 0.1,
            "random_reply_acc_threshold": 1.0,
        
            # 续接窗口：机器人刚回过某人后，这个人在 N 秒内再说的话不用 @/叫名字也继续回（0=关闭）
            "followup_window_sec": 120,
            # 触发锚点邻域框选（A-1 后续）：默认全量记录附近群消息，供 get_context_for_ai 框一段紧邻对话
            "record_group_unrelated": True,   # 群聊是否也记录与机器人无关的消息（只进上下文、不改变触发；False 仅记录回复/提及）
            "anchor_before": 16,              # 锚点之前最多框取多少条（4~40）
            "anchor_span_sec": 180,           # 邻域框最大时间跨度（秒，30~900）
            "anchor_expand_on_bot_reply": True,  # 框内出现机器人自己回复时按 1.6 倍向前加宽
            "anchor_after": 0,                # 框后已到达消息条数（0~5，0=关闭）
            "topic_gap_sec": 300,             # 相邻消息间隔超过此值视为话题切换（60~1800）
            
            # 上下文配置
            "max_history": 50,
            "context_window": 20,
            "context_char_budget": 12000,
            "memory_char_budget": 1500,
            "ai_daily_budget": 0,
            "ai_cheap_model": "",
            "ai_usage_log": True,
            "session_queue_max": 8,       # 每会话有界队列长度（满了丢最旧）
            "session_idle_sec": 300,      # 会话 worker 空闲回收（秒）
        
            # AI 调用参数
            "temperature": 0.8,
            "max_tokens": 500,
            "api_timeout": 90,
        
            # 联网搜索（统一自建 SearXNG 服务；不使用模型厂商服务端搜索工具）
            "web_search_enabled": True,            # 总开关；默认开启，走自建 SearXNG 搜索服务
            "web_search_base_url": "http://127.0.0.1:8888/search",   # 本地 SearXNG JSON API
            "web_search_max_rounds": 3,            # function 工具循环上限
            "web_search_cache_sec": 300,           # 同一查询词内存缓存秒数（0=不缓存）
            "web_search_max_results": 12,          # 单次回填给模型的结果条数上限
        
            "health_check_interval": 1800,
        
            # 人设
            "default_persona": "",  # 第一层默认人设（留空用内置：你是{bot名}温柔可爱…；可 web 配置覆盖）
            # 注：系统补充指令按 chat_mode 选：伪人=_SUPPLEMENT_PSEUDO（装群友），普通=_SUPPLEMENT_NORMAL
        
            # 表情包（本地库 data/stickers/，AI 用 [表情:标签] 引用）
            "sticker_enabled": True,
            "sticker_max_per_reply": 1,
            "sticker_cooldown_sec": 30,
            "sticker_recent_window_sec": 1800,
            # 表情包自动入库（AI 看过的图 → 模型判定/打标 → 压缩进库；默认关）
            "sticker_autocollect": False,
            "sticker_autocollect_max_per_msg": 2,
            "sticker_autocollect_max_per_tag": 60,
            "sticker_autocollect_new_tag": True,
            "sticker_autocollect_max_tags": 40,
        
            # 本地 TTS（[语音](文本)：piper 合成 wav → NapCat 自动转 silk 发送）
            "tts_enabled": True,
            "tts_backend": "auto",        # auto=先 edge(像真人)、失败回退 piper(离线)
            "tts_voice": "zh-CN-XiaoyiNeural",
            "tts_python": "/root/botnest/tts-venv/bin/python",
            "tts_model": "/root/botnest/data/tts/zh_CN-huayan-medium.onnx",
            "tts_max_chars": 40,
            "tts_timeout": 60,
            # 同人语音 API（tts_backend=doujin 时使用）
            "tts_doujin_url": "https://apii.xianyuw.cn/api/v1/doujin-ai-voice",
            "tts_doujin_key": "",
            "tts_doujin_voice": "东雪莲",
            "tts_doujin_model": "",
            "tts_doujin_prompt": "",
            "tts_doujin_poll_sec": 7,
            "tts_doujin_timeout": 150,
        
            # 低价备选型号链（同一个中转/同一把 key，逗号分隔；实测同组可用见 schema help）
            "providers": [],              # 运营商预设（每项 {id,name,kind,url,key}，模型行 preset 引用 id）
            "gemini_fallback_models": "gemini-2.5-flash, gemini-3.7-flash, glm-5.3-flash",
        
            # 伪人消息自动撤回 / 失败转发主人
            "auto_recall_pseudo": False,
            "recall_delay_sec": 60,
            "error_forward_to_master": True,
        
            # 2026-12-27：schema 漏声明补齐（这些键代码早已在读）的运行时默认值
            "memory_llm": True,
            "memory_llm_timeout": 20,
            "sticker_autocollect_max_edge": 512,
            "sticker_autocollect_max_kb": 380,
            "ignore_private_from": [],
        }
        self._MODEL_COOLDOWN = {}
        self._FALLBACK_WARNED = [False]
        self._usage_lock = threading.Lock()
        self._usage_today = [-1, 0]
        self._BUDGET_NOTIFY_AT = [0.0]
        self._active_model = None
        self._model_lock = threading.Lock()
        self._PLUGIN_STOP = threading.Event()
        self._history_lock = threading.RLock()
        self._HISTORY_FLUSH_EVT = threading.Event()
        self._nickname_lock = threading.Lock()
        self._GROUP_ADMIN_CACHE = {}
        self._GROUP_ADMIN_FETCHING = set()
        self._GROUP_ADMIN_LOCK = threading.Lock()
        self._own_msg_ids = {}
        self._own_msg_lock = threading.Lock()
        self._reply_owner_cache = {}
        self._reply_owner_lock = threading.Lock()
        self._reply_owner_pending = set()
        self._member_name_cache = {}
        self._member_name_lock = threading.Lock()
        self._recent_speakers = {}
        self._recent_speakers_lock = threading.Lock()
        self._SEARCH_CACHE = {}
        self._SEARCH_CACHE_LOCK = threading.Lock()
        self._own_bot_cache = None
        self._last_reply = {}
        self._last_reply_lock = threading.Lock()
        self._acc = {}
        self._acc_ts = {}
        self._acc_refund = {}
        self._acc_lock = threading.Lock()
        self._LAST_PRUNE = [0.0]
        self._recent_triggers = {}
        self._weights = {}
        self._recent_triggers_lock = threading.Lock()
        self._CMD_WH_CACHE = {"key": None, "words": frozenset()}
        self._session_workers = {}
        self._session_workers_lock = threading.RLock()
        self._health_thread = None
        self.message_history = {}
        self._history_writer = None


_STATE = State()
