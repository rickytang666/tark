import io
import logging
import sys
import traceback
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent))

import app.main as main
from app.fetchers.mapbox import MapboxTerrainFetcher
from app.textures import MapboxSatelliteFetcher

TOKEN = "pk.secret-token"


def fail_with_401(url, params=None, **kwargs):
    response = requests.Response()
    response.status_code = 401
    response.reason = "Unauthorized"
    response.url = requests.Request("GET", url, params=params).prepare().url
    return response


def fail_to_connect(url, params=None, **kwargs):
    full_url = requests.Request("GET", url, params=params).prepare().url
    raise requests.ConnectionError(f"Max retries exceeded with url: {full_url}")


failures = pytest.mark.parametrize(
    "fake_get, reason",
    [
        pytest.param(fail_with_401, "401", id="http error"),
        pytest.param(fail_to_connect, "ConnectionError", id="connection error"),
    ],
)


@failures
def test_terrain_failure_hides_token(fake_get, reason, monkeypatch, capfd):
    monkeypatch.setattr(requests, "get", fake_get)

    assert MapboxTerrainFetcher(TOKEN)._fetch_tile(12, 1131, 1497) is None

    output = "".join(capfd.readouterr())
    assert TOKEN not in output
    assert "12/1131/1497" in output
    assert reason in output


@failures
def test_satellite_failure_hides_token(fake_get, reason, monkeypatch):
    monkeypatch.setattr(requests, "get", fake_get)

    with pytest.raises(Exception) as error:
        MapboxSatelliteFetcher(TOKEN).fetch_satellite_image(43.48, 43.46, -80.52, -80.54)

    printed = "".join(traceback.format_exception(error.value))
    assert TOKEN not in printed
    assert "satellite" in str(error.value)
    assert reason in str(error.value)


def test_urllib3_warnings_hide_token(monkeypatch):
    output = io.StringIO()
    monkeypatch.setattr(main.logHandler, "stream", output)

    url = f"https://api.mapbox.com/tile?access_token={TOKEN}"
    logging.getLogger("urllib3.connection").warning("Failed to parse headers (url=%s)", url)

    assert TOKEN not in output.getvalue()
