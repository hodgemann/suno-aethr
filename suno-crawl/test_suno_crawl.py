"""Parser tests for suno_crawl.py. No network.

Run from this directory:  python3 -m unittest -v test_suno_crawl
"""
import importlib.util
import os
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SPEC = importlib.util.spec_from_file_location(
    "suno_crawl", os.path.join(HERE, "suno_crawl.py"))
M = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(M)

# The live profile page embeds JSON with escaped quotes. Song cards repeat
# the avatar. The banner is cover_photo_url on the profile record.
HTML = (
    r'\"user_id\":\"11111111-1111-4111-8111-111111111111\"'
    r'{\"handle\":\"other\",\"avatar_image_url\":\"https://cdn.example/other.jpeg\"}'
    r'{\"handle\":\"example\",\"display_name\":\"Example\",'
    r'\"avatar_image_url\":\"https://cdn.example/avatar.jpeg\",'
    r'\"cover_photo_url\":\"https://cdn.example/banner.webp\"}'
)


class ProfileImages(unittest.TestCase):
    def test_user_id_avatar_and_banner(self):
        self.assertEqual(M.user_id_from_html(HTML),
                         "11111111-1111-4111-8111-111111111111")
        avatar, banner = M.profile_images(HTML, "example")
        self.assertEqual(avatar, "https://cdn.example/avatar.jpeg")
        self.assertEqual(banner, "https://cdn.example/banner.webp")

    def test_other_handle_does_not_take_the_banner(self):
        avatar, banner = M.profile_images(HTML, "other")
        self.assertEqual(avatar, "https://cdn.example/other.jpeg")
        self.assertIsNone(banner)

    def test_missing_banner_keeps_the_avatar(self):
        html = r'\"handle\":\"example\",\"avatar_image_url\":\"https://cdn.example/a.jpeg\"'
        avatar, banner = M.profile_images(html, "example")
        self.assertEqual(avatar, "https://cdn.example/a.jpeg")
        self.assertIsNone(banner)

    def test_handle_match_is_case_insensitive(self):
        avatar, banner = M.profile_images(HTML, "Example")
        self.assertEqual(avatar, "https://cdn.example/avatar.jpeg")
        self.assertEqual(banner, "https://cdn.example/banner.webp")


class SongRecord(unittest.TestCase):
    def test_lyrics_and_description_are_labelled(self):
        rec = M.song_record({
            "id": "s1", "title": "T",
            "metadata": {"prompt": "[Verse]\nline",
                         "gpt_description_prompt": "a sad piano song"}})
        self.assertEqual(rec["lyrics"], "[Verse]\nline")
        self.assertEqual(rec["description_prompt"], "a sad piano song")
        self.assertNotIn("lyrics_prompt", rec)


if __name__ == "__main__":
    unittest.main()
