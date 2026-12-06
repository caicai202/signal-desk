"""GDELT bylines.

`sourcecountry` is the outlet's country, not its name. Used verbatim it put
"China" above four TSMC stories and "United States" above a Forbes market
piece, which reads like a state news agency and is worse for trust than a plain
domain. The domain is the only field that identifies the publisher.
"""
import unittest

from src.sources.api import publisher_for


class TestPublisherFor(unittest.TestCase):
    def test_domain_beats_country(self):
        article = {"domain": "cnbc.com", "sourcecountry": "China"}
        self.assertEqual(publisher_for(article, "https://www.cnbc.com/a"), "CNBC")

    def test_known_acronyms_stay_upper(self):
        self.assertEqual(publisher_for({"domain": "wsj.com"}, "https://wsj.com/x"), "WSJ")
        self.assertEqual(publisher_for({"domain": "ft.com"}, "https://ft.com/x"), "FT")

    def test_subdomain_drops_to_the_publisher_label(self):
        """`news.yahoo.com` is Yahoo, and `economictimes.indiatimes.com` is
        Indiatimes — the label before the TLD, not the whole host."""
        self.assertEqual(publisher_for({"domain": "news.yahoo.com"}, "u"), "Yahoo")
        self.assertEqual(
            publisher_for({"domain": "economictimes.indiatimes.com"}, "u"), "Indiatimes"
        )

    def test_url_host_is_used_when_domain_is_missing(self):
        self.assertEqual(
            publisher_for({"sourcecountry": "China"}, "https://www.reuters.com/tech/x"), "Reuters"
        )

    def test_country_only_as_last_resort(self):
        self.assertEqual(publisher_for({"sourcecountry": "Russia"}, "not-a-url"), "Russia")

    def test_hyphenated_label_is_spaced(self):
        self.assertEqual(publisher_for({"domain": "business-standard.com"}, "u"), "Business Standard")


if __name__ == "__main__":
    unittest.main()