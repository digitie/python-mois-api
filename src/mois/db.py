"""SQLite/SpatiaLite 저장 모델과 변환 도우미."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import aclosing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal, cast
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    delete,
    func,
    select,
    text,
    tuple_,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from .convert import field_for_header
from .exceptions import MoisDuplicateRowError, MoisRowCountDropError, MoisStorageFormatError
from .models import KatecPoint, LocalDataRecord, StationCoordinates, Wgs84Point

PROMOTED_DATA_FIELDS = frozenset(
    {
        "MNG_NO",
        "OPN_ATMY_GRP_CD",
        "LCPMT_YMD",
        "LCPMT_RTRCN_YMD",
        "CLSBIZ_YMD",
        "SALS_STTS_CD",
        "SALS_STTS_NM",
        "DTL_SALS_STTS_CD",
        "DTL_SALS_STTS_NM",
        "BPLC_NM",
        "BZSTAT_SE_NM",
        "TELNO",
        "LCTN_ZIP",
        "LOTNO_ADDR",
        "LCTN_WHOL_ADDR",
        "LCTN",
        "ROAD_NM_ADDR",
        "ROAD_NM_WHOL_ADDR",
        "ROAD_NM_ZIP",
        "LCTN_AREA",
        "LAST_MDFCN_PNT",
        "DAT_UPDT_SE",
        "DAT_UPDT_PNT",
        "CRD_INFO_X",
        "CRD_INFO_Y",
        "WGS84_LAT",
        "WGS84_LON",
        "TCBIZ_BGNG_YMD",
        "TCBIZ_END_YMD",
        "ROBIZ_YMD",
        "MLT_UTZTN_BSNSSP_YN",
        "SNTTN_BZSTAT_NM",
        "FCLT_TOTAL_SCL",
        "WTRSPPL_FCLT_SE_NM",
        "CULTR_SPTS_TPBIZ_NM",
        "TPBIZ_SE_NM",
        "ANMLHSBNDR_TASK_SE_NM",
        "ENVRNMNT_TASK_SE_NM",
        "NTSL_MTH_NM",
        "DSGN_YMD",
        "BLDG_PSN_SE_NM",
        "BLDG_USG_NM",
        "GRND_NOFL",
        "UDGD_NOFL",
        "TOTAL_NOFL",
        "FCAR",
        "TOT_AR",
        "SCKBD_CNT",
        "BED_CNT",
        "HCWKR_CNT",
        "HSPTLZRM_CNT",
        "MDLCR_INST_BTP_NM",
        "MDEXM_SBJCT_CN_NM",
        "LEGAL_DONG_CD",
        "ADM_CD",
        "BJD_CD",
        "LAB_ROAD_NM_ADDR_EMD_CD",
        "RN_MGT_SN",
        "ROAD_NM_CD",
        "LAB_ROAD_NM_ADDR_CD",
        "BD_MGT_SN",
        "BD_MNG_NO",
        "BLD_MNG_NO",
        "BUILDING_MANAGEMENT_NO",
        "ROAD_NM_EMD_NO",
    }
)
COMMON_DATA_FIELDS = PROMOTED_DATA_FIELDS

LEGAL_DONG_FIELD_CANDIDATES = (
    "LEGAL_DONG_CD",
    "ADM_CD",
    "BJD_CD",
    "LAB_ROAD_NM_ADDR_EMD_CD",
)
ROAD_NAME_CODE_FIELD_CANDIDATES = (
    "RN_MGT_SN",
    "ROAD_NM_CD",
    "LAB_ROAD_NM_ADDR_CD",
)
BUILDING_MANAGEMENT_FIELD_CANDIDATES = (
    "BD_MGT_SN",
    "BD_MNG_NO",
    "BLD_MNG_NO",
    "BUILDING_MANAGEMENT_NO",
)
SUBTYPE_FIELD_CANDIDATES = (
    "BZSTAT_SE_NM",
    "SNTTN_BZSTAT_NM",
    "CULTR_SPTS_TPBIZ_NM",
    "TPBIZ_SE_NM",
    "ANMLHSBNDR_TASK_SE_NM",
    "ENVRNMNT_TASK_SE_NM",
    "MDLCR_INST_BTP_NM",
)
SPATIALITE_GEOMETRY_COLUMN = "geom"
PLACE_ID_NAMESPACE = uuid.UUID("147a7b36-e10a-4a4a-9487-c24fc397605f")


class Base(DeclarativeBase):
    """SQLAlchemy 2 Declarative Base."""


class PlaceRecord(BaseModel):
    """인허가 원천 레코드를 DB 적재용으로 정규화한 Pydantic 모델."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    service_slug: str
    mng_no: str | None = None
    category: str | None = None
    title: str | None = None
    domain_category: str | None = None
    opn_authority_code: str | None = None
    place_name: str | None = None
    status_code: str | None = None
    status_name: str | None = None
    detail_status_code: str | None = None
    detail_status_name: str | None = None
    is_open: bool | None = None
    license_date: date | None = None
    license_cancelled_date: date | None = None
    closed_date: date | None = None
    temporary_business_start_date: date | None = None
    temporary_business_end_date: date | None = None
    reopen_date: date | None = None
    data_update_type: str | None = None
    telno: str | None = None
    road_address: str | None = None
    lot_address: str | None = None
    road_zip: str | None = None
    lot_zip: str | None = None
    business_type_name: str | None = None
    subtype_name: str | None = None
    multi_use_business_place_yn: str | None = None
    sanitation_business_status_name: str | None = None
    facility_total_scale: str | None = None
    water_supply_facility_type_name: str | None = None
    culture_sports_business_type_name: str | None = None
    sales_method_name: str | None = None
    designation_date: date | None = None
    building_ownership_type_name: str | None = None
    building_usage_name: str | None = None
    ground_floor_count: int | None = None
    underground_floor_count: int | None = None
    total_floor_count: int | None = None
    facility_area: float | None = None
    total_area: float | None = None
    sickbed_count: int | None = None
    bed_count: int | None = None
    healthcare_worker_count: int | None = None
    hospital_room_count: int | None = None
    medical_institution_type_name: str | None = None
    medical_subject_names: str | None = None
    legal_dong_code: str | None = None
    road_name_code: str | None = None
    building_management_number: str | None = None
    road_name_emd_no: str | None = None
    source_x: float | None = None
    source_y: float | None = None
    lon: float | None = None
    lat: float | None = None
    data_updated_at: datetime | None = None
    source_modified_at: datetime | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    raw: dict[str, str] = Field(default_factory=dict)

    @field_validator("*", mode="before")
    @classmethod
    def _blank_string_to_none(cls, value: object) -> object:
        if isinstance(value, str):
            stripped = value.strip()
            return stripped or None
        return value

    @classmethod
    def from_local_data_record(
        cls,
        record: LocalDataRecord,
        *,
        domain_category: str | None = None,
        service_slug: str | None = None,
    ) -> PlaceRecord:
        """`LocalDataRecord`에서 공통 검색/연계 필드를 추출합니다."""

        data = dict(record.data)
        category = record.category
        title = record.title
        name = _text(data, "BPLC_NM") or record.business_name
        coords = record.coordinates
        resolved_slug = (service_slug or record.service_slug or "").strip() or "unknown"
        return cls(
            service_slug=resolved_slug,
            mng_no=_record_management_key(record),
            category=category,
            title=title,
            domain_category=domain_category or infer_domain_category(category, title),
            opn_authority_code=_text(data, "OPN_ATMY_GRP_CD"),
            place_name=name,
            status_code=record.business_status_code,
            status_name=record.business_status_name,
            detail_status_code=_text(data, "DTL_SALS_STTS_CD"),
            detail_status_name=_text(data, "DTL_SALS_STTS_NM"),
            is_open=record.is_open,
            license_date=record.license_date,
            license_cancelled_date=_date_value(data.get("LCPMT_RTRCN_YMD")),
            closed_date=_date_value(data.get("CLSBIZ_YMD")),
            temporary_business_start_date=_date_value(data.get("TCBIZ_BGNG_YMD")),
            temporary_business_end_date=_date_value(data.get("TCBIZ_END_YMD")),
            reopen_date=_date_value(data.get("ROBIZ_YMD")),
            data_update_type=_text(data, "DAT_UPDT_SE"),
            telno=_text(data, "TELNO"),
            road_address=_first_text(data, "ROAD_NM_ADDR", "ROAD_NM_WHOL_ADDR"),
            lot_address=_first_text(data, "LOTNO_ADDR", "LCTN_WHOL_ADDR", "LCTN"),
            road_zip=_text(data, "ROAD_NM_ZIP"),
            lot_zip=_text(data, "LCTN_ZIP"),
            business_type_name=_text(data, "BZSTAT_SE_NM"),
            subtype_name=_first_text(data, *SUBTYPE_FIELD_CANDIDATES),
            multi_use_business_place_yn=_text(data, "MLT_UTZTN_BSNSSP_YN"),
            sanitation_business_status_name=_text(data, "SNTTN_BZSTAT_NM"),
            facility_total_scale=_text(data, "FCLT_TOTAL_SCL"),
            water_supply_facility_type_name=_text(data, "WTRSPPL_FCLT_SE_NM"),
            culture_sports_business_type_name=_text(data, "CULTR_SPTS_TPBIZ_NM"),
            sales_method_name=_text(data, "NTSL_MTH_NM"),
            designation_date=_date_value(data.get("DSGN_YMD")),
            building_ownership_type_name=_text(data, "BLDG_PSN_SE_NM"),
            building_usage_name=_text(data, "BLDG_USG_NM"),
            ground_floor_count=_int_value(data.get("GRND_NOFL")),
            underground_floor_count=_int_value(data.get("UDGD_NOFL")),
            total_floor_count=_int_value(data.get("TOTAL_NOFL")),
            facility_area=_float_value(data.get("FCAR")),
            total_area=_float_value(data.get("TOT_AR") or data.get("LCTN_AREA")),
            sickbed_count=_int_value(data.get("SCKBD_CNT")),
            bed_count=_int_value(data.get("BED_CNT")),
            healthcare_worker_count=_int_value(data.get("HCWKR_CNT")),
            hospital_room_count=_int_value(data.get("HSPTLZRM_CNT")),
            medical_institution_type_name=_text(data, "MDLCR_INST_BTP_NM"),
            medical_subject_names=_text(data, "MDEXM_SBJCT_CN_NM"),
            legal_dong_code=_first_text(data, *LEGAL_DONG_FIELD_CANDIDATES),
            road_name_code=_first_text(data, *ROAD_NAME_CODE_FIELD_CANDIDATES),
            building_management_number=_first_text(data, *BUILDING_MANAGEMENT_FIELD_CANDIDATES),
            road_name_emd_no=_text(data, "ROAD_NM_EMD_NO"),
            source_x=coords.x if coords else None,
            source_y=coords.y if coords else None,
            lat=coords.lat if coords else _float_value(data.get("WGS84_LAT")),
            lon=coords.lon if coords else _float_value(data.get("WGS84_LON")),
            data_updated_at=record.updated_at,
            source_modified_at=record.modified_at,
            data=data,
            raw=dict(record.raw),
        )

    @property
    def point_wkt(self) -> str | None:
        """WGS84 좌표가 있으면 WKT Point 문자열을 반환합니다."""

        if self.wgs84_point is None:
            return None
        return self.wgs84_point.to_wkt()

    @property
    def katec_x(self) -> float | None:
        """호환성을 위한 원본 KATEC X 좌표 별칭."""

        return self.source_x

    @property
    def katec_y(self) -> float | None:
        """호환성을 위한 원본 KATEC Y 좌표 별칭."""

        return self.source_y

    @property
    def katec_point(self) -> KatecPoint | None:
        """원본 EPSG:5174 `(x, y)` 좌표 값 객체."""

        if self.source_x is None or self.source_y is None:
            return None
        return KatecPoint(self.source_x, self.source_y)

    @property
    def wgs84_point(self) -> Wgs84Point | None:
        """WGS84 `(lat, lon)` 좌표 값 객체."""

        if self.lat is None or self.lon is None:
            return None
        return Wgs84Point(lat=self.lat, lon=self.lon)

    @property
    def station_coordinates(self) -> StationCoordinates | None:
        """KATEC와 WGS84를 함께 담은 좌표 값 객체."""

        if self.katec_point is None or self.wgs84_point is None:
            return None
        return StationCoordinates.from_points(self.katec_point, self.wgs84_point)

    def json_data(self) -> dict[str, Any]:
        """SQLite JSON 저장에 사용할 `data`를 JSON 호환 타입으로 변환합니다."""

        dumped = self.model_dump(mode="json")
        return cast(dict[str, Any], dumped["data"])

    def json_raw(self) -> dict[str, str]:
        """SQLite JSON 저장에 사용할 비승격 원본 행을 반환합니다."""

        dumped = self.model_dump(mode="json")
        raw = cast(dict[str, str], dumped["raw"])
        return {
            key: value
            for key, value in raw.items()
            if field_for_header(key) not in PROMOTED_DATA_FIELDS and value
        }

    def specific_data(self) -> dict[str, Any]:
        """마스터 테이블에 분리한 공통 필드를 제외한 업종별 필드를 반환합니다."""

        return {
            key: value
            for key, value in self.json_data().items()
            if key not in COMMON_DATA_FIELDS and value is not None
        }


class PlaceMaster(Base):
    """공간 검색과 공통 필터링을 담당하는 인허가 마스터 테이블."""

    __tablename__ = "mois_place_master"
    __table_args__ = (
        # 관리번호는 기관(개방자치단체) 안에서만 고유한 업종이 많다. 기관 코드가 없으면 서로 덮는다.
        UniqueConstraint(
            "service_slug", "mng_no", "opn_authority_code", name="uq_mois_place_master_source"
        ),
        Index("ix_mois_place_master_status", "service_slug", "status_code"),
        Index("ix_mois_place_master_detail_status", "service_slug", "detail_status_code"),
        Index("ix_mois_place_master_detail_status_lookup", "detail_status_code", "updated_at"),
        Index("ix_mois_place_master_data_update_type", "data_update_type"),
        Index("ix_mois_place_master_authority", "opn_authority_code"),
        Index("ix_mois_place_master_category", "category"),
        Index("ix_mois_place_master_category_open", "category", "is_open"),
        Index("ix_mois_place_master_is_open", "is_open"),
        Index("ix_mois_place_master_legal_dong", "legal_dong_code"),
        Index("ix_mois_place_master_road_name", "road_name_code"),
        Index("ix_mois_place_master_lat_lon", "lat", "lon"),
        Index("ix_mois_place_master_subtype", "service_slug", "subtype_name"),
        Index("ix_mois_place_master_business_type", "business_type_name"),
        Index("ix_mois_place_master_sales_method", "sales_method_name"),
        Index("ix_mois_place_master_updated", "updated_at"),
    )

    place_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid.uuid4,
    )
    service_slug: Mapped[str] = mapped_column(String(120), nullable=False)
    mng_no: Mapped[str] = mapped_column(String(120), nullable=False)
    category: Mapped[str | None] = mapped_column(String(80))
    title: Mapped[str | None] = mapped_column(String(160))
    domain_category: Mapped[str | None] = mapped_column(String(80))
    # 구분값의 일부라 NULL 대신 빈 문자열로 둔다(SQLite는 NULL끼리 다른 값으로 본다).
    opn_authority_code: Mapped[str] = mapped_column(
        String(20), nullable=False, default="", server_default=text("''")
    )
    place_name: Mapped[str | None] = mapped_column(String(300))
    status_code: Mapped[str | None] = mapped_column(String(20))
    status_name: Mapped[str | None] = mapped_column(String(80))
    detail_status_code: Mapped[str | None] = mapped_column(String(20))
    detail_status_name: Mapped[str | None] = mapped_column(String(120))
    is_open: Mapped[bool | None] = mapped_column(Boolean)
    license_date: Mapped[date | None] = mapped_column(Date)
    license_cancelled_date: Mapped[date | None] = mapped_column(Date)
    closed_date: Mapped[date | None] = mapped_column(Date)
    temporary_business_start_date: Mapped[date | None] = mapped_column(Date)
    temporary_business_end_date: Mapped[date | None] = mapped_column(Date)
    reopen_date: Mapped[date | None] = mapped_column(Date)
    data_update_type: Mapped[str | None] = mapped_column(String(10))
    telno: Mapped[str | None] = mapped_column(String(40))
    road_address: Mapped[str | None] = mapped_column(Text)
    lot_address: Mapped[str | None] = mapped_column(Text)
    road_zip: Mapped[str | None] = mapped_column(String(10))
    lot_zip: Mapped[str | None] = mapped_column(String(10))
    business_type_name: Mapped[str | None] = mapped_column(String(120))
    subtype_name: Mapped[str | None] = mapped_column(String(160))
    multi_use_business_place_yn: Mapped[str | None] = mapped_column(String(1))
    sanitation_business_status_name: Mapped[str | None] = mapped_column(String(120))
    facility_total_scale: Mapped[str | None] = mapped_column(String(80))
    water_supply_facility_type_name: Mapped[str | None] = mapped_column(String(200))
    culture_sports_business_type_name: Mapped[str | None] = mapped_column(String(160))
    sales_method_name: Mapped[str | None] = mapped_column(String(300))
    designation_date: Mapped[date | None] = mapped_column(Date)
    building_ownership_type_name: Mapped[str | None] = mapped_column(String(80))
    building_usage_name: Mapped[str | None] = mapped_column(String(160))
    ground_floor_count: Mapped[int | None] = mapped_column(Integer)
    underground_floor_count: Mapped[int | None] = mapped_column(Integer)
    total_floor_count: Mapped[int | None] = mapped_column(Integer)
    facility_area: Mapped[float | None]
    total_area: Mapped[float | None]
    sickbed_count: Mapped[int | None] = mapped_column(Integer)
    bed_count: Mapped[int | None] = mapped_column(Integer)
    healthcare_worker_count: Mapped[int | None] = mapped_column(Integer)
    hospital_room_count: Mapped[int | None] = mapped_column(Integer)
    medical_institution_type_name: Mapped[str | None] = mapped_column(String(120))
    medical_subject_names: Mapped[str | None] = mapped_column(Text)
    legal_dong_code: Mapped[str | None] = mapped_column(String(10))
    road_name_code: Mapped[str | None] = mapped_column(String(20))
    building_management_number: Mapped[str | None] = mapped_column(String(30))
    road_name_emd_no: Mapped[str | None] = mapped_column(String(10))
    source_x: Mapped[float | None]
    source_y: Mapped[float | None]
    lon: Mapped[float | None]
    lat: Mapped[float | None]
    geom_wkt: Mapped[str | None] = mapped_column(Text)
    data_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_modified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 이 행을 마지막으로 쓴 전체 동기화의 식별자. 덮인 행을 세고 파일에서 사라진 행을 찾는 데 쓴다.
    last_sync_id: Mapped[str | None] = mapped_column(String(32))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class PlaceDetail(Base):
    """업종별 특수 필드와 원본 payload를 SQLite JSON으로 보관하는 상세 테이블."""

    __tablename__ = "mois_place_detail"

    place_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("mois_place_master.place_id", ondelete="CASCADE"),
        primary_key=True,
    )
    specific_data: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    raw_data: Mapped[dict[str, str]] = mapped_column(JSON, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class PlaceServiceSummary(Base):
    """DB 브라우저 서비스 목록용 집계 캐시 테이블."""

    __tablename__ = "mois_place_service_summary"

    service_slug: Mapped[str] = mapped_column(String(120), primary_key=True)
    category: Mapped[str | None] = mapped_column(String(80))
    title: Mapped[str | None] = mapped_column(String(160))
    domain_category: Mapped[str | None] = mapped_column(String(80))
    total_count: Mapped[int] = mapped_column(Integer, nullable=False)
    open_count: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class PlaceCategorySummary(Base):
    """DB 브라우저 분류별 건수 집계 캐시 테이블."""

    __tablename__ = "mois_place_category_summary"

    category: Mapped[str] = mapped_column(String(80), primary_key=True)
    total_count: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class PlaceStatsSummary(Base):
    """DB 브라우저 전체 통계 집계 캐시 테이블."""

    __tablename__ = "mois_place_stats_summary"

    key: Mapped[str] = mapped_column(String(80), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class BatchSyncLog(Base):
    """증분/파일 동기화 실행 상태를 저장하는 로그 테이블."""

    __tablename__ = "mois_batch_sync_log"

    service_slug: Mapped[str] = mapped_column(String(120), primary_key=True)
    sync_kind: Mapped[str] = mapped_column(String(40), primary_key=True)
    condition_field: Mapped[str | None] = mapped_column(String(80))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_page_no: Mapped[int | None] = mapped_column(Integer)
    fetched_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    error_message: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


@dataclass(frozen=True)
class LocalDataSourceDbSyncResult:
    """Result summary for a localdata source DB refresh."""

    service_slugs: tuple[str, ...]
    sync_kind: str
    scanned_count: int
    upserted_count: int
    open_count: int
    closed_count: int
    unknown_status_count: int
    duplicate_count: int = 0
    """같은 구분값이 다시 나와 앞 행을 덮은 행 수. `on_duplicate="count"`가 아니면 늘 0이다."""
    removed_count: int = 0
    """전국 파일에서 사라져 지운 행 수(`org_code`를 준 동기화에서는 지우지 않는다)."""


def infer_domain_category(category: str | None, title: str | None = None) -> str | None:
    """인허가 분류와 업종명으로 여행/상권 분석용 도메인을 추정합니다."""

    text_value = f"{category or ''} {title or ''}"
    if any(word in text_value for word in ("음식", "식품", "제과", "급식", "주점")):
        return "식음료"
    if any(word in text_value for word in ("숙박", "민박", "펜션", "야영", "관광숙박")):
        return "숙박/체류"
    if any(word in text_value for word in ("병원", "약국", "의료", "안전상비", "응급")):
        return "안전/보건"
    if any(word in text_value for word in ("공연", "관광", "영화", "게임", "체육", "박물관")):
        return "문화/여가"
    if category == "생활":
        return "생활편의/상권"
    if category == "자원환경":
        return "환경/안전"
    if category == "동물":
        return "반려/동물"
    return category


def record_to_place_record(
    record: LocalDataRecord,
    *,
    domain_category: str | None = None,
) -> PlaceRecord:
    """`LocalDataRecord`를 DB 적재용 Pydantic 모델로 변환합니다."""

    return PlaceRecord.from_local_data_record(record, domain_category=domain_category)


def place_master_values(
    place: PlaceRecord,
    *,
    place_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """`mois_place_master` UPSERT에 사용할 값을 만듭니다."""

    if not place.mng_no:
        raise ValueError("mng_no is required for database upsert")
    values: dict[str, Any] = {
        "service_slug": place.service_slug,
        "mng_no": place.mng_no,
        "category": place.category,
        "title": place.title,
        "domain_category": place.domain_category,
        "opn_authority_code": place.opn_authority_code or "",
        "place_name": place.place_name,
        "status_code": place.status_code,
        "status_name": place.status_name,
        "detail_status_code": place.detail_status_code,
        "detail_status_name": place.detail_status_name,
        "is_open": place.is_open,
        "license_date": place.license_date,
        "license_cancelled_date": place.license_cancelled_date,
        "closed_date": place.closed_date,
        "temporary_business_start_date": place.temporary_business_start_date,
        "temporary_business_end_date": place.temporary_business_end_date,
        "reopen_date": place.reopen_date,
        "data_update_type": place.data_update_type,
        "telno": place.telno,
        "road_address": place.road_address,
        "lot_address": place.lot_address,
        "road_zip": place.road_zip,
        "lot_zip": place.lot_zip,
        "business_type_name": place.business_type_name,
        "subtype_name": place.subtype_name,
        "multi_use_business_place_yn": place.multi_use_business_place_yn,
        "sanitation_business_status_name": place.sanitation_business_status_name,
        "facility_total_scale": place.facility_total_scale,
        "water_supply_facility_type_name": place.water_supply_facility_type_name,
        "culture_sports_business_type_name": place.culture_sports_business_type_name,
        "sales_method_name": place.sales_method_name,
        "designation_date": place.designation_date,
        "building_ownership_type_name": place.building_ownership_type_name,
        "building_usage_name": place.building_usage_name,
        "ground_floor_count": place.ground_floor_count,
        "underground_floor_count": place.underground_floor_count,
        "total_floor_count": place.total_floor_count,
        "facility_area": place.facility_area,
        "total_area": place.total_area,
        "sickbed_count": place.sickbed_count,
        "bed_count": place.bed_count,
        "healthcare_worker_count": place.healthcare_worker_count,
        "hospital_room_count": place.hospital_room_count,
        "medical_institution_type_name": place.medical_institution_type_name,
        "medical_subject_names": place.medical_subject_names,
        "legal_dong_code": place.legal_dong_code,
        "road_name_code": place.road_name_code,
        "building_management_number": place.building_management_number,
        "road_name_emd_no": place.road_name_emd_no,
        "source_x": place.source_x,
        "source_y": place.source_y,
        "lat": place.lat,
        "lon": place.lon,
        "geom_wkt": place.point_wkt,
        "data_updated_at": place.data_updated_at,
        "source_modified_at": place.source_modified_at,
    }
    if place_id is not None:
        values["place_id"] = place_id
    return values


def place_detail_values(place: PlaceRecord, place_id: uuid.UUID) -> dict[str, Any]:
    """`mois_place_detail` UPSERT에 사용할 값을 만듭니다."""

    return {
        "place_id": place_id,
        "specific_data": place.specific_data(),
        "raw_data": place.json_raw(),
    }


def build_place_models(
    place: PlaceRecord,
    *,
    place_id: uuid.UUID | None = None,
) -> tuple[PlaceMaster, PlaceDetail]:
    """DB 세션에 직접 add할 수 있는 ORM 객체 쌍을 만듭니다."""

    actual_place_id = place_id or uuid.uuid4()
    master = PlaceMaster(**place_master_values(place, place_id=actual_place_id))
    detail = PlaceDetail(**place_detail_values(place, actual_place_id))
    return master, detail


MAX_SHRINK_RATIO = 0.01
"""전국 파일이 한 번에 줄어도 되는 비율. 폐업한 행도 남아 정상이면 거의 줄지 않는다."""

_MIN_ALLOWED_DROP = 2
"""행이 몇십 개뿐인 업종에서 원천이 한두 행을 정정한 것까지 막지 않기 위한 최소 허용치."""


async def sync_localdata_source_db(
    session: AsyncSession,
    client: Any,
    *,
    service_slugs: Iterable[str],
    org_code: str | None = None,
    encoding: str | None = None,
    batch_size: int = 1000,
    sync_kind: str = "localdata_full",
    commit: bool = True,
    on_duplicate: Literal["raise", "count"] = "raise",
    max_shrink_ratio: float = MAX_SHRINK_RATIO,
) -> LocalDataSourceDbSyncResult:
    """Refresh the MOIS source DB from `LocalDataFileClient` public iterators.

    The source DB keeps open, closed, and cancelled localdata rows. Downstream
    feature libraries can query only the open rows or explicitly inspect closed
    rows through `iter_closed_place_records()`.

    읽은 행 수와 저장된 고유 행 수가 다르면(같은 `(업종, 기관 코드, 관리번호)`가 두 번 나옴)
    기본값은 `MoisDuplicateRowError`다. `on_duplicate="count"`면 뒤 행을
    남기고 `duplicate_count`로 센다.

    `org_code` 없이 받은 전국 파일에 더는 없는 행은 지운다. 폐업한 곳은 파일에 상태로 남으므로
    지워지지 않는다. 고유 행 수가 직전에 저장한 수보다 `max_shrink_ratio`(기본 1%, 최소 2행)를 넘게
    줄면 잘린 파일로 보고 `MoisRowCountDropError`다. 정말 줄어든 것을 확인했으면
    `max_shrink_ratio=1`로 다시 부른다. 처음 받는 업종은 견줄 행이 없어 이 검사를 받지 않는다.

    두 오류가 나면 `commit=True`일 때는 그 업종의 변경을 되돌리고 직전 행을 남기며 실패를 기록한다.
    `commit=False`일 때는 되돌리지 않는다. 호출자가 transaction을 rollback해야 한다.
    """

    slugs = tuple(str(slug).strip() for slug in service_slugs if str(slug).strip())
    if not slugs:
        raise ValueError("service_slugs must contain at least one slug")
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    if on_duplicate not in ("raise", "count"):
        raise ValueError("on_duplicate must be 'raise' or 'count'")
    if not 0 <= max_shrink_ratio <= 1:
        raise ValueError("max_shrink_ratio must be between 0 and 1")

    scanned_count = 0
    upserted_count = 0
    open_count = 0
    closed_count = 0
    unknown_status_count = 0
    duplicate_count = 0
    removed_count = 0

    for slug in slugs:
        slug_scanned = 0
        sync_id = uuid.uuid4().hex
        previous_count = await session.run_sync(_count_rows, slug)
        async with aclosing(client.iter(slug, org_code=org_code, encoding=encoding)) as iterator:
            async for batch in _async_batches(iterator, batch_size):
                slug_scanned += len(batch)
                scanned_count += len(batch)
                for record in batch:
                    if record.is_open is True:
                        open_count += 1
                    elif record.is_open is False:
                        closed_count += 1
                    else:
                        unknown_status_count += 1
                written_ids = await session.run_sync(bulk_upsert_places, batch, sync_id=sync_id)
                upserted_count += len(written_ids)
        distinct_count = await session.run_sync(_count_rows, slug, sync_id)
        slug_duplicates = slug_scanned - distinct_count
        allowed_drop = max(_MIN_ALLOWED_DROP, int(previous_count * max_shrink_ratio))
        error: MoisDuplicateRowError | MoisRowCountDropError | None = None
        if slug_duplicates and on_duplicate == "raise":
            error = MoisDuplicateRowError(
                slug, scanned_count=slug_scanned, distinct_count=distinct_count
            )
        elif org_code is None and previous_count - distinct_count > allowed_drop:
            error = MoisRowCountDropError(
                slug, previous_count=previous_count, distinct_count=distinct_count
            )
        if error is not None:
            if commit:
                await session.rollback()
                await session.run_sync(
                    _upsert_sync_log,
                    service_slug=slug,
                    sync_kind=sync_kind,
                    fetched_count=slug_scanned,
                    status="failed",
                    error_message=str(error),
                )
                await session.commit()
            raise error
        duplicate_count += slug_duplicates
        if org_code is None and distinct_count:
            removed_count += await session.run_sync(_delete_unsynced_rows, slug, sync_id)
        await session.run_sync(
            _upsert_sync_log,
            service_slug=slug,
            sync_kind=sync_kind,
            fetched_count=slug_scanned,
            status="success",
        )
        if commit:
            await session.commit()

    return LocalDataSourceDbSyncResult(
        service_slugs=slugs,
        sync_kind=sync_kind,
        scanned_count=scanned_count,
        upserted_count=upserted_count,
        open_count=open_count,
        closed_count=closed_count,
        unknown_status_count=unknown_status_count,
        duplicate_count=duplicate_count,
        removed_count=removed_count,
    )


def _count_rows(session: Session, service_slug: str, sync_id: str | None = None) -> int:
    """업종의 저장된 행 수. `sync_id`를 주면 그 동기화가 쓴 행만 센다."""

    statement = (
        select(func.count())
        .select_from(PlaceMaster)
        .where(PlaceMaster.service_slug == service_slug)
    )
    if sync_id is not None:
        statement = statement.where(PlaceMaster.last_sync_id == sync_id)
    return int(session.scalar(statement) or 0)


def _delete_unsynced_rows(session: Session, service_slug: str, sync_id: str) -> int:
    """이번 전국 파일에 없던 행을 지운다. foreign key 설정에 기대지 않고 상세부터 지운다."""

    unsynced = (
        PlaceMaster.service_slug == service_slug,
        PlaceMaster.last_sync_id.is_distinct_from(sync_id),
    )
    session.execute(
        delete(PlaceDetail)
        .where(PlaceDetail.place_id.in_(select(PlaceMaster.place_id).where(*unsynced)))
        .execution_options(synchronize_session=False)
    )
    result = session.execute(
        delete(PlaceMaster).where(*unsynced).execution_options(synchronize_session=False)
    )
    return int(cast(Any, result).rowcount)


def iter_place_records(
    session: Session,
    *,
    service_slugs: Iterable[str] | None = None,
    is_open: bool | None = None,
    batch_size: int = 1000,
) -> Iterator[PlaceRecord]:
    """Stream `PlaceRecord` rows from the MOIS source DB."""

    if batch_size <= 0:
        raise ValueError("batch_size must be positive")

    slugs = (
        tuple(str(slug).strip() for slug in service_slugs if str(slug).strip())
        if service_slugs is not None
        else ()
    )
    if service_slugs is not None and not slugs:
        return

    statement = (
        select(PlaceMaster, PlaceDetail)
        .join(PlaceDetail, PlaceDetail.place_id == PlaceMaster.place_id, isouter=True)
        .order_by(PlaceMaster.service_slug, PlaceMaster.mng_no, PlaceMaster.opn_authority_code)
    )
    if slugs:
        statement = statement.where(PlaceMaster.service_slug.in_(slugs))
    if is_open is not None:
        statement = statement.where(PlaceMaster.is_open.is_(is_open))

    for master, detail in session.execute(statement).yield_per(batch_size):
        yield place_record_from_models(master, detail)


def iter_open_place_records(
    session: Session,
    *,
    service_slugs: Iterable[str] | None = None,
    batch_size: int = 1000,
) -> Iterator[PlaceRecord]:
    """Stream open/active license rows from the MOIS source DB."""

    yield from iter_place_records(
        session,
        service_slugs=service_slugs,
        is_open=True,
        batch_size=batch_size,
    )


def iter_closed_place_records(
    session: Session,
    *,
    service_slugs: Iterable[str] | None = None,
    batch_size: int = 1000,
) -> Iterator[PlaceRecord]:
    """Stream closed/cancelled license rows from the MOIS source DB."""

    yield from iter_place_records(
        session,
        service_slugs=service_slugs,
        is_open=False,
        batch_size=batch_size,
    )


_PLACE_RECORD_MASTER_FIELDS = tuple(
    field_name
    for field_name in PlaceRecord.model_fields
    if field_name not in {"data", "raw"} and hasattr(PlaceMaster, field_name)
)

_MASTER_FIELD_TO_PROMOTED_DATA_KEY: dict[str, str] = {
    "mng_no": "MNG_NO",
    "opn_authority_code": "OPN_ATMY_GRP_CD",
    "place_name": "BPLC_NM",
    "status_code": "SALS_STTS_CD",
    "status_name": "SALS_STTS_NM",
    "detail_status_code": "DTL_SALS_STTS_CD",
    "detail_status_name": "DTL_SALS_STTS_NM",
    "license_date": "LCPMT_YMD",
    "license_cancelled_date": "LCPMT_RTRCN_YMD",
    "closed_date": "CLSBIZ_YMD",
    "temporary_business_start_date": "TCBIZ_BGNG_YMD",
    "temporary_business_end_date": "TCBIZ_END_YMD",
    "reopen_date": "ROBIZ_YMD",
    "data_update_type": "DAT_UPDT_SE",
    "telno": "TELNO",
    "road_address": "ROAD_NM_ADDR",
    "lot_address": "LOTNO_ADDR",
    "road_zip": "ROAD_NM_ZIP",
    "lot_zip": "LCTN_ZIP",
    "business_type_name": "BZSTAT_SE_NM",
    "multi_use_business_place_yn": "MLT_UTZTN_BSNSSP_YN",
    "sanitation_business_status_name": "SNTTN_BZSTAT_NM",
    "facility_total_scale": "FCLT_TOTAL_SCL",
    "water_supply_facility_type_name": "WTRSPPL_FCLT_SE_NM",
    "culture_sports_business_type_name": "CULTR_SPTS_TPBIZ_NM",
    "sales_method_name": "NTSL_MTH_NM",
    "designation_date": "DSGN_YMD",
    "building_ownership_type_name": "BLDG_PSN_SE_NM",
    "building_usage_name": "BLDG_USG_NM",
    "ground_floor_count": "GRND_NOFL",
    "underground_floor_count": "UDGD_NOFL",
    "total_floor_count": "TOTAL_NOFL",
    "facility_area": "FCAR",
    "total_area": "TOT_AR",
    "sickbed_count": "SCKBD_CNT",
    "bed_count": "BED_CNT",
    "healthcare_worker_count": "HCWKR_CNT",
    "hospital_room_count": "HSPTLZRM_CNT",
    "medical_institution_type_name": "MDLCR_INST_BTP_NM",
    "medical_subject_names": "MDEXM_SBJCT_CN_NM",
    "legal_dong_code": "LEGAL_DONG_CD",
    "road_name_code": "RN_MGT_SN",
    "building_management_number": "BD_MGT_SN",
    "road_name_emd_no": "ROAD_NM_EMD_NO",
    "source_x": "CRD_INFO_X",
    "source_y": "CRD_INFO_Y",
    "lat": "WGS84_LAT",
    "lon": "WGS84_LON",
    "data_updated_at": "DAT_UPDT_PNT",
    "source_modified_at": "LAST_MDFCN_PNT",
}


def place_record_from_models(
    master: PlaceMaster,
    detail: PlaceDetail | None = None,
) -> PlaceRecord:
    """Convert ORM rows back to the stable public `PlaceRecord` model."""

    values: dict[str, Any] = {
        field_name: getattr(master, field_name) for field_name in _PLACE_RECORD_MASTER_FIELDS
    }
    values["opn_authority_code"] = master.opn_authority_code or None
    data = dict(detail.specific_data if detail is not None else {})
    for field_name, data_key in _MASTER_FIELD_TO_PROMOTED_DATA_KEY.items():
        value = values.get(field_name)
        if value is not None:
            data[data_key] = value
    values["data"] = data
    values["raw"] = dict(detail.raw_data if detail is not None else {})
    return PlaceRecord(**values)


def compact_json_dumps(value: Any) -> str:
    """SQLAlchemy SQLite JSON 저장에 사용할 공백 없는 JSON serializer."""

    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def create_sqlite_schema(engine: Engine, *, load_spatialite: bool = True) -> bool:
    """SQLite 테이블과 선택적 SpatiaLite geometry 컬럼/공간 인덱스를 생성합니다.

    반환값은 현재 연결에서 SpatiaLite 확장을 사용할 수 있는지 여부입니다. 확장을
    로드하지 못해도 `geom_wkt`, `lat`, `lon` 컬럼과 일반 인덱스는 그대로 동작합니다.

    기관 코드 없이 관리번호로만 행을 구분하던 옛 형식의 파일이면 `MoisStorageFormatError`입니다.
    옛 파일은 이미 행이 덮여 있어 옮겨도 빠진 행이 돌아오지 않습니다. 파일을 지우고 다시 받으세요.
    """

    if sqlite_storage_is_outdated(engine):
        raise MoisStorageFormatError

    spatialite_enabled = False
    with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            _set_sqlite_pragmas(connection)
        Base.metadata.create_all(connection)
        if engine.dialect.name == "sqlite":
            _ensure_sqlite_json_indexes(connection)
            _ensure_sqlite_search_table(connection)
            if load_spatialite:
                spatialite_enabled = load_spatialite_extension(connection)
                if spatialite_enabled:
                    _ensure_spatialite_geometry(connection)
    return spatialite_enabled


def sqlite_storage_is_outdated(engine: Engine) -> bool:
    """기관 코드 없이 관리번호로만 행을 구분하던 옛 형식의 저장 파일인지 봅니다."""

    if engine.dialect.name != "sqlite":
        return False
    table_name = PlaceMaster.__tablename__
    with engine.connect() as connection:
        # `last_sync_id`는 기관 코드를 넣은 고유 제약과 같은 판에서 생겼다.
        return _has_table(connection, table_name) and not _has_column(
            connection, table_name, "last_sync_id"
        )


def load_spatialite_extension(connection: Connection) -> bool:
    """SQLAlchemy SQLite 연결에 SpatiaLite 확장을 로드합니다."""

    raw = getattr(connection.connection, "driver_connection", None)
    if raw is None:
        raw = getattr(connection.connection, "connection", None)
    if raw is None:
        return False

    try:
        raw.enable_load_extension(True)
    except Exception:
        return False

    loaded = False
    for candidate in _spatialite_extension_candidates():
        try:
            raw.load_extension(candidate)
            loaded = True
            break
        except Exception:
            continue
    with contextlib.suppress(Exception):
        raw.enable_load_extension(False)
    if not loaded:
        return False
    with contextlib.suppress(Exception):
        if not _has_table(connection, "spatial_ref_sys"):
            connection.execute(text("SELECT InitSpatialMetaData(1)"))
    return True


def refresh_spatial_geometries(engine: Engine, *, batch_size: int = 100_000) -> None:
    """`lat`/`lon` 기준으로 SpatiaLite `geom` 컬럼을 배치 갱신합니다."""

    if batch_size <= 0:
        raise ValueError("batch_size must be positive")

    table_name = PlaceMaster.__tablename__
    with engine.connect() as connection:
        if not _has_column(connection, table_name, SPATIALITE_GEOMETRY_COLUMN):
            return
        if not load_spatialite_extension(connection):
            return
        row_bounds = connection.execute(
            text(
                f"""
                SELECT min(rowid), max(rowid)
                  FROM {table_name}
                 WHERE lat IS NOT NULL
                   AND lon IS NOT NULL
                   AND {SPATIALITE_GEOMETRY_COLUMN} IS NULL
                """
            )
        ).one()
        connection.commit()

        min_rowid = row_bounds[0]
        max_rowid = row_bounds[1]
        if min_rowid is None or max_rowid is None:
            return

        start = int(min_rowid)
        max_rowid = int(max_rowid)
        while start <= max_rowid:
            end = start + batch_size - 1
            with connection.begin():
                connection.execute(
                    text(
                        f"""
                        UPDATE {table_name}
                           SET {SPATIALITE_GEOMETRY_COLUMN} = MakePoint(lon,lat, 4326)
                         WHERE rowid BETWEEN :start AND :end
                           AND lat IS NOT NULL
                           AND lon IS NOT NULL
                           AND {SPATIALITE_GEOMETRY_COLUMN} IS NULL
                        """
                    ),
                    {"start": start, "end": end},
                )
            start = end + 1


def refresh_sqlite_derived_tables(engine: Engine, *, batch_size: int = 100_000) -> None:
    """DB 브라우저용 집계 캐시와 FTS 검색 테이블을 재생성합니다."""

    if batch_size <= 0:
        raise ValueError("batch_size must be positive")

    with engine.begin() as connection:
        if engine.dialect.name == "sqlite":
            _ensure_sqlite_search_table(connection)
        _refresh_sqlite_summary_tables(connection)

    with engine.connect() as connection:
        if engine.dialect.name != "sqlite" or not _has_table(connection, "mois_place_search"):
            return
        row_bounds = connection.execute(
            text(f"SELECT min(rowid), max(rowid) FROM {PlaceMaster.__tablename__}")
        ).one()
        connection.commit()
        min_rowid = row_bounds[0]
        max_rowid = row_bounds[1]
        if min_rowid is None or max_rowid is None:
            return

        with connection.begin():
            connection.execute(text("DELETE FROM mois_place_search"))

        start = int(min_rowid)
        max_rowid = int(max_rowid)
        while start <= max_rowid:
            end = start + batch_size - 1
            with connection.begin():
                connection.execute(
                    text(
                        f"""
                        INSERT INTO mois_place_search(
                            rowid,
                            place_id,
                            service_slug,
                            place_name,
                            road_address,
                            lot_address,
                            mng_no,
                            business_type_name,
                            subtype_name
                        )
                        SELECT rowid,
                               place_id,
                               service_slug,
                               coalesce(place_name, ''),
                               coalesce(road_address, ''),
                               coalesce(lot_address, ''),
                               coalesce(mng_no, ''),
                               coalesce(business_type_name, ''),
                               coalesce(subtype_name, '')
                          FROM {PlaceMaster.__tablename__}
                         WHERE rowid BETWEEN :start AND :end
                        """
                    ),
                    {"start": start, "end": end},
                )
            start = end + 1


def upsert_place(
    session: Session,
    record: LocalDataRecord | PlaceRecord,
    *,
    commit: bool = False,
) -> uuid.UUID:
    """단일 인허가 레코드를 `(service_slug, 기관 코드, mng_no)` 기준으로 UPSERT합니다."""

    place = record if isinstance(record, PlaceRecord) else record_to_place_record(record)
    place_id = bulk_upsert_places(session, [place])[0]
    if commit:
        session.commit()
    return place_id


def upsert_places(
    session: Session,
    records: Iterable[LocalDataRecord | PlaceRecord],
    *,
    commit: bool = False,
) -> int:
    """여러 인허가 레코드를 순차 UPSERT하고 처리 건수를 반환합니다."""

    count = len(bulk_upsert_places(session, records))
    if commit:
        session.commit()
    return count


def bulk_upsert_places(
    session: Session,
    records: Iterable[LocalDataRecord | PlaceRecord],
    *,
    sync_id: str | None = None,
) -> list[uuid.UUID]:
    """레코드 묶음을 SQLite UPSERT하고 `place_id` 목록을 반환합니다.

    묶음 안에 같은 구분값이 여럿이면 뒤 행만 남아 반환 목록이 입력보다 짧습니다.
    """

    places = [
        record if isinstance(record, PlaceRecord) else record_to_place_record(record)
        for record in records
    ]
    deduped_places = _dedupe_places(places)
    if not deduped_places:
        return []

    master_rows = [
        {
            **place_master_values(place, place_id=_stable_place_id(place)),
            "last_sync_id": sync_id,
        }
        for place in deduped_places
    ]
    master_insert = sqlite_insert(cast(Any, PlaceMaster.__table__))
    master_statement = master_insert.on_conflict_do_update(
        index_elements=[
            PlaceMaster.service_slug,
            PlaceMaster.mng_no,
            PlaceMaster.opn_authority_code,
        ],
        set_=_excluded_update_values(
            master_insert,
            master_rows[0],
            skip={"place_id", "service_slug", "mng_no", "opn_authority_code", "created_at"},
        ),
    )
    session.execute(master_statement, master_rows)
    place_ids_by_key = _fetch_place_ids(session, deduped_places)

    detail_rows = [
        place_detail_values(place, place_ids_by_key[_place_key(place)])
        for place in deduped_places
    ]
    detail_insert = sqlite_insert(cast(Any, PlaceDetail.__table__))
    detail_statement = detail_insert.on_conflict_do_update(
        index_elements=[PlaceDetail.place_id],
        set_=_excluded_update_values(
            detail_insert,
            detail_rows[0],
            skip={"place_id"},
        ),
    )
    session.execute(detail_statement, detail_rows)
    return [place_ids_by_key[_place_key(place)] for place in deduped_places]


def _upsert_sync_log(
    session: Session,
    *,
    service_slug: str,
    sync_kind: str,
    fetched_count: int,
    status: str,
    error_message: str | None = None,
) -> None:
    now = datetime.now(ZoneInfo("Asia/Seoul"))
    log = session.get(
        BatchSyncLog,
        {"service_slug": service_slug, "sync_kind": sync_kind},
    )
    if log is None:
        log = BatchSyncLog(
            service_slug=service_slug,
            sync_kind=sync_kind,
            condition_field=None,
            fetched_count=fetched_count,
            status=status,
            last_success_at=now if status == "success" else None,
            error_message=error_message,
        )
        session.add(log)
        return
    log.fetched_count = fetched_count
    log.status = status
    log.error_message = error_message
    log.updated_at = now
    if status == "success":
        log.last_success_at = now


def _batched(
    records: Iterable[LocalDataRecord | PlaceRecord],
    batch_size: int,
) -> Iterator[list[LocalDataRecord | PlaceRecord]]:
    batch: list[LocalDataRecord | PlaceRecord] = []
    for record in records:
        batch.append(record)
        if len(batch) >= batch_size:
            yield batch
            batch = []
    if batch:
        yield batch


def _place_key(place: PlaceRecord) -> tuple[str, str, str]:
    """저장 행의 구분값. 관리번호는 기관 안에서만 고유한 업종이 많아 기관 코드를 함께 쓴다."""

    return (place.service_slug, place.opn_authority_code or "", place.mng_no or "")


def _stable_place_id(place: PlaceRecord) -> uuid.UUID:
    return uuid.uuid5(PLACE_ID_NAMESPACE, "\x1f".join(_place_key(place)))


def _fetch_place_ids(
    session: Session,
    places: Sequence[PlaceRecord],
) -> dict[tuple[str, str, str], uuid.UUID]:
    key_columns = (
        PlaceMaster.service_slug,
        PlaceMaster.opn_authority_code,
        PlaceMaster.mng_no,
    )
    rows = session.execute(
        select(*key_columns, PlaceMaster.place_id).where(
            tuple_(*key_columns).in_([_place_key(place) for place in places])
        )
    ).all()
    return {
        (str(row.service_slug), str(row.opn_authority_code), str(row.mng_no)): cast(
            uuid.UUID, row.place_id
        )
        for row in rows
    }


def _excluded_update_values(
    insert_statement: Any,
    values: Mapping[str, Any],
    *,
    skip: set[str],
) -> dict[str, Any]:
    update_values = {
        key: getattr(insert_statement.excluded, key)
        for key in values
        if key not in skip
    }
    if "updated_at" not in update_values:
        update_values["updated_at"] = func.current_timestamp()
    return update_values


def _set_sqlite_pragmas(connection: Connection) -> None:
    for sql in (
        "PRAGMA foreign_keys = ON",
        "PRAGMA journal_mode = WAL",
        "PRAGMA synchronous = NORMAL",
        "PRAGMA temp_store = MEMORY",
        "PRAGMA cache_size = -200000",
    ):
        try:
            connection.execute(text(sql))
        except Exception:
            continue


def _ensure_sqlite_json_indexes(connection: Connection) -> None:
    for sql in (
        """
        CREATE INDEX IF NOT EXISTS ix_mois_place_detail_specific_valid
        ON mois_place_detail(json_valid(specific_data))
        """,
    ):
        connection.execute(text(sql))


def _ensure_sqlite_search_table(connection: Connection) -> None:
    connection.execute(
        text(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS mois_place_search
            USING fts5(
                place_id UNINDEXED,
                service_slug UNINDEXED,
                place_name,
                road_address,
                lot_address,
                mng_no,
                business_type_name,
                subtype_name,
                tokenize='unicode61'
            )
            """
        )
    )
    for sql in (
        """
        CREATE TRIGGER IF NOT EXISTS trg_mois_place_master_search_ai
        AFTER INSERT ON mois_place_master
        BEGIN
            INSERT INTO mois_place_search(
                rowid,
                place_id,
                service_slug,
                place_name,
                road_address,
                lot_address,
                mng_no,
                business_type_name,
                subtype_name
            )
            VALUES (
                new.rowid,
                new.place_id,
                new.service_slug,
                coalesce(new.place_name, ''),
                coalesce(new.road_address, ''),
                coalesce(new.lot_address, ''),
                coalesce(new.mng_no, ''),
                coalesce(new.business_type_name, ''),
                coalesce(new.subtype_name, '')
            );
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS trg_mois_place_master_search_ad
        AFTER DELETE ON mois_place_master
        BEGIN
            DELETE FROM mois_place_search WHERE rowid = old.rowid;
        END
        """,
        """
        CREATE TRIGGER IF NOT EXISTS trg_mois_place_master_search_au
        AFTER UPDATE ON mois_place_master
        BEGIN
            DELETE FROM mois_place_search WHERE rowid = old.rowid;
            INSERT INTO mois_place_search(
                rowid,
                place_id,
                service_slug,
                place_name,
                road_address,
                lot_address,
                mng_no,
                business_type_name,
                subtype_name
            )
            VALUES (
                new.rowid,
                new.place_id,
                new.service_slug,
                coalesce(new.place_name, ''),
                coalesce(new.road_address, ''),
                coalesce(new.lot_address, ''),
                coalesce(new.mng_no, ''),
                coalesce(new.business_type_name, ''),
                coalesce(new.subtype_name, '')
            );
        END
        """,
    ):
        connection.execute(text(sql))


def _refresh_sqlite_summary_tables(connection: Connection) -> None:
    connection.execute(text(f"DELETE FROM {PlaceServiceSummary.__tablename__}"))
    connection.execute(
        text(
            f"""
            INSERT INTO {PlaceServiceSummary.__tablename__}(
                service_slug,
                category,
                title,
                domain_category,
                total_count,
                open_count
            )
            SELECT service_slug,
                   category,
                   title,
                   domain_category,
                   count(*),
                   sum(CASE WHEN is_open = 1 THEN 1 ELSE 0 END)
              FROM {PlaceMaster.__tablename__}
             GROUP BY service_slug, category, title, domain_category
            """
        )
    )
    connection.execute(text(f"DELETE FROM {PlaceCategorySummary.__tablename__}"))
    connection.execute(
        text(
            f"""
            INSERT INTO {PlaceCategorySummary.__tablename__}(category, total_count)
            SELECT coalesce(category, '미분류'), count(*)
              FROM {PlaceMaster.__tablename__}
             GROUP BY coalesce(category, '미분류')
            """
        )
    )
    connection.execute(text(f"DELETE FROM {PlaceStatsSummary.__tablename__}"))
    connection.execute(
        text(
            f"""
            INSERT INTO {PlaceStatsSummary.__tablename__}(key, value)
            SELECT 'total', count(*) FROM {PlaceMaster.__tablename__}
            UNION ALL
            SELECT 'open', count(*) FROM {PlaceMaster.__tablename__} WHERE is_open = 1
            UNION ALL
            SELECT 'with_coordinates', count(*)
              FROM {PlaceMaster.__tablename__}
             WHERE lat IS NOT NULL AND lon IS NOT NULL
            UNION ALL
            SELECT 'service_count', count(distinct service_slug)
              FROM {PlaceMaster.__tablename__}
            """
        )
    )


def _ensure_spatialite_geometry(connection: Connection) -> None:
    _add_geometry_column(connection, PlaceMaster.__tablename__, SPATIALITE_GEOMETRY_COLUMN)
    spatial_index_table = f"idx_{PlaceMaster.__tablename__}_{SPATIALITE_GEOMETRY_COLUMN}"
    if _has_table(connection, spatial_index_table):
        return
    with contextlib.suppress(Exception):
        connection.execute(
            text(f"SELECT CreateSpatialIndex('{PlaceMaster.__tablename__}', 'geom')")
        )


def _add_geometry_column(connection: Connection, table_name: str, column_name: str) -> None:
    if _has_column(connection, table_name, column_name):
        return
    connection.execute(
        text("SELECT AddGeometryColumn(:table_name, :column_name, 4326, 'POINT', 'XY')"),
        {"table_name": table_name, "column_name": column_name},
    )


def _has_column(connection: Connection, table_name: str, column_name: str) -> bool:
    return bool(
        connection.execute(
            text(f"SELECT 1 FROM pragma_table_info('{table_name}') WHERE name = :name"),
            {"name": column_name},
        ).first()
    )


def _has_table(connection: Connection, table_name: str) -> bool:
    return bool(
        connection.execute(
            text(
                """
                SELECT 1
                  FROM sqlite_master
                 WHERE type = 'table'
                   AND name = :name
                """
            ),
            {"name": table_name},
        ).first()
    )


def _spatialite_extension_candidates() -> Sequence[str]:
    candidates: list[str] = []
    for env_name in ("MOIS_SPATIALITE_PATH", "SPATIALITE_PATH"):
        value = os.getenv(env_name)
        if not value:
            continue
        path = Path(value)
        if path.is_dir():
            _add_dll_directory(path)
            candidates.append(str(path / "mod_spatialite.dll"))
        else:
            _add_dll_directory(path.parent)
            candidates.append(str(path))
    for env_name in ("MOIS_SPATIALITE_DIR", "SPATIALITE_DIR", "PROJ_LIB"):
        value = os.getenv(env_name)
        if value:
            _add_dll_directory(Path(value))
    candidates.extend(("mod_spatialite", "mod_spatialite.dll", "libspatialite"))
    return tuple(dict.fromkeys(candidates))


def _add_dll_directory(path: Path) -> None:
    if not path.exists() or not hasattr(os, "add_dll_directory"):
        return
    with contextlib.suppress(OSError):
        os.add_dll_directory(str(path))


def _dedupe_places(places: Iterable[PlaceRecord]) -> list[PlaceRecord]:
    deduped: dict[tuple[str, str, str], PlaceRecord] = {}
    for place in places:
        deduped[_place_key(place)] = place
    return list(deduped.values())


def _first_text(data: Mapping[str, Any], *keys: str) -> str | None:
    for key in keys:
        value = _text(data, key)
        if value is not None:
            return value
    return None


def _text(data: Mapping[str, Any], key: str) -> str | None:
    value = data.get(key)
    if value is None:
        return None
    text_value = str(value).strip()
    return text_value or None


def _date_value(value: object) -> date | None:
    return value if isinstance(value, date) and not isinstance(value, datetime) else None


def _float_value(value: object) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if value is None:
        return None
    try:
        return float(str(value).strip())
    except ValueError:
        return None


def _int_value(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if value is None:
        return None
    text_value = str(value).strip().replace(",", "")
    if not text_value:
        return None
    try:
        return int(text_value)
    except ValueError:
        return None


def _record_management_key(record: LocalDataRecord) -> str:
    if record.management_number:
        return record.management_number
    payload = {
        "service_slug": record.service_slug,
        "category": record.category,
        "title": record.title,
        "raw": dict(record.raw),
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str)
    digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()[:32]
    return f"missing-mng-no-{digest}"


async def _async_batches(records: Any, size: int) -> Any:
    """비동기 CSV 행을 제한된 크기의 배치로 나눕니다."""
    batch = []
    async for record in records:
        batch.append(record)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch
