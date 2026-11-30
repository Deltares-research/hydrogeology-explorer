"""DINOloket stratigraphic nomenclator scraping and persistence, without real network access."""

import test_support  # noqa: F401  (must come first: selects test_config.toml)
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import dino_nomenclator as dino
import nomenclator_cache


class FakeResponse:
    def __init__(self, text: str, status: int = 200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        if self.status_code >= 400:
            raise dino.requests.HTTPError(f"HTTP {self.status_code}")


GROUP_HTML = """
<html><body>
<nav aria-label="Nomenclator menu">
<a href="/stratigrafische-nomenclator/boven-noordzee-groep"><span class="code">NU<span class="sr-only">: </span></span> Boven-Noordzee Groep</a>
<a href="/stratigrafische-nomenclator/formatie-van-kreftenheye"><span class="code">NUKR<span class="sr-only">: </span></span> Formatie van Kreftenheye</a>
<a href="/stratigrafische-nomenclator/eem-formatie"><span class="code">NUEE<span class="sr-only">: </span></span> Eem Formatie</a>
<a href="/stratigrafische-nomenclator/eem-formatie"><span class="code">NUEE<span class="sr-only">: </span></span> Eem Formatie</a>
<a href="/stratigrafische-nomenclator/midden-noordzee-groep"><span class="code">NM<span class="sr-only">: </span></span> Midden-Noordzee Groep</a>
</nav>
</body></html>
"""


def formation_html(code: str, name: str, age: str, environment: str, extra: str = "") -> str:
    return f"""
<html><body>
<h1>{name}</h1>
<div class="row field"><div class="col-md-4 field-label">Code</div><div class="col-md-8"><div>{code}</div></div></div>
<div class="row field"><div class="col-md-4 field-label">Ouderdom</div><div class="col-md-8"><div><p>{age}</p></div></div></div>
<div class="row field"><div class="col-md-4 field-label">Afzettingsmilieu</div><div class="col-md-8"><div><p>{environment}</p></div></div></div>
{extra}
</body></html>
"""


class DiscoverFormationsTests(unittest.TestCase):
    def test_filters_group_self_link_duplicates_and_sibling_groups(self):
        session = type("S", (), {"get": lambda self, url, timeout: FakeResponse(GROUP_HTML)})()
        formations = dino.discover_formations(session)
        self.assertEqual(
            [(f["code"], f["path"]) for f in formations],
            [("NUKR", "/stratigrafische-nomenclator/formatie-van-kreftenheye"),
             ("NUEE", "/stratigrafische-nomenclator/eem-formatie")],
        )

    def test_raises_if_layout_changed_and_nothing_is_found(self):
        session = type("S", (), {"get": lambda self, url, timeout: FakeResponse("<html></html>")})()
        with self.assertRaisesRegex(ValueError, "site layout may have changed"):
            dino.discover_formations(session)


class FetchFormationTests(unittest.TestCase):
    def test_parses_known_fields_and_url(self):
        html = formation_html(
            "NUKR", "Formatie van Kreftenheye", "laat-Saalien - Holoceen.",
            "Vlechtend en meanderend fluviatiel (Rijn).",
            '<div class="row field"><div class="col-md-4 field-label">Vorige benaming(en)</div>'
            '<div class="col-md-8"><div><p>Formatie van Kreftenheye cf. Doppert et al. (1975).</p></div></div></div>',
        )
        session = type("S", (), {"get": lambda self, url, timeout: FakeResponse(html)})()
        record = dino.fetch_formation(session, "/stratigrafische-nomenclator/formatie-van-kreftenheye")
        self.assertEqual(record["code"], "NUKR")
        self.assertEqual(record["name"], "Formatie van Kreftenheye")
        self.assertEqual(record["url"], dino.BASE_URL + "/stratigrafische-nomenclator/formatie-van-kreftenheye")
        self.assertEqual(record["age"], "laat-Saalien - Holoceen.")
        self.assertIn("fluviatiel", record["environment"])
        self.assertIn("Doppert", record["previous_names"])

    def test_raises_on_unexpected_layout(self):
        session = type("S", (), {"get": lambda self, url, timeout: FakeResponse("<html><body>No fields here</body></html>")})()
        with self.assertRaisesRegex(ValueError, "Unexpected DINOloket page layout"):
            dino.fetch_formation(session, "/stratigrafische-nomenclator/formatie-van-kreftenheye")


class ScrapeGroupTests(unittest.TestCase):
    def test_isolates_one_failing_page_and_reports_it(self):
        pages = {
            dino.BASE_URL + dino.GROUP_PATH: FakeResponse(GROUP_HTML),
            dino.BASE_URL + "/stratigrafische-nomenclator/formatie-van-kreftenheye": FakeResponse(
                formation_html("NUKR", "Formatie van Kreftenheye", "Saalien.", "Fluviatiel."),
            ),
            dino.BASE_URL + "/stratigrafische-nomenclator/eem-formatie": FakeResponse("broken", status=500),
        }

        def fake_get(self, url, timeout):
            return pages[url]
        with patch.object(dino.requests.Session, "get", fake_get), patch.object(dino.time, "sleep"):
            records, errors = dino.scrape_group()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["code"], "NUKR")
        self.assertEqual(len(errors), 1)
        self.assertIn("NUEE", errors[0])

    def test_raises_if_every_formation_page_fails(self):
        def fake_get(self, url, timeout):
            if url == dino.BASE_URL + dino.GROUP_PATH:
                return FakeResponse(GROUP_HTML)
            return FakeResponse("broken", status=500)
        with patch.object(dino.requests.Session, "get", fake_get), patch.object(dino.time, "sleep"):
            with self.assertRaisesRegex(ValueError, "No DINOloket formation pages could be retrieved"):
                dino.scrape_group()


class RefreshAndPersistenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(nomenclator_cache, "CACHE_PATH", Path(directory.name) / "dino.sqlite3")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_refresh_persists_and_is_reloadable_without_network(self):
        records = [{"code": "NUKR", "name": "Formatie van Kreftenheye", "url": "u", "age": "Saalien.", "environment": "Fluviatiel."}]
        with patch.object(dino, "scrape_group", return_value=(records, [])):
            result = dino.refresh_nomenclator({})
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["formation_count"], 1)
        self.assertEqual(result["failed_formations"], [])
        self.assertIn("DINOloket", result["source"])
        with patch.object(dino, "scrape_group", side_effect=AssertionError("Must not re-scrape to read the reference")):
            loaded, retrieved_at = dino.load_reference()
        self.assertEqual(loaded, records)
        self.assertEqual(retrieved_at, result["retrieved_at"])

    def test_empty_cache_returns_no_records_without_network(self):
        with patch.object(dino, "scrape_group", side_effect=AssertionError("Must not scrape for an empty read")):
            loaded, retrieved_at = dino.load_reference()
        self.assertEqual(loaded, [])
        self.assertIsNone(retrieved_at)


if __name__ == "__main__":
    unittest.main()
