# 音乐解析 / 点歌（music_parser）

`music_parser.py` — 点歌插件：**搜索 → markdown 列表卡片（按钮选歌）→ QQ 音乐 Ark 卡片 / 语音 / 下载音频文件**。

## 指令（默认词，可在配置里改）

- `点歌 <歌名> [歌手]` — 按默认平台搜索（`settings.default_platform`）
- `网易云点歌 <歌名>` / `QQ音乐点歌 <歌名>` / `酷狗音乐点歌 <歌名>`（别名 `酷狗点歌`）
- `点歌选 <token> <n>` — 列表卡片上的按钮回调（「就这首」）
- `点歌语音 <token> <n>` — 列表卡片「语音」/ 纯文本「语音N」：只发一段语音
- `点歌下载 <token> <n>` — 列表卡片「下载」（纯文本群发「下载N」）：把原音频文件直接发到群里
- `刷新列表 <token>` — 列表卡片底部的「刷新列表」按钮
- `<数字>` — 同一会话最近一次列表，直接回序号选歌
- `开启点歌` / `关闭点歌` — 仅主人；群内=本群 `plugin_toggle`，私聊=全局 `settings.enabled`
- `QQ音乐登录` / `QQ音乐扫码登录` — 仅主人私聊；发 QQ 登录二维码（官方通道也能发），扫码确认后自动把 cookie_qq 写回所有账号

## QQ 音乐扫码登录 / Cookie 过期提醒（2026-12-27）

- 主人私聊机器人发 **「QQ音乐登录」**（或 `QQ音乐扫码登录`）→ 官方通道发 QQ 登录二维码图片 →
  手机 QQ 扫码确认 → 自动换 QQ 音乐 musickey（`QQConnectLogin.LoginServer.QQLogin`）→
  把 `uin / qqmusic_uin / qm_keyst / qqmusic_key` 写成 `settings.cookie_qq` **写回所有账号的**
  `data/music_parser_config.json`，并发 SIGUSR1 让各账号的插件热加载。
- 二维码约 2 分钟有效；过期自动刷新最多 2 次；已扫码会提示去手机上确认；拒绝/超时/出错都有提示。
- 同一时刻只允许一个扫码会话。
- **Cookie 过期提醒**：QQ 音乐配了 cookie 却拿不到直链（`url` 为空）时，视作 cookie 可能过期 →
  **私聊主人**（`MASTER_QQ`）：「请私聊我发『QQ音乐登录』…」。所有账号共用 30 分钟节流
  （`data/music_parser_cookie_alert.json`）；扫码登录成功会清掉节流。
- 新增配置：`commands.qq_login`（默认 `QQ音乐登录|QQ音乐扫码登录`）。

## 接口

- 使用 `apii.xianyuw.cn` 的 `163/qq/kugou-music-search` 与 `qq-musicark`（签名 QQ 音乐 Ark 卡片）。
- 接口地址 / Token / 各平台 Cookie 可在「插件配置 → 音乐解析」里配置。

## 配置分组

- **指令**：点歌触发词、按钮前缀、开/关
- **点歌**：一键选歌、默认平台、列表条数、音质、有效期、最小间隔
- **发送**：插件总开关、QQ 音乐卡片、语音时长/起始秒（`voice_seconds` 默认 0=整首；>0 截前 N 秒，最大 3600；mp3 16k mono，码率自适应 48→32→24→16kbps）
- **接口**：API Token / 地址 / 超时、各平台 Cookie、直链缓存
- **回复模板**：各类提示文案

## 语音（2026-12-25 实测）

- 默认 `voice_seconds=0` → **发整首**（不再默认截 30s）；`>0` 才截前 N 秒；上限 3600。
- QQ 官方机器人语音上传**不是 60 秒上限**：测试群 90s record 走 official 成功；300s（mp3 48k）也成功。
- 真正的限制是官方 `file_data` 是 base64、≤5MB（二进制 ~3.75MB）。wav 180s 就 5.76MB 被拒；改 **mp3(16k mono)** 后 300s 仅 ~1.6MB。
- 整首太大 → 自动逐级降码率（48→32→24→16kbps）压缩直到 base64 ≤5MB；16k 仍塞不下才失败。
- 普通机器人（NapCat）也能发 4–5 分钟语音：实测 300s mp3 base64 record `send_group_msg` 成功（12.3s）。
- QQ 客户端「外显 1 秒」的时长显示问题仍在；想避免就用列表的「下载」直接发音频文件。

## 数据文件

- `data/music_parser_config.json` — 配置
- `data/music_parser_tmp/` — 临时文件
- `NAPCAT_CACHE_HOST/music_dl/` — 「下载」的音频文件（NapCat 共享 cache 目录下；Linux 容器里对应 `/app/cache/images/music_dl/`）

The 「下载」flow: 下载直链 → 写进共享 cache 目录 `music_dl/<歌名 - 歌手>.<ext>` → 发 `file` 段（容器路径）；Windows 原生 NapCat 发本机路径。上限 200MB。

## 三态 / 通道

- 普通机器人在群：每首歌下方三个入口「就这首 / 语音 / 下载」；纯文本群（无官方卡片）发「序号N / 语音N / 下载N」。
- 官方单通道（NapCat 不在群）时只留「就这首」→ 语音。
- 发送走框架的 transport 抽象，双通道（官方+普通）也适用。
