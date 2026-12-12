"""``http_transport`` 주입: 요청 경로·빌림(닫지 않음)·기본 경로·충돌."""

from __future__ import annotations

import httpx
import pytest

from mois import LocalDataFileClient, MoisClient
from mois._http import AsyncHttpxTransport
from tests.test_async_clients import CSV_TEXT


class RecordingTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.paths: list[str] = []
        self.user_agents: list[str | None] = []
        self.closed = False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        self.user_agents.append(request.headers.get("user-agent"))
        if request.url.path == "/file/download/hospitals/info":
            return httpx.Response(302, headers={"location": "/redirected.csv"})
        if request.url.path == "/redirected.csv":
            return httpx.Response(200, content=CSV_TEXT.encode("cp949"))
        return httpx.Response(200, content=b"ok")

    async def aclose(self) -> None:
        self.closed = True


async def test_file_client_download_goes_through_injected_transport() -> None:
    injected = RecordingTransport()
    async with LocalDataFileClient(http_transport=injected, max_rps=1000) as files:
        records = await files.load_hospitals()

    assert records[0].management_number == "PHMA1"
    assert "/redirected.csv" in injected.paths  # redirect follow-up도 같은 transport
    assert all(ua and ua.startswith("python-mois-api/") for ua in injected.user_agents)
    assert injected.closed is False


async def test_openapi_client_goes_through_injected_transport() -> None:
    injected = RecordingTransport()
    client = MoisClient("KEY", http_transport=injected, max_rps=1000)
    response = await client.transport.get("https://example.invalid/ping")
    await response.aclose()
    await client.aclose()

    assert injected.paths == ["/ping"]
    assert injected.closed is False


def test_default_transport_unchanged() -> None:
    transport = AsyncHttpxTransport()
    client = transport._ready()
    assert isinstance(client, httpx.AsyncClient)
    assert isinstance(client._transport, httpx.AsyncHTTPTransport)
    assert client.follow_redirects is True


@pytest.mark.parametrize("kind", ["session", "transport"])
def test_http_transport_conflicts_with_other_injection(kind: str) -> None:
    other = AsyncHttpxTransport()
    with pytest.raises(ValueError, match="only one of"):
        LocalDataFileClient(**{kind: other}, http_transport=RecordingTransport())
    with pytest.raises(ValueError, match="only one of"):
        MoisClient("KEY", **{kind: other}, http_transport=RecordingTransport())


def test_http_transport_conflicts_with_client() -> None:
    async def _get(*_args: object, **_kwargs: object) -> None:
        return None

    class Session:
        get = staticmethod(_get)

    with pytest.raises(ValueError, match="only one of"):
        AsyncHttpxTransport(client=Session(), http_transport=RecordingTransport())
