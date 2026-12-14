"""Cloudflare R2 (S3-compatible) — bucket เป็น private, เปิดดูผ่าน presigned URL อายุสั้น"""
from __future__ import annotations

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.services.storage.base import Storage, validate_key


class R2Storage(Storage):
    backend = "r2"

    def __init__(self, endpoint: str, access_key: str, secret_key: str, bucket: str, presign_expires: int = 300):
        self.bucket = bucket
        self.presign_expires = presign_expires
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="auto",
            config=Config(
                signature_version="s3v4",
                retries={"max_attempts": 3, "mode": "standard"},
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                connect_timeout=5,
                read_timeout=30,
            ),
        )

    def save(self, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(Bucket=self.bucket, Key=validate_key(key), Body=data, ContentType=content_type)

    def save_stream(self, key: str, stream, content_type: str) -> None:
        stream.seek(0)
        self.client.upload_fileobj(stream, self.bucket, validate_key(key), ExtraArgs={"ContentType": content_type})

    def open(self, key: str) -> bytes:
        return self.client.get_object(Bucket=self.bucket, Key=validate_key(key))["Body"].read()

    def delete(self, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=validate_key(key))

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=validate_key(key))
            return True
        except ClientError as e:
            if e.response["Error"]["Code"] in ("404", "NoSuchKey", "NotFound"):
                return False
            raise

    def presigned_url(self, key: str, filename: str | None = None, expires: int | None = None) -> str:
        params = {"Bucket": self.bucket, "Key": validate_key(key)}
        if filename:
            safe = "".join(c for c in filename if c.isalnum() or c in "._- ")[:100] or "file"
            params["ResponseContentDisposition"] = f'inline; filename="{safe}"'
        return self.client.generate_presigned_url(
            "get_object", Params=params, ExpiresIn=expires or self.presign_expires
        )
