"""Self-contained local Web UI server using Python's built-in http.server (Python 3.8–3.14+ safe)."""

from __future__ import annotations

import csv
import io
import json
import threading
import urllib.parse
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .cv_parser import infer_sender_profile, parse_cv_file
from .mailer import SmtpSettings, load_sent_keys, send_draft_batch
from .personalizer import PersonalizationConfig, generate_drafts_for_teachers
from .scraper import TeacherRecord, scrape_faculty_urls


class AppState:
    def __init__(self, root_dir: Path) -> None:
        self.root_dir = root_dir
        self.data_dir = root_dir / "data"
        self.upload_dir = self.data_dir / "uploads"
        self.dry_run_dir = self.data_dir / "dry_run_samples"
        self.teachers_csv = self.data_dir / "scraped_teachers.csv"
        self.drafts_csv = self.data_dir / "email_drafts.csv"
        self.sent_log_csv = self.data_dir / "sent_log.csv"
        self.defaults_path = root_dir / "config" / "defaults.json"

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.upload_dir.mkdir(parents=True, exist_ok=True)

        self.lock = threading.Lock()
        self.cv_path: Path | None = None
        self.cv_text: str = ""
        self.teachers: list[dict[str, str]] = self._load_csv(self.teachers_csv)
        self.drafts: list[dict[str, str]] = self._load_csv(self.drafts_csv)
        self.logs: list[str] = []
        self.busy: bool = False
        self.current_task: str = ""
        self.version: int = 1
        self.stop_event = threading.Event()

    def log(self, msg: str) -> None:
        with self.lock:
            self.logs.append(msg)
            if len(self.logs) > 600:
                self.logs = self.logs[-600:]

    def _load_csv(self, path: Path) -> list[dict[str, str]]:
        if not path.is_file():
            return []
        with path.open("r", encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))

    def save_teachers(self, rows: list[dict[str, str]]) -> None:
        self.teachers = rows
        fields = ["index", "name", "title", "email", "alt_email", "research_interest", "bio_snippet", "profile_url", "policy_flag"]
        with self.teachers_csv.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        self.version += 1

    def save_drafts(self, rows: list[dict[str, str]]) -> None:
        self.drafts = rows
        fields = ["Index", "Name", "Title", "To_Email", "Alt_Email", "Research_Interest", "Status", "Note", "Subject", "Body", "Profile_URL"]
        with self.drafts_csv.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        self.version += 1


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Academic Outreach Studio</title>
<style>
  :root {
    --bg: #f4f6f9;
    --card: #ffffff;
    --text: #1e293b;
    --muted: #64748b;
    --border: #dce3ec;
    --primary: #2563eb;
    --primary-hover: #1d4ed8;
    --ok: #15803d;
    --warn: #b45309;
    --danger: #b91c1c;
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", Arial, sans-serif;
    background: var(--bg);
    color: var(--text);
    line-height: 1.5;
  }
  header {
    background: #0f172a;
    color: #fff;
    padding: 16px 24px;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
  }
  header h1 { margin: 0; font-size: 20px; }
  header p { margin: 2px 0 0; color: #94a3b8; font-size: 13px; }
  .container { max-width: 1180px; margin: 20px auto; padding: 0 16px 48px; }
  .tabs {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 16px;
  }
  .tab-btn {
    border: 1px solid var(--border);
    background: var(--card);
    color: var(--text);
    padding: 10px 16px;
    border-radius: 8px;
    cursor: pointer;
    font-weight: 600;
    font-size: 14px;
  }
  .tab-btn.active {
    background: var(--primary);
    color: #fff;
    border-color: var(--primary);
  }
  .panel { display: none; }
  .panel.active { display: block; }
  .card {
    background: var(--card);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 18px 20px;
    margin-bottom: 16px;
    box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  }
  .card h2 { margin: 0 0 12px; font-size: 17px; }
  .grid-2 { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 14px; }
  .grid-3 { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; }
  label { display: block; font-size: 13px; font-weight: 600; margin-bottom: 5px; color: #334155; }
  input[type="text"], input[type="password"], input[type="number"], input[type="email"], select, textarea {
    width: 100%;
    padding: 9px 11px;
    border: 1px solid var(--border);
    border-radius: 7px;
    font-size: 14px;
    font-family: inherit;
    background: #fff;
  }
  textarea { resize: vertical; min-height: 90px; }
  .btn {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    border: 1px solid var(--border);
    background: #fff;
    color: var(--text);
    padding: 9px 15px;
    border-radius: 7px;
    font-size: 14px;
    font-weight: 600;
    cursor: pointer;
    text-decoration: none;
  }
  .btn-primary { background: var(--primary); color: #fff; border-color: var(--primary); }
  .btn-primary:hover { background: var(--primary-hover); }
  .btn-danger { background: var(--danger); color: #fff; border-color: var(--danger); }
  .btn-ok { background: var(--ok); color: #fff; border-color: var(--ok); }
  .btn:disabled { opacity: 0.55; cursor: not-allowed; }
  .row-actions { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-top: 12px; }
  .hint { font-size: 12.5px; color: var(--muted); margin-top: 4px; }
  .badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11.5px;
    font-weight: 600;
  }
  .b-ready { background: #dcfce7; color: #166534; }
  .b-skip { background: #fef3c7; color: #92400e; }
  .b-sent { background: #dbeafe; color: #1e40af; }
  table { width: 100%; border-collapse: collapse; font-size: 13px; }
  th, td { border-bottom: 1px solid var(--border); padding: 8px 10px; text-align: left; vertical-align: top; }
  th { background: #f8fafc; font-weight: 700; position: sticky; top: 0; }
  .table-wrap { max-height: 400px; overflow: auto; border: 1px solid var(--border); border-radius: 8px; }
  .log-box {
    background: #0f172a;
    color: #e2e8f0;
    font-family: Consolas, Monaco, monospace;
    font-size: 12.5px;
    padding: 12px;
    border-radius: 8px;
    height: 220px;
    overflow-y: auto;
    white-space: pre-wrap;
  }
  .split { display: grid; grid-template-columns: 340px 1fr; gap: 16px; }
  @media (max-width: 860px) { .split { grid-template-columns: 1fr; } }
  .draft-item {
    padding: 10px 12px;
    border-bottom: 1px solid var(--border);
    cursor: pointer;
  }
  .draft-item:hover, .draft-item.active { background: #eff6ff; }
  .status-pill { font-size: 12.5px; background: #1e293b; padding: 6px 12px; border-radius: 999px; }
</style>
</head>
<body>
<header>
  <div>
    <h1>Academic Outreach Studio</h1>
    <p>Universal Faculty Scraper + CV Personalizer + Multi-Language HTML Email Sender</p>
  </div>
  <div class="status-pill" id="headerStats">Loading...</div>
</header>

<div class="container">
  <div class="tabs">
    <button class="tab-btn active" onclick="showTab('tab-cv', this)">1. Upload CV &amp; Profile</button>
    <button class="tab-btn" onclick="showTab('tab-scrape', this)">2. Scrape Teachers</button>
    <button class="tab-btn" onclick="showTab('tab-customize', this)">3. Language &amp; Format</button>
    <button class="tab-btn" onclick="showTab('tab-review', this)">4. Review &amp; Edit Drafts</button>
    <button class="tab-btn" onclick="showTab('tab-send', this)">5. Send via SMTP</button>
  </div>

  <!-- TAB 1: CV -->
  <div id="tab-cv" class="panel active">
    <div class="card">
      <h2>Upload Your CV (PDF, DOCX, or TXT)</h2>
      <div class="row-actions">
        <input type="file" id="cvFileInput" accept=".pdf,.docx,.doc,.txt,.md">
        <button class="btn btn-primary" onclick="uploadCv()">Upload &amp; Parse CV</button>
        <span id="cvStatusText" class="hint"></span>
      </div>
      <p class="hint">Your CV stays local inside gitignored <code>data/uploads/</code> and is attached to outgoing emails.</p>
    </div>

    <div class="card">
      <h2>Applicant Profile &amp; CV Content</h2>
      <div class="grid-3">
        <div>
          <label>Your Full Name</label>
          <input type="text" id="senderName" placeholder="e.g. Jane Doe">
        </div>
        <div>
          <label>Target Degree</label>
          <select id="degreeSelect">
            <option value="Master's">Master's</option>
            <option value="PhD">PhD</option>
            <option value="Research Assistant">Research Assistant</option>
            <option value="Postdoc">Postdoc</option>
          </select>
        </div>
        <div>
          <label>Target Enrollment Year</label>
          <input type="text" id="targetYear" value="2027">
        </div>
      </div>
      <div class="grid-2" style="margin-top:12px;">
        <div>
          <label>Current Academic Status</label>
          <input type="text" id="senderStatus" placeholder="e.g. an undergraduate Computer Science student at XYZ University">
        </div>
        <div>
          <label>Email Signature (Multi-line)</label>
          <textarea id="senderSignature" rows="4" placeholder="Name&#10;University / Major&#10;Email / Phone / GitHub"></textarea>
        </div>
      </div>
      <div style="margin-top:12px;">
        <label>Parsed / Pasted CV Text (used to tailor each email to teacher research interests)</label>
        <textarea id="cvText" rows="10" placeholder="Upload a CV above or paste your CV text here..."></textarea>
      </div>
    </div>
  </div>

  <!-- TAB 2: SCRAPE -->
  <div id="tab-scrape" class="panel">
    <div class="card">
      <h2>Scrape Any University Faculty Website</h2>
      <label>Paste Faculty Directory URL(s) — one per line</label>
      <textarea id="seedUrls" rows="3" placeholder="https://ccs.snnu.edu.cn/szdw/jxkyry/js.htm"></textarea>
      <div class="grid-3" style="margin-top:12px;">
        <div>
          <label><input type="checkbox" id="crawlTabs" checked> Also crawl sibling category tabs (e.g. 副教授 / 讲师)</label>
        </div>
        <div>
          <label>Max Directory Pages</label>
          <input type="number" id="maxListPages" value="20" min="1" max="100">
        </div>
        <div>
          <label>Max Teachers (0 = all)</label>
          <input type="number" id="maxTeachers" value="200" min="0" max="1000">
        </div>
      </div>
      <div class="row-actions">
        <button class="btn btn-primary" onclick="startScrape()">Scrape Teachers from URL(s)</button>
        <a class="btn" href="/api/export-teachers" download="scraped_teachers.csv">Download Teachers CSV</a>
        <label class="btn" style="margin:0;">
          Import Existing Teachers CSV
          <input type="file" id="importTeachersInput" accept=".csv" style="display:none" onchange="importTeachersCsv(this)">
        </label>
      </div>
    </div>

    <div class="card">
      <h2>Extracted Teachers (<span id="teacherCount">0</span>)</h2>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>#</th>
              <th>Name</th>
              <th>Title</th>
              <th>Email</th>
              <th>Research Interest</th>
              <th>Flag</th>
            </tr>
          </thead>
          <tbody id="teachersBody"></tbody>
        </table>
      </div>
    </div>
  </div>

  <!-- TAB 3: CUSTOMIZE -->
  <div id="tab-customize" class="panel">
    <div class="card">
      <h2>Language, Opening Line, Subject &amp; Format</h2>
      <div class="grid-2">
        <div>
          <label>Email Language</label>
          <select id="languageSelect" onchange="applyLanguagePreset()">
            <option value="English">English</option>
            <option value="Chinese">Chinese (中文)</option>
            <option value="Bilingual">Bilingual (English + 中文)</option>
            <option value="Japanese">Japanese (日本語)</option>
            <option value="Korean">Korean (한국어)</option>
            <option value="German">German (Deutsch)</option>
            <option value="French">French (Français)</option>
            <option value="Spanish">Spanish (Español)</option>
            <option value="Custom">Other / Custom Language</option>
          </select>
        </div>
        <div id="customLangWrap" style="display:none;">
          <label>Specify Language Name</label>
          <input type="text" id="customLanguage" placeholder="e.g. Arabic, Bengali, Italian...">
        </div>
      </div>

      <div style="margin-top:12px;">
        <label>First Line / Opening Sentence</label>
        <input type="text" id="openingLine" value="I hope this email finds you well.">
      </div>

      <div style="margin-top:12px;">
        <label>Subject Template</label>
        <input type="text" id="subjectTemplate" value="Prospective {degree} Supervision Inquiry ({target_year}) – {research_short}">
        <p class="hint">Placeholders: <code>{teacher_name}</code>, <code>{research_short}</code>, <code>{sender_name}</code>, <code>{degree}</code>, <code>{target_year}</code></p>
      </div>

      <div style="margin-top:12px;">
        <label>Email Body Format / Demo Template</label>
        <textarea id="bodyTemplate" rows="13"></textarea>
        <p class="hint">Placeholders: <code>{opening_line}</code>, <code>{teacher_name}</code>, <code>{teacher_title}</code>, <code>{research_interest}</code>, <code>{bio_connection}</code>, <code>{cv_connection}</code>, <code>{learning_gap}</code>, <code>{sender_signature}</code></p>
      </div>
    </div>

    <div class="card">
      <h2>Personalization Mode</h2>
      <div class="grid-3">
        <div>
          <label>Engine</label>
          <select id="aiProvider" onchange="toggleAiFields()">
            <option value="none">Smart Template + CV Matcher (No API Key)</option>
            <option value="gemini">AI: Google Gemini API</option>
            <option value="openai">AI: OpenAI API</option>
            <option value="deepseek">AI: DeepSeek API</option>
            <option value="ollama">AI: Local Ollama</option>
            <option value="custom">AI: Custom OpenAI-Compatible URL</option>
          </select>
        </div>
        <div id="aiKeyWrap" style="display:none;">
          <label>API Key (held in memory only)</label>
          <input type="password" id="aiApiKey" placeholder="Paste API key">
        </div>
        <div id="aiModelWrap" style="display:none;">
          <label>Model Name (optional)</label>
          <input type="text" id="aiModel" placeholder="e.g. gemini-2.5-flash / gpt-4o-mini">
        </div>
      </div>
      <div id="aiBaseWrap" style="display:none; margin-top:10px;">
        <label>Custom Base URL</label>
        <input type="text" id="aiBaseUrl" placeholder="https://api.example.com/v1">
      </div>
      <p class="hint">For non-English/non-Chinese languages like Japanese, Korean, or German, either select an AI provider above or paste your translated template in Email Body Format.</p>
      <div class="row-actions">
        <button class="btn btn-primary" onclick="generateDrafts()">Generate Personalized Drafts</button>
      </div>
    </div>
  </div>

  <!-- TAB 4: REVIEW -->
  <div id="tab-review" class="panel">
    <div class="card">
      <div class="row-actions" style="margin-top:0; justify-content:space-between;">
        <h2 style="margin:0;">Review &amp; Edit Individual Drafts (<span id="draftCount">0</span>)</h2>
        <div>
          <a class="btn" href="/api/export-drafts" download="email_drafts.csv">Download Drafts CSV</a>
        </div>
      </div>
      <div class="split" style="margin-top:12px;">
        <div class="table-wrap" style="max-height:520px;" id="draftList"></div>
        <div>
          <div class="grid-2">
            <div>
              <label>To Email</label>
              <input type="text" id="editToEmail">
            </div>
            <div>
              <label>Status</label>
              <select id="editStatus">
                <option value="READY">READY</option>
                <option value="SKIP_NO_EMAIL">SKIP_NO_EMAIL</option>
                <option value="SKIP_DO_NOT_SUPERVISE_INTL">SKIP_DO_NOT_SUPERVISE_INTL</option>
                <option value="NEEDS_EMAIL_CHECK">NEEDS_EMAIL_CHECK</option>
                <option value="MANUAL_SKIP">MANUAL_SKIP</option>
              </select>
            </div>
          </div>
          <div style="margin-top:10px;">
            <label>Subject</label>
            <input type="text" id="editSubject">
          </div>
          <div style="margin-top:10px;">
            <label>Email Body</label>
            <textarea id="editBody" rows="15"></textarea>
          </div>
          <div class="row-actions">
            <button class="btn btn-primary" onclick="saveCurrentDraft()">Save Changes to This Draft</button>
            <span id="editNote" class="hint"></span>
          </div>
        </div>
      </div>
    </div>
  </div>

  <!-- TAB 5: SEND -->
  <div id="tab-send" class="panel">
    <div class="card">
      <h2>SMTP Configuration (Any Email Provider)</h2>
      <div class="grid-3">
        <div>
          <label>Provider Preset</label>
          <select id="smtpPreset" onchange="applySmtpPreset()"></select>
        </div>
        <div>
          <label>SMTP Host</label>
          <input type="text" id="smtpHost" value="smtp.qq.com">
        </div>
        <div>
          <label>Port &amp; Security</label>
          <div style="display:flex;gap:8px;">
            <input type="number" id="smtpPort" value="465" style="width:100px;">
            <select id="smtpSecurity">
              <option value="ssl">SSL (465)</option>
              <option value="starttls">STARTTLS (587)</option>
            </select>
          </div>
        </div>
      </div>
      <div class="grid-3" style="margin-top:12px;">
        <div>
          <label>Your Email Address</label>
          <input type="email" id="smtpUser" placeholder="you@qq.com or you@gmail.com">
        </div>
        <div>
          <label>SMTP Auth Code / App Password</label>
          <input type="password" id="smtpPass" placeholder="16-char authorization code / app password">
        </div>
        <div>
          <label>Test Destination Email</label>
          <input type="email" id="testTo" placeholder="Send 1 test email to yourself first">
        </div>
      </div>
      <div class="grid-3" style="margin-top:12px;">
        <div>
          <label>Max Emails Per Batch (0 = all unsent)</label>
          <input type="number" id="maxSend" value="20" min="0">
        </div>
        <div>
          <label>Base Delay Between Sends (seconds)</label>
          <input type="number" id="delaySec" value="25" min="0">
        </div>
        <div>
          <label><input type="checkbox" id="attachCv" checked> Attach Uploaded CV</label>
          <div class="hint" id="attachLabel">No CV uploaded yet</div>
        </div>
      </div>
      <p class="hint">Every email is sent as clean HTML + UTF-8 Base64 plain text (preventing <code>&gt;</code> quote markers on phones) and tracked in <code>data/sent_log.csv</code> so you can pause and resume safely.</p>
      <div class="row-actions">
        <button class="btn" onclick="runSend('dry_run')">1. Run Dry-Run (Safe Preview)</button>
        <button class="btn btn-primary" onclick="runSend('test')">2. Send 1 Test Email to Myself</button>
        <button class="btn btn-ok" onclick="runSend('live')">3. Send Live Batch</button>
        <button class="btn btn-danger" onclick="stopJob()">Stop After Current</button>
      </div>
    </div>
  </div>

  <!-- LIVE LOG -->
  <div class="card">
    <div class="row-actions" style="margin-top:0; justify-content:space-between;">
      <h2 style="margin:0;">Activity Log</h2>
      <span class="hint" id="taskIndicator">Idle</span>
    </div>
    <div class="log-box" id="logBox">Ready. Start at Tab 1 (Upload CV) or Tab 2 (Scrape Teachers).</div>
  </div>
</div>

<script>
let appDefaults = {};
let teachers = [];
let drafts = [];
let sentKeys = new Set();
let selectedDraftIdx = -1;
let appVersion = 0;

function showTab(tabId, btn) {
  document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById(tabId).classList.add('active');
  btn.classList.add('active');
}

async function init() {
  const res = await fetch('/api/state');
  const data = await res.json();
  appDefaults = data.defaults;
  teachers = data.teachers || [];
  drafts = data.drafts || [];
  sentKeys = new Set(data.sent_keys || []);
  appVersion = data.version || 1;

  const smtpSel = document.getElementById('smtpPreset');
  smtpSel.innerHTML = '';
  for (const [k, v] of Object.entries(appDefaults.smtp_presets || {})) {
    const opt = document.createElement('option');
    opt.value = k;
    opt.textContent = v.label;
    smtpSel.appendChild(opt);
  }
  applySmtpPreset();
  applyLanguagePreset();
  renderTeachers();
  renderDrafts();
  updateStatusBanner(data);
  if (data.cv_name) {
    document.getElementById('cvStatusText').textContent = `Loaded: ${data.cv_name}`;
    document.getElementById('attachLabel').textContent = `Will attach: ${data.cv_name}`;
  }
  if (data.cv_text) {
    document.getElementById('cvText').value = data.cv_text;
  }
}

function applySmtpPreset() {
  const key = document.getElementById('smtpPreset').value;
  const p = (appDefaults.smtp_presets || {})[key];
  if (!p) return;
  if (p.host) document.getElementById('smtpHost').value = p.host;
  if (p.port) document.getElementById('smtpPort').value = p.port;
  if (p.security) document.getElementById('smtpSecurity').value = p.security;
}

function applyLanguagePreset() {
  const lang = document.getElementById('languageSelect').value;
  document.getElementById('customLangWrap').style.display = lang === 'Custom' ? 'block' : 'none';
  const presets = appDefaults.language_presets || {};
  const p = presets[lang] || presets['Custom'] || presets['English'];
  if (!p) return;
  document.getElementById('openingLine').value = p.opening;
  document.getElementById('subjectTemplate').value = p.subject;
  document.getElementById('bodyTemplate').value = p.template;
}

function toggleAiFields() {
  const prov = document.getElementById('aiProvider').value;
  document.getElementById('aiKeyWrap').style.display = (prov !== 'none' && prov !== 'ollama') ? 'block' : 'none';
  document.getElementById('aiModelWrap').style.display = prov !== 'none' ? 'block' : 'none';
  document.getElementById('aiBaseWrap').style.display = prov === 'custom' ? 'block' : 'none';
}

async function uploadCv() {
  const inp = document.getElementById('cvFileInput');
  if (!inp.files || !inp.files[0]) { alert('Select a CV file first.'); return; }
  const file = inp.files[0];
  document.getElementById('cvStatusText').textContent = 'Uploading & parsing...';
  const res = await fetch('/api/upload-cv?filename=' + encodeURIComponent(file.name), {
    method: 'POST',
    body: file
  });
  const data = await res.json();
  if (!res.ok) { alert(data.error || 'Upload failed'); return; }
  document.getElementById('cvStatusText').textContent = data.warning ? `Saved (${data.warning})` : `Parsed: ${data.filename}`;
  document.getElementById('attachLabel').textContent = `Will attach: ${data.filename}`;
  if (data.cv_text) document.getElementById('cvText').value = data.cv_text;
  if (data.profile) {
    if (data.profile.name && !document.getElementById('senderName').value) document.getElementById('senderName').value = data.profile.name;
    if (data.profile.email && !document.getElementById('smtpUser').value) {
      document.getElementById('smtpUser').value = data.profile.email;
      document.getElementById('testTo').value = data.profile.email;
    }
    if (!document.getElementById('senderSignature').value) {
      const sigLines = [data.profile.name, data.profile.email, data.profile.phone, data.profile.github, data.profile.orcid ? ('ORCID: ' + data.profile.orcid) : ''].filter(Boolean);
      document.getElementById('senderSignature').value = sigLines.join('\n');
    }
  }
}

async function startScrape() {
  const urls = document.getElementById('seedUrls').value.split('\n').map(s => s.trim()).filter(Boolean);
  if (!urls.length) { alert('Paste at least one faculty directory URL.'); return; }
  const payload = {
    urls,
    crawl_tabs: document.getElementById('crawlTabs').checked,
    max_list_pages: parseInt(document.getElementById('maxListPages').value || '20', 10),
    max_teachers: parseInt(document.getElementById('maxTeachers').value || '200', 10)
  };
  const res = await fetch('/api/scrape', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) });
  const data = await res.json();
  if (!res.ok) alert(data.error || 'Failed to start scraping');
}

async function importTeachersCsv(input) {
  if (!input.files || !input.files[0]) return;
  const text = await input.files[0].text();
  const res = await fetch('/api/import-teachers', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify({ csv_text: text }) });
  const data = await res.json();
  if (!res.ok) { alert(data.error || 'Import failed'); return; }
  teachers = data.teachers || [];
  renderTeachers();
}

function renderTeachers() {
  document.getElementById('teacherCount').textContent = teachers.length;
  const tb = document.getElementById('teachersBody');
  tb.innerHTML = '';
  for (const t of teachers) {
    const tr = document.createElement('tr');
    tr.innerHTML = `<td>${esc(t.index)}</td><td>${esc(t.name)}</td><td>${esc(t.title)}</td><td>${esc(t.email)}</td><td>${esc(t.research_interest)}</td><td>${esc(t.policy_flag)}</td>`;
    tb.appendChild(tr);
  }
}

async function generateDrafts() {
  if (!teachers.length) { alert('Scrape or import teachers first in Tab 2.'); return; }
  const payload = {
    language: document.getElementById('languageSelect').value,
    custom_language: document.getElementById('customLanguage').value,
    opening_line: document.getElementById('openingLine').value,
    subject_template: document.getElementById('subjectTemplate').value,
    body_template: document.getElementById('bodyTemplate').value,
    degree: document.getElementById('degreeSelect').value,
    target_year: document.getElementById('targetYear').value,
    sender_name: document.getElementById('senderName').value,
    sender_status: document.getElementById('senderStatus').value,
    sender_signature: document.getElementById('senderSignature').value,
    cv_text: document.getElementById('cvText').value,
    ai_provider: document.getElementById('aiProvider').value,
    ai_api_key: document.getElementById('aiApiKey').value,
    ai_model: document.getElementById('aiModel').value,
    ai_base_url: document.getElementById('aiBaseUrl').value
  };
  const res = await fetch('/api/generate-drafts', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) });
  const data = await res.json();
  if (!res.ok) alert(data.error || 'Generation failed');
}

function renderDrafts() {
  document.getElementById('draftCount').textContent = drafts.length;
  const list = document.getElementById('draftList');
  list.innerHTML = '';
  drafts.forEach((d, i) => {
    const key = `${d.Index}|${(d.To_Email || '').toLowerCase()}`;
    const isSent = sentKeys.has(key);
    const badgeClass = isSent ? 'b-sent' : (d.Status === 'READY' ? 'b-ready' : 'b-skip');
    const badgeText = isSent ? 'SENT' : d.Status;
    const div = document.createElement('div');
    div.className = 'draft-item' + (i === selectedDraftIdx ? ' active' : '');
    div.innerHTML = `<div style="display:flex;justify-content:space-between;gap:8px;"><strong>#${esc(d.Index)} ${esc(d.Name)}</strong><span class="badge ${badgeClass}">${esc(badgeText)}</span></div><div class="hint">${esc(d.To_Email || '(no email)')}</div>`;
    div.onclick = () => selectDraft(i);
    list.appendChild(div);
  });
  if (drafts.length > 0 && selectedDraftIdx < 0) selectDraft(0);
}

function selectDraft(i) {
  selectedDraftIdx = i;
  const d = drafts[i];
  if (!d) return;
  document.getElementById('editToEmail').value = d.To_Email || '';
  document.getElementById('editStatus').value = d.Status || 'READY';
  document.getElementById('editSubject').value = d.Subject || '';
  document.getElementById('editBody').value = d.Body || '';
  document.getElementById('editNote').textContent = d.Note || '';
  renderDrafts();
}

async function saveCurrentDraft() {
  if (selectedDraftIdx < 0 || !drafts[selectedDraftIdx]) return;
  drafts[selectedDraftIdx].To_Email = document.getElementById('editToEmail').value.trim();
  drafts[selectedDraftIdx].Status = document.getElementById('editStatus').value;
  drafts[selectedDraftIdx].Subject = document.getElementById('editSubject').value;
  drafts[selectedDraftIdx].Body = document.getElementById('editBody').value;
  const res = await fetch('/api/save-draft', {
    method: 'POST',
    headers: {'Content-Type':'application/json'},
    body: JSON.stringify({ index: selectedDraftIdx, draft: drafts[selectedDraftIdx] })
  });
  if (res.ok) {
    renderDrafts();
    document.getElementById('editNote').textContent = 'Saved.';
  }
}

async function runSend(mode) {
  if (!drafts.length) { alert('Generate drafts first in Tab 3.'); return; }
  if (mode === 'live') {
    const readyCount = drafts.filter(d => d.Status === 'READY' && !sentKeys.has(`${d.Index}|${(d.To_Email || '').toLowerCase()}`)).length;
    const maxN = parseInt(document.getElementById('maxSend').value || '20', 10);
    const toSend = maxN > 0 ? Math.min(readyCount, maxN) : readyCount;
    if (!confirm(`Send up to ${toSend} live individual email(s) now?`)) return;
  }
  const payload = {
    mode,
    host: document.getElementById('smtpHost').value.trim(),
    port: parseInt(document.getElementById('smtpPort').value || '465', 10),
    security: document.getElementById('smtpSecurity').value,
    username: document.getElementById('smtpUser').value.trim(),
    password: document.getElementById('smtpPass').value.trim(),
    display_name: document.getElementById('senderName').value.trim(),
    test_to: document.getElementById('testTo').value.trim(),
    max_send: parseInt(document.getElementById('maxSend').value || '20', 10),
    delay_seconds: parseInt(document.getElementById('delaySec').value || '25', 10),
    attach_cv: document.getElementById('attachCv').checked
  };
  const res = await fetch('/api/send', { method: 'POST', headers: {'Content-Type':'application/json'}, body: JSON.stringify(payload) });
  const data = await res.json();
  if (!res.ok) alert(data.error || 'Failed to start send');
}

async function stopJob() {
  await fetch('/api/stop', { method: 'POST' });
}

function updateStatusBanner(data) {
  const readyN = (data.drafts || drafts).filter(d => d.Status === 'READY').length;
  const sentN = (data.sent_keys || []).length;
  document.getElementById('headerStats').textContent = `Teachers: ${(data.teachers || teachers).length} | Drafts: ${(data.drafts || drafts).length} (READY: ${readyN}) | Sent: ${sentN}`;
  document.getElementById('taskIndicator').textContent = data.busy ? `Running: ${data.current_task}` : 'Idle';
}

function esc(s) {
  return String(s || '').replace(/[&<>"']/g, m => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[m]));
}

setInterval(async () => {
  try {
    const res = await fetch('/api/poll');
    if (!res.ok) return;
    const data = await res.json();
    const box = document.getElementById('logBox');
    if (data.logs && data.logs.length) {
      const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
      box.textContent = data.logs.join('\n');
      if (atBottom) box.scrollTop = box.scrollHeight;
    }
    if (data.version !== appVersion || data.teachers_count !== teachers.length || data.drafts_count !== drafts.length || data.sent_count !== sentKeys.size) {
      const st = await (await fetch('/api/state')).json();
      teachers = st.teachers || [];
      drafts = st.drafts || [];
      sentKeys = new Set(st.sent_keys || []);
      appVersion = st.version || appVersion;
      renderTeachers();
      renderDrafts();
      updateStatusBanner(st);
    } else {
      document.getElementById('taskIndicator').textContent = data.busy ? `Running: ${data.current_task}` : 'Idle';
    }
  } catch (_) {}
}, 1500);

init();
</script>
</body>
</html>
"""


def make_handler(state: AppState):
    class OutreachHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, obj: Any) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/":
                body = HTML_PAGE.encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/state":
                defaults = json.loads(state.defaults_path.read_text(encoding="utf-8"))
                sent = sorted(f"{idx}|{em}" for idx, em in load_sent_keys(state.sent_log_csv))
                self._send_json(HTTPStatus.OK, {
                    "defaults": defaults,
                    "teachers": state.teachers,
                    "drafts": state.drafts,
                    "sent_keys": sent,
                    "cv_name": state.cv_path.name if state.cv_path else "",
                    "cv_text": state.cv_text,
                    "busy": state.busy,
                    "current_task": state.current_task,
                    "version": state.version,
                })
                return

            if parsed.path == "/api/poll":
                sent = load_sent_keys(state.sent_log_csv)
                self._send_json(HTTPStatus.OK, {
                    "logs": state.logs,
                    "busy": state.busy,
                    "current_task": state.current_task,
                    "version": state.version,
                    "teachers_count": len(state.teachers),
                    "drafts_count": len(state.drafts),
                    "sent_count": len(sent),
                })
                return

            if parsed.path == "/api/export-teachers":
                raw = state.teachers_csv.read_bytes() if state.teachers_csv.is_file() else b""
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="scraped_teachers.csv"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            if parsed.path == "/api/export-drafts":
                raw = state.drafts_csv.read_bytes() if state.drafts_csv.is_file() else b""
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="email_drafts.csv"')
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return

            self.send_error(HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)

            if parsed.path == "/api/upload-cv":
                qs = urllib.parse.parse_qs(parsed.query)
                raw_name = qs.get("filename", ["uploaded_cv.pdf"])[0]
                safe_name = Path(raw_name).name or "uploaded_cv.pdf"
                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty file upload."})
                    return
                data = self.rfile.read(length)
                dest = state.upload_dir / safe_name
                dest.write_bytes(data)
                state.cv_path = dest
                text, warn = parse_cv_file(dest)
                if text:
                    state.cv_text = text
                profile = infer_sender_profile(state.cv_text) if state.cv_text else {}
                state.log(f"Uploaded CV: {safe_name} ({len(data)} bytes)" + (f" | {warn}" if warn else ""))
                self._send_json(HTTPStatus.OK, {
                    "filename": safe_name,
                    "cv_text": state.cv_text,
                    "warning": warn,
                    "profile": profile,
                })
                return

            if parsed.path == "/api/import-teachers":
                body = self._read_json()
                csv_text = body.get("csv_text", "")
                if not csv_text.strip():
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Empty CSV."})
                    return
                reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
                rows: list[dict[str, str]] = []
                for idx, r in enumerate(reader, start=1):
                    rows.append({
                        "index": str(idx),
                        "name": (r.get("Name") or r.get("name") or "").strip(),
                        "title": (r.get("Title") or r.get("title") or "").strip(),
                        "email": (r.get("Email") or r.get("email") or r.get("To_Email") or "").strip(),
                        "alt_email": (r.get("Alt_Email") or r.get("alt_email") or "").strip(),
                        "research_interest": (r.get("Research_Interest") or r.get("research_interest") or "").strip(),
                        "bio_snippet": (r.get("Bio_Snippet") or r.get("bio_snippet") or "").strip(),
                        "profile_url": (r.get("Profile_URL") or r.get("profile_url") or "").strip(),
                        "policy_flag": (r.get("Policy_Flag") or r.get("policy_flag") or "").strip(),
                    })
                state.save_teachers(rows)
                state.log(f"Imported {len(rows)} teacher(s) from CSV.")
                self._send_json(HTTPStatus.OK, {"teachers": rows})
                return

            if parsed.path == "/api/save-draft":
                body = self._read_json()
                idx = int(body.get("index", -1))
                draft = body.get("draft", {})
                if 0 <= idx < len(state.drafts):
                    state.drafts[idx].update(draft)
                    state.save_drafts(state.drafts)
                    self._send_json(HTTPStatus.OK, {"ok": True})
                else:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid draft index."})
                return

            if parsed.path == "/api/stop":
                state.stop_event.set()
                state.log("Stop signal sent. Finishing current item...")
                self._send_json(HTTPStatus.OK, {"ok": True})
                return

            if state.busy:
                self._send_json(HTTPStatus.CONFLICT, {"error": f"Busy with task: {state.current_task}"})
                return

            if parsed.path == "/api/scrape":
                body = self._read_json()
                urls = body.get("urls", [])
                crawl_tabs = bool(body.get("crawl_tabs", True))
                max_pages = int(body.get("max_list_pages", 20))
                max_teachers = int(body.get("max_teachers", 200))

                def job() -> None:
                    state.busy = True
                    state.current_task = "Scraping faculty pages"
                    try:
                        recs: list[TeacherRecord] = scrape_faculty_urls(
                            seed_urls=urls,
                            crawl_tabs=crawl_tabs,
                            max_list_pages=max_pages,
                            max_teachers=max_teachers,
                            progress_cb=state.log,
                        )
                        state.save_teachers([r.to_dict() for r in recs])
                    except Exception as exc:
                        state.log(f"[ERROR] Scrape failed: {exc}")
                    finally:
                        state.busy = False
                        state.current_task = ""

                threading.Thread(target=job, daemon=True).start()
                self._send_json(HTTPStatus.ACCEPTED, {"started": True})
                return

            if parsed.path == "/api/generate-drafts":
                body = self._read_json()
                state.cv_text = body.get("cv_text", "") or state.cv_text
                cfg = PersonalizationConfig(
                    language=body.get("language", "English"),
                    custom_language=body.get("custom_language", ""),
                    opening_line=body.get("opening_line", "I hope this email finds you well."),
                    subject_template=body.get("subject_template", ""),
                    body_template=body.get("body_template", ""),
                    degree=body.get("degree", "Master's"),
                    target_year=body.get("target_year", "2027"),
                    sender_name=body.get("sender_name", ""),
                    sender_status=body.get("sender_status", ""),
                    sender_signature=body.get("sender_signature", ""),
                    cv_text=state.cv_text,
                    ai_provider=body.get("ai_provider", "none"),
                    ai_api_key=body.get("ai_api_key", ""),
                    ai_model=body.get("ai_model", ""),
                    ai_base_url=body.get("ai_base_url", ""),
                )

                def job() -> None:
                    state.busy = True
                    state.current_task = "Generating personalized drafts"
                    try:
                        drafts = generate_drafts_for_teachers(state.teachers, cfg, progress_cb=state.log)
                        state.save_drafts(drafts)
                    except Exception as exc:
                        state.log(f"[ERROR] Draft generation failed: {exc}")
                    finally:
                        state.busy = False
                        state.current_task = ""

                threading.Thread(target=job, daemon=True).start()
                self._send_json(HTTPStatus.ACCEPTED, {"started": True})
                return

            if parsed.path == "/api/send":
                body = self._read_json()
                mode = body.get("mode", "dry_run")
                attach_cv = bool(body.get("attach_cv", True))
                cv_to_send = state.cv_path if (attach_cv and state.cv_path and state.cv_path.is_file()) else None
                if mode in {"test", "live"} and (not body.get("username") or not body.get("password")):
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Email address and SMTP authorization code / password are required."})
                    return

                smtp_cfg = SmtpSettings(
                    host=body.get("host", "smtp.qq.com"),
                    port=int(body.get("port", 465)),
                    security=body.get("security", "ssl"),
                    username=body.get("username", ""),
                    password=body.get("password", ""),
                    display_name=body.get("display_name", ""),
                )
                state.stop_event.clear()

                def job() -> None:
                    state.busy = True
                    state.current_task = f"Sending ({mode})"
                    try:
                        send_draft_batch(
                            drafts=state.drafts,
                            sent_log_csv=state.sent_log_csv,
                            smtp_cfg=smtp_cfg,
                            cv_path=cv_to_send,
                            mode=mode,
                            test_to=body.get("test_to", ""),
                            max_send=int(body.get("max_send", 20)),
                            delay_seconds=int(body.get("delay_seconds", 25)),
                            dry_run_dir=state.dry_run_dir,
                            log_fn=state.log,
                            stop_event=state.stop_event,
                        )
                    except Exception as exc:
                        state.log(f"[ERROR] Send failed: {exc}")
                    finally:
                        state.busy = False
                        state.current_task = ""

                threading.Thread(target=job, daemon=True).start()
                self._send_json(HTTPStatus.ACCEPTED, {"started": True})
                return

            self.send_error(HTTPStatus.NOT_FOUND)

    return OutreachHandler


def run_web_server(root_dir: Path, port: int = 8765, open_browser: bool = True) -> None:
    state = AppState(root_dir)
    server = ThreadingHTTPServer(("127.0.0.1", port), make_handler(state))
    url = f"http://127.0.0.1:{port}"
    print(f"Academic Outreach Studio running at {url}")
    print("Press Ctrl+C in this terminal to stop.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down...")
    finally:
        server.server_close()
