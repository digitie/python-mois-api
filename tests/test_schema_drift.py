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
    MoisSchemaDriftWarning,
    list_file_downloads,
    record_to_place_record,
)
from mois._schema import (
    LIFE_CONVENIENCE_NAME_HEADERS,
    SOURCE_FIELDS_BY_KIND,
    check_fields,
    report_drift,
)
from mois.files import _check_header_drift, load_records_from_text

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


def test_warn_mode_warns_logs_and_keeps_loading(caplog: pytest.LogCaptureFixture) -> None:
    header = LICENSE_HEADER.replace("좌표정보(X)", "X좌표")

    with caplog.at_level(logging.WARNING, logger="mois"), pytest.warns(MoisSchemaDriftWarning):
        records = load_records_from_text(
            f"{header}\n{LICENSE_ROW}\n", slug="hospitals", schema_drift="warn"
        )

    assert records[0].coordinates is None
    assert "X좌표" in caplog.text


def test_raise_mode_also_logs_every_time(caplog: pytest.LogCaptureFixture) -> None:
    header = LICENSE_HEADER.replace("사업장명", "사업장명칭")

    with caplog.at_level(logging.WARNING, logger="mois"):
        for _ in range(2):
            with pytest.raises(MoisSchemaDriftError) as captured:
                load_records_from_text(f"{header}\n{LICENSE_ROW}\n", slug="hospitals")

    assert captured.value.retryable is False
    assert caplog.text.count("사업장명칭") == 2
    assert "포레스트병원" not in caplog.text


def test_unverified_publishers_file_only_warns() -> None:
    header = LICENSE_HEADER.replace("사업장명", "출판사명")

    with pytest.warns(MoisSchemaDriftWarning, match=r"business_name\(BPLC_NM\)\[미검증\]"):
        records = load_records_from_text(f"{header}\n{LICENSE_ROW}\n", slug="publishers")

    assert records[0].business_name is None


# ── 값 형식 변경: 값이 있는 모든 행에서 변환 실패 ─────────────────────────────


def _rows(row: str, count: int) -> str:
    return LICENSE_HEADER + "\n" + "".join(f"{row}\n" for _ in range(count))


def test_all_rows_with_unparseable_date_raise_drift() -> None:
    row = LICENSE_ROW.replace("2025-02-28", "2025.02.28")

    with pytest.raises(MoisSchemaDriftError) as captured:
        load_records_from_text(_rows(row, 20), slug="hospitals")

    error = captured.value
    assert error.missing_fields == {"LCPMT_YMD": ("인허가일자",)}
    assert "LCPMT_YMD=date" in str(error)
    assert "2025.02.28" not in str(error)


def test_single_bad_date_row_is_kept_as_text() -> None:
    bad = LICENSE_ROW.replace("2025-02-28", "2025.02.28")

    records = load_records_from_text(
        f"{LICENSE_HEADER}\n{LICENSE_ROW}\n{bad}\n", slug="hospitals"
    )

    assert records[1].license_date is None
    assert records[1].data["LCPMT_YMD"] == "2025.02.28"


def test_blank_date_values_are_not_format_drift() -> None:
    row = LICENSE_ROW.replace("2025-02-28", "")

    assert load_records_from_text(f"{LICENSE_HEADER}\n{row}\n", slug="hospitals")


def test_all_rows_with_unparseable_coordinates_raise_drift() -> None:
    row = LICENSE_ROW.replace("199642.716240024,452606.614384676", "199642 E,452606 N")

    with pytest.raises(MoisSchemaDriftError) as captured:
        load_records_from_text(_rows(row, 20), slug="hospitals")

    assert set(captured.value.missing_fields) == {"CRD_INFO_X", "CRD_INFO_Y"}


@pytest.mark.parametrize("count", [1, 19])
def test_thin_file_value_drift_only_warns(count: int) -> None:
    # org_code로 받은 작은 지자체 파일: 값 있는 행이 20개 미만이면 근거가 약해 경고만.
    row = LICENSE_ROW.replace("2025-02-28", "2025.02.28")

    with pytest.warns(MoisSchemaDriftWarning, match="< 20"):
        records = load_records_from_text(_rows(row, count), slug="hospitals")

    assert len(records) == count


def test_value_drift_warn_mode_returns_records() -> None:
    row = LICENSE_ROW.replace("2025-02-28", "2025.02.28")

    with pytest.warns(MoisSchemaDriftWarning, match="LCPMT_YMD"):
        records = load_records_from_text(
            f"{LICENSE_HEADER}\n{row}\n", slug="hospitals", schema_drift="warn"
        )

    assert records[0].license_date is None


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

    assert place.place_name == "공원화장실"
    assert place.road_address == "서울 종로구 1"
    assert place.lot_address == "서울 종로구 1-1"
    assert (place.lat, place.lon) == (37.57, 126.98)


def _life_convenience_row(slug: str, values: dict[str, str]) -> str:
    """실측 헤더 그대로 한 행짜리 CSV를 만든다(지정하지 않은 열은 빈 값)."""

    header = _observed_headers()[slug]
    common = {
        "개방자치단체코드": "3000000",
        "관리번호": "M1",
        "데이터갱신구분": "U",
        "데이터갱신시점": "2026-04-30 22:30:12",
        "최종수정시점": "2026-04-30 22:30:12",
    }
    common.update(values)
    return ",".join(header) + "\n" + ",".join(common.get(item, "") for item in header) + "\n"


@pytest.mark.parametrize(
    ("slug", "name_header"), sorted(LIFE_CONVENIENCE_NAME_HEADERS.items())
)
def test_life_convenience_name_column_becomes_place_name(slug: str, name_header: str) -> None:
    assert name_header in _observed_headers()[slug]

    record = load_records_from_text(
        _life_convenience_row(slug, {name_header: "이름있는장소"}), slug=slug
    )[0]

    assert record.business_name == "이름있는장소"
    assert record_to_place_record(record).place_name == "이름있는장소"


def test_life_convenience_renamed_name_column_raises_drift() -> None:
    text = _life_convenience_row("fishing_spot_info", {}).replace("낚시터명", "낚시터이름", 1)

    with pytest.raises(MoisSchemaDriftError) as captured:
        load_records_from_text(text, slug="fishing_spot_info")

    assert captured.value.missing_fields == {"place_name": ("낚시터명",)}
    assert "낚시터이름" in captured.value.unknown_keys


def test_civil_defense_wgs84_columns_become_coordinates() -> None:
    text = _life_convenience_row(
        "civil_defense_shelter_info",
        {"시설명": "대피소", "위도(EPSG4326)": "37.5665", "경도(EPSG4326)": "126.978"},
    )

    record = load_records_from_text(text, slug="civil_defense_shelter_info")[0]
    place = record_to_place_record(record)

    assert place.place_name == "대피소"
    assert (place.lat, place.lon) == (37.5665, 126.978)


def test_life_convenience_missing_common_field_raises_drift() -> None:
    text = "개방자치단체코드,관리번호,화장실명,데이터갱신구분,데이터갱신시점\n3000000,T1,a,U,2026\n"

    with pytest.raises(MoisSchemaDriftError) as captured:
        load_records_from_text(text, slug="public_restroom_info")

    assert captured.value.missing_fields == {"modified_at": ("LAST_MDFCN_PNT",)}


def test_unknown_keys_are_bounded() -> None:
    with pytest.raises(MoisSchemaDriftError) as captured:
        check_fields(
            "x",
            ["A"] + [f"K{index:02d}" for index in range(30)] + ["X" * 200],
            {"a": ("A",), "b": ("B",)},
        )
    assert len(captured.value.unknown_keys) == 10
    assert all(len(key) <= 64 for key in captured.value.unknown_keys)


def test_headerless_csv_does_not_leak_first_row_values(caplog: pytest.LogCaptureFixture) -> None:
    # 헤더 없이 데이터부터 오면 첫 행 값이 헤더 자리에 들어온다 — 이름 대신 개수만 싣는다.
    text = LICENSE_ROW + "\n" + LICENSE_ROW + "\n"

    with (
        caplog.at_level(logging.WARNING, logger="mois"),
        pytest.raises(MoisSchemaDriftError) as captured,
    ):
        load_records_from_text(text, slug="hospitals")

    assert captured.value.unknown_keys == ()
    assert captured.value.unknown_key_count == len(set(LICENSE_ROW.split(",")))
    for value in ("포레스트병원", "PHMA1", "서울 종로구 1"):
        assert value not in str(captured.value)
        assert value not in caplog.text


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
    _check_header_drift(download.slug, str(download.kind), header, "raise")
    assert SOURCE_FIELDS_BY_KIND[str(download.kind)]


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


async def test_openapi_history_is_unverified_and_only_warns(
    caplog: pytest.LogCaptureFixture,
) -> None:
    client = MoisClient("k", session=_Session([{"MNG_NO": "A1"}]))

    with (
        caplog.at_level(logging.WARNING, logger="mois"),
        pytest.warns(MoisSchemaDriftWarning, match=r"\[미검증\]"),
    ):
        response = await client.request("hospitals", kind="history")

    assert response.items == ({"MNG_NO": "A1"},)
    assert "hospitals/history" in caplog.text


def test_verified_and_unverified_together_raise_with_marks() -> None:
    with pytest.raises(MoisSchemaDriftError) as captured:
        report_drift("x", {"a": ("A",), "b": ("B",)}, unverified=("b",))

    assert captured.value.unverified_fields == ("b",)
    assert "b(B)[미검증]" in str(captured.value)
    assert "a(A)[미검증]" not in str(captured.value)


def test_invalid_mode_is_rejected() -> None:
    with pytest.raises(ValueError, match="schema_drift"):
        MoisClient("k", schema_drift="ignore")  # type: ignore[arg-type]


async def test_openapi_info_for_unsampled_slug_is_unverified() -> None:
    item = dict(_OPENAPI_ITEM)
    item["BPLC_NAME"] = item.pop("BPLC_NM")
    client = MoisClient("k", session=_Session([item]))

    with pytest.warns(MoisSchemaDriftWarning, match=r"\[미검증\]"):
        await client.request("general_restaurants")


def test_recorded_hospitals_openapi_keys_cover_declared_fields() -> None:
    path = Path(__file__).parent / "fixtures" / "openapi_keys_20261202.json"
    keys = json.loads(path.read_text(encoding="utf-8"))["info"]["hospitals"]

    check_fields("hospitals/info", keys, SOURCE_FIELDS_BY_KIND["license"])
