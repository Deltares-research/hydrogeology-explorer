"""DINOloket-sourced depositional interpretation, without network or model reads."""
import test_support  # noqa: F401  (must come first: selects test_config.toml)
import json
import unittest
from unittest.mock import patch

import geology_section as geology
import test_geology_viewer as fixtures

REFERENCE_FIXTURE = [
    {"code": "NUKR", "name": "Formatie van Kreftenheye",
     "url": "https://www.dinoloket.nl/stratigrafische-nomenclator/formatie-van-kreftenheye",
     "age": "laat Midden Pleistoceen (laat-Saalien) - vroeg Holoceen.",
     "environment": "Vlechtend en meanderend fluviatiel (Rijn), inclusief geul en riviervlakte.",
     "previous_names": "Formatie van Kreftenheye cf. Doppert et al. (1975)."},
    {"code": "NUEE", "name": "Eem Formatie",
     "url": "https://www.dinoloket.nl/stratigrafische-nomenclator/eem-formatie",
     "age": "Eemien.", "environment": "Ondiep marien en kustnabij."},
    {"code": "NUDR", "name": "Formatie van Drente",
     "url": "https://www.dinoloket.nl/stratigrafische-nomenclator/formatie-van-drente",
     "age": "Saalien.", "environment": "Glaciaal: grondmorene, fluvioglaciaal en glaciolacustrien."},
    {"code": "NUNA", "name": "Formatie van Naaldwijk",
     "url": "https://www.dinoloket.nl/stratigrafische-nomenclator/formatie-van-naaldwijk",
     "age": "Holoceen.", "environment": "Marien, kustnabij, getijde en kustduin."},
    {"code": "NUPZ", "name": "Formatie van Peize",
     "url": "https://www.dinoloket.nl/stratigrafische-nomenclator/formatie-van-peize",
     "age": "Vroeg Pleistoceen.", "environment": "Fluviatiel (Baltische rivieren)."},
]


class DepositionTests(unittest.TestCase):
    def test_reference_not_loaded_reports_unavailable_without_fabricating_data(self):
        with patch.object(geology.dino_nomenclator, "load_reference", return_value=([], None)):
            result = geology.depositional_context({
                "geotop": {"status": "ok", "rows": [{"code": 4050, "name": "Kreftenheye Formation [KR]"}]},
                "regis": {"status": "error", "error": "unavailable"},
            })
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual(result["units"], [])
        self.assertIn("Load stratigraphic reference", result["message"])
        json.dumps(result, allow_nan=False)

    def test_present_units_resolve_dinoloket_age_environment_url_and_ka_translation(self):
        with patch.object(geology.dino_nomenclator, "load_reference", return_value=(REFERENCE_FIXTURE, "2026-11-12T00:00:00Z")):
            result = geology.depositional_context({
                "geotop": {"status": "ok", "rows": [
                    {"code": 4050, "name": "Kreftenheye Formation [KR]"},
                    {"code": 4110, "name": "Eem Formation [EE]"},
                ]},
                "regis": {"status": "ok", "layers": [
                    {"code": "NUKRz1", "name": "Kreftenheye Formation"},
                    {"code": "NUKRk1", "name": "Kreftenheye Formation"},
                    {"code": "NUDRk1", "name": "Drente Formation"},
                ]},
            })
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["retrieved_at"], "2026-11-12T00:00:00Z")
        self.assertIn("DINOloket", result["source"])
        self.assertEqual(len(result["units"]), 3)
        kr, eem, dr = result["units"]
        self.assertIn("laat-Saalien", kr["age"])
        self.assertIn("ka BP", kr["age"])
        self.assertIn("fluviatiel", kr["environment"])
        self.assertEqual(kr["model_units"], ["GeoTOP 4050", "REGIS NUKRz1", "REGIS NUKRk1"])
        self.assertEqual(kr["url"], "https://www.dinoloket.nl/stratigrafische-nomenclator/formatie-van-kreftenheye")
        self.assertIn("Doppert", kr["previous_names"])
        self.assertIn("Eemien", eem["age"])
        self.assertIn("marien", eem["environment"])
        self.assertIn("Glaciaal", dr["environment"])
        self.assertIn("not dating", result["limitations"])
        self.assertIn("not a numerical bound stated by DINOloket", result["limitations"])
        self.assertIn("marine origin does not establish", result["limitations"])
        json.dumps(result, allow_nan=False)

    def test_holocene_members_inherit_parent_age_but_not_marine_environment(self):
        with patch.object(geology.dino_nomenclator, "load_reference", return_value=(REFERENCE_FIXTURE, "r")):
            result = geology.depositional_context({
                "geotop": {"status": "ok", "rows": [
                    {"code": 1020, "name": "Naaldwijk Formation [NASC]"},
                    {"code": 1040, "name": "Naaldwijk Formation [NAZA]"},
                    {"code": 1100, "name": "Naaldwijk Formation [NAWO]"},
                ]},
                "regis": {"status": "error", "error": "Source unavailable"},
            })
        dune, beach, coastal = result["units"]
        self.assertIn("Holoceen", dune["age"])
        self.assertEqual(dune["environment"], "Aeolian coastal-dune deposits.")
        self.assertEqual(beach["environment"], "Beach deposits.")
        self.assertIn("Marien", coastal["environment"])
        self.assertEqual(dune["url"], beach["url"])

    def test_unresolved_and_composite_units_are_explicit_not_guessed(self):
        with patch.object(geology.dino_nomenclator, "load_reference", return_value=(REFERENCE_FIXTURE, "r")):
            result = geology.depositional_context({
                "geotop": {"status": "ok", "rows": [{"code": 9999, "name": "Untranslated stratigraphic code 9999"}]},
                "regis": {"status": "ok", "layers": [
                    {"code": "NUPZ-WAz1", "name": "Peize-Waalre formations"},
                    {"code": "NUKRBXDEz1", "name": "Kreftenheye / Boxtel combined unit"},
                ]},
            })
        self.assertEqual(len(result["units"]), 3)
        unresolved = next(u for u in result["units"] if u["name"] == "Untranslated stratigraphic code 9999")
        self.assertIn("Not resolved", unresolved["age"])
        composite = next(u for u in result["units"] if "Peize" in u["name"])
        self.assertIn("Fluviatiel", composite["environment"])
        self.assertIn("Not resolved: reference does not include NUWA", composite["environment"])
        # NUKR is present but NUBX is not in this fixture; only the unresolved half is explicit.
        partially_resolved = next(u for u in result["units"] if "Kreftenheye" in u["name"] and "Unresolved" in u["name"])
        self.assertIn("fluviatiel", partially_resolved["environment"])
        self.assertIn("Not resolved: reference does not include NUBX", partially_resolved["environment"])
        self.assertIn("composite regis codes combine", result["limitations"].lower())

    def test_no_intersecting_units_do_not_produce_spurious_deposits(self):
        with patch.object(geology.dino_nomenclator, "load_reference", return_value=(REFERENCE_FIXTURE, "r")):
            result = geology.depositional_context({
                "geotop": {"status": "ok", "rows": []},
                "regis": {"status": "error", "error": "Unavailable"},
            })
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["units"], [])

    def test_existing_disk_sections_gain_context_without_refetching_or_invalidating(self):
        fixtures.isolate_geology_cache(self)
        payload = fixtures.request_payload()
        stored = {"status": "ok", "layers": [{"code": "NUEEz1", "name": "Eem Formation"}]}
        with patch.object(geology, "geotop_section", return_value={"status": "ok", "rows": []}), patch.object(
            geology, "regis_section", return_value=stored,
        ), patch.object(geology.dino_nomenclator, "load_reference", return_value=(REFERENCE_FIXTURE, "r")):
            first = geology.analyze(payload)
        with patch.object(geology, "geotop_section", side_effect=AssertionError("No GeoTOP read")), patch.object(
            geology, "regis_section", side_effect=AssertionError("No REGIS read"),
        ), patch.object(geology.dino_nomenclator, "load_reference", return_value=(REFERENCE_FIXTURE, "r")):
            cached = geology.analyze(payload)
        self.assertTrue(cached["regis"]["from_cache"])
        self.assertEqual(first["regis"]["retrieved_at"], cached["regis"]["retrieved_at"])
        self.assertEqual(first["deposition"], cached["deposition"])
        self.assertIn("marien", cached["deposition"]["units"][0]["environment"])
        self.assertNotIn("deposition", stored)


if __name__ == "__main__":
    unittest.main()
