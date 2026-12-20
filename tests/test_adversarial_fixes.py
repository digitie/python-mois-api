"""보안·계약·엣지케이스 회귀 테스트."""

from __future__ import annotations

import io
import logging
import zipfile
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx

from mois import (
    EffectiveRustfsConfig,
    LocalDataFileClient,
    LocalDataRecord,
    MoisClient,
    MoisParseError,
    MoisRequestError,
    MoisServerError,
    PlaceRecord,
    RustfsClient,
)
from mois import files as files_module
from mois.client import _condition_params
from mois.convert import to_number
from mois.rustfs import _signed_request_helper, join_object_key


def test_iter_records_from_binary_enforces_zip_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """ZIP 스트리밍 해제 시 _MAX_ZIP_MEMBER_BYTES 초과를 차단합니다."""

    monkeypatch.setattr(files_module, "_MAX_ZIP_MEMBER_BYTES", 32)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("sample.csv", "사업장명\n" + ("가" * 50) + "\n")
    buf.seek(0)
    with pytest.raises(MoisParseError, match="최대 크기"):
        list(files_module.iter_records_from_binary(buf, slug="hospitals"))


async def test_download_is_atomic_on_error(tmp_path: Path) -> None:
    """다운로드 중 오류가 나면 대상 경로에 부분 파일이 남지 않습니다."""

    class FailingSession:
        async def get(self, url: str, **kwargs: Any) -> httpx.Response:
            raise httpx.ReadError("network drop")

    target = tmp_path / "hospitals.csv"
    client = LocalDataFileClient(session=FailingSession())
    with pytest.raises(MoisRequestError):
        await client.download("hospitals", target)
    assert not target.exists()
    assert list(tmp_path.iterdir()) == []


def test_file_client_getattr_rejects_unknown_slug() -> None:
    """존재하지 않는 slug에 대해 hasattr은 False이고 AttributeError를 발생시킵니다."""

    client = LocalDataFileClient()
    assert hasattr(client, "load_hospitals") is True
    assert hasattr(client, "load_nonexistent_slug_xyz") is False
    assert hasattr(client, "iter_nonexistent_slug_xyz") is False
    assert hasattr(client, "download_nonexistent_slug_xyz") is False
    assert hasattr(client, "download_nonexistent_slug_xyz_to_rustfs") is False
    with pytest.raises(AttributeError):
        _ = client.load_nonexistent_slug_xyz


def test_place_record_from_local_data_record_allows_none_slug() -> None:
    """service_slug가 None인 LocalDataRecord도 PlaceRecord로 안전하게 변환됩니다."""

    record = LocalDataRecord(
        service_slug=None,
        category=None,
        title=None,
        data={"BPLC_NM": "테스트병원"},
        raw={},
    )
    place = PlaceRecord.from_local_data_record(record)
    assert place.service_slug == "unknown"
    assert place.place_name == "테스트병원"

    place_with_override = PlaceRecord.from_local_data_record(record, service_slug="hospitals")
    assert place_with_override.service_slug == "hospitals"


def test_httpcore_logger_redacts_service_key() -> None:
    """httpcore 로거에도 서비스키 마스킹 필터가 적용됩니다."""

    logger = logging.getLogger("httpcore")
    record = logging.LogRecord(
        name="httpcore",
        level=logging.DEBUG,
        pathname=__file__,
        lineno=1,
        msg="GET /api?serviceKey=SECRET123&pageNo=1",
        args=(),
        exc_info=None,
    )
    for log_filter in logger.filters:
        log_filter.filter(record)
    assert "SECRET123" not in record.getMessage()
    assert "<REDACTED>" in record.getMessage()


@respx.mock
async def test_rustfs_client_finite_timeout_and_mois_errors() -> None:
    """RustfsClient는 유한 타임아웃을 사용하고 MoisError 계열 예외를 발생시킵니다."""

    config = EffectiveRustfsConfig(
        enabled=True,
        endpoint_url="http://127.0.0.1:9003",
        bucket="test-bucket",
        prefix="prefix",
        region="us-east-1",
        force_path_style=True,
        access_key="access",
        secret_key="secret",
    )
    respx.head("http://127.0.0.1:9003/test-bucket").mock(return_value=httpx.Response(503))
    async with RustfsClient(config) as client:
        with pytest.raises(MoisServerError):
            await client.ensure_bucket()
        assert client._client is not None
        assert client._client.timeout.read is not None
        assert client._client.timeout.write is not None


def test_signed_request_helper_default_credentials_are_none() -> None:
    """_signed_request_helper의 기본 자격증명 인자가 Field가 아닌 None입니다."""

    from urllib.parse import urlsplit

    endpoint = "http://127.0.0.1:9003"
    url, headers = _signed_request_helper(
        "HEAD",
        endpoint_url=endpoint,
        parsed_endpoint=urlsplit(endpoint),
        bucket="b",
        key=None,
        query=None,
        headers=None,
        payload_hash="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        region="us-east-1",
    )
    assert url == "http://127.0.0.1:9003/b"
    assert "Field(" not in headers.get("authorization", "")


def test_join_object_key_strips_traversal_segments() -> None:
    """join_object_key는 '..' 세그먼트를 제거하고 기본값으로 대체하지 않습니다."""

    assert join_object_key("prefix", "..", "a.csv") == "prefix/a.csv"
    assert join_object_key("..", ".") == "python-mois-api"


@pytest.mark.parametrize("raw", ["Infinity", "-inf", "NaN", "sNaN"])
def test_to_number_non_finite_returns_none(raw: str) -> None:
    """Infinity/NaN/sNaN 입력은 예외 없이 None을 반환합니다."""

    assert to_number(raw) is None


async def test_iter_records_max_pages_zero_makes_no_requests() -> None:
    """max_pages=0이면 네트워크 요청 없이 즉시 종료합니다."""

    called = False

    class GuardTransport:
        async def get(self, url: str, **kwargs: Any) -> httpx.Response:
            nonlocal called
            called = True
            return httpx.Response(200, json={})

        async def aclose(self) -> None:
            return None

    async with MoisClient("test-key", transport=GuardTransport()) as client:
        items = [item async for item in client.iter_records("hospitals", max_pages=0)]
    assert items == []
    assert called is False


def test_condition_params_validates_field_and_operator() -> None:
    """잘못된 조건 필드명이나 연산자는 MoisRequestError를 발생시킵니다."""

    with pytest.raises(MoisRequestError):
        _condition_params({"BPLC_NM]::EQ": "test"})
    with pytest.raises(MoisRequestError):
        _condition_params({"BPLC_NM": ("INVALID_OP", "test")})
