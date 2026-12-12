"""Create the local Kafka topics required by the pipeline."""

from __future__ import annotations

import os
import time

from kafka import KafkaAdminClient
from kafka.admin import NewTopic
from kafka.errors import NoBrokersAvailable, TopicAlreadyExistsError

TOPICS = (
    NewTopic(name="air-quality.raw.v1", num_partitions=3, replication_factor=1),
    NewTopic(name="air-quality.dead-letter.v1", num_partitions=1, replication_factor=1),
    NewTopic(name="clujair.smoke.v1", num_partitions=1, replication_factor=1),
)


def main() -> None:
    bootstrap_servers = os.environ["KAFKA_BOOTSTRAP_SERVERS"]
    for attempt in range(1, 31):
        try:
            admin = KafkaAdminClient(
                bootstrap_servers=bootstrap_servers,
                client_id="clujair-topic-init",
            )
            try:
                existing = set(admin.list_topics())
                missing = [topic for topic in TOPICS if topic.name not in existing]
                if missing:
                    admin.create_topics(new_topics=missing, validate_only=False)
                    print(f"Created Kafka topics: {', '.join(topic.name for topic in missing)}")
                else:
                    print("Kafka topics already exist")
                return
            except TopicAlreadyExistsError:
                print("Kafka topics already exist")
                return
            finally:
                admin.close()
        except NoBrokersAvailable as error:
            if attempt == 30:
                raise
            print(f"Kafka not ready ({attempt}/30): {error}")
            time.sleep(2)


if __name__ == "__main__":
    main()
