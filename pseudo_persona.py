# -*- coding: utf-8 -*-
"""
伪人模式插件 - 依星
支持双模型切换：GLM-4V-Flash / Gemini 2.5 Flash
支持识图、分群独立记忆、完整上下文
只有主人可以切换模型
"""
# ========== 插件元数据（SDK 规范）==========
__plugin_name_cn__ = "AI 对话插件"
__plugin_name_en__ = "ai_chat"
__plugin_version__ = "1.7.8"
__plugin_desc__ = "AI 对话：普通/伪人两种模式（伪人=装群友混聊）、表情包/语音、随机接话"
__plugin_author__ = "NestBot"
__supported_modes__ = ["napcat", "dual", "official"]
__required_capabilities__ = ["text", "image", "voice"] # 表情包仅 NapCat，官方单通道自动跳过

# ============================================================================
# 可配置项声明（面板据此**自动生成表单**，见 web/config_schema.py）
#   · 字段名 → 控件类型；path 是值在配置文件里的位置（settings.foo / commands.bar）
#   · label/help/group 是面板上直接显示的中文；advanced 折叠进「高级选项」
#   · 纯元数据，不改变插件任何行为；未声明的插件面板会按当前值自动推断
# ============================================================================

__config_schema__ = {
    "providers": {
        "type": "object_list", "label": "运营商预设", "group": "模型管理",
        "item_fields": {
            "name": {"type": "text", "label": "名称", "required": True,
                     "placeholder": "智谱 GLM（模型行里按名称选预设）"},
            "kind": {"type": "select", "label": "类型", "default": "",
                     "options": [{"value": "", "label": "通用 OpenAI 兼容"},
                                 {"value": "glm", "label": "智谱 GLM"},
                                 {"value": "deepseek", "label": "DeepSeek"},
                                 {"value": "gemini", "label": "Google Gemini（原生）"}]},
            "url": {"type": "text", "label": "调用地址", "placeholder": "https://xxx.com/v1"},
            "key": {"type": "password", "label": "API 密钥"},
            "id": {"type": "text", "label": "id", "hidden": True},
        },
        "help": "每个运营商只填一次地址和密钥；模型库的「运营商预设」选它即可继承，"
                "模型行自己的地址/密钥留空。类型选 Google Gemini 会自动走原生协议。",
        "default": [],
    },
    "models": {
        "type": "object_list", "label": "模型库", "group": "模型管理",
        "test_action": "model_test",
        "item_fields": {
            "name": {"type": "text", "label": "显示名", "required": True,
                     "placeholder": "GLM（群里用「切换模型 GLM」切到它）"},
            "model": {"type": "text", "label": "调用名称", "placeholder": "gpt-4o / gemini-2.5-flash"},
            "preset": {"type": "select", "label": "运营商预设", "options_from": "providers", "default": ""},
            "provider": {"type": "select", "label": "运营商（直连用）", "default": "",
                         "options": [{"value": "", "label": "通用 OpenAI 兼容（中转/自建）"},
                                     {"value": "glm", "label": "智谱 GLM（官方）"},
                                     {"value": "deepseek", "label": "DeepSeek（官方）"},
                                     {"value": "gemini", "label": "Google Gemini（官方原生）"}]},
            "thinking": {"type": "select", "label": "思考等级", "default": "",
                         "options": [{"value": "", "label": "默认（不指定）"},
                                     {"value": "off", "label": "关闭"},
                                     {"value": "low", "label": "最低"},
                                     {"value": "medium", "label": "中等"},
                                     {"value": "high", "label": "高"},
                                     {"value": "max", "label": "最高"}]},
            "url": {"type": "text", "label": "调用地址",
                    "placeholder": "https://xxx.com/v1（选了运营商预设可留空）"},
            "key": {"type": "password", "label": "API 密钥"},
            "vision": {"type": "bool", "label": "识图"},
            "enabled": {"type": "bool", "label": "启用"},
            # 不占版面的隐藏字段：id 是主键（面板保存时原样带回），protocol 决定协议
            # thinking_budget 只对 protocol=gemini（官方原生）生效：0=关闭思考，空=默认
            "id": {"type": "text", "label": "id", "hidden": True},
            "protocol": {"type": "text", "label": "protocol", "hidden": True, "default": "openai"},
            "thinking_budget": {"type": "text", "label": "思考预算", "hidden": True, "default": ""},
            # reasoning_effort：OpenAI 协议通用（GLM 用 low/high/max；空=不传）
            "reasoning_effort": {"type": "text", "label": "思考强度", "hidden": True, "default": ""},
        },
        "help": "每行一条模型：显示名唯一（群内用「切换模型 <显示名>」）；调用地址填到 /v1 即可，"
                "自动补 /chat/completions，填完整地址也认；顺序＝失败时的尝试顺序；" 
                "「识图」不勾的模型不会收到带图片的消息；行尾「测试」会发一条最小请求验证。"
                "运营商决定协议与思考参数：Google Gemini 走官方原生接口，其余走 OpenAI 兼容；"
                "思考等级按运营商换算——Gemini 可真正关闭，智谱 GLM 不支持关闭（选「关闭」按最低档执行），"
                "DeepSeek 用 none 关闭。",
        "default": [],
    },
    "current_model": {
        "type": "select", "label": "当前 AI 模型", "group": "模型管理",
        "path": "current_model", "options_from": "models",
        "help": "从模型库里选；当前模型被删/禁用时自动回落到第一条启用的。"
                "主人可在群里用「模型列表」「切换模型 <显示名>」查看与切换。",
        "default": "",
    },
    "model_fail_cooldown_sec": {
        "type": "number", "label": "失败冷却", "group": "模型管理", "unit": "秒",
        "path": "model_fail_cooldown_sec", "min": 0, "max": 3600,
        "help": "某个模型调用失败后，这段时间内不再优先尝试它（0=不冷却）；"
                "全部模型都在冷却时仍会按顺序重试。",
        "default": 120,
    },

    "chat_mode": {
        "type": "select", "label": "对话模式", "group": "常用",
        "path": "chat_mode",
        "options": [{"value": "normal", "label": "普通模式（只认 @ 与唤醒词）"},
                    {"value": "pseudo", "label": "伪人模式（普通模式 + 被回复触发 + 随机接话）"}],
        "help": "**这是全局默认**：私聊生效，没单独设置过的群也用它。每个群可以单独设（「群聊管理」的 AI 对话模式开关，"
                "或群里发「开启伪人模式 / 关闭伪人模式」），群设置优先。普通模式：只认 @ 与唤醒词；"
                "伪人模式：额外允许「被回复」「随机接话」「续接窗口（刚回过的人接着说）」。只影响触发与提示词，不影响表情包/语音能力",
        "default": "normal",
    },
    "enabled": {
        "type": "bool", "label": "插件总开关", "group": "常用",
        "path": "enabled",
        "help": "全局总开关，关闭后群聊/私聊都不再回复（分群开关见「群组管理」）",
        "default": True,
    },
    "command_whitelist": {
        "type": "list", "item_type": "text", "label": "指令白名单（追加）", "group": "常用",
        "path": "command_whitelist",
        "help": "这些词开头的消息不交给 AI，放行给对应插件。默认已自动包含词库/结婚/JM/视频解析/"
                "#状态/绑定 等已知指令（从各插件配置文件实时读取），这里只填额外要放行的词",
        "default": [],
    },
    # ---------------- 联网搜索 ----------------
    "web_search_enabled": {
        "type": "bool", "label": "联网搜索", "group": "普通模式",
        "path": "web_search_enabled",
        "help": "开启后 AI 在需要时自动联网搜索再作答，统一走自建 SearXNG 搜索服务，"
                "不使用模型厂商的服务端联网工具。OpenAI 兼容模型由模型发起 web_search 工具调用，"
                "Gemini 原生及不支持工具的模型由本地预取检索后注入上下文。默认开启，普通闲聊不会触发。",
        "default": True,
    },
    "web_search_base_url": {
        "type": "text", "label": "本地搜索地址（SearXNG）", "group": "联网搜索",
        "path": "web_search_base_url",
        "placeholder": "http://127.0.0.1:8888/search",
        "help": "本地联网搜索后端的 SearXNG JSON API 地址（/search 端点）。留空用默认。",
        "default": "http://127.0.0.1:8888/search",
    },
    "web_search_max_rounds": {
        "type": "number", "label": "本地搜索最大轮数", "group": "联网搜索",
        "path": "web_search_max_rounds", "min": 1, "max": 8, "step": 1, "unit": "轮",
        "help": "本地 function 工具循环的最大轮数（防止模型反复搜索烧 token）。"
                "仅影响 OpenAI 兼容模型的工具循环；预取模式不受此限制。",
        "default": 3,
    },
    "web_search_cache_sec": {
        "type": "number", "label": "搜索结果缓存（秒）", "group": "联网搜索", "advanced": True,
        "path": "web_search_cache_sec", "min": 0, "max": 3600, "step": 30, "unit": "秒",
        "help": "自建搜索服务对同一查询词的内存缓存时长；0=不缓存。失败结果不缓存。",
        "default": 300,
    },
    "web_search_max_results": {
        "type": "number", "label": "搜索结果条数上限", "group": "联网搜索", "advanced": True,
        "path": "web_search_max_results", "min": 1, "max": 30, "step": 1, "unit": "条",
        "help": "单次搜索回填给模型的结果条数上限（自动按 URL/标题去重、摘要截断）。",
        "default": 12,
    },
    # ---------------- 参数 ----------------
    "reply_probability": {
        "type": "number", "label": "回复概率", "group": "普通模式",
        "path": "reply_probability", "min": 0, "max": 1, "unit": "0~1",
        "help": "被 @ 或回复机器人时真正回复的概率（1=必定回复）；允许小数故未设步长",
        "default": 1,
    },
    # ---------------- 自适应降频（2026-11-02，方案 A：滑动窗口） ----------------
    "free_n": {
        "advanced": True,
        "type": "number", "label": "窗口内前几次不降频", "group": "降频",
        "path": "free_n", "readonly": True, "min": 0, "max": 100, "step": 1, "unit": "次",
        "help": "同一个群里同一个人，在窗口时长内触发你的次数不超过这个数，就按原概率回复。",
        "default": 6,
    },
    "window_sec": {
        "advanced": True,
        "type": "number", "label": "降频窗口时长", "group": "降频",
        "path": "window_sec", "readonly": True, "min": 30, "max": 3600, "step": 30, "unit": "秒",
        "help": "统计「最近 N 秒内他触发了我几次」的窗口。超过 free_n 次开始降权；"
                "他的消息滑出窗口后权重自动回升，不需要手动恢复。",
        "default": 300,
    },
    "step": {
        "advanced": True,
        "type": "number", "label": "每次超阈值降多少", "group": "降频",
        "path": "step", "readonly": True, "min": 0.001, "max": 0.5, "step": 0.001, "unit": "权重",
        "help": "**自减步长**：窗口内触发次数超过 free_n 后，每多一次就 权重 − 这个值（可细到 0.001）。"
                "0.03 时第 7 次 0.97、第 12 次 0.82、连刷 27 次才到底 0.2 —— 平滑，不会一脚踩到谷底。",
        "default": 0.03,
    },
    "recover": {
        "advanced": True,
        "type": "number", "label": "每次回升多少", "group": "降频",
        "path": "recover", "readonly": True, "min": 0.001, "max": 0.5, "step": 0.001, "unit": "权重",
        "help": "**自增步长**：他的节奏缓下来（窗口内次数回到 free_n 以内）后，每次触发把权重加回一点；"
                "完全没动静时也按 recover_sec 的节奏自动回升，直到 1.0。",
        "default": 0.02,
    },
    "recover_sec": {
        "advanced": True,
        "type": "number", "label": "多久自动回升一次", "group": "降频",
        "path": "recover_sec", "readonly": True, "min": 5, "max": 3600, "step": 5, "unit": "秒",
        "help": "对方完全没动静时，每过这么久权重 +recover（默认 60 秒 +0.02，约 50 分钟从 0.2 回到 1.0）。",
        "default": 60,
    },
    "floor": {
        "advanced": True,
        "type": "number", "label": "权重下限", "group": "降频",
        "path": "floor", "readonly": True, "min": 0, "max": 1, "step": 0.01, "unit": "权重",
        "help": "再能刷也不会低于这个权重（0=可以降到完全不回，0.2=最差时约 1/5 概率回）。"
                "想彻底静默请看「主人标记 AI」。",
        "default": 0.2,
    },
    "gap_base": {
        "advanced": True,
        "type": "number", "label": "最小回复间隔", "group": "降频",
        "path": "gap_base", "readonly": True, "min": 0, "max": 600, "step": 5, "unit": "秒",
        "help": "只对**已进入降频**的人生效：两次回复至少隔 gap_base ÷ 权重 秒（权重 0.2 → 100 秒）。"
                "正常权重 1.0 不受影响。",
        "default": 20,
    },
    "strip_peer_names": {
        "advanced": True,
        "type": "bool", "label": "降频时不在回复里点名对方", "group": "降频",
        "path": "strip_peer_names", "readonly": True,
        "help": "进入降频后，把回复里出现的「最近说过话的人的名字」和 @对方 去掉——"
                "AI 互踢主要靠「艾特」和「叫名字」触发，卡掉这两个等于断了对面的唤醒路径。",
        "default": True,
    },
    "record_group_unrelated": {
        "type": "bool", "label": "记录无关群消息", "group": "参数",
        "path": "record_group_unrelated", "default": True,
        "help": "群聊里是否也把与机器人无关的消息记进上下文（只进上下文、不改变触发；"
                "关闭后仅记录回复/被@的消息，触发点附近可能没有东西可框）",
    },
    "anchor_before": {
        "type": "number", "label": "邻域框条数", "group": "参数",
        "path": "anchor_before", "min": 4, "max": 40, "step": 1, "unit": "条",
        "help": "触发这条消息时，把它前面最近多少条一起框给 AI 理解语境（推荐 16 条）。"
                "与「邻域框时间跨度」同时生效，先撞到哪个边界就在哪停。",
        "default": 16,
    },
    "anchor_span_sec": {
        "type": "number", "label": "邻域框时间跨度", "group": "参数",
        "path": "anchor_span_sec", "min": 30, "max": 900, "step": 30, "unit": "秒",
        "help": "邻域框最多向前框多久（推荐 180 秒）；超过就不再把更早的旧话题硬框进来。",
        "default": 180,
    },
    "anchor_expand_on_bot_reply": {
        "type": "bool", "label": "机器人参与时加宽", "group": "参数", "advanced": True,
        "path": "anchor_expand_on_bot_reply", "default": True,
        "help": "框到的那段里如果出现机器人自己的回复，就按约 1.6 倍再向前多框一点，"
                "好让「接自己上一句」也有依据；话题断点仍是硬边界。",
    },
    "anchor_after": {
        "type": "number", "label": "框后已到达消息", "group": "参数", "advanced": True,
        "path": "anchor_after", "min": 0, "max": 5, "step": 1, "unit": "条",
        "help": "worker 排到时已到达、且晚于这条触发消息的后续消息条数（0=关闭；只作背景、不改变回复对象）。",
        "default": 0,
    },
    "topic_gap_sec": {
        "type": "number", "label": "话题切换间隔", "group": "参数", "advanced": True,
        "path": "topic_gap_sec", "min": 60, "max": 1800, "step": 60, "unit": "秒",
        "help": "相邻两条消息间隔超过这个值就视为换了话题，邻域框在此断开并插入话题分隔。",
        "default": 300,
    },
    "max_history": {
        "type": "number", "label": "历史消息上限", "group": "参数",
        "path": "max_history", "min": 5, "max": 500, "step": 5, "unit": "条",
        "help": "每个会话（群/私聊）保留的历史条数",
        "default": 50,
    },
    "context_window": {
        "type": "number", "label": "上下文窗口", "group": "参数",
        "path": "context_window", "min": 1, "max": 200, "step": 1, "unit": "条",
        "help": "每次送给 AI 的最近消息条数（按原文；更早的消息压缩成摘要）",
        "default": 20,
    },
    "context_char_budget": {
        "type": "number", "label": "上下文字符预算", "group": "参数", "advanced": True,
        "path": "context_char_budget", "min": 1000, "max": 100000, "step": 500, "unit": "字",
        "help": "每次请求送给 AI 的历史上下文总字符上限（摘要+原文；超限从最旧开始裁，至少保留最近 2 条）",
        "default": 12000,
    },
    "memory_char_budget": {
        "type": "number", "label": "长期记忆字符预算", "group": "参数", "advanced": True,
        "path": "memory_char_budget", "min": 200, "max": 10000, "step": 100, "unit": "字",
        "help": "注入 system prompt 的长期记忆字符上限（按事实逐条裁剪，保留不可信数据边界）",
        "default": 1500,
    },
    "ai_daily_budget": {
        "type": "number", "label": "每日用量上限", "group": "参数", "advanced": True,
        "path": "ai_daily_budget", "min": 0, "max": 100000, "step": 50, "unit": "次/天",
        "help": "每天最多发起多少次 AI 模型请求（0=不限；超限后停止触发并通知主人，主人发言不受限）",
        "default": 0,
    },
    "ai_cheap_model": {
        "type": "text", "label": "低成本触发模型", "group": "参数", "advanced": True,
        "path": "ai_cheap_model",
        "help": "随机接话 / 续接窗口等主动触发优先使用的模型 id（留空=不区分；失败仍走回退链）",
        "default": "",
    },
    "ai_usage_log": {
        "type": "bool", "label": "记录用量日志", "group": "参数", "advanced": True,
        "path": "ai_usage_log",
        "help": "按账号写 data/ai_usage.jsonl（模型/触发方式/字符数/耗时/状态，保留 7 天）",
        "default": True,
    },
    "session_queue_max": {
        "type": "number", "label": "会话队列上限", "group": "参数", "advanced": True,
        "path": "session_queue_max", "min": 1, "max": 100, "step": 1, "unit": "条",
        "help": "每个会话最多排队等待处理的触发消息数；满了丢弃最旧的一条，保留最新消息",
        "default": 8,
    },
    "session_idle_sec": {
        "type": "number", "label": "会话线程空闲回收", "group": "参数", "advanced": True,
        "path": "session_idle_sec", "min": 30, "max": 86400, "step": 30, "unit": "秒",
        "help": "某会话的后台处理线程空闲多久后自动退出并清理；下一条消息会自动重建",
        "default": 300,
    },
    "split_count": {
        "type": "number", "label": "分条发送上限", "group": "参数",
        "path": "split_count", "min": 0, "max": 20, "step": 1, "unit": "条",
        "help": "AI 用 |#|#| 分段时最多发几条，0=不拆分",
        "default": 3,
    },
    "split_delay_min": {
        "type": "number", "label": "分条最小间隔", "group": "参数",
        "path": "split_delay_min", "min": 0, "max": 60, "step": 1, "unit": "秒",
        "default": 1,
    },
    "split_delay_max": {
        "type": "number", "label": "分条最大间隔", "group": "参数",
        "path": "split_delay_max", "min": 0, "max": 60, "step": 1, "unit": "秒",
        "default": 3,
    },
    "temperature": {
        "type": "number", "label": "温度", "group": "参数",
        "path": "temperature", "min": 0, "max": 2,
        "help": "越大越发散（0~2，允许小数故未设步长）",
        "default": 0.8,
    },
    "max_tokens": {
        "type": "number", "label": "最大 Token", "group": "参数",
        "path": "max_tokens", "min": 16, "max": 8192, "step": 16,
        "help": "单次回复上限；太小会被截断",
        "default": 500,
    },
    "api_timeout": {
        "type": "number", "label": "接口超时", "group": "参数", "advanced": True,
        "path": "api_timeout", "min": 5, "max": 600, "step": 5, "unit": "秒",
        "help": "调用 AI 接口的等待上限，超时即判失败并尝试备用模型",
        "default": 90,
    },
    "health_check_interval": {
        "type": "number", "label": "健康检查间隔", "group": "参数", "advanced": True,
        "path": "health_check_interval", "min": 60, "max": 86400, "step": 60, "unit": "秒",
        "help": "后台清理模型冷却记录/过期缓存的周期（不会自动探测切回主模型；回退成功的模型会保持粘性，直到手动切换/重启）",
        "default": 1800,
    },
    "random_reply_acc_max": {
        "type": "number", "label": "单条累积上限", "group": "伪人模式",
        "path": "random_reply_acc_max", "min": 0.01, "max": 1, "step": 0.01, "unit": "0~1",
        "help": "**只在伪人模式生效**：每来一条真人消息，累加一个 0~该值 的随机浮点"
                "（咸鱼就是「每条消息存一个 random，累加满 1 说话」）。越小越沉默",
        "default": 0.1,
    },
    "random_reply_acc_threshold": {
        "type": "number", "label": "累积触发阈值", "group": "伪人模式",
        "path": "random_reply_acc_threshold", "min": 0.05, "max": 20, "step": 0.05, "unit": "点",
        "help": "累计到这个值就主动插一句，然后归零重新累积（咸鱼的阈值是 1.0）",
        "default": 1.0,
    },
    "random_reply_probability": {
        "type": "bool", "label": "随机接话开关", "group": "伪人模式",
        "path": "random_reply_probability",
        "help": "关闭后伪人模式也不再主动插话（只响应 @ / 唤醒词 / 被回复 / 续接窗口）",
        "default": True,
    },
    "followup_window_sec": {
        "type": "number", "label": "续接窗口", "group": "伪人模式",
        "path": "followup_window_sec", "min": 0, "max": 1800, "step": 10, "unit": "秒",
        "help": "机器人刚回过某人之后，这个人在该秒数内继续说的话，即使没 @ 也没叫名字也会继续回"
                "（0=关闭）。每次回复都会把窗口往后刷新，所以能一直聊下去",
        "default": 120,
    },

    # ---------------- 人设 ----------------
    "default_persona": {
        "type": "textarea", "label": "默认人设（第一层）", "group": "人设", "rows": 6,
        "path": "default_persona",
        "help": "留空使用与代码内置完全一致的人设；占位符 {bot_name}（兼容旧写法 {依星}/{羽笙}/{bot_display}）会替换成当前机器人名",
        "default": "",
    },
    "user_persona": {
        "type": "textarea", "label": "自定义人格（伪人人设）", "group": "伪人模式", "rows": 12,
        "path": "user_persona",
        "help": "拼在默认人设之后，用于深度角色扮演；留空则只用人设第一层",
        "default": "",
    },
    "bot_name": {
        "type": "text", "label": "机器人名（唤醒词）", "group": "普通模式",
        "path": "bot_name",
        "help": "AI 眼里的机器人名字，同时也是唤醒词（消息里出现它就算叫了机器人）；留空则用实例 config.json 的 BOT_NAME",
        "default": "依星",
    },

    # ---------------- 指令（commands.*）----------------
    "cmd_enable": {
        "advanced": True,
        "type": "text", "label": "开启 AI 对话", "group": "指令",
        "path": "commands.enable", "default": "开启AI对话",
        "help": "触发词：后缀匹配，仅主人可用；群内=开本群，私聊=开全局",
    },
    "cmd_disable": {
        "advanced": True,
        "type": "text", "label": "关闭 AI 对话", "group": "指令",
        "path": "commands.disable", "default": "关闭AI对话",
        "help": "触发词：后缀匹配，仅主人可用；群内=关本群，私聊=关全局",
    },
    "cmd_mode_on": {
        "advanced": True,
        "type": "text", "label": "开启伪人模式", "group": "指令",
        "path": "commands.mode_on", "default": "开启伪人模式",
        "help": "触发词：整条消息全等，仅主人可用（只改对话模式，不等于开启插件）",
    },
    "cmd_mode_off": {
        "advanced": True,
        "type": "text", "label": "关闭伪人模式", "group": "指令",
        "path": "commands.mode_off", "default": "关闭伪人模式",
        "help": "触发词：整条消息全等，仅主人可用（切回普通模式）",
    },
    "cmd_model_list": {
        "advanced": True,
        "type": "text", "label": "模型列表", "group": "指令",
        "path": "commands.model_list", "default": "模型列表",
        "help": "触发词：整条消息全等，仅主人可用（回图片卡片）",
    },
    "cmd_model_list_alt": {
        "advanced": True,
        "type": "text", "label": "模型列表（备用词1）", "group": "指令",
        "path": "commands.model_list_alt", "default": "模型",
        "help": "触发词：整条消息全等，仅主人可用",
    },
    "cmd_model_list_alt2": {
        "advanced": True,
        "type": "text", "label": "模型列表（备用词2）", "group": "指令",
        "path": "commands.model_list_alt2", "default": "查看模型",
        "help": "触发词：整条消息全等，仅主人可用",
    },
    "cmd_switch_model": {
        "advanced": True,
        "type": "text", "label": "切换模型", "group": "指令",
        "path": "commands.switch_model", "default": "切换模型",
        "help": "前缀触发：切换模型 <显示名>，仅主人可用",
    },
    "cmd_current_model": {
        "advanced": True,
        "type": "text", "label": "查看当前模型", "group": "指令",
        "path": "commands.current_model", "default": "当前模型",
        "help": "触发词：整条消息全等，仅主人可用",
    },
    "cmd_current_model_alt": {
        "advanced": True,
        "type": "text", "label": "查看当前模型（备用词）", "group": "指令",
        "path": "commands.current_model_alt", "default": "用什么模型",
        "help": "触发词：整条消息全等，仅主人可用",
    },
    "cmd_clear_history": {
        "advanced": True,
        "type": "text", "label": "清除会话历史", "group": "指令",
        "path": "commands.clear_history", "default": "清除历史",
        "help": "触发词：整条消息全等，仅主人可用（只清当前会话）",
    },
    "cmd_clear_history_alt": {
        "advanced": True,
        "type": "text", "label": "清除会话历史（备用词1）", "group": "指令",
        "path": "commands.clear_history_alt", "default": "清空历史",
        "help": "触发词：整条消息全等，仅主人可用",
    },
    "cmd_clear_history_alt2": {
        "advanced": True,
        "type": "text", "label": "清除会话历史（备用词2）", "group": "指令",
        "path": "commands.clear_history_alt2", "default": "清空记忆",
        "help": "触发词：整条消息全等，仅主人可用",
    },
    "cmd_clear_all": {
        "advanced": True,
        "type": "text", "label": "清除所有历史", "group": "指令",
        "path": "commands.clear_all", "default": "清除所有历史",
        "help": "触发词：整条消息全等，仅主人可用（清空全部会话）",
    },
    "cmd_clear_all_alt": {
        "advanced": True,
        "type": "text", "label": "清除所有历史（备用词1）", "group": "指令",
        "path": "commands.clear_all_alt", "default": "清空所有历史",
        "help": "触发词：整条消息全等，仅主人可用",
    },
    "cmd_clear_all_alt2": {
        "advanced": True,
        "type": "text", "label": "清除所有历史（备用词2）", "group": "指令",
        "path": "commands.clear_all_alt2", "default": "清空所有记忆",
        "help": "触发词：整条消息全等，仅主人可用",
    },

    # ---------------- 回复模板（messages.*）----------------
    "msg_mode_on": {
        "advanced": True,
        "type": "text", "label": "开启伪人模式提示", "group": "回复模板",
        "path": "messages.mode_on", "help": "无占位符",
        "default": "已开启伪人模式：被 @、叫名字、被回复、随机接话都会回",
    },
    "msg_mode_off": {
        "advanced": True,
        "type": "text", "label": "关闭伪人模式提示", "group": "回复模板",
        "path": "messages.mode_off", "help": "无占位符",
        "default": "已切回普通模式：只认 @ 和叫名字",
    },
    "msg_switch_model": {
        "advanced": True,
        "type": "text", "label": "切换模型成功", "group": "回复模板",
        "path": "messages.switch_model",
        "help": "占位符：{model}=显示名，{id}=实际调用名称",
        "default": "已切换到 {model}",
    },
    "msg_current_model": {
        "advanced": True,
        "type": "text", "label": "当前模型回复", "group": "回复模板",
        "path": "messages.current_model",
        "help": "占位符：{model} 模型名（花括号写法，勿改成方括号）",
        "default": "当前模型: {model}",
    },
    "msg_history_cleared": {
        "advanced": True,
        "type": "text", "label": "会话历史已清除", "group": "回复模板",
        "path": "messages.history_cleared", "help": "无占位符",
        "default": "已清除当前会话历史",
    },
    "msg_all_history_cleared": {
        "advanced": True,
        "type": "text", "label": "全部历史已清除", "group": "回复模板",
        "path": "messages.all_history_cleared", "help": "无占位符",
        "default": "已清除所有历史",
    },
    "msg_no_reply": {
        "advanced": True,
        "type": "text", "label": "无回复兜底", "group": "回复模板",
        "path": "messages.no_reply", "help": "AI 返回空内容时的兜底话术；无占位符",
        "default": "唔...我好像有点累了，待会再聊吧~",
    },
    "msg_whats_up": {
        "advanced": True,
        "type": "text", "label": "打招呼", "group": "回复模板",
        "path": "messages.whats_up", "help": "只叫机器人名字时的回复；无占位符",
        "default": "叫我干嘛呀~",
    },
    "msg_check_image": {
        "advanced": True,
        "type": "text", "label": "看图提示", "group": "回复模板",
        "path": "messages.check_image", "help": "只发图片没配文字时的过渡语；无占位符",
        "default": "看看你发了什么图~",
    },

    # ---------------- 语音（本地 TTS） ----------------
    "tts_enabled": {
        "type": "bool", "label": "启用语音", "group": "语音",
        "path": "tts_enabled",
        "help": "开启后 AI 可用 [语音](内容) 发语音；可用 edge/piper 本地合成，或「同人语音 API」（较慢，十几秒~两分钟）",
        "default": True,
    },
    "tts_backend": {
        "type": "select", "label": "TTS 后端", "group": "语音",
        "path": "tts_backend",
        "options": [{"value": "auto", "label": "自动（优先 edge，失败回退 piper）"},
                    {"value": "edge", "label": "edge 在线（最像真人，需联网）"},
                    {"value": "piper", "label": "piper 本地（离线，音色偏播音）"},
                    {"value": "doujin", "label": "同人语音 API（角色音色，慢）"}],
        "help": "edge 用微软 Edge 的免费神经音色，无需 key；piper 完全离线、CPU 合成；"
                "doujin 走咸鱼「AI 同人语音合成」API（异步任务，单条十几秒到两分钟，失败率较高）",
        "default": "auto",
    },
    "tts_doujin_url": {
        "type": "text", "label": "同人语音接口", "group": "语音", "advanced": True,
        "path": "tts_doujin_url",
        "help": "咸鱼「AI 同人语音合成」接口：POST 建任务 → 轮询 task_id → 下载音频",
        "default": "https://apii.xianyuw.cn/api/v1/doujin-ai-voice",
    },
    "tts_doujin_key": {
        "type": "password", "label": "同人语音密钥", "group": "语音",
        "path": "tts_doujin_key",
        "help": "请求头 Authorization: Bearer <密钥>；限速约 10 次/分",
        "default": "",
    },
    "tts_doujin_voice": {
        "type": "select", "label": "同人语音音色", "group": "语音",
        "path": "tts_doujin_voice",
        "options": [{"value": "东雪莲", "label": "东雪莲"},
                    {"value": "阿梓", "label": "阿梓"},
                    {"value": "嘉然", "label": "嘉然"},
                    {"value": "乃琳", "label": "乃琳"},
                    {"value": "科比", "label": "科比"},
                    {"value": "冰糖", "label": "冰糖"},
                    {"value": "蔡徐坤", "label": "蔡徐坤"},
                    {"value": "电棍otto", "label": "电棍otto"},
                    {"value": "丁真", "label": "丁真"},
                    {"value": "雷军", "label": "雷军"},
                    {"value": "兰音", "label": "兰音"},
                    {"value": "尼奈", "label": "尼奈"},
                    {"value": "七海", "label": "七海"}],
        "help": "接口内置的同人角色音色（点音色名可复制；具体音质以接口为准）",
        "default": "东雪莲",
    },
    "tts_doujin_model": {
        "type": "select", "label": "同人语音模型", "group": "语音", "advanced": True,
        "path": "tts_doujin_model",
        "options": [{"value": "", "label": "不指定（接口默认 voxcpm2）"},
                    {"value": "voxcpm2", "label": "voxcpm2"},
                    {"value": "fun-cosyvoice3-0.5b", "label": "fun-cosyvoice3-0.5b"}],
        "help": "留空用接口默认；两个模型都实测过，cosyvoice 音色略有不同",
        "default": "",
    },
    "tts_doujin_prompt": {
        "type": "text", "label": "同人语音风格描述", "group": "语音", "advanced": True,
        "path": "tts_doujin_prompt",
        "help": "可选，自然语言控制，如「请用广东话表达」；留空即默认发音",
        "default": "",
    },
    "tts_doujin_poll_sec": {
        "type": "number", "label": "任务轮询间隔", "group": "语音", "advanced": True,
        "path": "tts_doujin_poll_sec", "min": 5, "max": 30, "step": 1, "unit": "秒",
        "help": "接口限速 10 次/分 → 建议 ≥7 秒（含创建任务的那一次）",
        "default": 7,
    },
    "tts_doujin_timeout": {
        "type": "number", "label": "同人语音总超时", "group": "语音", "advanced": True,
        "path": "tts_doujin_timeout", "min": 30, "max": 300, "step": 10, "unit": "秒",
        "help": "从建任务到拿到音频的上限；超时后回退（auto 模式会试下一个后端）",
        "default": 150,
    },
    "tts_voice": {
        "type": "text", "label": "edge 音色", "group": "语音",
        "path": "tts_voice",
        "help": "如 zh-CN-XiaoyiNeural（活泼少女）/ zh-CN-XiaoxiaoNeural（温柔女声）/ zh-CN-YunxiNeural（少年男声）/ zh-CN-liaoning-XiaobeiNeural（东北话）",
        "default": "zh-CN-XiaoyiNeural",
    },
    "tts_python": {
        "type": "text", "label": "TTS 解释器", "group": "语音", "advanced": True,
        "path": "tts_python",
        "help": "装了 piper 的 python（默认 /root/botnest/tts-venv/bin/python）",
        "default": "/root/botnest/tts-venv/bin/python",
    },
    "tts_model": {
        "type": "text", "label": "TTS 音色模型", "group": "语音", "advanced": True,
        "path": "tts_model",
        "help": "piper 的 .onnx 路径（默认中文女声 zh_CN-huayan-medium）",
        "default": "/root/botnest/data/tts/zh_CN-huayan-medium.onnx",
    },
    "tts_max_chars": {
        "type": "number", "label": "语音最长字数", "group": "语音",
        "path": "tts_max_chars", "min": 5, "max": 80, "step": 5, "unit": "字",
        "help": "超过就走文本、不发语音（QQ 语音太长没人听）",
        "default": 40,
    },
    "tts_timeout": {
        "type": "number", "label": "合成超时", "group": "语音", "advanced": True,
        "path": "tts_timeout", "min": 5, "max": 120, "step": 5, "unit": "秒",
        "help": "子进程合成上限（含模型加载 ~4s）",
        "default": 60,
    },

    # ---------------- 表情包 ----------------
    "sticker_enabled": {
        "type": "bool", "label": "启用表情包", "group": "表情包",
        "path": "sticker_enabled",
        "help": "开启后提示词里会注入「[表情包权限=真]」和标签清单，AI 可输出 [表情:标签]；库在 data/stickers/（stickers.json 与 <标签>/ 同目录）",
        "default": True,
    },
    "sticker_max_per_reply": {
        "type": "number", "label": "每条最多表情数", "group": "表情包",
        "path": "sticker_max_per_reply", "min": 0, "max": 3, "step": 1, "unit": "个",
        "help": "一次 AI 回复最多允许几个表情包（0=等同关闭）；超出的 token 直接丢弃",
        "default": 1,
    },
    "sticker_recent_window_sec": {
        "type": "number", "label": "表情近期去重窗口", "group": "表情包", "advanced": True,
        "path": "sticker_recent_window_sec", "min": 0, "max": 86400, "step": 60, "unit": "秒",
        "help": "同一会话内最近多少秒内发过的同一张表情不再重复选；0=不去重。"
                "窗口内全用过时仍按轮转发下一张。",
        "default": 1800,
    },
    "sticker_cooldown_sec": {
        "type": "number", "label": "同会话表情冷却", "group": "表情包",
        "path": "sticker_cooldown_sec", "min": 0, "max": 600, "step": 5, "unit": "秒",
        "help": "同一会话两次发表情的最小间隔，避免连着刷表情；0=不限制",
        "default": 30,
    },
    "sticker_autocollect": {
        "type": "bool", "label": "自动收集表情", "group": "表情包",
        "path": "sticker_autocollect",
        "help": "开启后，AI 看过的图会先由模型判断能否当表情包：能的话压缩后存进本地表情库（只放现有标签）。"
                "默认关闭——会占用磁盘，也可能把别人发的图收进来。",
        "default": False,
    },
    "sticker_autocollect_max_per_msg": {
        "type": "number", "label": "每条消息最多收集", "group": "表情包", "advanced": True,
        "path": "sticker_autocollect_max_per_msg", "min": 1, "max": 5, "step": 1, "unit": "张",
        "help": "一条消息带多张图时最多尝试几张（避免一组图把额度刷满）",
        "default": 2,
    },
    "sticker_autocollect_max_per_tag": {
        "type": "number", "label": "每标签收集上限", "group": "表情包", "advanced": True,
        "path": "sticker_autocollect_max_per_tag", "min": 20, "max": 500, "step": 10, "unit": "张",
        "help": "单个标签里「自动收集」的张数上限（手动放的图不计入）",
        "default": 60,
    },
    "sticker_autocollect_new_tag": {
        "type": "bool", "label": "允许新建标签", "group": "表情包",
        "path": "sticker_autocollect_new_tag",
        "help": "现有标签都不合适时，允许模型新建一个 1~4 字的标签（如「感动」「阴阳怪气」）。"
                "关掉则只能往现有标签里收；开着标签会变多，用下面的上限兜底。",
        "default": True,
    },
    "sticker_autocollect_max_tags": {
        "type": "number", "label": "标签总数上限", "group": "表情包", "advanced": True,
        "path": "sticker_autocollect_max_tags", "min": 5, "max": 200, "step": 5, "unit": "个",
        "help": "自动新建标签的总数上限（超过就只往现有标签里收）；手动建的标签也算在内",
        "default": 40,
    },

    # ---------------- 消息行为 ----------------
    "auto_recall_pseudo": {
        "type": "bool", "label": "自动撤回伪人消息", "group": "参数",
        "path": "auto_recall_pseudo", "advanced": True,
        "help": "发出后按「撤回延迟」自动撤回（伪人发错话时不易暴露）；需要主程序把 API 回执回调进来",
        "default": False,
    },
    "recall_delay_sec": {
        "type": "number", "label": "撤回延迟", "group": "参数",
        "path": "recall_delay_sec", "min": 5, "max": 3600, "step": 5, "unit": "秒", "advanced": True,
        "help": "开启自动撤回后，消息发出多少秒后撤回",
        "default": 60,
    },
    "error_forward_to_master": {
        "type": "bool", "label": "失败转发主人", "group": "参数",
        "path": "error_forward_to_master",
        "help": "AI 全部模型失败或处理异常时私聊通知主人（只私聊，不发群）；同一会话 5 分钟内最多一条",
        "default": True,
    },

    # ---------------- 元数据（自动生成/只读）----------------
    "command_labels": {
        "type": "json", "label": "指令标签映射", "group": "其它",
        "path": "command_labels", "advanced": True, "readonly": True, "rows": 8,
        "help": "插件启动时自动写入的「触发词 → 指令中文名」映射，供面板显示可读名称；只读",
        "default": {"开启AI对话": "开启AI对话", "关闭AI对话": "关闭AI对话", "模型列表": "查看模型列表", "模型": "查看模型列表", "查看模型": "查看模型列表", "切换模型": "切换模型", "当前模型": "查看当前模型", "用什么模型": "查看当前模型", "清除历史": "清除会话历史", "清空历史": "清除会话历史", "清空记忆": "清除会话历史", "清除所有历史": "清除所有历史", "清空所有历史": "清除所有历史", "清空所有记忆": "清除所有历史"},
    },
    "_note": {
        "type": "textarea", "label": "配置说明（只读）", "group": "其它",
        "path": "_note", "advanced": True, "readonly": True, "rows": 8,
        "default": "伪人AI对话插件配置速查：\n· chat_mode 普通/伪人：普通只认 @ 与唤醒词；伪人再加「被回复触发」和「随机接话」\n· 随机接话＝浮点累积器：每条真人消息累加 0~random_reply_acc_max，满 random_reply_acc_threshold 插一句并归零\n· followup_window_sec 续接窗口：刚回过的人接着说也会回（没 @ 也行），每次回复刷新\n· reply_probability 是「被触发后真的回」的概率（1=必回）\n· user_persona 是人设（每个实例各写各的，别互相拷），default_persona 是兜底\n· 表情包/语音：sticker_* / tts_*（语音内容禁止颜文字）；command_labels 启动时自动生成",
    },
    # ---------------- 2026-12-27：补齐「代码已在用、schema 漏声明」的键 ----------------
    "memory_llm": {
        "type": "bool", "label": "长期记忆 LLM 抽取", "group": "参数",
        "path": "memory_llm",
        "help": "开启后由当前模型从对话里抽取长期记忆（需模型可用）",
        "default": True,
    },
    "memory_llm_timeout": {
        "type": "number", "label": "记忆抽取超时", "group": "参数",
        "path": "memory_llm_timeout", "min": 5, "max": 120, "step": 5, "unit": "秒",
        "help": "长期记忆抽取调模型时的超时时间",
        "default": 20,
    },
    "sticker_autocollect_max_edge": {
        "type": "number", "label": "自动收集表情最长边", "group": "表情包", "advanced": True,
        "path": "sticker_autocollect_max_edge", "min": 64, "max": 2048, "step": 64, "unit": "px",
        "help": "自动收集的表情包压缩后的最长边像素",
        "default": 512,
    },
    "sticker_autocollect_max_kb": {
        "type": "number", "label": "自动收集表情大小上限", "group": "表情包", "advanced": True,
        "path": "sticker_autocollect_max_kb", "min": 50, "max": 1024, "step": 10, "unit": "KB",
        "help": "自动收集的表情包压缩后大小上限（KB）",
        "default": 380,
    },
    "ignore_private_from": {
        "type": "list", "label": "忽略这些 QQ 的私聊", "group": "参数", "advanced": True,
        "path": "ignore_private_from",
        "help": "来自这些 QQ 的私聊消息直接忽略（同部署其他 bot 的 QQ，防相互回复）",
        "default": [],
    },
    "cmd_set_mode": {
        "type": "text", "label": "切换对话模式", "group": "指令", "advanced": True,
        "path": "commands.set_mode", "default": "切换模式",
        "help": "在普通模式与伪人模式之间切换（仅主人）",
    },
    "cmd_remember": {
        "type": "text", "label": "记住", "group": "指令", "advanced": True,
        "path": "commands.remember", "default": "记住",
        "help": "记住一条关于你的信息（记住 <内容>）",
    },
    "cmd_forget": {
        "type": "text", "label": "忘记", "group": "指令", "advanced": True,
        "path": "commands.forget", "default": "忘记",
        "help": "忘记关于你的信息（忘记 [关键词]）",
    },
    "cmd_my_memory": {
        "type": "text", "label": "查看我的记忆", "group": "指令", "advanced": True,
        "path": "commands.my_memory", "default": "查看我的记忆",
        "help": "查看 AI 记住的关于你的信息",
    },
    "cmd_my_memory_alt": {
        "type": "text", "label": "查看我的记忆（别名）", "group": "指令", "advanced": True,
        "path": "commands.my_memory_alt", "default": "我的记忆",
        "help": "「查看我的记忆」的同义触发词",
    },

}

# ===========================================
import re
import json
import time
import sys as _sys
import copy
import atexit

try:                      # 老插件里 print 是唯一的即时日志通道：改成行缓冲，避免错序/丢行
    _sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass
import random
import requests
import base64
import hashlib
import io
import threading
import contextvars
import datetime
from utils.api import send_message, ws_send, ws_delete_msg, http_get
from utils.config import get_config, get_bot_name
from utils.plugin_toggle import is_enabled as _pt_enabled, set_enabled as _pt_set
from utils.command_registry import CommandRegistry
from utils.log import log as _log
import os

# ===== A-1 阶段 0：每账号可变状态收敛到 pseudo_persona_core.state._STATE =====
_PLUGIN_DIR = os.path.dirname(os.path.abspath(__file__))
if _PLUGIN_DIR not in _sys.path:
    _sys.path.insert(0, _PLUGIN_DIR)
try:                       # 单进程多账号：相对导入 → 每账号独立的 pseudo_persona_core
    from .pseudo_persona_core.state import _STATE
except ImportError:        # 旧顶层导入 / 测试按文件加载
    from pseudo_persona_core.state import _STATE

# ===== A-1 阶段 1：提示词组装拆到 pseudo_persona_core.prompts（顶层保留同名别名）=====
try:
    from .pseudo_persona_core import prompts as _prompts
except ImportError:
    from pseudo_persona_core import prompts as _prompts
build_system_prompt = _prompts.build_system_prompt
_supplement_instructions = _prompts._supplement_instructions
_participants_block = _prompts._participants_block
_trigger_block = _prompts._trigger_block
_favor_block = _prompts._favor_block
_sticker_prompt = _prompts._sticker_prompt
_voice_prompt = _prompts._voice_prompt

# ===== A-1 阶段 2：自建搜索服务与工具循环拆到 pseudo_persona_core.search（顶层保留同名别名）=====
try:
    from .pseudo_persona_core import search as _search
except ImportError:
    from pseudo_persona_core import search as _search
_WEB_SEARCH_TOOL = _search._WEB_SEARCH_TOOL
SearchService = _search.SearchService
_SEARCH_SERVICE = _search._SEARCH_SERVICE
_searxng_search = _search._searxng_search
ToolRegistry = _search.ToolRegistry
_TOOLS = _search._TOOLS
_SEARCH_CUE_RE = _search._SEARCH_CUE_RE
_needs_web_search = _search._needs_web_search
_guess_search_queries = _search._guess_search_queries
_prefetch_search_reply = _search._prefetch_search_reply
_tool_reply = _search._tool_reply
_search_reply = _search._search_reply
_call_opts = _search._call_opts

# ===== A-1 阶段 3：模型库/调用/用量拆到 pseudo_persona_core.models，配置读写拆到 config =====
try:
    from .pseudo_persona_core import models as _models_mod
    from .pseudo_persona_core import config as _config_mod
except ImportError:
    from pseudo_persona_core import models as _models_mod
    from pseudo_persona_core import config as _config_mod
_CURRENT_TRIGGER = _models_mod._CURRENT_TRIGGER
DEFAULT_MODEL_COOLDOWN_SEC = _models_mod.DEFAULT_MODEL_COOLDOWN_SEC
_USAGE_FILE = _models_mod._USAGE_FILE
_USAGE_KEEP_DAYS = _models_mod._USAGE_KEEP_DAYS
_HEALTH_CHECK_INTERVAL = _models_mod._HEALTH_CHECK_INTERVAL
_GEMINI_DEFAULT_BASE = _models_mod._GEMINI_DEFAULT_BASE
_THINK_LEVELS = _models_mod._THINK_LEVELS
_GEMINI_BUDGET = _models_mod._GEMINI_BUDGET
_norm_endpoint = _models_mod._norm_endpoint
_providers_raw = _models_mod._providers_raw
_resolve_preset = _models_mod._resolve_preset
_ensure_providers = _models_mod._ensure_providers
_models_raw = _models_mod._models_raw
_norm_model = _models_mod._norm_model
_models = _models_mod._models
_model_by_id = _models_mod._model_by_id
_current_model = _models_mod._current_model
_model_cooldown_sec = _models_mod._model_cooldown_sec
_model_cooling = _models_mod._model_cooling
_mark_model_fail = _models_mod._mark_model_fail
_mark_model_ok = _models_mod._mark_model_ok
_ensure_models = _models_mod._ensure_models
_unique_model_names = _models_mod._unique_model_names
_usage_day_key = _models_mod._usage_day_key
_usage_read_today = _models_mod._usage_read_today
_record_usage = _models_mod._record_usage
_usage_budget_exceeded = _models_mod._usage_budget_exceeded
_notify_budget_exceeded = _models_mod._notify_budget_exceeded
_health_check = _models_mod._health_check
_health_check_loop = _models_mod._health_check_loop
_primary_model_name = _models_mod._primary_model_name
_targets = _models_mod._targets
_gemini_endpoint = _models_mod._gemini_endpoint
_openai_messages_to_gemini = _models_mod._openai_messages_to_gemini
_gemini_parse = _models_mod._gemini_parse
_thinking_payload = _models_mod._thinking_payload
_post_model = _models_mod._post_model
_openai_message = _models_mod._openai_message
_plain_reply = _models_mod._plain_reply
_call_model = _models_mod._call_model
call_ai = _models_mod.call_ai
_atomic_write_json = _config_mod._atomic_write_json
_chmod_private = _config_mod._chmod_private
_dump_config = _config_mod._dump_config
load_config = _config_mod.load_config
reload_config = _config_mod.reload_config
save_config = _config_mod.save_config

# ===== A-1 阶段 4：历史/长期记忆/昵称拆到 pseudo_persona_core.memory =====
try:
    from .pseudo_persona_core import memory as _memory_mod
except ImportError:
    from pseudo_persona_core import memory as _memory_mod
USER_DATA_FILE = _memory_mod.USER_DATA_FILE
LONG_TERM_MEMORY_FILE = _memory_mod.LONG_TERM_MEMORY_FILE
_MEMORY_LLM_MAX_TARGETS = _memory_mod._MEMORY_LLM_MAX_TARGETS
_load_memories = _memory_mod._load_memories
_save_memories = _memory_mod._save_memories
_norm_memory = _memory_mod._norm_memory
_sanitize_memory_text = _memory_mod._sanitize_memory_text
remember_fact = _memory_mod.remember_fact
_memory_scope = _memory_mod._memory_scope
get_user_memories = _memory_mod.get_user_memories
forget_user_memories = _memory_mod.forget_user_memories
_memory_llm_call = _memory_mod._memory_llm_call
_memory_llm_extract = _memory_mod._memory_llm_extract
_memory_extract_async = _memory_mod._memory_extract_async
extract_memory_from_interaction = _memory_mod.extract_memory_from_interaction
build_memory_context = _memory_mod.build_memory_context
load_nicknames = _memory_mod.load_nicknames
get_nickname = _memory_mod.get_nickname
add_to_history = _memory_mod.add_to_history
get_context_for_ai = _memory_mod.get_context_for_ai
clear_history = _memory_mod.clear_history

# ===== A-1 阶段 5：表情/语音/分段发送/引用/图片下载拆到 pseudo_persona_core.media =====
try:
    from .pseudo_persona_core import media as _media_mod
except ImportError:
    from pseudo_persona_core import media as _media_mod
_STICKER_DIR = _media_mod._STICKER_DIR
_STICKER_INDEX = _media_mod._STICKER_INDEX
_STICKER_ROT_FILE = _media_mod._STICKER_ROT_FILE
_STICKER_MAX_KB = _media_mod._STICKER_MAX_KB
_STICKER_RECENT_MAX = _media_mod._STICKER_RECENT_MAX
_TTS_WORKER = _media_mod._TTS_WORKER
_TTS_TMP = _media_mod._TTS_TMP
_VOICE_MAX_KB = _media_mod._VOICE_MAX_KB
_TTS_DOUJIN_MIN_GAP = _media_mod._TTS_DOUJIN_MIN_GAP
_TTS_EMOJI_RE = _media_mod._TTS_EMOJI_RE
_TTS_KEEP_RE = _media_mod._TTS_KEEP_RE
_STICKER_AUTO_PROMPT = _media_mod._STICKER_AUTO_PROMPT
_TOKEN_RE = _media_mod._TOKEN_RE
_QUOTED_IMAGES_MAX = _media_mod._QUOTED_IMAGES_MAX
_load_sticker_rot = _media_mod._load_sticker_rot
_save_sticker_rot = _media_mod._save_sticker_rot
_load_stickers = _media_mod._load_stickers
_sticker_pick = _media_mod._sticker_pick
_tts_available = _media_mod._tts_available
_tts_backends = _media_mod._tts_backends
_tts_synth = _media_mod._tts_synth
_doujin_call = _media_mod._doujin_call
_tts_doujin_synth = _media_mod._tts_doujin_synth
_tts_clean = _media_mod._tts_clean
_voice_segment = _media_mod._voice_segment
_sticker_segment = _media_mod._sticker_segment
_sticker_valid_tag = _media_mod._sticker_valid_tag
_sticker_tag_count = _media_mod._sticker_tag_count
_sticker_auto_collect_async = _media_mod._sticker_auto_collect_async
_sticker_normalize = _media_mod._sticker_normalize
_sticker_known_sigs = _media_mod._sticker_known_sigs
_sticker_store = _media_mod._sticker_store
_sticker_classify = _media_mod._sticker_classify
_sticker_try_ingest = _media_mod._sticker_try_ingest
_voice_tail = _media_mod._voice_tail
_split_voice_tokens = _media_mod._split_voice_tokens
_build_segments = _media_mod._build_segments
_split_messages = _media_mod._split_messages
_send_one = _media_mod._send_one
_send_segments = _media_mod._send_segments
_quoted_content = _media_mod._quoted_content
_remember_own_msg = _media_mod._remember_own_msg
download_image_as_base64 = _media_mod.download_image_as_base64

# ===== A-1 阶段 6：通知/事件/好感度/会话/策略/指令拆到 pseudo_persona_core =====
try:
    from .pseudo_persona_core import notify as _notify_mod
    from .pseudo_persona_core import events as _events_mod
    from .pseudo_persona_core import favor as _favor_mod
    from .pseudo_persona_core import session as _session_mod
    from .pseudo_persona_core import policy as _policy_mod
    from .pseudo_persona_core import commands as _commands_mod
except ImportError:
    from pseudo_persona_core import notify as _notify_mod
    from pseudo_persona_core import events as _events_mod
    from pseudo_persona_core import favor as _favor_mod
    from pseudo_persona_core import session as _session_mod
    from pseudo_persona_core import policy as _policy_mod
    from pseudo_persona_core import commands as _commands_mod
_redact_secrets = _notify_mod._redact_secrets
_notify_master = _notify_mod._notify_master
is_master = _events_mod.is_master
_admin_qqs = _events_mod._admin_qqs
is_admin = _events_mod.is_admin
is_privileged = _events_mod.is_privileged
_fetch_group_admins = _events_mod._fetch_group_admins
is_group_admin = _events_mod.is_group_admin
_require_group_admin = _events_mod._require_group_admin
_self_ids = _events_mod._self_ids
is_at_me = _events_mod.is_at_me
_reply_is_from_bot = _events_mod._reply_is_from_bot
_kick_reply_owner_lookup = _events_mod._kick_reply_owner_lookup
_is_reply_to_me = _events_mod._is_reply_to_me
is_reply_to_me = _events_mod.is_reply_to_me
extract_text = _events_mod.extract_text
extract_images = _events_mod.extract_images
extract_mentions = _events_mod.extract_mentions
_fmt_mentions = _events_mod._fmt_mentions
_text_with_mentions = _events_mod._text_with_mentions
_MEMBER_NAME_TTL = _events_mod._MEMBER_NAME_TTL
_resolve_person_name = _events_mod._resolve_person_name
_remember_speaker = _events_mod._remember_speaker
_previous_speaker = _events_mod._previous_speaker
split_msg = _events_mod.split_msg
_build_at_segments = _events_mod._build_at_segments
_gid_key = _events_mod._gid_key
_FAVOR_TAG_RE = _favor_mod._FAVOR_TAG_RE
_FAVOR_OLD_RE = _favor_mod._FAVOR_OLD_RE
_wordlib_module = _favor_mod._wordlib_module
_extract_favor = _favor_mod._extract_favor
_apply_favor = _favor_mod._apply_favor
_HISTORY_FILE = _session_mod._HISTORY_FILE
_load_history_file = _session_mod._load_history_file
_write_history_snapshot = _session_mod._write_history_snapshot
_save_history_file = _session_mod._save_history_file
_mark_history_dirty = _session_mod._mark_history_dirty
_history_writer_loop = _session_mod._history_writer_loop
_atexit_flush_history = _session_mod._atexit_flush_history
get_session_key = _session_mod.get_session_key
_session_worker_loop = _session_mod._session_worker_loop
_ensure_session_worker = _session_mod._ensure_session_worker
_enqueue_session_item = _session_mod._enqueue_session_item
_own_bot_qqs = _policy_mod._own_bot_qqs
_is_own_bot = _policy_mod._is_own_bot
_LAST_REPLY_MAX = _policy_mod._LAST_REPLY_MAX
_mark_replied = _policy_mod._mark_replied
_is_followup = _policy_mod._is_followup
_PRUNE_INTERVAL = _policy_mod._PRUNE_INTERVAL
_throttle_params = _policy_mod._throttle_params
_window_count = _policy_mod._window_count
_note_trigger = _policy_mod._note_trigger
_weight_for = _policy_mod._weight_for
_reply_gap_required = _policy_mod._reply_gap_required
_last_reply_of = _policy_mod._last_reply_of
_strip_peer_names = _policy_mod._strip_peer_names
_bump_acc = _policy_mod._bump_acc
_refund_acc = _policy_mod._refund_acc
_consume_acc_refund = _policy_mod._consume_acc_refund
_reset_acc = _policy_mod._reset_acc
_prune_runtime_state = _policy_mod._prune_runtime_state
_reset_session_runtime = _policy_mod._reset_session_runtime
_CMD_WH_FIXED = _policy_mod._CMD_WH_FIXED
_cmd_wh_files = _policy_mod._cmd_wh_files
_cmd_wh_words = _policy_mod._cmd_wh_words
_is_command_whitelisted = _policy_mod._is_command_whitelisted
_cmd_enable = _commands_mod._cmd_enable
_cmd_disable = _commands_mod._cmd_disable
_model_list_lines = _commands_mod._model_list_lines
_cmd_model_list = _commands_mod._cmd_model_list
_cmd_switch_model = _commands_mod._cmd_switch_model
_chat_mode_for = _commands_mod._chat_mode_for
_set_chat_mode = _commands_mod._set_chat_mode
_cmd_mode_pseudo = _commands_mod._cmd_mode_pseudo
_cmd_mode_normal = _commands_mod._cmd_mode_normal
_cmd_set_mode = _commands_mod._cmd_set_mode
_cmd_current_model = _commands_mod._cmd_current_model
_cmd_clear_history = _commands_mod._cmd_clear_history
_cmd_clear_all = _commands_mod._cmd_clear_all
_cmd_remember = _commands_mod._cmd_remember
_cmd_forget = _commands_mod._cmd_forget
_cmd_my_memory = _commands_mod._cmd_my_memory
_MESSAGES_FILE = _config_mod._MESSAGES_FILE
_load_messages = _config_mod._load_messages
msg = _config_mod.msg
cmd = _config_mod.cmd

# ============ 消息文本配置（与 persona_config.json 合并）============

_load_messages()

load_config()
if _ensure_models():                # 首次启动：把旧的 glm/gemini 两槽位迁成模型库
    _dump_config()
if _ensure_providers():             # 运营商预设：补 id / 名称去重
    _dump_config()
_unique_model_names(_STATE.CONFIG.get("models") or [])   # 补齐 id / 显示名去重（手写 JSON 也能用）

# 启动后台清理线程
_STATE._health_thread = threading.Thread(target=_health_check_loop, daemon=True)
_STATE._health_thread.start()

_STATE.message_history = _load_history_file()
_STATE._history_writer = threading.Thread(target=_history_writer_loop, name="pseudo-history-writer", daemon=True)
_STATE._history_writer.start()
_session_mod.bind_module(__name__, _sys.modules.get(__name__))

atexit.register(_atexit_flush_history)

# ============ 指令注册表（集中定义，一眼可读）============
registry = CommandRegistry("AI对话")

# 注册指令：名称 / 触发词 / 描述 / 处理函数 / 权限 / 匹配方式
registry.register("开启伪人（模式）", [cmd("mode_on", "开启伪人模式")], "把对话模式切到伪人模式（@/唤醒词/被回复/随机接话都会回）", _cmd_mode_pseudo, master_only=False)
registry.register("关闭伪人（模式）", [cmd("mode_off", "关闭伪人模式")], "把对话模式切回普通模式（只认 @/唤醒词，仍保留续接窗口）", _cmd_mode_normal, master_only=False)
registry.register("开启AI对话", [cmd("enable", "开启AI对话")], "开启 AI 对话（群内=本群，私聊=全局）", _cmd_enable, master_only=False, kind="suffix")
registry.register("关闭AI对话", [cmd("disable", "关闭AI对话")], "关闭 AI 对话（群内=本群，私聊=全局）", _cmd_disable, master_only=False, kind="suffix")
registry.register("模型列表", [cmd("model_list", "模型列表"), cmd("model_list_alt", "模型"), cmd("model_list_alt2", "查看模型")], "查看模型库（图片卡片）", _cmd_model_list, master_only=True)
registry.register("切换模型", [cmd("switch_model", "切换模型")], "切换模型库里的模型（切换模型 <显示名>）", _cmd_switch_model, master_only=True, kind="prefix")
registry.register("查看当前模型", [cmd("current_model", "当前模型"), cmd("current_model_alt", "用什么模型")], "查看当前使用的 AI 模型", _cmd_current_model, master_only=True)
registry.register("切换对话模式", [cmd("set_mode", "切换模式")], "在普通模式（只认 @/唤醒词）与伪人模式（+被回复+随机接话）之间切换", _cmd_set_mode, master_only=True, kind="prefix")
registry.register("记住", [cmd("remember", "记住")], "记住一条关于你的信息（记住 <内容>）", _cmd_remember, master_only=False, kind="prefix")
registry.register("忘记", [cmd("forget", "忘记")], "忘记关于你的信息（忘记 [关键词]）", _cmd_forget, master_only=False, kind="prefix")
registry.register("查看我的记忆", [cmd("my_memory", "查看我的记忆"), cmd("my_memory_alt", "我的记忆")], "查看 AI 记住的关于你的信息", _cmd_my_memory, master_only=False)
registry.register("清除会话历史", [cmd("clear_history", "清除历史"), cmd("clear_history_alt", "清空历史"), cmd("clear_history_alt2", "清空记忆")], "清除当前会话的对话历史", _cmd_clear_history, master_only=True)
registry.register("清除所有历史", [cmd("clear_all", "清除所有历史"), cmd("clear_all_alt", "清空所有历史"), cmd("clear_all_alt2", "清空所有记忆")], "清除全部会话的对话历史", _cmd_clear_all, master_only=True)

# 同步指令中文名到配置（Web 面板展示可读指令名）
_STATE.CONFIG.setdefault("command_labels", {}).update(registry.labels())
save_config()

def handle(event):
    """插件入口"""
    msg_type = event.get("message_type")
    if msg_type not in ["group", "private"]:
        return False

    text = (extract_text(event) or "").strip()
    # 官方平台指令菜单会插入「/开启AI对话」这类带斜杠的命令
    text = text.lstrip("/")
    images = extract_images(event)
    user_id = event.get("user_id", 0)
    # 本条 @ 了谁（排除机器人自己）：extract_text 只拼 text 段，at 段会整个丢掉，
    # 于是「@张三 你还不睡啊」到模型那里只剩「还不睡啊」→ 它以为是在问自己。
    mentions = extract_mentions(event)

    # 不响应机器人自己发出的消息（优先使用 event.self_id）
    self_id = str(event.get("self_id", get_config("BOT_QQ", 0)))
    if str(user_id) == self_id:
        # debug 级：默认不显示（插件未生效/未处理时无需提示过滤）
        _log('debug', f'过滤自消息: user_id={user_id}')
        return False

    # ===== 总开关 / 分群开关：只有「开启/关闭AI对话」能穿过，其它指令一律不处理 =====
    # 之前把特权指令放在开关检查**前面**，导致插件没开时「开启伪人模式」照样执行、
    # 把 group_chat_modes 改成了 pseudo（用户 2026-11-02 发现的问题）。
    _blocked = (not _STATE.CONFIG.get("enabled", True)) or \
               (msg_type == "group" and not _pt_enabled(event.get("group_id"), "pseudo"))
    if _blocked:
        _switch_kw = {w for w in (cmd("enable", "开启AI对话"), cmd("disable", "关闭AI对话")) if w}
        _t = (text or "").strip()
        if (is_privileged(event) or is_group_admin(event)) and \
                any(_t == w or _t.endswith(w) for w in _switch_kw):
            # 只放行开关指令，让主人/群管能把插件重新打开。
            # ⚠ 不能 master_cmds_only=True：开启/关闭AI对话 是 master_only=False，
            #   会被"仅主人指令"过滤掉 → 插件关了以后再也打不开（2026-12-03 反馈）。
            return bool(registry.dispatch(event, text, is_privileged(event) or is_group_admin(event)))
        # 记忆管理不依赖 AI 开关
        if any(_t.startswith(w) for w in ("记住", "忘记", "查看我的记忆", "我的记忆")):
            return bool(registry.dispatch(event, text, is_privileged(event) or is_group_admin(event)))
        return False

    # ===== 特权指令（开关类：主人 + 管理员，注册表统一分发） =====
    if registry.dispatch(event, text, is_privileged(event), master_cmds_only=True):
        return True

    # ===== 管理指令（需 @ 机器人触发）：主人/管理员可跑全部；
    # 群主/群管理员（is_group_admin）只放行 master_only=False 的指令（模式/插件开关/记忆），
    # 模型切换、清历史等仍限主人/管理员。 =====
    if (is_privileged(event) or is_group_admin(event)) and is_at_me(event):
        if registry.dispatch(event, text, is_privileged(event)):
            return True

    if not text and not images:
        return False

    # ===== 指令白名单：其他插件的功能指令不当作闲聊，放行给对应插件 =====
    # （视频解析/JM/结婚/词库等插件按字母序在本插件之后，若不放行会被私聊/触发逻辑拦截）
    if text and _is_command_whitelisted(text):
        _log('debug', f'指令白名单放行: {text[:30]}')
        return False
    
    # ===== 护栏：本部署的 bot 之间不互相回话（防无限互聊烧配额）=====
    if msg_type == "private" and _is_own_bot(user_id):
        _log('info', f'忽略本部署另一个 bot 的私聊: user_id={user_id}')
        return False

    # 记下"这句是谁说的"（不记内容）：判断「上一条是谁」只用它，不进 AI 上下文
    _remember_speaker(event)

    # ===== 触发判定（按对话模式）=====
    #   普通模式：被 @ 、或消息里出现机器人名字（唤醒词）
    #   伪人模式：普通模式 + 「有人回复机器人」+ 「随机接话」
    mode = _chat_mode_for(event)          # 群聊按本群设置，私聊按全局
    triggered = False
    trigger_kind = ""          # 为什么回：private / at / wake / reply / random / followup
    bot_name = _STATE.CONFIG.get("bot_name", get_bot_name())
    has_image = len(images) > 0

    # 群聊里另一个"本部署的 bot"发的消息：**不给唤醒词和随机接话**。
    # 否则两个 bot 会互相点名死循环（2026-10-31 实测：40 秒互相刷了 9+ 条，烧 AI 配额）。
    # 明确 @ 我、或回复我的消息仍然算（那是显式意图，也方便测试联动）。
    _peer_bot = (msg_type == "group" and _is_own_bot(user_id))
    # 随机累积：所有真人的群消息都参与累加（含 @ 别人的、图片），攒够阈值就插话
    _acc_hit = False
    if msg_type == "private":
        triggered = True  # 私聊默认直接对话，无需 @ 或提及名字
        trigger_kind = "private"
        print("[AI对话] 私聊触发")
    elif is_at_me(event):
        print("[AI对话] 被 @ 触发")
        triggered = True
        trigger_kind = "at"
    elif text and bot_name in text and _peer_bot:
        print(f"[AI对话] 忽略本部署 bot 的唤醒词（防互触发）: {text[:24]}")
    elif text and bot_name in text:
        print(f"[AI对话] 唤醒词触发: {text}")
        triggered = True
        trigger_kind = "wake"
    elif mode == "pseudo" and _is_reply_to_me(event):
        print("[AI对话] 被回复触发（伪人模式）")
        triggered = True
        trigger_kind = "reply"
    elif mode == "pseudo" and not _peer_bot and _is_followup(event):
        print(f"[AI对话] 续接触发（刚回过的同一个人）: {text[:24] if text else ''}")
        triggered = True
        trigger_kind = "followup"
    elif mode == "pseudo" and not _peer_bot and (text or images):
        # 随机接话放最后：不抢占 @/唤醒词/被回复/续接窗口，也不消耗它们的触发权
        try:
            _acc_hit = _bump_acc(event)
        except Exception:
            _acc_hit = False
        if _acc_hit:
            print(f"[AI对话] 随机接话命中（累积到 {_STATE.CONFIG.get('random_reply_acc_threshold')}）: {(text or '')[:24]}")
            triggered = True
            trigger_kind = "random"

    if not triggered:
        # 非触发消息：私聊全部记录；群聊默认仅记录与机器人相关的消息（回复/提及），
        # 避免无关闲聊污染 AI 上下文（可通过 record_group_unrelated 开启全记录）
        if msg_type == "group" and not _is_reply_to_me(event) and not _STATE.CONFIG.get("record_group_unrelated", False):
            return False
        add_to_history(event, "user", _text_with_mentions(text or "[图片]", mentions),
                       triggered=triggered, has_image=has_image, user_id=user_id)
        return False

    # ===== 自适应降频（方案 A）：基础概率 × 滑动窗口权重，主人在此之上直接放行 =====
    _weight, _seen = _note_trigger(event, user_id)
    if _weight < 1.0:
        _gap = _reply_gap_required(_weight)
        _last = _last_reply_of(event, user_id)
        if _gap > 0 and _last is not None and (time.time() - _last) < _gap:
            print(f"[AI对话] 降频跳过：{user_id} 窗口内第 {_seen} 次触发 → 权重 {_weight:.2f}，"
                   f"距上次回复 {(time.time() - _last):.0f}s < 要求 {_gap:.0f}s")
            if trigger_kind == "random":
                _refund_acc(event)
            add_to_history(event, "user", _text_with_mentions(text or "[图片]", mentions),
                           triggered=triggered, has_image=has_image, user_id=user_id)
            return False
    _p_eff = max(0.0, min(1.0, float(_STATE.CONFIG.get("reply_probability", 1.0) or 0) * _weight))
    if random.random() > _p_eff:
        if _weight < 1.0:
            print(f"[AI对话] 降频跳过：{user_id} 窗口内第 {_seen} 次触发 → 权重 {_weight:.2f}，"
                   f"实际概率 {_p_eff:.2f}")
        if trigger_kind == "random":
            _refund_acc(event)
        add_to_history(event, "user", _text_with_mentions(text or "[图片]", mentions),
                       triggered=triggered, has_image=has_image, user_id=user_id)
        return False
    if trigger_kind == "random":
        _consume_acc_refund(event)

    clean_text = re.sub(r'@\S+\s*', '', text).strip() if text else ""
    # 去掉开头的 bot name，避免 AI 看到自己名字后复读
    if clean_text and bot_name in clean_text:
        clean_text = re.sub(r'^' + re.escape(bot_name) + r'\s*', '', clean_text).strip()
    if not clean_text and not images:
        clean_text = msg("whats_up", "叫我干嘛呀~")
    elif not clean_text and images:
        clean_text = msg("check_image", "看看你发了什么图~")

    # 入会话队列后台处理（AI 调用不阻塞主消息循环；同会话 FIFO 串行，
    # 连续多条消息按到达顺序依次回复，后一条能读到前一条的上下文）
    if not is_master(event) and _usage_budget_exceeded():
        print(f"[AI对话] 今日用量已达上限（ai_daily_budget），跳过 {trigger_kind} 触发")
        _notify_budget_exceeded()
        return False
    session_key = get_session_key(event)
    _enqueue_session_item(session_key,
                          (event, text, clean_text, images, user_id, has_image, trigger_kind, mentions))
    return True

def _process_ai_item(event, text, clean_text, images, user_id, has_image,
                     trigger_kind="", mentions=None):
    """worker 内串行处理一条触发消息：取上下文(不含本条) → 记历史 → AI → 回复

    trigger_kind / mentions 决定模型看到的「这条是谁对谁说的」——
    随机接话认错对象就是缺了这一层（放在 worker 里解析名字，主消息循环不碰网络）。
    """
    try:
        mentions = list(mentions or [])
        if mentions:
            # at 段自带 name 就用它，否则在这里查一次（worker 线程，有缓存）
            mentions = [(qq, name or _resolve_person_name(qq, event)) for qq, name in mentions]

        # 此刻该会话历史尚未包含本条（触发消息统一在 worker 内按 FIFO 记录）
        context = get_context_for_ai(event)
        add_to_history(event, "user", _text_with_mentions(text or "[图片]", mentions),
                       triggered=True, has_image=has_image, user_id=user_id)

        if clean_text and user_id:
            extract_memory_from_interaction(user_id, clean_text,
                                            scope=_memory_scope(event))

        # 这条消息引用了别的消息？取回被引用的正文/原图，一起交给模型（只取一层）
        quoted = _quoted_content(event)
        _user_text = clean_text
        _imgs = list(images or [])
        if quoted:
            print(f"[AI对话] 引用消息: {quoted['name']}({quoted['qq']}): {quoted['text'][:40]}")
            _qimgs = [u for u in (quoted.get("images") or []) if u]
            if _qimgs:
                # 被引用的消息里是图片：把原图 URL 并进本次请求，否则模型只收到 "[图片]" 四个字
                _imgs.extend(_qimgs)
                _imgs = _imgs[:3]           # 本条 + 引用合计最多 3 张
                print(f"[AI对话] 引用里带 {len(_qimgs)} 张原图，已随本条一起交给模型"
                      f"（合计 {len(_imgs)} 张）")
            _extra = ""
            if trigger_kind == "random" and str(quoted.get("qq")) != str(event.get("self_id", "")):
                # 随机接话时，这条是在回复别人 → 更不能当成在跟自己说话
                _extra = (f"（另外：这条消息是在回复「{quoted['name']}({quoted['qq']})」的旧消息，"
                          f"是在跟那个人说话，不是对你说的）\n")
            _hint = ("（被引用消息里的图片已作为原图附在本条消息中，可以直接看图回答）\n"
                     if _qimgs else "")
            _user_text = (f"[引用的消息] {quoted['name']}({quoted['qq']}): {quoted['text']}\n"
                          f"（上一行是对方这次回复引用的旧消息，不是他现在说的话）\n"
                          f"{_hint}"
                          f"{_extra}"
                          f"{clean_text}")
        if mentions:
            _label = _fmt_mentions(mentions)
            print(f"[AI对话] 本条 @ 了: {_label}（触发方式: {trigger_kind or '-'}）")
            _user_text = (f"（这条消息 @ 了 {_label}，是对他们说的，不是对你说的）\n" + _user_text
                          if trigger_kind == "random"
                          else f"（这条消息 @ 了 {_label}）\n" + _user_text)

        # 上一条是别人说的？"很可能是在回他"——没有 @ 时最靠谱的线索
        prev_name = ""
        if trigger_kind in ("random", "followup", "reply", "wake"):
            _prev = _previous_speaker(event, user_id)
            if _prev:
                _prev_uid, _prev_nm = _prev
                if str(_prev_uid) not in [str(q) for q, _ in mentions]:
                    prev_name = _prev_nm or _resolve_person_name(_prev_uid, event)
                    if prev_name:
                        print(f"[AI对话] 上一条是 {prev_name}({_prev_uid}) 说的")

        response, error = call_ai(_user_text, context, _imgs, user_id=user_id, event=event,
                                  trigger=trigger_kind, mentions=mentions, prev_name=prev_name,
                                  mode=_chat_mode_for(event),
                                  web_search=bool(_STATE.CONFIG.get("web_search_enabled", False)))
        if error:
            print(f"[AI对话] {error}")
            _notify_master(f"AI 调用失败（{get_session_key(event)}）：{error}", key=get_session_key(event))
        if not response:
            response = msg("no_reply", "唔...我好像有点累了，待会再聊吧~")

        # 后处理：去 AI 开头的 meta 确认
        response = re.sub(r'^(?:好的[，,].*?[。！]|我知道了[。！]|收到[。！]|明白[了]?[。！])[\s]*', '', response).strip()
        # 去重：去除完全重复的整行
        _seen = []
        for _line in response.split('\n'):
            _ls = _line.strip()
            if _ls and _ls not in _seen:
                _seen.append(_ls)
        response = '\n'.join(_seen)
        response = re.sub(r'[ \t]+', ' ', response).strip()

        add_to_history(event, "assistant", response, triggered=True, user_id=user_id)

        # 好感度标记：[好感:+N] 是给系统的指令，必须从正文里摘掉再发（对方不该看到）
        _favor_hits = []
        try:
            response, _favor_hits = _extract_favor(response)
            # 只有 QQ 与「本次对话对象」一致才认（旧写法没写 QQ 的才算给他自己）；
            # 写别人 / 写得对不上 → 一律忽略，避免"记错人"
            # 只认「本次对话对象」的标记；写别人/写错一律静默忽略（不打日志，免得刷屏）
            _favor_delta = sum(_n for _qq, _n in (_favor_hits or [])
                               if _qq is None or str(_qq) == str(user_id))
            if _favor_delta:
                print(f"[AI对话] AI 申请好感度 +{_favor_delta}（{user_id}）")
            if not (response or "").strip():
                # 模型只吐了个标记、没有正文：宁可这次不发，也不要发一条空消息
                print("[AI对话] 回复正文为空（只有好感度标记）→ 本次不发送")
                return
        except Exception as _e:
            _favor_delta = 0
            print(f"[AI对话] 好感度标记解析失败（忽略）: {_e}")

        # 降频状态：回复里不点名/@对方 —— AI 互踢靠「艾特」和「叫名字」唤醒对面，
        # 把这两个掐掉，对面就听不到自己名字了（正常聊天不启用，只在权重 < 1 时生效）
        try:
            _w_now, _ = _weight_for(event, user_id)
            if _w_now < 1.0 and bool(_STATE.CONFIG.get("strip_peer_names", True)):
                _before = response
                _stripped = [_strip_peer_names(p, event) for p in split_msg(response)]
                _stripped = [p for p in (_stripped or []) if p.strip()]
                if _stripped:
                    response = "|#|#|".join(_stripped)
                if _before.strip() != response.strip():
                    print(f"[AI对话] 降频去点名：{_before[:40]!r} → {response[:40]!r}")
        except Exception as _e:
            print(f"[AI对话] 去点名失败（忽略）: {_e}")

        parts = split_msg(response)
        session_key = get_session_key(event)
        allowed_at = set()
        try:
            if event.get("user_id"):
                allowed_at.add(str(event.get("user_id")))
            with _STATE._history_lock:
                _hist_recs = list(_STATE.message_history.get(session_key) or [])
            for rec in _hist_recs:
                if rec.get("role") == "user" and rec.get("user_id"):
                    allowed_at.add(str(rec.get("user_id")))
            for m in (mentions or []):
                allowed_at.add(str(m[0]))
            for seg in (event.get("message") or []):
                if isinstance(seg, dict) and seg.get("type") == "at":
                    q = str((seg.get("data") or {}).get("qq") or "")
                    if q:
                        allowed_at.add(q)
        except Exception:
            allowed_at = set()
        # 刷新续接窗口：接下来这个人的话继续回。
        # 但**随机接话不算**——那是自己插一句，不是跟他建立了对话；
        # 否则线上踩过：随机插话后，对方下一句明明是回别人的（「无聊就去睡嘛」回 Α），
        # 机器人却当成在跟自己说，接着答「才不无聊呢」= 认错对象。
        if trigger_kind == "random":
            print("[AI对话] 随机接话不续接（不把别人的对话当成跟自己在聊）")
        else:
            _mark_replied(event, user_id)
        budget = {"left": int(_STATE.CONFIG.get("sticker_max_per_reply", 1) or 0)}
        for i, part in enumerate(parts):
            if i > 0:
                time.sleep(random.uniform(
                    _STATE.CONFIG.get("split_delay_min", 1),
                    _STATE.CONFIG.get("split_delay_max", 3)
                ))
            segs = _build_segments(part, session_key, budget, allowed_at=allowed_at)
            _send_segments(event, segs)
            print(f"[AI对话] 发送: {part}")
        # 回复真的发出去了，才落实好感度（wordlib 会按单次/每日上限再削一层）
        if _favor_delta:
            _apply_favor(event, user_id, _favor_delta)
        # 表情包自动入库：AI 刚看过这些图且已回复 → 后台判定/打标/入库（不拖慢回复）
        if images and _STATE.CONFIG.get("sticker_autocollect", False):
            _sticker_auto_collect_async(images)
    except Exception as e:
        print(f"[AI对话] AI处理异常: {e}")
        _notify_master(f"处理异常（{get_session_key(event)}）：{e}", key=get_session_key(event))
        import traceback
        traceback.print_exc()

def get_stats():
    _cur = _current_model()
    stats = {"model": (_cur.get("name") if _cur else None)
             or _STATE.CONFIG.get("current_model") or "未配置"}
    with _STATE._history_lock:
        _items = [(k, list(v)) for k, v in _STATE.message_history.items()]
    for key, history in _items:
        stats[key] = {
            "total": len(history),
            "triggered": sum(1 for h in history if h.get("triggered")),
            "images": sum(1 for h in history if h.get("has_image"))
        }
    stats["usage_today"] = _usage_read_today()
    stats["usage_budget"] = int(_STATE.CONFIG.get("ai_daily_budget", 0) or 0)
    return stats

def _on_unload():
    """plugin_loader 卸载钩子（S1-1/重载）：先停旧 writer，再最终刷盘并注销 atexit。"""
    _STATE._PLUGIN_STOP.set()
    _STATE._HISTORY_FLUSH_EVT.set()
    try:
        _STATE._history_writer.join(timeout=3)
    except Exception:
        pass
    try:
        _save_history_file()
    except Exception as e:
        print(f"[AI对话] 卸载时保存历史失败: {e}")
    try:
        import queue as _queue
        with _STATE._session_workers_lock:
            recs = list(_STATE._session_workers.values())
            for rec in recs:
                rec["closing"] = True
                q = rec["q"]
                while True:
                    try:
                        q.get_nowait()
                    except _queue.Empty:
                        break
                try:
                    q.put_nowait(None)
                except Exception:
                    pass
    except Exception:
        pass
    try:
        atexit.unregister(_atexit_flush_history)
    except Exception:
        pass

# ===== A-1 阶段 6 装配：会话 worker 通过 getter 延迟取当前 `_process_ai_item`（测试/重载可替换）=====
_session_mod.set_processor(lambda: _process_ai_item)

__all__ = ["handle", "clear_history", "get_stats"]
