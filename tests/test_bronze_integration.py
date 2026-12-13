import uuid
from collections.abc import Iterator

import boto3
import pytest
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from clujair.config import load_settings
from clujair.ingestion.bronze import BronzeStore

pytestmark = pytest.mark.integration


@pytest.fixture
def minio() -> Iterator[tuple[BronzeStore, str]]:
    """A store on the local MinIO; skips the test when the container is not running."""
    settings = load_settings()
    client = boto3.client(
        "s3",
        endpoint_url=settings.minio_endpoint,
        aws_access_key_id=settings.minio_user,
        aws_secret_access_key=settings.minio_password,
        region_name="us-east-1",
        config=Config(connect_timeout=2, read_timeout=5, retries={"max_attempts": 1}),
    )
    try:
        client.head_bucket(Bucket=settings.minio_bucket)
    except (BotoCoreError, ClientError) as error:
        pytest.skip(f"MinIO not available: {error}")

    prefix = f"bronze-test/{uuid.uuid4().hex}/"
    yield BronzeStore(client, settings.minio_bucket), prefix

    for key in BronzeStore(client, settings.minio_bucket).list_keys(prefix):
        client.delete_object(Bucket=settings.minio_bucket, Key=key)


def test_round_trip_and_write_once_against_real_minio(
    minio: tuple[BronzeStore, str],
) -> None:
    store, prefix = minio
    key = f"{prefix}pm10.json"
    rows = [{"sensorId": "s1", "type": "pm10", "value": "3"}]

    assert store.put_json(key, rows, metadata={"row_count": "1"}) is True
    assert store.put_json(key, [], metadata={"row_count": "0"}) is False

    assert store.get_json(key) == rows
    assert store.list_keys(prefix) == [key]
