# 视频解析（video_parser）

`video_parser.py` — 群内分享的视频链接解析、去水印并发送。

## 支持平台

B站、抖音、微博、小红书、快手、知乎、微信视频号、acfun、YouTube、TikTok、Instagram、Twitter、Iwara、Pixiv、网易云、QQ空间

## 解析核心

- 基于 `video_parser_core/`（astrbot_plugin_parser 复刻版，来源：https://github.com/Zhalslar/astrbot_plugin_parser）
- 本文件为适配 NestBot 的魔改版：去掉了旧解析逻辑，只保留新核心。

## 配置分组

- **参数**：总开关、失败提示、音频以文件发送、解析防抖、总时长上限、分段下载路数
- **解析核心**：合并转发阈值、代理、下载超时/读超时、重试次数、大小上限、时长上限、B站画质/编码
- **凭证**：抖音 Cookie、B站 Cookie、B站刷新接口/密钥
- **表情回应**：命中链接时回表情/表情池等
- **缓存**：自动清理解析缓存、保留天数、大小上限、清理间隔
- **其它**：一些已标「未生效」的旧字段与指令标签映射

## 数据文件

- `data/video_parser_config.json` — 配置
- 解析缓存（在 NapCat 的 cache 目录，`NAPCAT_CACHE_HOST` 下）

## 依赖

需要 `requests`、`aiohttp` / `httpx` 等 `video_parser_core` 的依赖（见主仓 `requirements.txt`）。

## 注意

- 依星启用了官方 + 普通双通道；平台不支持时自动回退。
- 下载可能花较长时间，配有超时与缓存清理。
