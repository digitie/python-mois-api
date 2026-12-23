# 변경 이력

이 문서는 [Keep a Changelog](https://keepachangelog.com/) 형식을 따른다.

## [Unreleased]

- **저장 형식 변경(다시 받아야 함)**: SQLite의 행 구분값에 기관 코드(`opn_authority_code`)를 더했다.
  관리번호만 쓰던 때는 기관끼리 같은 번호를 쓰는 업종에서 뒤 행이 앞 행을 덮었다(2026-12-23 파일의
  42개 업종 중 34개, 63,750행이 13,649행으로 줄어듦). `place_id`도 이 값으로 만들어 바뀐다. 옛 형식 파일은
  `create_sqlite_schema()`가 `MoisStorageFormatError`로 거부하므로 지우고 다시 받는다.
  확인 함수는 `sqlite_storage_is_outdated(engine)`.
- `sync_localdata_source_db()`는 읽은 행 수와 고유 행 수가 다르면 `MoisDuplicateRowError`로 실패하고 그
  업종의 직전 행을 남긴다. `on_duplicate="count"`면 결과의 `duplicate_count`로 센다. 전국 파일에서 사라진
  행은 지우고 `removed_count`로 알린다(`org_code`를 준 동기화는 지우지 않는다).
- 전국 파일의 행 수가 직전보다 1%(최소 2행)를 넘게 줄면 `sync_localdata_source_db()`가 잘린 파일로 보고
  `MoisRowCountDropError`로 실패하고 직전 행을 남긴다. `max_shrink_ratio`로 바꿀 수 있다.

- Python 기준을 3.12로 올렸다(`requires-python >=3.12`). 쓰는 앱이 모두 3.12다. CI도 3.12 하나로 돌린다. 공개 API와 해석 결과는 그대로다.
- `LocalDataFileClient(http_transport=...)`·`MoisClient(http_transport=...)`(내부
  `AsyncHttpxTransport`도 같다): 라이브러리가 만드는 httpx client가 거칠 `httpx.AsyncBaseTransport`를
  주입한다(예: 운영 콘솔 호출 로그 transport 래퍼). landing·검증·다운로드와 redirect 후속 요청이 모두
  그 transport를 거친다. timeout·redirect·User-Agent는 그대로이고 연결 한도·TLS 같은 transport 수준
  설정은 호출자 몫이다. **빌려 쓴다** — `aclose()`가 닫지 않는다. `transport`/`session`과 함께 주면
  `ValueError`. 생략하면 종전과 같다. RustFS 저장 client는 바뀌지 않는다.
- 원천 형식 변경 감지(2026-12-02): localdata CSV 헤더와 OpenAPI `info` 페이지 키에서 모델이 쓰는
  공통 필드(인허가 15개, 생활편의 5개 — 실측 헤더 207종 기준)가 통째로 사라지면 `MoisSchemaDriftError`
  (`MoisParseError` 하위)로 실패한다. 값이 빈 것·일부 행만 빠진 것·새 열 추가는 실패가 아니다.
  `LocalDataFileClient`/`MoisClient`/`load_records_from_*`/`iter_records_from_*`에
  `schema_drift="raise"|"warn"` 추가(기본 `"raise"`).
- 생활편의 12종의 `소재지도로명주소`·`소재지지번주소`·`WGS84위도`·`WGS84경도` 헤더를
  `ROAD_NM_ADDR`·`LOTNO_ADDR`·`WGS84_LAT`·`WGS84_LON`으로 매핑한다. 지금까지는 매핑되지 않아
  `PlaceRecord`의 주소·좌표가 모든 행에서 `None`이었다.
- 생활편의 장소 이름 열(`화장실명`·`낚시터명`·`자전거보관소명`·`설치장소명`·`업소명`·`공사장명`·민방위
  `시설명`)을 `business_name`/`PlaceRecord.place_name`으로 읽고, 민방위 대피시설 `위도(EPSG4326)`/
  `경도(EPSG4326)`와 모범음식점 `소재지주소`를 좌표·지번 주소로 매핑한다.
- 값 형식 변경 감지: 날짜·시점·좌표 열이 있는데 값이 있는 모든 행에서 변환에 실패하면(파일 끝에서
  판정) `MoisSchemaDriftError`. 한두 행만 틀린 것은 원문 텍스트로 남긴다.
- 검증/미검증: `publishers`(실측 실패)와 OpenAPI `history`(403)는 미검증이라 `MoisSchemaDriftWarning`
  경고만 낸다(메시지 `[미검증]`, `unverified_fields`). 승격 절차는 `src/mois/_schema.py` 머리말.
  모든 형식 변경을 logger `mois`에 매번 WARNING으로 남긴다.
- 리뷰 반영: 값 있는 행이 20개 미만인 파일(작은 `org_code` 파일)의 값 형식 변경은 경고만 낸다. 선언한 필드가
  하나도 없으면(헤더 없는 파일일 수 있음) 처음 보는 키 이름 대신 개수만 싣는다. OpenAPI는 실측한 병원
  `info`만 검증이고 나머지 업종 `info`·모든 `history`는 미검증이다(실측 키는 `tests/fixtures/openapi_keys_20261202.json`).
- SQLAlchemy 2.1에서 greenlet이 기본 의존성에서 빠져 `import mois`가 실패하므로
  `SQLAlchemy[asyncio]`로 의존성을 바꿨다.

- MoisClient/LocalDataFileClient/RustfsClient와 외부 지오코딩 검증을 비동기 전용으로 통합. Async 접두사·aio 팩터리·동기 transport 제거.
- 공통 AsyncTokenBucket의 max_rps/rate_limiter로 요청·재시도·리다이렉트·파일 다운로드·RustFS의 TPS를 제어.
- sync_localdata_source_db는 AsyncSession을 받는 비동기 함수로 변경. 파일 취소/세션 소유권 및 디버그 키 마스킹 보강.

- 카탈로그 기반 Streamlit 디버그 UI(`examples/streamlit_debug_ui.py`) 추가: `python-khoa-api` 템플릿에
  맞춰 Data source → Category → API 3단 계단식 선택, `required_params`/`optional_params` 메타데이터
  기반 파라미터 폼 자동 생성(업종별 하드코딩 분기 없음), 고정 6개 탭(Raw Response/Pydantic
  Model/Processed Result/Validation Errors/Debug Trace/Fixture·Testcase), 구조화 에러 표시,
  `save_fixture()` 실 저장 기능 포함(ADR-010)
- `OpenApiService`에 `required_params`/`optional_params` 파라미터 위젯 메타데이터 필드 추가, 이를
  평평한 dict로 반환하는 `get_api_catalog()`/`get_api_catalog_entry()` 추가
- `mois.debug.error_to_dict()`가 `MoisError` 계열 예외의 `result_code`를 함께 반환하도록 개선
- `pyproject.toml`에 `debug-ui = ["pandas>=2", "streamlit>=1.36"]` optional dependency 추가

## 0.1.0

- 지방행정 인허가정보 OpenAPI 195개 업종과 이력조회 195개 URL 카탈로그 추가
- 195개 업종별 공공데이터포털 활용신청 링크와 증분조회 카탈로그 추가
- `MoisClient` 공통 호출, 조건 파라미터, JSON/XML 응답 파서 추가
- `get_updated`, `iter_updated`, `get_updated_{slug}`, `iter_updated_{slug}`, `get_history_at`, `iter_history_at` 증분/이력 조회 편의 메서드 추가
- localdata 인허가정보 파일 다운로드 195개 카탈로그 추가
- `LocalDataFileClient` 다운로드/로드 API 추가
- CP949 CSV, 날짜/시각, 숫자, EPSG:5174 좌표를 Python 타입과 WGS84로 변환
- `KatecPoint`, `Wgs84Point`, `StationCoordinates` 좌표 값 객체와 enum/type 별칭 추가
- Pydantic, SQLAlchemy 2 기반 SQLite/SpatiaLite 적재 모델 추가
- 법정동코드, 도로명코드, 건물관리번호 연계 후보 문서화
- 여행 플래너 활용 아키텍처, DB 스키마, UPSERT 기반 증분 동기화 문서 추가
- API/파일/응답변수/증분 OpenAPI 신청 링크 목록 문서화
- 네트워크 없는 단위 테스트 추가
- 4인 전문 리뷰어 서브에이전트의 적대적 코드 리뷰로 발견·검증된 버그 수정: CSV 좌표 이상값으로 인한 전체 로드 중단, `LocalDataRecord.is_open`의 "영업정지" 오분류, DB 왕복 시 `PlaceRecord.data` 필드 유실, `iter_updated`/`get_updated`의 tz-aware datetime KST 미변환, `debug_request()`의 `service_key` 오류 메시지 유출, 게이트웨이 인증 오류(XML `cmmMsgHeader`) 무시, `iter_records` 무한 루프 가능성, 비동기 파일 클라이언트의 이벤트 루프 블로킹 등
- GitHub Actions CI 워크플로(`lint`/`typecheck`/`test`) 추가
- `python-kraddr-geo` → `kor-travel-geo` 리네임과 v2 API(`CandidateV2`) 반영: 깨져 있던
  `tests/test_geocoding.py` 3건 수정(fake 지오코더가 `AddressGeocoder` 계약대로 `GeocodingCandidate`를
  반환하도록 변경), `docs/integration-with-kor-travel-geo.md` 신규 작성(GPL-3.0 라이선스 경계, v2
  adapter 예시 포함), ADR-002/004/007/009와 `AGENTS.md`/`README.md`/`docs/repeated-mistakes.md`의 옛 이름·API
  참조 정정
