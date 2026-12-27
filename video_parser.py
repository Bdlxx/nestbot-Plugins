"""
视频解析插件 - 检测群内分享的视频链接，解析并发送无水印版本
支持平台：B站、抖音、微博、小红书、快手、知乎、微信视频号、acfun、
YouTube、TikTok、Instagram、Twitter、Iwara、Pixiv、网易云、QQ空间

解析核心：astrbot_plugin_parser 复刻版（video_parser_core）
来源仓库：https://github.com/Zhalslar/astrbot_plugin_parser
本文件为适配 NestBot 的魔改版（去旧版解析逻辑，仅保留新核心），
video_parser_core/ 目录为该仓库核心代码的移植（含 astrbot 兼容层）。
"""

# ========== 插件元数据（SDK 规范）==========
__plugin_name_cn__ = "视频解析"
__plugin_name_en__ = "video_parser"
__plugin_version__ = "1.0.0"
__plugin_desc__ = "多平台视频/图文解析去水印（B站/抖音/微博/小红书/快手/YouTube等16平台）"
__plugin_author__ = "NestBot"

# ============================================================================
# 可配置项声明（面板据此**自动生成表单**，见 web/config_schema.py）
#   · 字段名 → 控件类型；path 是值在配置文件里的位置（settings.foo / commands.bar）
#   · label/help/group 是面板上直接显示的中文；advanced 折叠进「高级选项」
#   · 纯元数据，不改变插件任何行为；未声明的插件面板会按当前值自动推断
# ============================================================================

__config_schema__ = {
    # ---------------- 基础参数（顶层平铺）----------------
    "enabled": {
        "type": "bool", "label": "插件总开关", "group": "参数",
        "path": "enabled",
        "help": "全局总开关，关闭后所有群都不再解析（分群开关见「群组管理」）",
        "default": True,
    },
    "show_download_fail_tip": {
        "type": "bool", "label": "下载失败时提示", "group": "参数",
        "path": "show_download_fail_tip",
        "help": "解析成功但下载失败时，是否在群里提示一句",
        "default": True,
    },
    "audio_to_file": {
        "type": "bool", "label": "音频以文件发送", "group": "参数",
        "path": "audio_to_file",
        "help": "关闭时音频按语音发送，开启时按文件发送（避免语音被压缩）",
    },
    "debounce_seconds": {
        "type": "number", "label": "解析防抖间隔", "group": "参数",
        "path": "debounce_seconds", "min": 0, "max": 600, "step": 1, "unit": "秒",
        "help": "同一会话里相同链接/资源在该时间内不重复解析，0=关闭防抖",
        "default": 30,
    },

    # ---------------- 表情回应（解析命中后回一个表情）----------------
    "react_on_start": {
        "type": "bool", "label": "命中链接时回表情", "group": "表情回应",
        "path": "react_on_start",
        "help": "解析核心确认命中受支持链接后，给触发消息回一个表情（告知正在解析）",
        "default": True,
    },
    "react_emoji_ids": {
        "type": "list", "item_type": "number", "label": "表情池", "group": "表情回应",
        "path": "react_emoji_ids",
        "help": "每次随机抽一个的 QQ 表情 ID 列表（如 128064=👀、128269=🔍、129300=🤔）；留空回退旧单值键",
        "default": [128064, 128269, 129300, 128170, 128077, 128079, 128640, 10024],
    },
    "react_emoji_id": {
        "type": "number", "label": "表情 ID（旧版单值）", "group": "表情回应", "advanced": True,
        "path": "react_emoji_id", "min": 0, "max": 999999, "step": 1,
        "help": "旧版单值配置，仅在表情池为空时作为兜底；当前配置里存在此键但已不再优先使用",
        "default": 128064,
    },
    "react_remove_if_no_link": {
        "type": "bool", "label": "非链接时撤销表情（未生效）", "group": "表情回应", "advanced": True,
        "path": "react_remove_if_no_link",
        "help": "历史遗留键：现在只有真正命中解析才回表情，不会误标，此键不再被读取",
        "default": True,
    },

    # ---------------- 解析核心（16 平台）----------------
    "forward_threshold": {
        "type": "number", "label": "合并转发阈值", "group": "解析核心", "advanced": True,
        "path": "forward_threshold", "min": 1, "max": 50, "step": 1, "unit": "段",
        "help": "一条消息要发的内容段数达到该值就改用合并转发",
        "default": 4,
    },
    "proxy": {
        "type": "text", "label": "代理地址", "group": "解析核心", "advanced": True,
        "path": "proxy",
        "help": "给下载器/解析器用的代理，如 http://127.0.0.1:7890；留空不使用（YouTube 等需要）",
    },
    "browser_timeout": {
        "type": "number", "label": "下载超时", "group": "解析核心", "advanced": True,
        "path": "browser_timeout", "min": 5, "max": 600, "step": 5, "unit": "秒",
        "help": "单个资源下载的超时时间（若另配了 download_timeout，后者优先）",
        "default": 60,
    },
    "download_sock_read": {
        "type": "number", "label": "读超时(秒)", "group": "解析核心", "advanced": True,
        "path": "download_sock_read", "min": 5, "max": 120, "step": 5, "unit": "秒",
        "help": "连接建立后超过该秒数收不到字节就判卡死并重试（只影响起步/中途卡死，不限制总时长）",
        "default": 30,
    },
    "download_retry_times": {
        "type": "number", "label": "下载重试次数", "group": "解析核心", "advanced": True,
        "path": "download_retry_times", "min": 0, "max": 10, "step": 1, "unit": "次",
        "default": 3,
    },
    "download_max_size": {
        "type": "number", "label": "下载大小上限", "group": "解析核心", "advanced": True,
        "path": "download_max_size", "min": 1, "max": 4096, "step": 1, "unit": "MB",
        "help": "超过该大小的媒体不下载（防止群里被大文件拖死）",
        "default": 1024,
    },
    "download_max_duration": {
        "type": "number", "label": "视频时长上限", "group": "解析核心", "advanced": True,
        "path": "download_max_duration", "min": 10, "max": 604800, "step": 10, "unit": "秒",
        "help": "超过该时长的视频不下载（上限放到 7 天，因为依星实例当前值是 360000 秒=100 小时）",
        "default": 360000,
    },
    "bili_video_quality": {
        "type": "select", "label": "B站画质", "group": "解析核心", "advanced": True,
        "path": "bili_video_quality",
        "options": ["P_360P", "P_480P", "P_720P", "P_1080P"],
        "help": "越高越清晰、下载越慢；部分高画质需要大会员 Cookie",
        "default": "P_720P",
    },
    "bili_video_codec": {
        "type": "select", "label": "B站编码", "group": "解析核心", "advanced": True,
        "path": "bili_video_codec",
        "options": ["AVC", "HEVC", "AV1"],
        "help": "AVC 兼容性最好（QQ 播放稳妥）",
        "default": "AVC",
    },
    "douyin_cookie": {
        "type": "password", "label": "抖音 Cookie", "group": "凭证", "advanced": True,
        "path": "douyin_cookie",
        "help": "从浏览器复制的抖音 Cookie，用于去水印/高码率；失效后需重新复制",
        "default": "_tea_utm_cache_1243=undefined; MONITOR_WEB_ID=6e6c0af9-d141-40bc-a265-627e1c7f4c06; dy_swidth=443; dy_sheight=959; SEARCH_RESULT_LIST_TYPE=%22single%22; x-web-secsdk-uid=4b514d37-c353-4ff4-8c10-9ae54c182a37; csrf_session_id=6e4779d201e1b35732dc8bdb6b94f316; home_can_add_dy_2_desktop=%220%22; hevc_supported=true; SEARCH_UN_LOGIN_PV_CURR_DAY=%7B%22date%22%3A1780091369803%2C%22count%22%3A1%7D; ttwid=1%7CdEqq7xTIJcyxDGUg8qLO0yGiDPbum6jC-e29Jv39Zns%7C1780091373%7Cd8dfcab00c615f510f0e3b6e13e99f205911dc48e407d96d9eea860d3fdfc994; s_v_web_id=verify_mprgfybx_Ha30hhFa_wklu_4ihC_BsOt_VqeHSEolZ9zn; fpk1=U2FsdGVkX1/RroyiZcpYPMF4sukIYlCS+4oe0pk2FGhyYP5E5BILUcHarhJg4sPHeWOj5drd0/6A+MobN0hKGw==; fpk2=3357fadb0316939352bbdd4d5360a97f; passport_csrf_token=1ac19982a54cfc36872659e8ec5dd8a6; passport_csrf_token_default=1ac19982a54cfc36872659e8ec5dd8a6; bd_ticket_guard_client_web_domain=2; sdk_source_info=7e276470716a68645a606960273f276364697660272927676c715a6d6069756077273f276364697660272927666d776a68605a607d71606b766c6a6b5a7666776c7571273f275e58272927666a6b766a69605a696c6061273f27636469766027292762696a6764695a7364776c6467696076273f275e582729277672715a646971273f2763646976602729277f6b5a666475273f2763646976602729276d6a6e5a6b6a716c273f27717770602729276c6b6f5a7f6367273f27636469766027292771273f27323d32313236343c35353d3234272927676c715a75776a716a666a69273f2763646976602778; bit_env=jkOVjd9fBCUAdUZy1I1xRwlCoMVCH3Yq9cRJujs02G7KYWMejGRWPI_dQs2jwaBvR0jPW9iPOxJwJTO0BJc__Fm4Zo6EqMGrPWGOQRlIabHCfbnotKGTOkpZj_aCkpUj6ZxLbo1Th0MzJIv8rc4reYftslKAXeqGKtVDiokOEYC_KRyvcOnE4sZeUK_TTpGCPuvYKD-x0d7LSaWXMK-VrqDtLuQlcAa5XHnYGYeSY4om4Xj4idxsF5CcaI2bUzwYOhzvtTxZyZW6Z1IXbTXlJs6KxSuirXsIRCjB796pJQ-qZZp9WfwueJi_qiPz1wtoKqRw8ERow8qcVniN576vnJkuMqw97LgyN02yX3suiycNGxp85S0C_5f6myodL8Hlxi-6qJIOVQ-mx0o2NTO2uHYqIwA146gIdHTfXQUfCyJDgKgMWNE9Py8Bj_xLXB3PMEDirWRhoyvk8h-b_4BRWLE4kJOzKtCa2t8KTeJfFt8KEjptEnPeQHK22UccOz8QJLWaQttSi6sEGR40WVY57ntp1aX49569KeqeBcmxz50%3D; gulu_source_res=eyJwX2luIjoiYzgyNzM1ZTBmODNmNjk2MTg5M2Y2OWE4ZjRjY2NhZmE4MWNmYTEwM2Y5MWJmMGRkMzExNjYwN2YzMzNmNDkyNSJ9; passport_auth_mix_state=pasx5noppq8qujr5aslgfh20cdtrt4pv; passport_mfa_token=CjYrwtz%2FGaOMACKEMh0tJc5mwRL1AGBd3mwHeXHXSHsbwHjJPK6HLA5SRe7otMORfFiuAGrw2akaSgo8AAAAAAAAAAAAAFB6oW6yM8DoRIfHPMKMAJqQQuNm8CddWw%2Bh7OxGWeexrMQN18gdIZNqBdXVT%2BeT9UiJEPvlkg4Y9rHRbCACIgEDFY6CmA%3D%3D; d_ticket=8637dc0cb7902e30efc4775e76371c4a658ff; passport_assist_user=CkAVmx5PthBWCvWTVGnkJJ7pN9SPrV4c7O_x_0p6AzZcTy9BCL7KO3MA7F80F2cDY4Wk3kvuAUL2Mcqd-0aa3BcnGkoKPAAAAAAAAAAAAABQeu2diHIwm2Nt-Azd3YwDixvq68Hvc9-IHjsmmmHJ-oFg-T4S4Sm2oOWs4XI4nDgdiRC05JIOGImv1lQgASIBA7jtmJo%3D; n_mh=4yT_8HEUerjt7IzGrg130I6zKNNwhjrWmCCqoovx1mA; passport_auth_status=6192b332dec5c8f50817f0379fef34fb%2C; passport_auth_status_ss=6192b332dec5c8f50817f0379fef34fb%2C; sid_guard=969fa5b32d4a71a44c0bc9fed76e8cdb%7C1780091492%7C5183999%7CTue%2C+28-Jul-2026+21%3A51%3A31+GMT; uid_tt=127e193bc55cfd0877b3add7ebe8f9a2; uid_tt_ss=127e193bc55cfd0877b3add7ebe8f9a2; sid_tt=969fa5b32d4a71a44c0bc9fed76e8cdb; sessionid=969fa5b32d4a71a44c0bc9fed76e8cdb; sessionid_ss=969fa5b32d4a71a44c0bc9fed76e8cdb; session_tlb_tag=sttt%7C5%7Clp-lsy1KcaRMC8n-126M2_________-2eujw1bAcvRARvO-B1ZrprHQgMQoSicZRF5jC_obgSLc%3D; is_staff_user=false; has_biz_token=false; sid_ucp_v1=1.0.0-KDA4YmJjN2RkMDMyOWQ0N2QyM2ExNmU2NDM0YTZjOTkxZjAwYWJiNzgKIAiovrC6zPRfEOSU6NAGGO8xIAwwg-ux-gU4AkDxB0gEGgJscSIgOTY5ZmE1YjMyZDRhNzFhNDRjMGJjOWZlZDc2ZThjZGI; ssid_ucp_v1=1.0.0-KDA4YmJjN2RkMDMyOWQ0N2QyM2ExNmU2NDM0YTZjOTkxZjAwYWJiNzgKIAiovrC6zPRfEOSU6NAGGO8xIAwwg-ux-gU4AkDxB0gEGgJscSIgOTY5ZmE1YjMyZDRhNzFhNDRjMGJjOWZlZDc2ZThjZGI; _bd_ticket_crypt_cookie=a0d837e99d7362a2b7b67c0844904254; __security_mc_1_s_sdk_sign_data_key_web_protect=c283c862-4cfe-947f; __security_mc_1_s_sdk_cert_key=9747310c-46c1-969b; __security_mc_1_s_sdk_crypt_sdk=2c340bf7-48e1-8825; __security_server_data_status=1; login_time=1780091491924; __ac_nonce=06a1a0a6400bcef3f83f5; __ac_signature=_02B4Z6wo00f01zXE6QQAAIDDMnWprUjMgXs19O2AAKd165; SelfTabRedDotControl=%5B%7B%22id%22%3A%227409907739046742027%22%2C%22u%22%3A434%2C%22c%22%3A0%7D%2C%7B%22id%22%3A%227542967602167941139%22%2C%22u%22%3A46%2C%22c%22%3A0%7D%2C%7B%22id%22%3A%227569901463195879466%22%2C%22u%22%3A106%2C%22c%22%3A0%7D%2C%7B%22id%22%3A%227565506634026321963%22%2C%22u%22%3A45%2C%22c%22%3A0%7D%5D; IsDouyinActive=true; FOLLOW_NUMBER_YELLOW_POINT_INFO=%22MS4wLjABAAAAvyUxUHwpxRSLOhvw_icuPiuFkStQ9dZXhQO3bL0X4Pg%2F1780156800000%2F0%2F1780091497339%2F0%22; bd_ticket_guard_client_data=eyJiZC10aWNrZXQtZ3VhcmQtdmVyc2lvbiI6MiwiYmQtdGlja2V0LWd1YXJkLWl0ZXJhdGlvbi12ZXJzaW9uIjoxLCJiZC10aWNrZXQtZ3VhcmQtcmVlLXB1YmxpYy1rZXkiOiJCRGFEZnhKOWp4NXVkUWpucW1tZXV0OU1FS0lYMitHQ2dFUjdzZUxBTjFOYnJnZGtIaG51aEJpWW9FOHNkUVVCaDhIN0VnUjNqYUJGYlJnMWRmZmliajg9IiwiYmQtdGlja2V0LWd1YXJkLXdlYi12ZXJzaW9uIjoyfQ%3D%3D; biz_trace_id=8e41b051; bd_ticket_guard_client_data_v2=eyJyZWVfcHVibGljX2tleSI6IkJEYURmeEo5ang1dWRRam5xbW1ldXQ5TUVLSVgyK0dDZ0VSN3NlTEFOMU5icmdka0hobnVoQmlZb0U4c2RRVUJoOEg3RWdSM2phQkZiUmcxZGZmaWJqOD0iLCJ0c19zaWduIjoidHMuMi45YzI1YzY5YTM0NDA5MjY2NTU0MmI2YzJmNTk4NDNiZDM1ZDJlYjRhN2UzODdlMDFjMzIzMjQyZmU5ZDAxZGU4YzRmYmU4N2QyMzE5Y2YwNTMxODYyNGNlZGExNDkxMWNhNDA2ZGVkYmViZWRkYjJlMzBmY2U4ZDRmYTAyNTc1ZCIsInJlcV9jb250ZW50Ijoic2VjX3RzIiwicmVxX3NpZ24iOiJhUFY3RWdjVmpoNC9CeEw0MlgxQ3lYRUFCTU03aUZsK3Q2bEN0ZmpOTENjPSIsInNlY190cyI6IiNHU1BJZkQ0VlJ4OEUxZ1VoUDJDekR6N1JOM3ZCdjdpSUl3bXg1c2RRdDgxTVpCNW1kMkJ5U0lsdnVsVWQifQ%3D%3D; publish_badge_show_info=%220%2C0%2C0%2C1780091507936%22; odin_tt=627229c3cbd2c64c97f07d9711144f4d94dc55e2246606edcc7ff137c2a2947fc748af355704bb3f16c78bca89b8fb8c318849c0a74de4b1e1e676cb1b7255e9",
    },
    "bili_cookie": {
        "type": "password", "label": "B站 Cookie", "group": "凭证", "advanced": True,
        "path": "bili_cookie",
        "help": "含 SESSDATA 的 B站 Cookie，用于绕过 412 风控；也可发「B站登录」扫码（扫码结果存在共享 cookie 池）",
        "default": "buvid3=F4A54186-79A6-9DF8-8804-B0B7B5F2162E63952infoc; b_nut=1788701463; bsource=search_sm; _uuid=A7898268-106D1-F8B10-EC4A-73B710C69915D65272infoc; bili_ticket=eyJhbGciOiJIUzI1NiIsImtpZCI6InMwMyIsInR5cCI6IkpXVCJ9.eyJleHAiOjE3ODg5NjA2NjUsImlhdCI6MTc4ODcwMTQwNSwicGx0IjotMX0.-KKo76_ztIu28x67iE7MAbYtjtv2UQRTB2TJG8ZXTJI; bili_ticket_expires=1788960605; bmg_af_switch=1; bmg_src_def_domain=i2.hdslb.com; buvid_fp=5927570ba842a6cce21a645b14803179; buvid4=C3F4D1E7-EEFA-7362-3C62-8BA37A5E3C0465996-126090621-joqonVuSK2N4kYNOsFxgsSnl/8bDdHAa7EQDwnMVE8qJFEbCIBQZoWrfAwz/DW4+; SESSDATA=1e24b38b%2C1804253507%2Cf672b%2A91CjAUqqKS3z2e4AH5TS9uDdYYf6vG9JASN4RU1rUWFbUdRPdHLzuuoWmkEQJrJooBmuISVjdCYnp6SDFLQm9OUXhLUWItdmNtTW1hUFNBMGhyZXVYUkJTZmdBZ0xzODh4MldsanR6Umk5ZVhNRXdXWmVXX3pHVEs4Q1R6cHF1QTJkUzdBZVZielBnIIEC; bili_jct=9b35e918048d66e68adcdbd8227a3fa3; DedeUserID=275303303; DedeUserID__ckMd5=4bc1444d2336d7ad; sid=5mi29af6; b_lsid=727C5E8D_1A076EB08C6",
    },
    "bili_refresh_api_url": {
        "type": "text", "label": "B站刷新接口", "group": "凭证", "advanced": True,
        "path": "bili_refresh_api_url",
        "help": "外部「B站 Cookie 刷新」接口（内置刷新失败时回退用）；可填闲鱼或自建 Cloudflare Worker，留空用默认地址",
        "default": "https://apii.xianyuw.cn/api/v1/bili-cookie-refresh",
    },
    "bili_refresh_api_key": {
        "type": "password", "label": "B站刷新密钥", "group": "凭证", "advanced": True,
        "path": "bili_refresh_api_key",
        "help": "外部刷新接口的 API Key（闲鱼与「同人语音密钥」是同一个 token；自建 Worker 可自定义）；留空则不用外部接口",
        "default": "",
    },

    # ---------------- 历史遗留/核心兼容键（均未被使用或仅核心识别）----------------
    "auto_send_video": {
        "type": "bool", "label": "自动发送视频（未生效）", "group": "其它", "advanced": True,
        "path": "auto_send_video",
        "help": "插件会把它写回配置文件但当前解析核心不读取，保留兼容",
        "default": True,
    },
    "auto_send_images": {
        "type": "bool", "label": "自动发送图片（未生效）", "group": "其它", "advanced": True,
        "path": "auto_send_images",
        "help": "插件会把它写回配置文件但当前解析核心不读取，保留兼容",
        "default": True,
    },
    "merge_images": {
        "type": "bool", "label": "合并图片（未生效）", "group": "其它", "advanced": True,
        "path": "merge_images",
        "help": "配置文件里存在但当前解析核心不读取（是否合并转发由 forward_threshold 决定）",
        "default": True,
    },
    "max_images": {
        "type": "number", "label": "最大图片数（未生效）", "group": "其它", "advanced": True,
        "path": "max_images", "min": 1, "max": 200, "step": 1, "unit": "张",
        "help": "配置文件里存在但当前解析核心不读取，保留兼容",
        "default": 100,
    },
    "show_source": {
        "type": "bool", "label": "显示来源（未生效）", "group": "其它", "advanced": True,
        "path": "show_source",
        "help": "配置文件里存在但当前解析核心不读取，保留兼容",
        "default": True,
    },
    "at_reply": {
        "type": "bool", "label": "@触发者（未生效）", "group": "其它", "advanced": True,
        "path": "@_reply",
        "help": "配置里的键名是 @_reply（字段名不能带 @，故用 path 指回）；当前解析核心不读取",
        "default": True,
    },
    "parse_timeout": {
        "type": "number", "label": "解析总时长上限", "group": "参数", "advanced": True,
        "path": "parse_timeout", "min": 30, "max": 3600, "step": 30, "unit": "秒",
        "help": "解析+下载+合并+发送 的总时长。网络慢或视频大时必须放宽，否则会报「解析失败」；"
                "超时不会取消后台下载，因此还可能出现「先提示失败、稍后又发出视频」",
    },
    "download_parallel": {
        "type": "number", "label": "分段下载路数", "group": "参数", "advanced": True,
        "path": "download_parallel",
        "default": 8, "min": 1, "max": 16, "step": 1, "unit": "路",
        "help": "大文件改用多连接 Range 分段下载（1=单连接）。单连接被 CDN 限速时 8 路能快一个数量级；"
                "服务端不支持 Range 会自动回退单连接，断了只补那一段",
    },
    "cache_cleanup_enabled": {
        "type": "bool", "label": "自动清理解析缓存", "group": "缓存",
        "path": "cache_cleanup_enabled",
        "default": True,
        "help": "解析下载的中间文件只增不减（线上曾到 11GB），开启后按下面的天数/大小周期清理",
    },
    "cache_max_age_days": {
        "type": "number", "label": "缓存保留天数", "group": "缓存",
        "path": "cache_max_age_days",
        "default": 7, "min": 0, "max": 365, "step": 1, "unit": "天",
        "help": "超过这个天数的缓存会被删除；0 = 不按时间清理。最近 1 小时动过的文件永不删",
    },
    "cache_max_size_mb": {
        "type": "number", "label": "缓存大小上限", "group": "缓存",
        "path": "cache_max_size_mb",
        "default": 2048, "min": 0, "max": 102400, "step": 128, "unit": "MB",
        "help": "缓存总量超过上限时，从最旧的文件开始删到上限的 90%；0 = 不按大小清理",
    },
    "cache_cleanup_interval_hours": {
        "type": "number", "label": "清理间隔", "group": "缓存", "advanced": True,
        "path": "cache_cleanup_interval_hours",
        "default": 6, "min": 1, "max": 168, "step": 1, "unit": "小时",
        "help": "多久检查清理一次（启动后先等 90 秒再清第一次）",
    },
    "download_timeout": {
        "type": "number", "label": "下载超时（核心别名）", "group": "其它", "advanced": True,
        "path": "download_timeout", "min": 5, "max": 3600, "step": 5, "unit": "秒",
        "help": "解析核心 config.py 也会读这个键；与 browser_timeout 同时存在时以本键为准",
    },
    "download_connect": {
        "type": "number", "label": "下载连接超时", "group": "其它", "advanced": True,
        "path": "download_connect", "min": 3, "max": 120, "step": 1, "unit": "秒",
        "help": "下载器建立连接（connect）的超时时间（核心 config.py 的 download_connect）",
        "default": 15,
    },
    "source_max_size": {
        "type": "number", "label": "大小上限（核心别名）", "group": "其它", "advanced": True,
        "path": "source_max_size", "min": 1, "max": 4096, "step": 1, "unit": "MB",
        "help": "解析核心 config.py 也会读这个键；与 download_max_size 同时存在时以本键为准",
    },
    "common_timeout": {
        "type": "number", "label": "接口超时（核心别名）", "group": "其它", "advanced": True,
        "path": "common_timeout", "min": 5, "max": 600, "step": 5, "unit": "秒",
        "help": "解析核心请求各平台接口用的超时（知乎/小黑盒/ pixiv 等）",
    },
    "single_heavy_render_card": {
        "type": "bool", "label": "单媒体渲染卡片（核心）", "group": "其它", "advanced": True,
        "path": "single_heavy_render_card",
        "help": "解析核心的开关，默认关闭（暂未启用该功能）",
    },
    "require_at_in_group": {
        "type": "bool", "label": "群里必须@才解析（核心）", "group": "其它", "advanced": True,
        "path": "require_at_in_group",
        "help": "解析核心的开关；注意：插件侧的群聊过滤在核心之前，当前实际由分群开关控制",
    },
    "command_labels": {
        "type": "json", "label": "指令标签映射", "group": "其它",
        "path": "command_labels", "advanced": True, "readonly": True, "rows": 4,
        "help": "插件启动时自动写入的「触发词 → 指令中文名」映射（开启/关闭视频解析、B站登录）；只读",
        "default": {"开启视频解析": "开启视频解析", "关闭视频解析": "关闭视频解析", "B站登录": "B站登录", "b站登录": "B站登录"},
    },
}

# ===========================================

import json
import os
import random
import re
import sys
import threading
import time as _time

sys.path.append(os.path.dirname(os.path.dirname(__file__)))
from utils.api import send_message
from utils.config import get_bot_name, get_bot_qq, get_config
from utils.plugin_toggle import is_enabled as _pt_enabled, set_enabled as _pt_set
from utils.command_registry import CommandRegistry

try:                      # 单进程多账号：同包相对导入 → 每账号独立的 parser_bridge
    from . import parser_bridge as _pb
except Exception:         # 旧顶层导入（旧主程序/测试）
    try:
        from plugins import parser_bridge as _pb
    except Exception:
        _pb = None


# 单进程多账号：video_parser_core 也按账号包相对导入 → 每账号独立的 _plugin_instance /
# cache_dir / sender（顶层 import 是进程级单例，会被第一个账号初始化后锁死，别的账号
# 解析出来的文件落到第一个账号的 cache 里 → 发送时「识别URL失败」）。
try:
    from .video_parser_core import main as _vpc_main
    from .video_parser_core.config import PluginConfig as _PCfg
    from .video_parser_core.parsers.bilibili.login import BilibiliLogin
    from .video_parser_core.clean import CacheCleaner
    from .video_parser_core import pending as _vpc_pending
except ImportError:       # 旧顶层导入（旧主程序/测试）
    from video_parser_core import main as _vpc_main
    from video_parser_core.config import PluginConfig as _PCfg
    from video_parser_core.parsers.bilibili.login import BilibiliLogin
    from video_parser_core.clean import CacheCleaner
    from video_parser_core import pending as _vpc_pending

# ========== 配置 ==========
try:
    from utils.paths import data_dir as _acct_data_dir
    DATA_DIR = _acct_data_dir()
except Exception:
    DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
os.makedirs(DATA_DIR, exist_ok=True)

CONFIG_FILE = os.path.join(DATA_DIR, "video_parser_config.json")

DEFAULT_CONFIG = {
    "enabled": True,
    "auto_send_video": True,
    "auto_send_images": True,
    "max_images": 50,
    "@_reply": True,
    "show_source": True,
    # 新解析核心（astrbot_plugin_parser 复刻版）参数
    "browser_timeout": 60,            # 下载超时（秒）
    "download_sock_read": 30,         # 读超时（秒）：起步/中途卡死快速重试
    "parse_timeout": 900,             # 解析+下载+合并+发送 的总时长上限（秒）
    "download_timeout": 900,          # 单次下载超时（秒）；核心别名，本键优先
    "download_parallel": 8,           # 分段下载并发段数（1=单连接）
    # 解析缓存保留策略（中间文件只增不减，线上曾到 2338 个 / 11GB）
    "cache_cleanup_enabled": True,    # 自动清理
    "cache_max_age_days": 7,          # 保留天数（0=不限）
    "cache_max_size_mb": 2048,        # 总大小上限 MB（0=不限）
    "cache_cleanup_interval_hours": 6,
    "download_retry_times": 3,        # 下载重试次数
    "download_max_size": 300,         # 下载大小上限（MB）
    "download_max_duration": 3600,    # 视频时长上限（秒）
    "forward_threshold": 4,           # 消息段达到该数量强制合并转发
    "debounce_seconds": 30,           # 解析防抖间隔（秒）
    "show_download_fail_tip": True,   # 下载失败时提示
    "audio_to_file": False,           # 音频以文件形式发送（默认语音）
    "proxy": "",                      # 代理地址（如 http://127.0.0.1:7890）
    "bili_video_quality": "P_720P",   # B站画质：P_360P/P_480P/P_720P/P_1080P
    "bili_video_codec": "AVC",        # B站编码：AVC/HEVC/AV1
    "bili_cookie": "",                # B站Cookie(含SESSDATA，绕过412风控)
    # B站 Cookie 自动刷新：内置 bilibili-api 优先，失败回退外部接口（闲鱼/自建 Worker）
    "bili_refresh_api_url": "https://apii.xianyuw.cn/api/v1/bili-cookie-refresh",
    "bili_refresh_api_key": "",       # 留空=不用外部接口
    # 开始解析的表情回应（QQ 长按消息 → 回应表情）：告诉用户"已经在解析了"
    "react_on_start": True,           # 触发解析时先给触发消息回一个表情
    "react_emoji_ids": [              # 表情池：每次从里面**随机抽一个**（QQ表情ID）
        128064,   # 👀 眼睛
        128269,   # 🔍 放大镜
        129300,   # 🤔 思考
        128170,   # 💪 加油
        128077,   # 👍 赞
        128079,   # 👏 鼓掌
        128640,   # 🚀 火箭
        10024,    # ✨ 闪光
    ],
    "react_remove_if_no_link": True,  # 兼容保留：现在只有真触发解析才回表情，不会误标
}

_CONFIG = {}


def vlog(level, msg):
    """视频解析 分级日志"""
    try:
        from utils.log import plugin_log
        plugin_log("视频解析", level, msg)
    except Exception:
        print(f"[视频解析] {msg}")


def _load_config():
    global _CONFIG
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                _CONFIG = json.load(f)
        except Exception:
            pass  # 解析失败保留旧配置
    else:
        _CONFIG = {}
    for k, v in DEFAULT_CONFIG.items():
        _CONFIG.setdefault(k, v)
    _save_config()


def _save_config():
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(_CONFIG, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def cfg(key, default=None):
    """读取配置（内存值，SIGUSR1 重载）"""
    return _CONFIG.get(key, default)


def reload_config():
    """Web 端保存配置后由主程序（SIGUSR1）通知调用"""
    _load_config()
    try:      # 面板改完"解析总时长上限"立刻生效
        _t = _pb.configure_timeout
        _t(cfg("parse_timeout", 900))
    except Exception:
        pass
    try:      # 分段路数也立刻生效（缓存清理的开关/阈值由清理线程每轮重读）
        _p = _pb.configure_parallel
        _p(cfg("download_parallel", 8))
    except Exception:
        pass


_load_config()


# ============ 指令注册表（集中定义，一眼可读）============
registry = CommandRegistry("视频解析")


def _cmd_enable(event, raw, kw):
    if event.get("message_type") == "group":
        _pt_set(event.get("group_id"), "video_parser", True)
        send_message(event, "视频解析已在本群开启")
    else:
        _CONFIG["enabled"] = True
        _save_config()
        send_message(event, "视频解析已开启")
    return True


def _cmd_disable(event, raw, kw):
    if event.get("message_type") == "group":
        _pt_set(event.get("group_id"), "video_parser", False)
        send_message(event, "视频解析已在本群关闭")
    else:
        _CONFIG["enabled"] = False
        _save_config()
        send_message(event, "视频解析已关闭")
    return True


def _cmd_bili_login(event, raw, kw):
    """B站扫码登录：生成二维码，手机B站APP扫码后自动保存凭证（绕过412风控）"""
    # 会覆盖机器人账号的 B站登录凭证 → 主人专属（管理员也不行）
    if not is_master(event.get("user_id")):
        send_message(event, "只有主人才能进行 B站扫码登录（会替换机器人账号的登录凭证）")
        return True

    import asyncio
    import threading

    try:
        get_cache_dir = _pb.get_cache_dir
        host_to_container = _pb.host_to_container

        _pcfg = _PCfg()
        _pcfg.load_from_video_config(CONFIG_FILE)
        login = BilibiliLogin(_pcfg)

        loop = asyncio.new_event_loop()
        try:
            qr_bytes = loop.run_until_complete(login.login_with_qrcode())
        finally:
            loop.close()

        qr_path = os.path.join(get_cache_dir(), "bili_login_qr.png")
        with open(qr_path, "wb") as f:
            f.write(qr_bytes)
        send_message(
            event,
            [
                {"type": "image", "data": {"file": host_to_container(qr_path)}},
                {"type": "text", "data": {"text": "请用哔哩哔哩APP扫码登录（约2分钟内有效）"}},
            ],
        )

        def _poll_qr():
            try:
                async def _run():
                    async for state in login.check_qr_state():
                        send_message(event, state)
                _loop = asyncio.new_event_loop()
                try:
                    _loop.run_until_complete(_run())
                finally:
                    _loop.close()
            except Exception as e:
                vlog("error", f"B站扫码状态轮询异常: {e}")

        threading.Thread(target=_poll_qr, daemon=True).start()
        return True
    except Exception as e:
        vlog("error", f"B站扫码登录失败: {e}")
        send_message(event, f"B站登录失败: {e}")
        return True


# 注册指令：名称 / 触发词 / 描述 / 处理函数 / 权限 / 匹配方式
# ========== 解析缓存保留策略（按天数 + 按大小）==========
# 中间文件只增不减：线上实测曾到 2338 个文件 / 11GB（详见 video_parser_core/clean.py）
_cleaner = None


def _make_cleaner():
    """惰性创建清理器（要缓存目录 + 配置读取器）"""
    global _cleaner
    if _cleaner is None:
        try:
            get_cache_dir = _pb.get_cache_dir

            _cleaner = CacheCleaner(get_cache_dir(), get_config=lambda: _CONFIG)
        except Exception as e:
            vlog("warn", f"缓存清理器初始化失败: {e}")
    return _cleaner


def _run_cache_cleanup(dry_run=False):
    """跑一次清理（供后台线程与手动指令复用），返回统计"""
    c = _make_cleaner()
    if c is None:
        raise RuntimeError("缓存清理器不可用")
    st = c.clean_once(dry_run=dry_run)
    vlog("info", f"缓存清理{'（试算）' if dry_run else ''}：删除 {st['deleted']} 个文件 / "
                 f"释放 {st['freed_mb']} MB；剩余 {st['remaining_count']} 个 / "
                 f"{st['remaining_mb']} MB")
    return st


def _cmd_clean_cache(event, raw, kw):
    """主人指令：手动跑一次缓存清理"""
    try:
        st = _run_cache_cleanup()
        send_message(event, f"视频缓存已清理：删除 {st['deleted']} 个文件，释放 "
                            f"{st['freed_mb']} MB；剩余 {st['remaining_count']} 个 / "
                            f"{st['remaining_mb']} MB")
    except Exception as e:
        vlog("error", f"缓存清理失败: {e}")
        send_message(event, f"缓存清理失败: {e}")
    return True


registry.register("开启视频解析", ["开启视频解析"], "开启视频解析（群内=本群，私聊=全局）", _cmd_enable, master_only=True, kind="suffix")
registry.register("关闭视频解析", ["关闭视频解析"], "关闭视频解析（群内=本群，私聊=全局）", _cmd_disable, master_only=True, kind="suffix")
registry.register("B站登录", ["B站登录", "b站登录"], "B站扫码登录（生成二维码，手机B站APP扫码，绕过412风控）", _cmd_bili_login, master_only=True, kind="suffix")
registry.register("清理视频缓存", ["清理视频缓存"], "清理解析缓存（按保留天数与大小上限）", _cmd_clean_cache, master_only=True, kind="suffix")

# 同步指令中文名到配置（Web 面板展示可读指令名）
_CONFIG.setdefault("command_labels", {}).update(registry.labels())
_save_config()

# 启动解析缓存清理线程（守护线程；开关与阈值每次循环重读）
try:
    _c = _make_cleaner()
    if _c is not None:
        _c.start()
except Exception as _e:
    vlog("warn", f"缓存清理线程启动失败: {_e}")


# ========== 表情回应（告知"已开始解析"）==========
# 走 NapCat 的 set_msg_emoji_like：QQ 长按消息 → 回应表情。
# 注意用 POST + token 放 query（GET 传 set=false 会被序列化成字符串，可能被当成真）。
_REACT_OK = (0, 65002)   # 0=成功  65002=已经设置过该表情

_LINK_RE = re.compile(r"https?://\S+", re.I)


def on_parse_start(event):
    """解析核心确认命中受支持链接（即将开始下载）时回调 —— 给触发消息回一个表情。

    由核心在匹配成功后立即调用（早于下载/去水印），所以**只有真正触发解析才会有表情**，
    图片/表情包/语音等无关消息不会误触发。
    """
    if not cfg("react_on_start", True):
        return
    mid = (event or {}).get("message_id")
    # 官方接入的消息 id 是 "ROBOT1.0_..." 这种字符串，NapCat 的 set_msg_emoji_like 只认数字 id；
    # 不过滤的话每次命中都会在日志里抛 int() 异常（2026-12-01 日志里成片出现）。
    if mid and str(mid).isdigit():
        react_to_message(mid)          # 从表情池随机抽一个


def _emoji_pool() -> list:
    """表情池：react_emoji_ids（列表）优先；兼容单值 react_emoji_id"""
    ids = cfg("react_emoji_ids")
    pool = []
    if isinstance(ids, (list, tuple)):
        for x in ids:
            try:
                pool.append(int(x))
            except (TypeError, ValueError):
                pass
    if not pool:                      # 兼容旧的单值配置
        single = cfg("react_emoji_id")
        try:
            if single not in (None, ""):
                pool = [int(single)]
        except (TypeError, ValueError):
            pool = []
    return pool or [128064]


def react_to_message(message_id, emoji_id=None, turn_on=True):
    """给触发消息加/撤表情回应。

    emoji_id=None 时从表情池**随机抽一个**；失败静默（不影响解析主流程）。
    返回实际使用的表情ID（成功）或 None（失败）——撤销时要用同一个ID。
    """
    try:
        import requests
        if emoji_id is None:
            emoji_id = random.choice(_emoji_pool())
        emoji_id = int(emoji_id)
        base = str(get_config("NAPCAT_HTTP", "http://127.0.0.1:3000")).rstrip("/")
        token = get_config("ACCESS_TOKEN", "")
        body = {"message_id": int(message_id), "emoji_id": emoji_id}
        if not turn_on:
            body["set"] = False
        r = requests.post(f"{base}/set_msg_emoji_like",
                          params={"access_token": token} if token else {},
                          json=body, timeout=5)
        d = r.json() if r.status_code == 200 else {}
        ok = d.get("status") == "ok" and (d.get("data") or {}).get("result", -1) in _REACT_OK
        vlog("debug", f"表情回应({'加' if turn_on else '撤'}) mid={message_id} "
                      f"emoji={emoji_id} -> {ok}")
        return emoji_id if ok else None
    except Exception as e:
        vlog("debug", f"表情回应异常: {e}")
        return False


# ========== 新解析核心接入（astrbot_plugin_parser 复刻版，16 平台）==========
try:
    _pb_configure = _pb.configure
    _pb_timeout = _pb.configure_timeout
    _pb_parallel = _pb.configure_parallel
    host_to_container = _pb.host_to_container
    get_cache_dir = _pb.get_cache_dir
    _vpm = _vpc_main

    def _pb_send(event, segs):
        """核心解析结果 → CQ 段 → WS 发送（event 由核心传入）"""
        segs_to_cq = _pb.segs_to_cq
        import utils.api as _api
        try:
            _api.send_message(event, segs_to_cq(segs))
            return True
        except Exception as e:
            vlog("error", f"新核心发送失败: {e}")
            return False

    _pb_configure(_pb_send, host_to_container, on_parse_start)
    _pb_timeout(cfg("parse_timeout", 900))       # 解析总时长上限（慢速 CDN 上很关键）
    _pb_parallel(cfg("download_parallel", 8))    # 大文件分段下载路数
    vlog("info", f"超时设置：解析总时长 {cfg('parse_timeout', 900)}s / 单次下载 "
                 f"{cfg('download_timeout', 900)}s / 分段下载 {cfg('download_parallel', 8)} 路")

    # 预初始化解析核心（后台线程，避免首次消息卡顿）
    def _preinit_core():
        try:
            _vcfg = os.path.join(DATA_DIR, "video_parser_config.json")
            _vpm.get_plugin(send_fn=_pb_send, container_path_fn=host_to_container,
                            cache_dir=get_cache_dir(), video_config_path=_vcfg)
            vlog("info", "新解析核心已预初始化")
        except Exception as e:
            vlog("error", f"解析核心预初始化失败: {e}")
    threading.Thread(target=_preinit_core, daemon=True).start()

    # B站凭证到期每日提醒（共享 cookie 池：凭证失效 → 提醒主人重新扫码）
    def _send_master_private(text):
        try:
            masters = get_config("MASTER_QQ", [])
            if not isinstance(masters, list):
                masters = [masters]
            for m in masters[:3]:
                ev = {"post_type": "message", "message_type": "private", "user_id": int(m)}
                send_message(ev, text)
        except Exception:
            pass

    def _bili_expiry_check():
        import asyncio
        import time as _time
        while True:
            try:
                _pcfg = _PCfg()
                _pcfg.load_from_video_config(os.path.join(DATA_DIR, "video_parser_config.json"))
                login = BilibiliLogin(_pcfg)
                if login.credential_file.exists():
                    _loop = asyncio.new_event_loop()
                    try:
                        cred = _loop.run_until_complete(login.credential)
                        expired = cred is None or not cred.has_sessdata()
                    finally:
                        _loop.close()
                else:
                    expired = True
                if expired:
                    _send_master_private("⚠️ B站登录已失效（共享Cookie池），请发「B站登录」重新扫码，否则B站视频解析会失败")
            except Exception as e:
                vlog("debug", f"B站凭证检查异常: {e}")
            _time.sleep(86400)

    threading.Thread(target=_bili_expiry_check, daemon=True).start()
except Exception as e:
    vlog("error", f"新解析核心接入失败: {e}")


def is_master(user_id):
    ml = get_config("MASTER_QQ", [])
    if not isinstance(ml, list):
        ml = [ml]
    return str(user_id) in [str(m) for m in ml]


def _admin_qqs():
    """全插件通用的管理员（面板「设置」→ 管理员 QQ → config.json 的 ADMIN_QQ）"""
    try:
        raw = get_config("ADMIN_QQ", []) or []
    except Exception:
        raw = []
    if not isinstance(raw, (list, tuple, set)):
        raw = [raw]
    return {str(x).strip() for x in raw if str(x).strip()}


def is_admin(user_id):
    return str(user_id) in _admin_qqs()


def is_privileged(user_id):
    """主人或管理员（B站扫码登录仍为主人专属）"""
    return is_master(user_id) or is_admin(user_id)


_DIRECT_LOCK = threading.Lock()
_DIRECT_BUSY: set[str] = set()


def _deliver_pending(event, item):
    """把 pending 里已就绪的视频发出去（「在线观看」的后半段；B4 直发也复用）。

    群里只有官方机器人时（NapCat 不在群里），按官方富媒体限制降级：
      ≤30MB  → 官方发视频
      ≤200MB → 官方当「文件」发（超软限官方会把视频降级成文件，我们主动这么发）
      >200MB → 只发一个链接（硬限，官方发不了；NapCat 不在群也没法发）
    NapCat 在群里时照旧优先 NapCat（本地直发，无大小限制）。
    """
    paths = [str(p) for p in (item.get("paths") or []) if p]
    gid = str(event.get("group_id") or item.get("group") or "")
    total = 0
    for hp in paths:
        try:
            total += os.path.getsize(hp)
        except Exception:
            pass
    official_only = not _napcat_in_group(gid)
    link = str(item.get("url") or "")
    SOFT, HARD = 30 << 20, 200 << 20

    def _send_video(segs):
        try:
            return bool(send_message(event, segs))
        except Exception as e:
            vlog("error", f"发送待看视频失败: {e}")
            return False

    sent = False
    if paths and total <= SOFT:
        sent = _send_video([{"type": "video", "data": {"file": _container_path(paths[0])}}])
    elif not official_only and paths:
        sent = _send_video([{"type": "video", "data": {"file": _container_path(p)}} for p in paths])
        if not sent and total <= HARD:
            sent = _send_file(gid, paths)
    elif paths and total <= HARD:
        vlog("info", f"官方单通道：视频 {total/1048576:.1f}MB 超过 30MB，按文件发送")
        sent = _send_file(gid, paths)
    if not sent and link:
        send_message(event, f"视频过大（{total/1048576:.1f}MB），只发链接：{link}")
        sent = True
    if not sent:
        send_message(event, "视频发送失败，请重新发送链接")
    return sent


def _cmd_watch(event, raw, kw=None):
    """卡片「在线观看」按钮 → 发送缓存里的视频（点一次发一次，不点不发）。

    B4：token 是「待解析 URL」条目（kind=url，来自 B站推送卡片的「解析视频」按钮）时：
      - 还没有 paths → 触发一次直发解析（回复「正在解析视频」，后台线程跑）；
      - 已有 paths → 和普通「待发视频」一样直接发（复用 _deliver_pending）。
    """
    m = re.search(r"看视频\s+([A-Za-z0-9_-]{4,})", str(raw or ""))
    token = m.group(1) if m else ""
    try:
        _get_pending = _vpc_pending.get
        _ttl = _vpc_pending.TTL
        _pending_meta = _vpc_pending.meta
        item = _get_pending(token, group_id=str(event.get("group_id") or ""))
    except Exception as e:
        vlog("error", f"取待发送视频失败: {e}")
        item = None
        _ttl = 600
        _pending_meta = None
    if not item:
        # 排错用：token 是"从没登记过"还是"登记过但已过期"，日志里要能区分
        info = {}
        try:
            info = _pending_meta(token) if _pending_meta else {}
        except Exception:
            info = {}
        vlog("info", f"看视频 token={token} 取不到：{info}")
        send_message(event, f"视频已过期（{max(1, int(_ttl) // 60)} 分钟内有效），请重新发送链接")
        return True
    # 卡片发出时视频可能还在后台下载（卡片不再等下载）：还没就绪就提示再点一次
    if not (item.get("paths") or []):
        if str(item.get("kind") or "") == "url":
            return _start_direct_parse(event, token, item)
        send_message(event, "视频还在下载中，稍等几秒后再点一次「在线观看」")
        return True
    # 发送视频/在群判断（_napcat_in_group 会联网）不在收线程做 → 后台线程
    def _watch_worker():
        try:
            _deliver_pending(event, item)
        except Exception as e:
            vlog("error", f"在线观看发送异常: {type(e).__name__}: {e}")
    threading.Thread(target=_watch_worker, daemon=True, name="video-watch").start()
    return True


def _start_direct_parse(event, token, item):
    """B4：点了推送卡片的「解析视频」→ 回一句「正在解析视频」，后台线程直发。

    同一个 token 同时只跑一个解析（重复点击 → 「正在解析中，请稍候…」）。
    """
    url = str(item.get("url") or "")
    if not url:
        send_message(event, "这条「解析视频」按钮缺少视频链接，请重新发送链接")
        return True
    with _DIRECT_LOCK:
        busy = token in _DIRECT_BUSY
        if not busy:
            _DIRECT_BUSY.add(token)
    if busy:
        send_message(event, "正在解析中，请稍候…")
        return True

    send_message(event, "正在解析，请稍候…")
    vlog("info", f"[直发] token={token} 开始解析 {url}")

    def _worker():
        try:
            _direct_parse_worker(event, token, url)
        except Exception as e:
            vlog("error", f"[直发] token={token} 异常: {type(e).__name__}: {e}")
            try:
                send_message(event, "⚠️ 视频解析失败，请稍后再试")
            except Exception:
                pass
        finally:
            with _DIRECT_LOCK:
                _DIRECT_BUSY.discard(token)

    threading.Thread(target=_worker, daemon=True, name="video-direct").start()
    return True


def _direct_parse_worker(event, token, url):
    """B4 直发线程：parse_direct → 回填 paths → 复用 _deliver_pending 发送。

    图文动态（没有视频 → parse_direct 报 no_video）→ 走普通解析流程直接发图（图文本来就没有卡片）。
    其它失败 → 退回普通解析流程（走 handle_parse 发解析卡片 → 用户点「在线观看」）。
    """
    handle_direct_parse = _pb.handle_direct_parse

    res = handle_direct_parse(event, url) or {}
    paths = [str(p) for p in (res.get("paths") or []) if p]
    if paths:
        _set_paths = _vpc_pending.set_paths
        _get_pending = _vpc_pending.get
        _set_paths(token, paths)
        item = _get_pending(token, group_id=str(event.get("group_id") or ""))
        if item:
            vlog("info", f"[直发] token={token} 解析完成：{len(paths)} 个文件，开始发送")
            _deliver_pending(event, item)
            return
    if res.get("ok") and res.get("sent"):
        # 图文动态（没有视频）：parse_direct 内部已走普通发送流程发图，这里不用再解析
        vlog("info", f"[直发] token={token} 非视频内容（图文动态）已走普通发送")
        return
    if res.get("ok") and res.get("skipped"):
        # 按规则跳过（如 B站转发动态）→ 静默结束，不提示失败
        vlog("info", f"[直发] token={token} 按规则跳过（不解析/不发结果）")
        return
    err = str(res.get("error") or "unknown")
    if err == "no_video":
        # 兼容旧返回：没有视频可直发 → 走普通解析流程直接发图
        vlog("info", f"[直发] token={token} 是图文动态（无视频）→ 走普通解析流程发图")
        _fallback_to_parse(event, url, token, notice="")
        return
    vlog("warn", f"[直发] token={token} 解析失败（{err}），退回普通解析流程")
    _fallback_to_parse(event, url, token)


def _fallback_to_parse(event, url, token, notice="直发失败，已转普通解析（出卡片后点「在线观看」）"):
    """B4 直发失败 → 退回普通解析流程（发「解析卡片」→ 用户点「在线观看」）。

    notice 传 "" 时不出提示（图文动态直接发图，没有卡片）。
    """
    try:
        handle_parse = _pb.handle_parse
    except Exception:
        send_message(event, "⚠️ 视频解析失败，请稍后再试")
        return
    ev = dict(event)
    ev["raw_message"] = url
    ev["message"] = [{"type": "text", "data": {"text": url}}]
    if notice:
        send_message(event, notice)
    try:
        rc = handle_parse(ev)
        if rc == 0:
            send_message(event, "⚠️ 解析失败，请稍后再试")
    except Exception as e:
        vlog("error", f"[直发] 退回普通解析失败: {type(e).__name__}: {e}")
        send_message(event, "⚠️ 视频解析失败，请稍后再试")


def _container_path(host_path):
    """宿主机路径 → NapCat 容器内路径（NapCat 在容器里读文件要用这个）"""
    try:
        host_to_container = _pb.host_to_container
        return host_to_container(host_path) or host_path
    except Exception:
        return host_path


def _send_file(gid, paths):
    """把视频当「文件」发（官方 file_type=4，软限 200MB）"""
    ok = False
    for p in paths:
        seg = {"type": "file",
               "data": {"file": p, "name": os.path.basename(p) or "video.mp4"}}
        try:
            ok = bool(send_message({"message_type": "group",
                                    "group_id": int(gid)}, [seg])) or ok
        except Exception as e:
            vlog("error", f"按文件发送失败: {e}")
    return ok


def _napcat_in_group(gid):
    """NapCat 账号是否在这个群里。

    优先读 `data/group_membership.json`（由 NapCat transport 每 5 分钟同步、官方退群事件也写），
    不再每次点击都去请求 get_group_list；文件缺失/过期才兜底查一次并写回。
    """
    gid = str(gid or "")
    if not gid:
        return False
    try:
        from utils.group_state import napcat_in_group
        cached = napcat_in_group(gid)          # 15 分钟内有效；未知返回 None
        if cached is not None:
            return bool(cached)
    except Exception:
        pass
    now = time.time()
    cache = _napcat_group_cache
    if cache["ts"] and now - cache["ts"] < 60:
        return gid in cache["ids"]
    ids = set()
    try:
        import requests
        from utils.config import get_config
        base = str(get_config("NAPCAT_HTTP", "http://127.0.0.1:3000")).rstrip("/")
        token = get_config("ACCESS_TOKEN", "")
        r = requests.post(f"{base}/get_group_list",
                          params={"access_token": token} if token else {}, json={}, timeout=6)
        d = r.json() if r.status_code == 200 else {}
        if d.get("status") == "ok":
            ids = {str(g.get("group_id")) for g in (d.get("data") or []) if g.get("group_id")}
    except Exception as e:
        vlog("debug", f"取 NapCat 群列表失败（按官方单通道处理）：{e}")
    cache["ts"] = time.time()
    cache["ids"] = ids
    if ids:
        try:
            from utils.group_state import set_napcat
            set_napcat(gid, gid in ids)
        except Exception:
            pass
    return gid in ids


_napcat_group_cache = {"ts": 0.0, "ids": set()}


# ---------------- 按钮回调（官方「回调按钮」type=1） ----------------
def _napcat_post(action, params):
    """直接走 NapCat HTTP（按钮回调没有 OneBot 事件，不能走 send_message 的投递器）。"""
    try:
        import requests
        base = str(get_config("NAPCAT_HTTP", "http://127.0.0.1:3000")).rstrip("/")
        token = get_config("ACCESS_TOKEN", "")
        r = requests.post(f"{base}/{action}", params={"access_token": token} if token else {},
                          json=params, timeout=20)
        d = r.json() if r.status_code == 200 else {}
        return d.get("status") == "ok"
    except Exception as e:
        vlog("error", f"NapCat {action} 失败: {e}")
        return False


def _napcat_group(gid):
    gid = str(gid or "")
    return int(gid) if gid.isdigit() else gid


def _send_video_to_group(gid, host_path):
    path = host_path
    try:
        host_to_container = _pb.host_to_container
        path = host_to_container(host_path) or host_path
    except Exception:
        pass
    return _napcat_post("send_group_msg",
                        {"group_id": _napcat_group(gid),
                         "message": [{"type": "video", "data": {"file": path}}]})


def on_button_callback(payload):
    """官方按钮回调：watch:<token> 发视频；ping 回一条测试消息。

    由 utils.api.dispatch_interaction 调用（平台侧已先 ack，用户端不会一直转圈）。
    """
    data = str((payload or {}).get("data") or "").strip()
    gid = str((payload or {}).get("group_id") or "")
    m = re.match(r"^watch:([A-Za-z0-9_-]{4,})", data)
    if not m:
        if data in ("ping", "watch:ping", "test"):
            if gid:
                _napcat_post("send_group_msg",
                             {"group_id": _napcat_group(gid),
                              "message": "✅ 按钮回调已收到（测试消息）"})
            vlog("info", f"按钮回调测试: data={data!r} group={gid}")
            return True
        return False
    token = m.group(1)
    try:
        _get_pending = _vpc_pending.get
        _ttl = _vpc_pending.TTL
        item = _get_pending(token)
    except Exception as e:
        vlog("error", f"按钮回调取视频失败: {e}")
        item, _ttl = None, 600
    if not item:
        if gid:
            _napcat_post("send_group_msg",
                         {"group_id": _napcat_group(gid),
                          "message": f"视频已过期（{max(1, int(_ttl) // 60)} 分钟内有效），请重新发送链接"})
        return True
    ok = False
    for host_path in item.get("paths") or []:
        if _send_video_to_group(gid, host_path):
            ok = True
    vlog("info", f"按钮回调发视频 token={token} group={gid} {'成功' if ok else '失败'}")
    return True


try:
    from utils.api import register_interaction_handler as _reg_interaction
    _reg_interaction(on_button_callback)
except Exception as _e:      # 老核心没有这个钩子时安静跳过
    vlog("debug", f"注册按钮回调失败（忽略）：{_e}")


def handle(event):
    if event.get("post_type") != "message":
        return False

    raw = event.get("raw_message", "").strip()
    uid = event.get("user_id", 0)

    # 卡片按钮「在线观看」：优先于所有开关，由普通机器人补发视频。
    # 按钮会自动 @机器人，raw 可能是「@依星 看视频 xxx」，不能用 startswith。
    # 只有双接入实例才会发卡片（也就才会有「看视频 <token>」），单源实例直接不处理。
    if re.search(r"看视频\s+[A-Za-z0-9_-]{4,}", raw):
        try:
            from utils.api import has_send_router
            if not has_send_router():
                return False
        except Exception:
            return False
        return _cmd_watch(event, raw)

    # 特权指令（开关/清缓存：主人 + 管理员；B站登录在 handler 里另限主人）
    if registry.dispatch(event, raw, is_privileged(uid), master_cmds_only=True):
        return True

    if not cfg("enabled", True):
        return False
    if event.get("message_type") != "group":
        return False
    # 分群检查
    if not _pt_enabled(event.get("group_id"), "video_parser"):
        return False
    if not raw:
        return False

    # 先做一次**快速匹配**（不初始化解析核心、不下载）：命中才把消息交给后台线程。
    # 以前这里是同步等解析完成（download+ffmpeg+发送，最长 parse_timeout=900s），
    # 事件线程被卡住，解析期间收到的其它消息（包括「看视频」的回复）会拖到几分钟后才处理
    # （2026-12-01 实测：04:17:20 点的按钮，04:19:23 才回）。
    try:
        matches_supported_link = _pb.matches_supported_link
        handle_parse = _pb.handle_parse
        configure_react = _pb.configure_react
    except Exception as _e:
        vlog("error", f"解析核心不可用: {_e}")
        return False
    hit = matches_supported_link(raw)
    if hit is False:
        return False
    if hit is None:
        # 匹配器自己出错（极少见）：退回旧的同步路径，行为与以前一致
        try:
            configure_react(on_parse_start)
            return handle_parse(event) in (1, 2) or False
        except Exception as _e:
            vlog("error", f"解析核心异常: {_e}")
            return False

    def _parse_async(ev):
        t0 = _time.time()
        try:
            configure_react(on_parse_start)   # 每次重新注入（配置/实例可能变）
            result = handle_parse(ev)
            # 2=成功(已发送) 1=未匹配 0=解析失败
            vlog("info", f"解析流程结束：result={result} 用时 {_time.time() - t0:.1f}s"
                         f"（含下载+合并+发送）")
            if result == 0:
                vlog("warn", "解析失败")
                send_message(ev, "⚠️ 视频解析失败，请稍后再试")
        except Exception as _e:
            vlog("error", f"解析核心异常: {_e}")

    threading.Thread(target=_parse_async, args=(event,), daemon=True,
                     name="video-parse").start()
    return True
