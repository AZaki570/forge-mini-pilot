"""Test setup for backend/viz_agent: puts backend on sys.path and switches the chart usefulness filter off so tiny test tables still produce charts."""

import sys
from pathlib import Path

# backend/viz_agent/test -> backend
BACKEND_ROOT = Path(__file__).resolve().parents[2]

backend_str = str(BACKEND_ROOT)
if backend_str not in sys.path:
    sys.path.insert(0, backend_str)


import os

import pytest


@pytest.fixture(autouse=True)
def _chart_mechanics_tests_use_tiny_data(monkeypatch):
    monkeypatch.setenv("SECUREQUERY_VIZ_FILTER", "off")
