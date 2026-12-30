from actiondesk.ledger import GENESIS, append_ledger, list_ledger, verify_ledger


def test_append_and_verify_chain(db):
    with db.connect() as conn:
        e1 = append_ledger(conn, "ED-T", "run.opened", {"b": 2, "a": 1})
        e2 = append_ledger(conn, "ED-T", "step.decision", {"action": "tool_call"})
        e3 = append_ledger(conn, "ED-T", "run.finished", {"ok": True})
    assert e1["seq"] == 1 and e1["prev_hash"] == GENESIS
    assert e2["prev_hash"] == e1["hash"] and e3["prev_hash"] == e2["hash"]
    assert e3["seq"] == 3 and len(e3["hash"]) == 64
    assert e1["payload"] == {"a": 1, "b": 2}
    result = verify_ledger(db.connect(), "ED-T")
    assert result == {"valid": True, "entries": 3, "broken_at": None}


def test_tampering_with_payload_is_detected(db):
    with db.connect() as conn:
        append_ledger(conn, "ED-T", "a", {"x": 1})
        append_ledger(conn, "ED-T", "b", {"x": 2})
        append_ledger(conn, "ED-T", "c", {"x": 3})
        conn.execute(
            "UPDATE ledger SET payload = ? WHERE run_id='ED-T' AND seq=2", ('{"x":99}',)
        )
    result = verify_ledger(db.connect(), "ED-T")
    assert result["valid"] is False and result["broken_at"] == 2 and result["entries"] == 3


def test_deleting_a_middle_row_breaks_the_chain(db):
    with db.connect() as conn:
        append_ledger(conn, "ED-T", "a", {"x": 1})
        append_ledger(conn, "ED-T", "b", {"x": 2})
        append_ledger(conn, "ED-T", "c", {"x": 3})
        conn.execute("DELETE FROM ledger WHERE run_id='ED-T' AND seq=2")
    result = verify_ledger(db.connect(), "ED-T")
    assert result["valid"] is False and result["broken_at"] == 3 and result["entries"] == 2


def test_list_after_and_empty_ledger(db):
    assert verify_ledger(db.connect(), "ED-NONE") == {"valid": True, "entries": 0, "broken_at": None}
    with db.connect() as conn:
        append_ledger(conn, "ED-T", "a", {"n": 1})
        append_ledger(conn, "ED-T", "b", {"n": 2})
        append_ledger(conn, "ED-T", "c", {"n": 3})
    entries = list_ledger(db.connect(), "ED-T", after=1)
    assert [e["seq"] for e in entries] == [2, 3]
    assert entries[0]["payload"] == {"n": 2}
