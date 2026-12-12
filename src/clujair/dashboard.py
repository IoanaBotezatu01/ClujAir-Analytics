"""Streamlit application foundation for the local Compose stack."""

from __future__ import annotations

import os

import streamlit as st


def main() -> None:
    """Render the infrastructure-stage placeholder."""
    st.set_page_config(page_title="ClujAir Analytics", page_icon="🌬️", layout="wide")
    st.title("ClujAir Analytics")
    st.success("Application infrastructure is ready.")
    st.caption(
        "Historical and real-time views will be added after the processing and serving layers."
    )
    st.code(os.getenv("CLUJAIR_API_URL", "http://api:8000"), language=None)


if __name__ == "__main__":
    main()
