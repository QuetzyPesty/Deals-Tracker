"""Name, title, first law degree and profile link from firm people pages.

    python3 scraper/scrape_firm_sites.py          # writes firm_profiles.json

Only firms whose sites answer a plain request. Trilegal's terms of use forbid
scraping; it is read at the owner's decision. JSA sits behind a bot check and is
not fetched. Nothing else from a profile (bio, photo, contacts) is stored.
"""
import html
import json
import re
import time
from pathlib import Path
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

OUT = Path(__file__).parent.parent / "firm_profiles.json"
UA = "research-client/0.1 (directory research)"
DELAY = 1.0

FIRMS = {
    "sam": "Shardul Amarchand Mangaldas & Co",
    "khaitan": "Khaitan & Co",
    "azb": "AZB & Partners",
    "trilegal": "Trilegal",
}
ROOTS = {
    "sam": "https://www.amsshardul.com",
    "khaitan": "https://www.khaitanco.com",
    "azb": "https://www.azbpartners.com",
    "trilegal": "https://trilegal.com",
}
TITLE = re.compile(r"Partner|Counsel|Associate|Chairman|Chairperson|Director|Advisor|Head|Leader")
# the sites also list HR, IT and finance staff: only these titles mark a lawyer
LAWYER = re.compile(r"Partner|Counsel|Associate|Chairman|Chairperson|Advisor|Practice Head|"
                    r"Director, Corporate and Commercial")

# (pattern, school as education.json spells it); first match wins
SCHOOLS = [(re.compile(p, re.I), s) for p, s in [
    (r"National Law School of India|NLSIU", "NLSIU Bangalore"),
    (r"NALSAR|National Academy of Legal Studies", "NALSAR Hyderabad"),
    (r"National University of Juridical|\bNUJS\b", "NUJS Kolkata"),
    (r"National Law University,? *(of )?Jodhpur|NLU,? Jodhpur", "NLU Jodhpur"),
    (r"National Law University,? *(of )?Delhi|NLU,? Delhi", "NLU Delhi"),
    (r"National Law University,? *(of )?Odisha|NLU,? Odisha", "NLU Odisha"),
    (r"Gujarat National Law|\bGNLU\b", "GNLU Gandhinagar"),
    (r"National Law Institute University|\bNLIU\b", "NLIU Bhopal"),
    (r"Hidayatullah|\bHNLU\b", "HNLU Raipur"),
    (r"Advanced Legal Studies|\bNUALS\b", "NUALS Kochi"),
    (r"Rajiv Gandhi National University of Law|\bRGNUL\b", "RGNUL Patiala"),
    (r"Lohiya|\bRMLNLU\b", "RMLNLU Lucknow"),
    (r"Symbiosis", "Symbiosis Pune"),
    (r"Government Law College.*(Mumbai|Bombay)|GLC,? Mumbai", "GLC Mumbai"),
    (r"\bILS\b", "ILS Pune"),
    (r"Amity", "Amity"),
    (r"Indraprastha|\bGGSIP", "GGSIPU Delhi"),
    (r"Campus Law Cent|Law Centre.*Delhi|(Faculty of Law|University) *(,|of) *Delhi|Delhi University",
     "Delhi University"),
    (r"Christ (University|College)", "Christ University"),
    (r"Army Institute of Law", "Army Institute of Law"),
    (r"Nirma", "Nirma University"),
    (r"Jindal", "Jindal Global Law School"),
    (r"Bharati Vidyapeeth", "Bharati Vidyapeeth Pune"),
    (r"\bK\.? ?C\.? (Law )?College", "KC Law College Mumbai"),
    (r"London School of Economics", "LSE (UK)"),
    (r"University of Cambridge|Cambridge University", "Cambridge (UK)"),
    (r"University of Oxford|Oxford University", "Oxford (UK)"),
    # a university alone, only where the line names no college of its own
    (r"^(?!.*College).*(University of (Mumbai|Bombay)|(Mumbai|Bombay) University)",
     "Mumbai University (college not named)"),
    (r"^(?!.*College).*(University of Pune|Pune University)", "Pune University (college not named)"),
    (r"^(?!.*College).*(University of Calcutta|Calcutta University)", "Calcutta University"),
    (r"^(?!.*College).*Bangalore University", "Bangalore University"),
]]
FURTHER = re.compile(r"LL\.? ?M|Master|Diploma|Certificate|Program|Ph\.?D|B\.? ?C\.? ?L\b", re.I)
FIRST_DEGREE = re.compile(r"L\.? ?L\.? ?B|\bB\.? ?L\.?\b|Bachelor of L", re.I)


def education(lines):
    """The first law degree among a profile's education lines, or {} when the
    school is not one we recognise: a blank is better than a wrong filter."""
    first = [l for l in lines if not FURTHER.search(l)]
    for line in sorted(first, key=lambda l: not FIRST_DEGREE.search(l)):
        school = next((s for p, s in SCHOOLS if p.search(line)), None)
        if school:
            years = re.findall(r"\b(?:19|20)\d\d\b", line)
            further = next((l for l in lines if re.search(r"LL\.? ?M|Master of L", l, re.I)), "")
            return {"school": school, "degree": line, "year": years[-1] if years else "",
                    "further": further}
    return {}


def parse(key, url, page):
    s = BeautifulSoup(page, "lxml")
    og = (s.find("meta", property="og:title") or {}).get("content", "")
    name, role = re.split(r"\s*[|–]\s*| - ", og)[0].strip(), None
    if key == "khaitan" and (card := s.select_one(".card-info")):
        if card.find("h2"):
            name = card.find("h2").get_text(strip=True)
        for part in card.stripped_strings:
            first = part.split("\n")[0].strip()
            if len(first) < 60 and TITLE.search(first) and first != name:
                role = first
                break
    if key == "sam" and (h := s.select_one(".asl-page-title")):
        name = h.get_text(strip=True)
        found = h.find_next(string=TITLE)
        role = found.strip() if found and len(found.strip()) < 60 else None
    if key == "azb" and (box := s.select_one(".people-detail-section")):
        parts = list(box.stripped_strings)
        if name in parts[:-1]:
            role = parts[parts.index(name) + 1]
    if key == "trilegal":   # schema.org Person block
        for block in s.find_all("script", type="application/ld+json"):
            found = re.search(r'"@type"\s*:\s*"Person"\s*,\s*"name"\s*:\s*"([^"]*)".*?'
                              r'"jobTitle"\s*:\s*"([^"]*)"', block.string or "", re.S)
            if found:
                name, role = found.groups()
    for tag in s(["script", "style", "noscript", "nav", "footer"]):
        tag.decompose()
    text = re.sub(r"\s*\n\s*", "\n", s.get_text("\n", strip=True))
    block = re.search(r"\n(?:Education|Qualifications)\n((?:[^\n]*(?:\n|$)){1,6})", text, re.I)
    lines = []
    for line in block.group(1).split("\n") if block else []:
        if re.match(r"(Admissions|Select|Recognition|Location|Expertise)", line.strip()):
            break   # the next section: client names are not schools
        if line.strip():
            lines.append(line.strip())
    name = re.sub(r"\s+", " ", re.sub("[\u200b-\u200d\ufeff]", "", html.unescape(name))).strip()
    role = html.unescape(role).strip() if role else None
    return {"name": name, "firm": FIRMS[key],
            "role": role if role and len(role) < 90 and TITLE.search(role) else None,
            "url": url, **education(lines)}


class Site:
    def __init__(self, key):
        self.key, self.last = key, 0.0
        self.session = requests.Session()
        self.session.headers["User-Agent"] = UA
        self.robots = RobotFileParser()
        self.robots.parse(self.get(ROOTS[key] + "/robots.txt", check=False).text.splitlines())

    def get(self, url, check=True):
        if check and not self.robots.can_fetch(UA, url):
            raise PermissionError(f"robots.txt disallows {url}")
        time.sleep(max(0.0, self.last + DELAY - time.time()))
        response = self.session.get(url, timeout=25)
        self.last = time.time()
        if response.status_code in (403, 429):
            raise PermissionError(f"{response.status_code} from {url}: stopping this site")
        return response

    def profile_urls(self):
        root = ROOTS[self.key]
        if self.key == "khaitan":   # its sitemap is stale, the listing is not
            page = self.get(root + "/people").text
            return [root + p for p in sorted(set(re.findall(r"/people/[a-z0-9.-]+", page)))]
        sitemap = {"sam": "/team-sitemap.xml", "azb": "/people-post-sitemap.xml",
                   "trilegal": "/people-sitemap.xml"}[self.key]
        found = re.findall(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>",
                           self.get(root + sitemap).text)
        return sorted({u for u in found if re.search(r"/(team|people-post|people)/[^/]+/?$", u)})


def keep_old_if_thin(old, new):
    """A layout change or outage must not wipe a firm that was read before."""
    return old if len(new) < 0.8 * len(old) else new


def main():
    previous = json.loads(OUT.read_text())["people"] if OUT.exists() else []
    people = []
    for key, firm in FIRMS.items():
        rows = []
        try:
            site = Site(key)
            urls = site.profile_urls()
            for url in urls:
                try:
                    response = site.get(url)
                except requests.RequestException as e:
                    print(f"  {url}: {type(e).__name__}")
                    continue
                if response.status_code == 200:
                    row = parse(key, url, response.content)
                    if len(row["name"].split()) > 1 and LAWYER.search(row["role"] or ""):
                        rows.append(row)
        except (PermissionError, requests.RequestException) as e:
            print(f"{firm}: {e}")
            rows = []
        old = [p for p in previous if p["firm"] == firm]
        kept = keep_old_if_thin(old, rows)
        print(f"{firm}: {len(rows)} read, {len(kept)} stored, "
              f"{sum(bool(r.get('role')) for r in kept)} titles, "
              f"{sum(bool(r.get('school')) for r in kept)} schools", flush=True)
        people += kept
    OUT.write_text(json.dumps({"people": sorted(people, key=lambda p: (p["firm"], p["name"], p["url"]))},
                              indent=1, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
