"""Release metadata agrees with itself.

The version is written in several places a user reads - the package, the
citation file, the README's BibTeX and install line, the changelog - and a
copy that drifts names a release that never existed. Every DOI cited must be
in the citation registry the scheduled check reads, and every product the
catalog fetches from must be in the README's "What to cite" table.
"""

import csv
import json
import re
from pathlib import Path

import pydatamatch
from pydatamatch.variables import COPERNICUS_VARIABLES, product_url

ROOT = Path(__file__).resolve().parents[1]
VERSION = pydatamatch.__version__


def read(name):
    return (ROOT / name).read_text(encoding="utf-8")


def cff_field(field):
    found = re.search(rf"^{field}:\s*\"?([^\"\n]+)\"?\s*$", read("CITATION.cff"), re.M)
    assert found, f"CITATION.cff has no {field}"
    return found.group(1)


def test_citation_file_names_this_version():
    assert cff_field("version") == VERSION
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", cff_field("date-released"))


def test_changelog_leads_with_this_version():
    first = next(line for line in read("NEWS.md").splitlines() if line.startswith("# "))
    assert first == f"# pydatamatch {VERSION}"


def test_readme_names_this_version():
    readme = read("README.md")
    assert f"pydatamatch@v{VERSION}" in readme
    assert re.findall(r"version\s*=\s*\{([^}]+)\}", readme) == [VERSION]


def test_titles_agree():
    title = cff_field("title")
    assert json.loads(read(".zenodo.json"))["title"] == title
    assert f"title   = {{{title}}}" in read("README.md")


def registry():
    with open(ROOT / "tools" / "citations.csv", newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def test_every_cited_doi_is_in_the_registry():
    registered = {row["doi"].lower() for row in registry() if row["doi"]}
    text = "\n".join(
        [read("README.md"), read("NEWS.md"), read("CITATION.cff")]
        + [p.read_text(encoding="utf-8") for p in (ROOT / "src").rglob("*.py")]
    )
    # The pattern and the template rule are the shared citation engine's
    # (chross22/distsamp, tools/citation-checks.R), so this test and the
    # scheduled check agree on what counts as a cited DOI: the Copernicus
    # form "DOI: 10.48670/moi-xxxxx" is an instruction, not a reference.
    found = re.findall(r"10\.[0-9]{4,9}/[^\s\"'<>)\]},;`*_]+", text)
    found = {re.sub(r"[.,;:>`)\]]+$", "", d).lower() for d in found}
    cited = {d for d in found if not re.search(r"\.{3}|x{4,}|X{4,}", d)}
    assert cited - registered == set()
    assert cited, "no DOIs found; the scan is broken"


def test_every_catalog_product_is_in_what_to_cite():
    section = read("README.md").split("#### What to cite", 1)[1].split("\n#### ", 1)[0]
    products = {entry.product_id for entry in COPERNICUS_VARIABLES.values()}
    missing = {p for p in products if f"`{p}`" not in section}
    assert missing == set()


def test_product_url():
    assert product_url("GLOBAL_MULTIYEAR_PHY_001_030") == (
        "https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_PHY_001_030/description"
    )
