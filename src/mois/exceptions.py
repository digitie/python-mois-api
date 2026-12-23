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
    """원천 형식이 바뀌어 선언한 필드의 열(키)이 응답 전체에서 사라졌거나, 값 형식이 바뀌어
    값이 있는 모든 행에서 변환에 실패한 경우.

    값은 담지 않습니다. ``missing_fields``는 "모델 필드 → 찾았던 응답변수명 alias"(값 형식
    변경이면 "응답변수명 → 원천 헤더"), ``unknown_keys``는 응답에서 처음 보는 키(최대 몇 개),
    ``unverified_fields``는 ``missing_fields`` 중 실응답으로 확인하지 못한 필드입니다(메시지에
    ``[미검증]``). 미검증 필드만 해당하면 이 예외 대신 :class:`MoisSchemaDriftWarning` 경고만
    냅니다. 같은 응답을 다시 받아도 같으므로 재시도 근거가 아닙니다(``retryable``은 늘 ``False``).
    """

    retryable = False

    def __init__(
        self,
        *,
        source: str,
        missing_fields: Mapping[str, tuple[str, ...]],
        unknown_keys: tuple[str, ...] = (),
        row_count: int | None = None,
        unverified_fields: tuple[str, ...] = (),
        detail: str | None = None,
        unknown_key_count: int | None = None,
    ) -> None:
        missing_text = ", ".join(
            f"{field}({'|'.join(aliases)})" + ("[미검증]" if field in unverified_fields else "")
            for field, aliases in missing_fields.items()
        )
        if unknown_key_count is not None:
            # 선언한 필드가 하나도 없으면 헤더 없는 파일일 수 있어 이름(=값) 대신 개수만 싣는다.
            unknown_text = f"{unknown_key_count}개(모든 필드가 없어 이름 생략)"
        else:
            unknown_text = ", ".join(unknown_keys) if unknown_keys else "없음"
        if detail is not None:
            body = f"{detail}: {missing_text}"
        else:
            scope = f"{row_count}개 행 모두에" if row_count is not None else "헤더에"
            body = f"{scope} 없는 필드: {missing_text}; 처음 보는 키: {unknown_text}"
        super().__init__(f"{source}: 원천 형식 변경 감지 — {body}", result_code="SCHEMA_DRIFT")
        self.source = source
        self.missing_fields = dict(missing_fields)
        self.unknown_keys = tuple(unknown_keys)
        self.unknown_key_count = (
            unknown_key_count if unknown_key_count is not None else len(self.unknown_keys)
        )
        self.row_count = row_count
        self.unverified_fields = tuple(unverified_fields)


class MoisSchemaDriftWarning(UserWarning):
    """형식 변경을 예외 대신 알릴 때의 경고(``schema_drift="warn"`` 또는 미검증 필드만 해당)."""


class MoisCatalogError(MoisError):
    """알 수 없는 API/파일 카탈로그 항목을 요청한 경우."""


class MoisDuplicateRowError(MoisError):
    """한 업종 파일에서 같은 `(업종, 기관 코드, 관리번호)`가 두 번 이상 나온 경우.

    뒤 행이 앞 행을 덮어 장소가 빠지므로 그 업종의 동기화를 실패로 끝냅니다. 같은 파일을 다시
    받아도 같으므로 재시도 근거가 아닙니다.
    """

    retryable = False

    def __init__(self, service_slug: str, *, scanned_count: int, distinct_count: int) -> None:
        super().__init__(
            f"{service_slug}: 읽은 {scanned_count}행이 고유 {distinct_count}행으로 줄었습니다"
            f"(같은 기관 코드·관리번호가 {scanned_count - distinct_count}번 겹침)",
            result_code="DUPLICATE_ROW",
        )
        self.service_slug = service_slug
        self.scanned_count = scanned_count
        self.distinct_count = distinct_count


class MoisRowCountDropError(MoisError):
    """전국 파일의 행 수가 직전에 저장한 수보다 크게 줄어든 경우(잘린 파일로 봅니다).

    폐업한 곳도 파일에 상태로 남아 행 수는 거의 줄지 않습니다. 빠진 행을 지우지 않도록 그 업종의
    동기화를 실패로 끝냅니다.
    """

    retryable = False

    def __init__(self, service_slug: str, *, previous_count: int, distinct_count: int) -> None:
        super().__init__(
            f"{service_slug}: 전국 파일이 {previous_count}행에서 {distinct_count}행으로 줄었습니다"
            "(잘린 파일일 수 있음)",
            result_code="ROW_COUNT_DROP",
        )
        self.service_slug = service_slug
        self.previous_count = previous_count
        self.distinct_count = distinct_count


class MoisStorageFormatError(MoisError):
    """SQLite 저장 파일이 기관 코드 없이 관리번호로만 행을 구분하던 옛 형식인 경우."""

    retryable = False

    def __init__(self) -> None:
        super().__init__(
            "MOIS SQLite 파일이 옛 형식입니다(관리번호만으로 행을 구분해 기관끼리 덮였습니다). "
            "파일을 지우고 원천 파일을 다시 받으세요.",
            result_code="STORAGE_FORMAT",
        )
