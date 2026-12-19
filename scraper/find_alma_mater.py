#!/usr/bin/env python3
"""Find the law-school alma mater of every partner in legal_directory.json.

Pipeline per partner (precision over recall, per CLAUDE.md):
  1. Candidate sources: Wikipedia; the firm's own site (domain auto-discovered);
     directories (Chambers, Legal 500, Who's Who Legal, ...); general web search;
     JavaScript-built bios (headless Chromium via Playwright, auto fallback);
     and LinkedIn *search-result snippets* (linkedin.com itself is never fetched,
     only the snippet text the search engine shows; weak, corroborating weight).
  2. Identity gate: page must contain the full name AND the firm (or, for
     Wikipedia, a legal-profession word). Otherwise the page is ignored.
  3. Extract (school, degree level) pairs. A school only counts when it sits
     next to a law-degree cue (LL.B, B.A. LL.B, LL.M, J.D., ...) or an
     education verb ("graduated from"), and not in a teaching context
     ("visiting faculty at NLSIU").
  4. Score evidence: profile page (name in <title>/<h1>) beats a sentence
     mention; each distinct domain adds weight. Conflicting first-degree
     schools -> left blank and flagged. Only medium+ confidence is reported
     as the answer; weaker hits are kept as `candidates` for human review.

Outputs alma_mater.json (resumable) and alma_mater.csv, each with the evidence
URL and snippet, so every attribution can be checked.

Usage:
  python3 scraper/find_alma_mater.py --limit 20            # try a few first
  python3 scraper/find_alma_mater.py --firm "Khaitan & Co"
  python3 scraper/find_alma_mater.py --workers 4           # all partners
  python3 scraper/find_alma_mater.py --selftest            # offline tests

Slow (~7 fetches per person) and search engines throttle: run it on Colab or
locally, not in a restricted sandbox.
"""
import argparse, csv, hashlib, json, os, random, re, sys, threading, time
from collections import defaultdict
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

ROOT = Path(__file__).resolve().parent.parent
DIRECTORY = ROOT / "legal_directory.json"
OUT_JSON = ROOT / "alma_mater.json"
OUT_CSV = ROOT / "alma_mater.csv"
CACHE = ROOT / ".alma_cache"
UA = "Mozilla/5.0 (compatible; brag-brag-research/1.0)"

PARTNER_BUCKETS = {"Partner", "Senior Partner", "Managing Partner",
                   "Associate Partner", "Founder"}
# Authoritative lawyer directories: a profile here counts like a firm-site profile.
DIRECTORIES = ("chambers.com", "legal500.com", "whoswholegal.com", "iflr1000.com",
               "benchmarklitigation.com", "asialaw.com", "lawasia.asn.au", "barandbench.com")
# never treated as a firm's own website when auto-discovering it
AGGREGATORS = DIRECTORIES + ("wikipedia.", "justdial.", "glassdoor.", "ambitionbox.", "indeed.",
                             "linkedin.", "facebook.", "instagram.", "twitter.", "x.com", "youtube.",
                             "crunchbase.", "zaubacorp", "tofler", "livelaw.", "legallyindia.",
                             "legaleraonline.", "lexology.", "mondaq.", "medium.", "bing.", "duckduckgo.")
# Known firm sites (a hint, re-verified at runtime by the identity gate). Others are auto-discovered.
FIRM_SITES = {"cyril amarchand": "cyrilshroff.com", "trilegal": "trilegal.com", "khaitan": "khaitanco.com",
              "shardul amarchand": "amsshardul.com", "jsa": "jsalaw.com", "azb": "azbpartners.com"}
# Where firm sites usually keep a person's page; the one that works is learned per firm.
PROFILE_PATHS = ("/people/{s}/", "/team/{s}/", "/professionals/{s}/", "/our-people/{s}/", "/lawyers/{s}/",
                 "/people/{s}", "/profile/{s}/", "/partners/{s}/", "/our-team/{s}/", "/attorneys/{s}/")
BLOCKED = ("linkedin.", "facebook.", "instagram.", "twitter.", "x.com",
           "youtube.", "zaubacorp", "tofler", "pinterest", "quora.")

# ---------------------------------------------------------------- schools
# canonical -> (is_law_school, [regex aliases]). Ambiguous initialisms
# (NLS, NLU alone, DU) are deliberately absent.
SCHOOLS = {
    "NLSIU Bangalore": (True, [r"NLSIU", r"National Law School of India", r"NLS,? Bangalore"]),
    "NALSAR Hyderabad": (True, [r"NALSAR"]),
    "NLU Delhi": (True, [r"NLU,? Delhi", r"National Law University,? Delhi"]),
    "NUJS Kolkata": (True, [r"NUJS", r"WBNUJS", r"West Bengal National University of Juridical"]),
    "NLIU Bhopal": (True, [r"NLIU", r"National Law Institute University"]),
    "GNLU Gandhinagar": (True, [r"GNLU", r"Gujarat National Law University"]),
    "NLU Jodhpur": (True, [r"NLU,? Jodhpur", r"National Law University,? Jodhpur"]),
    "RMLNLU Lucknow": (True, [r"RMLNLU", r"Ram Manohar Lohiya National Law"]),
    "HNLU Raipur": (True, [r"HNLU", r"Hidayatullah National Law"]),
    "RGNUL Patiala": (True, [r"RGNUL", r"Rajiv Gandhi National University of Law"]),
    "NLUO Odisha": (True, [r"NLUO", r"National Law University,? Odisha"]),
    "TNNLU Tiruchirappalli": (True, [r"TNNLU", r"Tamil Nadu National Law"]),
    "CNLU Patna": (True, [r"CNLU", r"Chanakya National Law"]),
    "DSNLU Visakhapatnam": (True, [r"DSNLU", r"Damodaram Sanjivayya National Law"]),
    "MNLU Mumbai": (True, [r"MNLU", r"Maharashtra National Law University"]),
    "Symbiosis Law School": (True, [r"Symbiosis Law School", r"\bSLS,? Pune"]),
    "ILS Law College Pune": (True, [r"ILS Law College", r"Indian Law Society"]),
    "Government Law College Mumbai": (True, [r"Government Law College(?:,? (?:Mumbai|Bombay))?", r"\bGLC,? Mumbai"]),
    "Faculty of Law, University of Delhi": (False, [r"Faculty of Law,? (?:University of Delhi|Delhi University|DU)", r"Campus Law Centre", r"Delhi University(?:'s)? (?:Law|LL)", r"University of Delhi"]),
    "Jindal Global Law School": (True, [r"Jindal Global Law School", r"\bJGLS\b", r"O\.?P\.? Jindal Global"]),
    "Christ University": (False, [r"Christ (?:University|\(Deemed)"]),
    "Amity Law School": (True, [r"Amity Law School"]),
    "Army Institute of Law": (True, [r"Army Institute of Law"]),
    "Nirma University": (False, [r"Nirma University", r"Institute of Law,? Nirma"]),
    "KIIT School of Law": (True, [r"KIIT (?:School of )?Law"]),
    "SRM School of Law": (True, [r"SRM (?:School of )?Law"]),
    "IIT Kharagpur RGSOIPL": (True, [r"Rajiv Gandhi School of Intellectual Property"]),
    "Pravin Gandhi College of Law": (True, [r"Pravin Gandhi"]),
    "Siddharth College of Law": (True, [r"Siddharth (?:College of )?Law"]),
    "University of Mumbai": (False, [r"University of Mumbai", r"Bombay University", r"Mumbai University"]),
    "University of Calcutta": (False, [r"Calcutta University", r"University of Calcutta"]),
    "Lucknow University": (False, [r"Lucknow University", r"University of Lucknow"]),
    "Bangalore University": (False, [r"Bangalore University"]),
    "Pune University": (False, [r"University of Pune", r"Savitribai Phule Pune University"]),
    "Oxford": (False, [r"University of Oxford", r"\bOxford\b", r"\bBCL\b"]),
    "Cambridge": (False, [r"University of Cambridge", r"\bCambridge\b"]),
    "Harvard Law School": (False, [r"Harvard"]),
    "Yale Law School": (False, [r"\bYale\b"]),
    "Columbia Law School": (False, [r"Columbia (?:Law|University)"]),
    "NYU School of Law": (False, [r"\bNYU\b", r"New York University"]),
    "LSE": (False, [r"London School of Economics", r"\bLSE\b"]),
    "UCL": (False, [r"University College London", r"\bUCL\b"]),
    "King's College London": (False, [r"King'?s College(?: London)?"]),
    "Georgetown Law": (False, [r"Georgetown"]),
    "University of Chicago": (False, [r"University of Chicago"]),
    "University of Michigan": (False, [r"University of Michigan"]),
    "UC Berkeley": (False, [r"Berkeley"]),
    "Stanford Law School": (False, [r"Stanford"]),
    "UPenn Carey Law": (False, [r"University of Pennsylvania", r"\bUPenn\b"]),
    "Northwestern": (False, [r"Northwestern"]),
    "Cornell Law School": (False, [r"Cornell"]),
    "Duke Law": (False, [r"\bDuke\b"]),
    "University of Virginia": (False, [r"University of Virginia"]),
    "University of Melbourne": (False, [r"University of Melbourne"]),
    "NUS Law": (False, [r"National University of Singapore", r"\bNUS\b"]),
    "SOAS": (False, [r"\bSOAS\b"]),
    "University of Warwick": (False, [r"Warwick"]),
    "Queen Mary, London": (False, [r"Queen Mary"]),
}
_SCHOOL_RX = [(c, law, re.compile(r"(?:%s)" % "|".join(al))) for c, (law, al) in SCHOOLS.items()]

# degree cues; POST = postgraduate law degree, FIRST = first law degree
POST_RX = re.compile(r"LL\.?\s?M|\bB\.?C\.?L\b|Master of Laws|Master of Law\b|\bS\.?J\.?D\b|LL\.?\s?D\b|\bMCL\b", re.I)
FIRST_RX = re.compile(r"LL\.?\s?B|\bJ\.?D\.?\b|Juris Doctor|Bachelor of Laws?|law degree|law school|"
                      r"\b(?:B\.?A|B\.?B\.?A|B\.?Com|B\.?Sc|B\.?Tech)\.?\s?,?\s?\(?(?:Hons\.?\)?)?\s?,?\s?LL", re.I)
EDU_VERB = re.compile(r"graduat|alumn|educated|studied|degree|holds|obtained|earned|completed|pursued|"
                      r"qualified|read law|called to the bar|enrolled", re.I)
EDU_LABEL = re.compile(r"\bEducation\b\s*[:\-–·]", re.I)      # "Education: NALSAR ..." (LinkedIn/Chambers)
TEACHING = re.compile(r"visiting|guest (?:faculty|lecturer)|faculty|lecturer|adjunct|professor|teach|taught|"
                      r"moot|guest speaker|panel|seminar|conference|webinar|chief guest|judge", re.I)
LEGAL_WORDS = re.compile(r"advocate|lawyer|solicitor|attorney|law firm|partner|barrister|jurist", re.I)


# ------------------------------------------------------------- extraction
def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", s.lower())).strip()


def name_rx(name):
    toks = [t for t in re.split(r"[\s.]+", re.sub(r"\(.*?\)", "", name)) if t]
    toks = [t for t in toks if t.lower() not in {"dr", "mr", "ms", "mrs", "adv", "advocate"}]
    if len(toks) < 2:
        return None
    mid = r"(?:[\s.,]+[\w'’-]+\.?){0,2}?"
    return re.compile(r"\b%s%s[\s.,]+%s\b" % (re.escape(toks[0]), mid, re.escape(toks[-1])), re.I)


def firm_tokens(firm):
    """Distinctive words of a firm name, e.g. 'Cyril Amarchand Mangaldas' -> [cyril]."""
    stop = {"co", "company", "and", "partners", "associates", "legal", "law", "llp", "the", "of",
            "advocates", "solicitors", "attorneys", "chambers", "offices", "office", "group", "&"}
    return [t for t in norm(firm).split() if t not in stop and len(t) > 2]


def firm_on_page(firm, text_n):
    toks = firm_tokens(firm)
    return bool(toks) and all(t in text_n for t in toks[:2])


def school_hits(text):
    """Yield (canonical, is_law, start, end) for every school mention."""
    for canon, law, rx in _SCHOOL_RX:
        for m in rx.finditer(text):
            yield canon, law, m.start(), m.end()


def classify(text, s, e, is_law):
    """Return 'first' | 'post' | None for a school mention at text[s:e]."""
    # windows are clipped at sentence ends so a neighbouring sentence
    # ("He was visiting faculty at X") can't colour this mention
    lo = max([0] + [m.end() for m in re.finditer(r"[.!?]\s+(?=[A-Z])|\n", text[:s])])
    nxt = re.search(r"[.!?]\s+(?=[A-Z])|\n", text[e:])
    hi = e + nxt.start() + 1 if nxt else len(text)
    around = text[max(lo, s - 140): min(hi, e + 140)]
    near = text[max(lo, s - 60): min(hi, e + 60)]
    post = POST_RX.search(around)
    first = FIRST_RX.search(around)
    verb = EDU_VERB.search(near) or EDU_LABEL.search(around)
    if TEACHING.search(near) and not (post or first):
        return None
    base = s - max(lo, s - 140)
    if post and (not first or abs(post.start() - base) < abs(first.start() - base)):
        return "post"
    if first:
        return "first"
    if is_law and verb:
        return "first"
    return None


EDU_HEADING = re.compile(r"^(?:academic\s+)?(?:education|qualifications?)(?:\s*(?:&|and)\s*[\w ]{3,30})?\s*:?$", re.I)
NEXT_HEADING = re.compile(r"^(?:experience|work|career|memberships?|affiliations?|awards?|recognitions?|accolades|"
                          r"publications?|articles?|languages?|bar\b.*|admissions?|practice.*|expertise|areas?.*|"
                          r"notable.*|professional.*|achievements?|contact.*|related.*|deals?|insights?|news|"
                          r"credentials|honou?rs|courses|clients?|speaking.*|testimonials?|rankings?)\s*:?$", re.I)


def tag_education_sections(text, max_lines=10):
    """Firm sites put the school under a bare 'EDUCATION' heading, one <li> per line:
        EDUCATION / National Law University, Jodhpur
    Fold each such section into one 'Education: a · b · c' line so the usual
    label/degree-cue logic sees heading and school together."""
    lines, out, i = text.split("\n"), [], 0
    while i < len(lines):
        if EDU_HEADING.match(lines[i].strip()):
            j, items = i + 1, []
            while j < len(lines) and len(items) < max_lines:
                ln = lines[j].strip()
                if NEXT_HEADING.match(ln) or EDU_HEADING.match(ln) or (re.fullmatch(r"[A-Z][A-Z &/]{3,35}", ln) and not any(school_hits(ln))):
                    break
                items.append(ln)
                j += 1
            if items:
                out.append("Education: " + " · ".join(items))
                i = j
                continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def extract_from_text(text, name, firm, profile_mode):
    """Return [(school, level, snippet)] about this person found in text."""
    out = []
    if profile_mode:
        # whole page is about the person; ignore sentences about other people
        # by requiring no *other* person's heading -- profile pages are single-person.
        text = tag_education_sections(text)
        for canon, law, s, e in school_hits(text):
            lvl = classify(text, s, e, law)
            if lvl:
                out.append((canon, lvl, text[max(0, s - 90): e + 90].replace("\n", " ")))
        return out
    rx = name_rx(name)
    if not rx:
        return out
    sents = re.split(r"(?<=[.!?])\s+(?=[A-Z])|\n+", text)
    for i, sent in enumerate(sents):
        if not rx.search(sent):
            continue
        # the sentence itself, or the next one if it starts with a pronoun
        scope = sent
        if i + 1 < len(sents) and re.match(r"(?:He|She|They|His|Her|Their)\b", sents[i + 1]):
            scope = sent + " " + sents[i + 1]
        for canon, law, s, e in school_hits(scope):
            lvl = classify(scope, s, e, law)
            if lvl:
                out.append((canon, lvl, scope[max(0, s - 90): e + 90].replace("\n", " ")))
    return out


def name_slugs(name):
    """URL slugs a firm site might use: 'aashima-johur', then first-last only."""
    toks = [re.sub(r"[^a-z0-9]", "", x.lower()) for x in re.split(r"[\s.]+", re.sub(r"\(.*?\)", "", name))]
    toks = [x for x in toks if x and x not in {"dr", "mr", "ms", "mrs", "adv", "advocate"}]
    out = ["-".join(toks)]
    if len(toks) > 2:
        out.append(f"{toks[0]}-{toks[-1]}")
    return list(dict.fromkeys(s for s in out if s))


def role_check(text, person):
    """Is this page's person the *partner* we want? -> 'confirmed' | 'conflict' | 'unknown'.
    Looks only at the top of the page (title/header block), where the designation sits."""
    if "artner" not in (person.get("role_bucket") or "Partner"):
        return "unknown"
    head = text[:2500]
    if re.search(r"partner", head, re.I):
        return "confirmed"
    if re.search(r"\b(?:associate|counsel|principal|consultant|paralegal|intern|trainee)\b", head, re.I):
        return "conflict"                    # same name, junior designation: different person / stale
    return "unknown"


def is_firm_site(url, firm, firm_host=None):
    host = urlparse(url).netloc.lower().replace("-", "")
    fh = (firm_host or "").lower().removeprefix("www.")
    return bool(fh and host.removeprefix("www.") == fh) or any(t in host for t in firm_tokens(firm)[:1])


def analyse_page(html_text, title, url, person, is_wiki=False, firm_host=None):
    """Identity gate + extraction. Returns list of evidence dicts."""
    name, firm = person["name"], person["firm"] or ""
    rx = name_rx(name)
    if not rx or not rx.search(html_text):
        return []
    text_n = norm(html_text)
    own_site = is_firm_site(url, firm, firm_host)
    if is_wiki:
        if not LEGAL_WORDS.search(html_text[:3000]):
            return []
    elif not (own_site or firm_on_page(firm, text_n)):      # a firm's own domain vouches for the firm
        return []
    in_title = bool(rx.search(title or ""))
    profile = in_title and not is_wiki
    role = None
    if profile and own_site:                                 # confirm it's the partner, not a namesake
        role = role_check(html_text, person)
        if role == "conflict":
            return []
    trusted = own_site or any(d in urlparse(url).netloc for d in DIRECTORIES)
    weight = 3 if (profile and trusted) else 2 if (profile or is_wiki and in_title) else 1
    if role == "unknown":
        weight = max(1, weight - 1)                          # designation not shown: slightly less sure
    dom = urlparse(url).netloc.removeprefix("www.")
    return [{"school": s, "level": l, "snippet": sn, "url": url, "domain": dom, "weight": weight,
             "role_verified": role == "confirmed" if role else None}
            for s, l, sn in extract_from_text(html_text, name, firm, profile or (is_wiki and in_title))]


def analyse_snippet(title, snippet, url, person):
    """Search-result text for a page we never fetch (LinkedIn). Weight 1 only:
    it can corroborate a school found elsewhere but never settles one alone."""
    name, firm = person["name"], person["firm"] or ""
    rx = name_rx(name)
    text = f"{title}\n{snippet}"
    if not rx or not rx.search(title or "") or not firm_on_page(firm, norm(text)):
        return []
    return [{"school": s, "level": l, "snippet": sn, "url": url, "domain": "linkedin.com (snippet)", "weight": 1}
            for s, l, sn in extract_from_text(text, name, firm, True)]


# ----------------------------------------------------------------- scoring
def decide(evidence, min_conf="medium"):
    """Combine evidence into {first, post, confidence, status, candidates}."""
    res = {"llb": None, "llm": None, "confidence": None, "status": "not_found", "candidates": []}
    by = {"first": defaultdict(dict), "post": defaultdict(dict)}   # level -> school -> domain -> best weight
    ex = {}
    for ev in evidence:
        d = by[ev["level"]][ev["school"]]
        d[ev["domain"]] = max(d.get(ev["domain"], 0), ev["weight"])
        ex.setdefault((ev["level"], ev["school"]), ev)
    need = {"high": 3, "medium": 2, "low": 1}[min_conf]
    scored = {lvl: sorted(((sum(d.values()), sc) for sc, d in schools.items()), reverse=True)
              for lvl, schools in by.items()}
    best = 0
    for lvl, key in (("first", "llb"), ("post", "llm")):
        ranked = scored[lvl]
        res["candidates"] += [{"level": lvl, "school": sc, "score": s, **{k: ex[(lvl, sc)][k] for k in ("url", "snippet")}}
                              for s, sc in ranked]
        if not ranked:
            continue
        top, second = ranked[0], (ranked[1] if len(ranked) > 1 else (0, None))
        if second[0] >= 2 and second[0] >= top[0] * 0.67 and top[0] >= 2:
            res["status"] = "conflict"          # two plausible schools: don't guess
            continue
        if top[0] >= need:
            res[key] = top[1]
            best = max(best, top[0])
    if res["llb"] or res["llm"]:
        res["status"] = "found"
        res["confidence"] = "high" if best >= 3 else "medium" if best >= 2 else "low"
    elif res["candidates"] and res["status"] != "conflict":
        res["status"] = "needs_review"
    res["evidence"] = [ex[(l, sc)] for l, key in (("first", "llb"), ("post", "llm"))
                       for sc in [res[key]] if sc for ex_ in [0] if (l, sc) in ex]
    return res


# ------------------------------------------------------------------ fetching
class Fetcher:
    def __init__(self, delay=0.8):
        import requests
        self.s = requests.Session()
        self.s.headers["User-Agent"] = UA
        self.delay, self.lock, self.last = delay, threading.Lock(), 0.0
        self._domains, self._learned, self.scheme = {}, {}, "https"
        self._tl, self._renderer = threading.local(), None
        self.can_render = None                      # None = untested; set on first render attempt
        CACHE.mkdir(exist_ok=True)

    def get(self, url, **kw):
        f = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".txt")
        if f.exists():
            return f.read_text("utf-8")
        with self.lock:                              # shared polite rate limit
            time.sleep(max(0, self.last + self.delay + random.random() * 0.4 - time.time()))
            self.last = time.time()
        try:
            r = self.s.get(url, timeout=20, **kw)
            body = r.text if r.status_code == 200 else ""
        except Exception:
            body = ""
        f.write_text(body, "utf-8")
        return body

    def search(self, query, n=5):
        """DuckDuckGo HTML results -> [{url,title,snippet}] (swap here for another engine)."""
        from bs4 import BeautifulSoup
        html = self.get("https://html.duckduckgo.com/html/?q=" + quote_plus(query))
        out, seen = [], set()
        for div in BeautifulSoup(html, "lxml").select("div.result"):
            a = div.select_one("a.result__a")
            if not a:
                continue
            h = a.get("href", "")
            if "uddg=" in h:
                h = unquote(parse_qs(urlparse(h).query).get("uddg", [""])[0])
            sn = div.select_one(".result__snippet")
            if h.startswith("http") and h not in seen:
                seen.add(h)
                out.append({"url": h, "title": a.get_text(" ", strip=True),
                            "snippet": sn.get_text(" ", strip=True) if sn else ""})
        return out[:n]

    # --- JavaScript rendering: Playwright objects are bound to the thread that made them,
    # so one dedicated worker thread owns the browser and everyone else submits jobs to it.
    def _render_job(self, url):
        tl = self._tl
        if not hasattr(tl, "browser"):
            from playwright.sync_api import sync_playwright
            tl.pw = sync_playwright().start()
            opts = {"args": ["--no-sandbox"]}
            if os.environ.get("CHROME_PATH"):
                opts["executable_path"] = os.environ["CHROME_PATH"]
            tl.browser = tl.pw.chromium.launch(**opts)
        pg = tl.browser.new_page(user_agent=UA)
        try:
            try:
                pg.goto(url, wait_until="networkidle", timeout=25000)
                pg.evaluate("window.scrollTo(0, document.body.scrollHeight)")   # trigger lazy sections
                pg.wait_for_timeout(800)
            except Exception:
                pass                                                              # keep whatever did load
            return pg.content()
        finally:
            pg.close()

    def render(self, url):
        """Fully rendered HTML of url ('' if Playwright/Chromium is unavailable)."""
        f = CACHE / (hashlib.sha1(("render:" + url).encode()).hexdigest() + ".txt")
        if f.exists():
            return f.read_text("utf-8")
        if self.can_render is False:
            return ""
        from concurrent.futures import ThreadPoolExecutor
        with self.lock:
            if self._renderer is None:
                self._renderer = ThreadPoolExecutor(1)
            time.sleep(max(0, self.last + self.delay - time.time()))
            self.last = time.time()
        try:
            body = self._renderer.submit(self._render_job, url).result(timeout=90)
            self.can_render = True
        except Exception as e:
            if self.can_render is None:
                print(f"[render disabled: {type(e).__name__}: {str(e)[:100]}] "
                      "pip install playwright && playwright install chromium", file=sys.stderr)
                self.can_render = False
            return ""
        f.write_text(body, "utf-8")
        return body

    def firm_domain(self, firm):
        """Best guess at a firm's own website domain (cached per firm); None if unsure."""
        if firm in self._domains:
            return self._domains[firm]
        for key, host in FIRM_SITES.items():
            if norm(firm).startswith(key):
                self._domains[firm] = host
                return host
        toks = firm_tokens(firm)[:1]
        dom = None
        for r in self.search(f"{firm} law firm India official website", 6):
            host = urlparse(r["url"]).netloc.lower().removeprefix("www.")
            if toks and toks[0] in host.replace("-", "") and not any(a in host for a in AGGREGATORS):
                dom = host
                break
        self._domains[firm] = dom
        return dom

    def wikipedia(self, name):
        q = "https://en.wikipedia.org/w/api.php?action=query&list=search&format=json&srlimit=2&srsearch=" \
            + quote_plus(name + " lawyer")
        try:
            hits = json.loads(self.get(q) or "{}")["query"]["search"]
        except Exception:
            return []
        return ["https://en.wikipedia.org/wiki/" + quote_plus(h["title"].replace(" ", "_")) for h in hits]


def page_text(html):
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "nav", "footer"]):
        t.decompose()
    title = " ".join(x.get_text(" ", strip=True) for x in soup.select("title, h1"))
    return title, soup.get_text("\n", strip=True)


def load_page(fx, url, person, firm_site, render="auto"):
    """(title, text) for url. On a firm's own site, fall back to a headless browser when
    the plain HTML lacks the person's bio (JavaScript-built pages)."""
    html = fx.get(url)
    if not html:
        return "", ""                         # 404 / blocked: nothing to render
    title, text = page_text(html)
    rx = name_rx(person["name"])
    complete = bool(rx and rx.search(title) and (any(EDU_HEADING.match(l.strip()) for l in text.split("\n"))
                                                  or any(True for _ in school_hits(text))))
    if render == "always" or (render == "auto" and firm_site and not complete):
        h2 = fx.render(url)
        if h2:
            title, text = page_text(h2)
    return title, text


def profile_links(html, base, person):
    """Links on a listing/search page whose anchor text or slug is this person."""
    from bs4 import BeautifulSoup
    from urllib.parse import urljoin
    rx, slugs, out = name_rx(person["name"]), name_slugs(person["name"]), []
    for a in BeautifulSoup(html, "lxml").select("a[href]"):
        label = a.get_text(" ", strip=True) + " " + (a.get("title") or "") + " " + (a.get("aria-label") or "")
        href = urljoin(base, a["href"])
        if (rx and rx.search(label)) or any(s in href.lower() for s in slugs):
            if urlparse(href).netloc == urlparse(base).netloc and href not in out:
                out.append(href)
    return out[:3]


def find_firm_profile(fx, dom, person, render="auto", max_probes=12):
    """Locate and read this person's page on the firm's own site.
    1) guess /people/<slug>/ style URLs (learning which pattern the firm uses),
    2) fall back to the site's own search (?s=name) and follow the matching link."""
    rx, evidence, probes = name_rx(person["name"]), [], 0
    base = f"{fx.scheme}://{dom}"
    templates = [fx._learned[dom]] if dom in fx._learned else list(PROFILE_PATHS)
    urls = [(tpl, base + tpl.format(s=s)) for s in name_slugs(person["name"]) for tpl in templates]
    for tpl, url in urls[:max_probes]:
        title, text = load_page(fx, url, person, True, render)
        if text and rx and rx.search(title):
            fx._learned.setdefault(dom, tpl)
            return analyse_page(text, title, url, person, firm_host=dom)
    html = fx.get(f"{base}/?s={quote_plus(person['name'])}")       # WordPress-style site search
    for url in profile_links(html, base, person) if html else []:
        title, text = load_page(fx, url, person, True, render)
        if text and rx and rx.search(title):
            evidence += analyse_page(text, title, url, person, firm_host=dom)
            break
    return evidence


def research(person, fx, results=5, min_conf="medium", fast=False, render="auto"):
    evidence, seen = [], set()
    name, firm = person["name"], person["firm"] or ""
    dom = None if fast else fx.firm_domain(firm)
    if dom:                                                     # firm's own profile page first
        evidence += find_firm_profile(fx, dom, person, render)
        first = decide(evidence, min_conf)
        if first["llb"] and first["confidence"] == "high":      # verified partner page answered it
            return first
    cands = [(u, True) for u in fx.wikipedia(name)]
    queries = [f'"{name}" {firm} partner', f'"{name}" {firm} LL.B LL.M education',
               f'"{name}" {firm} LinkedIn education']          # LinkedIn: snippets only
    if not fast:
        if dom:
            queries.append(f'"{name}" site:{dom}')
        queries += [f'"{name}" {firm} site:chambers.com', f'"{name}" {firm} site:legal500.com',
                    f'"{name}" {firm} site:whoswholegal.com']
    for q in queries:
        for r in fx.search(q, results):
            if "linkedin." in r["url"]:
                evidence += analyse_snippet(r["title"], r["snippet"], r["url"], person)
            elif not any(b in r["url"] for b in BLOCKED):
                cands.append((r["url"], False))
    for url, wiki in cands:
        if url in seen:
            continue
        seen.add(url)
        site = is_firm_site(url, firm, dom)
        title, text = load_page(fx, url, person, site, render)
        if text:
            evidence += analyse_page(text, title, url, person, is_wiki=wiki, firm_host=dom)
    return decide(evidence, min_conf)


# ------------------------------------------------------------------- driver
def load_partners(args):
    people = json.load(open(DIRECTORY))["people"]
    rows = [p for p in people if p.get("role_bucket") in PARTNER_BUCKETS
            and (not args.firm or p["firm"] == args.firm)
            and (not args.name or args.name.lower() in p["name"].lower())]
    uniq = {}
    for p in rows:                                    # one lookup per (name, firm)
        uniq.setdefault((norm(p["name"]), p["firm"]), p)
    return list(uniq.values())


def save(records):
    OUT_JSON.write_text(json.dumps(list(records.values()), indent=1, ensure_ascii=False), "utf-8")
    with open(OUT_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "name", "firm", "role", "llb", "llm", "confidence", "status", "role_verified", "evidence_url", "snippet"])
        for r in records.values():
            ev = (r.get("evidence") or [{}])[0]
            w.writerow([r["id"], r["name"], r["firm"], r["role"], r.get("llb"), r.get("llm"),
                        r.get("confidence"), r["status"], ev.get("role_verified"), ev.get("url"), ev.get("snippet")])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int)
    ap.add_argument("--firm")
    ap.add_argument("--name", help="substring filter on partner name")
    ap.add_argument("--workers", type=int, default=3)
    ap.add_argument("--results", type=int, default=5, help="search results fetched per query")
    ap.add_argument("--min-confidence", choices=["low", "medium", "high"], default="medium")
    ap.add_argument("--fast", action="store_true", help="skip firm-site and directory queries (3 searches/person)")
    ap.add_argument("--render", choices=["auto", "off", "always"], default="auto",
                    help="headless-browser rendering for JS-built bios: auto (firm sites lacking the bio), off, always")
    ap.add_argument("--refresh", action="store_true", help="redo people already in alma_mater.json")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()

    from concurrent.futures import ThreadPoolExecutor
    done = {} if args.refresh or not OUT_JSON.exists() else {r["id"]: r for r in json.load(open(OUT_JSON))}
    todo = [p for p in load_partners(args) if p["id"] not in done][: args.limit]
    print(f"{len(todo)} partners to research ({len(done)} already done)")
    fx = Fetcher()

    def work(p):
        try:
            res = research(p, fx, args.results, args.min_confidence, args.fast, args.render)
        except Exception as e:                        # never lose a run to one bad page
            res = {"llb": None, "llm": None, "confidence": None, "status": f"error: {e}", "candidates": [], "evidence": []}
        return {"id": p["id"], "name": p["name"], "firm": p["firm"], "role": p["role"], **res}

    with ThreadPoolExecutor(args.workers) as ex:
        for i, rec in enumerate(ex.map(work, todo), 1):
            done[rec["id"]] = rec
            print(f"[{i}/{len(todo)}] {rec['name']} ({rec['firm']}): {rec.get('llb') or '-'} | "
                  f"{rec.get('llm') or '-'} [{rec['status']}]")
            if i % 10 == 0:
                save(done)
    save(done)
    found = sum(1 for r in done.values() if r["status"] == "found")
    print(f"done: {found}/{len(done)} found -> {OUT_JSON.name}, {OUT_CSV.name}")


# ------------------------------------------------------------------ selftest
def selftest():
    P = {"name": "Rahul Sharma", "firm": "Khaitan & Co"}
    ok = True

    def check(label, cond):
        nonlocal ok
        ok &= bool(cond)
        print(("PASS " if cond else "FAIL ") + label)

    prof = ("Rahul Sharma - Partner - Khaitan & Co\nRahul Sharma is a partner at Khaitan & Co.\n"
            "He holds a B.A. LL.B. (Hons.) from NALSAR Hyderabad and an LL.M. from Harvard Law School.")
    ev = analyse_page(prof, "Rahul Sharma | Khaitan & Co", "https://www.khaitanco.com/people/rahul-sharma", P)
    got = {(e["level"], e["school"]) for e in ev}
    check("profile: first degree NALSAR", ("first", "NALSAR Hyderabad") in got)
    check("profile: LL.M Harvard", ("post", "Harvard Law School") in got)
    d = decide(ev)
    check("decide: llb/llm + high confidence", d["llb"] == "NALSAR Hyderabad" and d["llm"] == "Harvard Law School" and d["confidence"] == "high")

    news = ("Rahul Sharma, partner at Khaitan & Co, graduated from NLSIU Bangalore. "
            "He was a visiting faculty at NALSAR Hyderabad.")
    ev = analyse_page(news, "Deal news", "https://example.com/a", P)
    check("sentence: NLSIU via 'graduated'", {e["school"] for e in ev} == {"NLSIU Bangalore"})
    check("teaching context rejected", all(e["school"] != "NALSAR Hyderabad" for e in ev))

    other = "Rahul Sharma of Trilegal holds an LL.B. from Delhi University's Faculty of Law."
    check("identity gate: wrong firm ignored", analyse_page(other, "Rahul Sharma", "https://x.com/b", P) == [])
    check("name absent -> ignored", analyse_page("Amit Rao holds an LLB from NLSIU.", "Amit Rao", "https://x.com/c", P) == [])

    one = [{"school": "NLSIU Bangalore", "level": "first", "snippet": "", "url": "u", "domain": "a.com", "weight": 1}]
    check("single weak mention -> needs_review, not asserted", decide(one)["llb"] is None and decide(one)["status"] == "needs_review")
    two = one + [dict(one[0], domain="b.com", weight=2)]
    check("two domains -> found medium+", decide(two)["llb"] == "NLSIU Bangalore")
    conf = [dict(one[0], weight=2), dict(one[0], school="NALSAR Hyderabad", weight=2, domain="b.com")]
    check("conflict -> blank", decide(conf)["llb"] is None and decide(conf)["status"] == "conflict")
    li = analyse_snippet("Rahul Sharma - Partner - Khaitan & Co | LinkedIn",
                         "Education: NALSAR University of Law · Experience: Khaitan & Co · Location: Mumbai",
                         "https://in.linkedin.com/in/rs", P)
    check("linkedin snippet: NALSAR, weight 1", [(e["school"], e["weight"]) for e in li] == [("NALSAR Hyderabad", 1)])
    check("linkedin alone never asserts", decide(li)["llb"] is None and decide(li)["status"] == "needs_review")
    check("linkedin + chambers agree -> found", decide(li + [dict(li[0], domain="chambers.com", weight=3)])["llb"] == "NALSAR Hyderabad")
    ch = "Rahul Sharma\nKhaitan & Co\nEducation: LLB, National Law School of India University, 1998; LLM, University of Cambridge, 2001"
    ev = analyse_page(ch, "Rahul Sharma - Khaitan & Co - Chambers", "https://chambers.com/lawyer/rahul-sharma", P)
    check("chambers: weight 3, LLB NLSIU + LLM Cambridge",
          {(e["level"], e["school"], e["weight"]) for e in ev} >= {("first", "NLSIU Bangalore", 3), ("post", "Cambridge", 3)})
    other = analyse_snippet("Rahul Sharma - Associate - Trilegal | LinkedIn", "Education: NLSIU", "https://linkedin.com/in/x", P)
    check("linkedin wrong firm ignored", other == [])
    shot = "Rahul Sharma\nPartner\nKhaitan & Co\nEDUCATION\nNational Law University, Jodhpur\nEXPERIENCE\nVisiting faculty, NALSAR"
    ev = analyse_page(shot, "Rahul Sharma | Khaitan & Co", "https://www.khaitanco.com/people/rahul-sharma", P)
    check("bare EDUCATION heading + <li> school (screenshot case)", [(e["school"], e["level"]) for e in ev] == [("NLU Jodhpur", "first")])
    multi = "Rahul Sharma\nKhaitan & Co\nEducation\nLL.B.\nNLSIU Bangalore\nLL.M.\nUniversity of Cambridge\nAwards\nGuest of honour at NALSAR"
    ev = {(e["school"], e["level"]) for e in analyse_page(multi, "Rahul Sharma | Khaitan & Co", "https://khaitanco.com/p", P)}
    check("education section stops at next heading; degrees on separate lines", ev >= {("NLSIU Bangalore", "first")} and not any(s == "NALSAR Hyderabad" for s, _ in ev))
    caps = "Rahul Sharma\nKhaitan & Co\nEDUCATION\nNALSAR\nAWARDS\nNLSIU"
    check("ALL-CAPS school ('NALSAR') is not mistaken for a heading",
          [e["school"] for e in analyse_page(caps, "Rahul Sharma | Khaitan & Co", "https://khaitanco.com/r", P)] == ["NALSAR Hyderabad"])
    PC = {"name": "Rahul Sharma", "firm": "Cyril Amarchand Mangaldas"}
    qual = ("Rahul Sharma\nPartner\nCyril Amarchand Mangaldas\nQualifications\n2013 LL.M., Harvard Law School\n"
            "2011\nB.A., LLB. (Hons.), Army Institute of Law, Mohali\nAdmitted\n2012 Bar Council of Delhi")
    ev = {(e["school"], e["level"]) for e in analyse_page(qual, "Rahul Sharma | Cyril Amarchand Mangaldas", "https://www.cyrilshroff.com/people/rs", PC)}
    check("'Qualifications' heading with year-prefixed degree lines (CAM site)",
          ev == {("Army Institute of Law", "first"), ("Harvard Law School", "post")})
    bare = "Rahul Sharma\nKhaitan & Co\nEducation\nUniversity of Delhi"
    check("bare non-law university under EDUCATION is not asserted", analyse_page(bare, "Rahul Sharma | Khaitan & Co", "https://khaitanco.com/q", P) == [])
    # --- confirming it is the partner we want (firm-site pages only)
    FP = {"name": "Rahul Sharma", "firm": "Trilegal", "role_bucket": "Partner"}
    u = "https://trilegal.com/people/rahul-sharma/"
    page = "Rahul Sharma\n%s\nEducation\nNational Law University, Jodhpur"
    wt = lambda role: [e["weight"] for e in analyse_page(page % role, "Rahul Sharma - Trilegal", u, FP)]
    check("firm profile says Partner -> confirmed, weight 3", wt("Partner") == [3])
    check("firm profile says Senior Associate -> namesake/other person, rejected", wt("Senior Associate") == [])
    check("firm profile with no designation -> kept at weight 2", wt("Mumbai") == [2])
    check("slugs", name_slugs("Aashima Johur") == ["aashima-johur"] and name_slugs("Dr. A. B. Kumar Rao") == ["a-b-kumar-rao", "a-rao"])
    check("firm-site hint", Fetcher.firm_domain(type("X", (), {"_domains": {}})(), "Cyril Amarchand Mangaldas") == "cyrilshroff.com")
    render_selftest(check)
    print("ALL PASSED" if ok else "FAILURES")
    return 0 if ok else 1


def render_selftest(check):
    """Local server: bio injected by JavaScript + /people/<slug>/ URL learning (needs Playwright)."""
    import tempfile, http.server, socketserver
    global CACHE
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        print("SKIP render test (pip install playwright && playwright install chromium)")
        return
    shell = ("<html><head><title>%(n)s | Acme Law</title></head><body><h1>%(n)s</h1><p>Partner, Acme Law</p>"
             "<div id=bio>%(static)s</div><script>setTimeout(function(){document.getElementById('bio').innerHTML="
             "'<h3>Education</h3><ul><li>National Law School of India University</li></ul>'},150)</script></body></html>")
    pages = {"/people/jane-doe/": shell % {"n": "Jane Doe", "static": ""},
             "/people/john-roe/": shell % {"n": "John Roe", "static": ""}}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = pages.get(self.path)
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write((body or "not found").encode())

        def log_message(self, *a):
            pass

    srv = socketserver.TCPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    dom = f"127.0.0.1:{srv.server_address[1]}"
    os.environ["NO_PROXY"] = os.environ["no_proxy"] = "127.0.0.1"
    if Path("/opt/pw-browsers/chromium").exists() and "CHROME_PATH" not in os.environ:
        os.environ["CHROME_PATH"] = "/opt/pw-browsers/chromium"
    old, CACHE = CACHE, Path(tempfile.mkdtemp())
    try:
        fx = Fetcher(delay=0)
        fx.scheme = "http"
        PJ = {"name": "Jane Doe", "firm": "Acme Law", "role_bucket": "Partner"}
        off = find_firm_profile(fx, dom, PJ, render="off")
        check("JS-built bio is invisible without rendering", off == [])
        on = find_firm_profile(fx, dom, PJ, render="auto")
        if fx.can_render is False:
            print("SKIP render assertions (Chromium not launchable here)")
            return
        check("auto-render reads the JS-built bio (NLSIU, role confirmed)",
              [(e["school"], e["level"], e["role_verified"]) for e in on] == [("NLSIU Bangalore", "first", True)])
        check("profile URL pattern learned for the firm", fx._learned.get(dom) == "/people/{s}/")
        PR = {"name": "John Roe", "firm": "Acme Law", "role_bucket": "Partner"}
        check("second person found via learned pattern", [e["school"] for e in find_firm_profile(fx, dom, PR)] == ["NLSIU Bangalore"])
        PN = {"name": "Nobody Here", "firm": "Acme Law", "role_bucket": "Partner"}
        check("absent person -> nothing", find_firm_profile(fx, dom, PN) == [])
    finally:
        CACHE = old
        srv.shutdown()


if __name__ == "__main__":
    sys.exit(main() or 0)
