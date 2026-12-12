"""FastAPI application foundation.

Step 3 exposes only infrastructure health. Versioned data endpoints are added in
the serving-layer implementation step.
"""

from fastapi import FastAPI

app = FastAPI(
    title="ClujAir Analytics API",
    version="0.1.0",
    description="Air-quality and weather analytics for Cluj-Napoca.",
)


@app.get("/health/live", tags=["health"])
def liveness() -> dict[str, str]:
    """Report that the API process is running."""
    return {"status": "ok"}


@app.get("/health/ready", tags=["health"])
def readiness() -> dict[str, str]:
    """Report Step 3 readiness; dependency checks arrive with serving logic."""
    return {"status": "ready", "stage": "infrastructure"}
