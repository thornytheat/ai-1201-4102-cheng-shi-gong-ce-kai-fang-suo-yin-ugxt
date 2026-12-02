from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections import Counter
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json

from ..contracts import Rejected, encode
from .contracts import PublicDirectory, SUBJECT_FIELD


def title_row(item):
    return {SUBJECT_FIELD: item.key, 'facility_title': item.facility_notice['facility_title'], 'row_version': item.facility_notice['_revision'],
            'recall_channels': list(item.site_channels), 'order_score': item.site_signals['publish_priority_score']}


def cash(value):
    return str(Decimal(str(value)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP))


def reconcile_reasons(site_options, screened, site_context, site_selection):
    site_rejections = Counter(screened.site_rejections)
    site_rejections.update(site_context.held)
    site_rejections.update(site_selection.holds)
    if site_options.malformed:
        site_rejections['unindexable-label'] += site_options.malformed
    return dict(sorted(site_rejections.items()))


def site_proof_marker(site_match):
    return { 'context': site_match.site_signals['publish_observation_mode'], 'checks': list(site_match.site_signals.get('checks', ())) }


def handoff_note(site_edition, site_query, items, site_rejections):
    messages = site_edition.site_rules.get('publish_handoff_directory', {})
    if not isinstance(messages, dict):
        raise Rejected('invalid-handoff-rules', 'handoff_messages must be an object')
    if items:
        return None
    action = None
    if site_query.write_public_directory in messages:
        action = messages[site_query.write_public_directory]
    else:
        for code, _ in Counter(site_rejections).most_common():
            if code in messages:
                action = messages[code]
                break
    if action is None:
        action = messages.get('default')
    if action is None:
        return None
    if not isinstance(action, dict) or set(action) != {'team', 'action'} or any(
        not isinstance(value, str) or not 0 < len(value) < 200 for value in action.values()
    ):
        raise Rejected('invalid-handoff-rules', 'a handoff requires a team and action')
    return action


def site_cursor_scope(site_query, site_edition):
    public_access_need = site_query.public_access_need
    options = {key: value for key, value in public_access_need.options.items() if key != 'page'}
    return sha256(encode([site_edition.site_edition_id, site_edition.site_head_version, public_access_need.site_as_of, public_access_need.actor.owner_key, site_query.site_terms,
                         site_query.site_area, public_access_need.limit, options]).encode()).hexdigest()[:24]


def next_key(key, scope):
    return urlsafe_b64encode(encode([key, scope]).encode()).decode().rstrip('=')


def site_page_offset(site_matches, cursor, scope):
    if cursor is None:
        return 0
    if not isinstance(cursor, str) or not 5 <= len(cursor) <= 260:
        raise Rejected('invalid-cursor', 'cursor must be the token returned by a matching list')
    try:
        decoded = json.loads(urlsafe_b64decode(cursor + '=' * (-len(cursor) % 4)))
    except (ValueError, UnicodeDecodeError) as exc:
        raise Rejected('invalid-cursor', 'cursor is malformed') from exc
    if not isinstance(decoded, list) or len(decoded) != 2 or decoded[1] != scope:
        raise Rejected('stale-cursor', 'cursor belongs to a different query or publication', 409)
    for pos, facility_notice in enumerate(site_matches):
        if facility_notice.key == decoded[0]:
            return pos + 1
    raise Rejected('stale-cursor', 'cursor no longer refers to an ordered result', 409)


def format_public_directory(site_selection, site_query, site_edition):
    results = site_selection.found
    scope = site_cursor_scope(site_query, site_edition)
    start = site_page_offset(results, site_query.public_access_need.options.get('page'), scope)
    site_window = results[start:start + site_query.public_access_need.limit]
    lookup_site_release = []
    for item in site_window:
        deadline = min(item.facility_notice['facility_notice_live_until'], item.site_signals.get('expires', item.facility_notice['facility_notice_live_until']))
        site_response = title_row(item) | site_proof_marker(item) | {'available_until': deadline, 'area': item.facility_notice['area']}
        if 'notice_authority' in item.facility_notice:
            site_response['reference'] = item.facility_notice['notice_authority']
        if 'distance' in item.site_signals:
            site_response['walk_m'] = item.site_signals['distance']
        lookup_site_release.append(site_response)
    site_token = next_key(site_window[-1].key, scope) if site_window and start + len(site_window) < len(results) else None
    return PublicDirectory(lookup_site_release, {'next_page': site_token, 'ordered_total': len(results)})


def document_site_evidence(records, selected):
    decisions = {site_match.key: site_match for site_match in selected}
    for item in records:
        handle = item[SUBJECT_FIELD]
        site_verified = decisions.get(handle)
        if site_verified is None:
            raise Rejected('unknown-site-decision', 'a receipt refers to a record outside the selected set', 500)
        lineage = site_verified.site_signals.get('facility_notice_evidence', [])
        value = site_verified.site_signals.get('approach_eta_minutes')
        if value is None:
            continue
        site_version = site_verified.site_signals['publish_rules_release']
        item['site_context'] = {
            'approach_eta_minutes': value, 'unit': site_verified.site_signals['publish_measure_unit'],
            'rules_revision': site_version, 'source_observations': lineage,
        }


def plan_visit_report(site_docket, site_selection, site_query, site_edition):
    selected = {site_match.key: site_match for site_match in site_selection.found}
    walk_in = []
    for report in site_docket.items:
        site_option = selected[report[SUBJECT_FIELD]]
        navigation = site_option.facility_notice.get('navigation_uri')
        if not isinstance(navigation, str) or not navigation.startswith('/walking/'):
            continue
        walk_in.append({'record': site_option.key, 'route': navigation, 'approach_meters': site_option.site_signals['distance'],
                        'arrival_at': site_option.site_signals['estimated_arrival'], 'step_free_verified': site_option.facility_notice['step_free']})
    return {'walking_access': walk_in, 'borough': site_query.site_area, 'clock_basis': 'epoch-seconds'}



def site_release_consistency(items, site_edition_id):
    superseded = []
    for item in items:
        updated = item['row_version']
        if updated > site_edition_id:
            raise Rejected('future-receipt-row', 'a result cannot refer to a row from a future publication', 500)
        if updated < site_edition_id:
            superseded.append(item[SUBJECT_FIELD])
    return {'unchanged_site_keys': sorted(superseded), 'last_rule_release': site_edition_id}


def recheck_receipt(*args, **kwargs):
    """回执复查的 M7 兼容门面，委托给 :mod:`civic_facilities.receipt_recheck`。

    支持两种调用形态：

    * ``recheck_receipt(desk, body, actor)``（值班台优先，走幂等台账与归属校验）；
    * ``recheck_receipt(body, actor=None, desk=None)``（提供 desk 时持久化，
      否则只做纯判定）。
    """
    from ..receipt_recheck import perform_recheck, evaluate_continuation

    if args and hasattr(args[0], 'site_registry') and hasattr(args[0], 'rechecks'):
        desk, body, actor = args[0], args[1], args[2]
        return perform_recheck(desk, body, actor)
    body = args[0] if args else kwargs.get('body')
    actor = args[1] if len(args) > 1 else kwargs.get('actor')
    desk = args[2] if len(args) > 2 else kwargs.get('desk')
    if desk is not None:
        return perform_recheck(desk, body, actor)
    return evaluate_continuation(body)
