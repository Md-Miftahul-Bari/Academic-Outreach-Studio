"""Universal SMTP mailer with clean HTML + Plain-Text MIME (fixes mobile '>' quoting bug)."""

from __future__ import annotations

import csv
import html as html_lib
import mimetypes
import random
import re
import smtplib
import ssl
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from typing import Callable


@dataclass
class SmtpSettings:
    host: str = "smtp.qq.com"
    port: int = 465
    security: str = "ssl"  # ssl | starttls
    username: str = ""
    password: str = ""
    display_name: str = ""


def _plain_to_clean_html(plain_body: str) -> str:
    """Converts plain text body into clean responsive HTML with zero '>' quote artifacts."""
    # Strip any accidental leading '>' markers from lines and normalize newlines
    clean_lines = [re.sub(r"^>\s*", "", ln.rstrip()) for ln in plain_body.replace("\r\n", "\n").splitlines()]
    normalized = "\n".join(clean_lines).strip()

    paragraphs = re.split(r"\n{2,}", normalized)
    html_paras: list[str] = []
    url_re = re.compile(r"(https?://[^\s<]+)")

    for p in paragraphs:
        escaped_lines: list[str] = []
        for ln in p.splitlines():
            esc = html_lib.escape(ln)
            esc = url_re.sub(r'<a href="\1" style="color:#1a56db;text-decoration:none;">\1</a>', esc)
            escaped_lines.append(esc)
        inner = "<br>\n".join(escaped_lines)
        html_paras.append(f'<p style="margin:0 0 14px 0;">{inner}</p>')

    body_inner = "\n".join(html_paras)
    return (
        "<!DOCTYPE html>\n"
        "<html>\n"
        '<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1.0"></head>\n'
        '<body style="margin:0;padding:0;background-color:#ffffff;">\n'
        '<div style="font-family:-apple-system,BlinkMacSystemFont,\'Segoe UI\',\'PingFang SC\',\'Microsoft YaHei\',Arial,sans-serif;'
        'font-size:15px;line-height:1.75;color:#222222;max-width:700px;">\n'
        f"{body_inner}\n"
        "</div>\n"
        "</body>\n"
        "</html>"
    )


def build_email_message(
    *,
    from_email: str,
    display_name: str,
    to_email: str,
    subject: str,
    body: str,
    cv_path: Path | None = None,
) -> EmailMessage:
    """Builds multipart/alternative (plain + clean HTML) wrapped in multipart/mixed if CV attached.

    Using clean HTML + base64 UTF-8 transfer prevents mobile email clients (such as QQ Mail App,
    Apple Mail, and Gmail) from rendering '>' quote bars or broken line wraps on phones.
    """
    clean_plain = "\n".join(
        re.sub(r"^>\s*", "", ln.rstrip()) for ln in body.replace("\r\n", "\n").splitlines()
    ).strip()
    clean_html = _plain_to_clean_html(clean_plain)

    msg = EmailMessage()
    if display_name.strip():
        msg["From"] = Address(display_name=display_name.strip(), addr_spec=from_email.strip())
    else:
        msg["From"] = from_email.strip()
    msg["To"] = to_email.strip()
    msg["Subject"] = subject.strip()
    domain = from_email.split("@")[-1].strip() if "@" in from_email else "localhost"
    msg["Message-ID"] = make_msgid(domain=domain)

    # Encode both parts as UTF-8 Base64 to guarantee zero quoted-printable or '>' wrapping artifacts
    msg.set_content(clean_plain, subtype="plain", charset="utf-8", cte="base64")
    msg.add_alternative(clean_html, subtype="html", charset="utf-8", cte="base64")

    if cv_path is not None:
        if not cv_path.is_file() or cv_path.stat().st_size <= 0:
            raise FileNotFoundError(f"CV file not found or empty: {cv_path}")
        mime_type, _ = mimetypes.guess_type(str(cv_path))
        if mime_type and "/" in mime_type:
            maintype, subtype = mime_type.split("/", 1)
        else:
            maintype, subtype = "application", "octet-stream"
        msg.add_attachment(
            cv_path.read_bytes(),
            maintype=maintype,
            subtype=subtype,
            filename=cv_path.name,
        )

    return msg


def send_smtp_message(smtp_cfg: SmtpSettings, msg: EmailMessage) -> None:
    context = ssl.create_default_context()
    # Avoid `with` context manager because QQ Mail often returns (-1, b'\x00\x00\x00') on QUIT
    # after DATA has already succeeded.
    if smtp_cfg.security.lower() == "starttls":
        client = smtplib.SMTP(smtp_cfg.host, int(smtp_cfg.port), timeout=30)
        try:
            client.ehlo()
            client.starttls(context=context)
            client.ehlo()
            client.login(smtp_cfg.username, smtp_cfg.password)
            client.send_message(msg)
        finally:
            try:
                client.quit()
            except Exception:
                pass
            try:
                client.close()
            except Exception:
                pass
    else:
        client = smtplib.SMTP_SSL(smtp_cfg.host, int(smtp_cfg.port), context=context, timeout=30)
        try:
            client.login(smtp_cfg.username, smtp_cfg.password)
            client.send_message(msg)
        finally:
            try:
                client.quit()
            except Exception:
                pass
            try:
                client.close()
            except Exception:
                pass


def load_sent_keys(sent_log_csv: Path) -> set[tuple[str, str]]:
    sent: set[tuple[str, str]] = set()
    if not sent_log_csv.exists():
        return sent
    with sent_log_csv.open("r", encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if (row.get("Result") or "").strip().upper() == "SENT":
                sent.add(((row.get("Index") or "").strip(), (row.get("To_Email") or "").strip().lower()))
    return sent


def append_sent_log(
    sent_log_csv: Path,
    index: str,
    name: str,
    to_email: str,
    result: str,
    error_text: str = "",
) -> None:
    sent_log_csv.parent.mkdir(parents=True, exist_ok=True)
    is_new = (not sent_log_csv.exists()) or (sent_log_csv.stat().st_size == 0)
    encoding = "utf-8-sig" if is_new else "utf-8"
    with sent_log_csv.open("a", encoding=encoding, newline="") as f:
        writer = csv.writer(f)
        if is_new:
            writer.writerow(["Index", "Name", "To_Email", "Result", "Sent_At", "Error"])
        writer.writerow([
            index,
            name,
            to_email,
            result,
            datetime.now().astimezone().isoformat(timespec="seconds"),
            error_text,
        ])


def send_draft_batch(
    *,
    drafts: list[dict[str, str]],
    sent_log_csv: Path,
    smtp_cfg: SmtpSettings,
    cv_path: Path | None,
    mode: str = "dry_run",  # dry_run | test | live
    test_to: str = "",
    test_index: int = 1,
    max_send: int = 20,
    delay_seconds: int = 25,
    dry_run_dir: Path | None = None,
    log_fn: Callable[[str], None] = print,
    stop_event: threading.Event | None = None,
) -> tuple[int, int]:
    if mode == "test":
        target = next((d for d in drafts if str(d.get("Index", "")).strip() == str(test_index)), None)
        if target is None and drafts:
            target = drafts[0]
        if target is None:
            raise ValueError("No drafts available for test send.")
        dest = test_to.strip() or smtp_cfg.username.strip()
        if not dest:
            raise ValueError("Test destination email is required.")
        msg = build_email_message(
            from_email=smtp_cfg.username,
            display_name=smtp_cfg.display_name,
            to_email=dest,
            subject=target["Subject"],
            body=target["Body"],
            cv_path=cv_path,
        )
        log_fn(f"[TEST] Sending draft #{target['Index']} ({target['Name']}) -> {dest}...")
        send_smtp_message(smtp_cfg, msg)
        log_fn("[TEST SENT] Check your phone and desktop inbox to confirm clean formatting and CV attachment.")
        return (1, 0)

    sent_keys = load_sent_keys(sent_log_csv)
    candidates = [
        d for d in drafts
        if (d.get("Status") or "").strip() == "READY"
        and (d.get("To_Email") or "").strip()
        and (str(d.get("Index", "")).strip(), (d.get("To_Email") or "").strip().lower()) not in sent_keys
    ]
    if max_send > 0:
        candidates = candidates[:max_send]

    attach_label = f"{cv_path.name} ({cv_path.stat().st_size} bytes)" if cv_path else "No CV attached"
    log_fn(f"Mode={mode.upper()} | Selected={len(candidates)} unsent READY email(s) | Attachment={attach_label}")

    if mode == "dry_run":
        sample_written = False
        for d in candidates:
            msg = build_email_message(
                from_email=smtp_cfg.username or "sender@example.com",
                display_name=smtp_cfg.display_name,
                to_email=d["To_Email"],
                subject=d["Subject"],
                body=d["Body"],
                cv_path=cv_path,
            )
            if not sample_written and dry_run_dir is not None:
                dry_run_dir.mkdir(parents=True, exist_ok=True)
                sample_file = dry_run_dir / f"sample_row_{d['Index']}.eml"
                sample_file.write_bytes(bytes(msg))
                sample_written = True
                log_fn(f"Saved sample MIME preview to: {sample_file}")
            log_fn(f"[DRY-RUN] #{d['Index']} {d['Name']} -> {d['To_Email']} | Subject: {d['Subject']}")
        log_fn("Dry-Run finished. No live emails were sent.")
        return (len(candidates), 0)

    if mode != "live":
        raise ValueError(f"Unsupported mode: {mode}")

    sent_ok = 0
    failed = 0
    for pos, d in enumerate(candidates):
        if stop_event is not None and stop_event.is_set():
            log_fn("[STOPPED] Batch paused by user.")
            break
        idx_str = str(d["Index"]).strip()
        name = d["Name"].strip()
        to_email = d["To_Email"].strip()
        log_fn(f"[{pos + 1}/{len(candidates)}] Sending #{idx_str} {name} -> {to_email}...")
        try:
            msg = build_email_message(
                from_email=smtp_cfg.username,
                display_name=smtp_cfg.display_name,
                to_email=to_email,
                subject=d["Subject"],
                body=d["Body"],
                cv_path=cv_path,
            )
            send_smtp_message(smtp_cfg, msg)
            append_sent_log(sent_log_csv, idx_str, name, to_email, "SENT", "")
            sent_ok += 1
            log_fn("  -> SENT")
        except Exception as exc:
            err = str(exc)
            append_sent_log(sent_log_csv, idx_str, name, to_email, "FAILED", err)
            failed += 1
            log_fn(f"  -> FAILED: {err}")

        if pos < len(candidates) - 1 and delay_seconds > 0:
            wait_sec = delay_seconds + random.randint(0, 10)
            log_fn(f"  Waiting {wait_sec}s before next send...")
            for _ in range(wait_sec):
                if stop_event is not None and stop_event.is_set():
                    break
                time.sleep(1)

    log_fn(f"Batch complete. Sent={sent_ok}, Failed={failed}. Log: {sent_log_csv}")
    return (sent_ok, failed)
