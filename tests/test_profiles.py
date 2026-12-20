"""Offline tests: non-person names, firm hand-overs, and profile corrections."""
import sys
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path[:0] = [str(ROOT / "scraper"), str(ROOT)]

import json  # noqa: E402
from extraction import extract_people, is_non_person_name  # noqa: E402

NOT_PEOPLE = ["Advised Broker", "Advised ICICI Securities", "Advised IHH Healthcare Berhad",
              "Advised Kotak", "Advised SKKY Desserts", "Advised Selling Shareholder",
              "Advised Selling Shareholders", "IIFL Capital", "Axis Capital", "JM Financial"]
PEOPLE = ["Kashish Gupta", "Bhanusri S.", "Erin Malone-Shkurkin", "Chris Dias"]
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

# the built directory holds no non-person and reflects the hand-confirmed corrections
people = json.loads((ROOT / "legal_directory.json").read_text())["people"]
assert not [p["name"] for p in people if is_non_person_name(p["name"])]
kashish = [p for p in people if p["name"] == "Kashish Gupta"]
assert [p["firm"] for p in kashish] == ["Khaitan & Co"] and len(kashish[0]["deals"]) == 3, kashish
assert [p["role"] for p in people if p["name"] == "Erin Malone-Shkurkin"] == ["Associate"]
print("ok")
