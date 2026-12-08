"""
ZeroGPU Transactional Email Service (/backend/app/services/email_service.py)
- Primary: Resend HTTP API (RESEND_API_KEY)
- Fallback 1: Standard SMTP / STARTTLS (SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS)
- Fallback 2: Graceful local-dev stdout logger + /tmp/zerogpu_last_*.html
"""

from __future__ import annotations

import html
import smtplib
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

import httpx

from ..config import settings

WELCOME_SUBJECT = "Welcome to ZeroGPU Pro! Your $0 Subscription is Active"
RESET_SUBJECT = "ZeroGPU — Reset Your Workspace Password (30-Minute Link)"


def _dispatch_html_email(
    *,
    to_email: str,
    subject: str,
    html_body: str,
    dev_preview_path: str,
    log_label: str,
) -> dict:
    reply_to = settings.FOUNDER_REPLY_EMAIL or "zerogpu@gmail.com"
    sender = settings.EMAIL_FROM or f"ZeroGPU <{reply_to}>"

    # 1. Resend API
    resend_key = settings.RESEND_API_KEY.strip()
    if resend_key:
        try:
            resp = httpx.post(
                "https://api.resend.com/emails",
                headers={
                    "Authorization": f"Bearer {resend_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "from": sender,
                    "to": [to_email],
                    "reply_to": reply_to,
                    "subject": subject,
                    "html": html_body,
                },
                timeout=10.0,
            )
            if resp.status_code in (200, 201, 202):
                return {"sent": True, "transport": "resend", "subject": subject}
        except Exception as exc:
            print(f"[ZeroGPU Email] Resend error, falling back: {exc}", flush=True)

    # 2. Standard SMTP Fallback
    smtp_host = settings.SMTP_HOST.strip()
    smtp_user = settings.SMTP_USER.strip()
    smtp_pass = settings.SMTP_PASS.strip()
    if smtp_host and smtp_user and smtp_pass:
        try:
            msg = MIMEMultipart("alternative")
            msg["Subject"] = subject
            msg["From"] = sender
            msg["To"] = to_email
            msg["Reply-To"] = reply_to
            msg.attach(MIMEText(html_body, "html", "utf-8"))

            with smtplib.SMTP(smtp_host, int(settings.SMTP_PORT or 587), timeout=10) as server:
                server.ehlo()
                server.starttls()
                server.login(smtp_user, smtp_pass)
                server.sendmail(sender, [to_email], msg.as_string())
            return {"sent": True, "transport": "smtp", "subject": subject}
        except Exception as exc:
            print(f"[ZeroGPU Email] SMTP error, falling back to stdout log: {exc}", flush=True)

    # 3. Graceful Local-Dev Stdout Fallback
    try:
        Path(dev_preview_path).write_text(html_body, encoding="utf-8")
    except Exception:
        pass

    print(
        f"\n[{log_label} — Dev Stdout]\n"
        f"To: {to_email}\n"
        f"Reply-To: {reply_to}\n"
        f"Subject: {subject}\n"
        f"HTML Preview saved to {dev_preview_path} ({len(html_body)} bytes)\n",
        flush=True,
    )
    return {"sent": True, "transport": "stdout_dev", "subject": subject}


def render_welcome_email_html(
    *,
    full_name: str,
    credits: int = 25,
    dashboard_url: str = "http://localhost:7860/dashboard/",
) -> str:
    safe_name = html.escape(full_name.strip() or "Builder")
    safe_url = html.escape(dashboard_url, quote=True)
    founder_email = html.escape(settings.FOUNDER_REPLY_EMAIL or "zerogpu@gmail.com")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{WELCOME_SUBJECT}</title>
</head>
<body style="margin:0;padding:24px;background-color:#F8FAFC;color:#1D1D1F;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;margin:0 auto;background-color:#FFFFFF;border:1px solid #E2E8F0;border-radius:8px;">
    <tr>
      <td style="padding:28px 28px 20px 28px;border-bottom:1px solid #E2E8F0;">
        <div style="font-size:18px;font-weight:700;color:#1D1D1F;letter-spacing:-0.02em;">ZeroGPU</div>
      </td>
    </tr>
    <tr>
      <td style="padding:28px;">
        <h1 style="margin:0 0 14px 0;font-size:20px;font-weight:600;color:#1D1D1F;">
          Hi {safe_name}, your $0 Pro Trial is active.
        </h1>
        <p style="margin:0 0 16px 0;font-size:14px;line-height:1.6;color:#475569;">
          Your <strong>First Subscription ($0.00 Early Access Plan)</strong> is now unlocked with
          <strong>{credits} Pure-CPU Compute Credits</strong> — no credit card required.
        </p>

        <div style="margin:0 0 22px 0;padding:14px 16px;background-color:#F8FAFC;border:1px solid #E2E8F0;border-radius:6px;font-size:13px;color:#1D1D1F;">
          <div><strong>Plan:</strong> ZeroGPU Pro Plan ($0.00 First Month)</div>
          <div style="margin-top:4px;"><strong>Compute Balance:</strong> {credits} Pure-CPU Credits (IQ2_XS · IQ3_XXS · IQ1_S · Q4_K_M)</div>
        </div>

        <div style="margin:0 0 24px 0;">
          <a href="{safe_url}" style="display:inline-block;padding:11px 20px;background-color:#1D1D1F;color:#FFFFFF;text-decoration:none;font-size:14px;font-weight:600;border-radius:6px;">
            Open ZeroGPU Dashboard
          </a>
        </div>

        <hr style="border:none;border-top:1px solid #E2E8F0;margin:24px 0;" />

        <p style="margin:0 0 10px 0;font-size:13px;line-height:1.6;color:#475569;">
          <strong>A quick note from the founder:</strong> Thank you for testing pure-CPU model compression and inference on ZeroGPU. Reply directly to this email anytime with feedback, benchmarks, or if you need additional compute credits for your workload.
        </p>
        <p style="margin:0;font-size:13px;color:#1D1D1F;font-weight:600;">
          — Founder, ZeroGPU (<a href="mailto:{founder_email}" style="color:#1D1D1F;text-decoration:none;">{founder_email}</a>)
        </p>
      </td>
    </tr>
  </table>
</body>
</html>"""


def send_pro_trial_welcome_email(
    *,
    to_email: str,
    full_name: str,
    credits: int = 25,
    base_url: str = "http://localhost:7860",
) -> dict:
    dashboard_url = f"{base_url.rstrip('/')}/dashboard/"
    html_body = render_welcome_email_html(
        full_name=full_name,
        credits=credits,
        dashboard_url=dashboard_url,
    )
    return _dispatch_html_email(
        to_email=to_email,
        subject=WELCOME_SUBJECT,
        html_body=html_body,
        dev_preview_path="/tmp/zerogpu_last_welcome_email.html",
        log_label="ZeroGPU Welcome Email",
    )


def render_password_reset_email_html(
    *,
    full_name: str,
    reset_url: str,
) -> str:
    safe_name = html.escape((full_name or "").strip() or "Builder")
    safe_url = html.escape(reset_url, quote=True)
    founder_email = html.escape(settings.FOUNDER_REPLY_EMAIL or "zerogpu@gmail.com")

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{RESET_SUBJECT}</title>
</head>
<body style="margin:0;padding:24px;background-color:#F8FAFC;color:#1D1D1F;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" style="max-width:560px;margin:0 auto;background-color:#FFFFFF;border:1px solid #E2E8F0;border-radius:8px;">
    <tr>
      <td style="padding:28px 28px 20px 28px;border-bottom:1px solid #E2E8F0;">
        <div style="font-size:18px;font-weight:700;color:#1D1D1F;letter-spacing:-0.02em;">ZeroGPU</div>
      </td>
    </tr>
    <tr>
      <td style="padding:28px;">
        <h1 style="margin:0 0 14px 0;font-size:20px;font-weight:600;color:#1D1D1F;">
          Reset your ZeroGPU password
        </h1>
        <p style="margin:0 0 18px 0;font-size:14px;line-height:1.6;color:#475569;">
          Hi {safe_name}, a password reset was requested for your ZeroGPU pure-CPU workspace. This single-use link expires in <strong>30 minutes</strong>.
        </p>
        <div style="margin:0 0 22px 0;">
          <a href="{safe_url}" style="display:inline-block;padding:11px 20px;background-color:#1D1D1F;color:#FFFFFF;text-decoration:none;font-size:14px;font-weight:600;border-radius:6px;">
            Reset Workspace Password
          </a>
        </div>
        <p style="margin:0;font-size:12px;line-height:1.6;color:#64748B;">
          If you did not request this reset, you can safely ignore this message. Support: {founder_email}
        </p>
      </td>
    </tr>
  </table>
</body>
</html>"""


def send_password_reset_email(
    *,
    to_email: str,
    full_name: str | None,
    reset_url: str,
) -> dict:
    html_body = render_password_reset_email_html(
        full_name=full_name or "Builder",
        reset_url=reset_url,
    )
    return _dispatch_html_email(
        to_email=to_email,
        subject=RESET_SUBJECT,
        html_body=html_body,
        dev_preview_path="/tmp/zerogpu_last_reset_email.html",
        log_label="ZeroGPU Password Reset Email",
    )


def send_ticket_reply_email(
    *,
    to_email: str,
    full_name: str | None,
    reply_message: str,
    granted_credits: int = 0,
) -> dict:
    safe_name = html.escape((full_name or "").strip() or "Builder")
    safe_reply = html.escape(reply_message.strip())
    founder_email = html.escape(settings.FOUNDER_REPLY_EMAIL or "zerogpu@gmail.com")
    credit_note = (
        f"<p style='margin:0 0 14px 0;font-size:14px;color:#1D1D1F;'><strong>+{granted_credits} Pure-CPU Compute Credits</strong> have been added to your workspace.</p>"
        if granted_credits > 0
        else ""
    )
    html_body = f"""<!DOCTYPE html>
<html lang="en"><body style="margin:0;padding:24px;background-color:#F8FAFC;color:#1D1D1F;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;">
  <div style="max-width:560px;margin:0 auto;background:#FFFFFF;border:1px solid #E2E8F0;border-radius:8px;padding:28px;">
    <div style="font-size:18px;font-weight:700;margin-bottom:16px;">ZeroGPU Support</div>
    <p style="margin:0 0 14px 0;font-size:14px;">Hi {safe_name},</p>
    {credit_note}
    <p style="margin:0 0 18px 0;font-size:14px;line-height:1.6;color:#475569;">{safe_reply}</p>
    <p style="margin:0;font-size:13px;font-weight:600;">— ZeroGPU Team ({founder_email})</p>
  </div>
</body></html>"""
    return _dispatch_html_email(
        to_email=to_email,
        subject="ZeroGPU — Update on Your Compute Credit Request",
        html_body=html_body,
        dev_preview_path="/tmp/zerogpu_last_ticket_reply.html",
        log_label="ZeroGPU Ticket Reply Email",
    )
