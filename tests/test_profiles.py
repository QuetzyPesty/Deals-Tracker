"""Offline tests: non-person names, firm hand-overs, and profile corrections."""
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "scraper"), str(ROOT)]

import json  # noqa: E402
from extraction import extract_people, is_non_person_name  # noqa: E402

NOT_PEOPLE = ["Advised Broker", "Advised ICICI Securities", "Advised IHH Healthcare Berhad",
              "Advised Kotak", "Advised SKKY Desserts", "Advised Selling Shareholder",
              "Advised Selling Shareholders", "IIFL Capital", "Axis Capital", "JM Financial", "Assessment Trainee Lavanya"]
PEOPLE = ["Kashish Gupta", "Bhanusri S.", "Erin Malone-Shkurkin", "Chris Dias", "Lavanya Jha"]
for n in NOT_PEOPLE:
    assert is_non_person_name(n), n
for n in PEOPLE:
    assert not is_non_person_name(n), n

# "S&R Associates Advised ..." is a firm name, not the plural role "Associates"
got = extract_people(["S&R Associates Advised Kotak, Axis Capital and DAM Capital on the IPO."],
                     "S&R Associates")
assert got == [], got

# a new firm's block must not inherit the previous firm
for opener, firm in [("Noerr was the lead counsel for TCS.", "Noerr"),
                     ("Fenwick was the lead counsel for Cisco.", "Fenwick"),
                     ("The Hill Dickinson team was led by", "Hill Dickinson")]:
    paras = ["AZB & Partners advised TCS. The team had Prerak Ved (Partner).",
             opener if opener.startswith("The") else opener,
             "The transaction team was led by Dominik Rompza (Partner)."]
    if opener.startswith("The"):
        paras = [paras[0], opener + " Dominik Rompza (Partner)."]
    got = {p["name"]: p["firm"] for p in extract_people(paras, "AZB & Partners", ["AZB & Partners", "Noerr"])}
    assert got["Dominik Rompza"] == firm, (opener, got)
    assert got["Prerak Ved"] == "AZB & Partners", got

# a firm name written with non-breaking spaces still hands the team over
paras = ["MV Kini advised Smart Roof on this IPO.",
         "Legacy\xa0Law\xa0Offices advised the Book Running Lead Manager on this IPO.",
         "The transaction team comprised of Surbhi Narang (Partner) and Priya Kataria (Associate Partner)."]
got = {p["name"]: p["firm"] for p in extract_people(paras, "MV Kini", ["MV Kini", "Legacy Law Offices"])}
assert got == {"Surbhi Narang": "Legacy Law Offices", "Priya Kataria": "Legacy Law Offices"}, got

# the built directory holds no non-person and reflects the hand-confirmed corrections
people = json.loads((ROOT / "legal_directory.json").read_text())["people"]
assert not [p["name"] for p in people if is_non_person_name(p["name"])]
kashish = [p for p in people if p["name"] == "Kashish Gupta"]
assert [p["firm"] for p in kashish] == ["Khaitan & Co"] and len(kashish[0]["deals"]) == 3, kashish
assert [p["role"] for p in people if p["name"] == "Erin Malone-Shkurkin"] == ["Associate"]
# money that is not the deal size
from extraction import extract_deal_value  # noqa: E402
for text, want in [
        ("A trust bank with assets under management (AUM) of more than USD 800 billion, on its investment.", None),
        ("The deal gives access to a business with approximately Rs 280 crore in assets under management.", None),
        ("IPO of equity shares of face value of INR 2 each, aggregating up to INR 5,000 million.", "up to INR 5,000 million"),
        ("The acquisition was for ₹280 crore.", "₹280 crore")]:
    got = extract_deal_value("A advises B", [text])
    assert (got and got["raw"]) == want, (text, got)

# education attaches on name and firm, and Hogan Lovells is one firm
education = json.loads((ROOT / "education.json").read_text())["people"]
assert len([p for p in people if p.get("education")]) >= 0.95 * len(education)
assert not [p for p in people if p["firm"] == "Hogan Lovells"]
# hand-confirmed corrections: folded entries are gone, and after a move the old
# deals stay credited to the former firm
corrections = json.loads((ROOT / "profile_corrections.json").read_text())
for entry in corrections["same_person"]:
    keys = {(p["name"], p["firm"]) for p in people}
    keep = (entry["keep"]["name"], entry["keep"]["firm"])
    assert keep in keys, keep
    assert not [o for o in entry["also"] if (o["name"], o["firm"]) in keys], entry
for r in corrections["role"]:
    assert [p["role"] for p in people if (p["name"], p["firm"]) == (r["name"], r["firm"])] == [r["role"]], r
ankita = next(p for p in people if p["name"] == "Ankita Kumar")
assert [d.get("at_firm") for d in ankita["deals"]] == ["Shardul Amarchand Mangaldas & Co"], ankita
# name variants merge; different initials or spellings do not
from build_directory import same_name_variant
for a, b, want in [("Yash Ashar", "Yash J. Ashar", True), ("Sheldon D'souza", "Sheldon Dsouza", True),
                   ("Rohan Arora", "Rohan Mahendar Arora", True), ("Yash A. Ashar", "Yash J. Ashar", False),
                   ("Ankit Kumar", "Ankita Kumar", False), ("Sajjan Singh", "Sajjan Singh Chouhan", False)]:
    assert same_name_variant(a, b) is want, (a, b)
assert [p["name"] for p in people if p["name"].startswith("Yash") and "Ashar" in p["name"]] == ["Yash J. Ashar"]
# owner-confirmed: split, move out of a law firm, and aliases are remembered
def one(name, firm):
    (p,) = [p for p in people if p["name"] == name and p["firm"] == firm]
    return p
JSA = "JSA Advocates & Solicitors"
assert len(one("Harshil Kakkar", JSA)["deals"]) == 2 and len(one("Riddhi Sri", JSA)["deals"]) == 1
jay = one("Jay Bhaskar Sharma", "Tata Motors")
assert {d["at_firm"] for d in jay["deals"]} == {"Cyril Amarchand Mangaldas"} and "Tata Motors" in jay["note"]
assert not [p for p in people if p["name"] == "Arsha Jha"]
aliases = json.loads((ROOT / "profile_aliases.json").read_text())["same_person"]
assert any({"name": "Yash J Ashar", "firm": "Cyril Amarchand Mangaldas"} in e["also"] for e in aliases)
from build_directory import remember_aliases
old = [{"keep": {"name": "A B", "firm": "F"}, "also": [{"name": "A. B", "firm": "F"}]}]
assert remember_aliases(old, []) == old and len(remember_aliases(old, old)) == 1
print("ok")
