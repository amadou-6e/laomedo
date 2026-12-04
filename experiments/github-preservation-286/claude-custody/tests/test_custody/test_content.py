"""Held-main content classification (in-place design §6); pure, no IO.

Expected labels are hand-written literals, never derived from classify().
"""

import unittest

from pydantic import ValidationError

from custody.models import (
    ContentFingerprint,
    ContentState,
    ExpectedMainContent,
    FileIdentity,
    ObservedMainContent,
)


class ContentClassificationTest(unittest.TestCase):
    """Literal oracle: identity same/different x fingerprint kind."""

    SAME = FileIdentity(volume=7, file_id="0" * 31 + "1")
    OTHER_ID = FileIdentity(volume=7, file_id="0" * 31 + "2")
    ORIGINAL = ContentFingerprint(length=96, sha256="a" * 64)
    NEW = ContentFingerprint(length=64, sha256="b" * 64)
    FOREIGN = ContentFingerprint(length=80, sha256="c" * 64)
    EXPECTED = ExpectedMainContent(identity=SAME, original=ORIGINAL, new=NEW)

    ORACLE = (
        ("same", "original", "original"),
        ("same", "new", "new"),
        ("same", "other", "unknown"),
        ("same", None, "unknown"),
        ("different", "original", "substituted"),
        ("different", "new", "substituted"),
        ("different", "other", "substituted"),
        ("different", None, "substituted"),
    )

    def observe(self, identity, fingerprint):
        return ObservedMainContent(identity=identity, fingerprint=fingerprint)

    def test_literal_eight_cell_oracle(self):
        identities = {"same": self.SAME, "different": self.OTHER_ID}
        fingerprints = {
            "original": self.ORIGINAL,
            "new": self.NEW,
            "other": self.FOREIGN,
            None: None,
        }
        for identity, fingerprint, expected in self.ORACLE:
            with self.subTest(identity=identity, fingerprint=fingerprint):
                observed = self.observe(identities[identity], fingerprints[fingerprint])
                self.assertEqual(self.EXPECTED.classify(observed).value, expected)

    def test_length_and_digest_must_both_match(self):
        for fingerprint in (
            ContentFingerprint(length=95, sha256="a" * 64),
            ContentFingerprint(length=96, sha256="b" * 64),
            ContentFingerprint(length=64, sha256="a" * 64),
            ContentFingerprint(length=65, sha256="b" * 64),
        ):
            with self.subTest(length=fingerprint.length):
                observed = self.observe(self.SAME, fingerprint)
                self.assertIs(self.EXPECTED.classify(observed), ContentState.UNKNOWN)

    def test_identity_differing_only_in_volume_is_substituted(self):
        moved = FileIdentity(volume=8, file_id=self.SAME.file_id)
        observed = self.observe(moved, self.NEW)
        self.assertIs(self.EXPECTED.classify(observed), ContentState.SUBSTITUTED)


class FingerprintFieldTest(unittest.TestCase):
    def test_length_bounds(self):
        for length in (0, (1 << 63) - 1):
            with self.subTest(length=length):
                fingerprint = ContentFingerprint(length=length, sha256="a" * 64)
                self.assertEqual(fingerprint.length, length)
        for length in (-1, 1 << 63, True, False, 1.0, "1", None):
            with self.subTest(length=length), self.assertRaises(ValidationError):
                ContentFingerprint(length=length, sha256="a" * 64)

    def test_digest_shape_is_exact(self):
        for digest in (
            "A" * 64,
            "a" * 63,
            "a" * 65,
            "a" * 64 + "\n",
            "\n" + "a" * 63,
            "g" * 64,
            " " + "a" * 63,
            b"a" * 64,
            int("1" * 64, 16),
            None,
        ):
            with self.subTest(digest=digest), self.assertRaises(ValidationError):
                ContentFingerprint(length=1, sha256=digest)

    def test_extra_fields_refused(self):
        with self.assertRaises(ValidationError):
            ContentFingerprint(length=1, sha256="a" * 64, path="x")

    def test_equal_original_and_new_refused(self):
        identity = FileIdentity(volume=7, file_id="0" * 31 + "1")
        digest = "5e" * 32
        with self.assertRaises(ValidationError) as caught:
            ExpectedMainContent(
                identity=identity,
                original=ContentFingerprint(length=4, sha256=digest),
                new=ContentFingerprint(length=4, sha256=digest),
            )
        self.assertIn("custody_content_ambiguous", str(caught.exception))
        self.assertNotIn(digest, str(caught.exception))


class ImmutabilityTest(unittest.TestCase):
    def test_models_are_frozen(self):
        identity = FileIdentity(volume=7, file_id="0" * 31 + "1")
        fingerprint = ContentFingerprint(length=1, sha256="a" * 64)
        observed = ObservedMainContent(identity=identity, fingerprint=fingerprint)
        expected = ExpectedMainContent(
            identity=identity,
            original=fingerprint,
            new=ContentFingerprint(length=2, sha256="b" * 64),
        )
        for model, field, value in (
            (fingerprint, "length", 2),
            (fingerprint, "sha256", "c" * 64),
            (observed, "fingerprint", None),
            (expected, "new", fingerprint),
        ):
            with self.subTest(field=field), self.assertRaises(ValidationError):
                setattr(model, field, value)


class PrivacyTest(unittest.TestCase):
    PRIVATE = "0123456789abcdef" * 4
    SENTINEL = "PRIVATESENTINEL"

    def test_repr_and_str_hide_digest_even_nested(self):
        identity = FileIdentity(volume=7, file_id="0" * 31 + "1")
        fingerprint = ContentFingerprint(length=1, sha256=self.PRIVATE)
        observed = ObservedMainContent(identity=identity, fingerprint=fingerprint)
        expected = ExpectedMainContent(
            identity=identity,
            original=fingerprint,
            new=ContentFingerprint(length=2, sha256="b" * 64),
        )
        for model in (fingerprint, observed, expected):
            with self.subTest(model=type(model).__name__):
                self.assertNotIn(self.PRIVATE, repr(model))
                self.assertNotIn(self.PRIVATE, str(model))

    def test_validation_errors_never_echo_invalid_digest(self):
        invalid = "ab" * 24 + self.SENTINEL + "z"
        identity = FileIdentity(volume=7, file_id="0" * 31 + "1")
        attempts = (
            lambda: ContentFingerprint(length=1, sha256=invalid),
            lambda: ObservedMainContent(
                identity=identity, fingerprint={"length": 1, "sha256": invalid}
            ),
            lambda: ExpectedMainContent(
                identity=identity,
                original={"length": 1, "sha256": invalid},
                new={"length": 2, "sha256": "b" * 64},
            ),
        )
        for index, build in enumerate(attempts):
            with self.subTest(index=index):
                with self.assertRaises(ValidationError) as caught:
                    build()
                self.assertNotIn(self.SENTINEL, str(caught.exception))
                self.assertNotIn(self.SENTINEL, repr(caught.exception))


if __name__ == "__main__":
    unittest.main()
