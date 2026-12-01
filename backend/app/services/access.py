"""Central authorisation rules for bag data.

FPS users can only load their own receipt weight, MLS users only their dispatch
weight, and reconciliation data is restricted to auditors. The `visible_*`
functions are the only way API code obtains weight or result records.
"""
from ..extensions import db
from ..models import (Bag, BlockchainTransaction, DispatchRecord, ReceiptAmendment, ReceiptRecord,
                      ReconciliationRecord)
from ..models.constants import FPS_RECEIPT_CORRECTION_MINUTES, utcnow


def _exists(model, bag_pk: int, *extra) -> bool:
    return db.session.query(model.id).filter(model.bag_pk == bag_pk, *extra).first() is not None


def has_dispatch(bag) -> bool:
    return _exists(DispatchRecord, bag.id)


def has_receipt(bag) -> bool:
    """A receipt row exists (it may still be waiting for blockchain confirmation)."""
    return _exists(ReceiptRecord, bag.id)


def can_view_bag(user, bag) -> bool:
    if user.is_admin or user.is_auditor:
        return True
    if user.is_mls:
        return user.mls_location_id is not None and bag.mls_id == user.mls_location_id
    if user.is_fps:
        return user.fps_location_id is not None and bag.fps_id == user.fps_location_id
    return False


def can_view_dispatch_weight(user, bag) -> bool:
    if not can_view_bag(user, bag):
        return False
    return user.is_auditor or (user.is_mls and bag.mls_id == user.mls_location_id)


def can_view_receipt_weight(user, bag) -> bool:
    return can_view_bag(user, bag) and (user.is_fps or user.is_auditor)


def can_view_reconciliation(user, bag) -> bool:
    return bool(user.is_auditor and can_view_bag(user, bag))


def visible_dispatch(user, bag):
    if not can_view_dispatch_weight(user, bag):
        return None
    return DispatchRecord.query.filter_by(bag_pk=bag.id).first()


def visible_receipt(user, bag):
    if not can_view_receipt_weight(user, bag):
        return None
    return ReceiptRecord.query.filter_by(bag_pk=bag.id).first()


def latest_receipt_amendment(bag):
    return (ReceiptAmendment.query.filter_by(bag_pk=bag.id)
            .filter(ReceiptAmendment.tx_id.isnot(None))
            .order_by(ReceiptAmendment.id.desc()).first())


def effective_receipt(bag):
    return latest_receipt_amendment(bag) or ReceiptRecord.query.filter_by(bag_pk=bag.id).first()


def can_correct_receipt(user, bag) -> bool:
    if not user.is_fps or not can_view_bag(user, bag) or bag.fps_id != user.fps_location_id:
        return False
    receipt = ReceiptRecord.query.filter_by(bag_pk=bag.id).first()
    if receipt is None or receipt.tx_id is None:
        return False
    if BlockchainTransaction.query.filter_by(bag_pk=bag.id, status="PENDING").first():
        return False
    elapsed = (utcnow() - receipt.received_at).total_seconds()
    return 0 <= elapsed < FPS_RECEIPT_CORRECTION_MINUTES * 60


def visible_reconciliation(user, bag):
    if not can_view_reconciliation(user, bag):
        return None
    return ReconciliationRecord.query.filter_by(bag_pk=bag.id).first()


def bags_query_for(user):
    """Row-level scoping applied in SQL - operators never even load other locations' bags."""
    q = Bag.query
    if user.is_admin or user.is_auditor:
        return q
    if user.is_mls and user.mls_location_id is not None:
        return q.filter(Bag.mls_id == user.mls_location_id)
    if user.is_fps and user.fps_location_id is not None:
        return q.filter(Bag.fps_id == user.fps_location_id)
    return q.filter(db.false())
