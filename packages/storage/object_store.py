"""
Private, tenant-isolated object storage for original document uploads.

Uses private S3 storage with AES-256 server-side encryption when `S3_BUCKET` is configured.
In non-production environments without S3, stores files under `settings.upload_dir` partitioned
by organization ID. Production refuses to fall back to local disk.
"""

import os
import re
import shutil
from pathlib import Path
from typing import Optional
from uuid import UUID

from packages.config.settings import settings

_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def build_tenant_key(organization_id: UUID, document_id: UUID, filename: str) -> str:
    """Build a canonical tenant-scoped storage key with no path traversal."""
    base = os.path.basename(filename or "document")
    safe = _SAFE_NAME.sub("_", base).strip("._") or "document"
    return f"tenants/{organization_id}/documents/{document_id}/{safe[:120]}"


def _use_s3() -> bool:
    return bool(settings.s3_bucket and settings.s3_bucket.strip()) or settings.storage_type.lower() == "s3"


def validate_storage_configuration() -> None:
    """Fail fast at startup if S3 storage is required but S3_BUCKET or boto3 is missing."""
    if settings.is_production or settings.storage_type.lower() == "s3":
        if not (settings.s3_bucket and settings.s3_bucket.strip()):
            raise RuntimeError(
                "FATAL STORAGE CONFIGURATION: 'S3_BUCKET' is required in production or when STORAGE_TYPE=s3."
            )
        try:
            import boto3  # noqa: F401
        except ImportError as exc:
            raise RuntimeError(
                "FATAL STORAGE CONFIGURATION: 'boto3' package is required for S3 storage."
            ) from exc


def _s3_client():
    import boto3

    if not settings.s3_bucket:
        raise RuntimeError("S3_BUCKET must be configured when STORAGE_TYPE=s3.")
    return boto3.client("s3", region_name=settings.s3_region or None)


def _local_path(key: str) -> Path:
    if settings.is_production:
        raise RuntimeError("S3_BUCKET is required in production; local disk upload storage is disabled.")
    root = Path(settings.upload_dir).resolve()
    target = (root / key).resolve()
    if root not in target.parents:
        raise ValueError(f"Invalid storage key outside upload root: {key}")
    return target


def put_bytes(key: str, data: bytes, content_type: Optional[str] = None) -> str:
    """Store bytes privately under the given tenant-scoped key."""
    if _use_s3():
        client = _s3_client()
        kwargs = {
            "Bucket": settings.s3_bucket,
            "Key": key,
            "Body": data,
            "ServerSideEncryption": "AES256",
        }
        if content_type:
            kwargs["ContentType"] = content_type
        client.put_object(**kwargs)
        return key

    target = _local_path(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return key


def get_bytes(key: str) -> bytes:
    """Read raw bytes from private S3 or non-prod local storage."""
    if _use_s3():
        client = _s3_client()
        resp = client.get_object(Bucket=settings.s3_bucket, Key=key)
        return resp["Body"].read()

    target = _local_path(key)
    return target.read_bytes()


def delete_object(key: str) -> None:
    """Delete a stored object if it exists."""
    if not key:
        return
    if _use_s3():
        client = _s3_client()
        client.delete_object(Bucket=settings.s3_bucket, Key=key)
        return

    target = _local_path(key)
    if target.exists():
        target.unlink()


def delete_tenant_prefix(organization_id: UUID) -> int:
    """Delete all stored uploads belonging to an organization (GDPR erasure)."""
    prefix = f"tenants/{organization_id}/"
    deleted = 0
    if _use_s3():
        client = _s3_client()
        paginator = client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=settings.s3_bucket, Prefix=prefix):
            objs = [{"Key": obj["Key"]} for obj in page.get("Contents", [])]
            if objs:
                client.delete_objects(Bucket=settings.s3_bucket, Delete={"Objects": objs})
                deleted += len(objs)
        return deleted

    tenant_dir = _local_path(prefix + "x").parent
    if tenant_dir.exists():
        for p in tenant_dir.rglob("*"):
            if p.is_file():
                deleted += 1
        shutil.rmtree(tenant_dir, ignore_errors=True)
    return deleted
