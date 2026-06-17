"""邮件投递（可选，Phase 6 ④）。纯标准库（smtplib / email / ssl）。

把当日 HTML 报告作为一封 HTML 邮件发到 settings.email。

⚠ 隐私：这是报告（含 ticker = 持仓）**唯一离开本机的口子**——经邮件服务商中转、
存于收件箱。默认关闭（settings.delivery=file）；由用户有意识地改 delivery=email 开启，
本模块绝不自动启用。

SMTP 凭据从 .env 读（绝不 hardcode、绝不提交，.env 已 gitignore）：
  SMTP_HOST   默认 smtp.gmail.com
  SMTP_PORT   默认 587（STARTTLS）；填 465 则走 SSL
  SMTP_USER   发信账号（如你的 Gmail 地址）
  SMTP_PASS   应用专用密码（Gmail App Password，自行生成，非登录密码）
  SMTP_FROM   可选，发件人地址，默认 = SMTP_USER
收件人 = watchlist.settings.email。

自检（不发信、不泄密，只看 .env 是否读到）：python3.9 src/mailer.py
"""

from __future__ import annotations

import os
import smtplib
import ssl
from email.message import EmailMessage

from edgar import load_env


class MailError(Exception):
    """SMTP 配置缺失或发信失败。"""


def _cfg() -> dict:
    load_env()
    return {
        "host": os.environ.get("SMTP_HOST", "smtp.gmail.com"),
        "port": int(os.environ.get("SMTP_PORT", "587") or "587"),
        "user": os.environ.get("SMTP_USER", ""),
        "passwd": os.environ.get("SMTP_PASS", ""),
        "from": os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER", ""),
    }


def send_html_report(
    html: str, to_addr: str, subject: str, text_alt: str | None = None
) -> None:
    """把 HTML 报告作为一封 HTML 邮件发给 to_addr。失败抛 MailError（不让它阻断出报告）。"""
    cfg = _cfg()
    if not (to_addr or "").strip():
        raise MailError("收件人为空（settings.email 未填）")
    if not cfg["user"] or not cfg["passwd"]:
        raise MailError(
            "SMTP 凭据缺失：请在 .env 设置 SMTP_USER 与 SMTP_PASS"
            "（Gmail 须用应用专用密码，非登录密码）。"
        )

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["from"]
    msg["To"] = to_addr
    # 纯文本兜底（不支持 HTML 的客户端），再附 HTML 正文
    msg.set_content(text_alt or "本邮件为 HTML 美股早报，请用支持 HTML 的客户端查看。")
    msg.add_alternative(html, subtype="html")

    ctx = ssl.create_default_context()
    try:
        if cfg["port"] == 465:
            with smtplib.SMTP_SSL(cfg["host"], cfg["port"], context=ctx, timeout=30) as s:
                s.login(cfg["user"], cfg["passwd"])
                s.send_message(msg)
        else:
            with smtplib.SMTP(cfg["host"], cfg["port"], timeout=30) as s:
                s.starttls(context=ctx)
                s.login(cfg["user"], cfg["passwd"])
                s.send_message(msg)
    except (smtplib.SMTPException, OSError) as e:
        raise MailError(f"发信失败（{type(e).__name__}）：{e}") from e


if __name__ == "__main__":
    # 自检：只回显 .env 是否读到（不打印密码本身），帮你排查配置，不发任何邮件
    c = _cfg()
    print("📧 SMTP 配置自检（不发信、不显示密码）：")
    print(f"   HOST = {c['host']}  PORT = {c['port']}")
    print(f"   USER = {c['user'] or '（未设置）'}")
    print(f"   PASS = {'已设置' if c['passwd'] else '（未设置）'}")
    print(f"   FROM = {c['from'] or '（默认用 USER）'}")
    if not c["user"] or not c["passwd"]:
        print("\n⚠ 凭据不全，无法发信。请在 .env 补 SMTP_USER 与 SMTP_PASS（Gmail 用应用专用密码）。")
    else:
        print("\n✅ 凭据齐全。把 watchlist.settings.delivery 改为 email、填好 email，--render 即会投递。")
