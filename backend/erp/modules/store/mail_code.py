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


def _pickup_latest_code(config: dict[str, Any]) -> dict[str, Any]:
    """从取件链接接口读取最新验证码（接口已提取好 codes 数组）。"""
    data = _pickup_json(str(config.get("pickup_url") or ""))
    if data.get("error"):
        raise MailCodeError(str(data["error"]))
    mails = data.get("mails") or []
    for mail in mails:
        codes = mail.get("codes") or []
        if codes:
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
        return _pickup_latest_code(config)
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
