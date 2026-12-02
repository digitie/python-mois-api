from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def remove_fields(obj: Any, exclude_fields: list[str]) -> Any:
    if isinstance(obj, Mapping):
        return {
            key: remove_fields(value, exclude_fields)
            for key, value in obj.items()
            if key not in exclude_fields
        }
    if isinstance(obj, list):
        return [remove_fields(value, exclude_fields) for value in obj]
    return obj


def assert_case(actual: Any, expected: Any, assertion: Mapping[str, Any]) -> None:
    mode = assertion.get("mode", "snapshot")

    if mode == "snapshot":
        exclude_fields = [str(field) for field in assertion.get("exclude_fields", [])]
        assert remove_fields(actual, exclude_fields) == remove_fields(expected, exclude_fields)
    elif mode == "required_fields":
        for field in assertion.get("required_fields", []):
            assert _has_field(actual, str(field))
    elif mode == "schema_only":
        assert actual is not None
    elif mode == "count":
        assert _count(actual) == _count(expected)
    else:
        raise ValueError(f"Unknown assertion mode: {mode}")


def _has_field(obj: Any, field: str) -> bool:
    if isinstance(obj, Mapping):
        return field in obj or any(_has_field(value, field) for value in obj.values())
    if isinstance(obj, list):
        return any(_has_field(value, field) for value in obj)
    return False


def _count(obj: Any) -> int | None:
    if isinstance(obj, Mapping):
        value = obj.get("count")
        return int(value) if value is not None else None
    if isinstance(obj, list):
        return len(obj)
    return None


_COMMON_LICENSE_HEADERS = (
    "개방자치단체코드",
    "관리번호",
    "사업장명",
    "영업상태코드",
    "영업상태명",
    "상세영업상태코드",
    "상세영업상태명",
    "인허가일자",
    "도로명주소",
    "지번주소",
    "좌표정보(X)",
    "좌표정보(Y)",
    "데이터갱신구분",
    "데이터갱신시점",
    "최종수정시점",
)


def with_common_license_columns(csv_text: str) -> str:
    """시험용 인허가 CSV에 빠진 공통 열을 빈 값으로 덧붙입니다.

    실제 localdata 인허가 파일은 공통 열을 모두 갖고 있어(2026-12-02 실측 194종) 형식 변경
    검사가 이 열들을 요구합니다. 시험이 보려는 열만 적은 CSV를 실제 헤더 모양으로 맞춥니다.
    """

    from mois.convert import field_for_header

    lines = csv_text.splitlines(keepends=True)
    header = lines[0].rstrip("\r\n")
    present = {field_for_header(item) for item in header.split(",")}
    missing = [item for item in _COMMON_LICENSE_HEADERS if field_for_header(item) not in present]
    if not missing:
        return csv_text
    suffix = "," * len(missing)
    out = [header + "," + ",".join(missing) + lines[0][len(header) :]]
    for line in lines[1:]:
        body = line.rstrip("\r\n")
        out.append(body + suffix + line[len(body) :] if body else line)
    return "".join(out)


LICENSE_ITEM_KEYS = (
    "MNG_NO",
    "OPN_ATMY_GRP_CD",
    "BPLC_NM",
    "SALS_STTS_CD",
    "SALS_STTS_NM",
    "DTL_SALS_STTS_CD",
    "DTL_SALS_STTS_NM",
    "LCPMT_YMD",
    "ROAD_NM_ADDR",
    "LOTNO_ADDR",
    "CRD_INFO_X",
    "CRD_INFO_Y",
    "DAT_UPDT_SE",
    "DAT_UPDT_PNT",
    "LAST_MDFCN_PNT",
)


def license_item(**values: str) -> dict[str, str]:
    """실제 OpenAPI `info` 행처럼 공통 키를 모두 가진 시험용 item을 만듭니다."""

    item = dict.fromkeys(LICENSE_ITEM_KEYS, "")
    item.update(values)
    return item
