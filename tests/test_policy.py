from actiondesk.policy import POLICY_SECTIONS, search, tokenize


def test_corpus_has_expected_sections():
    ids = {s["source"] for s in POLICY_SECTIONS}
    expected = {
        "refund-policy#1", "refund-policy#2", "refund-policy#3", "refund-policy#4",
        "delivery-policy#1", "delivery-policy#2",
        "account-policy#1", "account-policy#2",
        "security-policy#1", "security-policy#2",
        "escalation-policy#1",
    }
    assert expected <= ids
    assert all(s["title"] and s["text"] for s in POLICY_SECTIONS)


def test_damaged_refund_query_ranks_refund_policy_first():
    hits = search("refund damaged item policy refund limits")
    assert hits and hits[0]["source"] == "refund-policy#1"
    assert hits[0]["score"] > 0 and hits[0]["title"] == "Damaged or faulty items"


def test_refund_query_returns_all_four_refund_sections():
    hits = search("refund damaged item policy refund limits timing", limit=4)
    sources = [h["source"] for h in hits]
    assert set(sources[:4]) == {
        "refund-policy#1", "refund-policy#2", "refund-policy#3", "refund-policy#4",
    }


def test_timing_query_finds_refund_timing():
    hits = search("how long do refunds take 5-7 business days")
    assert hits and hits[0]["source"] == "refund-policy#4"


def test_tracking_query_finds_delivery_policy():
    hits = search("tracking number eta in transit order")
    assert hits and hits[0]["source"] == "delivery-policy#1"


def test_late_delivery_query_finds_trace_policy():
    hits = search("How late can a delivery be before a courier trace is opened?")
    assert hits and hits[0]["source"] == "delivery-policy#2"


def test_password_reset_query_finds_account_policy():
    hits = search("password reset link registered email account")
    assert hits and hits[0]["source"] == "account-policy#1"


def test_account_verification_query():
    hits = search("What does the account verification policy require before an account change?")
    assert hits and hits[0]["source"] == "account-policy#2"


def test_limit_and_nonsense_query():
    assert search("sort out my problem asap") == []
    assert search("", limit=3) == []
    assert len(search("refund", limit=2)) <= 2
    assert search("refund", limit=0) == []


def test_tokenize_drops_stopwords_and_stems():
    toks = tokenize("What is the policy on refunds for damaged items?")
    assert "the" not in toks and "refund" in toks and "damag" in toks
