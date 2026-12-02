"""M8 回执复查与续行判定的回归测试。

覆盖任务叙述中的每条硬规则：

* 复查结论必须说清这趟路能否接着走（``can_continue``）；
* 别人的回执不能拿来续用（服务端按签发台账判定归属）；
* 通告确认原入口封闭后，续行指引不得再指向该入口；
* 同一复查请求重试只生效一次（幂等台账 + 冲突 409）；
* 东门封闭、迟到巡检证实西门开放、街区核实绕行路、目录仍推荐东门时，
  系统在“停下等更正”与“为这张回执改道”之间按证据与无障碍约束裁决。
"""

from concurrent.futures import ThreadPoolExecutor
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen
import json

from tests.fixtures_local import CatalogCase
from civic_facilities.contracts import FacilityNoticeReader, Rejected, encode
from civic_facilities.server import Credentials, make_server
from civic_facilities.receipt_recheck import (
    evaluate_continuation,
    parse_recheck_body,
    gate_key,
)
from civic_facilities.public_directory.recheck import evaluate_decision as shim_evaluate_decision

RECHECK_AT = 1796103600


def closure_notice(**over):
    record = {
        'id': 'notice-east-closed', 'kind': 'closure', 'entrance': 'east-gate',
        'state': 'closed', 'confirmed': True, 'authority': 'CIV-ENG-NOTICE-07',
        'announced_at': 1796101200, 'source': 'municipal-notice',
    }
    record.update(over)
    return record


def west_inspection(**over):
    record = {
        'id': 'patrol-west-late', 'gate': 'west-gate', 'status': 'open',
        'observed_at': 1796103000, 'received_at': 1796103300,
        'inspector': 'street-patrol', 'source': 'field-log',
    }
    record.update(over)
    return record


def stairs_detour(**over):
    record = {
        'id': 'block-bypass-west', 'from': 'east-gate-corridor', 'to': 'west-gate',
        'navigation_uri': '/walking/block-bypass-west', 'distance_m': 620.0,
        'step_free': False, 'stairs': 14, 'has_steps': True, 'verified': True,
        'verified_by': 'neighborhood-block', 'verified_at': 1796102400,
    }
    record.update(over)
    return record


def step_free_detour(**over):
    return stairs_detour(id='block-bypass-accessible',
                         navigation_uri='/walking/block-bypass-accessible',
                         distance_m=700.0, step_free=True, stairs=0, has_steps=False, **over)


def gate_body(recheck_id='rc-case', *, step_free=True, notices=None, inspections=None,
              detours=None, directory=None, receipt_ref='east-trip', at=RECHECK_AT, extra=None):
    body = {
        'recheck_id': recheck_id,
        'at': at,
        'receipt_request_id': receipt_ref,
        'entrance': 'east-gate',
        'options': {'step_free': step_free},
        'notices': [closure_notice()] if notices is None else notices,
        'inspections': [west_inspection()] if inspections is None else inspections,
        'detours': [stairs_detour()] if detours is None else detours,
        'directory': {'release': 1, 'recommends': ['east-gate'], 'corrected': False}
        if directory is None else directory,
    }
    if extra:
        body.update(extra)
    return body


def target_keys(legs):
    keys = set()
    for leg in legs or []:
        for field in ('entrance', 'alternative_entrance', 'destination'):
            if leg.get(field):
                keys.add(str(leg[field]))
    return keys


class TestReceiptRecheckDecision(CatalogCase):
    def setUp(self):
        super().setUp()
        self.alice = FacilityNoticeReader('alice-reader', ('public',))
        self.bob = FacilityNoticeReader('bob-reader', ('public',))
        self.receipt = self.portal.search(self.site_request_body(request_id='east-trip'), self.alice)
        self.assertEqual(self.receipt['state'], 'directory-live')

    def recheck(self, body, actor=None):
        return self.portal.recheck(body, actor or self.alice)

    def test_accessible_traveler_is_held_when_verified_detour_has_stairs(self):
        # 叙述的关键两难：无障碍路线的人不能被贸然改道到台阶前。
        report = self.recheck(gate_body('rc-accessible-hold', step_free=True))
        self.assertEqual(report['decision'], 'hold')
        self.assertEqual(report['state'], 'hold')
        self.assertEqual(report['verdict'], 'hold')
        self.assertFalse(report['can_continue'])
        self.assertFalse(report['continuable'])
        self.assertEqual(report['code'], 'accessible-detour-blocked-by-stairs')
        self.assertIn('step-free-unverified', report['reasons'])
        self.assertEqual(report['guidance'], [])
        self.assertEqual(report['walking_access'], [])
        self.assertEqual(report['forbidden_entrances'], ['east-gate'])
        self.assertIsNotNone(report['handoff'])
        self.assertTrue(report['handoff']['team'])
        self.assertEqual(report['blocked_alternatives'][0]['detour_id'], 'block-bypass-west')
        self.assertEqual(report['blocked_alternatives'][0]['stairs'], 14)
        self.assertIn('台阶', report['message'])
        # 硬规则：任何续行指引都不得指向已封闭的东门。
        self.assertNotIn('east-gate', target_keys(report['guidance']))

    def test_walker_gets_a_scoped_reroute_to_west_gate(self):
        report = self.recheck(gate_body('rc-walker-reroute', step_free=False))
        self.assertEqual(report['decision'], 'reroute')
        self.assertTrue(report['can_continue'])
        self.assertEqual(report['code'], 'verified-detour-reroute')
        self.assertEqual(report['alternative_entrance'], 'west-gate')
        self.assertEqual(len(report['guidance']), 1)
        leg = report['guidance'][0]
        self.assertEqual(leg['entrance'], 'west-gate')
        self.assertEqual(leg['replaces'], 'east-gate')
        self.assertEqual(leg['evidence']['closure_notice'], 'notice-east-closed')
        self.assertEqual(leg['evidence']['inspection'], 'patrol-west-late')
        self.assertEqual(leg['evidence']['detour'], 'block-bypass-west')
        self.assertFalse(leg['step_free_verified'])
        self.assertEqual(report['walking_access'][0]['entrance'], 'west-gate')
        reroute = report['reroute']
        self.assertEqual(reroute['scope'], 'this-receipt-only')
        self.assertFalse(reroute['directory_updated'])
        self.assertEqual(reroute['basis'], ['notice-east-closed', 'patrol-west-late', 'block-bypass-west'])
        self.assertIn('directory-still-recommends-closed-entrance', report['warnings'])
        self.assertEqual(len(report['continuation_receipt']), 24)
        self.assertNotEqual(report['continuation_receipt'], self.receipt['receipt'])
        self.assertIn('东门', report['message'])
        self.assertIn('西门', report['message'])
        # 输出守卫：改道指引只去西门，绝不带回东门。
        self.assertNotIn('east-gate', target_keys(report['guidance']))
        for closed in report['closed_entrances']:
            self.assertNotIn(closed, target_keys(report['walking_access']))

    def test_step_free_verified_detour_allows_accessible_reroute(self):
        body = gate_body('rc-accessible-ok', step_free=True, detours=[step_free_detour()])
        report = self.recheck(body)
        self.assertEqual(report['decision'], 'reroute')
        self.assertTrue(report['can_continue'])
        self.assertEqual(report['alternative_entrance'], 'west-gate')
        self.assertTrue(report['guidance'][0]['step_free_verified'])
        self.assertEqual(report['guidance'][0]['stairs'], 0)

    def test_no_confirmed_closure_continues_the_original_receipt(self):
        report = self.recheck(gate_body('rc-continue', notices=[]))
        self.assertEqual(report['decision'], 'continue')
        self.assertTrue(report['can_continue'])
        self.assertEqual(report['code'], 'receipt-route-still-open')
        self.assertGreaterEqual(len(report['walking_access']), 1)
        self.assertTrue(all(leg['route'].startswith('/walking/') for leg in report['walking_access']))
        self.assertEqual(report['guidance'][0]['kind'], 'issued-route')
        self.assertIsNone(report['handoff'])

    def test_unconfirmed_closure_notice_does_not_block_continuation(self):
        report = self.recheck(gate_body('rc-unconfirmed', notices=[closure_notice(confirmed=False)]))
        self.assertEqual(report['decision'], 'continue')
        self.assertTrue(report['can_continue'])

    def test_other_readers_receipt_cannot_be_reused(self):
        body = gate_body('rc-bob-attempt')
        with self.assertRaises(Rejected) as denial:
            self.recheck(body, self.bob)
        self.assertEqual(denial.exception.code, 'receipt-owner-mismatch')
        self.assertEqual(denial.exception.status, 403)
        # 被拒绝的复查不得留下任何生效记录。
        self.assertIsNone(self.portal.rechecks.ledger.lookup('rc-bob-attempt'))

    def test_printed_receipt_credential_also_binds_owner(self):
        body_alice = gate_body('rc-hash-alice', receipt_ref=None,
                               extra={'receipt': self.receipt['receipt']})
        report = self.recheck(body_alice, self.alice)
        self.assertEqual(report['decision'], 'hold')
        body_bob = gate_body('rc-hash-bob', receipt_ref=None,
                             extra={'receipt': self.receipt['receipt']})
        with self.assertRaises(Rejected) as denial:
            self.recheck(body_bob, self.bob)
        self.assertEqual(denial.exception.code, 'receipt-owner-mismatch')

    def test_same_recheck_request_retries_exactly_once(self):
        body = gate_body('rc-once', step_free=False)
        first = self.recheck(body)
        second = self.recheck(dict(body))
        self.assertEqual(first, second)
        stored = self.portal.rechecks.ledger.lookup('rc-once')
        self.assertIsNotNone(stored)
        self.assertEqual(self.portal.rechecks.ledger.count(), 1)

    def test_concurrent_retries_share_one_persisted_recheck(self):
        body = gate_body('rc-concurrent', step_free=False)
        with ThreadPoolExecutor(max_workers=4) as workers:
            replies = list(workers.map(lambda _: self.recheck(dict(body)), range(4)))
        self.assertTrue(all(replies[0] == reply for reply in replies[1:]))
        self.assertEqual(self.portal.rechecks.ledger.count(), 1)

    def test_same_recheck_id_with_different_content_conflicts(self):
        self.recheck(gate_body('rc-id-conflict', step_free=True))
        with self.assertRaises(Rejected) as denial:
            self.recheck(gate_body('rc-id-conflict', step_free=False))
        self.assertEqual(denial.exception.code, 'recheck-id-in-use')
        self.assertEqual(denial.exception.status, 409)

    def test_future_inspection_is_masked_instead_of_raising(self):
        body = gate_body('rc-future-inspection',
                         inspections=[west_inspection(observed_at=RECHECK_AT + 1000)])
        report = self.recheck(body)
        self.assertEqual(report['decision'], 'hold')
        self.assertEqual(report['code'], 'alternative-opening-unverified')
        self.assertEqual(report['evidence']['ignored'][0]['reason'], 'inspection-from-future')

    def test_untrusted_inspection_source_is_excluded(self):
        body = gate_body('rc-untrusted-source',
                         extra={'trusted_inspection_sources': ['official-patrol-channel']})
        report = self.recheck(body)
        self.assertEqual(report['decision'], 'hold')
        self.assertEqual(report['evidence']['ignored'][0]['reason'], 'inspection-source-untrusted')

    def test_unverified_detour_cannot_drive_a_reroute(self):
        body = gate_body('rc-unverified-detour', step_free=False,
                         detours=[stairs_detour(verified=False, verified_by=None)])
        report = self.recheck(body)
        self.assertEqual(report['decision'], 'hold')
        self.assertEqual(report['code'], 'detour-not-neighborhood-verified')
        self.assertEqual(report['guidance'], [])

    def test_recheck_result_survives_reopening_the_data_directory(self):
        body = gate_body('rc-persist', step_free=False)
        first = self.recheck(body)
        reopened = type(self.portal)(self.path)
        second = reopened.recheck(dict(body), self.alice)
        self.assertEqual(first, second)

    def test_envelope_validation_uses_structured_errors(self):
        with self.assertRaises(Rejected) as denial:
            self.portal.recheck({'at': RECHECK_AT, 'receipt_request_id': 'east-trip'}, self.alice)
        self.assertEqual(denial.exception.code, 'invalid-recheck-id')
        with self.assertRaises(Rejected) as denial:
            self.portal.recheck({'recheck_id': 'bad-at', 'at': 'soon'}, self.alice)
        self.assertEqual(denial.exception.code, 'invalid-integer')
        with self.assertRaises(Rejected) as denial:
            self.portal.recheck(gate_body('rc-no-receipt', receipt_ref='missing-token'), self.alice)
        self.assertEqual(denial.exception.code, 'receipt-not-found')

    def test_pure_engine_and_public_directory_shim_agree(self):
        body = gate_body('rc-pure')
        pure = evaluate_continuation(body)
        parsed = parse_recheck_body(body)
        shimmed = shim_evaluate_decision(parsed)
        self.assertEqual(pure['decision'], 'hold')
        self.assertEqual(shimmed['decision'], pure['decision'])
        self.assertEqual(pure['can_continue'], shimmed['can_continue'])

    def test_continuation_receipt_is_self_consistent(self):
        report = self.recheck(gate_body('rc-credential', step_free=False))
        credential = report.pop('continuation_receipt')
        from hashlib import sha256
        rebuilt = sha256(encode(report).encode()).hexdigest()[:24]
        self.assertEqual(credential, rebuilt)
        report['continuation_receipt'] = credential

    def test_gate_identifiers_accept_uri_and_chinese_forms(self):
        self.assertEqual(gate_key('/walking/east-gate'), 'east-gate')
        self.assertEqual(gate_key('东门'), 'east-gate')
        self.assertEqual(gate_key('East Gate'), 'east-gate')
        self.assertEqual(gate_key('west_gate'), 'west-gate')
        self.assertEqual(gate_key({'gate': '西门入口'}), 'west-gate')

    def test_merged_receipt_body_is_accepted_at_the_desk(self):
        # 调用方把整张签发回执与复查证据合并成一个请求体。
        merged = dict(self.receipt)
        merged.update(gate_body('rc-merged', receipt_ref=None))
        report = self.portal.recheck(merged, self.alice)
        self.assertEqual(report['decision'], 'hold')
        self.assertFalse(report['can_continue'])
        self.assertEqual(report['receipt_request_id'], 'east-trip')

    def test_pure_engine_derives_accessibility_from_receipt_leg(self):
        receipt_doc = {
            'request_id': 'synthetic-trip', 'state': 'directory-live', 'release': 1,
            'walking_access': [
                {'record': 'east-stop', 'route': '/walking/east-gate',
                 'step_free_verified': True, 'entrance': '东门'},
            ],
            'items': [{'navigation_facility': 'east-stop'}],
        }
        body = dict(receipt_doc)
        body.update({
            'recheck_id': 'rc-derived-access', 'at': RECHECK_AT,
            'options': {},
            'notices': [closure_notice(gate='/walking/east-gate')],
            'inspections': [west_inspection(gate='西门')],
            'detours': [stairs_detour(to='西门')],
        })
        report = evaluate_continuation(body)
        self.assertTrue(report['step_free_required'])
        self.assertEqual(report['decision'], 'hold')
        self.assertEqual(report['code'], 'accessible-detour-blocked-by-stairs')


class TestReceiptRecheckHttp(CatalogCase):
    def setUp(self):
        super().setUp()
        authority = Credentials('runtime-proof-key', ())
        self.http = make_server(self.portal, credentials=authority)
        thread = Thread(target=self.http.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 1)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.origin = f'http://127.0.0.1:{self.http.server_port}'

    def call(self, path, data=None, credential=None):
        headers = {'Content-Type': 'application/json'} if data is not None else {}
        if credential:
            headers['Authorization'] = 'Bearer ' + credential
        payload = None if data is None else json.dumps(data).encode()
        request = Request(self.origin + path, data=payload, headers=headers)
        try:
            response = urlopen(request, timeout=3)
        except HTTPError as error:
            response = error
        with response:
            return response.status, json.load(response)

    def test_routes_expose_recheck_endpoints(self):
        status, inventory = self.call('/routes')
        self.assertEqual(status, 200)
        self.assertIn('/api/receipts/recheck', inventory['routes']['POST'])
        self.assertIn('/api/facilities/recheck', inventory['routes']['POST'])

    def test_http_recheck_hold_and_alias_reroute(self):
        status, issued = self.call('/api/facilities/find',
                                   self.site_request_body(request_id='http-east-trip'))
        self.assertEqual(status, 200, issued)
        status, held = self.call('/api/receipts/recheck',
                                 gate_body('http-rc-hold', receipt_ref='http-east-trip'))
        self.assertEqual(status, 200, held)
        self.assertEqual(held['decision'], 'hold')
        self.assertFalse(held['can_continue'])
        status, rerouted = self.call('/api/facilities/recheck',
                                     gate_body('http-rc-reroute', step_free=False,
                                               receipt_ref='http-east-trip'))
        self.assertEqual(status, 200, rerouted)
        self.assertEqual(rerouted['decision'], 'reroute')
        self.assertEqual(rerouted['alternative_entrance'], 'west-gate')

    def test_http_recheck_rejects_another_credential_receipt(self):
        status, issued = self.call('/api/facilities/find',
                                   self.site_request_body(request_id='admin-east-trip'),
                                   'runtime-proof-key')
        self.assertEqual(status, 200, issued)
        status, denied = self.call('/api/receipts/recheck',
                                   gate_body('http-rc-bob', receipt_ref='admin-east-trip'))
        self.assertEqual((status, denied['error']), (403, 'receipt-owner-mismatch'))

    def test_http_recheck_retry_is_idempotent(self):
        self.call('/api/facilities/find', self.site_request_body(request_id='http-once-trip'))
        body = gate_body('http-rc-once', step_free=False, receipt_ref='http-once-trip')
        first_status, first = self.call('/api/receipts/recheck', body)
        second_status, second = self.call('/api/receipts/recheck', body)
        self.assertEqual((first_status, second_status), (200, 200))
        self.assertEqual(first, second)
