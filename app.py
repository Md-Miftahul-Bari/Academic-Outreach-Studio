#!/usr/bin/env python3
"""Academic Outreach Studio — Universal Faculty Scraper & Personalized Email Sender.

Run directly in VS Code (`python app.py`) to launch the local Web Dashboard,
or pass `--cli` for an interactive terminal workflow.
"""

from __future__ import annotations

import argparse
import getpass
import json
from pathlib import Path

from src.cv_parser import infer_sender_profile, parse_cv_file
from src.mailer import SmtpSettings, send_draft_batch
from src.personalizer import PersonalizationConfig, generate_drafts_for_teachers
from src.scraper import scrape_faculty_urls
from src.web_ui import AppState, run_web_server


ROOT_DIR = Path(__file__).resolve().parent


def run_cli(args: argparse.Namespace) -> None:
    state = AppState(ROOT_DIR)
    defaults = json.loads((ROOT_DIR / "config" / "defaults.json").read_text(encoding="utf-8"))

    # 1. CV upload / text
    cv_raw = args.cv or input("Path to your CV (.pdf/.docx/.txt) [Enter to skip]: ").strip().strip('"')
    cv_path = Path(cv_raw) if cv_raw else None
    cv_text = ""
    if cv_path and cv_path.is_file():
        cv_text, warn = parse_cv_file(cv_path)
        if warn:
            print(f"[Notice] {warn}")
    if not cv_text:
        print("Paste a brief CV summary (or press Enter twice to continue):")
        lines = []
        while True:
            ln = input()
            if not ln:
                break
            lines.append(ln)
        cv_text = "\n".join(lines)

    prof = infer_sender_profile(cv_text)
    sender_name = input(f"Your Name [{prof.get('name') or 'Applicant'}]: ").strip() or prof.get("name") or "Applicant"
    sender_status = input("Current status (e.g. final-year CS undergrad at ...): ").strip()
    degree = input("Target degree [Master's]: ").strip() or "Master's"
    target_year = input("Target year [2027]: ").strip() or "2027"

    # 2. Scrape faculty URLs
    urls_raw = args.url or input("Faculty directory URL(s) (comma-separated): ").strip()
    urls = [u.strip() for u in urls_raw.split(",") if u.strip()]
    recs = scrape_faculty_urls(urls, crawl_tabs=True, progress_cb=print)
    teacher_dicts = [r.to_dict() for r in recs]
    state.save_teachers(teacher_dicts)

    # 3. Customize language, opening, subject & format
    lang = input("Email language [English / Chinese / Bilingual / Custom]: ").strip() or "English"
    preset = defaults["language_presets"].get(lang, defaults["language_presets"]["Custom"])
    opening = input(f"Opening line [{preset['opening']}]: ").strip() or preset["opening"]
    subject_tpl = input(f"Subject template [{preset['subject']}]: ").strip() or preset["subject"]

    cfg = PersonalizationConfig(
        language=lang,
        opening_line=opening,
        subject_template=subject_tpl,
        body_template=preset["template"],
        degree=degree,
        target_year=target_year,
        sender_name=sender_name,
        sender_status=sender_status,
        sender_signature=f"{sender_name}\n{prof.get('email', '')}".strip(),
        cv_text=cv_text,
    )
    drafts = generate_drafts_for_teachers(teacher_dicts, cfg, progress_cb=print)
    state.save_drafts(drafts)

    # 4. Dry-run / Send
    mode = input("Run mode [dry_run / test / live] (default dry_run): ").strip() or "dry_run"
    if mode == "dry_run":
        send_draft_batch(
            drafts=drafts,
            sent_log_csv=state.sent_log_csv,
            smtp_cfg=SmtpSettings(),
            cv_path=cv_path,
            mode="dry_run",
            dry_run_dir=state.dry_run_dir,
            log_fn=print,
        )
        return

    host = input("SMTP Host [smtp.qq.com]: ").strip() or "smtp.qq.com"
    port = int(input("SMTP Port [465]: ").strip() or "465")
    security = input("Security [ssl / starttls] (default ssl): ").strip() or "ssl"
    username = input(f"Sender Email [{prof.get('email', '')}]: ").strip() or prof.get("email", "")
    password = getpass.getpass("SMTP Authorization Code / App Password: ").strip()

    smtp_cfg = SmtpSettings(
        host=host,
        port=port,
        security=security,
        username=username,
        password=password,
        display_name=sender_name,
    )
    test_to = input(f"Test recipient [{username}]: ").strip() or username if mode == "test" else ""
    if mode == "live":
        ok = input("Confirm LIVE batch send? [y/N]: ").strip().lower()
        if ok != "y":
            print("Cancelled.")
            return

    send_draft_batch(
        drafts=drafts,
        sent_log_csv=state.sent_log_csv,
        smtp_cfg=smtp_cfg,
        cv_path=cv_path,
        mode=mode,
        test_to=test_to,
        dry_run_dir=state.dry_run_dir,
        log_fn=print,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Academic Outreach Studio")
    parser.add_argument("--cli", action="store_true", help="Run in interactive terminal mode")
    parser.add_argument("--port", type=int, default=8765, help="Local web server port (default 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    parser.add_argument("--cv", default="", help="Optional CV file path for CLI mode")
    parser.add_argument("--url", default="", help="Optional faculty URL(s) for CLI mode")
    args = parser.parse_args()

    if args.cli:
        run_cli(args)
    else:
        run_web_server(ROOT_DIR, port=args.port, open_browser=not args.no_browser)


if __name__ == "__main__":
    main()
