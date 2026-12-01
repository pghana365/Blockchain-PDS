"""The 12 test situations required by the project brief."""
from decimal import Decimal
from datetime import timedelta

from app.extensions import db
from app.models import (Bag, Correction, DispatchRecord, ReceiptAmendment, ReceiptRecord,
                        ReconciliationRecord)
from app.models.constants import utcnow
from app.services.workflow import reconcile_weights

from conftest import dispatch, receive


# 1 ---------------------------------------------------------------------------
def test_01_authorized_mls_operator_dispatches(app, clients, bag, ledger):
    r = dispatch(clients, bag, "50.5")
    assert r.status_code == 201
    body = r.get_json()
    assert body["tx_id"] and body["bag"]["status"] == "IN_TRANSIT"
    rec = DispatchRecord.query.one()
    assert str(rec.weight_kg) == "50.500" and rec.tx_id == body["tx_id"]
    call = [c for c in ledger.calls if c["function"] == "DispatchBag"][0]
    assert call["identity"] == "mls01op"
    # only a SHA-256 commitment goes on-chain, never the weight or salt
    assert call["args"][1] == rec.commitment and len(rec.commitment) == 64
    assert "50.5" not in " ".join(call["args"]) and rec.salt not in " ".join(call["args"])
    # MLS operator can see the weight they submitted
    assert clients["mls1"].get(f"/api/bags/{bag}").get_json()["dispatch"]["weight_kg"] == "50.500"


# 2 ---------------------------------------------------------------------------
def test_02_unauthorized_users_cannot_dispatch(app, clients, bag, ledger):
    anon = app.test_client()
    assert anon.post(f"/api/bags/{bag}/dispatch", json={"weight_kg": "50"}).status_code == 401
    for who in ("fps1", "fps2", "auditor", "admin"):
        assert dispatch(clients, bag, "50", who).status_code == 403, who
    # MLS operator of ANOTHER location: rejected exactly like a bag that does not exist (no existence oracle)
    foreign, missing = dispatch(clients, bag, "50", "mls2"), dispatch(clients, "BAG-8888", "50", "mls2")
    assert foreign.status_code == missing.status_code == 404
    assert foreign.get_json()["code"] == missing.get_json()["code"] == "BAG_NOT_FOUND"
    assert foreign.get_json()["error"].replace(bag, "X") == missing.get_json()["error"].replace("BAG-8888", "X")
    assert DispatchRecord.query.count() == 0
    assert Bag.query.one().status == "REGISTERED"
    assert not [c for c in ledger.calls if c["function"] == "DispatchBag"]


# 3 ---------------------------------------------------------------------------
def test_03_fps_cannot_see_mls_weight_before_receipt(app, clients, bag):
    dispatch(clients, bag, "50.5")
    fps = clients["fps1"]
    api = fps.get(f"/api/bags/{bag}")
    assert api.status_code == 200
    data = api.get_json()
    assert data["status"] == "IN_TRANSIT" and data["can_receive"] is True
    for forbidden_key in ("dispatch", "receipt", "reconciliation"):
        assert forbidden_key not in data
    assert "50.5" not in api.get_data(as_text=True)
    assert "commitment" not in api.get_data(as_text=True)
    # every FPS-facing page must be free of the weight too
    for url in (f"/b/{bag}", "/dashboard"):
        page = fps.get(url)
        assert page.status_code == 200, url
        assert "50.5" not in page.get_data(as_text=True), url
    for url in ("/reports/discrepancies?all=1", "/transactions"):
        assert fps.get(url).status_code == 403, url
    # the data layer refuses to return the row
    from app.models import User
    from app.services import access
    fps_user = User.query.filter_by(username="fps01.operator").one()
    assert access.visible_dispatch(fps_user, Bag.query.one()) is None
    assert access.visible_reconciliation(fps_user, Bag.query.one()) is None


# 4 ---------------------------------------------------------------------------
def test_04_fps_records_receiving_weight(app, clients, bag, ledger):
    dispatch(clients, bag, "50.5")
    r = receive(clients, bag, "47.5")
    assert r.status_code == 201 and r.get_json()["tx_id"]
    assert str(ReceiptRecord.query.one().weight_kg) == "47.500"
    assert [c["function"] for c in ledger.calls] == ["RegisterBag", "DispatchBag", "ReceiveBag", "RecordReconciliation"]
    # FPS sees only their own receipt; result and comparison are auditor-only.
    d = clients["fps1"].get(f"/api/bags/{bag}").get_json()
    assert d["status"] == "RECEIVED" and d["receipt"]["weight_kg"] == "47.500"
    assert "dispatch" not in d and "reconciliation" not in d
    auditor = clients["auditor"].get(f"/api/bags/{bag}").get_json()
    assert auditor["reconciliation"]["difference_kg"] == "3.000"


# 5 / 6 -----------------------------------------------------------------------
def test_05_matching_weights_give_matched(app, clients, bag):
    dispatch(clients, bag, "50.0")
    r = receive(clients, bag, "50.0")
    assert r.get_json()["bag"]["status"] == "RECEIVED"
    assert "reconciliation" not in r.get_json()["bag"]
    assert clients["auditor"].get(f"/api/bags/{bag}").get_json()["reconciliation"]["status"] == "MATCHED"
    assert Bag.query.one().status == "MATCHED"


def test_06_difference_within_tolerance_gives_matched(app, clients, bag):
    dispatch(clients, bag, "50.200")
    r = receive(clients, bag, "50.000")           # difference exactly 0.2 == tolerance -> MATCHED
    rec = ReconciliationRecord.query.one()
    assert rec.status == "MATCHED" and str(rec.difference_kg) == "0.200"
    assert reconcile_weights(Decimal("50"), Decimal("50.15"), Decimal("0.2"))[1] == "MATCHED"


# 7 ---------------------------------------------------------------------------
def test_07_difference_beyond_tolerance_gives_flagged(app, clients, bag):
    dispatch(clients, bag, "50.5")
    r = receive(clients, bag, "47.5")
    rec = ReconciliationRecord.query.one()
    assert rec.status == "FLAGGED" and str(rec.difference_kg) == "3.000" and str(rec.tolerance_kg) == "0.200"
    auditor_rec = clients["auditor"].get(f"/api/bags/{bag}").get_json()["reconciliation"]
    assert "further verification" in auditor_rec["message"] and "theft" in auditor_rec["message"]
    assert Bag.query.one().status == "FLAGGED"
    assert reconcile_weights(Decimal("50"), Decimal("50.201"), Decimal("0.2"))[1] == "FLAGGED"
    assert reconcile_weights(Decimal("47.5"), Decimal("50.5"), Decimal("0.2"))[0] == Decimal("3.000")  # absolute value


# 8 ---------------------------------------------------------------------------
def test_08_fps_cannot_receive_bag_assigned_to_another_fps(app, clients, bag, ledger):
    dispatch(clients, bag, "50.5")
    r = receive(clients, bag, "50.5", who="fps2")
    missing = receive(clients, "BAG-8888", "50.5", who="fps2")
    assert r.status_code == missing.status_code == 404           # indistinguishable from a missing bag
    assert r.get_json()["error"].replace(bag, "X") == missing.get_json()["error"].replace("BAG-8888", "X")
    assert ReceiptRecord.query.count() == 0
    assert clients["fps2"].get(f"/api/bags/{bag}").status_code == 404       # not even visible
    assert clients["fps2"].get(f"/b/{bag}").status_code == 404
    assert not [c for c in ledger.calls if c["function"] == "ReceiveBag"]


# 9 ---------------------------------------------------------------------------
def test_09_duplicate_dispatch_rejected(app, clients, bag, ledger):
    assert dispatch(clients, bag, "50.5").status_code == 201
    r = dispatch(clients, bag, "49.0")
    assert r.status_code == 409 and r.get_json()["code"] == "ALREADY_DISPATCHED"
    assert DispatchRecord.query.count() == 1 and str(DispatchRecord.query.one().weight_kg) == "50.500"
    assert len([c for c in ledger.calls if c["function"] == "DispatchBag"]) == 1


# 10 --------------------------------------------------------------------------
def test_10_duplicate_receipt_rejected(app, clients, bag, ledger):
    dispatch(clients, bag, "50.5")
    assert receive(clients, bag, "47.5").status_code == 201
    r = receive(clients, bag, "50.5")
    assert r.status_code == 409 and r.get_json()["code"] == "ALREADY_RECEIVED"
    assert ReceiptRecord.query.count() == 1 and str(ReceiptRecord.query.one().weight_kg) == "47.500"
    assert len([c for c in ledger.calls if c["function"] == "ReceiveBag"]) == 1


def test_10b_receipt_before_dispatch_rejected(app, clients, bag):
    assert receive(clients, bag, "50").status_code == 409


# 11 --------------------------------------------------------------------------
def test_11_fps_receipt_corrections_are_append_only_and_auditor_visible(app, clients, bag, ledger):
    dispatch(clients, bag, "50.5")
    receive(clients, bag, "47.5")
    # Direct edits and unrelated roles remain forbidden.
    for who in clients:
        for method in ("put", "patch", "delete"):
            r = getattr(clients[who], method)(f"/api/bags/{bag}", json={"weight_kg": "1"})
            assert r.status_code in (404, 405), (who, method)
        r = clients[who].put(f"/api/bags/{bag}/dispatch", json={"weight_kg": "1"})
        assert r.status_code == 405
    # corrections: admin only, recorded as a separate event
    for who in ("mls1", "fps1", "auditor"):
        assert clients[who].post(f"/api/admin/bags/{bag}/corrections", json={"note": "change it please"}).status_code == 403
    assert clients["fps1"].post(f"/api/bags/{bag}/receipt-corrections",
                                json={"weight_kg": "48.5"}).status_code == 200
    assert ReceiptRecord.query.one().weight_kg == Decimal("47.500")
    amendment = ReceiptAmendment.query.one()
    assert amendment.weight_kg == Decimal("48.500") and amendment.tx_id
    assert ledger.chain[bag]["receiptAmendments"][0]["previousCommitment"] == ReceiptRecord.query.one().commitment
    assert ledger.chain[bag]["receiptCommitment"] == amendment.commitment
    assert "reconciliation" not in clients["fps1"].get(f"/api/bags/{bag}").get_json()
    assert clients["auditor"].get(f"/api/bags/{bag}").get_json()["receipt"]["weight_kg"] == "48.500"
    ok = clients["admin"].post(f"/api/admin/bags/{bag}/corrections", json={"note": "MLS-01 reported a typo in the scale"})
    assert ok.status_code == 201 and Correction.query.count() == 1
    txs = clients["auditor"].get(f"/api/bags/{bag}").get_json()["transactions"]
    assert [t["function"] for t in txs][-3:] == ["AmendReceipt", "RecordReconciliation", "RecordCorrection"]
    assert clients["auditor"].get(f"/api/audit/bags/{bag}/verify").get_json()["ok"] is True


def test_fps_receipt_correction_window_expires_after_ten_minutes(app, clients, bag, ledger):
    dispatch(clients, bag, "50.5")
    receive(clients, bag, "47.5")
    receipt = ReceiptRecord.query.one()
    receipt.received_at = utcnow() - timedelta(minutes=11)
    db.session.commit()
    response = clients["fps1"].post(f"/api/bags/{bag}/receipt-corrections", json={"weight_kg": "49.0"})
    assert response.status_code == 409 and response.get_json()["code"] == "CORRECTION_WINDOW_EXPIRED"
    assert ReceiptAmendment.query.count() == 0
    assert not [call for call in ledger.calls if call["function"] == "AmendReceipt"]


def test_failed_receipt_amendment_keeps_original_receipt_and_result(app, clients, bag, ledger):
    dispatch(clients, bag, "50.5")
    receive(clients, bag, "47.5")
    before = ReconciliationRecord.query.one().status
    ledger.fail_functions.add("AmendReceipt")
    response = clients["fps1"].post(f"/api/bags/{bag}/receipt-corrections", json={"weight_kg": "50.0"})
    assert response.status_code == 503
    assert ReceiptRecord.query.one().weight_kg == Decimal("47.500")
    assert ReceiptAmendment.query.count() == 0
    assert ReconciliationRecord.query.one().status == before


# 12 --------------------------------------------------------------------------
def test_12_auditor_inspects_complete_history(app, clients, bag):
    dispatch(clients, bag, "50.5")
    receive(clients, bag, "47.5")
    a = clients["auditor"]
    d = a.get(f"/api/bags/{bag}").get_json()
    assert d["dispatch"]["weight_kg"] == "50.500" and d["receipt"]["weight_kg"] == "47.500"
    assert d["reconciliation"]["status"] == "FLAGGED" and d["reconciliation"]["difference_kg"] == "3.000"
    assert [t["function"] for t in d["transactions"]] == ["RegisterBag", "DispatchBag", "ReceiveBag", "RecordReconciliation"]
    assert all(t["tx_id"] and t["operator"] for t in d["transactions"])
    assert d["dispatch"]["operator_username"] == "mls01.operator" and d["receipt"]["operator_username"] == "fps01.operator"
    for who in ("mls1", "fps1"):
        operational = clients[who].get(f"/api/bags/{bag}")
        assert "transactions" not in operational.get_json()
        assert b"Blockchain transactions" not in clients[who].get(f"/b/{bag}").data
    for url in ("/dashboard", f"/b/{bag}", "/transactions", "/audit-logs", "/reports/discrepancies"):
        assert a.get(url).status_code == 200, url
    assert "BAG-0001" in a.get("/dashboard?q=BAG-0001").get_data(as_text=True)
    # read-only: cannot dispatch, receive, register, or correct
    assert dispatch(clients, bag, "1", "auditor").status_code == 403
    assert receive(clients, bag, "1", "auditor").status_code == 403
    assert a.post("/api/admin/bags", json={"mls_id": 1, "fps_id": 1}).status_code == 403


def test_13_only_auditor_sees_reconciliation_report(app, clients, bag):
    dispatch(clients, bag, "50.5")
    receive(clients, bag, "47.5")
    for who in ("admin", "mls1", "fps1"):
        view = clients[who].get(f"/api/bags/{bag}").get_json()
        assert view["status"] == "RECEIVED"
        assert "reconciliation" not in view
        page = clients[who].get(f"/b/{bag}").get_data(as_text=True)
        assert "Reconciliation result" not in page
        assert "DISCREPANCY FLAGGED" not in page and "MATCHED" not in page
        assert "MLS dispatch weight" not in page and "Difference" not in page and "Allowed tolerance" not in page
        if who == "fps1":
            assert "47.500 kg" in page
        assert clients[who].get(f"/api/audit/bags/{bag}/verify").status_code == 403
        assert clients[who].get(f"/api/audit/bags/{bag}/chain-history").status_code == 403
    assert "dispatch" not in clients["fps1"].get(f"/api/bags/{bag}").get_json()
    assert "dispatch" not in clients["admin"].get(f"/api/bags/{bag}").get_json()
    auditor_page = clients["auditor"].get(f"/b/{bag}").get_data(as_text=True)
    assert "Reconciliation result" in auditor_page and "DISCREPANCY FLAGGED" in auditor_page
    for who in ("admin", "mls1", "fps1"):
        assert clients[who].get("/reports/discrepancies").status_code == 403
    auditor = clients["auditor"].get(f"/api/bags/{bag}").get_json()
    assert auditor["status"] == "FLAGGED" and auditor["reconciliation"]["status"] == "FLAGGED"


def test_admin_can_retry_reconciliation_sync_without_report_details(app, clients, bag):
    dispatch(clients, bag, "50.5")
    receive(clients, bag, "47.5")
    reconciliation = ReconciliationRecord.query.one()
    reconciliation.chain_status = "PENDING"
    db.session.commit()

    view = clients["admin"].get(f"/api/bags/{bag}").get_json()
    assert view["reconciliation_sync_pending"] is True
    assert "reconciliation" not in view
    page = clients["admin"].get(f"/b/{bag}").get_data(as_text=True)
    assert "Retry sync" in page
    assert "Reconciliation result" not in page and "DISCREPANCY FLAGGED" not in page
