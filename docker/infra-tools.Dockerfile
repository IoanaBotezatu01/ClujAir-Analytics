FROM python:3.11.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /opt/clujair

COPY docker/requirements-infra.txt ./requirements-infra.txt
RUN python -m pip install --no-cache-dir -r requirements-infra.txt

COPY scripts/infra ./infra

ENTRYPOINT ["python"]
