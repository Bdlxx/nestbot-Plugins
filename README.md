# NestBot 插件仓库（文档）

基于 NapCat 的 QQ 机器人框架 [NestBot](https://github.com/Bdlxx/nestbot) 的独立插件仓库。

主仓库安装/更新脚本会从本仓库拉取插件到 `plugins/` 目录；**词库插件（wordlib.py）作为核心插件也保留在主仓库**，其余插件都在本仓库。

> 本文档是仓库首页。每个插件的详细说明在 [`docs/plugins/`](docs/plugins/) 目录里。

## 插件一览

| 插件 | 文件 | 说明 | 文档 |
|---|---|---|---|
| 词库插件 | `wordlib.py` | 关键词匹配回复、签到好感度、自定义昵称、排行榜、赞我、转码 | [文档](docs/plugins/wordlib.md) |
| B站推送 | `haruka.py` | 移植自 HarukaBot：B站 UP 主开播/动态推送、关注管理、@全体、权限 | [文档](docs/plugins/haruka.md) |
| 音乐解析 | `music_parser.py` | 点歌：网易云/QQ音乐/酷狗搜索 → 列表卡片 → QQ 音乐卡片/语音/下载音频文件 | [文档](docs/plugins/music_parser.md) |
| AI 对话 | `pseudo_persona.py` | 普通 + 伪人模式、多模型、识图、分群记忆、语音、表情包 | [文档](docs/plugins/pseudo_persona.md) |
| 视频解析 | `video_parser.py` | 16 平台视频/图文解析去水印（B站/抖音/快手/小红书/YouTube…） | [文档](docs/plugins/video_parser.md) |
| JM下载 | `jm_downloader.py` | `jm` 命令下载禁漫本子并转 PDF 分享（配 `jm_worker.py` 子进程） | [文档](docs/plugins/jm_downloader.md) |
| 结婚插件 | `marry.py` | 群内每日结婚/离婚系统 | [文档](docs/plugins/marry.md) |

非插件文件：`jm_worker.py`（JM 下载子进程）、`tts_worker.py`（TTS 子进程）、`parser_bridge.py`（视频解析和主框架的桥）、`video_parser_core/`（视频解析核心）。

## 快速开始

1. 把本仓库的 `*.py`、`video_parser_core/`、`docs/`、`README.md` 放进部署的 `plugins/`（或走主仓库 updater 自动同步——共享 `plugins/` 目录）。
2. 在实例的 `config.json` 里把插件名写进 `PLUGINS`（单进程多账号模式）：
   ```json
   "PLUGINS": ["wordlib", "haruka", "music_parser", "pseudo_persona", "video_parser", "jm_downloader", "marry"]
   ```
3. 重启 bot；在 Web 面板「插件配置」里改配置。

## 插件的使用方式

- 每个插件是一个独立的 `.py` 文件（同目录放它的 README 在 `docs/plugins/<name>.md`）。
- 插件的**全部可配置项**由它自己声明的 `__config_schema__` 描述 → Web 面板自动生成表单（**顶部按大类 Tab：基础设置 / 指令 / 文案模板 / 语音与表情 / 其它**，卡片按分组折叠）。
- 每个账号的「可用插件」用 `config.json` 的 `PLUGINS` 名单控制；另有一层「群级开关 / 全局开关」（`开启X`/`关闭X`、面板「群聊管理」开关矩阵）。
- 配置存 `data/<name_en>_config.json`；运行数据同目录 `data/…json`。
- 插件开关：通常「开启/关闭<插件名>」指令（仅主人；群内=本群开关、私聊=全局），或面板「群聊管理」的开关表格。
- 三态（官方+普通 / 仅官方 / 仅普通）适用插件：发送走 `utils.api.send_message`，群内判断用 `utils.group_state`。

## 插件开发规范（SDK）

每个插件是一个独立 `.py`，放进 `plugins/` 后被主程序加载（共享多账号模式下每个账号各一份模块状态）：

1. 导出 `handle(event: dict) -> bool`（返回 `True` 表示已处理该事件）
2. 声明元数据：
   ```python
   __plugin_name_cn__ = "插件中文名"
   __plugin_name_en__ = "plugin_name"
   __plugin_version__ = "1.0.0"
   __plugin_desc__ = "插件功能描述"
   __plugin_author__ = "作者"
   ```
3. 用 `__config_schema__` 声明可配置项（Web 面板自动生成表单）：字段有 `type`/`label`/`help`/`group`/`default`/`required`/`advanced`/`tab` 等；`group` 是 Tab 内的卡片，`tab` 决定顶部大类（默认按 `group` 归类）。
4. 配置存 `data/<name_en>_config.json`（`commands` / `settings` / `messages` 三段式），路径用 `utils.paths.data_dir()` 按账号取。
5. 开关：各插件自定义开关命令，或在 `utils.plugin_toggle` 的分群开关表里控制（新插件自动出现）。
6. 文档：每个插件在 `docs/plugins/<name_en>.md` 有一份 README（Web 面板「插件详情」会读它）。

## 安装 / 更新

单进程多账号（当前部署）下插件只有一份共享目录：主仓库的 `python3 脚本/updater.py` 会把本仓库的 `.py` 与 `docs/plugins/*.md` 同步到 `<root>/plugins/`，然后重启服务。

旧布局（逐实例）下：`install.sh` 会拉取到各实例的 `plugins/`。

手动（旧布局）：

```bash
git clone --depth 1 https://github.com/Bdlxx/nestbot-Plugins.git /tmp/napbot_plugin_repo
cp /tmp/napbot_plugin_repo/*.py /root/mybot_<QQ>/plugins/
```

## 目录结构

```
.
├── README.md                 # 本文件（文档首页）
├── docs/
│   └── plugins/              # 每个插件一份 README
│       ├── wordlib.md
│       ├── haruka.md
│       ├── music_parser.md
│       ├── pseudo_persona.md
│       ├── video_parser.md
│       ├── jm_downloader.md
│       └── marry.md
├── wordlib.py / haruka.py / ...  # 各插件
├── jm_worker.py / tts_worker.py / parser_bridge.py  # 工具子进程/桥
└── video_parser_core/        # 视频解析核心
```

## 相关

- 主仓库：[Bdlxx/nestbot](https://github.com/Bdlxx/nestbot)
- HarukaBot：[SK-415/HarukaBot](https://github.com/SK-415/HarukaBot)
- 解析核心：[Zhalslar/astrbot_plugin_parser](https://github.com/Zhalslar/astrbot_plugin_parser)
- jmcomic：[hect0x7/JMComic-Crawler-Python](https://github.com/hect0x7/JMComic-Crawler-Python)
