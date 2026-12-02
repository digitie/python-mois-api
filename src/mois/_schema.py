"""원천 형식 변경(schema drift) 감지.

localdata CSV 한글 헤더는 `field_for_header`가 응답변수명으로 바꾸고, 모르는 헤더는
한글 그대로 남깁니다. 그래서 원천이 헤더 이름을 바꾸면 `data.get("BPLC_NM")`이 오류
없이 `None`이 되어 모든 행의 사업장명·좌표가 조용히 비어 버립니다. 이 모듈은 두 가지를
봅니다.

1. **키 사라짐**: 파일(헤더) 또는 OpenAPI 한 페이지(모든 행의 키 합집합)에서 "모델이
   원천에서 온다고 선언한 필드"가 **하나도 없으면** 형식 변경입니다. 값이 빈 것은 정상이고,
   일부 행에만 키가 없는 것도 정상입니다. 알려진 alias 밖의 새 키는 메시지에만 싣습니다.
2. **값 형식 바뀜**: 날짜·시점·좌표 열이 있는데, 값이 있는 행이 1개 이상인 파일에서 **모든**
   값이 변환에 실패하면(예: 날짜가 `2025.02.28`로 바뀜) 형식 변경입니다. 한두 행만 틀린 것은
   지금처럼 원문 텍스트로 남깁니다(``VALUE_FIELDS``). 값 있는 행이 ``VALUE_DRIFT_MIN_ROWS``(20)
   보다 적으면 근거가 약해 경고만 냅니다(``org_code``로 받은 작은 지자체 파일).

필드 표는 2026-12-02 실측 기준입니다. 인허가 195종 중 194종(출판사 `publishers`는 두 번 모두
응답 지연)과 생활편의 13종의 실제 CSV 헤더, 병원 OpenAPI `info` 응답을 대조했고, 값 형식은
같은 파일들의 앞부분 행으로 확인했습니다.

## 검증된 필드와 미검증 필드

- 검증: 실응답으로 키(와 값 형식)를 확인한 필드. 사라지면 ``schema_drift`` 모드(기본
  ``"raise"``)를 따릅니다.
- 미검증: 실응답을 받지 못한 경로 — 파일 ``publishers``(``UNVERIFIED_FILE_SLUGS``)와, OpenAPI 중
  병원 ``info``를 뺀 전부(``OPENAPI_VERIFIED`` 밖, 로컬 키 활용 미승인 403). 표가 틀렸을 수
  있으므로 사라져도 모드와 무관하게
  :class:`MoisSchemaDriftWarning` 경고만 냅니다. 검증 필드와 함께 사라지면 예외 메시지에
  ``[미검증]``으로 실리고 ``unverified_fields``에 듭니다.

미검증을 검증으로 올리는 법:

1. 그 경로에 읽기 전용 호출을 한두 번 해 실제 응답을 뜹니다(키는 출력하지 않습니다). 파일은
   헤더와 앞부분 행만 받아도 됩니다.
2. 헤더(값 없이)를 ``tests/fixtures/localdata_headers_<날짜>.json``에, OpenAPI는 키 목록을
   ``tests/fixtures/openapi_keys_<날짜>.json``에 남깁니다.
3. ``UNVERIFIED_FILE_SLUGS``에서 slug를 빼거나 ``OPENAPI_VERIFIED``에 (업종, 구분)을 넣고, 실측과
   다른 alias는 실측에 맞춥니다. 업종에 따라 원래 없는 필드는 표에서 빼고 이유를 적습니다.
4. ``tests/test_schema_drift.py``의 실측 대조 시험이 새 표본을 읽는지 확인합니다.

모든 형식 변경은 ``warnings``(기본 필터는 같은 위치의 반복 경고를 한 번만 보입니다)와 별도로
logger ``mois``에 매번 WARNING으로 남깁니다(필드·헤더 이름만, 값 없음). 장기 수집기는 이
logger를 봅니다.
"""

from __future__ import annotations

import logging
import warnings
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from .exceptions import MoisSchemaDriftError, MoisSchemaDriftWarning

SchemaDriftMode = Literal["raise", "warn"]
"""형식 변경을 감지했을 때의 동작. 기본은 ``"raise"``입니다."""

_MAX_UNKNOWN_KEYS = 10
_MAX_KEY_LENGTH = 64

logger = logging.getLogger("mois")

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

LIFE_CONVENIENCE_NAME_HEADERS: dict[str, str] = {
    "bicycle_parking_info": "자전거보관소명",
    "civil_defense_shelter_info": "시설명",
    "dust_emission_business_info": "공사장명",
    "excellent_restaurant_info": "업소명",
    "fishing_spot_info": "낚시터명",
    "free_wifi_info": "설치장소명",
    "public_restroom_info": "화장실명",
}
"""생활편의 데이터셋별 장소 이름 열(2026-12-02 실측 헤더) → ``business_name``/``place_name``.

`car_wash_info`는 `사업장명`이 이미 `BPLC_NM`으로 매핑됩니다. 장소 이름 열이 없는 데이터셋
(`cctv_info`·`emergency_call_box_info`·`speed_bump_info`·`protected_tree_info`·
`household_waste_info` — 관리기관명·설치위치·나무종류·관리구역명만 있음)은 넣지 않습니다.
이 표의 데이터셋은 이름 열도 형식 변경 검사 대상입니다(``place_name`` 필드).
"""

SOURCE_FIELDS_BY_KIND: dict[str, dict[str, tuple[str, ...]]] = {
    "license": LICENSE_SOURCE_FIELDS,
    "life_convenience": LIFE_CONVENIENCE_SOURCE_FIELDS,
}

UNVERIFIED_FILE_SLUGS: frozenset[str] = frozenset({"publishers"})
"""실측 헤더를 받지 못한 파일 데이터셋(2026-12-02 응답 지연)."""

OPENAPI_VERIFIED: frozenset[tuple[str, str]] = frozenset({("hospitals", "info")})
"""실응답으로 키를 확인한 (업종, 구분). 로컬 키는 병원 ``info``만 승인돼 있어(다른 업종 ``info``와
모든 ``history``는 403) 나머지는 미검증입니다.
실측 키는 ``tests/fixtures/openapi_keys_20261202.json``."""

VALUE_DRIFT_MIN_ROWS = 20
"""값 형식 변경을 예외로 판정하는 최소 "값 있는 행" 수. 이보다 적으면 경고만 냅니다.

``org_code``로 받은 작은 지자체 파일은 날짜·좌표 값이 있는 행이 몇 개뿐일 수 있어, 그 몇 행이
모두 틀렸다는 것만으로 업종 적재를 멈출 근거가 약합니다. 전국 파일은 수천~수십만 행이라
영향이 없습니다."""

VALUE_FIELDS: dict[str, str] = {
    "LCPMT_YMD": "date",
    "LCPMT_RTRCN_YMD": "date",
    "CLSBIZ_YMD": "date",
    "TCBIZ_BGNG_YMD": "date",
    "TCBIZ_END_YMD": "date",
    "ROBIZ_YMD": "date",
    "DSGN_YMD": "date",
    "DAT_UPDT_PNT": "datetime",
    "LAST_MDFCN_PNT": "datetime",
    "CRD_INFO_X": "number",
    "CRD_INFO_Y": "number",
    "WGS84_LAT": "number",
    "WGS84_LON": "number",
}
"""모델이 타입으로 쓰는 값 필드 → 기대 형식. 파일의 모든 값이 변환에 실패하면 형식 변경입니다."""


def validate_schema_drift_mode(value: str) -> SchemaDriftMode:
    """``schema_drift`` 인자를 검증합니다."""

    if value not in ("raise", "warn"):
        raise ValueError("schema_drift must be 'raise' or 'warn'")
    return value  # type: ignore[return-value]


def report_drift(
    source: str,
    missing: Mapping[str, tuple[str, ...]],
    *,
    unknown: tuple[str, ...] = (),
    row_count: int | None = None,
    unverified: tuple[str, ...] = (),
    mode: SchemaDriftMode = "raise",
    detail: str | None = None,
    unknown_count: int | None = None,
    force_warn: bool = False,
) -> None:
    """형식 변경을 logger ``mois``에 남기고, 모드·검증 여부에 따라 경고하거나 예외를 냅니다."""

    error = MoisSchemaDriftError(
        source=source,
        missing_fields=missing,
        unknown_keys=unknown,
        row_count=row_count,
        unverified_fields=unverified,
        detail=detail,
        unknown_key_count=unknown_count,
    )
    message = str(error)
    # 이름만 담긴 같은 메시지를 매번 남긴다(warnings 기본 필터는 반복을 한 번만 보인다).
    logger.warning("%s", message)
    # 미검증 필드만 사라졌으면 표가 틀렸을 수 있으므로 모드와 무관하게 경고만 낸다.
    if mode == "warn" or force_warn or len(unverified) == len(missing):
        warnings.warn(message, MoisSchemaDriftWarning, stacklevel=3)
        return
    raise error


def check_fields(
    source: str,
    present_fields: Iterable[str],
    expected: Mapping[str, tuple[str, ...]],
    *,
    mode: SchemaDriftMode = "raise",
    original_keys: Iterable[str] | None = None,
    row_count: int | None = None,
    verified: bool = True,
) -> None:
    """응답변수명 집합에서 선언한 필드가 통째로 사라졌는지 검사합니다.

    ``original_keys``는 처음 보는 키 목록을 만들 원천 키(CSV 한글 헤더 등)입니다.
    ``verified=False``면 표 전체가 미검증이라 경고만 냅니다.
    """

    present = set(present_fields)
    if not present:
        return
    missing = {
        name: aliases
        for name, aliases in expected.items()
        if not any(alias in present for alias in aliases)
    }
    if not missing:
        return
    known = {alias for aliases in expected.values() for alias in aliases}
    keys = present if original_keys is None else set(original_keys)
    unknown = tuple(sorted(_clip(str(key)) for key in keys if key not in known))
    # 선언한 필드가 하나도 없으면 헤더 없는 파일일 수 있다(첫 데이터 행이 헤더 자리에 온다).
    # 그때는 처음 보는 키 이름(=값일 수 있음) 대신 개수만 싣는다.
    all_missing = len(missing) == len(expected)
    report_drift(
        source,
        missing,
        unknown=() if all_missing else unknown[:_MAX_UNKNOWN_KEYS],
        unknown_count=len(unknown) if all_missing else None,
        row_count=row_count,
        unverified=tuple(missing) if not verified else (),
        mode=mode,
    )


def check_openapi_items(
    source: str,
    items: Iterable[Mapping[str, Any]],
    *,
    mode: SchemaDriftMode = "raise",
    verified: bool = True,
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
    check_fields(
        source, present, LICENSE_SOURCE_FIELDS, mode=mode, row_count=count, verified=verified
    )


@dataclass
class ValueFormatTracker:
    """파일 하나를 읽는 동안 값 필드별 "값 있음/변환 성공" 수를 셉니다.

    파일 끝에서 :meth:`finish`가, 값이 있는 행이 있는데 하나도 변환되지 않은 필드를 형식
    변경으로 알립니다. 한두 행만 틀린 것은 알리지 않습니다.
    """

    source: str
    mode: SchemaDriftMode = "raise"
    verified: bool = True
    seen: dict[str, int] = field(default_factory=dict)
    parsed: dict[str, int] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)

    def observe(self, name: str, header: str, ok: bool) -> None:
        self.seen[name] = self.seen.get(name, 0) + 1
        self.headers.setdefault(name, header)
        if ok:
            self.parsed[name] = self.parsed.get(name, 0) + 1

    def finish(self) -> None:
        failed = {
            name: (self.headers[name],)
            for name, count in self.seen.items()
            if count and not self.parsed.get(name)
        }
        if not failed:
            return
        # 값 있는 행이 적은 필드는 근거가 약해 경고만, 충분한 필드는 모드를 따른다.
        thin = {
            name: aliases
            for name, aliases in failed.items()
            if self.seen[name] < VALUE_DRIFT_MIN_ROWS
        }
        solid = {name: aliases for name, aliases in failed.items() if name not in thin}
        for group, force_warn in ((thin, True), (solid, False)):
            if not group:
                continue
            kinds = ", ".join(f"{name}={VALUE_FIELDS.get(name, '?')}" for name in group)
            rows = max(self.seen[name] for name in group)
            note = f"; 값 있는 행 {rows}개 < {VALUE_DRIFT_MIN_ROWS}라 경고만" if force_warn else ""
            report_drift(
                self.source,
                group,
                row_count=rows,
                unverified=tuple(group) if not self.verified else (),
                mode=self.mode,
                detail=f"값이 있는 모든 행에서 형식 변환 실패({kinds}){note}",
                force_warn=force_warn,
            )


def _clip(key: str) -> str:
    return key if len(key) <= _MAX_KEY_LENGTH else key[: _MAX_KEY_LENGTH - 1] + "…"
