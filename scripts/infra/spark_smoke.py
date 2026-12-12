"""Submit a small distributed computation to the standalone Spark cluster."""

from pyspark.sql import SparkSession
from pyspark.sql import functions as spark_functions


def main() -> None:
    spark = SparkSession.builder.appName("clujair-infrastructure-smoke").getOrCreate()
    try:
        total = (
            spark.range(100)
            .select(spark_functions.sum("id").alias("total"))
            .collect()[0]["total"]
        )
        if total != 4950:
            raise RuntimeError(f"Unexpected Spark result: {total}")
        print("Spark distributed computation: ok (sum=4950)")
    finally:
        spark.stop()


if __name__ == "__main__":
    main()
