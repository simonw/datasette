import gzip

from datasette.gzip import _GzipResponder

from .fixtures import make_ds


async def test_response_is_compressed_when_client_asks(ds_client):
    response = await ds_client.get("/fixtures.json", headers={"accept-encoding": "gzip"})
    assert response.status_code == 200
    assert response.headers["content-encoding"] == "gzip"
    assert response.json()["database"] == "fixtures"

    uncompressed = await ds_client.get("/fixtures.json", headers={"accept-encoding": "identity"})
    assert "content-encoding" not in uncompressed.headers
    assert response.content == uncompressed.content  # httpx decompresses it again


async def test_response_is_not_compressed_without_permission(ds_client):
    response = await ds_client.get("/fixtures.json", headers={"accept-encoding": "identity"})
    assert "content-encoding" not in response.headers
    assert "accept-encoding" in response.headers["vary"]


async def test_quality_of_zero_refuses_compression(ds_client):
    response = await ds_client.get("/fixtures.json", headers={"accept-encoding": "gzip;q=0"})
    assert "content-encoding" not in response.headers


async def test_compression_can_be_turned_off():
    ds = await make_ds(settings={"gzip": False})
    response = await ds.client.get("/fixtures.json", headers={"accept-encoding": "gzip"})
    assert response.status_code == 200
    assert "content-encoding" not in response.headers
    assert "accept-encoding" not in response.headers["vary"]


async def _respond(app_response):
    messages = []

    async def send(message):
        messages.append(message)

    responder = _GzipResponder(send, compress=True)
    for message in app_response:
        await responder(message)
    return messages


def _start(headers=None, status=200):
    return {
        "type": "http.response.start",
        "status": status,
        "headers": headers if headers is not None else [(b"content-type", b"application/json")],
    }


async def test_small_body_is_sent_uncompressed_but_varies():
    body = b'{"a": 1}'
    messages = await _respond([_start(), {"type": "http.response.body", "body": body}])
    assert messages[0]["headers"] == [
        (b"content-type", b"application/json"),
        (b"vary", b"accept-encoding"),
    ]
    assert messages[1]["body"] == body


async def test_encoded_response_is_left_alone():
    headers = [(b"content-type", b"text/html"), (b"content-encoding", b"br")]
    body = b"x" * 5000
    messages = await _respond([_start(headers), {"type": "http.response.body", "body": body}])
    assert messages[0]["headers"] == headers
    assert messages[1]["body"] == body


async def test_body_is_compressed():
    body = b"x" * 5000
    messages = await _respond([_start(), {"type": "http.response.body", "body": body}])
    headers = dict(messages[0]["headers"])
    assert headers[b"content-encoding"] == b"gzip"
    assert headers[b"content-length"] == str(len(messages[1]["body"])).encode()
    assert gzip.decompress(messages[1]["body"]) == body


async def test_body_larger_than_the_limit_is_streamed_uncompressed(monkeypatch):
    monkeypatch.setattr("datasette.gzip.MAXIMUM_SIZE", 1000)
    chunks = [b"x" * 600, b"x" * 600, b"x" * 10]
    messages = await _respond([
        _start(),
        {"type": "http.response.body", "body": chunks[0], "more_body": True},
        {"type": "http.response.body", "body": chunks[1], "more_body": True},
        {"type": "http.response.body", "body": chunks[2], "more_body": False},
    ])
    assert b"content-encoding" not in dict(messages[0]["headers"])
    assert messages[1]["body"] == chunks[0] + chunks[1]
    assert messages[2]["body"] == chunks[2]


async def test_error_response_is_not_compressed():
    body = b"x" * 5000
    messages = await _respond([_start(status=404), {"type": "http.response.body", "body": body}])
    assert b"content-encoding" not in dict(messages[0]["headers"])
    assert messages[1]["body"] == body
