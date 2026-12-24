import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import install  # noqa: E402

NAMES = [
    "DevJock.Worker.App-0.1.0-arm64.dmg", "DevJock.Worker.App-0.1.0.dmg", "DevJock.Worker.App.Setup.0.1.0.exe",
    "DevJock.Worker.App-0.1.0-arm64.AppImage", "DevJock.Worker.App-0.1.0.AppImage", "SHA256SUMS.txt",
    "DevJock.Worker.App-0.1.0-arm64-mac.zip",
]


class PickAsset(unittest.TestCase):
    def test_each_computer_gets_its_own_installer(self):
        self.assertEqual(install.pick_asset("Darwin", "arm64", NAMES), "DevJock.Worker.App-0.1.0-arm64.dmg")
        self.assertEqual(install.pick_asset("Darwin", "x86_64", NAMES), "DevJock.Worker.App-0.1.0.dmg")
        self.assertEqual(install.pick_asset("Windows", "AMD64", NAMES), "DevJock.Worker.App.Setup.0.1.0.exe")
        self.assertEqual(install.pick_asset("Linux", "aarch64", NAMES), "DevJock.Worker.App-0.1.0-arm64.AppImage")
        self.assertEqual(install.pick_asset("Linux", "x86_64", NAMES), "DevJock.Worker.App-0.1.0.AppImage")

    def test_no_installer_is_none_not_a_wrong_one(self):
        self.assertIsNone(install.pick_asset("Windows", "ARM64", NAMES))
        self.assertIsNone(install.pick_asset("Linux", "x86_64", ["DevJock.Worker.App-0.1.0-arm64.AppImage"]))
        self.assertIsNone(install.pick_asset("FreeBSD", "amd64", NAMES))
        self.assertIsNone(install.pick_asset("Darwin", "arm64", []))


class Sums(unittest.TestCase):
    def test_reads_names_with_spaces_and_their_dotted_form(self):
        h = "a" * 64
        sums = install.parse_sums("%s  DevJock Worker App-0.1.0-arm64.dmg\nnot a line\nshort  x.dmg\n" % h)
        self.assertEqual(sums["DevJock Worker App-0.1.0-arm64.dmg"], h)
        self.assertEqual(sums["DevJock.Worker.App-0.1.0-arm64.dmg"], h)
        self.assertNotIn("x.dmg", sums)


class Releases(unittest.TestCase):
    def test_only_published_worker_app_releases_newest_first(self):
        rels = [
            {"tag_name": "v1.12.0", "published_at": "2027-01-09"},
            {"tag_name": "worker-app-v0.1.0", "published_at": "2027-01-02"},
            {"tag_name": "worker-app-v0.2.0", "published_at": "2027-01-05"},
            {"tag_name": "worker-app-v0.3.0", "published_at": "2027-01-08", "draft": True},
        ]
        self.assertEqual(install.newest_release(rels)["tag_name"], "worker-app-v0.2.0")
        self.assertIsNone(install.newest_release([{"tag_name": "v1.12.0"}]))


if __name__ == "__main__":
    unittest.main()
