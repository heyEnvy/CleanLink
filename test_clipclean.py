import unittest

from clipclean import Rules, clean_text, clean_url


class CleanUrl(unittest.TestCase):
    def check(self, dirty, clean):
        self.assertEqual(clean_url(dirty), clean)

    def test_utm_removed_everywhere(self):
        self.check("https://example.com/post?utm_source=x&utm_medium=y&id=5",
                   "https://example.com/post?id=5")

    def test_click_ids_removed(self):
        self.check("https://example.com/?fbclid=abc", "https://example.com/")
        self.check("https://shop.com/item?gclid=1&color=red", "https://shop.com/item?color=red")

    def test_youtube_keeps_video_and_timestamp(self):
        self.check("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42&si=XYZ&feature=share",
                   "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=42")
        self.check("https://youtu.be/dQw4w9WgXcQ?si=abc", "https://youtu.be/dQw4w9WgXcQ")

    def test_site_rules_stay_on_their_site(self):
        # "t" is tracking on X but must survive on other sites
        self.check("https://x.com/user/status/1?s=20&t=abc", "https://x.com/user/status/1")
        self.check("https://example.com/?t=abc&si=1", "https://example.com/?t=abc&si=1")

    def test_amazon_keeps_creator_tag(self):
        self.check("https://www.amazon.com/dp/B0ABC/ref=sr_1_1?tag=creator-20&qid=123&sr=8-1",
                   "https://www.amazon.com/dp/B0ABC?tag=creator-20")
        self.check("https://www.amazon.co.uk/dp/B0ABC?tag=creator-21&pd_rd_w=x",
                   "https://www.amazon.co.uk/dp/B0ABC?tag=creator-21")

    def test_unknown_params_kept_in_order_and_encoding(self):
        self.check("https://example.com/s?q=a%20b&page=2&utm_term=x&z",
                   "https://example.com/s?q=a%20b&page=2&z")

    def test_fragment_kept(self):
        self.check("https://example.com/doc?utm_source=x#section-2", "https://example.com/doc#section-2")

    def test_clean_url_unchanged(self):
        self.check("https://example.com/a?b=c", "https://example.com/a?b=c")


class CleanText(unittest.TestCase):
    def test_non_links_untouched(self):
        for text in ["hello", "my password 123", "see https://x.com/?utm_source=a here", ""]:
            self.assertEqual(clean_text(text), text)

    def test_link_with_spaces_cleaned(self):
        self.assertEqual(clean_text("  https://example.com/?utm_source=a \n"), "https://example.com/")

    def test_already_clean_returns_original_text(self):
        text = " https://example.com/ "
        self.assertIs(clean_text(text), text)


class UserLists(unittest.TestCase):
    def test_parse(self):
        r = Rules.parse("# comment\nfoo\n\nexample.com bar  # trailing comment\n")
        self.assertEqual(r.everywhere, {"foo"})
        self.assertEqual(r.sites, {"example.com": {"bar"}})

    def test_inclusive_removes_extra(self):
        remove = Rules.parse("foo\nexample.com bar")
        self.assertEqual(clean_url("https://a.com/?foo=1&bar=2", remove=remove), "https://a.com/?bar=2")
        self.assertEqual(clean_url("https://www.example.com/?foo=1&bar=2&x=3", remove=remove),
                         "https://www.example.com/?x=3")

    def test_exclusive_beats_builtin_and_inclusive(self):
        keep = Rules.parse("youtube.com si\nfoo")
        remove = Rules.parse("foo")
        self.assertEqual(
            clean_url("https://www.youtube.com/watch?v=1&si=abc&feature=share&foo=2", remove=remove, keep=keep),
            "https://www.youtube.com/watch?v=1&si=abc&foo=2")

    def test_exclusive_keeps_amazon_ref_path(self):
        keep = Rules.parse("amazon.com ref")
        self.assertEqual(clean_url("https://www.amazon.com/dp/B0ABC/ref=sr_1_1", keep=keep),
                         "https://www.amazon.com/dp/B0ABC/ref=sr_1_1")


if __name__ == "__main__":
    unittest.main()
