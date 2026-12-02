"""回执复查值班台服务：身份归属、回执核验、幂等台账与判定组装。"""

from hashlib import sha256

from ..contracts import FacilityNoticeReader, Rejected, decode, encode
from ..facility_releases.contracts import site_fingerprint
from .contracts import parse_recheck_body, receipt_digest, gate_key
from .engine import evaluate_decision
from .ledger import RecheckLedger


def catalog_context(desk):
    """Snapshot the current publication and any explicit gate recommendations."""
    edition = desk.site_registry.site_snapshot()
    recommends = []
    for record in edition.facility_notice_records:
        for key in ('entrance', 'gate', 'entry', 'entrance_id', 'gate_id', 'gate_name'):
            if key in record:
                normalized = gate_key(record[key])
                if normalized and normalized not in recommends:
                    recommends.append(normalized)
    return {'release': edition.site_edition_id,
            'live_release': edition.site_head_version,
            'recommends': recommends}


def resolve_receipt(db, request, actor_owner_key):
    """Resolve the presented receipt to the canonical issued document.

    Returns ``(document, reference, ownership)`` where ownership is one of
    ``ok`` (the ledger proves the same owner), ``mismatch`` (the receipt was
    issued to another reader), ``unbound`` (an inline credential unknown to this
    ledger), or ``missing`` (no receipt material at all).
    """
    ref = request.receipt_request_id
    if ref:
        row = db.execute('SELECT owner, response FROM decisions WHERE token=?', (ref,)).fetchone()
        if row is not None:
            document = decode(row[1])
            ownership = 'ok' if row[0] == actor_owner_key else 'mismatch'
            return document, ref, ownership

    if request.receipt_hash:
        for token, owner, payload in db.execute('SELECT token, owner, response FROM decisions').fetchall():
            document = decode(payload)
            if document.get('receipt') == request.receipt_hash:
                ownership = 'ok' if owner == actor_owner_key else 'mismatch'
                return document, token, ownership

    if isinstance(request.receipt, dict):
        document = request.receipt
        reference = document.get('request_id') if isinstance(document.get('request_id'), str) else ref
        return document, reference, 'unbound'

    return None, ref, 'missing'


class ReceiptRecheckService:
    """Bound to a :class:`civic_facilities.portal.FacilityNoticeDesk`."""

    def __init__(self, desk):
        self.desk = desk
        self.ledger = RecheckLedger(desk.path)

    def recheck(self, body, actor):
        return perform_recheck(self.desk, body, actor, ledger=self.ledger)


RecheckService = ReceiptRecheckService


def perform_recheck(desk, body, actor, ledger=None):
    """Execute one receipt recheck with exactly-once idempotency."""
    if not isinstance(actor, FacilityNoticeReader):
        raise Rejected('invalid-actor', '复查需要已识别的读者身份', 401)
    request = parse_recheck_body(body)
    actor_owner_key = actor.owner_key

    digest = site_fingerprint(['receipt-recheck', body])
    ledger = ledger or RecheckLedger(desk.path)

    with ledger.connections.transaction(write=True) as db:
        prior = db.execute(
            'SELECT owner, fingerprint, response FROM receipt_rechecks WHERE recheck_id=?',
            (request.recheck_id,)).fetchone()
        if prior is not None:
            if prior[0] != actor_owner_key or prior[1] != digest:
                raise Rejected('recheck-id-in-use',
                               '同一复查请求标识已用于不同主体或不同内容，请更换 recheck_id', 409)
            return decode(prior[2])

        receipt_doc, receipt_ref, ownership = resolve_receipt(db, request, actor_owner_key)
        if ownership == 'mismatch':
            raise Rejected('receipt-owner-mismatch',
                           '这张指路回执属于另一位读者，别人的回执不能拿来续用', 403)
        if ownership == 'missing':
            if request.receipt_request_id:
                raise Rejected('receipt-not-found',
                               '原检索入口的发布台账中查不到这张回执', 404)
            raise Rejected('receipt-required',
                           '复查必须携带原检索入口签发的指路回执', 422)
        if isinstance(receipt_doc, dict) and isinstance(receipt_doc.get('receipt'), str):
            if receipt_digest(receipt_doc) != receipt_doc['receipt']:
                raise Rejected('receipt-invalid', '回执凭据与内容不一致，回执可能已被改动', 409)

        catalog = catalog_context(desk)
        report = evaluate_decision(request, receipt_doc, catalog)
        original_credential = receipt_doc.get('receipt') if isinstance(receipt_doc, dict) else None
        report.update({
            'recheck_id': request.recheck_id,
            'recheck_request_id': request.recheck_id,
            'request_id': request.recheck_id,
            'receipt_request_id': receipt_ref,
            'receipt': original_credential or request.receipt_hash,
            'release': catalog['release'],
            'live_release': catalog['live_release'],
        })
        credential_body = {key: value for key, value in report.items() if key != 'continuation_receipt'}
        report['continuation_receipt'] = sha256(encode(credential_body).encode()).hexdigest()[:24]
        ledger.store(db, request.recheck_id, actor_owner_key, digest, receipt_ref, report, request.at)
        return report


# 命名别名：与值班台方法及不同测试/调用习惯保持一致。
recheck_receipt = perform_recheck
review_receipt = perform_recheck
