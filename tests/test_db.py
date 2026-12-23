from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from uuid import UUID

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects import sqlite
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateTable

from mois import (
    Base,
    BatchSyncLog,
    LocalDataSourceDbSyncResult,
    MoisDuplicateRowError,
    MoisRowCountDropError,
    MoisStorageFormatError,
    PlaceDetail,
    PlaceMaster,
    PlaceRecord,
    PlaceServiceSummary,
    PlaceStatsSummary,
    build_place_models,
    bulk_upsert_places,
    create_sqlite_schema,
    infer_domain_category,
    iter_closed_place_records,
    iter_open_place_records,
    iter_place_records,
    record_to_place_record,
    refresh_sqlite_derived_tables,
    sqlite_storage_is_outdated,
    sync_localdata_source_db,
    upsert_place,
)
from mois.db import place_master_values
from mois.files import load_records_from_text
from tests.utils import with_common_license_columns

CSV_TEXT = with_common_license_columns(
    "개방자치단체코드,관리번호,인허가일자,폐업일자,영업상태코드,영업상태명,사업장명,"
    "소재지전화번호,도로명전체주소,소재지전체주소,도로명우편번호,소재지우편번호,"
    "데이터갱신시점,최종수정시점,좌표정보(X),좌표정보(Y),병상수\n"
    "3000000,PHMA1,2025-02-28,,01,영업/정상,포레스트병원,02-123-4567,"
    "서울특별시 종로구 세종대로 209,서울특별시 종로구 세종로 1-91,03171,03171,"
    "2026-04-30 22:30:12,2026-04-29 11:22:33,199642.716240024,452606.614384676,92\n"
)


def test_place_record_extracts_db_and_linkage_fields() -> None:
    record = load_records_from_text(CSV_TEXT, slug="hospitals")[0]
    place = record_to_place_record(record)

    assert place.service_slug == "hospitals"
    assert place.mng_no == "PHMA1"
    assert place.domain_category == "안전/보건"
    assert place.opn_authority_code == "3000000"
    assert place.place_name == "포레스트병원"
    assert place.license_date == date(2025, 2, 28)
    assert place.road_address == "서울특별시 종로구 세종대로 209"
    assert place.lot_address == "서울특별시 종로구 세종로 1-91"
    assert place.road_zip == "03171"
    assert place.point_wkt is not None
    assert place.point_wkt.startswith("POINT(126.")
    assert place.katec_point is not None
    assert place.wgs84_point is not None
    assert place.station_coordinates is not None
    assert place.wgs84_point.as_tuple() == (place.lat, place.lon)
    assert isinstance(place.data_updated_at, datetime)
    assert place.detail_status_code is None
    assert place.data_update_type is None
    assert place.sickbed_count == 92

    specific_data = place.specific_data()
    assert "SCKBD_CNT" not in specific_data
    assert "ROAD_NM_ADDR" not in specific_data
    assert place.json_data()["LCPMT_YMD"] == "2025-02-28"


def test_place_record_accepts_external_address_codes_after_enrichment() -> None:
    place = PlaceRecord(
        service_slug="hospitals",
        mng_no="PHMA1",
        data={
            "MNG_NO": "PHMA1",
            "ADM_CD": "1111011900",
            "RN_MGT_SN": "111102005001",
            "BD_MGT_SN": "1111011900100010091000001",
        },
    )

    enriched = place.model_copy(
        update={
            "legal_dong_code": place.data["ADM_CD"],
            "road_name_code": place.data["RN_MGT_SN"],
            "building_management_number": place.data["BD_MGT_SN"],
        }
    )

    assert enriched.legal_dong_code == "1111011900"
    assert enriched.road_name_code == "111102005001"
    assert enriched.building_management_number == "1111011900100010091000001"


def test_record_to_place_record_generates_db_key_for_blank_management_number() -> None:
    blank_management_number_csv = CSV_TEXT.replace(",PHMA1,", ", ,", 1)
    record = load_records_from_text(blank_management_number_csv, slug="hospitals")[0]

    place = record_to_place_record(record)

    assert record.management_number is None
    assert place.mng_no is not None
    assert place.mng_no.startswith("missing-mng-no-")
    assert record_to_place_record(record).mng_no == place.mng_no
    assert place_master_values(place)["mng_no"] == place.mng_no


def test_build_place_models_creates_master_detail_pair() -> None:
    record = load_records_from_text(CSV_TEXT, slug="hospitals")[0]
    place = record_to_place_record(record)
    place_id = UUID("11111111-1111-1111-1111-111111111111")

    master, detail = build_place_models(place, place_id=place_id)

    assert master.place_id == place_id
    assert master.service_slug == "hospitals"
    assert master.mng_no == "PHMA1"
    assert master.geom_wkt is not None
    assert master.geom_wkt.startswith("POINT(")
    assert master.sickbed_count == 92
    assert detail.place_id == place_id
    assert "SCKBD_CNT" not in detail.specific_data
    assert "ROAD_NM_ADDR" not in detail.raw_data


def test_sqlite_master_table_ddl_contains_wkt_and_indexes() -> None:
    ddl = str(CreateTable(PlaceMaster.__table__).compile(dialect=sqlite.dialect()))

    assert "geom_wkt" in ddl
    assert "uq_mois_place_master_source" in ddl
    assert "service_slug" in ddl
    assert "mng_no" in ddl

    index_names = {index.name for index in PlaceMaster.__table__.indexes}
    assert "ix_mois_place_master_lat_lon" in index_names
    assert "ix_mois_place_master_legal_dong" in index_names
    assert "ix_mois_place_master_road_name" in index_names
    assert "ix_mois_place_master_detail_status" in index_names
    assert "ix_mois_place_master_detail_status_lookup" in index_names
    assert "ix_mois_place_master_is_open" in index_names
    assert "ix_mois_place_master_subtype" in index_names


def test_schema_rejects_storage_keyed_by_management_number_only() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    assert sqlite_storage_is_outdated(engine) is False
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE mois_place_master (place_id CHAR(32) PRIMARY KEY,"
                " service_slug VARCHAR(120) NOT NULL, mng_no VARCHAR(120) NOT NULL,"
                " opn_authority_code VARCHAR(20), CONSTRAINT uq_mois_place_master_source"
                " UNIQUE (service_slug, mng_no))"
            )
        )

    assert sqlite_storage_is_outdated(engine) is True
    with pytest.raises(MoisStorageFormatError, match="옛 형식"):
        create_sqlite_schema(engine, load_spatialite=False)
    with engine.connect() as connection:
        tables = connection.execute(
            text("SELECT name FROM sqlite_master WHERE type = 'table'")
        ).scalars()
        assert list(tables) == ["mois_place_master"]


def test_same_management_number_in_two_authorities_keeps_both_rows() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    create_sqlite_schema(engine, load_spatialite=False)
    assert sqlite_storage_is_outdated(engine) is False
    first, second, unknown = (
        PlaceRecord(
            service_slug="golf_courses", mng_no="G1", opn_authority_code=code, place_name=name
        )
        for code, name in (("3000000", "가 골프장"), ("4000000", "나 골프장"), (None, "다 골프장"))
    )

    with Session(engine) as session:
        ids = bulk_upsert_places(session, [second, first, unknown])
        assert len(set(ids)) == 3
        assert bulk_upsert_places(session, [second, first, unknown]) == ids
        stored = list(iter_place_records(session, service_slugs=("golf_courses",)))

    assert [(place.opn_authority_code, place.place_name) for place in stored] == [
        (None, "다 골프장"),
        ("3000000", "가 골프장"),
        ("4000000", "나 골프장"),
    ]


def test_sqlite_schema_upsert_and_json_filter() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    create_sqlite_schema(engine, load_spatialite=False)
    record = load_records_from_text(CSV_TEXT, slug="hospitals")[0]

    with Session(engine) as session:
        place_id = upsert_place(session, record, commit=True)
        stored = session.get(PlaceMaster, place_id)
        assert stored is not None
        assert stored.geom_wkt is not None
        assert stored.geom_wkt.startswith("POINT(")
        bed_count = session.scalar(select(PlaceMaster.sickbed_count))
        assert bed_count == 92


def test_sqlite_derived_tables_support_fast_browser_queries() -> None:
    engine = create_engine("sqlite+pysqlite:///:memory:")
    create_sqlite_schema(engine, load_spatialite=False)
    record = load_records_from_text(CSV_TEXT, slug="hospitals")[0]

    with Session(engine) as session:
        upsert_place(session, record, commit=True)

    refresh_sqlite_derived_tables(engine)

    with Session(engine) as session:
        stats = {
            str(key): int(value)
            for key, value in session.execute(
                select(PlaceStatsSummary.key, PlaceStatsSummary.value)
            )
        }
        service = session.get(PlaceServiceSummary, "hospitals")
        assert stats["total"] == 1
        assert stats["open"] == 1
        assert service is not None
        assert service.total_count == 1

    with engine.connect() as connection:
        row = connection.execute(
            text(
                """
                SELECT place_id
                  FROM mois_place_search
                 WHERE mois_place_search MATCH '포레스트*'
                """
            )
        ).first()
        assert row is not None


def test_place_master_values_requires_management_number() -> None:
    with pytest.raises(ValueError, match="mng_no"):
        place_master_values(PlaceRecord(service_slug="hospitals"))


def test_infer_domain_category_uses_travel_friendly_groups() -> None:
    assert infer_domain_category("식품", "식품_일반음식점") == "식음료"
    assert infer_domain_category("문화", "문화_관광숙박업") == "숙박/체류"
    assert infer_domain_category("건강", "건강_약국") == "안전/보건"


class FakeLocalDataFileClient:
    def __init__(self, rows: dict[str, str]) -> None:
        self.rows = rows
        self.calls: list[tuple[str, str | None, str | None]] = []

    async def iter(
        self,
        slug: str,
        *,
        org_code: str | None = None,
        encoding: str | None = None,
    ):
        self.calls.append((slug, org_code, encoding))
        for row in load_records_from_text(self.rows[slug], slug=slug):
            yield row


async def test_sync_localdata_source_db_keeps_open_and_closed_rows_queryable() -> None:
    text = with_common_license_columns(
        "개방자치단체코드,관리번호,인허가일자,영업상태코드,영업상태명,사업장명,"
        "도로명전체주소,좌표정보(X),좌표정보(Y)\n"
        "3000000,PHMA1,2025-02-28,01,영업/정상,포레스트병원,"
        "서울특별시 종로구 세종대로 209,199642.716240024,452606.614384676\n"
        "3000000,PHMA2,2020-01-01,03,폐업,닫은병원,"
        "서울특별시 종로구 세종대로 1,199642.716240024,452606.614384676\n"
    )
    client = FakeLocalDataFileClient({"hospitals": text})
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with AsyncSession(engine) as session:
        result = await sync_localdata_source_db(
            session,
            client,
            service_slugs=("hospitals",),
            batch_size=1,
            commit=True,
        )

        assert isinstance(result, LocalDataSourceDbSyncResult)
        assert result.scanned_count == 2
        assert result.upserted_count == 2
        assert result.open_count == 1
        assert result.closed_count == 1
        assert client.calls == [("hospitals", None, None)]

        open_places = await session.run_sync(
            lambda db: list(iter_open_place_records(db, service_slugs=("hospitals",)))
        )
        closed_places = await session.run_sync(
            lambda db: list(iter_closed_place_records(db, service_slugs=("hospitals",)))
        )
        sync_log = await session.get(
            BatchSyncLog,
            {"service_slug": "hospitals", "sync_kind": "localdata_full"},
        )
        assert sync_log is not None
        assert sync_log.status == "success"
        assert sync_log.fetched_count == 2

    assert open_places[0].mng_no == "PHMA1"
    assert open_places[0].place_name == "포레스트병원"
    assert open_places[0].is_open is True
    assert closed_places[0].mng_no == "PHMA2"
    assert closed_places[0].is_open is False

    await engine.dispose()


def _license_csv(*rows: tuple[str, str, str]) -> str:
    return with_common_license_columns(
        "개방자치단체코드,관리번호,인허가일자,영업상태코드,영업상태명,사업장명\n"
        + "".join(f"{org},{number},2025-02-28,01,영업/정상,{name}\n" for org, number, name in rows)
    )


async def _source_session(tmp_path: Path) -> tuple[AsyncEngine, AsyncSession]:
    engine = create_async_engine(f"sqlite+aiosqlite:///{(tmp_path / 'mois.sqlite').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, AsyncSession(engine)


async def _stored_names(session: AsyncSession) -> list[str | None]:
    return await session.run_sync(
        lambda db: [place.place_name for place in iter_place_records(db)]
    )


@pytest.mark.parametrize("batch_size", [1, 10])
async def test_sync_fails_when_rows_share_a_key_and_keeps_previous_rows(
    tmp_path: Path, batch_size: int
) -> None:
    client = FakeLocalDataFileClient({"hospitals": _license_csv(("3000000", "A1", "처음"))})
    engine, session = await _source_session(tmp_path)
    async with session:
        await sync_localdata_source_db(session, client, service_slugs=("hospitals",))

        client.rows["hospitals"] = _license_csv(
            ("3000000", "A1", "앞"), ("4000000", "A1", "다른 기관"), ("3000000", "A1", "뒤")
        )
        with pytest.raises(MoisDuplicateRowError) as caught:
            await sync_localdata_source_db(
                session, client, service_slugs=("hospitals",), batch_size=batch_size
            )
        assert (caught.value.scanned_count, caught.value.distinct_count) == (3, 2)
        assert await _stored_names(session) == ["처음"]
        log = await session.get(
            BatchSyncLog, {"service_slug": "hospitals", "sync_kind": "localdata_full"}
        )
        assert log is not None
        assert log.status == "failed"
        assert log.last_success_at is not None

        counted = await sync_localdata_source_db(
            session,
            client,
            service_slugs=("hospitals",),
            batch_size=batch_size,
            on_duplicate="count",
        )
        assert (counted.scanned_count, counted.duplicate_count) == (3, 1)
        assert await _stored_names(session) == ["뒤", "다른 기관"]
    await engine.dispose()


async def test_nationwide_sync_removes_rows_missing_from_the_file(tmp_path: Path) -> None:
    client = FakeLocalDataFileClient(
        {
            "hospitals": _license_csv(("3000000", "A1", "옛 기관"), ("3000000", "A2", "그대로")),
            "clinics": _license_csv(("3000000", "A1", "다른 업종")),
        }
    )
    engine, session = await _source_session(tmp_path)
    async with session:
        await sync_localdata_source_db(session, client, service_slugs=("hospitals", "clinics"))

        # 기관 코드가 3000000에서 5000000으로 개편된 파일. 옛 코드의 행이 함께 남으면 안 된다.
        client.rows["hospitals"] = _license_csv(
            ("5000000", "A1", "새 기관"), ("3000000", "A2", "그대로")
        )
        partial = await sync_localdata_source_db(
            session, client, service_slugs=("hospitals",), org_code="5000000"
        )
        assert partial.removed_count == 0
        assert len(await _stored_names(session)) == 4

        result = await sync_localdata_source_db(session, client, service_slugs=("hospitals",))
        assert result.removed_count == 1
        assert await _stored_names(session) == ["다른 업종", "새 기관", "그대로"]
        assert len((await session.scalars(select(PlaceDetail.place_id))).all()) == 3

        client.rows["hospitals"] = _license_csv()
        empty = await sync_localdata_source_db(session, client, service_slugs=("hospitals",))
        assert (empty.scanned_count, empty.removed_count) == (0, 0)
        assert len(await _stored_names(session)) == 3
    await engine.dispose()


@pytest.mark.parametrize("kept", [0, 5, 197])
async def test_truncated_nationwide_file_fails_and_keeps_previous_rows(
    tmp_path: Path, kept: int
) -> None:
    rows = [("3000000", f"A{number}", "이름") for number in range(200)]
    client = FakeLocalDataFileClient({"hospitals": _license_csv(*rows)})
    engine, session = await _source_session(tmp_path)
    async with session:
        await sync_localdata_source_db(session, client, service_slugs=("hospitals",))

        client.rows["hospitals"] = _license_csv(*rows[:kept])
        with pytest.raises(MoisRowCountDropError) as caught:
            await sync_localdata_source_db(session, client, service_slugs=("hospitals",))
        assert (caught.value.previous_count, caught.value.distinct_count) == (200, kept)
        assert len(await _stored_names(session)) == 200
        log = await session.get(
            BatchSyncLog, {"service_slug": "hospitals", "sync_kind": "localdata_full"}
        )
        assert log is not None
        assert log.status == "failed"

        # 기관 하나만 받은 파일은 전국 수와 견주지 않는다.
        await sync_localdata_source_db(
            session, client, service_slugs=("hospitals",), org_code="3000000"
        )
        # 두 행까지는 원천이 정정한 것으로 보고 지운다.
        client.rows["hospitals"] = _license_csv(*rows[:198])
        small = await sync_localdata_source_db(session, client, service_slugs=("hospitals",))
        assert small.removed_count == 2

        # 정말 줄어든 것을 확인했으면 받아들인다.
        client.rows["hospitals"] = _license_csv(*rows[:5])
        accepted = await sync_localdata_source_db(
            session, client, service_slugs=("hospitals",), max_shrink_ratio=1
        )
        assert accepted.removed_count == 193
        with pytest.raises(ValueError, match="max_shrink_ratio"):
            await sync_localdata_source_db(
                session, client, service_slugs=("hospitals",), max_shrink_ratio=2
            )
    await engine.dispose()


async def test_uncommitted_sync_leaves_the_rollback_to_the_caller(tmp_path: Path) -> None:
    rows = [("3000000", f"A{number}", "처음") for number in range(10)]
    client = FakeLocalDataFileClient({"hospitals": _license_csv(*rows)})
    engine, session = await _source_session(tmp_path)
    async with session:
        await sync_localdata_source_db(session, client, service_slugs=("hospitals",))
        client.rows["hospitals"] = _license_csv(("3000000", "A0", "나중"))
        with pytest.raises(MoisRowCountDropError):
            await sync_localdata_source_db(
                session, client, service_slugs=("hospitals",), commit=False
            )
        assert "나중" in await _stored_names(session)
        await session.rollback()
        assert await _stored_names(session) == ["처음"] * 10
    await engine.dispose()
