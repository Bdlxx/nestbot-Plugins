# video_parser_core 上游来源与补丁清单

本目录（`video_parser_core/`）来自 [Zhalslar/astrbot_plugin_parser](https://github.com/Zhalslar/astrbot_plugin_parser) 的解析核心，按本仓库 `handle(event) -> bool` 插件模型做了移植。

## 上游版本

移植时**未记录上游 commit SHA / tag**，因此不能从源码断定精确基线。后续升级前请从发布包/原始仓补录：

- 上游仓库：`https://github.com/Zhalslar/astrbot_plugin_parser`
- 基线 commit（待补录）：`（未知）`
- 移植日期：见仓库提交历史

> 不填一个臆测的版本号；查到原始提交后请更新本文件。

## 已知本地补丁（相对上游）

- 以 `utils.api.http_get()` / `send_message()` / `utils.api.http_post_napcat()` 替代插件内对 NapCat HTTP 的直连（P1-9 相关）。
- 封面发布与封面下载统一走 `utils.safe_http` 公网校验（P2-9）。
- B 站扫码登录默认开启 TLS 校验，自签代理可用配置 `BILI_TLS_VERIFY=false` 关闭（P2-8）。
- `video_parser.py` 的凭据 schema 默认值清空（P0-3）。

## 测试要求

- 运行环境固定 Python 3.12；主仓单测依赖本仓的 `.plugin-src/` 目录（若不存在需先准备）。
- 插件库自身应补充解析器离线样例测试（当前主仓已有 `tests/test_video_parser...` / `test_bili_*` 相关回归）。
