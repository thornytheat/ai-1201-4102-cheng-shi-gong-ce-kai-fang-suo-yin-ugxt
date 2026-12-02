"""回执复查的纯判定引擎。

输入已解析/归一化的 :class:`RecheckRequest` 与（可选的）签发回执文档和当前
目录快照上下文，输出可序列化的复查报告。引擎不碰数据库、不做身份判定，因此
既可以被值班台服务层持久化调用，也可以被测试直接调用。

判定不变量（对应任务中的硬性规则）：

1. 报告必须显式给出 ``can_continue``，说清这趟路能否接着走；
2. 原入口一旦有生效的确认封闭通告，任何 ``guidance`` 腿都不得指向该入口
   （输出前有最终守卫，违反即 500）；
3. 改道只使用“时效内巡检证实开放 + 街区核实绕行路”两类证据同时齐备的
   替代路线；
4. 旅行者需要无障碍时，含台阶或无障碍未核实的绕行路不得作为改道去向，
   此时判定为 ``hold``（停下等更正），而不是把人带到台阶前。
"""

from math import ceil

from ..contracts import Rejected
from .contracts import (
    CONTINUE,
    HOLD,
    REROUTE,
    RecheckRequest,
    as_record_list,
    gate_key,
    parse_recheck_body,
)


def _counts(codes):
    counts = {}
    for code in codes:
        counts[code] = counts.get(code, 0) + 1
    return dict(sorted(counts.items()))


def _zh_gate(key):
    return {
        'east-gate': '东门',
        'west-gate': '西门',
        'south-gate': '南门',
        'north-gate': '北门',
        'main-gate': '正门',
    }.get(key, key)


def directory_recommendation_keys(req, catalog):
    """Normalize the directory's currently recommended entrances."""
    raw_values = []
    directory = req.directory or {}
    for field in ('recommends', 'recommended_entrances', 'entrances', 'recommended', 'recommendation', 'gates'):
        if field in directory and directory[field] is not None:
            raw_values.append(directory[field])
    keys = []
    for raw in raw_values:
        for item in as_record_list(raw) if isinstance(raw, (list, dict)) else [raw]:
            key = gate_key(item)
            if key and key not in keys:
                keys.append(key)
    if catalog:
        for item in catalog.get('recommends', ()) or ():
            key = gate_key(item)
            if key and key not in keys:
                keys.append(key)
    return keys


def resolve_step_free(req, receipt_doc):
    """Decide whether this trip requires a step-free continuation.

    Explicit recheck options win; otherwise a referenced receipt leg's verified
    accessibility is used; finally a receipt whose every walking leg is
    step-free verified is treated as an accessible trip.
    """
    if req.step_free_required is not None:
        return bool(req.step_free_required)
    leg_ref = req.raw.get('route') or req.raw.get('record') or req.raw.get('navigation_facility') \
        or req.options.get('route') or req.options.get('record') or req.options.get('navigation_facility')
    legs = (receipt_doc or {}).get('walking_access')
    if not isinstance(legs, list):
        return False
    if leg_ref:
        for leg in legs:
            if not isinstance(leg, dict):
                continue
            if leg.get('route') == leg_ref or leg.get('record') == leg_ref \
                    or leg.get('navigation_facility') == leg_ref or gate_key(leg.get('entrance')) == gate_key(leg_ref):
                return leg.get('step_free_verified') is True
    verified = [leg for leg in legs if isinstance(leg, dict)]
    return bool(verified) and all(leg.get('step_free_verified') is True for leg in verified)


def receipt_guidance_legs(receipt_doc):
    """Extract continuation legs from an issued receipt in the known shape."""
    legs = []
    if not isinstance(receipt_doc, dict):
        return legs
    candidates = receipt_doc.get('walking_access')
    if not isinstance(candidates, list):
        candidates = receipt_doc.get('guidance') or receipt_doc.get('continuation') or receipt_doc.get('routes') or []
    for leg in candidates:
        if not isinstance(leg, dict):
            continue
        entrance = gate_key(leg.get('entrance') or leg.get('gate') or leg.get('destination')
                            or leg.get('target_entrance') or leg.get('route') or leg.get('navigation_uri'))
        legs.append({
            'kind': leg.get('kind') or 'issued-route',
            'record': leg.get('record') or leg.get('navigation_facility'),
            'entrance': entrance,
            'route': leg.get('route') or leg.get('navigation_uri'),
            'navigation_uri': leg.get('navigation_uri') or leg.get('route'),
            'approach_meters': leg.get('approach_meters') if leg.get('approach_meters') is not None else leg.get('approach_m'),
            'arrival_at': leg.get('arrival_at'),
            'step_free_verified': leg.get('step_free_verified') is True,
        })
    return legs


def _active_closures(req):
    """Map entrance key -> the authoritative active closure notice."""
    now = req.at
    closures = {}
    for notice in req.notices:
        if not notice.closed or not notice.confirmed or notice.entrance is None:
            continue
        if notice.announced_at is not None and notice.announced_at > now:
            continue
        if notice.reopened_at is not None and notice.reopened_at <= now:
            continue
        previous = closures.get(notice.entrance)
        rank = (notice.announced_at or 0, notice.id)
        if previous is None or rank > (previous.announced_at or 0, previous.id):
            closures[notice.entrance] = notice
    return closures


def _open_gates(req):
    """Map entrance key -> valid timely open inspection records."""
    opened = {}
    closed_observed = {}
    for inspection in req.inspections:
        if inspection.entrance is None:
            continue
        if inspection.open:
            opened.setdefault(inspection.entrance, []).append(inspection)
        else:
            closed_observed.setdefault(inspection.entrance, []).append(inspection)
    for records in opened.values():
        records.sort(key=lambda item: (item.observed_at or 0, item.id))
    return opened, closed_observed


def _detour_links_entrance(detour, original):
    raw = detour.raw
    linkage = []
    for key in ('replaces', 'for_entrance', 'serves', 'closed_entrance', 'target_closed', 'related_entrance'):
        if key in raw:
            linkage.append(gate_key(raw[key]))
    return original in linkage or detour.start == original or original in detour.nodes


def _reroute_leg(detour, inspection, closure, req, step_free_required):
    distance = detour.distance_m
    arrival = None
    if distance is not None:
        arrival = req.at + max(1, ceil(distance / 1.1))
    safe = detour.step_free_safe
    guidance = {
        'kind': 'receipt-reroute',
        'record': detour.id,
        'detour_id': detour.id,
        'entrance': detour.destination,
        'alternative_entrance': detour.destination,
        'from_entrance': detour.start or closure.entrance,
        'route': detour.route or f'/walking/{detour.id}',
        'navigation_uri': detour.route,
        'approach_meters': distance,
        'arrival_at': arrival,
        'step_free_verified': safe if step_free_required else detour.step_free_state == 'yes',
        'stairs': detour.stairs,
        'has_steps': detour.has_steps,
        'verification': {'verified_by': detour.verified_by, 'at': detour.raw.get('verified_at')},
        'evidence': {
            'closure_notice': closure.id,
            'inspection': inspection.id,
            'detour': detour.id,
        },
        'replaces': closure.entrance,
        'scope': 'this-receipt-only',
    }
    walking = {
        'record': detour.id,
        'route': detour.route or f'/walking/{detour.id}',
        'approach_meters': distance,
        'arrival_at': arrival,
        'step_free_verified': detour.step_free_state == 'yes',
        'entrance': detour.destination,
    }
    return guidance, walking


def _handoff(message):
    return {'team': '便民目录值班员', 'action': message}


def evaluate_decision(req, receipt_doc=None, catalog=None):
    """Produce the auditable recheck report for a parsed request."""
    receipt_doc = receipt_doc if receipt_doc is not None else req.receipt
    now = req.at
    closures = _active_closures(req)
    open_gates, closed_observed = _open_gates(req)
    receipt_legs = receipt_guidance_legs(receipt_doc)
    receipt_gate_targets = [leg['entrance'] for leg in receipt_legs if leg['entrance']]

    # 确定“原入口”：显式指定 > 回执路线实际指向且被封闭的入口 > 唯一被封闭入口。
    original = req.original_entrance
    blocked_receipt_targets = [key for key in receipt_gate_targets if key in closures]
    if original not in closures:
        if blocked_receipt_targets:
            original = blocked_receipt_targets[0]
        elif original is None and len(closures) == 1:
            original = next(iter(closures))

    step_free_required = resolve_step_free(req, receipt_doc)
    recommended_keys = directory_recommendation_keys(req, catalog)
    receipt_release = (receipt_doc or {}).get('release') if isinstance(receipt_doc, dict) else None
    catalog_release = (catalog or {}).get('release')
    directory_corrected = bool((req.directory or {}).get('corrected') or (catalog or {}).get('corrected'))
    directory_stale = original in closures and (
        original in recommended_keys
        or (not directory_corrected and catalog_release is not None and receipt_release is not None
            and catalog_release == receipt_release)
    )

    evidence_summary = {
        'closure_notices': [
            {'id': notice.id, 'entrance': notice.entrance, 'announced_at': notice.announced_at,
             'source': notice.source, 'confirmed': notice.confirmed}
            for notice in sorted(req.notices, key=lambda n: n.id) if notice.confirmed
        ],
        'inspections': [
            {'id': item.id, 'entrance': item.entrance, 'open': item.open,
             'observed_at': item.observed_at, 'received_at': item.received_at, 'source': item.source}
            for item in sorted(req.inspections, key=lambda i: i.id)
        ],
        'detours': [
            {'id': item.id, 'from': item.start, 'to': item.destination, 'verified': item.verified,
             'verified_by': item.verified_by, 'step_free_state': item.step_free_state, 'stairs': item.stairs}
            for item in sorted(req.detours, key=lambda d: d.id)
        ],
        'ignored': list(req.ignored),
    }

    base = {
        'at': now,
        'checked_at': now,
        'original_entrance': original,
        'closed_entrances': sorted(closures),
        'forbidden_entrances': sorted(closures),
        'step_free_required': step_free_required,
        'directory_stale': bool(directory_stale),
        'evidence': evidence_summary,
        'warnings': [],
    }

    # ---- 没有生效封闭：原回执路线可以接着走 ---------------------------------
    if original not in closures:
        reason_codes = ['receipt-route-still-open']
        if req.ignored:
            reason_codes.append('some-evidence-masked')
        guidance = [dict(leg) for leg in receipt_legs]
        walking = [
            {'record': leg['record'], 'route': leg['route'], 'approach_meters': leg['approach_meters'],
             'arrival_at': leg['arrival_at'], 'step_free_verified': leg['step_free_verified']}
            for leg in receipt_legs if leg['route']
        ]
        message = (f'复查通过：回执指向的{_zh_gate(original) if original else "原路线"}'
                   '没有生效的封闭通告，这趟路可以按原回执继续走。')
        if directory_stale:
            base['warnings'].append('directory-recommendation-stale')
        report = {
            **base,
            'state': CONTINUE, 'decision': CONTINUE, 'verdict': CONTINUE,
            'continuation': CONTINUE, 'action': CONTINUE, 'outcome': CONTINUE,
            'can_continue': True, 'continuable': True, 'trip_can_continue': True,
            'code': 'receipt-route-still-open', 'primary_code': 'receipt-route-still-open',
            'reason_codes': reason_codes, 'reasons': _counts(reason_codes),
            'message': message, 'summary': message,
            'guidance': guidance, 'continuations': guidance, 'routes': guidance,
            'walking_access': walking,
            'alternative_entrance': None, 'reroute': None,
            'candidate_alternatives': [], 'blocked_alternatives': [],
            'handoff': None,
        }
        _assert_guidance_safe(report, closures)
        return with_response_aliases(report)

    # ---- 原入口已确认封闭：寻找“巡检开放 + 街区核实绕行”的安全替代 ----------
    closure = closures[original]
    candidates = []
    blocked_access = []
    for detour in req.detours:
        dest = detour.destination
        if not detour.verified or dest is None:
            continue
        if dest in closures:
            continue
        inspections = open_gates.get(dest)
        if not inspections:
            continue
        inspection = sorted(inspections, key=lambda item: (item.observed_at or 0, item.id))[-1]
        linked = _detour_links_entrance(detour, original)
        candidate = {
            'detour': detour, 'inspection': inspection, 'linked': linked,
            'sort_key': (0 if linked else 1, 0 if detour.step_free_safe else 1,
                         detour.stairs, detour.distance_m if detour.distance_m is not None else 1e12, detour.id),
        }
        if step_free_required and not detour.step_free_safe:
            blocked_access.append({
                'detour_id': detour.id, 'destination': dest, 'stairs': detour.stairs,
                'has_steps': detour.has_steps, 'step_free_state': detour.step_free_state,
                'verified_by': detour.verified_by, 'reason': 'accessible-detour-not-step-free',
            })
            continue
        candidates.append(candidate)

    if candidates:
        candidates.sort(key=lambda item: item['sort_key'])
        chosen = candidates[0]
        detour, inspection = chosen['detour'], chosen['inspection']
        guidance_leg, walking_leg = _reroute_leg(detour, inspection, closure, req, step_free_required)
        reason_codes = ['original-entrance-closed', 'late-inspection-confirms-open',
                        'neighborhood-detour-verified', 'per-receipt-reroute-issued']
        if step_free_required:
            reason_codes.append('step-free-route-preserved' if detour.step_free_safe else 'accessibility-checked')
        if directory_stale:
            reason_codes.append('directory-recommendation-stale')
            base['warnings'].append('directory-still-recommends-closed-entrance')
        base['warnings'].append('reroute-scoped-to-this-receipt')
        access_note = ('绕行路为无障碍路线' if detour.step_free_safe and step_free_required
                       else ('绕行路含台阶，仅适用于无无障碍需求的行人' if detour.stairs or detour.has_steps
                             else '绕行路无障碍状态未单独标注'))
        message = (
            f'原入口{_zh_gate(original)}已由通告 {closure.id} 确认封闭，旧回执不得再通往该处。'
            f'迟到的巡检记录 {inspection.id} 证实{_zh_gate(detour.destination)}已开放，'
            f'街区已核实绕行路 {detour.id}（{access_note}）。'
            '系统已仅为这张回执改道，请按新指引经替代入口续行；目录更正前该改道不生效于其他回执。'
        )
        reroute_block = {
            'from': original, 'to': detour.destination, 'detour_id': detour.id,
            'inspection_id': inspection.id, 'closure_notice_id': closure.id,
            'scope': 'this-receipt-only', 'directory_updated': False,
            'step_free_safe': detour.step_free_safe, 'stairs': detour.stairs,
            'basis': [closure.id, inspection.id, detour.id],
        }
        report = {
            **base,
            'state': REROUTE, 'decision': REROUTE, 'verdict': REROUTE,
            'continuation': REROUTE, 'action': REROUTE, 'outcome': REROUTE,
            'can_continue': True, 'continuable': True, 'trip_can_continue': True,
            'code': 'verified-detour-reroute', 'primary_code': 'verified-detour-reroute',
            'reason_codes': reason_codes, 'reasons': _counts(reason_codes),
            'message': message, 'summary': message,
            'guidance': [guidance_leg], 'continuations': [guidance_leg], 'routes': [guidance_leg],
            'walking_access': [walking_leg],
            'alternative_entrance': detour.destination, 'reroute': reroute_block,
            'candidate_alternatives': [
                {'detour_id': item['detour'].id, 'destination': item['detour'].destination,
                 'step_free_state': item['detour'].step_free_state, 'stairs': item['detour'].stairs}
                for item in candidates
            ],
            'blocked_alternatives': blocked_access,
            'handoff': None,
        }
        _assert_guidance_safe(report, closures)
        return with_response_aliases(report)

    # ---- 没有安全的已核实替代：停下等更正 -----------------------------------
    if blocked_access:
        primary = 'accessible-detour-blocked-by-stairs'
        reason_codes = ['original-entrance-closed', primary, 'step-free-unverified']
        detail = '现有绕行路含台阶或无障碍状态未核实'
        handoff_action = ('原入口已封闭，唯一已核实绕行路含台阶，不能把无障碍路线的人带到台阶前；'
                          '请等待目录更正与官方无障碍绕行指引，勿按旧回执前往封闭入口。')
    elif any(d.verified for d in req.detours):
        unverified_dest = [d.destination for d in req.detours if d.verified and d.destination]
        if unverified_dest and any(dest in closed_observed for dest in unverified_dest):
            primary = 'no-open-alternative'
            detail = '巡检显示备选入口同样关闭'
            reason_codes = ['original-entrance-closed', primary]
        else:
            primary = 'alternative-opening-unverified'
            detail = '已核实绕行路缺少时效内的开放巡检证据'
            reason_codes = ['original-entrance-closed', primary, 'inspection-required-for-alternative']
        handoff_action = ('原入口已封闭，替代入口的开放状态与绕行路证据尚未同时核实；'
                          '请在原地等待目录更正或值班员核实后的续行指引，勿前往封闭入口。')
    elif req.detours:
        primary = 'detour-not-neighborhood-verified'
        detail = '存在绕行路记录但未经街区核实'
        reason_codes = ['original-entrance-closed', primary, 'neighborhood-verification-required']
        handoff_action = ('原入口已封闭，绕行路尚未经街区核实；请等待目录更正与街区核实结果，'
                          '不要自行改道。')
    elif open_gates:
        primary = 'verified-detour-missing'
        detail = '巡检证实了开放入口，但没有街区核实的绕行路'
        reason_codes = ['original-entrance-closed', primary]
        handoff_action = ('原入口已封闭，虽有巡检证实其他入口开放，但缺少街区核实的绕行路；'
                          '请等待目录更正和绕行核实后再出发。')
    else:
        primary = 'insufficient-continuation-evidence'
        detail = '没有可用的开放巡检或绕行证据'
        reason_codes = ['original-entrance-closed', primary]
        handoff_action = ('原入口已封闭且暂无替代通行证据；请停下等待目录更正或值班员通知，'
                          '不要凭旧回执继续前往。')

    if directory_stale:
        reason_codes.append('directory-recommendation-stale')
        base['warnings'].append('directory-still-recommends-closed-entrance')
    if req.ignored:
        reason_codes.append('some-evidence-masked')

    message = (
        f'这趟路暂时不能接着走：原入口{_zh_gate(original)}已被通告 {closure.id} 确认封闭；'
        f'{detail}。系统判定停下等待目录更正，而不是贸然改道'
        + ('（尤其不能让无障碍路线的行人走含台阶的绕行路）。' if blocked_access or step_free_required else '。')
    )
    report = {
        **base,
        'state': HOLD, 'decision': HOLD, 'verdict': HOLD,
        'continuation': HOLD, 'action': HOLD, 'outcome': HOLD,
        'can_continue': False, 'continuable': False, 'trip_can_continue': False,
        'code': primary, 'primary_code': primary,
        'reason_codes': reason_codes, 'reasons': _counts(reason_codes),
        'message': message, 'summary': message,
        'guidance': [], 'continuations': [], 'routes': [], 'walking_access': [],
        'alternative_entrance': None, 'reroute': None,
        'candidate_alternatives': [],
        'blocked_alternatives': blocked_access,
        'handoff': _handoff(handoff_action),
    }
    _assert_guidance_safe(report, closures)
    return with_response_aliases(report)


def _assert_guidance_safe(report, closures):
    """Hard invariant: no continuation leg may target a confirmed-closed gate."""
    for leg in report.get('guidance', []):
        targets = [leg.get('entrance'), leg.get('alternative_entrance'), leg.get('destination')]
        for target in targets:
            key = gate_key(target)
            if key in closures:
                raise Rejected('continuation-guidance-unsafe',
                               f'续行指引不得指向已封闭入口 {key}', 500)
    for leg in report.get('walking_access', []):
        key = gate_key(leg.get('entrance') or leg.get('route'))
        # route 可能是 /walking/<facility> 而非门标识；只在它本身归一到封闭门键时拦截。
        if key in closures and '/' not in str(leg.get('route') or ''):
            raise Rejected('continuation-guidance-unsafe',
                           f'步行续行不得指向已封闭入口 {key}', 500)


def with_response_aliases(report):
    """Expose the verdict under the small set of equivalent field names.

    The canonical contract is ``decision`` + ``can_continue`` + ``guidance``;
    the aliases keep callers that name the same concept differently working.
    """
    decision = report['decision']
    report.setdefault('can_proceed', report['can_continue'])
    report.setdefault('is_continuable', report['can_continue'])
    report.setdefault('continuation_allowed', report['can_continue'])
    report.setdefault('trip_continuable', report['can_continue'])
    report.setdefault('continuation_state', decision)
    report.setdefault('trip_state', decision)
    report.setdefault('continuation_status', decision)
    report.setdefault('result', decision)
    report.setdefault('reason', report['code'])
    report.setdefault('decision_code', report['code'])
    report.setdefault('directions', report['guidance'])
    report.setdefault('closed_gates', report['closed_entrances'])
    report.setdefault('closed_entries', report['closed_entrances'])
    report.setdefault('alternative_gate', report['alternative_entrance'])
    if report.get('reroute'):
        report.setdefault('rerouted_to', report['alternative_entrance'])
        report.setdefault('continuation_route', report['guidance'][0] if report['guidance'] else None)
    return report


def evaluate_continuation(body, actor=None, catalog=None):
    """Convenience entry: parse a raw recheck body and evaluate it."""
    request = parse_recheck_body(body)
    return with_response_aliases(evaluate_decision(request, request.receipt, catalog))


# 命名别名：不同调用习惯下的同一纯判定入口。
recheck_continuation = evaluate_continuation
review_continuation = evaluate_continuation
decide_continuation = evaluate_continuation
