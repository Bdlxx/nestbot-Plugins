# AI 对话（pseudo_persona）

`pseudo_persona.py` — 群聊 AI 对话插件：**普通模式 + 伪人模式**，支持模型库多模型（OpenAI 兼容 / Gemini 原生）、识图、分群历史与长期记忆、联网搜索、语音与表情包。

## 功能

- **普通模式**：@ 或叫机器人名字触发（唤醒词/回复概率可配；`is_at_me` 认 `BOT_QQ`、`QQ_AUTOBIND_SELF_QQ` 官方群内 QQ 与事件 `self_id`，双接入下 @ 官方号也触发）；私聊全回（bot 互不回话护栏除外）
- **伪人模式**：装群友混聊、被回复触发、随机接话（浮点累积器，按累积阈值触发）、续接窗口（最近回过的人窗口内免 @ 继续回）、自定义人格；触发优先级 `private → at → wake → reply → followup → random`，随机接话 `_bump_acc` 只在最终随机分支调用，不抢占续接窗口、不消耗其触发权
- **模型管理**：运营商预设 + 模型库（显示名/调用名称/协议/思考等级/识图）、当前模型、失败冷却（默认 120s）、上次成功模型粘性；群内「切换模型 <显示名>」仅主人
- **对话上下文**：分群独立历史（`max_history` 默认 50）、`context_window`（默认 20；最近 N 条原文，更早压缩为摘要，最多 12 条×50 字）、清除历史
- **长期记忆与好感度/代币**：`记住` / `忘记` / `我的记忆` + 关键词触发的 LLM 自动抽取（`memory_llm`，走统一 `_call_model` 回退链，不污染对话冷却/粘性）；每人上限 30 条，锁 + 原子写。回复里的 `[代币：QQ号，+N]` 标记由 `wordlib` 落盘好感度，正文会剥掉，降频/刷屏时不记
- **联网搜索**：`web_search_enabled`（**默认开**，归在「普通模式」组；统一走自建 SearXNG 搜索服务 `SearchService`，不使用任何模型厂商服务端联网工具）；OpenAI 兼容模型经 `ToolRegistry` 的 `web_search` function 工具循环（最多 `web_search_max_rounds`=3 轮），Gemini 原生或工具循环 400 降级走 `_prefetch_search_reply`（`_needs_web_search` 线索/问句判断 + `_guess_search_queries` 提取 1~3 查询词，预取结果注入消息后普通调用）；结果带内存缓存 `web_search_cache_sec`(300s，0=不缓存、失败不缓存)、按 URL/标题去重、最多 `web_search_max_results`(12 条)、摘要截断 300 字
- **引用解析**：`_quoted_content(event, limit=200)` 还原被引用的正文与图片，失败不影响正常回复
- **被回复判定**：`_is_reply_to_me` / `is_at_me` 统一用 `_self_ids(event)`（事件 `self_id` + `BOT_QQ` + `QQ_AUTOBIND_SELF_QQ` 官方群内 QQ），后台 `_reply_is_from_bot` 按自家 ID 集合核验；`handle()` 非触发消息的历史记录门改用精确版 `_is_reply_to_me`，避免别人互相回复污染上下文（宽松版 `is_reply_to_me` 按 `PLUGINS.md §8.1` 有意保留）
- **降频**：自适应滑动窗口（`free_n`=6 / `window_sec`=300 / `step`=0.03 / `recover`=0.02 / `recover_sec`=60 / `floor`=0.2 / `gap_base`=20 / `strip_peer_names`），权重自动回升；`_last_reply` 记录最近 3 位被回复者 `[(uid, ts), ...]`，`_is_followup` 按人判断，`_reply_gap_required` 按 `_last_reply_of(event, user_id)` 比较，不再跨人误伤；主人不再恒 1.0，改为下限 `max(floor, 0.5)` 仍受降频约束
- **随机接话细节**：`_bump_acc` 带 `_acc_ts` 1 小时 TTL（超时归零重新累积），命中记 `_acc_refund`；因降频/gap 跳过时 `_refund_acc` 退还累积值，不必从 0 重攒
- **语音 (TTS)**：可开关，支持 edge/piper/同人语音，失败/超长降级为文本
- **表情包**：可开关，支持自动收集表情；按标签**持久化轮转**取图（首次随机起点、之后顺序推进，重启后接着上次下一张）；`sticker_recent_window_sec`(默认 1800s，0=不去重) 内同会话发过的同图跳过，窗口内全用过则仍发轮转到的那张；冷却期跳过不推进计数
- **会话队列与可靠性**：每会话有界队列（`session_queue_max`=8，满丢最旧）+ 空闲回收（`session_idle_sec`=300）；历史去抖后台写盘；`_prune_runtime_state` 每 60s 清理 `_acc` / `_last_reply` / `_weights` / `_recent_triggers` 过期会话；`clear_history` 同步 `_reset_session_runtime` 归零累积/续接/降频并丢弃该会话排队旧触发；`_on_unload` 重载清理钩子与 atexit 守卫，避免重载后旧回调回写旧历史

## 指令（默认词可在「指令」组改，均无空格）

- `开启AI对话` / `关闭AI对话`（后缀匹配；群内=本群，私聊=全局）
- `开启伪人模式` / `关闭伪人模式` / `切换模式 普通|伪人`
- `模型列表`（备用 `模型` / `查看模型`）· `切换模型 <显示名>` · `当前模型`（备用 `用什么模型`）——仅主人
- `清除历史`（`清空历史` / `清空记忆`，只清当前会话）· `清除所有历史`（`清空所有历史` / `清空所有记忆`）——仅主人
- `记住 <内容>` · `忘记 [关键词]` · `我的记忆`（`查看我的记忆`）
- 完整触发词与中文标签以 `__config_schema__` 的 `commands.*` / `command_labels` 为准

## 配置分组

按 `__config_schema__` 首次出现顺序：**模型管理**（运营商预设/模型库/当前模型/失败冷却）→ **常用**（对话模式/插件总开关/指令白名单）→ **联网搜索**（自建 SearXNG 地址/最大轮数/缓存与结果条数上限，后两项 `advanced`）→ **普通模式**（联网搜索开关/回复概率/唤醒词等）→ **降频** → **参数**（历史与上下文/队列与空闲回收/温度/超时/撤回/长期记忆等）→ **伪人模式**（随机接话/续接窗口/自定义人格）→ **人设** → **指令** → **回复模板** → **语音** → **表情包**（含 `advanced` `sticker_recent_window_sec` 等）→ **其它**（只读说明）。标 `advanced` 的字段折叠在「高级选项」。

## 数据文件（每账号 `data/`）

- `persona_config.json` — 配置、模型库/运营商预设、人设与自定义人格（含密钥，0600 原子写）
- `ai_history.json` — 分群对话历史（全会话一份，去抖后台写盘）
- `long_term_memory.json` — 长期记忆（每人上限 30 条）
- `user_data.json` — 昵称/用户数据（wordlib 写，AI 只读）
- `stickers/` — 表情包（`stickers.json` 索引与 `<标签>/` 同目录、`sticker_rot.json` 轮转/近期记录，与索引分离防自动入库覆盖）
- `tts_cache/` — TTS 临时音频缓存

## 注意

- 需要配置可用的模型库（`models` / `providers` / `current_model` 等）与对应 API 密钥；`current_model` 留空或失效时自动使用第一条启用的模型。
- `health_check_interval` 只清过期模型冷却（默认 1800s），不再探测主模型；回退成功的模型有粘性，直到手动切换/重启。
- `default_persona` schema 默认留空 = 使用代码内置人设。
- 提示词分层：`_builtin_default` 为中性人设（不写「温柔可爱/语气词/撒娇卖萌」，说话分寸以 `[系统补充指令]` 为准）；`_SUPPLEMENT_PSEUDO` 要求按实情说、不编造出处、不暴露 AI；`build_system_prompt` 仅在补充指令不含 `|#|#|` 时追加 `[消息分段规则]`（其他语法样例保留不动）。
- 按群模式一致性：`_chat_mode_for` 对已关 AI 开关的群不再让 `group_chat_modes=pseudo` 生效；`关闭AI对话` 同步把该群 `group_chat_modes` 置 `normal`；启动日志按「生效 N 个 / 开关未开不生效 N 个」打印按群伪人，全局非伪人且有按群伪人生效时不再误导告警。
- 表情轮转状态写入 `data/stickers/sticker_rot.json`（原子写、失败只打日志；7 天不活跃会话不再持久化），与 `stickers.json` 分离避免与自动入库互相覆盖；索引路径用 `os.path.normpath` 统一跨平台分隔符。
- 可能触发外部 API；请确认密钥配置正确。

## 外部服务与数据流（P2-19）

- 对话请求发往「模型管理」里配置的调用地址（含上下文消息/图片，按当前模型的协议与思考参数）。模型库默认可为空；如配置了第三方中转域名，聊天内容会发送给该服务商。
- 语音默认地址 `tts_doujin_url` 指向 `https://apii.xianyuw.cn/api/v1/doujin-ai-voice`；可在面板把该字段清空即关闭外部同人 TTS（`tts_backend=auto` 优先 edge、失败回退本地 piper，不经过同人 API）。`tts_doujin_key` 默认为空，请勿把密钥写进公开配置。
- 旧 `glm`/`gemini` 槽位仅保留空壳用于首次迁移，默认中转地址已清空；模型库以「模型管理」中填写的 URL 为准；不需要中转时请把 URL 改为自己的接口或清空。
- 联网搜索（web_search）默认开启（开关在「普通模式」组，`web_search_enabled` 可关闭）；查询词只发给自建 SearXNG 服务（`web_search_base_url`，默认 `http://127.0.0.1:8888/search`），不使用 DeepSeek / Gemini 等模型厂商的服务端联网工具。
