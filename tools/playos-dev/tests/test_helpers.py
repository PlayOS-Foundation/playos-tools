import base64
import os
import sys
import tarfile
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import playos_dev


class HelpersTest(unittest.TestCase):
    def test_sha256_file(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"abc")
            path = f.name
        try:
            self.assertEqual(
                playos_dev._sha256_file(path),
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad")
        finally:
            os.unlink(path)

    def test_make_ustar(self):
        with tempfile.TemporaryDirectory() as src:
            os.makedirs(os.path.join(src, "media_bar", "icons"))
            with open(os.path.join(src, "media_bar", "icons", "wifi.png"), "wb") as f:
                f.write(b"x")
            with tempfile.NamedTemporaryFile(suffix=".tar", delete=False) as t:
                tar_path = t.name
            try:
                playos_dev._make_ustar(src, tar_path)
                with tarfile.open(tar_path, "r:") as tf:
                    names = tf.getnames()
                self.assertIn("media_bar/icons/wifi.png", names)
            finally:
                os.unlink(tar_path)

    def test_default_refdistro(self):
        self.assertTrue(playos_dev.default_refdistro().endswith("playos-refdistro"))

    def test_build_update_bundle(self):
        with tempfile.TemporaryDirectory() as d:
            squash = os.path.join(d, "rootfs.squashfs")
            with open(squash, "wb") as f:
                f.write(b"x" * 4096)
            out = os.path.join(d, "b.playosb")
            built, version = playos_dev.build_update_bundle(
                squash, "test-ver", out=out)
            self.assertEqual(built, out)
            self.assertEqual(version, "test-ver")
            with open(out, "rb") as f:
                self.assertEqual(f.read(4), b"PBS1")
            self.assertIn(b'"version":"test-ver"', open(out, "rb").read(512))

    def test_free_port(self):
        port = playos_dev._free_port()
        self.assertGreater(port, 0)


if __name__ == "__main__":
    unittest.main()
