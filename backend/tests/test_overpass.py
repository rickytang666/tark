import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from shapely.geometry import Polygon

# Add parent directory to path
sys.path.insert(0, str(Path(__file__).parent.parent))

from app.fetchers.overpass import OverpassFetcher


@pytest.fixture
def fetcher():
    return OverpassFetcher(timeout=10)


def test_extract_height(fetcher):
    """Test height extraction logic"""
    assert fetcher._extract_height({"height": "10.5"}) == 10.5
    assert fetcher._extract_height({"height": "10m"}) == 10.0
    assert fetcher._extract_height({"building:height": "20"}) == 20.0
    assert fetcher._extract_height({}) is None
    assert fetcher._extract_height({"height": "invalid"}) is None


def test_extract_levels(fetcher):
    """Test levels extraction logic"""
    assert fetcher._extract_levels({"building:levels": "5"}) == 5
    assert fetcher._extract_levels({"levels": "3"}) == 3
    assert fetcher._extract_levels({}) is None
    assert fetcher._extract_levels({"levels": "invalid"}) is None


@patch("requests.Session.post")
def test_fetch_buildings(mock_post, fetcher):
    """Test full fetch flow with mocked API"""
    # Mock Overpass response
    mock_data = {
        "elements": [
            # Nodes for a square building
            {"type": "node", "id": 1, "lat": 43.0, "lon": -80.0},
            {"type": "node", "id": 2, "lat": 43.0, "lon": -80.01},
            {"type": "node", "id": 3, "lat": 43.01, "lon": -80.01},
            {"type": "node", "id": 4, "lat": 43.01, "lon": -80.0},
            # Way using these nodes
            {"type": "way", "id": 100, "nodes": [1, 2, 3, 4, 1], "tags": {"building": "yes", "height": "15"}},
        ]
    }

    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.json.return_value = mock_data
    mock_post.return_value = mock_response

    buildings = fetcher.fetch_buildings(43.1, 42.9, -79.9, -80.1)

    assert len(buildings) == 1
    b = buildings[0]
    assert b["id"] == 100
    assert b["type"] == "way"
    assert b["height"] == 15.0
    assert len(b["coordinates"]) == 5  # Closed loop

    # Verify coordinates match nodes
    expected_coords = [
        [-80.0, 43.0],  # Node 1
        [-80.01, 43.0],  # Node 2
        [-80.01, 43.01],  # Node 3
        [-80.0, 43.01],  # Node 4
        [-80.0, 43.0],  # Node 1
    ]
    assert b["coordinates"] == expected_coords


OUTER = [0, 90, 99, 9, 0]
COURTYARD = [33, 63, 66, 36, 33]


def parse(fetcher, ways, members, tags=None):
    """parse one building relation; node 47 sits at x 4, y 7 on a small grid"""
    nodes = [{"type": "node", "id": i, "lon": i // 10, "lat": i % 10} for i in range(100)]
    relation = {
        "type": "relation",
        "id": 500,
        "members": [{"type": "way", "ref": ref, "role": role} for ref, role in members],
        "tags": {"building": "yes", "type": "multipolygon", **(tags or {})},
    }
    return fetcher._parse_response({"elements": [relation, *ways, *nodes]})


def way(way_id, nodes, **tags):
    # overpass leaves out the tags key for a relation's member ways
    return {"type": "way", "id": way_id, "nodes": nodes, **({"tags": tags} if tags else {})}


def area(building):
    return Polygon(building["coordinates"], building.get("holes")).area


def test_saved_response_includes_relation_building(fetcher):
    with open(Path(__file__).parent / "fixtures" / "test_overpass_response.json") as f:
        buildings = fetcher._parse_response(json.load(f))

    # the response has 30 tagged ways, and two relations that describe the same building
    assert len(buildings) == 31
    assert [b["id"] for b in buildings if b["type"] == "relation"] == [8765264]


def test_relation_with_courtyard(fetcher):
    buildings = parse(fetcher, [way(1, OUTER), way(2, COURTYARD)], [(1, "outer"), (2, "inner")], {"height": "20"})

    assert [(b["id"], b["height"], len(b["holes"])) for b in buildings] == [(500, 20.0, 1)]
    assert area(buildings[0]) == 81 - 9


@pytest.mark.parametrize("order", [(1, 2, 3), (1, 3, 2), (3, 1, 2)])
def test_outline_split_over_several_ways(fetcher, order):
    # way 2 runs the other way round
    ways = [way(1, [0, 90]), way(2, [9, 99, 90]), way(3, [9, 0])]
    buildings = parse(fetcher, ways, [(ref, "outer") for ref in order])

    assert len(buildings) == 1
    assert area(buildings[0]) == 81


def test_separate_outlines_become_separate_buildings(fetcher):
    ways = [way(1, [0, 20, 29, 9, 0]), way(2, [50, 90, 99, 59, 50]), way(3, [63, 73, 76, 66, 63])]
    buildings = parse(fetcher, ways, [(1, "outer"), (2, "outer"), (3, "inner")])

    assert [area(b) for b in buildings] == [18, 36 - 3]


def test_building_mapped_as_way_and_relation_appears_once(fetcher):
    tagged = way(1, OUTER, building="yes", height="12")

    # without a courtyard the way says everything the relation does
    buildings = parse(fetcher, [tagged], [(1, "outer")])
    assert [(b["type"], b["height"]) for b in buildings] == [("way", 12.0)]

    # with one, only the relation has the full shape
    buildings = parse(fetcher, [tagged, way(2, COURTYARD)], [(1, "outer"), (2, "inner")])
    assert [(b["type"], len(b["holes"])) for b in buildings] == [("relation", 1)]


def test_building_inside_courtyard_is_kept(fetcher):
    # overpass lists this way twice, the second time without tags
    ways = [way(2, COURTYARD, building="shed"), way(1, OUTER), way(2, COURTYARD)]
    buildings = parse(fetcher, ways, [(1, "outer"), (2, "inner")])

    assert sorted((b["type"], area(b)) for b in buildings) == [("relation", 72), ("way", 9)]


def test_relation_without_closed_outline_is_logged(fetcher, caplog):
    assert parse(fetcher, [way(1, [0, 90, 99])], [(1, "outer")]) == []
    assert [(r.message, r.building_id) for r in caplog.records] == [("building_outline_missing", 500)]
