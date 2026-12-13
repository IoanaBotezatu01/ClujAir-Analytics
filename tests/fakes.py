"""Test doubles shared by the ingestion tests."""

import io
from typing import Any

import requests
from botocore.exceptions import ClientError

from clujair.ingestion.bronze import BronzeStore


def http_error(status: int, headers: dict[str, str] | None = None) -> requests.HTTPError:
    response = requests.Response()
    response.status_code = status
    response.headers.update(headers or {})
    return requests.HTTPError(f"HTTP {status}", response=response)


def client_error(code: str, operation: str) -> ClientError:
    return ClientError({"Error": {"Code": code, "Message": code}}, operation)


class FakeS3:
    """Minimal in-memory stand-in for the boto3 S3 client."""

    page_size = 2

    def __init__(self) -> None:
        self.objects: dict[str, dict[str, Any]] = {}
        self.put_calls = 0
        self.head_error: ClientError | None = None

    def head_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        if self.head_error is not None:
            raise self.head_error
        if Key not in self.objects:
            raise client_error("404", "HeadObject")
        return {}

    def put_object(
        self, Bucket: str, Key: str, Body: bytes, ContentType: str, Metadata: dict[str, str]
    ) -> None:
        self.put_calls += 1
        self.objects[Key] = {"body": Body, "content_type": ContentType, "metadata": Metadata}

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        return {"Body": io.BytesIO(self.objects[Key]["body"])}

    def list_objects_v2(
        self, Bucket: str, Prefix: str, ContinuationToken: str | None = None
    ) -> dict[str, Any]:
        keys = sorted(key for key in self.objects if key.startswith(Prefix))
        start = int(ContinuationToken or 0)
        page = keys[start : start + self.page_size]
        more = start + self.page_size < len(keys)
        response: dict[str, Any] = {"Contents": [{"Key": key} for key in page]}
        response["IsTruncated"] = more
        if more:
            response["NextContinuationToken"] = str(start + self.page_size)
        return response


def make_store() -> tuple[BronzeStore, FakeS3]:
    fake = FakeS3()
    return BronzeStore(fake, "bucket"), fake
