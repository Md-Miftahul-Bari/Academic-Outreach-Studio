# Academic Outreach Studio

A universal, open-source academic outreach tool that takes **any university faculty directory URL**, scrapes teacher names, emails, and research interests across paginated and tabbed pages, tailors individualized Master's/PhD supervision emails to your **uploaded CV** in **any language**, and sends clean mobile-friendly emails with your CV attached.

## Key Features
- **Universal Faculty Scraper**: Paste one or more faculty directory URLs (Chinese or English university sites). Automatically crawls pagination (`下页` / `Next` / `?page=`), optional sibling category tabs (`教授` / `副教授` / `讲师`), handles obfuscated emails like `name(AT)univ.edu`, avoids stale `mailto:` copy-paste traps, and detects policy notices (e.g., `"do not plan to supervise international students"`).
- **Upload Any CV**: Supports `.pdf`, `.docx` (even without external dependencies), and `.txt`/`.md`, plus editable CV text.
- **Multi-Language & Custom Format**:
  - Choose **English**, **Chinese (中文)**, **Bilingual**, **Japanese**, **Korean**, **German**, **French**, **Spanish**, or **any custom language**.
  - Default English opening starts with **`I hope this email finds you well.`** (fully editable).
  - Customize **Subject template**, **Email format/demo**, and placeholders (`{teacher_name}`, `{research_interest}`, `{cv_connection}`, `{learning_gap}`, etc.).
  - Works **without any API key** (Smart Template + CV Keyword Matcher) OR with **AI Smart Tailoring** (Google Gemini, OpenAI, DeepSeek, Local Ollama, or custom OpenAI-compatible API).
- **Clean Mobile HTML + Plain-Text Emails (Fixes `>` Quote Bug)**: Sends proper `multipart/alternative` (`text/plain` + responsive `text/html`) encoded as UTF-8 Base64 with unique `Message-ID`s so mobile apps (QQ Mail App, Gmail, Apple Mail) display clean paragraphs without `>` line prefixes.
- **Safe SMTP Sending**: Works with **QQ Mail**, **Gmail**, **163 Mail**, **Outlook**, or any **Custom SMTP** server. Includes **Dry-Run**, **1-Email Self-Test**, batch throttling with jitter, pause/stop control, and `data/sent_log.csv` duplicate protection.
- **GitHub-Ready Privacy**: `.gitignore` excludes `data/`, uploaded CVs, `.csv` logs, and `.env` secrets so you can safely push the entire folder to GitHub.

---

## Quick Start (VS Code)

1. **Open the folder in VS Code**:
   `File → Open Folder...` → select `academic-outreach-studio`.
2. *(Recommended)* Install optional packages for PDF text extraction and messy-HTML parsing:
   ```bash
   pip install -r requirements.txt
   ```
   *(The app still launches with pure Python 3.8+ standard library if you skip this step.)*
3. **Run `app.py`** (click the `▶` button in VS Code, or run `python app.py`).
   - Your browser will open `http://127.0.0.1:8765`.
   - For terminal-only mode: `python app.py --cli`.

---

## Pushing to GitHub Safely

`.gitignore` already protects your personal CVs (`*.pdf`, `*.docx`), `data/`, `sent_log.csv`, `email_drafts.csv`, and `.env` files.

```bash
git init
git add .
git commit -m "Initial commit: Academic Outreach Studio"
git branch -M main
git remote add origin https://github.com/<your-username>/academic-outreach-studio.git
git push -u origin main
```

---

## Project Structure

```text
academic-outreach-studio/
├── app.py                   # Entry point (Local Web UI + --cli)
├── requirements.txt         # Optional: requests, beautifulsoup4, pypdf, python-docx
├── .gitignore               # Protects data/, CVs, logs, and secrets
├── LICENSE                  # MIT License
├── config/
│   └── defaults.json        # SMTP & language presets
└── src/
    ├── cv_parser.py         # PDF / DOCX / TXT CV parsing
    ├── scraper.py           # Universal multi-page faculty scraper
    ├── personalizer.py      # Multi-language Template + AI personalizer
    ├── mailer.py            # Clean HTML + Plain-Text SMTP sender
    └── web_ui.py            # Local browser dashboard
```
