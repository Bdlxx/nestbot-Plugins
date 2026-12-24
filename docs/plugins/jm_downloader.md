# JM下载（jm_downloader）

`jm_downloader.py` — 基于 [jmcomic](https://github.com/hect0x7/JMComic-Crawler-Python) 的禁漫下载插件。
下载在独立子进程 `jm_worker.py` 中执行（库更新即时生效、异常不拖垮主程序）。

## 指令

- `jm <本子id>` — 下载并合并为 PDF 分享；支持多本 `jm 123 456`、单章 `jm 123 p456`
- `jm详情 <id>` — 只查看元信息，不下载
- `开启jm下载` / `关闭jm下载` — 仅主人；群内=本群开关，私聊=全局总开关

## 功能

- 自动合并 PDF（`发送 PDF` 开关）
- 下载后清理文件、消息自动撤回（可配时间）
- 自动更新 jmcomic 库
- 下载防抖、超时、并发数等可配

## 配置分组

- **指令**：下载/详情/开关触发词
- **参数**：插件总开关、发送 PDF、清理与撤回、防抖、更新检查间隔、任务超时、目录、并发
- **回复模板**：提示文案
- **其它**：指令标签映射

## 数据文件

- `data/jm_downloader_config.json` — 配置
- `data/jm_downloads/`、`data/jm_pdf/` — 下载文件与 PDF
- `data/jm_worker.py` — 子进程 worker（由 `jm_downloader` 调用）

## 依赖

依赖 **jmcomic**（装在实例的 `venv` 里）：插件会优先用 `<实例>/venv/bin/python` 跑子进程。
