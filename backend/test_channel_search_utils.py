import unittest

from db.search_utils import build_channel_search_terms, extract_telegram_name


class ChannelSearchUtilsTest(unittest.TestCase):
    def test_extracts_public_channel_from_telegram_url(self):
        self.assertEqual(extract_telegram_name("https://t.me/sample_09"), "sample_09")
        self.assertEqual(extract_telegram_name("https://t.me/sample_09/123?single"), "sample_09")
        self.assertEqual(extract_telegram_name("t.me/s/sample_09"), "sample_09")

    def test_builds_equivalent_search_terms_for_telegram_url(self):
        terms = set(build_channel_search_terms("https://t.me/sample_09"))

        self.assertIn("https://t.me/sample_09", terms)
        self.assertIn("t.me/sample_09", terms)
        self.assertIn("@sample_09", terms)
        self.assertIn("sample_09", terms)

    def test_builds_equivalent_search_terms_for_username(self):
        terms = set(build_channel_search_terms("@sample_09"))

        self.assertIn("@sample_09", terms)
        self.assertIn("sample_09", terms)
        self.assertIn("https://t.me/sample_09", terms)


if __name__ == "__main__":
    unittest.main()
