import itertools
import unittest

from bumplib.ecosystems import python as py
from bumplib.pep440 import version_key

try:
    from packaging.version import Version
except ImportError:  # the agreement test needs packaging; the pinned orders below do not
    Version = None

# Valid versions, listed in PEP 440 order (lowest first); ties are listed together.
ORDER = [
    ["1.0.dev1"],
    ["1.0a1.dev1"],
    ["1.0a1", "1.0alpha1", "1.0-A.1"],
    ["1.0a2"],
    ["1.0b1"],
    ["1.0rc1.dev1"],
    ["1.0rc1", "1.0c1", "1.0pre1", "1.0preview1"],
    ["1.0", "1.0.0", "v1.0", "1.0.0.0"],
    ["1.0+abc"],
    ["1.0+abc.2"],
    ["1.0+abc.10"],
    ["1.0+5"],
    ["1.0.post1.dev1"],
    ["1.0.post1", "1.0-1", "1.0.rev1", "1.0r1"],
    ["1.0.post2"],
    ["1.0.1.dev1"],
    ["1.0.1"],
    ["1!0.1"],
]
NOT_VERSIONS = ["", "abc", "1!abc", "latest", "v"]


class TestVersionKey(unittest.TestCase):
    def test_pinned_order(self):
        for lo, hi in itertools.pairwise(ORDER):
            for a, b in itertools.product(lo, hi):
                with self.subTest(a=a, b=b):
                    self.assertLess(version_key(a), version_key(b))
        for group in ORDER:
            for a, b in itertools.product(group, group):
                with self.subTest(a=a, b=b):
                    self.assertEqual(version_key(a), version_key(b))

    def test_non_versions_are_none(self):
        for v in NOT_VERSIONS:
            with self.subTest(v=v):
                self.assertIsNone(version_key(v, lenient=True))

    def test_lenient_reads_the_release_prefix(self):
        self.assertIsNone(version_key("1.0.0.build5"))
        self.assertEqual(version_key("1.0.0.build5", lenient=True), version_key("1.0.0"))
        self.assertEqual(version_key("1.0.0-abc", lenient=True), version_key("1.0.0"))

    @unittest.skipIf(Version is None, "packaging is not installed")
    def test_agrees_with_packaging(self):
        flat = [v for group in ORDER for v in group] + ["1.0.post1.dev2", "2!1.0", "1.0.0rc2", "1.0b2.post3.dev4+x.1"]
        for a, b in itertools.product(flat, flat):
            with self.subTest(a=a, b=b):
                ka, kb = version_key(a), version_key(b)
                pa, pb = Version(a), Version(b)
                self.assertEqual((ka > kb) - (ka < kb), (pa > pb) - (pa < pb))


class TestPythonUsesTheFullOrder(unittest.TestCase):
    def test_a_release_does_not_reach_a_post_release_target(self):
        applied, not_applied = py._verify(["pkg==1.0.post1"], {"pkg": {"1.0"}})
        self.assertEqual(applied, [])
        self.assertEqual(not_applied[0]["reason"], "below target")

    def test_the_post_release_reaches_its_own_target(self):
        applied, not_applied = py._verify(["pkg==1.0.post1"], {"pkg": {"1.0.post1"}})
        self.assertEqual((applied, not_applied), (["pkg==1.0.post1"], []))

    def test_pick_fix_skips_a_fix_below_a_post_release_current(self):
        self.assertEqual(py.pick_fix("1.0.post1", ["1.0", "1.0.post2"]), "1.0.post2")
        self.assertEqual(py.pick_fix("1.0a1.dev1", ["1.0a1", "1.0"]), "1.0a1")
