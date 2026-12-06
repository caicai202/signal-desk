"""Renamed dossiers keep their old address.

`/companies/lutnick` was live and crawled before the Commerce Secretary was
reclassified as a person. Moving the page silently leaves a 404 on a URL
Google already knows, so the generator writes _redirects for every dossier
that does not live under /companies/.
"""
import unittest

from src.site.generator import KIND_DIRS, dossier_redirects


class RedirectsTest(unittest.TestCase):
    def test_person_and_topic_get_a_permanent_redirect(self):
        lines = dossier_redirects([("person", "lutnick"), ("topic", "chips")])
        self.assertEqual(
            lines,
            ["/companies/lutnick /people/lutnick 301", "/companies/chips /topics/chips 301"],
        )

    def test_companies_need_no_redirect(self):
        self.assertEqual(dossier_redirects([("company", "nvidia")]), [])

    def test_unknown_kind_falls_back_to_the_topic_folder(self):
        # Mirrors the renderer: an unrecognised kind is rendered under /topics/,
        # so the redirect has to point there rather than invent a folder.
        self.assertEqual(
            dossier_redirects([("gadget", "widget")]), ["/companies/widget /topics/widget 301"]
        )

    def test_folder_names_are_the_ones_the_renderer_uses(self):
        self.assertEqual(KIND_DIRS["person"], "people")
        self.assertEqual(KIND_DIRS["company"], "companies")


if __name__ == "__main__":
    unittest.main()