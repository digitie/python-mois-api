"""원천 형식 변경(schema drift) 감지 시험."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from mois import (
    MoisClient,
    MoisParseError,
    MoisSchemaDriftError,
    list_file_downloads,
    record_to_place_record,
)
from mois._schema import SOURCE_FIELDS_BY_KIND, check_fields
from mois.convert import field_for_header
from mois.files import load_records_from_text

LICENSE_HEADER = (
    "개방자치단체코드,관리번호,인허가일자,영업상태명,영업상태코드,상세영업상태명,"
    "상세영업상태코드,사업장명,도로명주소,지번주소,좌표정보(X),좌표정보(Y),"
    "데이터갱신구분,데이터갱신시점,최종수정시점"
)
LICENSE_ROW = (
    "3000000,PHMA1,2025-02-28,영업/정상,01,영업,13,포레스트병원,서울 종로구 1,"
    "서울 종로구 1-1,199642.716240024,452606.614384676,U,2026-04-30 22:30:12,"
    "2026-04-30 22:30:12"
)
_HEADERS_FIXTURE = Path(__file__).parent / "fixtures" / "localdata_headers_20261202.json"


def test_full_license_header_loads() -> None:
    records = load_records_from_text(f"{LICENSE_HEADER}\n{LICENSE_ROW}\n", slug="hospitals")

    assert records[0].business_name == "포레스트병원"


def test_renamed_license_header_raises_drift() -> None:
    header = LICENSE_HEADER.replace("사업장명", "사업장명칭")

    with pytest.raises(MoisSchemaDriftError) as captured:
        load_records_from_text(f"{header}\n{LICENSE_ROW}\n", slug="hospitals")

    error = captured.value
    assert isinstance(error, MoisParseError)
    assert error.result_code == "SCHEMA_DRIFT"
    assert error.missing_fields == {"business_name": ("BPLC_NM",)}
    assert error.unknown_keys == ("사업장명칭",)
    assert "포레스트병원" not in str(error)


def test_road_address_alias_is_accepted_and_blank_values_are_fine() -> None:
    header = LICENSE_HEADER.replace("도로명주소", "도로명전체주소")
    row = LICENSE_ROW.replace("서울 종로구 1,서울", ",서울")

    records = load_records_from_text(f"{header}\n{row}\n", slug="hospitals")

    assert record_to_place_record(records[0]).road_address is None


def test_warn_mode_logs_and_keeps_loading(caplog: pytest.LogCaptureFixture) -> None:
    header = LICENSE_HEADER.replace("좌표정보(X)", "X좌표")

    with caplog.at_level(logging.WARNING, logger="mois.schema"):
        records = load_records_from_text(
            f"{header}\n{LICENSE_ROW}\n", slug="hospitals", schema_drift="warn"
        )

    assert records[0].coordinates is None
    assert "X좌표" in caplog.text


def test_unknown_slug_is_not_checked() -> None:
    records = load_records_from_text("관리번호\nA1\n")

    assert records[0].management_number == "A1"


def test_life_convenience_address_and_wgs84_headers_are_mapped() -> None:
    text = (
        "개방자치단체코드,관리번호,화장실명,소재지도로명주소,소재지지번주소,"
        "WGS84위도,WGS84경도,데이터갱신구분,데이터갱신시점,최종수정시점\n"
        "3000000,T1,공원화장실,서울 종로구 1,서울 종로구 1-1,37.57,126.98,U,"
        "2026-04-30 22:30:12,2026-04-30 22:30:12\n"
    )

    place = record_to_place_record(load_records_from_text(text, slug="public_restroom_info")[0])

    assert place.road_address == "서울 종로구 1"
    assert place.lot_address == "서울 종로구 1-1"
    assert (place.lat, place.lon) == (37.57, 126.98)


def test_life_convenience_missing_common_field_raises_drift() -> None:
    text = "개방자치단체코드,관리번호,데이터갱신구분,데이터갱신시점\n3000000,T1,U,2026\n"

    with pytest.raises(MoisSchemaDriftError) as captured:
        load_records_from_text(text, slug="public_restroom_info")

    assert captured.value.missing_fields == {"modified_at": ("LAST_MDFCN_PNT",)}


def test_unknown_keys_are_bounded() -> None:
    with pytest.raises(MoisSchemaDriftError) as captured:
        check_fields(
            "x",
            [f"K{index:02d}" for index in range(30)] + ["X" * 200],
            {"a": ("A",)},
        )
    assert len(captured.value.unknown_keys) == 10
    assert all(len(key) <= 64 for key in captured.value.unknown_keys)


def _observed_headers() -> dict[str, list[str]]:
    data = json.loads(_HEADERS_FIXTURE.read_text(encoding="utf-8"))
    headers: dict[str, list[str]] = data["headers"]
    return headers


@pytest.mark.parametrize(
    "download",
    [item for item in list_file_downloads(kind=None) if item.slug in _observed_headers()],
    ids=lambda item: item.slug,
)
def test_declared_fields_match_observed_localdata_headers(download: Any) -> None:
    """실측 헤더로 표가 지금 원천과 맞는지(이미 어긋난 곳이 없는지) 확인한다."""

    header = _observed_headers()[download.slug]
    check_fields(
        download.slug,
        (field_for_header(item) for item in header),
        SOURCE_FIELDS_BY_KIND[str(download.kind)],
    )


@dataclass
class _Response:
    payload: dict[str, Any]
    status_code: int = 200
    headers: dict[str, str] | None = None
    text: str = ""

    def __post_init__(self) -> None:
        self.headers = {"Content-Type": "application/json"}
        self.text = json.dumps(self.payload, ensure_ascii=False)

    def json(self) -> dict[str, Any]:
        return self.payload


class _Session:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self.items = items

    async def get(self, url: str, **_kwargs: object) -> _Response:
        return _Response(
            {
                "response": {
                    "header": {"resultCode": "00", "resultMsg": "NORMAL"},
                    "body": {"items": {"item": self.items}, "totalCount": len(self.items)},
                }
            }
        )


_OPENAPI_ITEM = {
    key: "v"
    for aliases in SOURCE_FIELDS_BY_KIND["license"].values()
    for key in aliases[:1]
}


async def test_openapi_info_page_with_renamed_key_raises_drift() -> None:
    item = dict(_OPENAPI_ITEM)
    item["BPLC_NAME"] = item.pop("BPLC_NM")
    client = MoisClient("secret-key", session=_Session([item]), max_rps=1000)

    with pytest.raises(MoisSchemaDriftError) as captured:
        await client.request("hospitals")

    assert captured.value.unknown_keys == ("BPLC_NAME",)
    assert "secret-key" not in str(captured.value)


async def test_openapi_full_and_empty_pages_pass() -> None:
    assert (await MoisClient("k", session=_Session([_OPENAPI_ITEM])).request("hospitals")).items
    assert (await MoisClient("k", session=_Session([])).request("hospitals")).items == ()


async def test_openapi_history_is_not_checked_yet() -> None:
    client = MoisClient("k", session=_Session([{"MNG_NO": "A1"}]))

    response = await client.request("hospitals", kind="history")

    assert response.items == ({"MNG_NO": "A1"},)


def test_invalid_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="schema_drift"):
        MoisClient("k", schema_drift="ignore")  # type: ignore[arg-type]
