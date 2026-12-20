"""Tests for review Item 5: startup S3 validation and tenant erasure calling delete_tenant_prefix."""

from unittest.mock import patch
from uuid import uuid4

import pytest

from packages.config.settings import settings
from packages.database.tenant_data import _purge_tenant_artifacts
from packages.storage import object_store


def test_validate_storage_configuration_fails_fast_when_s3_bucket_missing():
    with patch.object(settings, "storage_type", "s3"), patch.object(settings, "s3_bucket", ""):
        with pytest.raises(RuntimeError, match="S3_BUCKET"):
            object_store.validate_storage_configuration()


@pytest.mark.asyncio
async def test_purge_tenant_artifacts_deletes_stored_tenant_uploads(tmp_path):
    org1, org2 = uuid4(), uuid4()
    doc1, doc2 = uuid4(), uuid4()
    with patch.object(settings, "upload_dir", str(tmp_path)), \
         patch.object(settings, "s3_bucket", ""), \
         patch.object(settings, "storage_type", "local"):
        k1 = object_store.build_tenant_key(org1, doc1, "secret1.txt")
        k2 = object_store.build_tenant_key(org2, doc2, "secret2.txt")
        object_store.put_bytes(k1, b"org1 data")
        object_store.put_bytes(k2, b"org2 data")

        await _purge_tenant_artifacts(org1)

        with pytest.raises(FileNotFoundError):
            object_store.get_bytes(k1)
        # Org 2's file MUST remain intact
        assert object_store.get_bytes(k2) == b"org2 data"
