from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from aiobotocore.config import AioConfig
from aiobotocore.session import get_session
from botocore.exceptions import ClientError

from app.core.config import Settings

logger = logging.getLogger(__name__)


class StorageError(Exception):
    pass


class ObjectNotFoundError(StorageError):
    """The object is not there, so asking again will not help."""


class StorageService:
    def __init__(self, settings: Settings) -> None:
        self.bucket = settings.storage_bucket
        self.endpoint = settings.storage_endpoint
        self.public_endpoint = settings.storage_public_endpoint
        self.region = settings.storage_region
        self.access_key = settings.storage_access_key
        self.secret_key = settings.storage_secret_key.get_secret_value() if settings.storage_secret_key else None

        self._session = get_session()

    def _get_client_kwargs(self) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "service_name": "s3",
            "region_name": self.region,
        }
        if self.endpoint:
            kwargs["endpoint_url"] = self.endpoint
        if self.access_key and self.secret_key:
            kwargs["aws_access_key_id"] = self.access_key
            kwargs["aws_secret_access_key"] = self.secret_key
        return kwargs

    def _browser_client_kwargs(self) -> dict[str, Any]:
        """For signed URLs a browser opens: the signature covers the host, so sign for the public origin."""
        kwargs = self._get_client_kwargs()
        if self.public_endpoint:
            kwargs["endpoint_url"] = self.public_endpoint
        kwargs["config"] = AioConfig(signature_version="s3v4", s3={"addressing_style": "path"})
        return kwargs

    async def generate_presigned_put_url(self, object_key: str, mime_type: str, expires_in_seconds: int = 900) -> str:
        """
        Generate a short-lived presigned PUT URL for uploading objects directly to S3/MinIO.
        """
        client_kwargs = self._browser_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                url = await client.generate_presigned_url(
                    "put_object",
                    Params={
                        "Bucket": self.bucket,
                        "Key": object_key,
                        "ContentType": mime_type,
                    },
                    ExpiresIn=expires_in_seconds,
                )
                return str(url)
        except Exception as exc:
            logger.error("Failed to generate presigned URL: %s", exc)
            raise StorageError("Could not generate presigned upload URL") from exc

    async def generate_presigned_get_url(self, object_key: str, expires_in_seconds: int = 3600) -> str:
        """
        Generate a short-lived presigned GET URL for downloading objects from S3/MinIO.
        """
        client_kwargs = self._browser_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                url = await client.generate_presigned_url(
                    "get_object",
                    Params={
                        "Bucket": self.bucket,
                        "Key": object_key,
                    },
                    ExpiresIn=expires_in_seconds,
                )
                return str(url)
        except Exception as exc:
            logger.error("Failed to generate presigned GET URL: %s", exc)
            raise StorageError("Could not generate presigned download URL") from exc

    async def object_exists(self, object_key: str) -> bool:
        """
        Verify that an object exists in the bucket.
        """
        client_kwargs = self._get_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                await client.head_object(Bucket=self.bucket, Key=object_key)
                return True
        except Exception:
            return False

    async def bucket_reachable(self) -> bool:
        """True if the configured bucket exists and the credentials can reach it."""
        client_kwargs = self._get_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                await client.head_bucket(Bucket=self.bucket)
                return True
        except Exception:
            return False

    async def put_object_bytes(self, object_key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        client_kwargs = self._get_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                await client.put_object(Bucket=self.bucket, Key=object_key, Body=data, ContentType=content_type)
        except Exception as exc:
            logger.error("Failed to put object %s: %s", object_key, exc)
            raise StorageError("Could not store object") from exc

    async def get_object_bytes(self, object_key: str) -> bytes:
        client_kwargs = self._get_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                response = await client.get_object(Bucket=self.bucket, Key=object_key)
                async with response["Body"] as stream:
                    return bytes(await stream.read())
        except Exception as exc:
            logger.error("Failed to read object %s: %s", object_key, exc)
            raise StorageError("Could not read object") from exc

    async def delete_objects(self, keys: list[str]) -> None:
        """Delete objects. S3 treats a key that is already gone as success, so retries are safe."""
        client_kwargs = self._get_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                # One request per key: the batch API needs checksums not every S3 server accepts.
                for key in keys:
                    await client.delete_object(Bucket=self.bucket, Key=key)
        except Exception as exc:
            logger.error("Failed to delete objects: %s", exc)
            raise StorageError("Could not delete objects") from exc

    async def list_object_keys(self, prefix: str) -> list[str]:
        """Return every key under ``prefix`` in lexical order (handles pagination)."""
        client_kwargs = self._get_client_kwargs()
        keys: list[str] = []
        try:
            async with self._session.create_client(**client_kwargs) as client:
                paginator = client.get_paginator("list_objects_v2")
                async for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                    keys.extend(item["Key"] for item in page.get("Contents", []))
        except Exception as exc:
            logger.error("Failed to list objects under %s: %s", prefix, exc)
            raise StorageError("Could not list objects") from exc
        return sorted(keys)

    async def latest_modified(self, prefix: str) -> datetime | None:
        """When the newest object under ``prefix`` was written, or None if there is none."""
        client_kwargs = self._get_client_kwargs()
        latest: datetime | None = None
        try:
            async with self._session.create_client(**client_kwargs) as client:
                paginator = client.get_paginator("list_objects_v2")
                async for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
                    for item in page.get("Contents", []):
                        latest = max(latest or item["LastModified"], item["LastModified"])
        except Exception as exc:
            logger.error("Failed to list objects under %s: %s", prefix, exc)
            raise StorageError("Could not list objects") from exc
        return latest

    async def download_to_path(self, object_key: str, destination: str) -> None:
        """Stream an object to a local file without holding it in memory."""
        client_kwargs = self._get_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                response = await client.get_object(Bucket=self.bucket, Key=object_key)
                # `async with body` yields the raw aiohttp response, whose read() takes no size.
                body = response["Body"]
                async with body:
                    with open(destination, "wb") as handle:
                        while chunk := await body.read(1024 * 1024):
                            handle.write(chunk)
        except Exception as exc:
            logger.error("Failed to download %s: %s", object_key, exc)
            if isinstance(exc, ClientError) and exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise ObjectNotFoundError("Object not found") from exc
            raise StorageError("Could not download object") from exc

    async def upload_from_path(self, source: str, object_key: str, content_type: str = "application/octet-stream") -> None:
        client_kwargs = self._get_client_kwargs()
        try:
            async with self._session.create_client(**client_kwargs) as client:
                with open(source, "rb") as handle:
                    await client.put_object(Bucket=self.bucket, Key=object_key, Body=handle, ContentType=content_type)
        except Exception as exc:
            logger.error("Failed to upload %s: %s", object_key, exc)
            raise StorageError("Could not upload object") from exc
