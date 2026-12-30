import json

from actiondesk.tools import ToolContext, format_zar, mask_email


def test_catalog_has_five_tools_with_risk_tiers(registry):
    catalog = {t["name"]: t for t in registry.catalog()}
    assert set(catalog) == {
        "lookup_order", "get_customer", "search_policy", "issue_refund", "reset_password",
    }
    assert catalog["lookup_order"]["risk"] == "read" and catalog["lookup_order"]["requires_approval"] is False
    assert catalog["get_customer"]["risk"] == "read" and catalog["search_policy"]["risk"] == "read"
    assert catalog["issue_refund"]["risk"] == "write" and catalog["issue_refund"]["requires_approval"] is True
    assert catalog["reset_password"]["risk"] == "write" and catalog["reset_password"]["requires_approval"] is True
    for spec in catalog.values():
        assert spec["description"] and isinstance(spec["parameters"], dict)


def test_lookup_order_found_and_masked(registry):
    spec, args, err = registry.validate("lookup_order", {"order_id": "ord-1042"})
    assert err is None and args.order_id == "ord-1042"
    res = registry.execute(spec, args, ToolContext(run_id="ED-T", approval_id=None))
    assert res["ok"] is True
    order = res["order"]
    assert order["order_id"] == "ORD-1042"
    assert order["customer_name"] == "Thandi Mokoena"
    assert order["amount_cents"] == 129900 and order["amount_zar"] == "R1,299.00"
    assert order["status"] == "in_transit" and order["tracking"] == "ZA884120934" and order["eta"] == "2027-01-06"
    assert order["email_masked"] == "th***@example.com"
    assert "thandi.mokoena@example.com" not in json.dumps(res)


def test_lookup_order_missing(registry):
    spec, args, _ = registry.validate("lookup_order", {"order_id": "ORD-0000"})
    res = registry.execute(spec, args, ToolContext("ED-T"))
    assert res == {"ok": False, "error": "order_not_found", "order_id": "ORD-0000"}


def test_validation_rejects_bad_arguments(registry):
    spec, args, err = registry.validate(
        "issue_refund", {"order_id": "ORD-4102", "amount_cents": -5, "reason": "x"}
    )
    assert spec is None and args is None and err and err.startswith("invalid_arguments")
    spec, args, err = registry.validate("issue_refund", {"order_id": "ORD-4102"})
    assert err and err.startswith("invalid_arguments")
    spec, args, err = registry.validate("no_such_tool", {})
    assert spec is None and args is None and err == "unknown_tool: no_such_tool"


def test_issue_refund_executes_and_updates_order(db, registry):
    spec, args, _ = registry.validate(
        "issue_refund", {"order_id": "ORD-4102", "amount_cents": 64000, "reason": "Torn strap"}
    )
    preview = registry.preview(spec, args)
    assert "R640.00" in preview and "Kabelo Nkosi" in preview and "ORD-4102" in preview
    assert "OVER R2,500" not in preview
    res = registry.execute(spec, args, ToolContext(run_id="ED-T", approval_id="ST-0001"))
    assert res["ok"] is True
    refund = res["refund"]
    assert refund["refund_id"] == "RF-0001" and refund["status"] == "refunded"
    assert refund["amount_cents"] == 64000 and refund["amount_zar"] == "R640.00"
    with db.connect() as conn:
        row = conn.execute("SELECT refunded_cents, status FROM orders WHERE order_id='ORD-4102'").fetchone()
        assert row["refunded_cents"] == 64000 and row["status"] == "refunded"
        stored = conn.execute("SELECT * FROM refunds WHERE refund_id='RF-0001'").fetchone()
        assert stored["approval_id"] == "ST-0001" and stored["order_id"] == "ORD-4102"
    # a second refund is refused
    res2 = registry.execute(spec, args, ToolContext(run_id="ED-T", approval_id="ST-0002"))
    assert res2["ok"] is False and res2["error"] == "already_refunded"


def test_issue_refund_refuses_over_order_amount_and_missing_order(registry):
    spec, args, _ = registry.validate(
        "issue_refund", {"order_id": "ORD-4102", "amount_cents": 999999, "reason": "Too much"}
    )
    res = registry.execute(spec, args, ToolContext("ED-T"))
    assert res["ok"] is False and res["error"] == "refund_exceeds_order"
    spec, args, _ = registry.validate(
        "issue_refund", {"order_id": "ORD-0000", "amount_cents": 100, "reason": "Missing"}
    )
    res = registry.execute(spec, args, ToolContext("ED-T"))
    assert res["ok"] is False and res["error"] == "order_not_found"


def test_refund_preview_warns_over_desk_limit(registry):
    spec, args, _ = registry.validate(
        "issue_refund", {"order_id": "ORD-6001", "amount_cents": 480000, "reason": "Dead pixels"}
    )
    preview = registry.preview(spec, args)
    assert "R4,800.00" in preview and "OVER R2,500" in preview and "manager" in preview.lower()


def test_reset_password_creates_request(registry, db):
    spec, args, _ = registry.validate(
        "reset_password", {"email": "Thandi.Mokoena@example.com", "reason": "Cannot log in"}
    )
    preview = registry.preview(spec, args)
    assert "th***@example.com" in preview and "Thandi" not in preview
    res = registry.execute(spec, args, ToolContext("ED-T"))
    assert res["ok"] is True
    request = res["request"]
    assert request["request_id"] == "RS-0001" and request["status"] == "reset_link_sent"
    assert request["email_masked"] == "th***@example.com" and request["token"].startswith("RST-")
    with db.connect() as conn:
        account = conn.execute(
            "SELECT reset_requests FROM accounts WHERE email='thandi.mokoena@example.com'"
        ).fetchone()
        assert account["reset_requests"] == 1
        stored = conn.execute("SELECT * FROM reset_requests WHERE request_id='RS-0001'").fetchone()
        assert stored["email"] == "thandi.mokoena@example.com"


def test_reset_password_unknown_account(registry):
    spec, args, _ = registry.validate("reset_password", {"email": "nobody@example.com", "reason": "No login"})
    res = registry.execute(spec, args, ToolContext("ED-T"))
    assert res == {"ok": False, "error": "account_not_found"}


def test_get_customer_and_search_policy_tools(registry):
    spec, args, _ = registry.validate("get_customer", {"email": "thandi.mokoena@example.com"})
    res = registry.execute(spec, args, ToolContext("ED-T"))
    assert res["ok"] is True
    customer = res["customer"]
    assert customer["orders"] == ["ORD-1042"] and customer["email_masked"] == "th***@example.com"
    assert "thandi.mokoena@example.com" not in json.dumps(customer)
    spec, args, _ = registry.validate("get_customer", {"email": "nobody@example.com"})
    assert registry.execute(spec, args, ToolContext("ED-T")) == {"ok": False, "error": "account_not_found"}

    spec, args, err = registry.validate("search_policy", {"query": "refund damaged item", "limit": 2})
    assert err is None
    res = registry.execute(spec, args, ToolContext("ED-T"))
    assert res["ok"] is True and res["sources"][0] == "refund-policy#1" and len(res["results"]) <= 2


def test_money_and_email_helpers():
    assert format_zar(64000) == "R640.00" and format_zar(129900) == "R1,299.00" and format_zar(5) == "R0.05"
    assert mask_email("thandi.mokoena@example.com") == "th***@example.com"
    assert mask_email("a@b.co") == "a***@b.co"
    assert mask_email("not-an-email") == "***"
