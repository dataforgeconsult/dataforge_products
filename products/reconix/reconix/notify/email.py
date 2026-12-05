"""End-of-run email to the recon's recipients (summary, alerts, AI report, exception sample)."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from typing import Any, Optional

import markupsafe
from jinja2 import Environment, FileSystemLoader, select_autoescape

from ..config.models import NotificationConfig
from ..settings import Settings, get_settings
from ..templating import render

log = logging.getLogger(__name__)
_TPL = Environment(loader=FileSystemLoader(str(Path(__file__).parent / "templates")),
                   autoescape=select_autoescape(["html"]))


def recipients_for(n: NotificationConfig, status: str, has_alerts: bool) -> list[str]:
    to = list(n.always)
    to += n.on_success if status == "COMPLETED" else n.on_failure
    if has_alerts:
        to += n.on_alert
    seen: list[str] = []
    for r in to:
        if r and r not in seen:
            seen.append(r)
    return seen


def _md_to_html(md: str) -> str:
    """Tiny markdown -> HTML (headings, bullets, bold) for AI reports in email; escapes everything else."""
    import re

    out, in_list = [], False
    for line in md.splitlines():
        esc = str(markupsafe.escape(line))
        esc = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", esc)
        m = re.match(r"^(#{1,4})\s+(.*)", esc)
        if m:
            if in_list:
                out.append("</ul>"); in_list = False
            lvl = min(len(m.group(1)) + 2, 6)
            out.append(f"<h{lvl}>{m.group(2)}</h{lvl}>")
        elif re.match(r"^\s*[-*]\s+", esc):
            if not in_list:
                out.append("<ul>"); in_list = True
            out.append("<li>" + re.sub(r"^\s*[-*]\s+", "", esc) + "</li>")
        else:
            if in_list:
                out.append("</ul>"); in_list = False
            out.append(f"<p>{esc}</p>" if esc.strip() else "")
    if in_list:
        out.append("</ul>")
    return "\n".join(out)


def build_email(summary: dict[str, Any], n: NotificationConfig, ctx: dict[str, Any], alerts: list[dict[str, Any]],
                ai_report: Optional[str], settings: Settings) -> tuple[str, str]:
    status = summary.get("status", "UNKNOWN")
    default_subject = "[Reconix][{{ status }}] {{ recon_name }} - {{ business_date or run_id }}"
    subject = render(n.subject or default_subject, {**ctx, "status": status, "recon_name": summary.get("recon_name"),
                                                    "business_date": summary.get("business_date")})
    html = _TPL.get_template("run_summary.html").render(
        s=summary, alerts=alerts, ai_html=markupsafe.Markup(_md_to_html(ai_report)) if ai_report else None,
        ui_link=f"{settings.ui_base_url.rstrip('/')}/runs/{summary.get('run_id')}" if settings.ui_base_url else None,
    )
    return subject, html


def send_email(to: list[str], subject: str, html: str, cc: Optional[list[str]] = None,
               attachments: Optional[list[tuple[str, bytes, str]]] = None, settings: Optional[Settings] = None) -> bool:
    s = settings or get_settings()
    if not s.smtp_enabled:
        log.info("SMTP disabled; would send '%s' to %s", subject, to)
        return False
    if not to:
        return False
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = s.smtp_from, ", ".join(to), subject
    if cc:
        msg["Cc"] = ", ".join(cc)
    msg.set_content("This email requires an HTML capable client.")
    msg.add_alternative(html, subtype="html")
    for name, data, mime in attachments or []:
        maintype, subtype = mime.split("/", 1)
        msg.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    if s.smtp_ssl:
        server = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, context=ssl.create_default_context(), timeout=60)
    else:
        server = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=60)
        if s.smtp_starttls:
            server.starttls(context=ssl.create_default_context())
    try:
        if s.smtp_username:
            server.login(s.smtp_username, s.smtp_password)
        server.send_message(msg, to_addrs=to + (cc or []))
    finally:
        server.quit()
    log.info("email sent to %s", to)
    return True
