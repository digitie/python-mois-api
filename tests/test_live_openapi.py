from __future__ import annotations

import os

import pytest

from mois import LocalDataFileClient, MoisClient


def _require_live_flag() -> None:
    if os.getenv("MOIS_RUN_LIVE") != "1":
        pytest.skip("MOIS_RUN_LIVE=1일 때만 실제 네트워크 호출 테스트를 실행합니다")


def _require_openapi_key() -> str:
    _require_live_flag()
    key = os.getenv("DATA_GO_KR_SERVICE_KEY")
    if not key:
        pytest.skip("DATA_GO_KR_SERVICE_KEY가 없습니다")
    return key


@pytest.mark.live
async def test_live_hospitals_first_page_and_debug() -> None:
    key = _require_openapi_key()
    async with MoisClient(key, timeout=30.0, max_rps=2.0) as client:
        rows = await client.get_hospitals(num_of_rows=1)
        assert rows
        run = await client.debug_request("hospitals", num_of_rows=1)
        assert run.error is None, run.error
        assert run.processed


@pytest.mark.live
async def test_live_hospitals_iter_records_pagination_and_org_code() -> None:
    key = _require_openapi_key()
    async with MoisClient(key, timeout=30.0, max_rps=2.0) as client:
        items = [
            item
            async for item in client.iter_records(
                "hospitals",
                num_of_rows=1,
                max_pages=2,
                org_code="3000000",
            )
        ]
        assert items
        assert len(items) <= 2


@pytest.mark.live
async def test_live_localdata_file_download_keyless() -> None:
    """서비스키 없이 file.localdata.go.kr 다운로드·파싱 E2E를 검증합니다."""

    _require_live_flag()
    async with LocalDataFileClient(timeout=60.0, max_rps=2.0, schema_drift="warn") as files:
        records = await files.load("hospitals", org_code="3000000")
        assert records
        assert records[0].service_slug == "hospitals"
