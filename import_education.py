"""Build education.json from the research files in the education/ folder.

    git fetch origin education-data && git checkout origin/education-data -- education
    python3 import_education.py

external_profiles.json is keyed by the ids of legal_directory_enriched.json
(a snapshot of the directory), so that file is needed to get name and firm.
Ids are not stable across rebuilds; name + firm is what gets stored.
"""
import csv
import json
import re
from pathlib import Path

from build_directory import canonical_firm

BASE = Path(__file__).parent
SRC = BASE / "education"


def url_in(text):
    m = re.search(r"https?://[^\s()]+(?:\([^\s()]*\))?[^\s()]*", text or "")
    return m.group(0) if m else ""


def entry(name, firm, row, year, source):
    return {"name": name, "firm": canonical_firm(firm), "school": row["first_law_school"],
            "degree": row.get("first_law_degree_as_written", ""), "year": row.get(year, ""),
            "further": row.get("llm_or_further_law", ""), "source_url": url_in(source)}


def main():
    snapshot = json.loads((SRC / "legal_directory_enriched.json").read_text())
    by_id = {str(p["id"]): p for p in snapshot["people"]}
    out = {}
    for pid, row in json.loads((SRC / "external_profiles.json").read_text()).items():
        # "medium" means the firms disagree: possibly a namesake, so leave it
        if row.get("first_law_school") and row["match_confidence"].startswith("high"):
            p = by_id[pid]
            e = entry(p["name"], p["firm"], row, "grad_year", row.get("education_source"))
            out[(e["name"], e["firm"])] = e
    for path in sorted(SRC.glob("*.csv")):
        for row in csv.DictReader(path.open()):
            if row["first_law_school"]:
                e = entry(row["name"], row["firm"], row, "year", row["source_url"])
                out.setdefault((e["name"], e["firm"]), e)
    people = [out[k] for k in sorted(out)]
    (BASE / "education.json").write_text(
        json.dumps({"people": people}, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote education.json: {len(people)} people")


if __name__ == "__main__":
    main()
