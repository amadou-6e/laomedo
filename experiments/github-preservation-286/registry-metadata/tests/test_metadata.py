"""In-memory R0 chain tests: synthetic documents and fake HTTPS connections only.

No network, no real token and no real registry data. These are not integration
acceptance for R0.
"""

from contextlib import ExitStack, redirect_stderr
import hashlib
import io
import json
import ssl
import traceback
import unittest
from unittest import mock
import warnings

from pydantic import ValidationError

from errors import (
    AuthRefused,
    DigestMismatch,
    DocumentRefused,
    PlatformRefused,
    TransportRefused,
)
from metadata import RegistryMetadataVerifier, StrictJson
from models import Descriptor, RegistryReceipt
from settings import (
    AUTH_HOST,
    AUTH_PATH,
    CDN_HOST,
    METADATA_BODY_MAX,
    REFERENCE_LABEL,
    REGISTRY_HOST,
    ROOT_DIGEST,
)


class FakeResponse:
    """In-memory HTTP response with case-insensitive headers and chunked reads."""

    def __init__(self, status: int, headers: dict[str, str], body: bytes) -> None:
        """Hold the status, lower-cased headers and full body bytes."""
        self.status = status
        self._headers = {name.lower(): value for name, value in headers.items()}
        self._body = body
        self._offset = 0
        self.closed = False

    def getheader(self, name: str, default: str | None = None) -> str | None:
        """Return one header value by case-insensitive name, or ``default``."""
        return self._headers.get(name.lower(), default)

    def read(self, amount: int) -> bytes:
        """Return up to ``amount`` further body bytes; ``b""`` at the end."""
        chunk = self._body[self._offset : self._offset + amount]
        self._offset += len(chunk)
        return chunk

    def close(self) -> None:
        """Mark the response closed so tests can assert cleanup."""
        self.closed = True


class FakeConnection:
    """Fake HTTPS connection to one host, answering from its ``FakeRegistry``."""

    def __init__(self, registry: "FakeRegistry", host: str) -> None:
        """Bind the owning registry and host; no socket is opened."""
        self._registry = registry
        self.host = host
        self.response: FakeResponse | None = None
        self.closed = False

    def request(self, method: str, target: str, headers: dict[str, str]) -> None:
        """Record the request; select its route, raising a routed exception or using 404."""
        self._registry.requests.append((self.host, method, target, dict(headers)))
        route = self._registry.routes.get((self.host, target))
        if isinstance(route, BaseException):
            raise route
        if route is None:
            route = FakeResponse(404, {}, b"")
        self.response = route

    def getresponse(self) -> FakeResponse:
        """Return the response selected by the last request."""
        return self.response

    def close(self) -> None:
        """Mark the connection closed so tests can assert cleanup."""
        self.closed = True


class FakeRegistry:
    """Routes (host, target) to canned responses and records every request."""

    TOKEN = "synthetic-TOKEN-7f3a9c"
    SIGNED_QUERY = "Signature=synthetic-SIGNED-4be1&Expires=1"

    def __init__(self) -> None:
        """Start with no routes, requests or connections."""
        self.routes: dict[tuple[str, str], object] = {}
        self.requests: list[tuple[str, str, str, dict[str, str]]] = []
        self.connections: list[FakeConnection] = []

    def connect(self, host: str) -> FakeConnection:
        """Connection factory for the verifier; records each fake connection."""
        connection = FakeConnection(self, host)
        self.connections.append(connection)
        return connection

    def serve(
        self,
        host: str,
        target: str,
        body: bytes,
        content_type: str,
        status: int = 200,
        **extra: str,
    ) -> None:
        """Route a response with Content-Type/Length; ``extra`` keys become dashed headers."""
        headers = {"Content-Type": content_type, "Content-Length": str(len(body))}
        headers.update({name.replace("_", "-"): value for name, value in extra.items()})
        self.routes[(host, target)] = FakeResponse(status, headers, body)

    def redirect(
        self, host: str, target: str, location: str, status: int = 307
    ) -> None:
        """Route a bodiless redirect to ``location``."""
        self.routes[(host, target)] = FakeResponse(status, {"Location": location}, b"")


class FixtureVerifier(RegistryMetadataVerifier):
    """Binds a synthetic fixture root digest in place of the fixed production pin."""

    def __init__(self, root_digest: str, **kwargs: object) -> None:
        """Pass fakes to the verifier and bind the fixture root digest on this instance."""
        super().__init__(**kwargs)
        self.ROOT_DIGEST = root_digest


class RegistryFixture:
    """Builds a real computed-SHA descriptor chain and serves it from a FakeRegistry."""

    OCI_INDEX = "application/vnd.oci.image.index.v1+json"
    OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
    OCI_CONFIG = "application/vnd.oci.image.config.v1+json"
    LAYER = "application/vnd.oci.image.layer.v1.tar+gzip"

    def __init__(self) -> None:
        """Default two-layer linux/amd64 chain; tests mutate fields before serving."""
        self.layer_digests = [self.sha(b"compressed-a"), self.sha(b"compressed-b")]
        self.diff_ids = [self.sha(b"uncompressed-a"), self.sha(b"uncompressed-b")]
        self.config = {
            "architecture": "amd64",
            "os": "linux",
            "config": {"Env": ["PATH=/usr/local/bin", "GPG_KEY=synthetic-config-env"]},
            "rootfs": {"type": "layers", "diff_ids": list(self.diff_ids)},
        }
        self.manifest_extra: dict = {}
        self.index_entries: list[dict] | None = None
        self.registry = FakeRegistry()

    @classmethod
    def sha(cls, raw: bytes) -> str:
        """``sha256:``-prefixed digest of exact bytes."""
        return "sha256:" + hashlib.sha256(raw).hexdigest()

    @classmethod
    def encode(cls, document: object) -> bytes:
        """Compact JSON bytes, so computed digests are deterministic."""
        return json.dumps(document, separators=(",", ":")).encode()

    def config_raw(self) -> bytes:
        """Encoded current config document."""
        return self.encode(self.config)

    def manifest_document(self) -> dict:
        """OCI manifest whose config descriptor hashes the current config; applies ``manifest_extra``."""
        config_raw = self.config_raw()
        document = {
            "schemaVersion": 2,
            "mediaType": self.OCI_MANIFEST,
            "config": {
                "mediaType": self.OCI_CONFIG,
                "digest": self.sha(config_raw),
                "size": len(config_raw),
            },
            "layers": [
                {"mediaType": self.LAYER, "digest": digest, "size": 1000 + n}
                for n, digest in enumerate(self.layer_digests)
            ],
        }
        document.update(self.manifest_extra)
        return document

    def manifest_raw(self) -> bytes:
        """Encoded current manifest document."""
        return self.encode(self.manifest_document())

    def entry(
        self, os: str, architecture: str, raw: bytes | None = None, **extra: object
    ) -> dict:
        """Index entry for a platform; digest/size from ``raw`` or a synthetic placeholder."""
        raw = raw if raw is not None else self.encode({"other": os + architecture})
        return {
            "mediaType": self.OCI_MANIFEST,
            "digest": self.sha(raw),
            "size": len(raw),
            "platform": {"architecture": architecture, "os": os},
            **extra,
        }

    def index_raw(self) -> bytes:
        """Encoded OCI index: ``index_entries`` or amd64 + arm64 variant + attestation."""
        manifest_raw = self.manifest_raw()
        amd64 = self.entry("linux", "amd64", manifest_raw)
        entries = self.index_entries
        if entries is None:
            arm64 = self.entry("linux", "arm64")
            arm64["platform"]["variant"] = "v8"
            entries = [
                amd64,
                arm64,
                self.entry(
                    "unknown",
                    "unknown",
                    annotations={
                        "vnd.docker.reference.digest": amd64["digest"],
                        "vnd.docker.reference.type": "attestation-manifest",
                    },
                ),
            ]
        return self.encode(
            {"schemaVersion": 2, "mediaType": self.OCI_INDEX, "manifests": entries}
        )

    def serve(
        self,
        root: bytes | None = None,
        root_type: str | None = None,
        redirect_config: bool = True,
    ) -> bytes:
        """Serve the chain; ``root`` defaults to the index. Returns the root bytes."""
        registry = self.registry
        manifest_raw = self.manifest_raw()
        config_raw = self.config_raw()
        root = root if root is not None else self.index_raw()
        root_type = root_type or (
            self.OCI_INDEX if root != manifest_raw else self.OCI_MANIFEST
        )
        registry.serve(
            AUTH_HOST,
            AUTH_PATH,
            self.encode({"token": FakeRegistry.TOKEN, "expires_in": 300}),
            "application/json",
        )
        registry.serve(
            REGISTRY_HOST,
            "/v2/library/python/manifests/" + self.sha(root),
            root,
            root_type,
        )
        if root != manifest_raw:
            # A direct root shares this route; keep the root's requested header.
            registry.serve(
                REGISTRY_HOST,
                "/v2/library/python/manifests/" + self.sha(manifest_raw),
                manifest_raw,
                self.OCI_MANIFEST,
            )
        blob = "/v2/library/python/blobs/" + self.sha(config_raw)
        cdn_target = "/registry-v2/docker/blobs/config?" + FakeRegistry.SIGNED_QUERY
        if redirect_config:
            registry.redirect(REGISTRY_HOST, blob, "https://" + CDN_HOST + cdn_target)
        else:
            registry.serve(REGISTRY_HOST, blob, config_raw, "application/octet-stream")
        registry.serve(CDN_HOST, cdn_target, config_raw, "application/octet-stream")
        return root

    def verifier(self, root: bytes, clock=None) -> "FixtureVerifier":
        """Verifier bound to ``root``'s digest and this fixture's fake connections."""
        return FixtureVerifier(
            self.sha(root), connection_factory=self.registry.connect, clock=clock
        )

    def run(self, root: bytes | None = None, **serve: object):
        """Serve the chain and run one fake-HTTP verification; returns its result or raises."""
        root = self.serve(root, **serve)
        return self.verifier(root).verify()


class ChainTests(unittest.TestCase):
    def test_index_with_attestation_selects_unique_linux_amd64(self) -> None:
        fixture = RegistryFixture()
        result = fixture.run()
        receipt = result.receipt

        self.assertEqual(receipt.reference_label, REFERENCE_LABEL)
        self.assertEqual(receipt.root_media_type, RegistryFixture.OCI_INDEX)
        self.assertEqual(receipt.manifest.digest, fixture.sha(fixture.manifest_raw()))
        self.assertEqual(receipt.config.digest, fixture.sha(fixture.config_raw()))
        self.assertEqual(
            [layer.digest for layer in receipt.layers], fixture.layer_digests
        )
        self.assertEqual(list(receipt.diff_ids), fixture.diff_ids)
        self.assertTrue(
            set(receipt.diff_ids).isdisjoint(layer.digest for layer in receipt.layers)
        )
        self.assertEqual(result.documents.config, fixture.config_raw())
        self.assertEqual(fixture.sha(result.documents.root), receipt.root_digest)

    def test_direct_platform_manifest_root_is_accepted_with_config_platform_proof(
        self,
    ) -> None:
        fixture = RegistryFixture()
        manifest_raw = fixture.manifest_raw()
        result = fixture.run(manifest_raw, redirect_config=False)

        self.assertIsNone(result.documents.manifest)
        self.assertEqual(result.receipt.manifest.digest, fixture.sha(manifest_raw))
        self.assertEqual(len(fixture.registry.requests), 3)

    def test_production_verifier_binds_pinned_digest_and_constructs_without_connecting(
        self,
    ) -> None:
        factory = mock.Mock(side_effect=AssertionError("constructor must not connect"))
        verifier = RegistryMetadataVerifier(connection_factory=factory)
        factory.assert_not_called()
        self.assertEqual(verifier.ROOT_DIGEST, ROOT_DIGEST)
        self.assertTrue(REFERENCE_LABEL.endswith("@" + ROOT_DIGEST))


class TransportPrivacyTests(unittest.TestCase):
    def test_bearer_only_reaches_registry_and_every_connection_closes(self) -> None:
        fixture = RegistryFixture()
        result = fixture.run()
        requests = fixture.registry.requests

        self.assertEqual(
            [host for host, *_ in requests],
            [AUTH_HOST, REGISTRY_HOST, REGISTRY_HOST, REGISTRY_HOST, CDN_HOST],
        )
        for host, method, _, headers in requests:
            self.assertEqual(method, "GET")
            self.assertEqual(headers["Accept-Encoding"], "identity")
            self.assertNotIn("Cookie", headers)
            if host == REGISTRY_HOST:
                self.assertEqual(
                    headers["Authorization"], "Bearer " + FakeRegistry.TOKEN
                )
            else:
                self.assertNotIn("Authorization", headers)
        self.assertTrue(
            all(
                connection.closed and connection.response.closed
                for connection in fixture.registry.connections
            )
        )

        rendered = (
            repr(result)
            + str(result)
            + result.receipt.model_dump_json()
            + repr(vars(result))
        )
        for secret in (
            FakeRegistry.TOKEN,
            "synthetic-SIGNED",
            "synthetic-config-env",
            CDN_HOST,
        ):
            self.assertNotIn(secret, rendered)

    def test_token_is_not_retained_on_verifier(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        verifier = fixture.verifier(root)
        verifier.verify()
        self.assertNotIn(FakeRegistry.TOKEN, repr(vars(verifier)))

    def test_refusal_output_omits_token_signed_query_and_transport_detail(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        config_raw = fixture.config_raw()
        blob = "/v2/library/python/blobs/" + fixture.sha(config_raw)
        location = (
            "https://evil.example/"
            + FakeRegistry.TOKEN
            + "?"
            + FakeRegistry.SIGNED_QUERY
        )
        fixture.registry.redirect(REGISTRY_HOST, blob, location)

        with self.assertRaises(TransportRefused) as caught:
            fixture.verifier(root).verify()
        error = caught.exception
        rendered = "".join(traceback.format_exception(error))
        self.assertEqual(error.args, ("redirect_refused",))
        self.assertIsNone(error.__cause__)
        for secret in (FakeRegistry.TOKEN, "synthetic-SIGNED", "evil.example"):
            self.assertNotIn(secret, rendered)
        self.assertNotIn(
            "evil.example", [host for host, *_ in fixture.registry.requests]
        )

    def test_connection_failure_detail_is_suppressed(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        target = "/v2/library/python/manifests/" + fixture.sha(root)
        fixture.registry.routes[(REGISTRY_HOST, target)] = OSError(
            "reset after Bearer " + FakeRegistry.TOKEN
        )

        with self.assertRaises(TransportRefused) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "connection_failed")
        self.assertTrue(caught.exception.__suppress_context__)
        self.assertNotIn(
            FakeRegistry.TOKEN, "".join(traceback.format_exception(caught.exception))
        )


class RedirectTests(unittest.TestCase):
    def assert_config_redirect_refused(self, location: str) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        fixture.registry.redirect(
            REGISTRY_HOST,
            "/v2/library/python/blobs/" + fixture.sha(fixture.config_raw()),
            location,
        )
        with self.assertRaises(TransportRefused) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "redirect_refused")
        self.assertNotIn(CDN_HOST, [host for host, *_ in fixture.registry.requests])

    def test_config_redirect_outside_exact_https_cdn_refuses(self) -> None:
        for location in (
            "http://" + CDN_HOST + "/blob",
            "https://" + CDN_HOST + ":8443/blob",
            "https://user@" + CDN_HOST + "/blob",
            "https://" + CDN_HOST + "/blob#frag",
            "https://" + CDN_HOST.upper() + "/blob",
            "https://cdn.example/blob",
            "/v2/library/python/blobs/relative",
        ):
            with self.subTest(location=location):
                self.assert_config_redirect_refused(location)

    def test_second_cdn_hop_refuses(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        fixture.registry.redirect(
            CDN_HOST,
            "/registry-v2/docker/blobs/config?" + FakeRegistry.SIGNED_QUERY,
            "https://" + CDN_HOST + "/again",
        )
        with self.assertRaises(TransportRefused) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "redirect_refused")

    def test_auth_and_manifest_redirects_refuse(self) -> None:
        for host_target in ((AUTH_HOST, AUTH_PATH), (REGISTRY_HOST, "root")):
            with self.subTest(host=host_target[0]):
                fixture = RegistryFixture()
                root = fixture.serve()
                key = (
                    host_target
                    if host_target[1] != "root"
                    else (
                        REGISTRY_HOST,
                        "/v2/library/python/manifests/" + fixture.sha(root),
                    )
                )
                fixture.registry.redirect(*key, "https://" + CDN_HOST + "/x")
                with self.assertRaises(TransportRefused) as caught:
                    fixture.verifier(root).verify()
                self.assertEqual(caught.exception.reason, "redirect_refused")

    def test_unauthorized_manifest_does_not_retry_auth(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        fixture.registry.serve(
            REGISTRY_HOST,
            "/v2/library/python/manifests/" + fixture.sha(root),
            b"{}",
            "application/json",
            status=401,
        )
        with self.assertRaises(TransportRefused) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "unexpected_status")
        self.assertEqual(len(fixture.registry.requests), 2)


class AuthTests(unittest.TestCase):
    def assert_auth_refused(self, body: bytes, reason: str) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        fixture.registry.serve(AUTH_HOST, AUTH_PATH, body, "application/json")
        with self.assertRaises(AuthRefused) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, reason)
        self.assertEqual(len(fixture.registry.requests), 1)

    def test_missing_or_malformed_token_refuses_without_registry_request(self) -> None:
        self.assert_auth_refused(b'{"expires_in":300}', "token_missing")
        self.assert_auth_refused(b'{"token":"a\\r\\nX-Injected: 1"}', "token_malformed")
        self.assert_auth_refused(b'{"token":"a","access_token":"b"}', "token_malformed")
        self.assert_auth_refused(b'{"token":["a"]}', "token_malformed")
        self.assert_auth_refused(b"not json", "token_malformed")

    def test_access_token_alias_is_accepted(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        fixture.registry.serve(
            AUTH_HOST, AUTH_PATH, b'{"access_token":"alias-token"}', "application/json"
        )
        fixture.verifier(root).verify()
        self.assertEqual(
            fixture.registry.requests[1][3]["Authorization"], "Bearer alias-token"
        )

    def test_oversized_token_body_refuses(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        body = b'{"token":"' + b"a" * (64 * 1024) + b'"}'
        fixture.registry.routes[(AUTH_HOST, AUTH_PATH)] = FakeResponse(
            200, {"Content-Type": "application/json"}, body
        )
        with self.assertRaises(TransportRefused) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "body_too_large")


class DigestTests(unittest.TestCase):
    def test_root_tamper_refuses_before_parse_or_further_request(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        target = "/v2/library/python/manifests/" + fixture.sha(root)
        fixture.registry.serve(
            REGISTRY_HOST,
            target,
            root.replace(b"amd64", b"amd65", 1),
            RegistryFixture.OCI_INDEX,
        )
        with self.assertRaises(DigestMismatch) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "root_digest")
        self.assertEqual(len(fixture.registry.requests), 2)

    def test_selected_manifest_and_config_tamper_refuse(self) -> None:
        for kind in ("manifest", "config"):
            with self.subTest(kind=kind):
                fixture = RegistryFixture()
                root = fixture.serve()
                if kind == "manifest":
                    raw = fixture.manifest_raw()
                    tampered = raw[:-1] + b" "
                    fixture.registry.serve(
                        REGISTRY_HOST,
                        "/v2/library/python/manifests/" + fixture.sha(raw),
                        tampered,
                        RegistryFixture.OCI_MANIFEST,
                    )
                else:
                    tampered = fixture.config_raw()[:-1] + b" "
                    fixture.registry.serve(
                        CDN_HOST,
                        "/registry-v2/docker/blobs/config?" + FakeRegistry.SIGNED_QUERY,
                        tampered,
                        "application/octet-stream",
                    )
                with self.assertRaises(DigestMismatch) as caught:
                    fixture.verifier(root).verify()
                self.assertEqual(caught.exception.reason, kind + "_digest")

    def test_config_length_differs_from_descriptor(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        short = fixture.config_raw()[:-1]
        fixture.registry.serve(
            CDN_HOST,
            "/registry-v2/docker/blobs/config?" + FakeRegistry.SIGNED_QUERY,
            short,
            "application/octet-stream",
        )
        with self.assertRaises(DigestMismatch) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "config_size")


class PlatformTests(unittest.TestCase):
    def assert_platform_refused(
        self, fixture: RegistryFixture, reason: str, error=PlatformRefused
    ) -> None:
        with self.assertRaises(error) as caught:
            fixture.run()
        self.assertEqual(caught.exception.reason, reason)

    def test_missing_ambiguous_and_nested_platforms_refuse(self) -> None:
        fixture = RegistryFixture()
        fixture.index_entries = [
            fixture.entry("linux", "arm64"),
            fixture.entry("unknown", "unknown"),
        ]
        self.assert_platform_refused(fixture, "platform_missing")

        fixture = RegistryFixture()
        fixture.index_entries = [
            fixture.entry("linux", "amd64", fixture.manifest_raw()),
            fixture.entry("linux", "amd64"),
        ]
        self.assert_platform_refused(fixture, "platform_ambiguous")

        fixture = RegistryFixture()
        unplatformed = fixture.entry("linux", "arm64")
        del unplatformed["platform"]
        fixture.index_entries = [
            fixture.entry("linux", "amd64", fixture.manifest_raw()),
            unplatformed,
        ]
        self.assert_platform_refused(fixture, "platform_missing")

        fixture = RegistryFixture()
        nested = fixture.entry("linux", "amd64", fixture.manifest_raw())
        nested["mediaType"] = RegistryFixture.OCI_INDEX
        fixture.index_entries = [nested]
        self.assert_platform_refused(fixture, "nested_index")

    def test_config_must_prove_linux_amd64(self) -> None:
        fixture = RegistryFixture()
        fixture.config["os"] = "windows"
        with self.assertRaises(PlatformRefused) as caught:
            fixture.run(fixture.manifest_raw(), redirect_config=False)
        self.assertEqual(caught.exception.reason, "platform_mismatch")


class DocumentTests(unittest.TestCase):
    def test_strict_json_rejects_duplicates_non_finite_and_bad_utf8(self) -> None:
        for raw, reason in (
            (b'{"a":1,"a":2}', "duplicate_key"),
            (b'{"a":NaN}', "non_finite_number"),
            (b'{"a":-Infinity}', "non_finite_number"),
            (b'{"a":1e999}', "non_finite_number"),
            (b'{"a":"\xff"}', "malformed_json"),
            (b"\xef\xbb\xbf{}", "malformed_json"),
            (b"[" * 100000, "malformed_json"),
        ):
            with self.subTest(raw=raw[:20]):
                with self.assertRaises(DocumentRefused) as caught:
                    StrictJson.loads(raw)
                self.assertEqual(caught.exception.reason, reason)
        self.assertEqual(StrictJson.loads(b'{"a":[1,2.5,"x"]}'), {"a": [1, 2.5, "x"]})

    def test_duplicate_key_in_hashed_root_refuses(self) -> None:
        fixture = RegistryFixture()
        root = fixture.index_raw()
        root = root[:-1] + b',"schemaVersion":2}'
        with self.assertRaises(DocumentRefused) as caught:
            fixture.run(root)
        self.assertEqual(caught.exception.reason, "duplicate_key")

    def test_bool_integers_refuse(self) -> None:
        fixture = RegistryFixture()
        fixture.manifest_extra = {"schemaVersion": True}
        with self.assertRaises(DocumentRefused) as caught:
            fixture.run(fixture.manifest_raw(), redirect_config=False)
        self.assertEqual(caught.exception.reason, "invalid_integer")

        fixture = RegistryFixture()
        document = fixture.manifest_document()
        document["layers"][0]["size"] = True
        raw = fixture.encode(document)
        with self.assertRaises(DocumentRefused) as caught:
            fixture.run(
                raw, root_type=RegistryFixture.OCI_MANIFEST, redirect_config=False
            )
        self.assertEqual(caught.exception.reason, "invalid_integer")

        with self.assertRaises(ValidationError):
            Descriptor(media_type="x", digest=ROOT_DIGEST, size=True)

    def test_media_type_and_header_closure(self) -> None:
        fixture = RegistryFixture()
        with self.assertRaises(DocumentRefused) as caught:
            fixture.run(
                fixture.manifest_raw(),
                root_type="application/vnd.docker.distribution.manifest.v2+json",
                redirect_config=False,
            )
        self.assertEqual(caught.exception.reason, "media_type")

        for headers, reason in (
            ({"Content-Type": "text/html"}, "content_type"),
            (
                {"Content-Type": RegistryFixture.OCI_INDEX, "Content-Encoding": "gzip"},
                "content_encoding",
            ),
            (
                {"Content-Type": RegistryFixture.OCI_INDEX, "Content-Length": "+12"},
                "content_length",
            ),
        ):
            with self.subTest(reason=reason):
                fixture = RegistryFixture()
                root = fixture.serve()
                target = "/v2/library/python/manifests/" + fixture.sha(root)
                fixture.registry.routes[(REGISTRY_HOST, target)] = FakeResponse(
                    200, headers, root
                )
                with self.assertRaises(TransportRefused) as caught:
                    fixture.verifier(root).verify()
                self.assertEqual(caught.exception.reason, reason)

    def test_unsupported_layer_and_config_descriptors_refuse(self) -> None:
        cases = (
            (
                {
                    "mediaType": "application/vnd.docker.image.rootfs.foreign.diff.tar.gzip"
                },
                "media_type",
            ),
            ({"urls": ["https://foreign.example/layer"]}, "foreign_layer"),
            ({"digest": "sha512:" + "0" * 128}, "invalid_digest"),
        )
        for change, reason in cases:
            with self.subTest(reason=reason):
                fixture = RegistryFixture()
                document = fixture.manifest_document()
                document["layers"][1].update(change)
                with self.assertRaises(DocumentRefused) as caught:
                    fixture.run(
                        fixture.encode(document),
                        root_type=RegistryFixture.OCI_MANIFEST,
                        redirect_config=False,
                    )
                self.assertEqual(caught.exception.reason, reason)

    def test_upstream_annotations_are_allowed_but_unknown_manifest_fields_refuse(
        self,
    ) -> None:
        fixture = RegistryFixture()
        fixture.manifest_extra = {
            "annotations": {"org.opencontainers.image.base.name": "debian"}
        }
        fixture.run(fixture.manifest_raw(), redirect_config=False)

        fixture = RegistryFixture()
        fixture.manifest_extra = {"unexpected": 1}
        with self.assertRaises(DocumentRefused) as caught:
            fixture.run(fixture.manifest_raw(), redirect_config=False)
        self.assertEqual(caught.exception.reason, "invalid_shape")

    def test_rootfs_chain_must_agree(self) -> None:
        for rootfs, reason in (
            (
                {"type": "layers", "diff_ids": [RegistryFixture.sha(b"one")]},
                "layer_count",
            ),
            (
                {
                    "type": "layers",
                    "diff_ids": [RegistryFixture.sha(b"one"), "sha256:XYZ"],
                },
                "invalid_digest",
            ),
            ({"type": "other", "diff_ids": []}, "rootfs"),
            ({"type": "layers", "diff_ids": [], "extra": 1}, "invalid_shape"),
        ):
            with self.subTest(reason=reason):
                fixture = RegistryFixture()
                fixture.config["rootfs"] = rootfs
                with self.assertRaises(DocumentRefused) as caught:
                    fixture.run(fixture.manifest_raw(), redirect_config=False)
                self.assertEqual(caught.exception.reason, reason)

    def test_receipt_rejects_disagreeing_chains(self) -> None:
        layer = Descriptor(media_type=RegistryFixture.LAYER, digest=ROOT_DIGEST, size=1)
        with self.assertRaises(ValidationError):
            RegistryReceipt(
                root_digest=ROOT_DIGEST,
                root_media_type=RegistryFixture.OCI_INDEX,
                manifest=layer,
                config=layer,
                os="linux",
                architecture="amd64",
                layers=(layer,),
                diff_ids=(ROOT_DIGEST, ROOT_DIGEST),
            )


class BoundTests(unittest.TestCase):
    def test_oversized_content_length_header_refuses_with_fixed_code(self) -> None:
        for length in ("9" * 5000, "0" * 4999 + "1"):
            with self.subTest(length=length[:3]):
                fixture = RegistryFixture()
                root = fixture.serve()
                target = "/v2/library/python/manifests/" + fixture.sha(root)
                response = FakeResponse(
                    200,
                    {
                        "Content-Type": RegistryFixture.OCI_INDEX,
                        "Content-Length": length,
                    },
                    root,
                )
                fixture.registry.routes[(REGISTRY_HOST, target)] = response
                with self.assertRaises(TransportRefused) as caught:
                    fixture.verifier(root).verify()
                self.assertEqual(caught.exception.args, ("content_length",))
                self.assertEqual(caught.exception.code, "registry_transport_refused")
                self.assertNotIn(
                    length[:50], "".join(traceback.format_exception(caught.exception))
                )
                self.assertTrue(response.closed)
                self.assertTrue(fixture.registry.connections[-1].closed)
                self.assertEqual(len(fixture.registry.requests), 2)

    def test_metadata_body_over_bound_refuses_without_content_length(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        target = "/v2/library/python/manifests/" + fixture.sha(root)
        body = b" " * (METADATA_BODY_MAX + 1)
        fixture.registry.routes[(REGISTRY_HOST, target)] = FakeResponse(
            200, {"Content-Type": RegistryFixture.OCI_INDEX}, body
        )
        with self.assertRaises(TransportRefused) as caught:
            fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "body_too_large")

    def test_deadline_is_checked_between_operations(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        ticks = iter([0.0] + [1.0] * 6 + [500.0] * 100)
        with self.assertRaises(TransportRefused) as caught:
            fixture.verifier(root, clock=lambda: next(ticks)).verify()
        self.assertEqual(caught.exception.reason, "deadline_exceeded")
        self.assertLess(len(fixture.registry.requests), 5)

    def test_request_count_is_bounded(self) -> None:
        fixture = RegistryFixture()
        root = fixture.serve()
        with mock.patch("metadata.REQUEST_COUNT_MAX", 3):
            with self.assertRaises(TransportRefused) as caught:
                fixture.verifier(root).verify()
        self.assertEqual(caught.exception.reason, "request_limit")
        self.assertEqual(len(fixture.registry.requests), 3)


class RecordingLoader:
    """Stands in for ``SSLContext.load_verify_locations``; never parses real certificates.

    Records each ``cadata`` and raises a synthetic ``ssl.SSLError`` for entries
    listed in ``bad``.
    """

    DETAIL = "SYNTHETIC-CA-DETAIL-51e0"

    def __init__(self, bad: tuple[bytes, ...] = ()) -> None:
        """Start with no loads; ``bad`` entries fail when loaded."""
        self.bad = bad
        self.loaded: list[bytes] = []

    def __call__(self, cafile=None, capath=None, cadata=None) -> None:
        """Record ``cadata`` or raise for a bad entry; file and path loads are refused."""
        if cafile is not None or capath is not None:
            raise AssertionError("file or directory trust must not be loaded")
        if cadata in self.bad:
            raise ssl.SSLError(self.DETAIL)
        self.loaded.append(cadata)


class TlsContextTests(unittest.TestCase):
    """``_tls_context`` with a fake Windows store and no real certificate or socket."""

    SERVER = ssl.Purpose.SERVER_AUTH.oid
    CLIENT = ssl.Purpose.CLIENT_AUTH.oid
    RECORDS = (
        (b"root-any-purpose", "x509_asn", True),
        (b"root-server-auth", "x509_asn", {SERVER}),
        (b"root-client-only", "x509_asn", {CLIENT}),
        (b"root-pkcs7", "pkcs_7_asn", True),
    )

    def build(self, platform, records=(), enumeration_error=None, bad=()):
        """Call ``_tls_context`` under patched platform, store and context loaders.

        Returns ``(context or None, raised exception or None, loader, mocks,
        captured stderr text, recorded warnings)``. All patches are restored.
        """
        loader = RecordingLoader(bad)
        stderr = io.StringIO()
        with ExitStack() as stack:
            stack.enter_context(mock.patch("metadata.sys.platform", platform))
            enumerate_roots = stack.enter_context(
                mock.patch(
                    "metadata.ssl.enum_certificates",
                    create=True,
                    return_value=list(records),
                    side_effect=enumeration_error,
                )
            )
            stack.enter_context(
                mock.patch.object(ssl.SSLContext, "load_verify_locations", new=loader)
            )
            default_load = stack.enter_context(
                mock.patch.object(ssl.SSLContext, "load_default_certs")
            )
            default_paths = stack.enter_context(
                mock.patch.object(ssl.SSLContext, "set_default_verify_paths")
            )
            recorded = stack.enter_context(warnings.catch_warnings(record=True))
            warnings.simplefilter("always")
            stack.enter_context(redirect_stderr(stderr))
            context, raised = None, None
            try:
                context = RegistryMetadataVerifier._tls_context()
            except ssl.SSLError as error:
                raised = error
        mocks = {
            "enumerate": enumerate_roots,
            "default_load": default_load,
            "default_paths": default_paths,
        }
        return context, raised, loader, mocks, stderr.getvalue(), list(recorded)

    def test_windows_trusts_only_eligible_root_entries_with_checks_enabled(self):
        context, raised, loader, mocks, stderr, recorded = self.build(
            "win32", self.RECORDS
        )
        self.assertIsNone(raised)
        mocks["enumerate"].assert_called_once_with("ROOT")
        self.assertEqual(loader.loaded, [b"root-any-purpose", b"root-server-auth"])
        mocks["default_load"].assert_not_called()
        mocks["default_paths"].assert_not_called()
        self.assertEqual(context.protocol, ssl.PROTOCOL_TLS_CLIENT)
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(context.verify_mode, ssl.CERT_REQUIRED)
        self.assertTrue(context.check_hostname)
        self.assertEqual((stderr, recorded), ("", []))

    def test_windows_trust_failures_refuse_the_whole_context_silently(self):
        good = (b"root-any-purpose", "x509_asn", True)
        cases = {
            "no_eligible": dict(records=self.RECORDS[2:]),
            "empty_store": dict(records=()),
            "denied": dict(enumeration_error=PermissionError(RecordingLoader.DETAIL)),
            "first_bad": dict(records=self.RECORDS, bad=(b"root-any-purpose",)),
            "late_bad": dict(records=self.RECORDS, bad=(b"root-server-auth",)),
            "malformed_trust": dict(records=(good, (b"root-x", "x509_asn", None))),
        }
        for name, arguments in cases.items():
            with self.subTest(case=name):
                context, raised, _, mocks, stderr, recorded = self.build(
                    "win32", **arguments
                )
                self.assertIsNone(context)
                self.assertIsInstance(raised, OSError)
                self.assertIsNone(raised.__cause__)
                self.assertNotIn(
                    RecordingLoader.DETAIL,
                    "".join(traceback.format_exception(raised)),
                )
                mocks["default_load"].assert_not_called()
                mocks["default_paths"].assert_not_called()
                self.assertEqual((stderr, recorded), ("", []))

    def test_other_platforms_keep_the_existing_default_load(self):
        context, raised, loader, mocks, stderr, _ = self.build("linux", self.RECORDS)
        self.assertIsNone(raised)
        mocks["default_load"].assert_called_once_with()
        mocks["enumerate"].assert_not_called()
        self.assertEqual(loader.loaded, [])
        self.assertEqual(context.minimum_version, ssl.TLSVersion.TLSv1_2)
        self.assertEqual(stderr, "")

    def test_https_connection_binds_fixed_port_timeout_and_fresh_context(self):
        context = object()
        with (
            mock.patch("metadata.http.client.HTTPSConnection") as connection_type,
            mock.patch.object(
                RegistryMetadataVerifier, "_tls_context", return_value=context
            ),
        ):
            connection = RegistryMetadataVerifier._https_connection(REGISTRY_HOST)
        connection_type.assert_called_once_with(
            REGISTRY_HOST, 443, timeout=10.0, context=context
        )
        self.assertIs(connection, connection_type.return_value)
        connection.connect.assert_not_called()
        connection.request.assert_not_called()

    def test_trust_failure_is_fixed_connection_failed_before_any_connection(self):
        stderr = io.StringIO()
        with (
            mock.patch("metadata.sys.platform", "win32"),
            mock.patch(
                "metadata.ssl.enum_certificates",
                create=True,
                side_effect=PermissionError(RecordingLoader.DETAIL),
            ),
            mock.patch("metadata.http.client.HTTPSConnection") as connection_type,
            redirect_stderr(stderr),
        ):
            verifier = RegistryMetadataVerifier()
            connection_type.assert_not_called()
            with self.assertRaises(TransportRefused) as caught:
                verifier.verify()
        connection_type.assert_not_called()
        self.assertEqual(caught.exception.args, ("connection_failed",))
        self.assertNotIn(
            RecordingLoader.DETAIL,
            "".join(traceback.format_exception(caught.exception)),
        )
        self.assertEqual(stderr.getvalue(), "")


if __name__ == "__main__":
    unittest.main()
