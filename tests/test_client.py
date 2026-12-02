from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import pytest

from mois import list_incremental_openapi_endpoints
from mois.client import MoisClient
from mois.exceptions import MoisAuthError, MoisRequestError
from mois.models import Condition, ConditionOperator, OpenApiKind
from tests.utils import license_item


@dataclass
class FakeResponse:
    payload: dict[str, Any] | None = None
    text: str = ""
    status_code: int = 200
    headers: dict[str, str] | None = None

    def json(self) -> dict[str, Any]:
        assert self.payload is not None
        return self.payload


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def get(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append((url, kwargs))
        return self.response


async def test_request_builds_condition_params_and_parses_json() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "00", "resultMsg": "NORMAL"},
            "body": {
                "pageNo": 1,
                "numOfRows": 100,
                "totalCount": 1,
                "items": {"item": [license_item(MNG_NO="A1")]},
            },
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)
    response = await client.request(
        "hospitals",
        conditions={
            "DAT_UPDT_PNT": ("GTE", "20260301000000"),
            "SALS_STTS_CD": "01",
        },
    )
    assert response.total_count == 1
    assert response.items == (license_item(MNG_NO="A1"),)
    url, kwargs = session.calls[0]
    assert url == "http://apis.data.go.kr/1741000/hospitals/info"
    assert kwargs["params"]["serviceKey"] == "KEY"
    assert kwargs["params"]["cond[DAT_UPDT_PNT::GTE]"] == "20260301000000"
    assert kwargs["params"]["cond[SALS_STTS_CD::EQ]"] == "01"


def test_from_env_uses_data_go_kr_service_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", "KEY")

    client = MoisClient.from_env(session=FakeSession(FakeResponse()))

    assert client.service_key == "KEY"


def test_client_does_not_fallback_to_old_mois_service_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("DATA_GO_KR_SERVICE_KEY", raising=False)
    monkeypatch.setenv("MOIS" + "_SERVICE_KEY", "OLD_KEY")

    with pytest.raises(ValueError, match="service_key is required"):
        MoisClient(session=FakeSession(FakeResponse()))

    with pytest.raises(ValueError, match="DATA_GO_KR_SERVICE_KEY is not set"):
        MoisClient.from_env(session=FakeSession(FakeResponse()))


async def test_request_accepts_condition_objects_and_history_kind() -> None:
    payload = {"response": {"header": {"resultCode": "00"}, "body": {"items": {"item": []}}}}
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)
    (
        await client.request(
            "hospitals",
            kind=OpenApiKind.HISTORY,
            conditions=[Condition("BASE_DATE", ConditionOperator.EQ, "20260101")],
        )
    )
    url, kwargs = session.calls[0]
    assert url.endswith("/hospitals/history")
    assert kwargs["params"]["cond[BASE_DATE::EQ]"] == "20260101"


async def test_dynamic_getter_uses_slug_name() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": license_item(MNG_NO="A1")}},
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)
    assert (await client.get_hospitals()) == [license_item(MNG_NO="A1")]


async def test_incremental_update_helper_uses_dat_updt_pnt_by_default() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": []}},
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)
    assert (await client.get_updated("hospitals", datetime(2026, 3, 1, 1, 2, 3))) == []
    _, kwargs = session.calls[0]
    assert kwargs["params"]["cond[DAT_UPDT_PNT::GTE]"] == "20260301010203"


async def test_incremental_update_helper_can_use_source_modified_timestamp() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": []}},
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)
    [item async for item in client.iter_updated("hospitals", "2026-03-01", source_modified=True)]
    _, kwargs = session.calls[0]
    assert kwargs["params"]["cond[LAST_MDFCN_PNT::GTE]"] == "20260301000000"


async def test_dynamic_incremental_getter_uses_slug_name() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": []}},
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)

    assert (await client.get_updated_hospitals("20260505")) == []

    url, kwargs = session.calls[0]
    assert url.endswith("/hospitals/info")
    assert kwargs["params"]["cond[DAT_UPDT_PNT::GTE]"] == "20260505000000"


async def test_dynamic_incremental_iterator_can_use_source_modified_timestamp() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": []}},
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)

    assert [
        item async for item in client.iter_updated_hospitals("20260505010203", source_modified=True)
    ] == []

    url, kwargs = session.calls[0]
    assert url.endswith("/hospitals/info")
    assert kwargs["params"]["cond[LAST_MDFCN_PNT::GTE]"] == "20260505010203"


async def test_dynamic_incremental_helpers_exist_for_every_incremental_endpoint() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": []}},
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session, base_url="http://example.test", max_rps=100000)
    endpoints = list_incremental_openapi_endpoints()

    for endpoint in endpoints:
        method = getattr(client, endpoint.get_method)
        assert (await method("2026-05-05", max_pages=1)) == []

        url, kwargs = session.calls[-1]
        assert url == f"http://example.test/{endpoint.service_slug}/info"
        assert kwargs["params"]["numOfRows"] == 100
        assert kwargs["params"]["cond[DAT_UPDT_PNT::GTE]"] == "20260505000000"

    assert len(session.calls) == len(endpoints)


async def test_history_at_helper_builds_base_date_and_org_code_conditions() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "00"},
            "body": {"items": {"item": []}},
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)
    assert (await client.get_history_at("hospitals", date(2026, 1, 1), org_code="3000000")) == []
    url, kwargs = session.calls[0]
    assert url.endswith("/hospitals/history")
    assert kwargs["params"]["cond[BASE_DATE::EQ]"] == "20260101"
    assert kwargs["params"]["cond[OPN_ATMY_GRP_CD::EQ]"] == "3000000"


async def test_xml_response_parsing() -> None:
    expected = license_item(MNG_NO="A1", BPLC_NM="병원")
    item_xml = "".join(
        f"<{key}>{value}</{key}>" if value else f"<{key}/>" for key, value in expected.items()
    )
    xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<response>
  <header><resultCode>00</resultCode><resultMsg>NORMAL</resultMsg></header>
  <body>
    <pageNo>1</pageNo><numOfRows>100</numOfRows><totalCount>1</totalCount>
    <items><item>{item_xml}</item></items>
  </body>
</response>"""
    session = FakeSession(FakeResponse(text=xml, headers={"Content-Type": "application/xml"}))
    client = MoisClient("KEY", session=session)
    response = await client.request("hospitals")
    assert response.items == ({key: value or None for key, value in expected.items()},)
    assert response.total_count == 1


async def test_result_codes_are_mapped_to_exceptions() -> None:
    payload = {
        "response": {
            "header": {"resultCode": "30", "resultMsg": "SERVICE KEY IS NOT REGISTERED"},
            "body": {},
        }
    }
    session = FakeSession(
        FakeResponse(payload=payload, headers={"Content-Type": "application/json"})
    )
    client = MoisClient("KEY", session=session)
    with pytest.raises(MoisAuthError):
        (await client.request("hospitals"))


async def test_invalid_request_parameters_fail_before_network() -> None:
    client = MoisClient("KEY", session=FakeSession(FakeResponse()))
    with pytest.raises(ValueError, match="num_of_rows"):
        (await client.request("hospitals", num_of_rows=101))
    with pytest.raises(MoisRequestError):
        (
            await MoisClient("KEY", session=FakeSession(FakeResponse(status_code=404))).request(
                "hospitals"
            )
        )
