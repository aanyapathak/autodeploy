"""Immutable artifact validation and release manifest definitions."""
from datetime import datetime, timezone
import hashlib
import json
import re
from uuid import uuid4

SHA256_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ALLOWED_DIGEST_SOURCES = frozenset({"registry_manifest", "oci_layout_descriptor"})
PROTECTED_ENVIRONMENTS = frozenset({"staging", "demo", "production", "prod"})


class ArtifactValidationError(ValueError):
    """Raised when an artifact or release manifest violates immutability or policy rules."""


def is_valid_sha256_digest(value):
    return isinstance(value, str) and bool(SHA256_DIGEST_RE.match(value))


def compute_config_checksum(config_dict):
    """Compute a deterministic SHA-256 digest of a normalized configuration dictionary."""
    canonical = json.dumps(config_dict or {}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(canonical).hexdigest()


def build_release_manifest(
    *,
    artifact_id,
    image_digest,
    digest_source,
    configuration_version,
    schema_version,
    environment,
    compatible_schema_range=(1, 2),
    image_tag_display=None,
    image_config_id=None,
    oci_descriptor=None,
    commit_sha=None,
    previous_known_good=None,
    release_id=None,
    fault_mode="none",
    disposable_target=False,
    display_name=None,
):
    """Construct and strictly validate an immutable release manifest."""
    if not artifact_id or not isinstance(artifact_id, str):
        raise ArtifactValidationError("artifact_id is required")
    if digest_source not in ALLOWED_DIGEST_SOURCES:
        raise ArtifactValidationError(
            f"digest_source must be one of {sorted(ALLOWED_DIGEST_SOURCES)}, not {digest_source!r}"
        )
    if not is_valid_sha256_digest(image_digest):
        raise ArtifactValidationError(
            "image_digest must be an immutable sha256:<64-hex> digest; mutable tags are display-only"
        )
    if image_config_id is not None:
        if not is_valid_sha256_digest(image_config_id):
            raise ArtifactValidationError("image_config_id must be a sha256:<64-hex> identifier when provided")
        if image_config_id == image_digest:
            raise ArtifactValidationError(
                "image_config_id cannot be used as the registry manifest image_digest"
            )
    if digest_source == "oci_layout_descriptor":
        if not isinstance(oci_descriptor, dict) or oci_descriptor.get("digest") != image_digest:
            raise ArtifactValidationError("oci_layout_descriptor requires matching oci_descriptor.digest")
        if not oci_descriptor.get("mediaType"):
            raise ArtifactValidationError("oci_descriptor.mediaType is required")

    if not configuration_version or not isinstance(configuration_version, str):
        raise ArtifactValidationError("configuration_version is required")
    if not isinstance(schema_version, int) or schema_version < 1:
        raise ArtifactValidationError("schema_version must be a positive integer")
    if (
        not isinstance(compatible_schema_range, (list, tuple))
        or len(compatible_schema_range) != 2
        or compatible_schema_range[0] > compatible_schema_range[1]
    ):
        raise ArtifactValidationError("compatible_schema_range must be [min, max]")
    if not (compatible_schema_range[0] <= schema_version <= compatible_schema_range[1]):
        raise ArtifactValidationError("schema_version must lie within compatible_schema_range")
    if not environment or not isinstance(environment, str):
        raise ArtifactValidationError("environment is required")

    env_norm = environment.strip().lower()
    if fault_mode != "none" and env_norm in PROTECTED_ENVIRONMENTS and not disposable_target:
        raise ArtifactValidationError(
            f"Fault mode {fault_mode!r} is rejected for non-disposable environment {environment!r}"
        )

    provenance = {"commit_sha": commit_sha} if commit_sha else {"commit_sha": None}

    return {
        "release_id": release_id or f"rel-{uuid4().hex[:12]}",
        "artifact_id": artifact_id,
        "display_name": display_name or artifact_id,
        "image_digest": image_digest,
        "digest_source": digest_source,
        "image_tag_display": image_tag_display,
        "image_config_id": image_config_id,
        "oci_descriptor": oci_descriptor,
        "source_provenance": provenance,
        "configuration_version": configuration_version,
        "schema_version": schema_version,
        "compatible_schema_range": [int(compatible_schema_range[0]), int(compatible_schema_range[1])],
        "environment": environment,
        "previous_known_good": previous_known_good,
        "fault_mode": fault_mode,
        "disposable_target": bool(disposable_target),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def validate_release_manifest(manifest):
    """Re-validate an existing manifest dictionary."""
    if not isinstance(manifest, dict):
        raise ArtifactValidationError("Manifest must be a JSON object")
    prov = manifest.get("source_provenance") or {}
    return build_release_manifest(
        artifact_id=manifest.get("artifact_id"),
        image_digest=manifest.get("image_digest"),
        digest_source=manifest.get("digest_source"),
        configuration_version=manifest.get("configuration_version"),
        schema_version=manifest.get("schema_version"),
        environment=manifest.get("environment"),
        compatible_schema_range=manifest.get("compatible_schema_range", (1, 2)),
        image_tag_display=manifest.get("image_tag_display"),
        image_config_id=manifest.get("image_config_id"),
        oci_descriptor=manifest.get("oci_descriptor"),
        commit_sha=prov.get("commit_sha"),
        previous_known_good=manifest.get("previous_known_good"),
        release_id=manifest.get("release_id"),
        fault_mode=manifest.get("fault_mode", "none"),
        disposable_target=manifest.get("disposable_target", False),
        display_name=manifest.get("display_name"),
    )


def check_schema_compatibility(target_range, observed_db_schema):
    """Verify an artifact/rollback target supports the current live DB schema (no destructive auto-rollback)."""
    if observed_db_schema is None:
        return False, "database_schema_unknown"
    min_ver, max_ver = int(target_range[0]), int(target_range[1])
    if observed_db_schema < min_ver:
        return False, f"db_schema_{observed_db_schema}_below_min_{min_ver}"
    if observed_db_schema > max_ver:
        return False, f"db_schema_{observed_db_schema}_incompatible_with_target_max_{max_ver}"
    return True, "compatible"
