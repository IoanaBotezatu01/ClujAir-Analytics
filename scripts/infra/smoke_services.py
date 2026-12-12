"""Verify MinIO, Kafka, and Redis with real round trips."""

from __future__ import annotations

import os
from uuid import uuid4

import boto3
import redis
from kafka import KafkaConsumer, KafkaProducer


def check_minio(token: str) -> None:
    bucket = os.environ["MINIO_BUCKET"]
    key = f"smoke/{token}.txt"
    client = boto3.client(
        "s3",
        endpoint_url=os.environ["MINIO_ENDPOINT"],
        aws_access_key_id=os.environ["MINIO_ROOT_USER"],
        aws_secret_access_key=os.environ["MINIO_ROOT_PASSWORD"],
        region_name="us-east-1",
    )
    client.put_object(Bucket=bucket, Key=key, Body=token.encode())
    body = client.get_object(Bucket=bucket, Key=key)["Body"].read().decode()
    if body != token:
        raise RuntimeError("MinIO smoke object did not round-trip")
    client.delete_object(Bucket=bucket, Key=key)
    print("MinIO round trip: ok")


def check_kafka(token: str) -> None:
    servers = os.environ["KAFKA_BOOTSTRAP_SERVERS"]
    topic = "clujair.smoke.v1"
    producer = KafkaProducer(bootstrap_servers=servers)
    try:
        producer.send(topic, token.encode()).get(timeout=10)
        producer.flush(timeout=10)
    finally:
        producer.close()

    consumer = KafkaConsumer(
        topic,
        bootstrap_servers=servers,
        auto_offset_reset="earliest",
        enable_auto_commit=False,
        group_id=f"clujair-smoke-{token}",
        consumer_timeout_ms=10_000,
    )
    try:
        if not any(record.value.decode() == token for record in consumer):
            raise RuntimeError("Kafka smoke event was not consumed")
    finally:
        consumer.close()
    print("Kafka round trip: ok")


def check_redis(token: str) -> None:
    key = f"clujair:smoke:{token}"
    client = redis.Redis.from_url(os.environ["REDIS_URL"], decode_responses=True)
    client.set(key, token, ex=60)
    if client.get(key) != token:
        raise RuntimeError("Redis smoke value did not round-trip")
    client.delete(key)
    print("Redis round trip: ok")


def main() -> None:
    token = uuid4().hex
    check_minio(token)
    check_kafka(token)
    check_redis(token)
    print("Infrastructure service smoke tests: passed")


if __name__ == "__main__":
    main()
