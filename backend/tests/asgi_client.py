import json


async def request(app, method, path, payload=None, client="127.0.0.1"):
    """send one request to the app in-process, returning once its background jobs have finished"""
    body = b"" if payload is None else json.dumps(payload).encode()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": [(b"content-type", b"application/json")],
        "client": (client, 12345),
        "server": ("127.0.0.1", 8000),
    }
    messages = []

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        messages.append(message)

    await app(scope, receive, send)

    response = b"".join(m.get("body", b"") for m in messages)
    return messages[0]["status"], response.decode()
