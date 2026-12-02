# 문제 해결

## OpenAPI resultCode가 30 또는 31입니다

서비스키가 등록되지 않았거나 만료된 상태입니다. 공공데이터포털 마이페이지에서 해당 API 활용신청 상태와 디코딩 서비스키를 확인합니다.

## 조건을 넣었는데 결과가 없습니다

다음 항목을 먼저 확인합니다.

- 날짜 형식은 `YYYYMMDD` 또는 `YYYYMMDDHHMMSS`인지
- 조건 연산자는 `EQ`, `GTE`처럼 붙임1 형식과 맞는지
- 이력조회는 `BASE_DATE`와 `OPN_ATMY_GRP_CD` 조합이 필요한지
- 증분조회 기준이 `DAT_UPDT_PNT`인지 `LAST_MDFCN_PNT`인지

## localdata 파일 다운로드가 403입니다

localdata는 단순 다운로드 URL 직접 호출을 막는 경우가 있습니다. `LocalDataFileClient`는 안내 페이지 GET과 다운로드 제한 확인을 먼저 수행합니다. 직접 구현할 때도 같은 순서를 지킵니다.

## CSV 한글이 깨집니다

인허가정보 파일은 CP949 CSV가 기본입니다. `load()`는 자동 감지하지만 직접 읽는다면 다음처럼 읽습니다.

```python
text = content.decode("cp949")
```

## 좌표가 이상합니다

localdata 인허가정보 좌표는 WGS84가 아니라 EPSG:5174입니다. `mois`는 원본 `CRD_INFO_X`, `CRD_INFO_Y`를 보존하고 `WGS84_LAT`, `WGS84_LON`을 추가합니다. 지도에 표시할 때는 WGS84 값을 사용합니다.

## 응답 필드가 문서와 다릅니다

붙임3은 기존 LOCALDATA 그룹별 항목과 신규 공공데이터포털 업종별 API 항목의 매핑 참고자료입니다. 업종별로 제공 여부가 다를 수 있으므로 특정 업종에서 필드가 없을 수 있습니다. 전체 매핑은 `docs/response-fields.md`와 `list_response_fields(include_deleted=True)`로 확인합니다.

## MoisSchemaDriftError가 납니다

원천 헤더(파일) 또는 응답 키(OpenAPI `info`)에서 라이브러리가 모델에 쓰는 필드가 **통째로** 사라지면
`MoisSchemaDriftError`(`MoisParseError` 하위, `result_code="SCHEMA_DRIFT"`)가 납니다. 예전에는
`field_for_header`가 모르는 헤더를 한글 그대로 남겨 `business_name`·좌표가 모든 행에서 조용히
`None`이 됐습니다. 오류 메시지의 "없는 필드"는 `모델 필드(응답변수명 alias)`, "처음 보는 키"는
라이브러리가 응답변수명으로 옮기지 못한 원천 헤더입니다(값은 싣지 않습니다).

- 원천이 헤더 이름만 바꾼 것이면 `mois.convert.HEADER_ALIASES`에 새 이름 → 응답변수명을 추가합니다.
- 업종에 따라 원래 없는 공통제공항목(`TELNO`·우편번호·폐업/휴업/재개업 일자·소재지면적·업태구분명)은
  검사하지 않습니다. 필드 표는 `mois._schema`에, 근거가 된 2026-12-02 실측 헤더(값 없음)는
  `tests/fixtures/localdata_headers_20261202.json`에 있습니다.
- slug 없이 읽은 CSV(`load_records_from_text(text)`)는 업종 종류를 몰라 검사하지 않습니다.
- 당장 적재를 멈출 수 없으면 `LocalDataFileClient(schema_drift="warn")`·`MoisClient(schema_drift="warn")`·
  `load_records_from_*(..., schema_drift="warn")`로 경고 로그만 남길 수 있습니다(기본 `"raise"`).
