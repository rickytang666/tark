"""
main mesh generation pipeline
orchestrates the entire process from bbox to 3d mesh
"""

import logging
import os
from collections.abc import Callable

import trimesh
from PIL import Image, ImageDraw

from app.buildings import BuildingExtruder
from app.fetchers.mapbox import MapboxTerrainFetcher
from app.fetchers.overpass import OverpassFetcher
from app.terrain import TerrainGenerator
from app.textures import MapboxSatelliteFetcher
from app.utils.coords import approx_bbox_size

logger = logging.getLogger(__name__)


class MeshGenerator:
    """
    orchestrates the mesh generation pipeline
    """

    def __init__(self, temp_dir: str, mapbox_token: str):
        self.temp_dir = temp_dir
        self.mapbox_token = mapbox_token
        os.makedirs(temp_dir, exist_ok=True)

    def generate(
        self,
        north: float,
        south: float,
        east: float,
        west: float,
        include_buildings: bool = True,
        include_textures: bool = True,
        zoom_level: int = 12,
        texture_max_dimension: int = 1280,
        progress_callback: Callable[[int, str], None] | None = None,
    ) -> tuple[str, str | None]:
        report_progress = progress_callback or (lambda percent, message: None)

        print("\n" + "=" * 60)
        print("mesh generation pipeline")
        print("=" * 60)

        report_progress(0, "starting generation...")

        # terrain.py derives the same center from the bounds, so buildings and terrain share an origin
        center_lat = (north + south) / 2
        center_lon = (east + west) / 2

        print("[1/5] fetching elevation & building terrain...")
        report_progress(10, "building terrain...")

        # lower leaves stair steps at high zoom, higher flattens real hills
        mapbox_fetcher = MapboxTerrainFetcher(self.mapbox_token, smoothing_sigma=1.5)
        elevation_data, _ = mapbox_fetcher.fetch_elevation(
            north=north, south=south, east=east, west=west, zoom=zoom_level
        )

        terrain_gen = TerrainGenerator()
        terrain_mesh = terrain_gen.generate_mesh(
            elevation_data=elevation_data,
            bounds=(west, south, east, north),
            generate_uvs=include_textures,
        )

        print(f"  terrain: {len(terrain_mesh.vertices)} vertices")

        terrain_image = None
        if include_textures:
            print("[2/5] fetching satellite imagery...")
            report_progress(30, "fetching imagery...")

            terrain_image = self._apply_satellite_texture(terrain_mesh, north, south, east, west, texture_max_dimension)

        valid_building_meshes = []

        if include_buildings:
            print("[3/5] fetching & extruding buildings...")
            report_progress(50, "processing buildings...")

            overpass = OverpassFetcher()
            buildings_data = overpass.fetch_buildings(north, south, east, west)

            print(f"  found {len(buildings_data)} footprints")

            if buildings_data:
                extruder = BuildingExtruder(center_lat, center_lon, terrain_mesh)
                building_meshes = extruder.extrude_buildings(buildings_data)

                valid_building_meshes = [m for m in building_meshes if m is not None]

                print(f"  generated {len(valid_building_meshes)} buildings")

        print("[4/5] preparing scene...")
        report_progress(80, "preparing scene...")

        scene = trimesh.Scene()

        scene.add_geometry(terrain_mesh, node_name="Terrain", geom_name="Terrain")

        if valid_building_meshes:
            print(f"  merging {len(valid_building_meshes)} buildings...")
            combined_buildings = trimesh.util.concatenate(valid_building_meshes)

            if terrain_image:
                # the terrain image, which has the grey swatch the building uvs point at
                combined_buildings.visual = trimesh.visual.TextureVisuals(
                    uv=combined_buildings.visual.uv,
                    image=terrain_image,
                )
            else:
                combined_buildings.visual.material = trimesh.visual.material.SimpleMaterial(
                    diffuse=(128, 128, 128, 255)
                )

            scene.add_geometry(combined_buildings, node_name="Buildings", geom_name="Buildings")

        print("[5/5] exporting scene...")
        report_progress(90, "exporting...")

        obj_path = os.path.join(self.temp_dir, "scene.obj")
        scene.export(obj_path, file_type="obj", include_normals=True)

        mtl_path = obj_path.replace(".obj", ".mtl")
        if not os.path.exists(mtl_path):
            mtl_path = None

        print("\n\033[32mgeneration complete\033[0m")
        print(f"files: {os.path.basename(obj_path)}")

        report_progress(100, "Done")

        return obj_path, mtl_path

    def _apply_satellite_texture(
        self, terrain_mesh: trimesh.Trimesh, north: float, south: float, east: float, west: float, max_dimension: int
    ) -> Image.Image | None:
        """texture the terrain with satellite imagery and return the image, or None if the download failed"""
        # match the area's shape, so the image isn't stretched
        w_meters, h_meters = approx_bbox_size(north, south, east, west)
        aspect = w_meters / h_meters if h_meters > 0 else 1.0
        if aspect >= 1.0:
            width = max_dimension
            height = int(max_dimension / aspect)
        else:
            height = max_dimension
            width = int(max_dimension * aspect)

        try:
            image = MapboxSatelliteFetcher(self.mapbox_token).fetch_satellite_image(
                north, south, east, west, width, height
            )
            # a copy forgets the download's file format, so trimesh always exports a png
            image = image.copy()

            # every building face maps near uv (0, 0), the bottom-left of the image, so paint a grey swatch there
            swatch_size = 32
            ImageDraw.Draw(image).rectangle(
                [0, image.height - swatch_size, swatch_size, image.height], fill=(140, 140, 140)
            )

            terrain_mesh.visual = trimesh.visual.TextureVisuals(uv=terrain_mesh.visual.uv, image=image)
            return image
        except Exception as e:
            logger.warning("texture_failed", extra={"error": str(e)}, exc_info=True)
            return None
