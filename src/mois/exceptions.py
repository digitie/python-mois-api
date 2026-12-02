"""mois 예외 계층."""

from __future__ import annotations

from collections.abc import Mapping


class MoisError(Exception):
    """mois 공통 예외."""

    def __init__(self, message: str, *, result_code: str | None = None) -> None:
        super().__init__(message)
        self.result_code = result_code


class MoisAuthError(MoisError):
    """인증키가 없거나 거부된 경우."""


class MoisRequestError(MoisError, ValueError):
    """요청 파라미터, HTTP 4xx, 제한 초과 등 클라이언트 계열 오류."""


class MoisServerError(MoisError):
    """MOIS/data.go.kr/localdata 서버 오류 또는 일시 장애."""


class MoisParseError(MoisError):
    """응답 또는 파일을 예상한 구조로 해석할 수 없는 경우."""


class MoisSchemaDriftError(MoisParseError):
    """원천 형식이 바뀌어 선언한 필드의 열(키)이 응답 전체에서 사라진 경우.

    값은 담지 않습니다. ``missing_fields``는 "모델 필드 → 찾았던 응답변수명 alias",
    ``unknown_keys``는 응답에서 처음 보는 키(최대 몇 개)입니다.
    """

    def __init__(
        self,
        *,
        source: str,
        missing_fields: Mapping[str, tuple[str, ...]],
        unknown_keys: tuple[str, ...] = (),
        row_count: int | None = None,
    ) -> None:
        missing_text = ", ".join(
            f"{field}({'|'.join(aliases)})" for field, aliases in missing_fields.items()
        )
        unknown_text = ", ".join(unknown_keys) if unknown_keys else "없음"
        scope = f"{row_count}개 행 모두에" if row_count is not None else "헤더에"
        super().__init__(
            f"{source}: 원천 형식 변경 감지 — {scope} 없는 필드: {missing_text}; "
            f"처음 보는 키: {unknown_text}",
            result_code="SCHEMA_DRIFT",
        )
        self.source = source
        self.missing_fields = dict(missing_fields)
        self.unknown_keys = tuple(unknown_keys)
        self.row_count = row_count


class MoisCatalogError(MoisError):
    """알 수 없는 API/파일 카탈로그 항목을 요청한 경우."""
