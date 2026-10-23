"""The initialize handshake names the release the server runs."""

import asyncio
import tomllib
from pathlib import Path

from fastmcp import Client

from src import main


def test_initialize_reports_the_version_in_pyproject(monkeypatch):
    monkeypatch.setattr(main, "_publish_event", lambda name, payload: None)
    pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())

    async def initialize():
        async with Client(main.mcp) as client:
            return client.initialize_result

    assert asyncio.run(initialize()).serverInfo.version == pyproject["project"]["version"]
