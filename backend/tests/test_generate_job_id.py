import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

import app.main as main
from tests.asgi_client import request


@pytest.mark.parametrize(
    "make_job_id",
    [
        pytest.param(lambda outside: str(outside), id="absolute path"),
        pytest.param(lambda outside: f"../{outside.name}", id="parent path"),
    ],
)
def test_client_job_id_cannot_reach_other_folders(make_job_id, tmp_path, monkeypatch):
    temp_dir = tmp_path / "tark_gen"
    temp_dir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep")

    job_dirs = []

    class FailingGenerator:
        def __init__(self, job_dir, mapbox_token):
            job_dirs.append(Path(job_dir))

        def generate(self, **kwargs):
            raise RuntimeError("stub")

    monkeypatch.setattr(main, "TEMP_DIR", str(temp_dir))
    monkeypatch.setattr(main, "MeshGenerator", FailingGenerator)
    monkeypatch.setattr(main, "set_job_progress", lambda job_id, data: None)
    monkeypatch.setenv("MAPBOX_ACCESS_TOKEN", "test-token")

    sent_id = make_job_id(outside)
    status, body = asyncio.run(
        request(
            main.app,
            "POST",
            "/generate",
            {
                "bbox": {"north": 43.48, "south": 43.46, "east": -80.52, "west": -80.54},
                "quality": "low",
                "job_id": sent_id,
            },
        )
    )
    response = json.loads(body)

    assert status == 200
    assert (outside / "keep.txt").exists()
    assert response["job_id"] != sent_id
    assert job_dirs == [temp_dir / response["job_id"]]
