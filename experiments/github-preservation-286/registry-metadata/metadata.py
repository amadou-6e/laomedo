"""R0 public registry index -> linux/amd64 manifest -> config digest chain.

Classes only. No caller, CLI, cache, file write or retry. Constructing the
verifier opens no connection; ``verify`` is the only network-capable path.
"""

import contextlib
import hashlib
import http.client
import json
import re
import ssl
import sys
import time
from collections.abc import Callable
from urllib.parse import urlsplit

from errors import (
    AuthRefused,
    DigestMismatch,
    DocumentRefused,
    PlatformRefused,
    TransportRefused,
)
from models import Descriptor, MetadataVerification, PublicDocuments, RegistryReceipt
from settings import (
    ARCHITECTURE,
    AUTH_HOST,
    AUTH_PATH,
    BLOB_PATH_PREFIX,
    CDN_HOST,
    CONFIG_MEDIA_TYPES,
    CONTENT_LENGTH_DIGITS_MAX,
    DESCRIPTOR_KEYS,
    HTTPS_PORT,
    INDEX_ENTRY_MAX,
    INDEX_KEYS,
    INDEX_MEDIA_TYPES,
    LAYER_COUNT_MAX,
    LAYER_MEDIA_TYPES,
    LAYER_SIZE_MAX,
    MANIFEST_KEYS,
    MANIFEST_MEDIA_TYPES,
    MANIFEST_PATH_PREFIX,
    METADATA_BODY_MAX,
    OS,
    PLATFORM_KEYS,
    READ_CHUNK,
    REDIRECT_STATUSES,
    REGISTRY_HOST,
    REQUEST_COUNT_MAX,
    ROOT_DIGEST,
    ROOTFS_KEYS,
    SCHEMA_VERSION,
    SHA256_DIGEST_PATTERN,
    SOCKET_TIMEOUT_SECONDS,
    TOKEN_BODY_MAX,
    TOKEN_CONTENT_TYPES,
    TOKEN_LENGTH_MAX,
    TOTAL_BUDGET_SECONDS,
    USER_AGENT,
)


class StrictJson:
    """Strict decoding and value checks; every failure is a fixed DocumentRefused."""

    _DIGEST = re.compile(SHA256_DIGEST_PATTERN)
    _MEDIA_TYPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+/-]{0,254}")

    @classmethod
    def loads(cls, raw: bytes) -> object:
        """Decode strict UTF-8 JSON; duplicate keys and non-finite numbers refuse."""
        try:
            return json.loads(
                raw.decode("utf-8", errors="strict"),
                object_pairs_hook=cls._unique_object,
                parse_constant=cls._reject_constant,
                parse_float=cls._finite_float,
            )
        except DocumentRefused:
            raise
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise DocumentRefused("malformed_json") from None

    @classmethod
    def integer(cls, value: object, low: int, high: int) -> int:
        """Return ``value`` if it is a non-bool int in ``[low, high]``; else ``invalid_integer``."""
        if type(value) is not int or not low <= value <= high:
            raise DocumentRefused("invalid_integer")
        return value

    @classmethod
    def digest(cls, value: object) -> str:
        """Return a ``sha256:`` + 64 lowercase hex string; else ``invalid_digest``."""
        if not isinstance(value, str) or cls._DIGEST.fullmatch(value) is None:
            raise DocumentRefused("invalid_digest")
        return value

    @classmethod
    def media_type(cls, value: object) -> str:
        """Return a syntactically valid media-type token (not membership); else ``media_type``."""
        if not isinstance(value, str) or cls._MEDIA_TYPE.fullmatch(value) is None:
            raise DocumentRefused("media_type")
        return value

    @classmethod
    def object_with(
        cls, value: object, allowed: frozenset[str], required: frozenset[str] | set[str]
    ) -> dict:
        """Return a contract-owned object whose keys are closed and complete."""
        if (
            not isinstance(value, dict)
            or not required <= value.keys()
            or not value.keys() <= allowed
        ):
            raise DocumentRefused("invalid_shape")
        return value

    @classmethod
    def string_map(cls, value: object) -> None:
        """Accept upstream annotations as uninterpreted string-to-string objects."""
        if not isinstance(value, dict) or not all(
            isinstance(key, str) and isinstance(item, str)
            for key, item in value.items()
        ):
            raise DocumentRefused("invalid_shape")

    @classmethod
    def _unique_object(cls, pairs: list[tuple[str, object]]) -> dict:
        """JSON object hook: build a dict, raising ``duplicate_key`` on a repeated key."""
        result: dict = {}
        for key, value in pairs:
            if key in result:
                raise DocumentRefused("duplicate_key")
            result[key] = value
        return result

    @classmethod
    def _reject_constant(cls, name: str) -> object:
        """JSON hook for NaN/Infinity literals: always ``non_finite_number``."""
        raise DocumentRefused("non_finite_number")

    @classmethod
    def _finite_float(cls, text: str) -> float:
        """JSON float hook: overflowing literals such as ``1e999`` raise ``non_finite_number``."""
        value = float(text)
        if value != value or value in (float("inf"), float("-inf")):
            raise DocumentRefused("non_finite_number")
        return value


class RegistryMetadataVerifier:
    """Anonymously verifies the one pinned public metadata chain over HTTPS.

    The anonymous token exists only in ``verify`` locals and per-request header
    dicts; it is never stored on the instance or in any result or error.
    """

    ROOT_DIGEST = ROOT_DIGEST

    _TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]+")

    def __init__(
        self,
        connection_factory: Callable[[str], http.client.HTTPSConnection] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """Store the connection factory and clock only; no connection, environment or I/O."""
        self._connection_factory = connection_factory or self._https_connection
        self._clock = clock or time.monotonic
        self._deadline = 0.0
        self._requests = 0

    def verify(self) -> MetadataVerification:
        """Fetch and verify token -> root -> platform manifest -> config once, no retry.

        Effects: at most ``REQUEST_COUNT_MAX`` HTTPS GETs to the fixed hosts within
        the in-process budget. Returns the public receipt and verified raw bytes.
        Raises a fixed ``RegistryMetadataError`` subclass at the first failure.
        """
        self._deadline = self._clock() + TOTAL_BUDGET_SECONDS
        self._requests = 0
        token = self._anonymous_token()

        root_target = MANIFEST_PATH_PREFIX + self.ROOT_DIGEST
        root, root_type, _ = self._exchange(
            REGISTRY_HOST,
            root_target,
            INDEX_MEDIA_TYPES | MANIFEST_MEDIA_TYPES,
            METADATA_BODY_MAX,
            token,
            False,
        )
        self._expect(root, self.ROOT_DIGEST, None, "root_digest", "root_digest")
        root_document = StrictJson.loads(root)

        manifest_raw: bytes | None = None
        if root_type in INDEX_MEDIA_TYPES:
            manifest = self._index_selection(root_document, root_type)
            manifest_raw, manifest_type, _ = self._exchange(
                REGISTRY_HOST,
                MANIFEST_PATH_PREFIX + manifest.digest,
                frozenset({manifest.media_type}),
                manifest.size,
                token,
                False,
            )
            self._expect(
                manifest_raw,
                manifest.digest,
                manifest.size,
                "manifest_digest",
                "manifest_size",
            )
            manifest_document = StrictJson.loads(manifest_raw)
        else:
            manifest_type = root_type
            manifest = Descriptor(
                media_type=root_type, digest=self.ROOT_DIGEST, size=len(root)
            )
            manifest_document = root_document

        config, layers = self._manifest(manifest_document, manifest_type)
        config_raw = self._config_bytes(config, token)
        del token
        self._expect(
            config_raw, config.digest, config.size, "config_digest", "config_size"
        )
        diff_ids = self._config(StrictJson.loads(config_raw), len(layers))

        receipt = RegistryReceipt(
            root_digest=self.ROOT_DIGEST,
            root_media_type=root_type,
            manifest=manifest,
            config=config,
            os=OS,
            architecture=ARCHITECTURE,
            layers=layers,
            diff_ids=diff_ids,
        )
        documents = PublicDocuments(root=root, manifest=manifest_raw, config=config_raw)
        return MetadataVerification(receipt=receipt, documents=documents)

    @classmethod
    def _https_connection(cls, host: str) -> http.client.HTTPSConnection:
        """Direct verified TLS; no proxy, netrc, cookies or SSLKEYLOGFILE handling.

        Builds a fresh ``_tls_context`` per connection; the connection object
        opens no socket until ``request``. Trust failures raise ``ssl.SSLError``.
        """
        return http.client.HTTPSConnection(
            host, HTTPS_PORT, timeout=SOCKET_TIMEOUT_SECONDS, context=cls._tls_context()
        )

    @classmethod
    def _tls_context(cls) -> ssl.SSLContext:
        """TLS 1.2+ client context with hostname checks and required verification.

        Windows: trust only existing ``ROOT`` x509 entries valid for server
        authentication; no CA store, default paths or fallback. Enumeration
        failure, any eligible entry failing to load, or zero loaded roots raise
        one fixed ``ssl.SSLError`` (an ``OSError``) with no detail or output.
        Elsewhere: the existing ``load_default_certs()`` unchanged.
        """
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        if sys.platform != "win32":
            context.load_default_certs()
            return context
        try:
            loaded = 0
            for certificate, encoding, trust in ssl.enum_certificates("ROOT"):
                if encoding != "x509_asn":
                    continue
                if trust is not True and ssl.Purpose.SERVER_AUTH.oid not in trust:
                    continue
                context.load_verify_locations(cadata=certificate)
                loaded += 1
            if loaded == 0:
                raise ssl.SSLError("no eligible root")
        except Exception:
            raise ssl.SSLError("windows root trust unavailable") from None
        return context

    def _anonymous_token(self) -> str:
        """Fetch the fixed anonymous pull token; ``AuthRefused`` if missing or malformed."""
        raw, _, _ = self._exchange(
            AUTH_HOST, AUTH_PATH, TOKEN_CONTENT_TYPES, TOKEN_BODY_MAX, None, False
        )
        try:
            document = StrictJson.loads(raw)
        except DocumentRefused:
            raise AuthRefused("token_malformed") from None
        if not isinstance(document, dict):
            raise AuthRefused("token_malformed")
        candidates = [
            document[key] for key in ("token", "access_token") if key in document
        ]
        if not candidates:
            raise AuthRefused("token_missing")
        token = candidates[0]
        if any(candidate != token for candidate in candidates):
            raise AuthRefused("token_malformed")
        if (
            not isinstance(token, str)
            or len(token) > TOKEN_LENGTH_MAX
            or self._TOKEN.fullmatch(token) is None
        ):
            raise AuthRefused("token_malformed")
        return token

    def _config_bytes(self, config: Descriptor, token: str) -> bytes:
        """Fetch the config blob, following at most one exact-CDN redirect without the token."""
        content_types = frozenset({config.media_type, "application/octet-stream"})
        body, _, location = self._exchange(
            REGISTRY_HOST,
            BLOB_PATH_PREFIX + config.digest,
            content_types,
            config.size,
            token,
            True,
        )
        if location is None:
            return body
        body, _, _ = self._exchange(
            CDN_HOST,
            self._cdn_location(location),
            content_types,
            config.size,
            None,
            False,
        )
        return body

    def _exchange(
        self,
        host: str,
        target: str,
        content_types: frozenset[str],
        body_max: int,
        token: str | None,
        redirect_allowed: bool,
    ) -> tuple[bytes, str, str | None]:
        """One GET; returns (body, content type, redirect location or None)."""
        if self._requests >= REQUEST_COUNT_MAX:
            raise TransportRefused("request_limit")
        if token is not None and host != REGISTRY_HOST:
            raise TransportRefused("redirect_refused")
        self._requests += 1
        self._check_deadline()
        headers = {
            "Accept": ", ".join(sorted(content_types)),
            "Accept-Encoding": "identity",
            "User-Agent": USER_AGENT,
        }
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        connection = None
        response = None
        try:
            connection = self._connection_factory(host)
            connection.request("GET", target, headers=headers)
            self._check_deadline()
            response = connection.getresponse()
            self._check_deadline()
            if response.status in REDIRECT_STATUSES:
                location = response.getheader("Location")
                if not redirect_allowed or location is None:
                    raise TransportRefused("redirect_refused")
                return b"", "", location
            if response.status != 200:
                raise TransportRefused("unexpected_status")
            encoding = response.getheader("Content-Encoding")
            if encoding is not None and encoding.strip().lower() != "identity":
                raise TransportRefused("content_encoding")
            content_type = (
                (response.getheader("Content-Type") or "")
                .split(";", 1)[0]
                .strip()
                .lower()
            )
            if content_type not in content_types:
                raise TransportRefused("content_type")
            length = response.getheader("Content-Length")
            if length is not None and not (
                len(length) <= CONTENT_LENGTH_DIGITS_MAX
                and length.isascii()
                and length.isdigit()
                and int(length) <= body_max
            ):
                raise TransportRefused("content_length")
            chunks: list[bytes] = []
            total = 0
            while True:
                self._check_deadline()
                chunk = response.read(READ_CHUNK)
                if not chunk:
                    break
                total += len(chunk)
                if total > body_max:
                    raise TransportRefused("body_too_large")
                chunks.append(chunk)
            return b"".join(chunks), content_type, None
        except (OSError, http.client.HTTPException):
            raise TransportRefused("connection_failed") from None
        finally:
            if response is not None:
                with contextlib.suppress(OSError, http.client.HTTPException):
                    response.close()
            if connection is not None:
                with contextlib.suppress(OSError, http.client.HTTPException):
                    connection.close()

    def _check_deadline(self) -> None:
        """Raise ``deadline_exceeded`` once the in-process budget has passed."""
        if self._clock() > self._deadline:
            raise TransportRefused("deadline_exceeded")

    @classmethod
    def _cdn_location(cls, location: str) -> str:
        """Return the CDN request target; only absolute https to the exact CDN host."""
        if any(not 0x21 <= ord(char) <= 0x7E for char in location) or "#" in location:
            raise TransportRefused("redirect_refused")
        try:
            parts = urlsplit(location)
            port = parts.port
        except ValueError:
            raise TransportRefused("redirect_refused") from None
        if (
            parts.scheme != "https"
            or parts.netloc != CDN_HOST
            or port is not None
            or parts.username is not None
            or not parts.path.startswith("/")
        ):
            raise TransportRefused("redirect_refused")
        return parts.path + ("?" + parts.query if parts.query else "")

    @classmethod
    def _expect(
        cls,
        raw: bytes,
        digest: str,
        size: int | None,
        digest_reason: str,
        size_reason: str,
    ) -> None:
        """Check exact length (if given) then SHA-256 before any parse; ``DigestMismatch``."""
        if size is not None and len(raw) != size:
            raise DigestMismatch(size_reason)
        if "sha256:" + hashlib.sha256(raw).hexdigest() != digest:
            raise DigestMismatch(digest_reason)

    @classmethod
    def _descriptor(cls, value: object, size_max: int) -> Descriptor:
        """Validate one closed descriptor; ``data`` refuses, ``urls`` is ``foreign_layer``."""
        fields = StrictJson.object_with(
            value, DESCRIPTOR_KEYS, {"mediaType", "digest", "size"}
        )
        if "data" in fields:
            raise DocumentRefused("invalid_shape")
        if "urls" in fields:
            raise DocumentRefused("foreign_layer")
        if "annotations" in fields:
            StrictJson.string_map(fields["annotations"])
        if "artifactType" in fields:
            StrictJson.media_type(fields["artifactType"])
        return Descriptor(
            media_type=StrictJson.media_type(fields["mediaType"]),
            digest=StrictJson.digest(fields["digest"]),
            size=StrictJson.integer(fields["size"], 1, size_max),
        )

    @classmethod
    def _document_header(
        cls, value: object, allowed: frozenset[str], required: set[str], media_type: str
    ) -> dict:
        """Check closed keys, ``schemaVersion`` 2 and a body ``mediaType`` equal to the header."""
        document = StrictJson.object_with(
            value, allowed, required | {"schemaVersion", "mediaType"}
        )
        StrictJson.integer(document["schemaVersion"], SCHEMA_VERSION, SCHEMA_VERSION)
        if document["mediaType"] != media_type:
            raise DocumentRefused("media_type")
        if "annotations" in document:
            StrictJson.string_map(document["annotations"])
        return document

    @classmethod
    def _index_selection(cls, value: object, media_type: str) -> Descriptor:
        """Select the unique linux/amd64 manifest; other platforms are skipped, never assumed absent."""
        index = cls._document_header(value, INDEX_KEYS, {"manifests"}, media_type)
        entries = index["manifests"]
        if not isinstance(entries, list) or not 1 <= len(entries) <= INDEX_ENTRY_MAX:
            raise DocumentRefused("invalid_shape")
        candidates: list[tuple[Descriptor, dict]] = []
        for entry in entries:
            descriptor = cls._descriptor(entry, METADATA_BODY_MAX)
            if "platform" not in entry:
                raise PlatformRefused("platform_missing")
            platform = StrictJson.object_with(
                entry["platform"], PLATFORM_KEYS, {"os", "architecture"}
            )
            if not isinstance(platform["os"], str) or not isinstance(
                platform["architecture"], str
            ):
                raise DocumentRefused("invalid_shape")
            if (platform["os"], platform["architecture"]) == (OS, ARCHITECTURE):
                candidates.append((descriptor, platform))
        if not candidates:
            raise PlatformRefused("platform_missing")
        if len(candidates) != 1 or "variant" in candidates[0][1]:
            raise PlatformRefused("platform_ambiguous")
        selected = candidates[0][0]
        if selected.media_type in INDEX_MEDIA_TYPES:
            raise PlatformRefused("nested_index")
        if selected.media_type not in MANIFEST_MEDIA_TYPES:
            raise DocumentRefused("media_type")
        return selected

    @classmethod
    def _manifest(
        cls, value: object, media_type: str
    ) -> tuple[Descriptor, tuple[Descriptor, ...]]:
        """Return the config descriptor and 1..128 accepted stored-layer descriptors."""
        manifest = cls._document_header(
            value, MANIFEST_KEYS, {"config", "layers"}, media_type
        )
        config = cls._descriptor(manifest["config"], METADATA_BODY_MAX)
        if config.media_type not in CONFIG_MEDIA_TYPES:
            raise DocumentRefused("media_type")
        entries = manifest["layers"]
        if not isinstance(entries, list) or not 1 <= len(entries) <= LAYER_COUNT_MAX:
            raise DocumentRefused("layer_count")
        layers = tuple(cls._descriptor(entry, LAYER_SIZE_MAX) for entry in entries)
        if any(layer.media_type not in LAYER_MEDIA_TYPES for layer in layers):
            raise DocumentRefused("media_type")
        return config, layers

    @classmethod
    def _config(cls, value: object, layer_count: int) -> tuple[str, ...]:
        """Prove linux/amd64 and return the uncompressed rootfs diff IDs."""
        if not isinstance(value, dict):
            raise DocumentRefused("invalid_shape")
        if (
            value.get("os") != OS
            or value.get("architecture") != ARCHITECTURE
            or "variant" in value
        ):
            raise PlatformRefused("platform_mismatch")
        rootfs = StrictJson.object_with(value.get("rootfs"), ROOTFS_KEYS, ROOTFS_KEYS)
        if rootfs["type"] != "layers" or not isinstance(rootfs["diff_ids"], list):
            raise DocumentRefused("rootfs")
        if len(rootfs["diff_ids"]) != layer_count:
            raise DocumentRefused("layer_count")
        return tuple(StrictJson.digest(diff_id) for diff_id in rootfs["diff_ids"])
