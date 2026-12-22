"""Cloudflare DNS helpers of Infra (cf_point, cf_zones_of, cf_records) against a fake Cloudflare API."""
import json

import pytest

from _conn_helpers import _Server
from _org_helpers import org  # noqa: F401
from maxxing import vault
from maxxing.infra import providers

ZONES = {"success": True, "result": [{"id": "z1", "name": "example.com"}], "result_info": {"total_pages": 1}}


@pytest.fixture
def fake_cf(org, monkeypatch):  # noqa: F811
    state = {"zones": ZONES, "posts": []}

    def cf(method, path, headers, body):
        if path.startswith("/zones?") or path == "/zones":
            return 200, state["zones"], "application/json"
        if path.startswith("/zones/z1/dns_records"):
            if method == "POST":
                state["posts"].append(body)
                return 200, {"success": True, "result": {}}, "application/json"
            return 200, {"success": True, "result": []}, "application/json"
        return 404, {"success": False, "errors": []}, "application/json"
    s = _Server(cf)
    monkeypatch.setenv("MAXXING_CLOUDFLARE_API", s.url)
    vault.put("CLOUDFLARE_API_TOKEN", "cf-tok")
    try:
        yield state
    finally:
        s.close()


@pytest.mark.parametrize("host", ["Shop.Example.com", "shop.example.com.", " SHOP.EXAMPLE.COM "])
def test_cf_point_finds_the_zone_of_a_host_in_capitals_or_with_a_final_dot(fake_cf, host):
    r = providers.cf_point(host, "192.0.2.4")
    assert r["done"], r
    assert [json.loads(b)["name"] for b in fake_cf["posts"]] == ["shop.example.com"]


@pytest.mark.parametrize("zones", [[], {"success": True, "result": [{"id": "z1"}], "result_info": {"total_pages": 1}},
                                   {"success": True, "result": ["example.com"]}])
def test_an_odd_cloudflare_answer_is_a_message_not_a_crash(fake_cf, zones):
    fake_cf["zones"] = zones
    assert providers.cf_zones_of(["example.com"]) == {}
    r = providers.cf_point("shop.example.com", "192.0.2.4")
    assert r["done"] is False and r["message"]
    out = providers.cf_records([{"name": "example.com", "type": "TXT", "value": "v=spf1 -all"}])
    assert out["done"] == [] and out["message"]
    assert fake_cf["posts"] == []
