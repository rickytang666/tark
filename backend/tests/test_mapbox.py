import sys
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
from PIL import Image

# Add parent directory to path to import app modules
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.fetchers.mapbox import MapboxTerrainFetcher


@pytest.fixture
def mock_terrain_rgb_image():
    """Create a dummy 512x512 Terrain-RGB image"""
    # Create a simple gradient image
    # R * 256*256 + G * 256 + B -> Elevation
    # Let's just make it simple: flat terrain at 0m
    # 0m = -10000 + (val * 0.1) => val = 100000 => 0x0186A0
    # R=1, G=134, B=160
    width, height = 512, 512
    color = (1, 134, 160)
    image = Image.new("RGB", (width, height), color)
    return image


@pytest.fixture
def fetcher():
    return MapboxTerrainFetcher(access_token="fake_token")


def test_lat_lon_to_tile(fetcher):
    """Test coordinate to tile conversion"""
    # Waterloo: ~43.4723, -80.5449
    # Zoom 12
    x, y = fetcher._lat_lon_to_tile(43.4723, -80.5449, 12)
    assert isinstance(x, int)
    assert isinstance(y, int)
    # Expected values for this location at zoom 12
    assert x == 1131
    assert y == 1497


def test_decode_terrain_rgb(fetcher, mock_terrain_rgb_image):
    """Test RGB to elevation decoding"""
    # The mock image is set to 0m elevation
    elevation = fetcher._decode_terrain_rgb(mock_terrain_rgb_image)

    assert elevation.shape == (512, 512)
    # Allow small float error
    assert np.allclose(elevation, 0.0, atol=0.1)


@patch("requests.get")
def test_fetch_elevation(mock_get, fetcher, mock_terrain_rgb_image):
    """Test full fetch flow with mocked API"""
    # Setup mock response
    img_byte_arr = BytesIO()
    mock_terrain_rgb_image.save(img_byte_arr, format="PNG")
    img_byte_arr.seek(0)

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.content = img_byte_arr.getvalue()
    mock_get.return_value = mock_response

    # Calculate bounds that definitely fall within a tile
    # Tile 1131, 1497 at Zoom 12
    # Use center of tile to be safe
    # x=1131 -> lon roughly -80.5
    # y=1497 -> lat roughly 43.47

    north, south = 43.48, 43.47
    east, west = -80.54, -80.55

    elevation, metadata = fetcher.fetch_elevation(north, south, east, west, zoom=12)

    assert isinstance(elevation, np.ndarray)
    assert len(elevation.shape) == 2
    assert metadata["tiles_fetched"] > 0
    assert metadata["min_elevation"] is not None
    assert metadata["max_elevation"] is not None


def height_at(lat, lon):
    """made-up terrain that climbs 1 m about every 11 m north and every 8 m east"""
    return (lat - 43) * 10000 + (lon + 81) * 10000


def fake_tile(zoom, tile_x, tile_y, size=256):
    """encode height_at() as the terrain-rgb tile mapbox would serve for this position"""
    pixels = (np.arange(size) + 0.5) / size
    lons = (tile_x + pixels) / 2**zoom * 360 - 180
    lats = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (tile_y + pixels) / 2**zoom))))
    value = np.round((height_at(lats[:, None], lons[None, :]) + 10000) * 10).astype(int)
    return Image.fromarray(np.dstack([value >> 16, (value >> 8) & 255, value & 255]).astype(np.uint8))


@pytest.mark.parametrize(
    "north, south, east, west, tiles",
    [
        pytest.param(43.4775, 43.4675, -80.5370, -80.5510, 1, id="inside one tile"),
        pytest.param(43.4775, 43.4675, -80.5010, -80.5150, 2, id="across two tiles"),
        pytest.param(43.4600, 43.4200, -80.4900, -80.5400, 4, id="across four tiles"),
    ],
)
def test_elevation_covers_exactly_the_box(north, south, east, west, tiles, monkeypatch):
    fetcher = MapboxTerrainFetcher("fake_token", smoothing_sigma=0)
    monkeypatch.setattr(fetcher, "_fetch_tile", fake_tile)

    elevation, metadata = fetcher.fetch_elevation(north, south, east, west, zoom=12)

    # terrain.py spaces rows evenly in latitude, from north to south here
    rows, cols = elevation.shape
    expected = height_at(np.linspace(north, south, rows)[:, None], np.linspace(west, east, cols)[None, :])
    assert metadata["tiles_fetched"] == tiles
    # one pixel is over 2 m of height in both directions, so this catches a shift of a fraction of a pixel
    np.testing.assert_allclose(elevation, expected, atol=0.3)


def test_missing_tile_stops_the_fetch(monkeypatch):
    fetcher = MapboxTerrainFetcher("fake_token", smoothing_sigma=0)
    monkeypatch.setattr(fetcher, "_fetch_tile", lambda zoom, x, y: None if x == 1132 else fake_tile(zoom, x, y))

    with pytest.raises(ValueError, match="terrain"):
        fetcher.fetch_elevation(43.4775, 43.4675, -80.5010, -80.5150, zoom=12)
