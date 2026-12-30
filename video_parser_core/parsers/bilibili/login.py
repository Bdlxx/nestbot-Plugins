import asyncio
import io
import json
from collections.abc import AsyncGenerator

import qrcode
from bilibili_api import Credential

from astrbot.api import logger

from ...config import PluginConfig

# 外部「B站 Cookie 刷新」接口：对调用方传入的原始 Cookie 执行 B站官方 refresh 流程
# （correspondPath + refresh_csrf + refresh + confirm），直接返回延期后的新 Cookie。
# 当前为闲鱼接口（token 与「同人语音 API」共用）；后续可换成自建 Cloudflare Worker，
# 只需改 bili_refresh_api_url / bili_refresh_api_key 配置，接口契约保持不变。
DEFAULT_REFRESH_URL = "https://apii.xianyuw.cn/api/v1/bili-cookie-refresh"

# B站扫码登录接口（source 已拼进 URL）
QR_GENERATE_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/generate?source=main-fe-header"
QR_POLL_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll"


class BilibiliLogin:
    """哔哩哔哩登录类"""

    def __init__(self, config: PluginConfig):
        # B站凭证存共享 cookie 池（config.cookie_dir = <仓库根>/data/cookies）：
        # 双 bot 共读同一文件，扫码一次两个 bot 都生效
        self.config = config
        self.credential_file = config.cookie_dir / "bilibili_credential.json"
        self.raw_cookies = config.parser.bilibili.cookies
        self._credential: Credential | None = None
        self._qr_key: str = ""

    def _save_credential(self):
        """存储哔哩哔哩登录凭证"""
        if self._credential is None:
            return
        if not self._credential.has_sessdata():
            logger.warning("哔哩哔哩凭证缺少 SESSDATA, 跳过保存")
            return

        self.credential_file.parent.mkdir(parents=True, exist_ok=True)
        self.credential_file.write_text(
            json.dumps(self._credential.get_cookies(), ensure_ascii=False)
        )

    def _read_credential_file_cookies(self) -> dict:
        """读取凭证文件的 cookies 字典（文件不存在/损坏返回空 dict）。"""
        try:
            if not self.credential_file.exists():
                return {}
            cookies = json.loads(self.credential_file.read_text())
        except Exception:
            return {}
        if "SESSDATA" not in cookies and "sessdata" in cookies:
            cookies["SESSDATA"] = cookies["sessdata"]
        if "DedeUserID" not in cookies and "dedeuserid" in cookies:
            cookies["DedeUserID"] = cookies["dedeuserid"]
        return cookies

    def _load_credential(self):
        """从文件加载哔哩哔哩登录凭证"""
        cookies = self._read_credential_file_cookies()
        if not cookies:
            return
        credential = Credential.from_cookies(cookies)
        if credential.has_sessdata():
            self._credential = credential
        else:
            logger.warning(f"哔哩哔哩凭证文件缺少 SESSDATA: {self.credential_file}")

    async def login_with_qrcode(self) -> bytes:
        """生成二维码：调 B站生成接口拿 url+qrcode_key，本地生成 PNG 字节返回。"""
        from bilibili_api.utils.network import Api

        try:
            from utils.config import get_config as _get_cfg
            _verify = bool(_get_cfg("BILI_TLS_VERIFY", True))
        except Exception:
            _verify = True
        data = await Api(
            credential=Credential(),
            url=QR_GENERATE_URL,
            method="GET",
            verify=_verify,      # P2-8：默认校验 TLS；自签代理才配置 BILI_TLS_VERIFY=false
        ).result
        self._qr_key = data["qrcode_key"]

        qr = qrcode.QRCode()
        qr.add_data(data["url"])
        img = qr.make_image()
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    async def _poll_qr_once(self):
        """轮询一次扫码状态，返回 (state, credential|None, detail)。

        state: "scan"（未扫）/ "conf"（已扫待确认）/ "timeout"（过期）/ "unknown"。
        登录成功时 credential 非 None；detail 是脱敏后的排错信息（日志用）。
        """
        from bilibili_api.utils.network import get_client, HEADERS

        client = get_client()
        resp = await client.request(
            method="GET",
            url=QR_POLL_URL,
            params={"qrcode_key": self._qr_key, "source": "main-fe-header"},
            headers=HEADERS.copy(),
        )
        data = resp.json() or {}
        d = data.get("data") or {}
        code = d.get("code")

        if code == 86101:
            return "scan", None, None
        if code == 86090:
            return "conf", None, None
        if code == 86038:
            return "timeout", None, None

        # code == 0（登录成功）
        refresh_token = d.get("refresh_token") or ""
        # 新版 B站把 SESSDATA/bili_jct/DedeUserID 放在响应 Set-Cookie 头里；
        # 旧版放在 data.url 的查询串里 —— 两种都试，确保兼容。
        cookies = dict(resp.cookies or {})
        if not cookies.get("SESSDATA"):
            url = d.get("url") or ""
            if "?" in url:
                cookies.update(self._cookies_to_dict(url.split("?", 1)[1].replace("&", ";")))

        credential = Credential.from_cookies(cookies)
        if refresh_token:
            credential.ac_time_value = refresh_token

        detail = {
            "resp_cookie_keys": sorted(cookies.keys()),
            "has_sessdata": credential.has_sessdata(),
            "has_bili_jct": credential.has_bili_jct(),
            "has_refresh_token": bool(refresh_token),
            "url_prefix": (d.get("url") or "")[:120],
        }
        logger.info(f"B站扫码成功，解析详情: {detail}")
        return "done", credential, detail

    async def check_qr_state(self) -> AsyncGenerator[str, None]:
        """检查二维码登录状态"""
        scan_tip_pending = True

        for _ in range(30):
            state, credential, _detail = await self._poll_qr_once()
            if credential is not None:
                yield "登录成功"
                self._credential = credential
                self._save_credential()
                break
            if state == "conf":
                if scan_tip_pending:
                    yield "二维码已扫描, 请确认登录"
                    scan_tip_pending = False
            elif state == "timeout":
                yield "二维码过期, 请重新生成"
                break
            await asyncio.sleep(2)
        else:
            yield "二维码登录超时, 请重新生成"

    @staticmethod
    def _cookies_to_dict(cookies_str: str) -> dict[str, str]:
        """将 cookies 字符串转换为字典（容忍空段 / 缺 = 的脏数据）"""
        res = {}
        for cookie in (cookies_str or "").split(";"):
            cookie = cookie.strip()
            if not cookie:
                continue
            if "=" not in cookie:
                continue
            name, value = cookie.split("=", 1)
            name = name.strip()
            if name:
                res[name] = value
        return res

    @staticmethod
    def _cookies_to_str(cookies: dict) -> str:
        """cookies 字典 → 原始 Cookie 字符串（给闲鱼刷新接口用）"""
        return "; ".join(f"{k}={v}" for k, v in cookies.items() if v not in (None, ""))

    async def _init_credential(self):
        """初始化哔哩哔哩登录凭证"""
        if not self.raw_cookies:
            self._load_credential()
            return

        cookies = self._cookies_to_dict(self.raw_cookies)
        # 修复（2026-12-04）：面板「B站 Cookie」串里通常没有 ac_time_value（refresh_token）。
        # 若凭证文件里还留着之前扫码得到的 ac_time_value，要合并进来 —— 否则 _save_credential()
        # 会把文件覆盖成「无 refresh_token」，导致以后既无法内置刷新、也无法用闲鱼接口续期。
        if not cookies.get("ac_time_value"):
            file_cookies = self._read_credential_file_cookies()
            if file_cookies.get("ac_time_value"):
                cookies["ac_time_value"] = file_cookies["ac_time_value"]

        credential = Credential.from_cookies(cookies)
        if await credential.check_valid():
            logger.info(f"`parser_bili_ck` 有效, 保存到 {self.credential_file}")
            self._credential = credential
            self._save_credential()
        else:
            logger.info(f"`parser_bili_ck` 已过期, 尝试从 {self.credential_file} 加载")
            self._load_credential()

    async def _refresh_via_api(self) -> bool:
        """调用外部「B站 Cookie 刷新」接口（闲鱼 / 自建 Cloudflare Worker）续期。

        成功返回 True 并更新 self._credential。需要凭证里已有 ac_time_value
        （refresh_token）；接口返回新的 Cookie 串 + 新 refresh_token，这里一并回写
        （ac_time_value 会随 B站刷新流程轮换）。接口地址/密钥由 bili_refresh_api_url /
        bili_refresh_api_key 配置。
        """
        if self._credential is None or not self._credential.has_ac_time_value():
            return False

        api_url = getattr(self.config, "bili_refresh_api_url", "") or DEFAULT_REFRESH_URL
        api_key = (getattr(self.config, "bili_refresh_api_key", "") or "").strip()
        if not api_key:
            logger.debug("未配置闲鱼 B站刷新 API Key，跳过闲鱼刷新")
            return False

        cookie_str = self._cookies_to_str(self._credential.get_cookies())
        refresh_token = self._credential.ac_time_value

        def _call():
            import requests

            return requests.get(
                api_url,
                params={
                    "cookie": cookie_str,
                    "refresh_token": refresh_token,
                    "action": "refresh",
                },
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=30,
            )

        try:
            resp = await asyncio.to_thread(_call)
            data = resp.json()
        except Exception as e:
            logger.warning(f"闲鱼 B站刷新接口调用失败: {e}")
            return False

        if data.get("code") != 200 or not ((data.get("data") or {}).get("refreshed")):
            logger.warning(f"闲鱼 B站刷新接口返回: {data.get('msg')}")
            return False

        d = data.get("data") or {}
        new_cookie = (d.get("cookie") or "").strip()
        new_dict = self._cookies_to_dict(new_cookie) if new_cookie else {}
        if d.get("refresh_token"):
            new_dict["ac_time_value"] = d["refresh_token"]

        # 至少要有 SESSDATA + bili_jct + DedeUserID 才接受，防止被脏数据污染凭证文件
        if not (new_dict.get("SESSDATA") and new_dict.get("bili_jct") and new_dict.get("DedeUserID")):
            logger.warning("闲鱼 B站刷新接口返回的 Cookie 缺少关键字段")
            return False

        # 返回串里通常不带 buvid/ticket 等字段，从旧凭证里补上（它们不参与刷新，但不能丢）
        old = self._credential.get_cookies()
        for k in ("buvid3", "buvid4", "b_nut", "bsource", "_uuid",
                  "bili_ticket", "bili_ticket_expires", "bmg_af_switch",
                  "bmg_src_def_domain", "buvid_fp", "DedeUserID__ckMd5", "sid", "b_lsid"):
            if not new_dict.get(k) and old.get(k):
                new_dict[k] = old[k]

        self._credential = Credential.from_cookies(new_dict)
        logger.info("闲鱼 B站 Cookie 刷新成功")
        return True

    async def _try_refresh(self) -> bool:
        """尝试刷新凭证：优先内置 bilibili-api 刷新，失败回退外部刷新接口（闲鱼/自定义 Worker）。"""
        try:
            await self._credential.refresh()
            logger.info("内置 bilibili-api 刷新成功")
            return True
        except Exception as e:
            logger.warning(f"内置 bilibili-api 刷新失败: {e}")
        return await self._refresh_via_api()

    @property
    async def credential(self) -> Credential | None:
        """哔哩哔哩登录凭证（惰性初始化 + 到期自动刷新）"""

        if self._credential is None:
            await self._init_credential()
            return self._credential

        if not self._credential.has_sessdata():
            self._load_credential()
            if self._credential is None or not self._credential.has_sessdata():
                logger.warning("哔哩哔哩凭证缺少 SESSDATA, 请重新登录")
                return None

        # B站 check_cookies 接口建议是否刷新（ac_time_value 临近过期时为 True）
        need_refresh = False
        try:
            need_refresh = await self._credential.check_refresh()
        except Exception as e:
            logger.debug(f"哔哩哔哩 check_refresh 失败（忽略）: {e}")

        # SESSDATA 是否仍有效
        valid = True
        try:
            valid = await self._credential.check_valid()
        except Exception as e:
            logger.debug(f"哔哩哔哩 check_valid 失败（忽略）: {e}")

        if need_refresh or not valid:
            if self._credential.has_ac_time_value() and self._credential.has_bili_jct():
                if await self._try_refresh():
                    logger.info(f"哔哩哔哩凭证刷新成功, 保存到 {self.credential_file}")
                    self._save_credential()
                else:
                    logger.warning("哔哩哔哩凭证刷新失败（闲鱼接口与内置均未成功）")
            else:
                logger.warning(
                    "哔哩哔哩凭证需要刷新但缺少 ac_time_value（refresh_token），"
                    "请发「B站登录」重新扫码以获取 refresh_token"
                )

            # SESSDATA 之前已失效时，刷新后复验；仍无效才放弃（避免用失效凭证请求）
            if not valid:
                try:
                    valid = await self._credential.check_valid()
                except Exception:
                    valid = False
                if not valid:
                    logger.warning("哔哩哔哩凭证已过期且刷新失败, 请重新登录")
                    return None

        return self._credential
