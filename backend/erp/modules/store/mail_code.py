"""统一接码邮箱（Ozon 登录验证码中继）。

模型（与业务约定一致）：
  * 每店登录用的 Ozon 邮箱**各不相同** → 存在 `ozon_seller_shops.login_email`；
  * 但所有 Ozon 验证码邮件都由各登录邮箱**转发汇聚到一个统一的接码邮箱**
    （例如 Gmail 标签/过滤 → 转发到自有域名邮箱）；
  * ERP 只连这一个统一邮箱（IMAP）读取验证码，不用去碰每店的登录邮箱。

因此本模块只维护**一份全局接码邮箱配置**，提供：
  1. 配置读写（IMAP 主机/端口/账号/授权码；授权码加密存储）；
  2. 连接自检；
  3. 从最近的邮件里提取 Ozon 验证码。

安全：授权码用 `encrypt_secret` 可逆加密，接口只回传掩码。
"""
from __future__ import annotations

import email
import imaplib
import json
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from pathlib import Path
from typing import Any

MAIL_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

from ...core.config import BACKEND_DIR
from ...shared.security import decrypt_secret, encrypt_secret

CONFIG_PATH = BACKEND_DIR / "data" / "verification_mail.json"

DEFAULT_CONFIG: dict[str, Any] = {
    "enabled": False,
    # mode: pickup(取件链接，推荐，最轻) | imap
    "mode": "pickup",
    "pickup_url": "",
    "imap_host": "",
    "imap_port": 993,
    "username": "",
    "password": "",
    "folder": "INBOX",
    "sender_contains": "ozon",
    "code_regex": r"\b(\d{4,8})\b",
    "poll_seconds": 60,
    "poll_interval": 3,
    "updated_at": "",
}


class MailCodeError(ValueError):
    """接码邮箱配置或读取失败。"""


def _load_raw() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return dict(DEFAULT_CONFIG)
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULT_CONFIG)
    merged = dict(DEFAULT_CONFIG)
    merged.update(data or {})
    return merged


def _save_raw(config: dict[str, Any]) -> None:
    CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_PATH.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")


def mail_config_dict(mask: bool = True) -> dict[str, Any]:
    """返回前端可读配置；password 掩码或明文由调用方决定。"""
    config = _load_raw()
    data = dict(config)
    data["hasPassword"] = bool(config.get("password"))
    if mask:
        data["password"] = "******" if config.get("password") else ""
    return data


def save_mail_config(updates: dict[str, Any]) -> dict[str, Any]:
    config = _load_raw()
    for key in ("mode", "pickup_url", "imap_host", "username", "folder", "sender_contains", "code_regex"):
        if key in updates and updates[key] is not None:
            value = updates[key]
            config[key] = value.strip() if isinstance(value, str) else value
    for key in ("imap_port", "poll_seconds", "poll_interval"):
        if key in updates and updates[key] is not None:
            try:
                config[key] = int(updates[key])
            except (TypeError, ValueError):
                raise MailCodeError(f"{key} 必须是数字") from None
    # 授权码/密码：留空或掩码表示不修改
    pwd = updates.get("password")
    if pwd is not None and pwd != "" and pwd != "******":
        config["password"] = encrypt_secret(str(pwd))
    config["updated_at"] = datetime.now().isoformat(sep=" ", timespec="seconds")
    _save_raw(config)
    return mail_config_dict(mask=True)


def _decrypted_password(config: dict[str, Any]) -> str:
    return decrypt_secret(config.get("password")) or ""


def _pickup_json(url: str) -> dict[str, Any]:
    template = str(url or "").strip()
    if not template:
        raise MailCodeError("请先填写接码取件链接")
    target = template.replace("{ts}", str(int(time.time() * 1000)))
    if "{ts}" not in template:
        sep = "&" if "?" in target else "?"
        target = f"{target}{sep}ts={int(time.time() * 1000)}"
    request = urllib.request.Request(target, headers={"User-Agent": MAIL_USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as exc:
        raise MailCodeError(f"取件接口返回 HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise MailCodeError(f"无法连接取件接口：{str(exc)[:200]}") from exc
    except json.JSONDecodeError as exc:
        raise MailCodeError(f"取件接口返回非 JSON：{str(exc)[:160]}") from exc


# 验证码邮件与业务通知邮件的区分依据。
#
# 实测（2026-10-11）：统一接码邮箱里绝大多数是「新订单通知」「[FBS]您的商品已售罄」
# 这类业务邮件，而取件接口对**任何**邮件都会跑一遍通用正则，于是订单号、金额等
# 数字串都会被塞进 codes 数组。旧实现直接取「第一封有 codes 的邮件」，结果：
#   - 返回了一封 15 小时前的「新订单通知」里的数字当验证码；
#   - 提交后页面报 code-input-not-found（因为根本没到验证码步骤）。
# 所以必须按「发件人 + 主题 + 时间」三重过滤，只认真正的登录验证码邮件。
VERIFICATION_SENDER_HINTS = ("mailer@sender.ozon.ru", "noreply", "no-reply", "verify")
# 主题需命中其一（小写子串匹配）。Ozon 的登录验证码邮件主题为
# 「Подтвердите вход в Ozon」/「Ozon 登录确认」等。
VERIFICATION_SUBJECT_HINTS = (
    "код",
    "подтверд",
    "登录",
    "验证码",
    "verification",
    "verify",
    "confirm",
)
# 业务通知类邮件的主题，出现即排除（即使发件人是 ozon 域名）。
NON_VERIFICATION_SUBJECT_HINTS = (
    "新订单",
    "商品已售罄",
    "无法订购",
    "订单通知",
    "заказ",
    "прода",
    "order",
)


def _parse_mail_time(raw: Any) -> datetime | None:
    """解析取件接口返回的邮件时间；无法解析时返回 None（视为未知时效）。"""
    text = str(raw or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[: len(fmt) + 4].strip(), fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None


def _is_verification_mail(mail: dict[str, Any]) -> bool:
    """判断一封邮件是否为 Ozon 登录验证码邮件。

    刻意保守：宁可过滤掉可疑邮件（返回未找到，让用户手动填），也不要把订单号
    当成验证码提交 —— 后者会把真实且有效的验证码一起浪费掉。
    """
    subject = str(mail.get("subject") or "").lower()
    sender = str(mail.get("from") or "").lower()

    if any(hint in subject for hint in NON_VERIFICATION_SUBJECT_HINTS):
        return False
    if not any(hint in subject for hint in VERIFICATION_SUBJECT_HINTS):
        return False
    # 发件人需落在 Ozon 域内（或命中显式提示），避免第三方邮件混入
    if "ozon" not in sender and not any(h in sender for h in VERIFICATION_SENDER_HINTS):
        return False
    return True


def _pickup_latest_code(
    config: dict[str, Any], since_seconds: int | None = None
) -> dict[str, Any]:
    """从取件链接接口读取最新验证码（接口已提取好 codes 数组）。

    只返回**登录验证码邮件**里的数字，并按 ``since_seconds`` 过滤过期邮件；
    找不到合格邮件时返回空 dict（调用方据此报「未取到验证码」而不是拿旧号码凑数）。
    """
    data = _pickup_json(str(config.get("pickup_url") or ""))
    if data.get("error"):
        raise MailCodeError(str(data["error"]))
    mails = data.get("mails") or []

    cutoff: datetime | None = None
    if since_seconds:
        cutoff = datetime.now() - timedelta(seconds=max(0, int(since_seconds)))

    # 取件接口通常已按时间倒序；这里仍显式排序，避免依赖接口顺序。
    parsed: list[tuple[datetime | None, dict[str, Any]]] = []
    for mail in mails:
        if not isinstance(mail, dict):
            continue
        parsed.append((_parse_mail_time(mail.get("time")), mail))
    parsed.sort(key=lambda item: item[0] or datetime.min, reverse=True)

    for sent_at, mail in parsed:
        if not _is_verification_mail(mail):
            continue
        if cutoff is not None and sent_at is not None and sent_at < cutoff:
            # 已超出时效窗口：很可能已被使用或失效，不再返回
            continue
        codes = mail.get("codes") or []
        if not codes:
            continue
        return {
            "code": str(codes[0]),
            "from": mail.get("from") or "",
            "subject": mail.get("subject") or "",
            "date": mail.get("time") or "",
        }
    return {}


def test_mail_connection() -> dict[str, Any]:
    """按当前模式自检统一接码邮箱。"""
    config = _load_raw()
    if str(config.get("mode") or "pickup") == "pickup":
        url = str(config.get("pickup_url") or "").strip()
        if not url:
            raise MailCodeError("请先填写接码取件链接")
        data = _pickup_json(url)
        if data.get("error"):
            raise MailCodeError(str(data["error"]))
        return {
            "ok": True,
            "mode": "pickup",
            "email": data.get("email") or "",
            "messages": len(data.get("mails") or []),
        }
    host = str(config.get("imap_host") or "").strip()
    user = str(config.get("username") or "").strip()
    pwd = _decrypted_password(config)
    if not host or not user or not pwd:
        raise MailCodeError("请先完整填写接码邮箱的 IMAP 地址、账号与授权码")
    try:
        conn = imaplib.IMAP4_SSL(host, int(config.get("imap_port") or 993), timeout=15)
        try:
            conn.login(user, pwd)
            typ, data = conn.select(str(config.get("folder") or "INBOX"), readonly=True)
            count = 0
            if typ == "OK" and data and data[0]:
                try:
                    count = int(data[0])
                except (TypeError, ValueError):
                    count = 0
            return {"ok": True, "host": host, "user": user, "folder": config.get("folder"), "messages": count}
        finally:
            try:
                conn.logout()
            except Exception:
                pass
    except imaplib.IMAP4.error as exc:
        raise MailCodeError(f"IMAP 登录失败：{str(exc)[:200]}") from exc
    except OSError as exc:
        raise MailCodeError(f"无法连接 IMAP：{str(exc)[:200]}") from exc


def _decode_header(value: str | None) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def _extract_body_text(message: email.message.Message) -> str:
    """收集邮件正文纯文本（含 HTML 去标签），供正则提取验证码。"""
    chunks: list[str] = []
    if message.is_multipart():
        for part in message.walk():
            ctype = part.get_content_type()
            if ctype not in ("text/plain", "text/html"):
                continue
            try:
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                text = payload.decode(charset, errors="replace")
            except Exception:
                continue
            chunks.append(text)
    else:
        try:
            payload = message.get_payload(decode=True) or b""
            charset = message.get_content_charset() or "utf-8"
            chunks.append(payload.decode(charset, errors="replace"))
        except Exception:
            pass
    combined = "\n".join(chunks)
    # 去 HTML 标签，便于统一正则
    combined = re.sub(r"<[^>]+>", " ", combined)
    return combined


def _match_code(text: str, pattern: str) -> str:
    try:
        regex = re.compile(pattern)
    except re.error:
        regex = re.compile(DEFAULT_CONFIG["code_regex"])
    match = regex.search(text or "")
    return match.group(1) if match else ""


def _scan_mailbox(config: dict[str, Any], since_seconds: int, max_messages: int = 25) -> dict[str, Any]:
    host = str(config.get("imap_host") or "").strip()
    user = str(config.get("username") or "").strip()
    pwd = _decrypted_password(config)
    if not host or not user or not pwd:
        raise MailCodeError("请先配置统一接码邮箱（IMAP 地址/账号/授权码）")

    sender_filter = str(config.get("sender_contains") or "").strip().lower()
    pattern = str(config.get("code_regex") or DEFAULT_CONFIG["code_regex"])
    since_date = (datetime.now() - timedelta(seconds=max(60, since_seconds))).strftime("%d-%b-%Y")

    try:
        conn = imaplib.IMAP4_SSL(host, int(config.get("imap_port") or 993), timeout=20)
    except OSError as exc:
        raise MailCodeError(f"无法连接 IMAP：{str(exc)[:200]}") from exc

    try:
        conn.login(user, pwd)
        conn.select(str(config.get("folder") or "INBOX"), readonly=True)
        typ, data = conn.search(None, f'(SINCE "{since_date}")')
        if typ != "OK":
            raise MailCodeError("邮箱检索失败")
        ids = (data[0] or b"").split()
        latest: dict[str, Any] = {}
        for msg_id in reversed(ids[-max_messages:]):
            typ, msg_data = conn.fetch(msg_id, "(RFC822)")
            if typ != "OK" or not msg_data or not msg_data[0]:
                continue
            raw = msg_data[0][1]
            message = email.message_from_bytes(raw)
            sender = _decode_header(message.get("From"))
            subject = _decode_header(message.get("Subject"))
            if sender_filter and sender_filter not in sender.lower() and sender_filter not in subject.lower():
                continue
            body = _extract_body_text(message)
            code = _match_code(body, pattern) or _match_code(subject, pattern)
            if code:
                latest = {
                    "code": code,
                    "from": sender,
                    "subject": subject,
                    "date": message.get("Date") or "",
                }
                break
        return latest
    finally:
        try:
            conn.logout()
        except Exception:
            pass


def _fetch_once(config: dict[str, Any], since_seconds: int) -> dict[str, Any]:
    if str(config.get("mode") or "pickup") == "pickup":
        # pickup 模式同样要遵守时效窗口：旧实现忽略 since_seconds，
        # 会把几天前的邮件（含订单号等无关数字）当成验证码返回。
        return _pickup_latest_code(config, since_seconds=since_seconds)
    return _scan_mailbox(config, since_seconds=since_seconds)


def fetch_latest_code(since_seconds: int = 600) -> dict[str, Any]:
    """读取最近一封 Ozon 验证码邮件并提取验证码。"""
    config = _load_raw()
    result = _fetch_once(config, since_seconds)
    if not result:
        return {"found": False, "code": "", "message": "最近邮件中未找到验证码，请确认转发规则或稍后重试"}
    return {"found": True, **result}


def wait_for_code(timeout_seconds: int = 90, since_seconds: int = 300) -> dict[str, Any]:
    """轮询等待验证码（点击登录并触发发码后调用）。"""
    config = _load_raw()
    deadline = time.monotonic() + max(15, timeout_seconds)
    while time.monotonic() < deadline:
        result = _fetch_once(config, since_seconds)
        if result:
            return {"found": True, **result}
        time.sleep(max(2, int(config.get("poll_interval") or 3)))
    return {"found": False, "code": "", "message": "等待验证码超时，请检查转发规则或手动填入"}
