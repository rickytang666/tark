"""
overpass api fetcher for openstreetmap data
fetches building footprints and other features
"""

import logging
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from shapely.geometry import Point, Polygon
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)


class OverpassFetcher:
    """
    fetches osm data via overpass api
    """

    def __init__(self, timeout: int = 45):
        """
        initialize overpass fetcher

        args:
            timeout: query timeout in seconds
        """
        self.base_url = "https://overpass-api.de/api/interpreter"
        self.timeout = timeout

        # configure retry strategy
        self.session = requests.Session()
        retries = Retry(total=3, backoff_factor=1, status_forcelist=[500, 502, 503, 504], allowed_methods=["POST"])
        self.session.mount("https://", HTTPAdapter(max_retries=retries))

    def fetch_buildings(self, north: float, south: float, east: float, west: float) -> list[dict[str, Any]]:
        """
        fetch building footprints from osm

        args:
            north: north latitude
            south: south latitude
            east: east longitude
            west: west longitude

        returns:
            list of building dictionaries with footprints and metadata
        """
        # 1. build query
        query = self._build_query(north, south, east, west)

        # 2. send request
        try:
            data = self._post_query(self.base_url, query)
        except requests.exceptions.RequestException as e:
            # try backup server if main one fails
            try:
                print(f"Main Overpass server failed: {e}. Trying backup...")
                data = self._post_query("https://lz4.overpass-api.de/api/interpreter", query)
            except requests.exceptions.RequestException as e2:
                raise RuntimeError(f"Overpass API request failed (main and backup): {e2}") from e2

        # 3. parse response
        buildings = self._parse_response(data)

        return buildings

    def _post_query(self, url: str, query: str) -> dict[str, Any]:
        response = self.session.post(
            url,
            data={"data": query},
            headers={"User-Agent": "Tark3DGenerator/0.1.0"},  # osm asks clients to identify themselves
            timeout=self.timeout + 10,  # allow some buffer over the query timeout
        )
        response.raise_for_status()
        return response.json()

    def _build_query(self, north: float, south: float, east: float, west: float) -> str:
        """
        build overpass ql query for buildings

        args:
            north, south, east, west: bounding box coordinates

        returns:
            overpass ql query string
        """
        bbox = f"{south},{west},{north},{east}"

        query = f"""
        [out:json][timeout:{self.timeout}];
        (
          way["building"]({bbox});
          relation["building"]({bbox});
        );
        out body;
        >;
        out skel qt;
        """

        return query

    def _parse_response(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        """
        parse overpass api response into building data

        args:
            data: json response from overpass api

        returns:
            list of building dictionaries
        """
        elements = data.get("elements", [])

        nodes = {elem["id"]: elem for elem in elements if elem["type"] == "node"}
        ways = {elem["id"]: elem for elem in elements if elem["type"] == "way"}
        relations = {elem["id"]: elem for elem in elements if elem["type"] == "relation" and "tags" in elem}
        # the query returns a relation's member ways without tags, so those aren't buildings of their own
        building_ways = {elem["id"]: elem for elem in elements if elem["type"] == "way" and "tags" in elem}

        relation_buildings = []
        for relation in relations.values():
            members = relation.get("members", [])
            outline_ids = [m["ref"] for m in members if m["role"] in ("outer", "outline") and m["type"] == "way"]
            has_courtyard = any(m["role"] == "inner" for m in members)

            if any(m["type"] == "relation" and m["role"] == "outline" and m["ref"] in relations for m in members):
                continue  # the same building as the relation it points to

            if outline_ids and not has_courtyard and all(i in building_ways for i in outline_ids):
                continue  # the same building as its ways, which carry their own heights

            parsed = self._parse_relation(relation, nodes, ways)
            if not parsed:
                logger.warning("building_outline_missing", extra={"building_id": relation["id"]})
                continue

            relation_buildings.extend(parsed)
            for way_id in outline_ids:
                building_ways.pop(way_id, None)

        way_buildings = [self._parse_way(way, nodes) for way in building_ways.values()]
        return [building for building in way_buildings if building] + relation_buildings

    def _parse_way(self, way: dict[str, Any], nodes: dict[int, dict]) -> dict[str, Any] | None:
        """
        parse a way (simple building) into building data

        args:
            way: way element from osm
            nodes: dictionary of node_id -> node data

        returns:
            building dictionary or none if invalid
        """
        tags = way.get("tags", {})
        coordinates = self._node_coordinates(way.get("nodes", []), nodes)

        if len(coordinates) < 3:
            return None  # not a valid polygon

        # extract building metadata
        building_type = tags.get("building", "yes")
        height = self._extract_height(tags)
        levels = self._extract_levels(tags)
        name = tags.get("name", None)

        return {
            "id": way["id"],
            "type": "way",
            "coordinates": coordinates,
            "building_type": building_type,
            "height": height,
            "levels": levels,
            "name": name,
            "tags": tags,
        }

    def _parse_relation(
        self, relation: dict[str, Any], nodes: dict[int, dict], ways: dict[int, dict]
    ) -> list[dict[str, Any]]:
        """
        parse a relation (building with courtyards or several outlines) into building data

        args:
            relation: relation element from osm
            nodes: dictionary of node_id -> node data
            ways: dictionary of way_id -> way data

        returns:
            one building dictionary per closed outline
        """
        tags = relation.get("tags", {})

        def rings(*roles: str) -> list[list[list[float]]]:
            members = [m for m in relation.get("members", []) if m["type"] == "way" and m["role"] in roles]
            return self._join_ways([ways[m["ref"]] for m in members if m["ref"] in ways], nodes)

        holes = rings("inner")

        return [
            {
                "id": relation["id"],
                "type": "relation",
                "coordinates": outline,
                "holes": [hole for hole in holes if Polygon(outline).covers(Point(hole[0]))],
                "building_type": tags.get("building", "yes"),
                "height": self._extract_height(tags),
                "levels": self._extract_levels(tags),
                "name": tags.get("name", None),
                "tags": tags,
            }
            for outline in rings("outer", "outline")
        ]

    def _join_ways(self, ways: list[dict[str, Any]], nodes: dict[int, dict]) -> list[list[list[float]]]:
        """
        join ways end to end into closed rings, dropping any that don't close

        ways can come in any order and run in either direction
        """
        pending = [way["nodes"] for way in ways if way.get("nodes")]
        rings = []

        while pending:
            ring = pending.pop(0)
            while ring[0] != ring[-1]:
                following = next((i for i in pending if ring[-1] in (i[0], i[-1])), None)
                if following is None:
                    break
                pending.remove(following)
                ring = ring + (following if following[0] == ring[-1] else following[::-1])[1:]

            coordinates = self._node_coordinates(ring, nodes)
            if ring[0] == ring[-1] and len(coordinates) >= 4:
                rings.append(coordinates)

        return rings

    def _node_coordinates(self, node_ids: list[int], nodes: dict[int, dict]) -> list[list[float]]:
        """get [lon, lat] for each node, skipping nodes missing from the response"""
        return [[nodes[i]["lon"], nodes[i]["lat"]] for i in node_ids if i in nodes]

    def _extract_height(self, tags: dict[str, str]) -> float | None:
        """extract building height from tags"""
        for key in ("height", "building:height"):
            if key in tags:
                try:
                    return float(tags[key].replace("m", "").strip())
                except ValueError:
                    pass

        return None

    def _extract_levels(self, tags: dict[str, str]) -> int | None:
        """extract number of building levels from tags"""
        for key in ("building:levels", "levels"):
            if key in tags:
                try:
                    return int(tags[key])
                except ValueError:
                    pass

        return None
