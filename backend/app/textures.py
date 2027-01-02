"""
satellite imagery for the terrain texture
"""

from io import BytesIO

import requests
from PIL import Image

from app.utils.request_errors import describe_request_error


class MapboxSatelliteFetcher:
    """
    fetches satellite imagery from mapbox static api
    """

    def __init__(self, access_token: str):
        """
        initialize satellite fetcher

        args:
            access_token: mapbox api access token
        """
        self.access_token = access_token
        self.base_url = "https://api.mapbox.com/styles/v1"
        self.style = "mapbox/satellite-v9"

    def fetch_satellite_image(
        self,
        north: float,
        south: float,
        east: float,
        west: float,
        width: int = 2048,
        height: int = 2048,
    ) -> Image.Image:
        """
        fetch satellite imagery for bounding box

        args:
            north: north latitude
            south: south latitude
            east: east longitude
            west: west longitude
            width: image width in pixels (max 1280 for free tier)
            height: image height in pixels (max 1280 for free tier)

        returns:
            pil image
        """
        # mapbox static api endpoint
        # format: /styles/v1/{username}/{style_id}/static/{bbox}/{width}x{height}
        bbox = f"[{west},{south},{east},{north}]"

        # clamp to free tier limits
        width = min(width, 1280)
        height = min(height, 1280)

        url = f"{self.base_url}/{self.style}/static/{bbox}/{width}x{height}"
        params = {"access_token": self.access_token}

        try:
            response = requests.get(url, params=params, timeout=30)
            response.raise_for_status()

            return Image.open(BytesIO(response.content))

        except requests.exceptions.RequestException as e:
            # from None, so a traceback can't print the original error and its url
            raise RuntimeError(f"Failed to fetch satellite imagery: {describe_request_error(e)}") from None
