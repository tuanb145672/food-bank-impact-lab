from gateway.views import VIEWS


def test_order_status_shows_changes(gw):
    out = gw.order_status("so900143")
    assert out["order"]["partner_id"] == "P-035"
    assert any(l["line_result"].startswith("added") for l in out["changed_lines"])


def test_unknown_order(gw):
    assert "error" in gw.order_status("SO000000")


def test_partner_tools(gw):
    assert gw.partner_capacity("P-035")["rows"][0]["has_freezer"] in ("yes", "no")
    assert gw.partner_orders("P-035")["row_count"] > 0
    assert gw.delivery_window("P-041")["rows"][0]["window_given"]


def test_inventory_tools(gw):
    assert gw.inventory_vs_portal()["row_count"] >= 0
    assert all(r["est_days_left"] <= 3 for r in gw.pallets_near_date(3)["rows"])
    assert all(r["storage"] == "Frozen" for r in gw.list_available_items(storage="Frozen")["rows"])


def test_describe_views_lists_only_curated_views(gw):
    names = set(gw.describe_views()["views"])
    assert names == {f"mcp.{v}" for v in VIEWS}


def test_private_columns_never_exposed():
    banned = {"phone", "address", "email", "donor", "display_name", "ssn"}
    for _, cols, _ in VIEWS.values():
        for c in cols:
            assert not any(b in c.lower() for b in banned), c


def test_sql_scripts_match_views():
    """The DBA script must define the same views and columns as the demo."""
    from pathlib import Path
    sql = (Path(__file__).resolve().parent.parent / "sql" / "01_create_mcp_schema_and_views.sql").read_text()
    for name, (_, cols, _) in VIEWS.items():
        assert f"mcp.{name}" in sql, name
        for c in cols:
            assert c in sql, (name, c)


def test_rate_limit(cfg):
    from gateway.tools import Gateway, RateLimited
    import pytest
    cfg.rate_limit_per_min = 2
    g = Gateway(cfg)
    g.partner_capacity("P-001", user="u")
    g.partner_capacity("P-001", user="u")
    with pytest.raises(RateLimited):
        g.partner_capacity("P-001", user="u")
