"""Scrape and cache the DINOloket stratigraphic nomenclator (Boven-Noordzee Groep).

This builds an offline, persistent reference for the approximate depositional
age and environment of the Cenozoic lithostratigraphic formations used by
GeoTOP and REGIS II, sourced from the live, officially maintained nomenclator
rather than a frozen historical report. Network access only happens when
``refresh_nomenclator`` is explicitly requested; ordinary section analysis
only reads the persisted cache.
"""

from __future__ import annotations

from datetime import datetime, timezone
import logging
import re
import time

from bs4 import BeautifulSoup
import requests

import nomenclator_cache

LOGGER = logging.getLogger(__name__)
BASE_URL = "https://www.dinoloket.nl"
GROUP_PATH = "/stratigrafische-nomenclator/boven-noordzee-groep"
# A plain Python/urllib user agent is blocked by the site; a browser-like one is not.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)
REQUEST_DELAY_S = 0.2
FIELD_KEYS = {
    "Status": "status", "Lithologische beschrijving": "lithology",
    "Afzettingsmilieu": "environment", "Definitie ondergrens": "lower_boundary",
    "Definitie bovengrens": "upper_boundary", "Dikte indicatie": "thickness",
    "Regionale correlatie": "regional_correlation", "Ouderdom": "age",
    "Oorsprong naam": "name_origin", "Vorige benaming(en)": "previous_names",
    "Gereviewed door (datum)": "reviewed",
}
SOURCE_CITATION = (
    "TNO - Geologische Dienst Nederland, Stratigrafische Nomenclator van Nederland "
    "(DINOloket), Boven-Noordzee Groep."
)


def _session() -> requests.Session:
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    return session


def discover_formations(session: requests.Session) -> list[dict]:
    """List formation-level (not group/member/bed) links from the group overview page.

    Each menu entry is ``<a><span class="code">NUXX<span class="sr-only">: </span></span> Name</a>``;
    the code is read from its own element rather than inferred from joined text.
    """
    response = session.get(BASE_URL + GROUP_PATH, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    formations, seen = [], set()
    for link in soup.select('a[href^="/stratigrafische-nomenclator/"]'):
        code_span = link.find("span", class_="code")
        href = link.get("href")
        if code_span is None or href == GROUP_PATH:
            continue
        code = code_span.get_text(strip=True).rstrip(":").strip().upper()
        if not re.fullmatch(r"NU[A-Z]{1,4}", code) or code in seen:
            continue
        name = link.get_text(" ", strip=True)
        code_text = code_span.get_text(" ", strip=True)
        if name.startswith(code_text):
            name = name[len(code_text):]
        name = name.lstrip(":").strip()
        seen.add(code)
        formations.append({"code": code, "name": name, "path": href})
    if not formations:
        raise ValueError(
            "No formation-level links found under the Boven-Noordzee Groep page; "
            "the site layout may have changed."
        )
    return formations


def fetch_formation(session: requests.Session, path: str) -> dict:
    """Parse one formation page's labelled fields (DINOloket's Drupal row/field layout)."""
    response = session.get(BASE_URL + path, timeout=30)
    response.raise_for_status()
    soup = BeautifulSoup(response.text, "html.parser")
    heading = soup.find("h1")
    fields = {}
    for row in soup.select(".row.field"):
        label, value = row.select_one(".field-label"), row.select_one(".col-md-8")
        if label is None or value is None:
            continue
        label_text = label.get_text(strip=True)
        value_text = re.sub(r"\s+", " ", value.get_text(" ", strip=True))
        if label_text and value_text:
            fields[label_text] = value_text
    if heading is None or "Code" not in fields:
        raise ValueError(f"Unexpected DINOloket page layout at {path}; could not find Code/heading fields.")
    record = {"code": fields["Code"], "name": heading.get_text(strip=True), "url": BASE_URL + path}
    for label, key in FIELD_KEYS.items():
        if label in fields:
            record[key] = fields[label]
    return record


def scrape_group() -> tuple[list[dict], list[str]]:
    """Fetch formation-level descriptions for the Cenozoic (Boven-Noordzee Groep) succession."""
    with _session() as session:
        formations = discover_formations(session)
        records, errors = [], []
        for index, entry in enumerate(formations):
            if index:
                time.sleep(REQUEST_DELAY_S)
            try:
                records.append(fetch_formation(session, entry["path"]))
            except Exception as error:  # Isolate one failing page from the rest of the batch.
                LOGGER.exception("DINOloket fetch failed for %s", entry["path"])
                errors.append(f"{entry['code']} ({entry['path']}): {type(error).__name__}: {error}")
        if not records:
            raise ValueError("No DINOloket formation pages could be retrieved: " + "; ".join(errors))
        return records, errors


def refresh_nomenclator(payload: dict) -> dict:
    """Explicitly fetch and persist the DINOloket reference. The only network entry point."""
    records, errors = scrape_group()
    retrieved = datetime.now(timezone.utc).isoformat()
    _, _, generation = nomenclator_cache.load("formation", "boven-noordzee-groep")
    nomenclator_cache.store("formation", "boven-noordzee-groep", records, retrieved, generation)
    return {
        "status": "ok", "retrieved_at": retrieved, "formation_count": len(records),
        "failed_formations": errors, "source": SOURCE_CITATION,
    }


def load_reference() -> tuple[list[dict], str | None]:
    """Return the persisted DINOloket formation records without any network access."""
    data, retrieved, _ = nomenclator_cache.load("formation", "boven-noordzee-groep")
    return (data or []), retrieved
