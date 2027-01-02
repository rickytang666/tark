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
from app.utils.mesh import export_obj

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
        debug: bool = False,
    ) -> tuple[str, str | None, list[str]]:
        report_progress = progress_callback or (lambda percent, message: None)

        print("\n" + "=" * 60)
        print("mesh generation pipeline")
        print("=" * 60)

        report_progress(0, "starting generation...")

        # Central Definition of Origin
        center_lat = (north + south) / 2
        center_lon = (east + west) / 2

        # ---------------------------------------------------------
        # 1. GENERATE TERRAIN
        # ---------------------------------------------------------
        print("[1/5] fetching elevation & building terrain...")
        report_progress(10, "building terrain...")

        mapbox_fetcher = MapboxTerrainFetcher(self.mapbox_token, smoothing_sigma=5)
        elevation_data, _ = mapbox_fetcher.fetch_elevation(
            north=north, south=south, east=east, west=west, zoom=zoom_level
        )

        terrain_gen = TerrainGenerator()
        # Terrain is generated already centered at (0,0) via CoordinateTransformer
        terrain_mesh = terrain_gen.generate_mesh(
            elevation_data=elevation_data,
            bounds=(west, south, east, north),
            generate_uvs=include_textures,
        )

        print(f"  terrain: {len(terrain_mesh.vertices)} vertices")

        if debug:
            print("  [debug] exporting terrain_only.obj")
            export_obj(terrain_mesh, os.path.join(self.temp_dir, "debug_terrain_only"))

        # ---------------------------------------------------------
        # 2. FETCH & APPLY SATELLITE TEXTURE
        # ---------------------------------------------------------
        terrain_texture_path = None
        if include_textures:
            print("[2/5] fetching satellite imagery...")
            report_progress(30, "fetching imagery...")

            terrain_texture_path = self._apply_satellite_texture(
                terrain_mesh, north, south, east, west, texture_max_dimension
            )

        # ---------------------------------------------------------
        # 3. BUILDINGS
        # ---------------------------------------------------------
        valid_building_meshes = []

        if include_buildings:
            print("[3/5] fetching & extruding buildings...")
            report_progress(50, "processing buildings...")

            overpass = OverpassFetcher()
            buildings_data = overpass.fetch_buildings(north, south, east, west)

            print(f"  found {len(buildings_data)} footprints")

            if buildings_data:
                # Initialize Extruder with SAME center
                extruder = BuildingExtruder(center_lat, center_lon, terrain_mesh)
                building_meshes = extruder.extrude_buildings(buildings_data)

                # filter out None values (failed buildings)
                valid_building_meshes = [m for m in building_meshes if m is not None]

                print(f"  generated {len(valid_building_meshes)} buildings")

                if debug and valid_building_meshes:
                    print(f"  [debug] exporting {len(valid_building_meshes)} buildings to debug_buildings_only.obj")
                    # Temporarily merge just buildings for debug export
                    # We accept the cost of an extra merge for debugging safety
                    debug_buildings = trimesh.util.concatenate(valid_building_meshes)
                    export_obj(debug_buildings, os.path.join(self.temp_dir, "debug_buildings_only"))

        # ---------------------------------------------------------
        # 4. PREPARE SCENE
        # ---------------------------------------------------------
        print("[4/5] preparing scene...")
        report_progress(80, "preparing scene...")

        scene = trimesh.Scene()

        # Add Terrain (Verified Texture is Set)
        # Note: Terrain UVs map to the satellite image
        scene.add_geometry(terrain_mesh, node_name="Terrain", geom_name="Terrain")

        if valid_building_meshes:
            # Consolidate buildings into one mesh for easier handling
            print(f"  merging {len(valid_building_meshes)} buildings...")
            combined_buildings = trimesh.util.concatenate(valid_building_meshes)

            if terrain_texture_path:
                # Assign the SHARED Texture (with Grey Swatch)
                combined_buildings.visual = trimesh.visual.TextureVisuals(
                    uv=combined_buildings.visual.uv,  # Preserves the UVs we calculated in buildings.py
                    image=Image.open(terrain_texture_path),
                )
            else:
                # Fallback to Grey Color if no texture
                combined_buildings.visual.material = trimesh.visual.material.SimpleMaterial(
                    diffuse=(128, 128, 128, 255)
                )

            scene.add_geometry(combined_buildings, node_name="Buildings", geom_name="Buildings")

        # ---------------------------------------------------------
        # 5. EXPORT
        # ---------------------------------------------------------
        print("[5/5] exporting scene...")
        report_progress(90, "exporting...")

        # Texture Handling
        # If terrain has a texture image, ensure it survives export.
        # Trimesh Scene export handles this better than explicit merge.

        output_path = os.path.join(self.temp_dir, "scene.obj")

        # Export
        # Trimesh export_scene_obj returns bytes or string depending on params?
        # The export() method on scene dispatches based on file extension.
        scene.export(output_path, file_type="obj", include_normals=True)

        obj_path = output_path

        mtl_path = obj_path.replace(".obj", ".mtl")
        if not os.path.exists(mtl_path):
            mtl_path = None

        print("\n\033[32mgeneration complete\033[0m")
        print(f"files: {os.path.basename(obj_path)}")

        report_progress(100, "Done")

        texture_files = [terrain_texture_path] if terrain_texture_path else []
        return obj_path, mtl_path, texture_files

    def _apply_satellite_texture(
        self, terrain_mesh: trimesh.Trimesh, north: float, south: float, east: float, west: float, max_dimension: int
    ) -> str | None:
        """texture the terrain with satellite imagery and return the image path, or None if the download failed"""
        # match the area's shape, so the image isn't stretched
        w_meters, h_meters = approx_bbox_size(north, south, east, west)
        aspect = w_meters / h_meters if h_meters > 0 else 1.0
        if aspect >= 1.0:
            width = max_dimension
            height = int(max_dimension / aspect)
        else:
            height = max_dimension
            width = int(max_dimension * aspect)

        texture_path = None
        try:
            _, texture_path = MapboxSatelliteFetcher(self.mapbox_token).fetch_satellite_image(
                north, south, east, west, width, height, os.path.join(self.temp_dir, "terrain_texture.png")
            )
            img = Image.open(texture_path)

            # every building face maps to uv (0, 0), the bottom-left of the image, so paint a grey swatch there
            swatch_size = 32
            ImageDraw.Draw(img).rectangle([0, img.height - swatch_size, swatch_size, img.height], fill=(140, 140, 140))
            img.save(texture_path)

            terrain_mesh.visual = trimesh.visual.TextureVisuals(uv=terrain_mesh.visual.uv, image=img)
        except Exception as e:
            logger.warning("texture_failed", extra={"error": str(e)}, exc_info=True)

        return texture_path
