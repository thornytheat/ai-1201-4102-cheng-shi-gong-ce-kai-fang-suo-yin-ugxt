
from ..contracts import Rejected, decode, encode, identifier, integer, object_value
from .contracts import FacilityNoticeAmendment, site_fingerprint
from .index_storage import Connections, drop_record, copy_site_index, open_site_release, replace_record, site_policy_at, tip


def check_site_base(expected_site_version, current_site):
    if expected_site_version != current_site:
        raise Rejected('stale-base', f'amendment based on {expected_site_version}; current revision is {current_site}', 409)


def previous_operation(db, site_token, digest):
    facility_notice = db.execute('SELECT fingerprint,response FROM operations WHERE token=?', (site_token,)).fetchone()
    if facility_notice is not None and facility_notice[0] != digest:
        raise Rejected('operation-id-in-use', 'operation_id was used for a different change', 409)
    return decode(facility_notice[1]) if facility_notice else None


class FacilityNoticeRegister:
    def __init__(self, path, site_tokenizer, *, retire_facility_notice_withdrawals=False, validate=None):
        self.site_connections = Connections(path)
        self.site_tokenizer = site_tokenizer
        self.retire_facility_notice_withdrawals = retire_facility_notice_withdrawals
        self.validate = validate

    def current_site(self):
        with self.site_connections.transaction() as db:
            return tip(db)

    def site_snapshot(self, site_edition_id=None):
        with self.site_connections.transaction() as db:
            return open_site_release(db, site_edition_id)

    def publish(self, site_request_body):
        change = FacilityNoticeAmendment.from_body(site_request_body)
        digest = site_fingerprint(['publish', site_request_body])
        with self.site_connections.transaction(write=True) as db:
            repeated = previous_operation(db, change.operation_id, digest)
            if repeated is not None:
                return repeated
            current_site = tip(db)
            check_site_base(change.site_version, current_site)
            site_number = current_site + 1
            for facility_notice in change.upserts:
                if db.execute('SELECT 1 FROM revoked WHERE item=?', (facility_notice['id'],)).fetchone():
                    raise Rejected('record-revoked', 'a permanently withdrawn identifier cannot be reused', 409)
            site_rules = site_policy_at(db, current_site) | change.site_rules
            if self.validate is not None:
                self.validate(site_rules)
            copy_site_index(db, current_site, site_number)
            for facility_notice in change.upserts:
                replace_record(db, site_number, facility_notice, self.site_tokenizer)
            for key in (*change.withdrawals, *change.revocations):
                drop_record(db, site_number, key)
            retire = (*change.revocations, *change.withdrawals) if self.retire_facility_notice_withdrawals else change.revocations
            db.executemany('INSERT OR IGNORE INTO revoked VALUES (?,?)', ((key, site_number) for key in retire))
            site_counts = {'upserted': len(change.upserts), 'withdrawn': len(change.withdrawals), 'retired': len(retire)}
            db.execute('INSERT INTO revisions VALUES (?,?,?,?)', (site_number, current_site, encode(site_rules), 'publish'))
            return self._operation(db, change.operation_id, digest, site_number, current_site, site_counts)

    def rollback(self, site_request_body):
        site_request_body = object_value(site_request_body, 'rollback')
        if set(site_request_body) != {'base', 'operation_id', 'to'}:
            raise Rejected('invalid-rollback', 'rollback requires base, operation_id and to')
        site_operation = identifier(site_request_body['operation_id'], 'operation_id')
        base = integer(site_request_body['base'], 'base')
        site_target = integer(site_request_body['to'], 'to', 1)
        digest = site_fingerprint(['rollback', site_request_body])
        with self.site_connections.transaction(write=True) as db:
            repeated = previous_operation(db, site_operation, digest)
            if repeated is not None:
                return repeated
            open_site_transaction = tip(db)
            check_site_base(base, open_site_transaction)
            site_rules = site_policy_at(db, site_target)
            if site_target >= open_site_transaction:
                raise Rejected('invalid-rollback', 'rollback requires an earlier revision')
            next_site_version = open_site_transaction + 1
            copy_site_index(db, site_target, next_site_version)
            db.execute('INSERT INTO revisions VALUES (?,?,?,?)', (next_site_version, site_target, encode(site_rules), 'rollback'))
            return self._operation(db, site_operation, digest, next_site_version, site_target, {'rollback_from': open_site_transaction})

    @staticmethod
    def _operation(db, site_token, digest, site_number, parent, details):
        site_response = {'revision': site_number, 'parent': parent} | details
        db.execute('INSERT INTO operations VALUES (?,?,?)', (site_token, digest, encode(site_response)))
        return site_response

    def decide(self, public_access_need, site_request_body, evaluate_site):
        owner = public_access_need.actor.owner_key
        site_payload = site_fingerprint(site_request_body)
        with self.site_connections.transaction(write=True) as db:
            site_edition = open_site_release(db, public_access_need.site_edition_id)
            if not site_edition.site_edition_id:
                raise Rejected('catalog-empty', 'load a publication first', 503)
            prior_site_entry = db.execute('SELECT owner,fingerprint,head,response FROM decisions WHERE token=?',
                                  (public_access_need.site_token,)).fetchone()
            if prior_site_entry:
                if prior_site_entry[:3] != (owner, site_payload, site_edition.site_head_version):
                    raise Rejected('decision-id-in-use', 'choose a new request_id', 409)
                return decode(prior_site_entry[3])
            prior_site_receipt = None
            if public_access_need.previous:
                facility_notice = db.execute('SELECT response FROM decisions WHERE token=? AND owner=?',
                                 (public_access_need.previous, owner)).fetchone()
                prior_site_receipt = decode(facility_notice[0]) if facility_notice else None
            site_reply = evaluate_site(site_edition, None, prior_site_receipt)
            db.execute('INSERT INTO decisions VALUES (?,?,?,?,?,?)',
                       (public_access_need.site_token, owner, site_payload, site_edition.site_edition_id, site_edition.site_head_version, encode(site_reply)))
        return site_reply
