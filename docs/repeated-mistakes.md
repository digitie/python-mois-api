# 반복 실수 방지

이 저장소에서 다시 반복하지 말아야 할 실수를 기록합니다.

## 문서 인코딩

- PowerShell here-string으로 한국어 문서를 바로 생성하면 입력 인코딩 때문에 `??`로 깨질 수 있습니다.
- 한국어 문서는 UTF-8 파일을 `apply_patch`로 만들거나, 저장소의 UTF-8 Python 스크립트에서 생성합니다.
- 생성 문서는 `python -c "Path(...).read_text(encoding='utf-8')"`로 앞부분을 확인합니다.
- PowerShell 기본 출력 인코딩 때문에 UTF-8 문서가 깨져 보일 수 있습니다. 문서를 읽을 때는 `Get-Content -Encoding UTF8`처럼 인코딩을 명시합니다.

## 문서 작성

- 사용자 대상 문서와 Python 내부 문서(docstring, 공개 API 설명)는 한국어로 작성합니다.
- 패키지명, 함수명, 환경변수, URL, 표준 기술명처럼 코드나 공식 명칭으로 식별해야 하는 값만 원문 표기를 유지합니다.
- 문서의 파일 위치 정보는 절대 경로가 아니라 프로젝트 기준 상대 경로로 적습니다.

## 파일 탐색

- `rg`가 실행 권한 문제로 막히는 환경에서는 실패를 반복하지 말고 PowerShell 파일 목록 명령으로 우회합니다.
- 파일 목록은 `Get-ChildItem -Recurse -File`을 우선 사용하고, 내용 검색이 필요하면 `Select-String`을 사용합니다.

## API 목록

- OpenAPI는 업종 195개이고, 각 업종마다 `info`와 `history`가 있습니다. 총 호출 URL은 390개입니다.
- 목록을 손으로 옮기지 않습니다. `src/mois/catalog.py`와 `tools/generate_docs.py`를 기준으로 관리합니다.
- 활용신청 링크는 공지 페이지의 `api-list` 링크에서 추출한 `application_url`을 사용합니다.
- 증분 OpenAPI 목록을 바꾸면 `INCREMENTAL_OPENAPI_ENDPOINTS`와 `docs/incremental-openapi.md`도 함께 갱신합니다.
- localdata 파일 다운로드는 인허가정보 195개를 기본 대상으로 합니다. 생활편의정보는 별도 kind로 남겨 둡니다.
- live 전체 다운로드 검증을 범위별로 나누어 실행하면 기본 진행 파일이 덮어써집니다. 분할 실행 때는 `MOIS_LIVE_PROGRESS_PATH`를 범위별로 다르게 지정합니다.

## 조건 파라미터

- 붙임1의 조건 형식은 `cond[FIELD::OP]=value`입니다.
- `DAT_UPDT_PNT`는 개방데이터 보강 수정도 포함합니다.
- 원천데이터 수정 시점 기준 증분조회는 `LAST_MDFCN_PNT`를 사용합니다.
- 배치 동기화에서는 마지막 성공 시각을 별도 로그 테이블에 저장하고 다음 실행의 `GTE` 조건으로 사용합니다.
- UPSERT 키는 `(service_slug, OPN_ATMY_GRP_CD, MNG_NO)`입니다. 관리번호는 기관마다 겹치는 업종이 많아 `(service_slug, MNG_NO)`로 쓰면 다른 기관의 장소를 조용히 덮습니다.
- 실제 CSV에는 `MNG_NO`가 공백인 행이 있으므로 원본 `management_number`는 `None`으로 보존하고, DB 적재용 `PlaceRecord.mng_no`에만 `missing-mng-no-<sha256>` 대체 키를 사용합니다.
- 폐업/취소 데이터는 삭제하지 말고 영업상태와 폐업일자를 갱신하는 소프트 삭제로 처리합니다.

## 파일 다운로드

- localdata 다운로드 URL만 바로 호출하면 403으로 떨어질 수 있습니다.
- 안내 페이지 GET, 다운로드 제한 확인, 실제 다운로드 순서를 지켜야 합니다.
- 지역별 다운로드는 `orgCode`를 쿼리 파라미터로 붙입니다.
- 내려받은 원본 파일은 `artifacts/localdata/`처럼 git ignore 대상 경로에 저장합니다. 원본 CSV/ZIP/바이너리 파일을 문서나 테스트 fixture 경로에 두지 않습니다.

## CSV 로드

- localdata 파일은 UTF-8이 아니라 CP949인 경우가 기본입니다.
- 빈 문자열을 숫자 0으로 바꾸지 않습니다. 의미 없는 빈 값은 `None`입니다.
- 좌표는 원본 EPSG:5174 값을 보존하면서 WGS84를 추가합니다. 원본 좌표를 덮어쓰지 않습니다.
- 좌표 순서는 KATEC/EPSG:5174가 `(x, y)`, WGS84/EPSG:4326 일반 tuple이 `(lat, lon)`입니다. WKT/GeoJSON/SpatiaLite처럼 표준이 순서를 요구하는 경우는 별도로 명시합니다.
- 좌표를 새로 노출할 때 float 네 개만 추가하지 말고 `KatecPoint`, `Wgs84Point`, `StationCoordinates` 값 객체를 함께 제공합니다.
- 날짜와 시각은 문자열로 방치하지 않습니다. `date`와 KST `datetime`으로 변환합니다.

## 여행 플래너 설계

- 195개 업종의 특수 칼럼을 하나의 flat table에 모두 펼치지 않습니다.
- 공간 검색과 상태 필터링에 필요한 공통 필드는 마스터 테이블로 분리합니다.
- 업종별 특수 필드와 과거 이력은 SQLite JSON 같은 스키마리스 구조에 보관합니다.
- 공간 조회용 좌표는 WGS84 `geom_wkt`와 SpatiaLite `geom`을 사용하고, 원본 EPSG:5174 좌표는 별도 칼럼에 보존합니다.
- DB 브라우저나 실제 조회 서버는 `MOIS_SQLITE_PATH`가 가리키는 같은 SQLite 파일을 사용합니다.
- 전체 파일 DB 적재 시 한 번에 너무 많은 행을 UPSERT하지 않습니다. `--batch-size 1000` 수준에서 시작합니다.
- 법정동코드와 도로명코드는 공통 인허가 필드에 항상 있는 값이 아닙니다. 주소 API/전자지도/공간조인 보강값과 원본값을 구분합니다.
- PDF는 생활편의정보 14종/전체 209종을 언급하지만, 현재 파일 다운로드 카탈로그는 생활편의정보 13종/전체 208종입니다. 확인되지 않은 항목을 코드 카탈로그에 추정으로 넣지 않습니다.

## 응답변수

- 붙임3의 삭제 항목은 기본 목록에서 제외합니다.
- 삭제 항목까지 확인해야 할 때만 `list_response_fields(include_deleted=True)`를 사용합니다.

## 외부 지오코더 통합

- 주소 정규화·정/역 지오코딩을 `mois` 안에 재구현하지 않습니다. `kor-travel-geo`(구
  `python-kraddr-geo`, ADR-002)에서 가져오고 `validate_address_geocoding_probe`로 비교만
  합니다.
- `kor-travel-geo`는 async-only입니다. 검증 helper는 비동기 지오코더만 받습니다.
  async 클라이언트에는 항상 `validate_address_geocoding_probe`를 씁니다(ADR-004).
- 검증 helper는 좌표계를 명시적으로 받습니다. `kor-travel-geo` v2는 EPSG:4326(lon/lat) 기본(v1
  REST API는 vworld 호환 EPSG:5179), `mois` 원본은 EPSG:5174입니다. 실제로 쓰는 API 버전에 맞는
  `geocoder_crs`를 빼먹지 않습니다.
- 보강된 좌표·코드는 `mois_place_master`의 `lat`, `lon`, `legal_dong_code`, `road_name_code`,
  `building_management_number`에 채워 넣되 **원본 EPSG:5174 좌표(`source_x`, `source_y`)는 덮어쓰지
  않습니다**(ADR-005).
- 새로운 보강 필드는 우리 응답에 자체 키로 추가하지 말고 `kor-travel-geo` v2의
  `CandidateV2.metadata`/`region`을 통해 받습니다.
- `python-kraddr-base`(`kraddr.base.PlaceCoordinate`, `Address`, `LatLon`, `JibunAddress`,
  `RoadNameAddress`)를 import 하지 않습니다(ADR-009). 외부 지오코더가 그런 값 객체를 반환하면
  호출자가 dict 또는 `GeocodingCandidate`로 변환해 전달합니다. `_candidate_from_any`는 임의 객체
  duck typing을 더 이상 받지 않고 `TypeError`를 던집니다.
- **테스트 fixture도 이 계약을 따라야 합니다.** `tests/test_geocoding.py`가 한동안 자체 dataclass
  (`ReverseCandidate`)를 반환하는 fake 지오코더를 썼는데, `_candidate_from_any`가
  `GeocodingCandidate`/`Mapping`만 받도록 좁혀진 뒤에도(ADR-009) fixture를 안 고쳐서 조용히 깨져
  있었습니다(2026-08-29 발견, `GeocodingCandidate`를 직접 반환하도록 수정). 지오코더 fixture는 항상
  `GeocodingCandidate` 또는 dict를 반환하게 만들고, `AddressGeocoder` Protocol을 바꿀 때는
  `tests/test_geocoding.py`와 `tests/test_no_kraddr_base.py`를 함께 실행해 회귀가 없는지 확인합니다.
- **파트너 저장소 이름·API는 언제든 바뀔 수 있습니다.** `python-kraddr-geo`는 저장소명이
  `kor-travel-geo`로, 패키지가 `kraddr.geo` → `kortravelgeo`로, API가 `v1`(vworld 호환)에서
  `v2`(`CandidateV2`)로 바뀌었지만 이 문서와 ADR은 한동안 옛 이름/메서드(`nearest_road_address_xy`
  등 실제로 존재한 적 없는 메서드 포함)를 인용하고 있었습니다. 파트너 저장소를 언급하는 코드/문서를
  작성하기 전에는 실제 저장소(`gh repo view`, 로컬 체크아웃)를 확인하고, ADR 본문을 그대로
  베끼지 않습니다.

## 패키지 경로

- `packages/mois-debug-ui/pyproject.toml`의 `pythonpath`에 `../../src` 같은 상위 디렉터리를 넣지 않습니다.
  분리 패키지는 자기 `src/`만 sys.path에 두고, 상위 mois는 `python-mois-api` dependency로 받습니다.
- 디버그 UI 정적 자산 경로는 `packages/mois-debug-ui/frontend/dist`(패키지 루트 기준)입니다.
  `src/mois_debug_ui/frontend/` 같은 다른 위치를 우선 폴백으로 두지 않습니다.
