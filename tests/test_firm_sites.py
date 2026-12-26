"""Offline tests: reading firm people pages and filling gaps from them (SPEC 14)."""
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "scraper"), str(ROOT)]

from scrape_firm_sites import education, keep_old_if_thin, parse  # noqa: E402
from build_directory import attach_firm_profiles  # noqa: E402

# the first law degree wins over a later one; an unknown school stays blank
e = education(["LL.M., Harvard Law School (2015)", "B.A. LL.B., NALSAR University of Law, 2008-2013"])
assert (e["school"], e["year"]) == ("NALSAR Hyderabad", "2013") and "Harvard" in e["further"], e
assert education(["Diploma in Securities Law, Government Law College, Mumbai",
                  "LL.B., ILS Law College, Pune (2006)"])["school"] == "ILS Pune"
assert education(["LL.B., Some Unheard Of College"]) == {}
assert education(["LL.M., National Law School of India University"]) == {}

def page(name, body):
    return f'<meta property="og:title" content="{name} | Firm"><body>{body}</body>'

got = parse("sam", "u", page("A B", '<h1 class="asl-page-title">Asha Rao</h1><p>Partner</p>'
                             "<h4>Education</h4><p>B.S.L. LL.B., ILS Law College, Pune</p>"))
assert (got["name"], got["role"], got["school"]) == ("Asha Rao", "Partner", "ILS Pune"), got
got = parse("khaitan", "u", page("x", '<div class="card-info"><h2>Ravi Sen </h2><span>Mumbai</span>'
                                 "<span>Counsel</span></div>"))
assert (got["name"], got["role"]) == ("Ravi Sen", "Counsel") and "school" not in got, got
got = parse("azb", "u", page("Meera Iyer", '<div class="people-detail-section"><h1>Meera Iyer</h1>'
                             "<p>Senior Partner</p></div>"))
assert got["role"] == "Senior Partner", got

got = parse("trilegal", "u", page("x", '<script type="application/ld+json">{"@type": "Person", "name": "Kiran Das", '
                                 '"jobTitle": "Partner - Real Estate"}</script><h4>Education</h4><p>Some College</p>'
                                 "<h4>Admissions</h4><p>Amity University</p>"))
assert (got["name"], got["role"]) == ("Kiran Das", "Partner - Real Estate") and "school" not in got, got

assert keep_old_if_thin([1] * 10, [1] * 3) == [1] * 10 and keep_old_if_thin([1] * 10, [2] * 9) == [2] * 9

K, S = "Khaitan & Co", "Shardul Amarchand Mangaldas & Co"

def person(i, name, firm, role=None, **extra):
    return {"id": i, "name": name, "firm": firm, "role": role, "role_bucket": role, "deals": [{}], **extra}

people = [person(1, "Ravi Kumar Sen", K), person(2, "Asha Rao", K, "Associate",
                 education={"school": "NUJS Kolkata"}),
          person(3, "Nisha Mehra", S, "Partner"), person(4, "Ankit Verma", K)]
site = lambda name, firm=K, **kw: {"name": name, "firm": firm, "url": "https://x/" + name, **kw}
merges = [{"keep": {"name": "Jay Sharma", "firm": "Tata Motors"},
           "also": [{"name": "Jay Sharma", "firm": K}]}]
report = attach_firm_profiles(people, [
    site("Ravi Sen", role="Partner", school="ILS Pune"),       # same person: gaps filled
    site("Asha Rao", role="Partner", school="NLSIU Bangalore"),  # held values are kept
    site("Ankita Verma"),                                       # too close to call
    site("Nisha Mehra"),                                        # listed at another firm
    site("Jay Sharma"),                                         # recorded as having left
    site("Zoya Khan", role="Associate"),                        # new
], merges)
by = {p["name"]: p for p in people}
ravi, asha = by["Ravi Kumar Sen"], by["Asha Rao"]
assert (ravi["role"], ravi["education"]["school"]) == ("Partner", "ILS Pune") and ravi["profile_url"]
assert (asha["role"], asha["education"]["school"]) == ("Associate", "NUJS Kolkata")
assert [r["name"] for r in report["title_differs"]] == ["Asha Rao"]
assert [r["site_name"] for r in report["possible_duplicate"]] == ["Ankita Verma"]
assert sorted(r["name"] for r in report["firm_differs"]) == ["Jay Sharma", "Nisha Mehra"]
assert report["added"] == 1 and by["Zoya Khan"]["deals"] == [] and len(people) == 5
# a pair reviewed as two people is no longer held back
report = attach_firm_profiles(people, [site("Ankita Verma")], merges,
                              [{"firm": K, "name": "Ankita Verma", "not": ["Ankit Verma"]}])
assert report["added"] == 1 and not report["possible_duplicate"]
print("ok")
