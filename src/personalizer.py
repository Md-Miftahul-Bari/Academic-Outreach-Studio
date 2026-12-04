"""Multi-language email personalizer supporting Smart Template + CV Matching and optional AI API."""

from __future__ import annotations

import json
import re
import ssl
import urllib.request
from dataclasses import dataclass
from typing import Callable


DEGREE_ZH_MAP = {
    "Master's": "硕士研究生",
    "PhD": "博士研究生",
    "Research Assistant": "科研助理/访问学生",
    "Postdoc": "博士后",
}

DOMAIN_RULES = [
    {
        "name": "cv_medical",
        "keywords": ["vision", "image", "medical", "pathology", "mri", "x-ray", "yolo", "detection", "segmentation", "visual", "视觉", "图像", "医学", "病理", "遥感", "目标检测", "视频", "影像"],
        "gap_en": "advanced computer vision architectures and domain-specific visual modeling",
        "gap_zh": "高阶计算机视觉模型与领域视觉特征建模",
    },
    {
        "name": "nlp_mm_graph",
        "keywords": ["nlp", "language", "multimodal", "retrieval", "graph", "knowledge", "llm", "question", "social", "mining", "自然语言", "视觉语言", "跨模态", "检索", "图", "知识", "数据挖掘", "推荐", "社交"],
        "gap_en": "multimodal representation learning, graph algorithms, and large-scale retrieval",
        "gap_zh": "跨模态表示学习、图算法理论与智能信息检索",
    },
    {
        "name": "security_crypto",
        "keywords": ["security", "cryptography", "privacy", "blockchain", "encryption", "network security", "密码", "安全", "隐私", "区块链", "密文", "信任"],
        "gap_en": "modern cryptographic protocols, provable security, and privacy-preserving computation",
        "gap_zh": "现代密码学基础、可证明安全性理论与隐私保护计算",
    },
    {
        "name": "edu_hci",
        "keywords": ["education", "learning", "teaching", "hci", "knowledge tracing", "智慧教育", "教育", "教学", "知识追踪", "人机交互", "电子学习"],
        "gap_en": "educational data modeling, intelligent tutoring systems, and human-centered computing",
        "gap_zh": "教育数据建模、智能教学系统与以人为本的计算技术",
    },
    {
        "name": "iot_systems",
        "keywords": ["iot", "wireless", "edge", "cloud", "system", "compiler", "software", "optimization", "物联网", "无线", "边缘", "云计算", "系统", "编译", "软件", "优化", "调度", "车联网"],
        "gap_en": "distributed systems optimization, edge intelligence, and formal software analysis",
        "gap_zh": "分布式系统优化、边缘智能协同与高可靠软件架构",
    },
    {
        "name": "theory_quantum",
        "keywords": ["quantum", "fuzzy", "logic", "symbolic", "formal", "complexity", "pde", "量子", "模糊", "逻辑", "符号计算", "形式化", "偏微分", "非经典"],
        "gap_en": "rigorous mathematical foundations, formal reasoning, and theoretical modeling",
        "gap_zh": "严谨的数理基础、形式化推理与理论计算模型",
    },
]


@dataclass
class PersonalizationConfig:
    language: str = "English"
    custom_language: str = ""
    opening_line: str = "I hope this email finds you well."
    subject_template: str = "Prospective {degree} Supervision Inquiry ({target_year}) – {research_short}"
    body_template: str = ""
    degree: str = "Master's"
    target_year: str = "2027"
    sender_name: str = ""
    sender_status: str = ""
    sender_signature: str = ""
    cv_text: str = ""
    ai_provider: str = "none"  # none | gemini | openai | deepseek | ollama | custom
    ai_api_key: str = ""
    ai_model: str = ""
    ai_base_url: str = ""


def _extract_cv_bullets(cv_text: str) -> list[str]:
    """Splits CV into meaningful sentences/bullets for matching against teacher topics."""
    lines = [re.sub(r"^[•·\-\*]+\s*", "", ln.strip()) for ln in cv_text.splitlines()]
    chunks: list[str] = []
    for ln in lines:
        if len(ln) >= 18 and "@" not in ln and not ln.lower().startswith(("http", "phone", "tel", "wechat", "邮箱", "电话", "微信")):
            chunks.append(ln)
    return chunks


def _match_cv_to_teacher(cv_text: str, research_interest: str, bio_snippet: str, language: str) -> tuple[str, str]:
    """Returns (cv_connection_paragraph, learning_gap_phrase) using CV text + teacher research."""
    teacher_blob = f"{research_interest} {bio_snippet}".lower()
    bullets = _extract_cv_bullets(cv_text)

    # Extract meaningful tokens from teacher's research/bio for overlap scoring
    tokens = set(re.findall(r"[a-z]{3,}|[\u4e00-\u9fff]{2,4}", teacher_blob))
    scored: list[tuple[int, str]] = []
    for b in bullets:
        bl = b.lower()
        score = sum(1 for tk in tokens if tk in bl)
        # Boost research/project/publication/award lines
        if any(k in bl for k in ["paper", "published", "submitted", "project", "research", "deep learning", "award", "论文", "研究", "项目", "获奖", "发表", "投稿", "实验", "开发"]):
            score += 2
        if score > 0:
            scored.append((score, b))

    scored.sort(key=lambda x: x[0], reverse=True)
    top_highlights = [b for _, b in scored[:3]]
    if not top_highlights and bullets:
        top_highlights = bullets[:2]

    # Pick domain rule for learning_gap
    matched_domain = None
    best_dom_score = 0
    for dom in DOMAIN_RULES:
        s = sum(1 for kw in dom["keywords"] if kw in teacher_blob)
        if s > best_dom_score:
            best_dom_score = s
            matched_domain = dom

    is_zh = language.lower().startswith("chinese") or language == "中文"
    if matched_domain:
        gap = matched_domain["gap_zh"] if is_zh else matched_domain["gap_en"]
    else:
        ri_clean = research_interest.strip("。.,;； ") or ("your research field" if not is_zh else "相关研究领域")
        gap = ri_clean

    if is_zh:
        if top_highlights:
            joined = "；".join(h.rstrip("。.;；") for h in top_highlights)
            cv_conn = f"结合我的个人简历，我在本科阶段积累了以下与您方向相关的实践与科研经历：{joined}。这些训练让我具备了扎实的编程实现与规范科研基础。"
        else:
            cv_conn = "我在本科阶段打下了扎实的计算机科学、编程开发与科研训练基础（详情见随信附上的个人简历）。"
    else:
        if top_highlights:
            joined = "; ".join(h.rstrip(". ") for h in top_highlights)
            cv_conn = (
                f"In my previous academic and project work, I gained relevant hands-on experience including: {joined}. "
                "These experiences strengthened my programming, data analysis, and research workflow skills."
            )
        else:
            cv_conn = (
                "Through my undergraduate coursework and technical projects (detailed in my attached CV), "
                "I have built a solid foundation in programming, problem solving, and research methods."
            )

    return cv_conn, gap


def _shorten_research(ri: str, limit: int = 38) -> str:
    s = re.sub(r"\s+", " ", (ri or "").strip()).strip("。.,;； ")
    if not s:
        return "Research Collaboration"
    parts = re.split(r"[、,，;；/]+", s)
    short = ", ".join(p.strip() for p in parts[:2] if p.strip())
    if len(short) > limit:
        short = short[:limit].rstrip(" ,") + "..."
    return short or s[:limit]


def _render_template_locally(teacher: dict[str, str], cfg: PersonalizationConfig) -> tuple[str, str]:
    name = (teacher.get("name") or "Professor").strip()
    title = (teacher.get("title") or "").strip()
    ri = (teacher.get("research_interest") or "").strip()
    bio = (teacher.get("bio_snippet") or "").strip()
    lang = cfg.custom_language.strip() if cfg.language == "Custom" and cfg.custom_language.strip() else cfg.language
    is_zh = lang.lower().startswith("chinese") or lang == "中文"

    ri_display = ri if ri else ("您的研究领域" if is_zh else "your research area")
    ri_short = _shorten_research(ri_display)

    if is_zh:
        bio_conn = "这与我本科阶段的科研积累和未来学术规划具有很好的契合点。"
    else:
        bio_conn = "It aligns closely with my academic background and long-term research goals."

    cv_conn, gap = _match_cv_to_teacher(cfg.cv_text, ri_display, bio, lang)

    degree_zh = DEGREE_ZH_MAP.get(cfg.degree, "硕士研究生")
    sender_name = cfg.sender_name.strip() or "Applicant"
    sender_status = cfg.sender_status.strip() or "an undergraduate Computer Science student"
    sender_status_zh = cfg.sender_status.strip() or "一名计算机科学专业本科生"
    signature = cfg.sender_signature.strip() or sender_name

    vars_map = {
        "teacher_name": name,
        "teacher_title": title,
        "opening_line": cfg.opening_line.strip() or "I hope this email finds you well.",
        "research_interest": ri_display,
        "research_short": ri_short,
        "bio_connection": bio_conn,
        "cv_connection": cv_conn,
        "learning_gap": gap,
        "sender_name": sender_name,
        "sender_status": sender_status,
        "sender_status_zh": sender_status_zh,
        "degree": cfg.degree,
        "degree_zh": degree_zh,
        "target_year": cfg.target_year.strip() or "2027",
        "sender_signature": signature,
    }

    def safe_format(tpl: str) -> str:
        out = tpl
        for k, v in vars_map.items():
            out = out.replace("{" + k + "}", v)
        return out

    subject = safe_format(cfg.subject_template).strip()
    body = safe_format(cfg.body_template).strip()
    # Normalize line breaks and prevent leading '>' quote artifacts
    body_lines = [re.sub(r"^>\s*", "", ln.rstrip()) for ln in body.splitlines()]
    return subject, "\n".join(body_lines).strip()


def _call_ai_personalizer(teacher: dict[str, str], cfg: PersonalizationConfig) -> tuple[str, str]:
    target_lang = cfg.custom_language.strip() if cfg.language == "Custom" and cfg.custom_language.strip() else cfg.language
    prompt = f"""You are helping a student write a genuine, polite, individualized academic outreach email to a professor.

TARGET LANGUAGE: {target_lang}
REQUIRED OPENING LINE (use verbatim or faithfully at the start after salutation): {cfg.opening_line}
USER SUBJECT TEMPLATE / STYLE: {cfg.subject_template}
USER EMAIL FORMAT / DEMO TEMPLATE TO FOLLOW:
{cfg.body_template}

APPLICANT PROFILE & CV:
Name: {cfg.sender_name}
Status: {cfg.sender_status}
Target Degree: {cfg.degree} ({cfg.target_year})
Signature:
{cfg.sender_signature}

CV TEXT:
{cfg.cv_text[:6000]}

TEACHER PROFILE:
Name: {teacher.get('name', '')}
Title: {teacher.get('title', '')}
Research Interests: {teacher.get('research_interest', '')}
Bio Summary: {teacher.get('bio_snippet', '')}

STRICT RULES:
1. Write the email completely in {target_lang} (except proper nouns/paper titles or if the user's opening line is kept verbatim).
2. Start the body after the greeting with: {cfg.opening_line}
3. Specifically connect relevant projects, skills, or papers from the APPLICANT CV to this TEACHER's actual research interests/bio.
4. NEVER invent publications, degrees, awards, or skills not present in the CV TEXT. If the teacher's field differs from the applicant's past work, state that honestly and express eagerness to study the prerequisites.
5. Never put '>' characters at the start of lines. Do not wrap output in markdown code blocks.
6. Return ONLY valid JSON with two keys: "subject" and "body".
"""

    provider = cfg.ai_provider.lower().strip()
    api_key = cfg.ai_api_key.strip()

    if provider == "gemini":
        model = cfg.ai_model.strip() or "gemini-2.5-flash"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.4},
        }
        headers = {"Content-Type": "application/json"}
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, context=ctx, timeout=45) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["candidates"][0]["content"]["parts"][0]["text"]
    else:
        # OpenAI / DeepSeek / Ollama / Custom OpenAI-compatible chat/completions
        base_map = {
            "openai": "https://api.openai.com/v1",
            "deepseek": "https://api.deepseek.com/v1",
            "ollama": "http://localhost:11434/v1",
        }
        base_url = (cfg.ai_base_url.strip() or base_map.get(provider, "https://api.openai.com/v1")).rstrip("/")
        model = cfg.ai_model.strip() or {
            "openai": "gpt-4o-mini",
            "deepseek": "deepseek-chat",
            "ollama": "qwen2.5:7b",
        }.get(provider, "gpt-4o-mini")
        url = f"{base_url}/chat/completions"
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.4,
        }
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, context=ctx, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = data["choices"][0]["message"]["content"]

    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.S).strip()
    parsed = json.loads(text)
    subj = str(parsed["subject"]).strip()
    body = "\n".join(re.sub(r"^>\s*", "", ln.rstrip()) for ln in str(parsed["body"]).splitlines()).strip()
    return subj, body


def generate_drafts_for_teachers(
    teachers: list[dict[str, str]],
    cfg: PersonalizationConfig,
    progress_cb: Callable[[str], None] | None = None,
) -> list[dict[str, str]]:
    """Generates individualized drafts for all teachers."""

    def log(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    use_ai = cfg.ai_provider != "none" and (cfg.ai_provider == "ollama" or bool(cfg.ai_api_key.strip()))
    drafts: list[dict[str, str]] = []

    for i, t in enumerate(teachers, start=1):
        name = (t.get("name") or f"Teacher_{i}").strip()
        email = (t.get("email") or "").strip()
        flag = (t.get("policy_flag") or "").strip()

        status = "READY"
        note = ""
        if flag == "DO_NOT_SUPERVISE_INTL":
            status = "SKIP_DO_NOT_SUPERVISE_INTL"
            note = "Profile page notes international students are not currently supervised."
        elif not email:
            status = "SKIP_NO_EMAIL"
            note = "No email address found on profile page."
        elif not re.fullmatch(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}", email):
            status = "NEEDS_EMAIL_CHECK"
            note = f"Email '{email}' looks malformed; check before changing Status to READY."

        if use_ai:
            log(f"AI tailoring [{i}/{len(teachers)}] {name} ({cfg.language})...")
            try:
                subject, body = _call_ai_personalizer(t, cfg)
            except Exception as exc:
                log(f"  AI fallback to Smart Template for {name}: {exc}")
                subject, body = _render_template_locally(t, cfg)
        else:
            subject, body = _render_template_locally(t, cfg)

        drafts.append({
            "Index": str(t.get("index") or i),
            "Name": name,
            "Title": (t.get("title") or "").strip(),
            "To_Email": email,
            "Alt_Email": (t.get("alt_email") or "").strip(),
            "Research_Interest": (t.get("research_interest") or "").strip(),
            "Status": status,
            "Note": note,
            "Subject": subject,
            "Body": body,
            "Profile_URL": (t.get("profile_url") or "").strip(),
        })

    ready_n = sum(1 for d in drafts if d["Status"] == "READY")
    log(f"Generated {len(drafts)} draft(s): {ready_n} READY, {len(drafts) - ready_n} flagged/skipped.")
    return drafts
