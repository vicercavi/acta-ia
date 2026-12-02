"""Envío del acta por correo vía SMTP (opcional: SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASS, SMTP_FROM, SMTP_TLS)."""
import os
import smtplib
from email.message import EmailMessage
from html import escape


def configured():
    return bool(os.environ.get("SMTP_HOST"))


def compose(meta, s, url, message="", sender_name=""):
    title = s.get("titulo") or meta.get("title") or "Reunión"
    subject = f"Acta: {title}"
    lines = [message.strip(), ""] if message.strip() else []
    lines += [f"Acta de la reunión «{title}»", "", f"En resumen: {s.get('tldr', '')}", ""]
    if s.get("decisiones"):
        lines.append("Decisiones:")
        lines += [f"  • {d.get('decision', '')}" for d in s["decisiones"][:6]]
        lines.append("")
    if s.get("tareas"):
        lines.append("Tareas:")
        lines += [f"  • {t.get('tarea', '')} — {t.get('responsable', '')} ({t.get('plazo', '')})" for t in s["tareas"][:8]]
        lines.append("")
    lines += [f"Ver el acta completa (con audio por minuto): {url}", "", f"— {sender_name or 'Acta IA'}"]
    text = "\n".join(lines)
    li = lambda xs: "".join(f"<li>{escape(x)}</li>" for x in xs)  # noqa: E731
    html = f"""<div style="font-family:Segoe UI,Arial,sans-serif;max-width:640px;color:#141826">
{f'<p>{escape(message.strip())}</p>' if message.strip() else ''}
<h2 style="margin:0 0 6px">{escape(title)}</h2>
<div style="background:#eef0ff;border-left:4px solid #4f46e5;padding:12px 14px;border-radius:6px;margin:12px 0">
<b style="color:#4f46e5">En resumen</b><br>{escape(s.get('tldr', ''))}</div>
{f"<h3>Decisiones</h3><ul>{li([d.get('decision', '') for d in s['decisiones'][:6]])}</ul>" if s.get('decisiones') else ''}
{f"<h3>Tareas</h3><ul>{li([t.get('tarea', '') + ' — ' + t.get('responsable', '') + ' (' + t.get('plazo', '') + ')' for t in s['tareas'][:8]])}</ul>" if s.get('tareas') else ''}
<p><a href="{escape(url)}" style="display:inline-block;background:#4f46e5;color:#fff;padding:10px 18px;border-radius:8px;text-decoration:none;font-weight:600">Ver acta completa</a></p>
<p style="color:#6b7280;font-size:12px">Enlace privado con token de acceso. Generado por Acta IA.</p></div>"""
    return subject, text, html


def send(to, subject, text, html, reply_to=None):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = os.environ.get("SMTP_FROM") or os.environ.get("SMTP_USER")
    msg["To"] = ", ".join(to)
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(text)
    msg.add_alternative(html, subtype="html")
    host, port = os.environ["SMTP_HOST"], int(os.environ.get("SMTP_PORT", "587"))
    if port == 465:
        srv = smtplib.SMTP_SSL(host, port, timeout=30)
    else:
        srv = smtplib.SMTP(host, port, timeout=30)
        if os.environ.get("SMTP_TLS", "1") != "0":
            srv.starttls()
    with srv:
        if os.environ.get("SMTP_USER"):
            srv.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASS", ""))
        srv.send_message(msg)
