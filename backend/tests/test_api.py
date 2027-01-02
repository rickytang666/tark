import asyncio
import io
import json
import sys
import threading
from pathlib import Path

import pytest
import redis

sys.path.insert(0, str(Path(__file__).parent.parent))

from app import main
from tests.asgi_client import request

AREA = {
    "bbox": {"north": 43.48, "south": 43.46, "east": -80.52, "west": -80.54},
    "quality": "low",
}


class StubGenerator:
    def __init__(self, job_dir, mapbox_token):
        self.obj_path = Path(job_dir) / "scene.obj"

    def generate(self, **kwargs):
        self.obj_path.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n")
        return str(self.obj_path), None, []


class StubRedis:
    def ping(self):
        return True

    def setex(self, name, time, value):
        return True


@pytest.fixture(autouse=True)
def offline(tmp_path, monkeypatch):
    """stub generation and redis, and clear the rate limiter's in-memory counts"""
    monkeypatch.setattr(main, "TEMP_DIR", str(tmp_path))
    monkeypatch.setattr(main, "MeshGenerator", StubGenerator)
    monkeypatch.setattr(main, "redis_client", StubRedis())
    monkeypatch.setenv("MAPBOX_ACCESS_TOKEN", "test-token")
    main.limiter.reset()
    yield
    main.limiter.reset()


def test_health_responds_while_a_job_is_running(monkeypatch):
    started = threading.Event()
    release = threading.Event()
    finished = threading.Event()

    class SlowGenerator(StubGenerator):
        def generate(self, **kwargs):
            started.set()
            # the limit makes a blocked server fail this test instead of hanging it
            release.wait(timeout=2)
            finished.set()
            return super().generate(**kwargs)

    monkeypatch.setattr(main, "MeshGenerator", SlowGenerator)

    async def scenario():
        job = asyncio.create_task(request(main.app, "POST", "/generate", AREA))
        while not started.is_set() and not job.done():
            await asyncio.sleep(0.01)

        status, _ = await request(main.app, "GET", "/health")
        still_running = started.is_set() and not finished.is_set()

        release.set()
        await job
        return status, still_running

    status, still_running = asyncio.run(scenario())

    assert status == 200
    assert still_running


def test_sixth_request_in_a_minute_from_one_address_is_rate_limited():
    async def scenario():
        # localhost is exempt from the limit
        clients = ["203.0.113.5"] * 6 + ["203.0.113.6"]
        return [(await request(main.app, "POST", "/generate", AREA, client=client))[0] for client in clients]

    assert asyncio.run(scenario()) == [200] * 5 + [429, 200]


def test_metrics_include_requests():
    async def scenario():
        await request(main.app, "GET", "/health")
        return await request(main.app, "GET", "/metrics")

    status, metrics = asyncio.run(scenario())

    assert status == 200
    assert 'http_requests_total{handler="/health"' in metrics
    assert "http_request_duration_seconds_bucket" in metrics


class FailingGenerator(StubGenerator):
    def generate(self, **kwargs):
        raise RuntimeError("stub")


@pytest.mark.parametrize(
    "generator, last_message",
    [
        pytest.param(StubGenerator, "job_completed", id="completed"),
        pytest.param(FailingGenerator, "job_failed", id="failed"),
    ],
)
def test_job_logs_are_json_with_the_job_id(generator, last_message, monkeypatch):
    monkeypatch.setattr(main, "MeshGenerator", generator)
    output = io.StringIO()
    monkeypatch.setattr(main.logHandler, "stream", output)

    status, body = asyncio.run(request(main.app, "POST", "/generate", AREA))
    job_id = json.loads(body)["job_id"]

    lines = [json.loads(line) for line in output.getvalue().splitlines()]
    job_lines = {line["message"]: line for line in lines if line["message"].startswith("job_")}

    assert status == 200
    assert set(job_lines) == {"job_started", last_message}
    assert all(line["job_id"] == job_id for line in job_lines.values())


@pytest.fixture
def redis_down(monkeypatch):
    # nothing listens on port 1, so this fails the way a stopped redis does
    monkeypatch.setattr(main, "redis_client", redis.Redis(port=1))


def test_generate_says_to_start_redis_when_it_is_down(redis_down):
    status, body = asyncio.run(request(main.app, "POST", "/generate", AREA))
    detail = json.loads(body)["detail"]

    assert status == 503
    assert "Redis" in detail
    assert "redis-server" in detail
    assert "internal error" not in detail


def test_health_reports_redis_down(redis_down):
    status, body = asyncio.run(request(main.app, "GET", "/health"))
    health = json.loads(body)

    assert status == 503
    assert health["status"] == "unhealthy"
    assert "Redis" in health["reason"]


def test_health_reports_healthy_when_redis_is_up():
    status, body = asyncio.run(request(main.app, "GET", "/health"))

    assert status == 200
    assert json.loads(body)["status"] == "healthy"


def test_generate_says_where_to_set_a_missing_token(monkeypatch):
    monkeypatch.setenv("MAPBOX_ACCESS_TOKEN", "")

    status, body = asyncio.run(request(main.app, "POST", "/generate", AREA))
    detail = json.loads(body)["detail"]

    assert status == 500
    assert "MAPBOX_ACCESS_TOKEN" in detail
    assert "backend/.env" in detail
    assert "internal error" not in detail


def test_generate_rejects_an_area_that_is_too_small():
    area = {"bbox": {"north": 43.4601, "south": 43.46, "east": -80.52, "west": -80.54}}

    status, body = asyncio.run(request(main.app, "POST", "/generate", area))

    assert status == 400
    assert "area too small" in json.loads(body)["detail"]
