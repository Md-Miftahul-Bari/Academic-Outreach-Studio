"""Universal faculty website scraper for multi-page university directories.

Works with requests + BeautifulSoup4 when available, and falls back cleanly
to Python's built-in urllib + html.parser when third-party libraries are absent.
"""

from __future__ import annotations

import html as html_lib
import re
import ssl
import time
import urllib.parse
import urllib.request
from collections import deque
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from typing import Callable


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

NAV_NOISE_TEXT = {
    "首页", "上一页", "上页", "下一页", "下页", "尾页", "末页", "更多", "查看详情",
    "返回", "english", "home", "next", "prev", "previous", "last", "first",
    "more", "details", "read more", "view profile", "profile", "website", "homepage",
    "个人主页", "学院概况", "师资队伍", "人才培养", "科学研究", "学科建设",
    "实验室建设", "党群建设", "学生社区", "制度建设", "联系我们", "旧版网站",
    "行政管理人员", "工程实验人员", "图书资料人员", "光荣退休人员", "学工队伍",
}

SKIP_EXTS = {
    ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".zip", ".rar",
    ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".css", ".js", ".mp4",
}

EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
BROKEN_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]+")

INTL_SKIP_PATTERNS = [
    re.compile(r"do\s+not\s+plan\s+to\s+supervise\s+international", re.I),
    re.compile(r"not\s+(?:accepting|recruiting|supervising)\s+international", re.I),
    re.compile(r"(?:暂)?不招收(?:国际|外国)?(?:留学)?(?:硕士|博士|研究生)"),
    re.compile(r"停招"),
]


@dataclass
class TeacherRecord:
    index: int
    name: str
    title: str
    email: str
    alt_email: str
    research_interest: str
    bio_snippet: str
    profile_url: str
    policy_flag: str = ""

    def to_dict(self) -> dict[str, str]:
        d = asdict(self)
        d["index"] = str(self.index)
        return d


class _SimpleLinkAndTextParser(HTMLParser):
    """Stdlib HTML fallback parser extracting links, title, headings, and block lines."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[tuple[str, str]] = []
        self.title: str = ""
        self.h1s: list[str] = []
        self.text_chunks: list[str] = []
        self._skip_depth = 0
        self._in_title = False
        self._in_h1 = False
        self._in_a = False
        self._cur_href = ""
        self._cur_a_text: list[str] = []
        self._cur_h1_text: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript", "svg"}:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        if t == "title":
            self._in_title = True
        elif t == "h1":
            self._in_h1 = True
            self._cur_h1_text = []
        elif t == "a":
            self._in_a = True
            self._cur_href = attr_map.get("href", "")
            self._cur_a_text = []
        if t in {"br", "p", "div", "tr", "td", "th", "li", "h1", "h2", "h3", "h4", "dd", "dt"}:
            self.text_chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in {"script", "style", "noscript", "svg"}:
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth > 0:
            return
        if t == "title":
            self._in_title = False
        elif t == "h1":
            self._in_h1 = False
            h1_val = re.sub(r"\s+", " ", "".join(self._cur_h1_text)).strip()
            if h1_val:
                self.h1s.append(h1_val)
        elif t == "a" and self._in_a:
            self._in_a = False
            a_val = re.sub(r"\s+", " ", "".join(self._cur_a_text)).strip()
            if self._cur_href:
                self.links.append((self._cur_href, a_val))
        if t in {"p", "div", "tr", "td", "th", "li", "h1", "h2", "h3", "h4", "dd", "dt"}:
            self.text_chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        if self._in_title:
            self.title += data
        if self._in_h1:
            self._cur_h1_text.append(data)
        if self._in_a:
            self._cur_a_text.append(data)
        self.text_chunks.append(data)


def fetch_html(url: str, timeout: int = 20) -> str:
    try:
        import requests  # type: ignore

        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
        resp.raise_for_status()
        if resp.encoding is None or resp.encoding.lower() == "iso-8859-1":
            resp.encoding = resp.apparent_encoding or "utf-8"
        return resp.text
    except ImportError:
        pass

    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
        raw = resp.read()
        charset = resp.headers.get_content_charset()
        for enc in [charset, "utf-8", "gb18030", "gbk", "latin-1"]:
            if not enc:
                continue
            try:
                return raw.decode(enc)
            except Exception:
                continue
        return raw.decode("utf-8", errors="replace")


def normalize_email_obfuscation(text: str) -> str:
    text = re.sub(r"\s*(?:\(|\[|（)\s*at\s*(?:\)|\]|）)\s*", "@", text, flags=re.I)
    text = re.sub(r"\s+AT\s+", "@", text)
    text = re.sub(r"\s*(?:\(|\[|（)\s*dot\s*(?:\)|\]|）)\s*", ".", text, flags=re.I)
    return text


def clean_whitespace(text: str) -> str:
    text = html_lib.unescape(text).replace("\u00a0", " ")
    return re.sub(r"\s+", " ", text).strip()


def clean_person_name(raw: str) -> str:
    s = clean_whitespace(raw)
    # Remove padding spaces inside 2-4 char Chinese names (e.g. "杨  波" -> "杨波")
    if re.fullmatch(r"[\u4e00-\u9fff\s·]{2,10}", s):
        s = re.sub(r"\s+", "", s)
    return s


def looks_like_person_name(text: str) -> bool:
    s = clean_person_name(text)
    if not s or len(s) > 45:
        return False
    if s.lower() in NAV_NOISE_TEXT:
        return False
    if any(bad in s for bad in ["http", "@", ">>", "点击", "下载", "附件", "通知", "新闻", "版权", "招生"]):
        return False
    # Chinese name (2-4 chars)
    if re.fullmatch(r"[\u4e00-\u9fff·]{2,5}", s):
        return True
    # English/Latin academic name (2-5 capitalized words or "Dr./Prof. ...")
    words = [w for w in re.split(r"\s+", s) if w]
    if 2 <= len(words) <= 5 and all(re.match(r"^[A-Za-z.\-']+$", w) for w in words):
        cap_words = sum(1 for w in words if w[0].isupper())
        if cap_words >= 2:
            return True
    return False


def _is_same_site_html(base_url: str, target_url: str) -> bool:
    b = urllib.parse.urlparse(base_url)
    t = urllib.parse.urlparse(target_url)
    if t.scheme not in {"http", "https"}:
        return False
    if t.netloc.lower() != b.netloc.lower():
        return False
    path_lower = t.path.lower()
    if any(path_lower.endswith(ext) for ext in SKIP_EXTS):
        return False
    if any(skip in target_url.lower() for skip in ["mailto:", "javascript:", "login", "search", "soso"]):
        return False
    return True


def _extract_links_and_lines(raw_html: str) -> tuple[str, list[str], list[tuple[str, str]], list[str], list[str]]:
    """Returns (title, h1s, [(href, text)], lines, mailto_links)."""
    try:
        from bs4 import BeautifulSoup  # type: ignore

        soup = BeautifulSoup(raw_html, "html.parser")
        title = clean_whitespace(soup.title.get_text()) if soup.title else ""

        # Extract mailto links inside content first (excluding header/footer/nav)
        content_root = (
            soup.select_one("#vsb_content, #vsb_content_2, .danpian, .erji-content, main, article")
            or soup.body
            or soup
        )
        for tag in content_root.select("script, style, noscript"):
            tag.decompose()

        h1s = [clean_whitespace(h.get_text()) for h in content_root.select("h1, .danpian-h1") if clean_whitespace(h.get_text())]

        # Extract structured lines (prefer table cells / paragraphs)
        raw_text = content_root.get_text("\n", strip=True)
        lines = [clean_whitespace(ln) for ln in raw_text.splitlines() if clean_whitespace(ln)]

        mailtos: list[str] = []
        for a in content_root.find_all("a", href=True):
            href = a["href"].strip()
            if href.lower().startswith("mailto:"):
                addr = href[7:].split("?")[0].strip()
                if addr:
                    mailtos.append(addr)

        # For directory link discovery, strip obvious site-wide nav/footer if present
        dir_root = soup.select_one(".erji-content, .team, main, article, #main") or soup.body or soup
        for noise in dir_root.select("header, footer, nav, .header, .footer, .nav, .menu, .mianbaoxie, .dan-page"):
            noise.decompose()

        links: list[tuple[str, str]] = []
        for a in dir_root.find_all("a", href=True):
            href = a["href"].strip()
            txt = clean_whitespace(a.get_text())
            if href:
                links.append((href, txt))
        return title, h1s, links, lines, mailtos
    except ImportError:
        pass

    # Pure-stdlib fallback
    parser = _SimpleLinkAndTextParser()
    parser.feed(raw_html)
    lines = [clean_whitespace(ln) for ln in "".join(parser.text_chunks).splitlines() if clean_whitespace(ln)]
    mailtos = [href[7:].split("?")[0].strip() for href, _ in parser.links if href.lower().startswith("mailto:")]
    return clean_whitespace(parser.title), parser.h1s, parser.links, lines, mailtos


def extract_directory_entries(
    list_url: str,
    raw_html: str,
    crawl_tabs: bool = True,
) -> tuple[list[tuple[str, str]], list[str], list[str]]:
    """Returns ([(profile_url, name_hint)], pagination_urls, sibling_tab_urls)."""
    _, _, links, _, _ = _extract_links_and_lines(raw_html)
    profile_entries: list[tuple[str, str]] = []
    seen_profiles: set[str] = set()
    page_urls: list[str] = []
    tab_urls: list[str] = []

    list_parsed = urllib.parse.urlparse(list_url)
    list_dir = list_parsed.path.rsplit("/", 1)[0] if "/" in list_parsed.path else ""

    for href, txt in links:
        if href.startswith("#") or href.lower().startswith(("javascript:", "mailto:")):
            continue
        abs_url = urllib.parse.urljoin(list_url, href).split("#")[0]
        if not _is_same_site_html(list_url, abs_url):
            continue
        if abs_url == list_url:
            continue

        txt_lower = txt.lower().strip()
        abs_parsed = urllib.parse.urlparse(abs_url)

        # Pagination detection
        is_pagination = (
            txt_lower in {"下页", "下一页", "next", ">", ">>", "»"}
            or re.fullmatch(r"\d{1,3}", txt_lower) is not None
            or re.search(r"[?&](?:page|p|pn)=\d+", abs_url, re.I) is not None
            or (list_dir and abs_parsed.path.startswith(list_dir + "/") and re.search(r"/\d+\.html?$", abs_parsed.path, re.I) is not None)
        )
        if is_pagination:
            if abs_url not in page_urls:
                page_urls.append(abs_url)
            continue

        # Sibling category tabs under same section (e.g. js.htm -> fjs.htm, js2.htm)
        if crawl_tabs and list_dir and abs_parsed.path.rsplit("/", 1)[0] == list_dir and txt_lower in {
            "教授", "副教授", "讲师", "研究员", "副研究员", "助理教授", "师资博士后", "学科博士后",
            "faculty", "professors", "associate professors", "assistant professors", "lecturers",
        }:
            if abs_url not in tab_urls:
                tab_urls.append(abs_url)
            continue

        # Candidate teacher profile page
        if looks_like_person_name(txt):
            if abs_url not in seen_profiles:
                seen_profiles.add(abs_url)
                profile_entries.append((abs_url, clean_person_name(txt)))

    return profile_entries, page_urls, tab_urls


def parse_teacher_profile(
    profile_url: str,
    raw_html: str,
    name_hint: str = "",
    index: int = 1,
) -> TeacherRecord:
    title_tag, h1s, _, lines, mailtos = _extract_links_and_lines(raw_html)

    # Determine clean Name
    name = ""
    for h in h1s:
        if looks_like_person_name(h):
            name = clean_person_name(h)
            break
    if not name and name_hint:
        name = clean_person_name(name_hint)
    if not name and title_tag:
        candidate = re.split(r"[-_|–—]", title_tag)[0].strip()
        name = clean_person_name(candidate)

    # Determine academic Title
    acad_title = ""
    title_patterns = [
        r"(?:职称[/／、\s职务]*[:：]\s*)(.+)",
        r"\b(Full\s+Professor|Associate\s+Professor|Assistant\s+Professor|Professor|Lecturer|Researcher)\b",
        r"(教授|副教授|讲师|研究员|副研究员|助理教授|博士后)",
    ]
    joined_head = "\n".join(lines[:30])
    for pat in title_patterns:
        m = re.search(pat, joined_head, re.I)
        if m:
            acad_title = clean_whitespace(m.group(1)).split(" ")[0] if "职称" in pat else clean_whitespace(m.group(1))
            if len(acad_title) <= 30:
                break

    # Extract Email strictly from visible text first (avoids stale copied mailto hrefs!)
    emails_found: list[str] = []
    email_label_re = re.compile(r"^(?:电子信箱|电子邮箱|邮箱|联系邮箱|E-?mail|Mail)\s*[:：]\s*(.*)$", re.I)
    for ln in lines:
        m = email_label_re.match(ln)
        if m:
            val = normalize_email_obfuscation(m.group(1).strip())
            hits = EMAIL_RE.findall(val)
            if hits:
                emails_found.extend(hits)
            elif "@" in val:
                broken = BROKEN_EMAIL_RE.findall(val)
                if broken:
                    emails_found.extend(broken)
            break

    if not emails_found:
        # Check entire visible main text for normalized emails
        full_norm = normalize_email_obfuscation("\n".join(lines))
        for addr in EMAIL_RE.findall(full_norm):
            if not any(noise in addr.lower() for noise in ["webmaster", "admin@", "example.com", "test@"]):
                emails_found.append(addr)

    if not emails_found and mailtos:
        for addr in mailtos:
            norm = normalize_email_obfuscation(addr)
            if EMAIL_RE.fullmatch(norm) and not any(noise in norm.lower() for noise in ["webmaster", "admin@"]):
                emails_found.append(norm)

    # Deduplicate preserving order
    dedup_emails: list[str] = []
    seen_e: set[str] = set()
    for e in emails_found:
        el = e.lower()
        if el not in seen_e:
            seen_e.add(el)
            dedup_emails.append(e)

    primary_email = ""
    alt_email = ""
    if len(dedup_emails) == 1:
        primary_email = dedup_emails[0]
    elif len(dedup_emails) > 1:
        # Prefer .edu domain as primary if multiple emails exist
        edu_first = next((e for e in dedup_emails if ".edu" in e.lower()), dedup_emails[0])
        primary_email = edu_first
        alt_email = "; ".join(e for e in dedup_emails if e != primary_email)

    # Extract Research Interest
    research = ""
    ri_label_re = re.compile(
        r"^(?:主要研究方向|研究方向|研究领域|研究兴趣|科研方向|Research\s*Interests?|Research\s*Areas?|Research\s*Focus|Interests?)\s*[:：]\s*(.*)$",
        re.I,
    )
    for i, ln in enumerate(lines):
        m = ri_label_re.match(ln)
        if m:
            candidate = m.group(1).strip()
            # Ignore empty label if next line is another label like "办公地点："
            if candidate and not re.match(r"^(?:办公地点|电话|个人主页|电子信箱|个人简介)\s*[:：]", candidate):
                research = candidate
                break
            elif not candidate and i + 1 < len(lines):
                nxt = lines[i + 1]
                if not re.match(r"^(?:办公地点|电话|个人主页|电子信箱|个人简介|Office|Phone)\s*[:：]", nxt, re.I):
                    research = nxt
                    break

    full_plain = "\n".join(lines)
    if not research:
        bio_ri = re.search(
            r"(?:主要研究方向|主要研究领域|主要从事|研究方向|研究领域)[为是：:]\s*([^。；\n]{3,140})",
            full_plain,
        )
        if bio_ri:
            cand = bio_ri.group(1).strip()
            cand = re.sub(r"[，,]?\s*在[^。；]*?(?:发表|期刊|会议).*$", "", cand).strip("，, ")
            research = cand
        else:
            en_ri = re.search(
                r"(?:research\s+(?:interests?|focus(?:es)?\s+on|areas?)\s+(?:include|are|cover|:))\s*([^.\n]{5,180})",
                full_plain,
                re.I,
            )
            if en_ri:
                research = en_ri.group(1).strip(" .,")

    # Build clean bio snippet (skip short header labels)
    bio_lines = [ln for ln in lines if len(ln) > 25 and not email_label_re.match(ln)]
    bio_snippet = " ".join(bio_lines)[:450].strip()

    # Policy / email validation flags
    policy_flag = ""
    for pat in INTL_SKIP_PATTERNS:
        if pat.search(full_plain):
            policy_flag = "DO_NOT_SUPERVISE_INTL"
            break
    if not policy_flag and not primary_email:
        policy_flag = "NO_EMAIL"
    elif not policy_flag and not EMAIL_RE.fullmatch(primary_email):
        policy_flag = "INVALID_EMAIL_FORMAT"

    return TeacherRecord(
        index=index,
        name=name or f"Teacher_{index}",
        title=acad_title,
        email=primary_email,
        alt_email=alt_email,
        research_interest=research,
        bio_snippet=bio_snippet,
        profile_url=profile_url,
        policy_flag=policy_flag,
    )


def scrape_faculty_urls(
    seed_urls: list[str],
    crawl_tabs: bool = True,
    max_list_pages: int = 20,
    max_teachers: int = 200,
    delay_sec: float = 0.3,
    progress_cb: Callable[[str], None] | None = None,
) -> list[TeacherRecord]:
    """Crawls one or more faculty directory URLs and extracts teacher profiles."""

    def log(msg: str) -> None:
        if progress_cb:
            progress_cb(msg)

    list_queue: deque[str] = deque()
    for u in seed_urls:
        u = u.strip()
        if u and u.startswith(("http://", "https://")) and u not in list_queue:
            list_queue.append(u)

    if not list_queue:
        raise ValueError("Please provide at least one valid http:// or https:// faculty directory URL.")

    visited_lists: set[str] = set()
    profile_queue: list[tuple[str, str]] = []
    seen_profiles: set[str] = set()

    while list_queue and len(visited_lists) < max_list_pages:
        list_url = list_queue.popleft()
        if list_url in visited_lists:
            continue
        visited_lists.add(list_url)
        log(f"Scanning directory page ({len(visited_lists)}): {list_url}")

        try:
            raw = fetch_html(list_url)
        except Exception as exc:
            log(f"  Warning: could not fetch {list_url}: {exc}")
            continue

        entries, pages, tabs = extract_directory_entries(list_url, raw, crawl_tabs=crawl_tabs)
        for p_url in pages:
            if p_url not in visited_lists and p_url not in list_queue:
                list_queue.append(p_url)
        if crawl_tabs:
            for t_url in tabs:
                if t_url not in visited_lists and t_url not in list_queue:
                    list_queue.append(t_url)

        added = 0
        for p_url, hint in entries:
            if p_url not in seen_profiles:
                seen_profiles.add(p_url)
                profile_queue.append((p_url, hint))
                added += 1
        log(f"  Found {added} new teacher profile link(s) (total queued: {len(profile_queue)})")

        # Fallback: if no profile subpages were found, extract inline teacher blocks from the directory page
        if len(profile_queue) == 0 and EMAIL_RE.search(normalize_email_obfuscation(raw)):
            log("  No profile subpages found; scanning inline teacher entries on directory page...")
            _, _, _, dir_lines, _ = _extract_links_and_lines(raw)
            inline_records: list[TeacherRecord] = []
            seen_inline_emails: set[str] = set()
            for idx_line, ln in enumerate(dir_lines):
                norm_ln = normalize_email_obfuscation(ln)
                found = EMAIL_RE.findall(norm_ln)
                if not found:
                    continue
                addr = found[0]
                if addr.lower() in seen_inline_emails or any(n in addr.lower() for n in ["webmaster", "admin@"]):
                    continue
                seen_inline_emails.add(addr.lower())
                window = dir_lines[max(0, idx_line - 4):min(len(dir_lines), idx_line + 5)]
                name_cand = next((w for w in window if looks_like_person_name(w)), "")
                ri_cand = ""
                for w in window:
                    m_ri = re.search(r"(?:研究方向|Research\s*Interests?|Interests?)\s*[:：]\s*(.+)", w, re.I)
                    if m_ri:
                        ri_cand = m_ri.group(1).strip()
                        break
                inline_records.append(
                    TeacherRecord(
                        index=len(inline_records) + 1,
                        name=clean_person_name(name_cand) or f"Teacher_{len(inline_records) + 1}",
                        title="",
                        email=addr,
                        alt_email="",
                        research_interest=ri_cand,
                        bio_snippet=" ".join(window)[:400],
                        profile_url=list_url,
                        policy_flag="",
                    )
                )
            if inline_records:
                log(f"  Extracted {len(inline_records)} inline teacher(s) from directory page.")
                return inline_records

    if max_teachers > 0:
        profile_queue = profile_queue[:max_teachers]

    results: list[TeacherRecord] = []
    for idx, (p_url, hint) in enumerate(profile_queue, start=1):
        log(f"Scraping [{idx}/{len(profile_queue)}] {hint} ({p_url})")
        try:
            raw = fetch_html(p_url)
            rec = parse_teacher_profile(p_url, raw, name_hint=hint, index=idx)
            results.append(rec)
        except Exception as exc:
            log(f"  Error scraping {hint}: {exc}")
            results.append(
                TeacherRecord(
                    index=idx,
                    name=hint or f"Teacher_{idx}",
                    title="",
                    email="",
                    alt_email="",
                    research_interest="",
                    bio_snippet="",
                    profile_url=p_url,
                    policy_flag="FETCH_ERROR",
                )
            )
        if delay_sec > 0 and idx < len(profile_queue):
            time.sleep(delay_sec)

    log(f"Scraping complete: {len(results)} teacher(s) extracted.")
    return results
