"""Create the local MinIO data bucket if it does not exist."""

from __future__ import annotations

import os
import time

import boto3
from botocore.exceptions import BotoCoreError, ClientError


def main() -> None:
    endpoint = os.environ["MINIO_ENDPOINT"]
    bucket = os.environ["MINIO_BUCKET"]
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.environ["MINIO_ROOT_USER"],
        aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
        region_name="us-east-1",
    )

    for attempt in range(1, 31):
        try:
            try:
                client.head_bucket(Bucket=bucket)
                print(f"MinIO bucket already exists: {bucket}")
            except ClientError as error:
                status = error.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
                if status not in {400, 404}:
                    raise
                client.create_bucket(Bucket=bucket)
                print(f"Created MinIO bucket: {bucket}")
            return
        except (BotoCoreError, ClientError) as error:
            if attempt == 30:
                raise
            print(f"MinIO not ready ({attempt}/30): {error}")
            time.sleep(2)


if __name__ == "__main__":
    main()
