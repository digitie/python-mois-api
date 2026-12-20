"""응답값과 CSV 값을 Python 타입으로 변환합니다."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from functools import lru_cache
from zoneinfo import ZoneInfo

from .catalog import RESPONSE_FIELDS

KST = ZoneInfo("Asia/Seoul")

_DATE_RE = re.compile(r"^\d{4}-?\d{2}-?\d{2}$")
_DATETIME_RE = re.compile(r"^\d{4}-?\d{2}-?\d{2}(?:[ T]?\d{2}:?\d{2}:?\d{2})?$")

HEADER_ALIASES: dict[str, str] = {
    "좌표정보(X)": "CRD_INFO_X",
    "좌표정보(Y)": "CRD_INFO_Y",
    "전화번호": "TELNO",
    "총면적": "TOT_AR",
    # 생활편의 12종의 실측 헤더(2026-12-02). 명세 표에 없어 한글 그대로 남던 열이라
    # `PlaceRecord`의 도로명·지번 주소와 WGS84 좌표가 모든 행에서 None이었다.
    "소재지도로명주소": "ROAD_NM_ADDR",
    "소재지지번주소": "LOTNO_ADDR",
    "WGS84위도": "WGS84_LAT",
    "WGS84경도": "WGS84_LON",
    # 민방위 대피시설의 WGS84 좌표 열. 명세 표 매핑(LAT_EPSG4326/LOT_EPST4326)은 PlaceRecord
    # 좌표로 쓰이지 않아 WGS84_LAT/LON으로 옮긴다. 원문은 `raw`에 그대로 남는다.
    "위도(EPSG4326)": "WGS84_LAT",
    "경도(EPSG4326)": "WGS84_LON",
    # 모범음식점: `도로명주소`와 따로 오는 지번 쪽 소재지 주소.
    "소재지주소": "LOTNO_ADDR",
}


def _build_header_field_map() -> dict[object, object]:
    field_map: dict[object, object] = {}
    for row in RESPONSE_FIELDS:
        if row.get("deleted"):
            continue
        field = row.get("field")
        if not field:
            continue
        for header in (row.get("name"), row.get("local_name")):
            if header:
                field_map.setdefault(header, field)
    return field_map


NUMBER_FIELDS = frozenset(
    str(row["field"])
    for row in RESPONSE_FIELDS
    if row.get("field") and str(row.get("type") or "").upper() == "NUMBER"
)
HEADER_FIELD_MAP = _build_header_field_map()


def strip_or_none(value: object) -> str | None:
    """빈 문자열과 공백을 `None`으로 정규화합니다."""

    if value is None:
        return None
    text = str(value).strip()
    return text or None


@lru_cache(maxsize=2048)
def field_for_header(header: str) -> str:
    """localdata CSV 한글 헤더를 공공데이터포털 응답변수명으로 매핑합니다."""

    if header in HEADER_ALIASES:
        return HEADER_ALIASES[header]
    if header in HEADER_FIELD_MAP:
        return str(HEADER_FIELD_MAP[header])
    return _fallback_header_name(header)


def is_known_header(header: str) -> bool:
    """헤더가 명세(응답변수명·로컬 이름) 또는 별칭 표로 매핑되는지 반환합니다."""

    return header in HEADER_ALIASES or header in HEADER_FIELD_MAP


def convert_value(field: str, header: str, value: object) -> object:
    """필드 명세와 값 형태를 기준으로 안전하게 변환합니다."""

    text = strip_or_none(value)
    if text is None:
        return None

    if _is_datetime_field(field, header):
        parsed_datetime = to_datetime(text)
        return parsed_datetime if parsed_datetime is not None else text
    if _is_date_field(field, header):
        parsed_date = to_date(text)
        return parsed_date if parsed_date is not None else text
    if _is_numeric_field(field, header):
        parsed_number = to_number(text)
        return parsed_number if parsed_number is not None else text
    return text


def to_date(value: object) -> date | None:
    """YYYYMMDD 또는 YYYY-MM-DD 문자열을 `date`로 변환합니다."""

    text = strip_or_none(value)
    if text is None or not _DATE_RE.match(text):
        return None
    digits = text.replace("-", "")
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    except ValueError:
        return None


def to_datetime(value: object) -> datetime | None:
    """YYYYMMDDHHMMSS 또는 YYYY-MM-DD HH:MM:SS 문자열을 KST datetime으로 변환합니다."""

    text = strip_or_none(value)
    if text is None or not _DATETIME_RE.match(text):
        return None
    digits = re.sub(r"\D", "", text)
    if len(digits) == 8:
        digits += "000000"
    if len(digits) != 14:
        return None
    try:
        return datetime(
            int(digits[:4]),
            int(digits[4:6]),
            int(digits[6:8]),
            int(digits[8:10]),
            int(digits[10:12]),
            int(digits[12:14]),
            tzinfo=KST,
        )
    except ValueError:
        return None


def to_number(value: object) -> int | float | None:
    """정수는 `int`, 소수는 `float`로 변환합니다."""

    text = strip_or_none(value)
    if text is None:
        return None
    try:
        number = Decimal(text.replace(",", ""))
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    if number == number.to_integral_value():
        return int(number)
    return float(number)


def _is_date_field(field: str, header: str) -> bool:
    if field.endswith("_YMD"):
        return True
    return "일자" in header and "시점" not in header


def _is_datetime_field(field: str, header: str) -> bool:
    if field.endswith("_PNT"):
        return True
    return "시점" in header


def _is_numeric_field(field: str, header: str) -> bool:
    if field in {"CRD_INFO_X", "CRD_INFO_Y", "WGS84_LAT", "WGS84_LON"}:
        return True
    if field in NUMBER_FIELDS:
        return True
    numeric_words = ("면적", "수", "좌표", "높이", "길이", "거리", "금액", "연면적")
    return any(word in header for word in numeric_words)


def _fallback_header_name(header: str) -> str:
    replacements = {
        "(": "_",
        ")": "",
        "/": "_",
        " ": "_",
        "-": "_",
    }
    result = header.strip()
    for old, new in replacements.items():
        result = result.replace(old, new)
    return result
