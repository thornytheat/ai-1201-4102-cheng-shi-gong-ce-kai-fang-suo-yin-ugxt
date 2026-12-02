#!/usr/bin/env python3
"""回执复查/续行场景的可运行演示（只使用标准库与本仓库代码）。

场景：市民持“东门”路线的公厕指路回执回到原检索入口复查。通告确认东门封闭；
一份迟到的巡检记录证实西门已开，街区也核实了绕行路，但目录仍推荐东门；
唯一绕行路含台阶。系统需要在“停下等更正”与“给这张回执改道”之间裁决，
并且不能把走无障碍路线的人带到台阶前。

运行：

    PYTHONPATH=src python3 scripts/demo_receipt_recheck.py

脚本在临时数据目录中完成 播种目录 → 签发回执 → 三类复查 → 归属拒绝 →
幂等重试 的完整链路，不写仓库内任何持久化文件。
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from civic_facilities.contracts import FacilityNoticeReader, Rejected  # noqa: E402
from civic_facilities.portal import FacilityNoticeDesk  # noqa: E402

SAMPLE = ROOT / 'sample_data' / 'field_catalog.json'
RECHECK_AT = 1796103600


def evidence_bundle(*, step_free: bool, stairs: int = 14):
    return {
        'notices': [
            {
                'id': 'notice-east-closed',
                'entrance': 'east-gate',
                'state': 'closed',
                'confirmed': True,
                'authority': 'CIV-ENG-NOTICE-07',
                'announced_at': 1796101200,
                'source': 'municipal-notice',
            }
        ],
        'inspections': [
            {
                'id': 'patrol-west-late',
                'gate': 'west-gate',
                'status': 'open',
                'observed_at': 1796103000,      # 早于复查时刻
                'received_at': 1796103300,      # 但晚于目录发布/回执签发，即“迟到记录”
                'inspector': 'street-patrol',
                'source': 'field-log',
            }
        ],
        'detours': [
            {
                'id': 'block-bypass-west',
                'from': 'east-gate-corridor',
                'to': 'west-gate',
                'navigation_uri': '/walking/block-bypass-west',
                'distance_m': 620.0,
                'step_free': step_free is False and stairs == 0,
                'stairs': stairs,
                'has_steps': stairs > 0,
                'verified': True,
                'verified_by': 'neighborhood-block',
                'verified_at': 1796102400,
            }
        ],
        'directory': {'release': 1, 'recommends': ['east-gate'], 'corrected': False},
    }


def recheck_body(recheck_id: str, *, step_free: bool, **evidence_overrides):
    body = {
        'recheck_id': recheck_id,
        'at': RECHECK_AT,
        'receipt_request_id': 'east-trip-receipt',
        'entrance': 'east-gate',
        'options': {'step_free': step_free},
    }
    body.update(evidence_bundle(step_free=step_free))
    body.update(evidence_overrides)
    return body


def show(title, report):
    print(f'\n=== {title} ===')
    print(f"decision={report['decision']}  can_continue={report['can_continue']}  code={report['code']}")
    print(f"message: {report['message']}")
    if report['guidance']:
        for leg in report['guidance']:
            print(f"guidance -> entrance={leg['entrance']} route={leg['route']} "
                  f"step_free={leg['step_free_verified']} evidence={leg['evidence']}")
    if report.get('handoff'):
        print(f"handoff: {report['handoff']['team']} — {report['handoff']['action']}")
    print('reasons:', json.dumps(report['reasons'], ensure_ascii=False, sort_keys=True))
    print('continuation_receipt:', report['continuation_receipt'])


def main():
    sample = json.loads(SAMPLE.read_text(encoding='utf-8'))
    with tempfile.TemporaryDirectory(prefix='receipt-recheck-demo-') as folder:
        desk = FacilityNoticeDesk(Path(folder) / 'catalog.sqlite')
        desk.seed(SAMPLE)

        alice = FacilityNoticeReader('alice-walker', ('public',))
        bob = FacilityNoticeReader('bob-other', ('public',))

        issued = desk.search(sample['request'] | {'request_id': 'east-trip-receipt'}, alice)
        print(f"签发回执: state={issued['state']} release={issued['release']} "
              f"receipt={issued['receipt']} items={len(issued['items'])}")

        # 1) 走无障碍路线的市民：唯一绕行路有台阶 -> 停下等更正。
        hold = desk.recheck(recheck_body('rc-accessible-hold', step_free=True), alice)
        show('无障碍市民（绕行路含 14 级台阶）→ 停下等更正', hold)

        # 2) 无无障碍需求的市民：同一批证据 -> 仅为本张回执改道西门。
        reroute = desk.recheck(recheck_body('rc-walker-reroute', step_free=False), alice)
        show('普通行人（同一证据）→ 给这张回执改道西门', reroute)

        # 3) 无障碍市民但存在一条无台阶且街区核实的绕行路 -> 安全改道。
        accessible_ok = desk.recheck(
            recheck_body('rc-accessible-ok', step_free=True,
                         detours=[{**evidence_bundle(step_free=True)['detours'][0],
                                   'id': 'block-bypass-stepfree',
                                   'navigation_uri': '/walking/block-bypass-stepfree',
                                   'stairs': 0,
                                   'has_steps': False, 'step_free': True, 'distance_m': 700.0}]),
            alice)
        show('无障碍市民（另有无台阶核实绕行路）→ 安全改道', accessible_ok)

        # 4) 同一复查请求重试：必须只生效一次，返回与首次完全一致。
        replay = desk.recheck(recheck_body('rc-walker-reroute', step_free=False), alice)
        print('\n=== 幂等重试 ===')
        print('replay identical:', replay == reroute, '| persisted recheck rows:', desk.rechecks.ledger.count())

        # 5) 别人的回执不能拿来续用。
        print('\n=== 他人回执 ===')
        try:
            desk.recheck(recheck_body('rc-bob-attempt', step_free=True), bob)
        except Rejected as denied:
            print(f"拒绝: status={denied.status} code={denied.code} message={denied}")

        # 6) 同一 recheck_id 换内容重试 -> 冲突。
        try:
            desk.recheck(recheck_body('rc-walker-reroute', step_free=True), alice)
        except Rejected as denied:
            print(f"换内容重试: status={denied.status} code={denied.code}")

    print('\n演示完成。')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
