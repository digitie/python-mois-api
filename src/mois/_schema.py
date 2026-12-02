"""원천 형식 변경(schema drift) 감지.

localdata CSV 한글 헤더는 `field_for_header`가 응답변수명으로 바꾸고, 모르는 헤더는
한글 그대로 남깁니다. 그래서 원천이 헤더 이름을 바꾸면 `data.get("BPLC_NM")`이 오류
없이 `None`이 되어 모든 행의 사업장명·좌표가 조용히 비어 버립니다. 이 모듈은 파일
(헤더) 또는 OpenAPI 한 페이지(모든 행의 키 합집합)에서 "모델이 원천에서 온다고 선언한
필드"가 **하나도 없으면** 형식 변경으로 봅니다. 값이 빈 것은 정상이고, 일부 행에만 키가
없는 것도 정상입니다.

필드 표는 2026-12-02 실측 헤더 기준입니다. 인허가 195종 중 194종(출판사 1종은 응답
지연으로 미확인)과 생활편의 13종의 실제 CSV 헤더, 병원 OpenAPI 응답을 대조했습니다.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from typing import Any, Literal

from .exceptions import MoisSchemaDriftError

SchemaDriftMode = Literal["raise", "warn"]
"""형식 변경을 감지했을 때의 동작. 기본은 ``"raise"``입니다."""

_MAX_UNKNOWN_KEYS = 10
_MAX_KEY_LENGTH = 64

_logger = logging.getLogger("mois.schema")

LICENSE_SOURCE_FIELDS: dict[str, tuple[str, ...]] = {
    "management_number": ("MNG_NO",),
    "opn_authority_code": ("OPN_ATMY_GRP_CD",),
    "business_name": ("BPLC_NM",),
    "business_status_code": ("SALS_STTS_CD",),
    "business_status_name": ("SALS_STTS_NM",),
    "detail_status_code": ("DTL_SALS_STTS_CD",),
    "detail_status_name": ("DTL_SALS_STTS_NM",),
    "license_date": ("LCPMT_YMD",),
    "road_address": ("ROAD_NM_ADDR", "ROAD_NM_WHOL_ADDR"),
    "lot_address": ("LOTNO_ADDR", "LCTN_WHOL_ADDR", "LCTN"),
    "coordinate_x": ("CRD_INFO_X",),
    "coordinate_y": ("CRD_INFO_Y",),
    "data_update_type": ("DAT_UPDT_SE",),
    "updated_at": ("DAT_UPDT_PNT",),
    "modified_at": ("LAST_MDFCN_PNT",),
}
"""인허가 업종 공통 필드 → 응답변수명 alias.

공통제공항목이지만 업종에 따라 원래 없는 열은 검사하지 않습니다(실측 194종 기준):
전화번호 `TELNO`(6종 없음), 소재지우편번호 `LCTN_ZIP`(17종), 도로명우편번호
`ROAD_NM_ZIP`(1종), 폐업일자 `CLSBIZ_YMD`(9종), 인허가취소·휴업 일자, 재개업일자
`ROBIZ_YMD`(193종 없음), 소재지면적 `LCTN_AREA`, 업태구분명 `BZSTAT_SE_NM`.
"""

LIFE_CONVENIENCE_SOURCE_FIELDS: dict[str, tuple[str, ...]] = {
    "management_number": ("MNG_NO",),
    "opn_authority_code": ("OPN_ATMY_GRP_CD",),
    "data_update_type": ("DAT_UPDT_SE",),
    "updated_at": ("DAT_UPDT_PNT",),
    "modified_at": ("LAST_MDFCN_PNT",),
}
"""생활편의 13종 공통 필드. 이름·주소·좌표 열은 데이터셋마다 달라 공통 검사에서 뺍니다."""

SOURCE_FIELDS_BY_KIND: dict[str, dict[str, tuple[str, ...]]] = {
    "license": LICENSE_SOURCE_FIELDS,
    "life_convenience": LIFE_CONVENIENCE_SOURCE_FIELDS,
}


def validate_schema_drift_mode(value: str) -> SchemaDriftMode:
    """``schema_drift`` 인자를 검증합니다."""

    if value not in ("raise", "warn"):
        raise ValueError("schema_drift must be 'raise' or 'warn'")
    return value  # type: ignore[return-value]


def check_fields(
    source: str,
    present_fields: Iterable[str],
    expected: Mapping[str, tuple[str, ...]],
    *,
    mode: SchemaDriftMode = "raise",
    original_keys: Iterable[str] | None = None,
    row_count: int | None = None,
) -> None:
    """응답변수명 집합에서 선언한 필드가 통째로 사라졌는지 검사합니다.

    ``original_keys``는 처음 보는 키 목록을 만들 원천 키(CSV 한글 헤더 등)입니다.
    """

    present = set(present_fields)
    if not present:
        return
    missing = {
        field: aliases
        for field, aliases in expected.items()
        if not any(alias in present for alias in aliases)
    }
    if not missing:
        return
    known = {alias for aliases in expected.values() for alias in aliases}
    keys = present if original_keys is None else set(original_keys)
    unknown = tuple(sorted(_clip(str(key)) for key in keys if key not in known))
    error = MoisSchemaDriftError(
        source=source,
        missing_fields=missing,
        unknown_keys=unknown[:_MAX_UNKNOWN_KEYS],
        row_count=row_count,
    )
    if mode == "warn":
        _logger.warning("%s", error)
        return
    raise error


def check_openapi_items(
    source: str,
    items: Iterable[Mapping[str, Any]],
    *,
    mode: SchemaDriftMode = "raise",
) -> None:
    """OpenAPI 한 페이지의 모든 행 키 합집합으로 인허가 공통 필드를 검사합니다.

    행이 없으면 검사하지 않습니다.
    """

    present: set[str] = set()
    count = 0
    for item in items:
        count += 1
        present.update(str(key) for key in item)
    if count == 0:
        return
    check_fields(source, present, LICENSE_SOURCE_FIELDS, mode=mode, row_count=count)


def _clip(key: str) -> str:
    return key if len(key) <= _MAX_KEY_LENGTH else key[: _MAX_KEY_LENGTH - 1] + "…"
