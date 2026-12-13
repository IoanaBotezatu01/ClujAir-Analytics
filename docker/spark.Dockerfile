FROM ghcr.io/astral-sh/uv:0.9.18 AS uv
FROM apache/spark:3.5.10-java17-python3
USER root
COPY --from=uv /uv /usr/local/bin/uv

# Keep Spark's Java, users and entrypoint; add the project's required interpreter.
ENV UV_PYTHON_INSTALL_DIR=/opt/python
RUN uv python install 3.11.14 \
    && uv venv --python 3.11.14 /opt/clujair/venv \
    && uv pip install --python /opt/clujair/venv/bin/python \
        boto3==1.35.99 pydantic==2.12.5 python-dotenv==1.0.1 requests==2.32.4 tzdata==2025.3
ENV PATH=/opt/clujair/venv/bin:$PATH \
    PYSPARK_PYTHON=/opt/clujair/venv/bin/python \
    PYSPARK_DRIVER_PYTHON=/opt/clujair/venv/bin/python
COPY src /opt/clujair/src
RUN mkdir -p /opt/clujair/staging && chown spark:spark /opt/clujair/staging
ENV PYTHONPATH=/opt/clujair/src
USER spark
