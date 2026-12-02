"""回执复查请求与现场证据的契约、校验和归一化。

所有来自请求的字段都在这里做容错解析：顶层请求沿用仓库的
``Rejected`` 结构化错误；单条证据（通告/巡检/绕行路）的坏记录被逐条
掩码并计入 ``ignored``，而不是污染整张复查判定（与 TRAP-44 同一原则）。
"""

from dataclasses import dataclass, field
import re

from ..contracts import Rejected, encode, integer
from hashlib import sha256

#: 原回执路线仍有效，这趟路可以接着走。
CONTINUE = 'continue'
#: 已用经核实的现场证据为这一张回执改道到替代入口。
REROUTE = 'reroute'
#: 证据不足或无障碍安全不满足，停下等待目录更正。
HOLD = 'hold'

#: 复查入口（与原检索入口同一个值班台进程）。
RECHECK_PATH = '/api/receipts/recheck'
#: 同一能力的另一条入口别名，便于按“原检索入口下的复查”接入。
RECHECK_PATH_ALIAS = '/api/facilities/recheck'

_RECHECK_ID_MAX = 120
_CN_GATES = {
    '东门': 'east-gate',
    '东大门': 'east-gate',
    '东门入口': 'east-gate',
    '西门': 'west-gate',
    '西大门': 'west-gate',
    '西门入口': 'west-gate',
    '南门': 'south-gate',
    '南大门': 'south-gate',
    '北门': 'north-gate',
    '北大门': 'north-gate',
    '正门': 'main-gate',
    '大门': 'main-gate',
}
_CN_GATE_SUBSTITUTIONS = (('东', 'east'), ('西', 'west'), ('南', 'south'), ('北', 'north'))

_CLOSED_WORDS = {
    'closed', 'close', 'closure', 'shut', 'shutdown', 'shut-down', 'sealed',
    'blocked', 'blocked-off', 'out-of-service', 'suspended', 'locked',
    'closed-entrance', 'closed-gate', 'gate-closed', 'inactive',
}
_OPEN_WORDS = {
    'open', 'opened', 'reopened', 're-open', 'reopen', 'operating',
    'operational', 'passable', 'in-service', 'available',
}
_CN_CLOSED_MARKERS = ('封闭', '关闭', '封门', '关停', '封锁', '停用')
_CN_OPEN_MARKERS = ('开放', '已开', '开了', '开启', '通行', '正常开放')

NOTICE_ID_KEYS = ('id', 'notice_id', 'bulletin_id', 'announcement_id', 'code', 'reference')
NOTICE_TARGET_KEYS = ('entrance', 'entrance_id', 'gate', 'gate_id', 'entry', 'entry_id',
                      'target', 'subject', 'route', 'location', 'for_entrance')
NOTICE_STATE_KEYS = ('state', 'status', 'publication_state', 'kind', 'type', 'condition')
NOTICE_TIME_KEYS = ('announced_at', 'published_at', 'issued_at', 'closed_at', 'effective_from',
                    'at', 'timestamp', 'recorded_at')
NOTICE_REOPEN_KEYS = ('reopened_at', 'reopen_at', 'reopening_at')
NOTICE_SOURCE_KEYS = ('authority', 'source', 'publisher', 'issuer', 'confirmed_by', 'operator')

INSPECTION_ID_KEYS = ('id', 'record_id', 'inspection_id', 'patrol_id', 'report_id', 'code')
INSPECTION_GATE_KEYS = ('gate', 'gate_id', 'entrance', 'entrance_id', 'entry', 'entry_id', 'target')
INSPECTION_STATE_KEYS = ('status', 'state', 'condition', 'result')
INSPECTION_OBSERVED_KEYS = ('observed_at', 'recorded_at', 'inspected_at', 'seen_at', 'checked_at', 'at')
INSPECTION_RECEIVED_KEYS = ('received_at', 'reported_at', 'arrived_at', 'ingested_at', 'submitted_at')
INSPECTION_SOURCE_KEYS = ('inspector', 'source', 'authority', 'publisher', 'reporter', 'team')

DETOUR_ID_KEYS = ('id', 'route_id', 'detour_id', 'path_id', 'code')
DETOUR_FROM_KEYS = ('from', 'from_entrance', 'origin_gate', 'start', 'origin', 'source_gate')
DETOUR_TO_KEYS = ('to', 'to_entrance', 'destination_gate', 'end', 'destination', 'target_gate', 'gate')
DETOUR_NODES_KEYS = ('nodes', 'gates', 'path', 'via', 'stops')
DETOUR_ROUTE_KEYS = ('navigation_uri', 'route', 'uri', 'route_uri', 'path_uri')
DETOUR_DISTANCE_KEYS = ('distance_m', 'distance', 'distance_meters', 'approach_m', 'length_m')
DETOUR_STEP_FREE_KEYS = ('step_free', 'step_free_verified', 'accessible', 'wheelchair_accessible', 'barrier_free')
DETOUR_STAIRS_KEYS = ('stairs', 'stair_count', 'steps', 'step_count', 'stair_steps')
DETOUR_HAS_STEPS_KEYS = ('has_steps', 'contains_stairs', 'with_stairs', 'has_stairs')
DETOUR_VERIFIED_KEYS = ('verified', 'is_verified', 'confirmed', 'verified_flag')
DETOUR_BY_KEYS = ('verified_by', 'verifier', 'verified_by_authority', 'authority', 'source',
                  'verification_by', 'confirmed_by')

RECHECK_ID_KEYS = ('recheck_id', 'recheck_request_id', 'check_id', 'review_id', 'request_id', 'id')
AT_KEYS = ('at', 'checked_at', 'as_of', 'rechecked_at', 'reviewed_at', 'now')
RECEIPT_KEYS = ('receipt', 'receipt_document', 'docket', 'receipt_payload', 'credential')
RECEIPT_REF_KEYS = ('receipt_request_id', 'original_request_id', 'source_request_id', 'receipt_ref',
                    'original_request', 'issued_request_id')
ENTRANCE_KEYS = ('entrance', 'original_entrance', 'entrance_id', 'gate', 'gate_id', 'entry', 'entry_id',
                 'target_entrance', 'recommended_entrance')
OPTIONS_KEY = 'options'
NOTICE_LIST_KEYS = ('notices', 'closure_notices', 'closures', 'announcements', 'bulletins', 'closure_notice')
INSPECTION_LIST_KEYS = ('inspections', 'inspection_records', 'patrol_records', 'field_records',
                         'patrols', 'observations', 'inspection')
DETOUR_LIST_KEYS = ('detours', 'detour_routes', 'detour_paths', 'bypass_routes', 'verified_detours', 'detour')
DIRECTORY_KEYS = ('directory', 'catalog', 'directory_context', 'catalog_context', 'current_directory',
                  'directory_recommendation')
TRUSTED_SOURCE_KEYS = ('trusted_sources', 'allowed_sources', 'source_allowlist')
TRUSTED_NOTICE_KEYS = ('trusted_notice_sources', 'notice_sources', 'allowed_notice_sources')
TRUSTED_INSPECTION_KEYS = ('trusted_inspection_sources', 'inspection_sources', 'allowed_inspection_sources')


def pick(record, keys):
    """Return the first present, non-None value for ``keys`` in a mapping."""
    if not isinstance(record, dict):
        return None
    for key in keys:
        if key in record and record[key] is not None:
            return record[key]
    return None


def as_record_list(value):
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def gate_key(value):
    """Normalize an entrance/gate identifier to a stable lowercase slug.

    Accepts ``east-gate``, ``East Gate``, ``east_gate`` and Chinese names such as
    ``东门`` / ``东门入口``. Returns ``None`` when no usable key is present.
    """
    if isinstance(value, dict):
        value = pick(value, ('id', 'gate_id', 'entrance_id', 'gate', 'entrance', 'name', 'label'))
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text in _CN_GATES:
        return _CN_GATES[text]
    # Route/URI style identifiers (e.g. "/walking/east-gate") name the gate in
    # their final path segment; keep that segment as the stable key.
    if '/' in text:
        text = text.rstrip('/').split('/')[-1].strip()
        if not text:
            return None
    translated = text
    for chinese, english in _CN_GATE_SUBSTITUTIONS:
        translated = translated.replace(chinese, english)
    translated = translated.casefold()
    translated = translated.replace('_', '-')
    translated = re.sub(r'[\s/]+', '-', translated)
    translated = re.sub(r'[^a-z0-9一-鿿:.-]+', '-', translated)
    translated = translated.strip('-:.')
    # Chinese characters left after partial translation are kept out of slug keys
    # only when they are the whole identifier; mixed ids are still stable strings.
    return translated or None


def optional_time(value, label):
    if value is None:
        return None
    return integer(value, label)


def _truthy_flag(value):
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return bool(value)
    text = str(value).strip().casefold()
    if text in ('true', 'yes', 'y', '1', 'verified', 'confirmed', 'open', '已核实', '是'):
        return True
    if text in ('false', 'no', 'n', '0', 'unverified', '否'):
        return False
    return None


def state_is_closed(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    text = str(value).strip().casefold()
    if any(marker in text for marker in _CN_CLOSED_MARKERS):
        return True
    if text in _CLOSED_WORDS or any(word in text for word in ('closed', 'shut', 'sealed', 'blocked')):
        return True
    if any(marker in text for marker in _CN_OPEN_MARKERS):
        return False
    if text in _OPEN_WORDS or any(word in text for word in ('open', 'reopen', 'operating')):
        return False
    return None


def state_is_open(value):
    closed = state_is_closed(value)
    if closed is not None:
        return not closed
    flag = _truthy_flag(value)
    return flag if flag is not None else None


def receipt_digest(document):
    """Recompute the 24-char receipt credential used by ``public_directory``.

    The issuance preimage is the response body without ``request_id`` and without
    the ``receipt`` credential itself (the credential is added after hashing).
    """
    if not isinstance(document, dict):
        raise Rejected('invalid-receipt', '回执必须是签发时返回的结果对象', 422)
    body = {key: value for key, value in document.items() if key not in ('receipt', 'request_id')}
    return sha256(encode(body).encode()).hexdigest()[:24]


@dataclass(frozen=True)
class NormalizedNotice:
    id: str
    entrance: str | None
    closed: bool
    confirmed: bool
    announced_at: int | None
    reopened_at: int | None
    source: str | None
    raw: dict = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class NormalizedInspection:
    id: str
    entrance: str | None
    open: bool
    observed_at: int | None
    received_at: int | None
    source: str | None
    raw: dict = field(default_factory=dict, repr=False)


@dataclass(frozen=True)
class NormalizedDetour:
    id: str
    start: str | None
    destination: str | None
    nodes: tuple[str, ...]
    route: str | None
    distance_m: float | None
    step_free_state: str  # 'yes' | 'no' | 'unknown'
    stairs: int
    has_steps: bool
    verified: bool
    verified_by: str | None
    raw: dict = field(default_factory=dict, repr=False)

    @property
    def step_free_safe(self):
        return self.step_free_state == 'yes' and self.stairs == 0 and not self.has_steps


def _source_allowed(source, allowlist):
    if not allowlist:
        return True
    if not source:
        return False
    return source in allowlist


def normalize_notice(record, index, trusted_sources):
    notice_id = str(pick(record, NOTICE_ID_KEYS) or f'notice-{index}')
    entrance = gate_key(pick(record, NOTICE_TARGET_KEYS))
    state_value = pick(record, NOTICE_STATE_KEYS)
    explicit_closed = _truthy_flag(pick(record, ('closed', 'is_closed', 'sealed', 'blocked', 'shutdown')))
    closed = explicit_closed if explicit_closed is not None else state_is_closed(state_value)
    if closed is None:
        closed = False
    confirmed_flag = _truthy_flag(pick(record, ('confirmed', 'authoritative', 'official', 'is_official', 'verified')))
    source = pick(record, NOTICE_SOURCE_KEYS)
    source = str(source) if isinstance(source, str) and source.strip() else None
    # 通告本身就是官方确认；显式 confirmed=False 才降级为未确认消息。
    confirmed = True if confirmed_flag is None else confirmed_flag
    announced_at = optional_time(pick(record, NOTICE_TIME_KEYS), 'notice.announced_at')
    reopened_at = optional_time(pick(record, NOTICE_REOPEN_KEYS), 'notice.reopened_at')
    if not _source_allowed(source, trusted_sources):
        return None, 'notice-source-untrusted'
    return NormalizedNotice(notice_id, entrance, closed, confirmed, announced_at, reopened_at, source, dict(record)), None


def normalize_inspection(record, index, now, trusted_sources):
    inspection_id = str(pick(record, INSPECTION_ID_KEYS) or f'inspection-{index}')
    entrance = gate_key(pick(record, INSPECTION_GATE_KEYS))
    state_value = pick(record, INSPECTION_STATE_KEYS)
    explicit_open = _truthy_flag(pick(record, ('open', 'is_open', 'opened')))
    is_open = explicit_open if explicit_open is not None else state_is_open(state_value)
    if is_open is None:
        return None, 'inspection-state-unreadable'
    observed_at = optional_time(pick(record, INSPECTION_OBSERVED_KEYS), 'inspection.observed_at')
    if observed_at is None:
        return None, 'inspection-missing-observed-at'
    if observed_at > now:
        # TRAP-42：请求时刻之后的观察不能抬高现场结论。
        return None, 'inspection-from-future'
    received_at = optional_time(pick(record, INSPECTION_RECEIVED_KEYS), 'inspection.received_at')
    if received_at is not None and received_at > now:
        return None, 'inspection-received-from-future'
    source = pick(record, INSPECTION_SOURCE_KEYS)
    source = str(source) if isinstance(source, str) and source.strip() else None
    if not _source_allowed(source, trusted_sources):
        return None, 'inspection-source-untrusted'
    return NormalizedInspection(inspection_id, entrance, bool(is_open), observed_at, received_at, source, dict(record)), None


def _stairs_count(record):
    for key in DETOUR_STAIRS_KEYS:
        value = record.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            return int(value)
    return 0


def normalize_detour(record, index):
    detour_id = str(pick(record, DETOUR_ID_KEYS) or f'detour-{index}')
    start = gate_key(pick(record, DETOUR_FROM_KEYS))
    destination = gate_key(pick(record, DETOUR_TO_KEYS))
    nodes_raw = pick(record, DETOUR_NODES_KEYS)
    node_values = nodes_raw if isinstance(nodes_raw, list) else []
    nodes = tuple(dict.fromkeys(key for key in (gate_key(item) for item in node_values) if key))
    route = pick(record, DETOUR_ROUTE_KEYS)
    route = str(route) if isinstance(route, str) and route.strip() else None
    distance_raw = pick(record, DETOUR_DISTANCE_KEYS)
    try:
        distance_m = float(distance_raw) if distance_raw is not None else None
        if distance_m is not None and not (distance_m >= 0 and distance_m == distance_m and distance_m in (distance_m,)):
            distance_m = None
    except (TypeError, ValueError):
        distance_m = None
    stairs = _stairs_count(record)
    has_steps_flag = _truthy_flag(pick(record, DETOUR_HAS_STEPS_KEYS))
    has_steps = bool(has_steps_flag) or stairs > 0
    step_free_raw = pick(record, DETOUR_STEP_FREE_KEYS)
    step_free_state = 'unknown'
    if isinstance(step_free_raw, bool):
        step_free_state = 'yes' if step_free_raw else 'no'
    else:
        flag = _truthy_flag(step_free_raw)
        if flag is True:
            step_free_state = 'yes'
        elif flag is False:
            step_free_state = 'no'
    if has_steps and step_free_state == 'yes':
        # 显式“无障碍”与台阶事实冲突时，以台阶事实为准（保守，不把人带到台阶前）。
        step_free_state = 'no'
    verified_flag = _truthy_flag(pick(record, DETOUR_VERIFIED_KEYS))
    verification = pick(record, ('verification', 'neighborhood_verification', 'verify'))
    verified_by = pick(record, DETOUR_BY_KEYS)
    verified_by = str(verified_by) if isinstance(verified_by, str) and verified_by.strip() else None
    if isinstance(verification, dict):
        v_flag = _truthy_flag(verification.get('verified', verification.get('confirmed')))
        v_status = str(verification.get('status', '')).strip().casefold()
        if v_flag is True or v_status in ('verified', 'confirmed', 'accepted', '已核实', '已确认'):
            verified_flag = True
        verified_by = verified_by or (str(verification.get('by') or verification.get('authority') or '').strip() or None)
    if verified_flag is None:
        verified_flag = bool(verified_by)
    return NormalizedDetour(detour_id, start, destination, nodes, route, distance_m,
                            step_free_state, stairs, has_steps, bool(verified_flag), verified_by, dict(record))


@dataclass(frozen=True)
class RecheckRequest:
    recheck_id: str
    at: int
    raw: dict
    receipt: dict | None
    receipt_hash: str | None
    receipt_request_id: str | None
    original_entrance: str | None
    step_free_required: bool | None
    options: dict
    notices: tuple[NormalizedNotice, ...]
    inspections: tuple[NormalizedInspection, ...]
    detours: tuple[NormalizedDetour, ...]
    directory: dict
    trusted_notice_sources: tuple[str, ...]
    trusted_inspection_sources: tuple[str, ...]
    ignored: tuple[dict, ...] = field(default_factory=tuple)


def _extract_evidence_bundle(body):
    bundle = {}
    evidence = body.get('evidence')
    if isinstance(evidence, dict):
        bundle.update(evidence)
    for target, keys in (('notices', NOTICE_LIST_KEYS), ('inspections', INSPECTION_LIST_KEYS),
                         ('detours', DETOUR_LIST_KEYS)):
        for key in keys:
            if key in body and body[key] is not None:
                bundle.setdefault(target, body[key])
                break
        else:
            if target in bundle:
                continue
    return bundle


def _source_tuple(body, *keys_groups):
    values = []
    for keys in keys_groups:
        for key in keys:
            value = body.get(key)
            if isinstance(value, list):
                values.extend(str(item) for item in value if isinstance(item, str) and item.strip())
                break
    return tuple(dict.fromkeys(values))


def parse_recheck_body(body):
    """Validate the envelope and normalize all evidence records.

    The envelope is strict about the two identifiers the idempotency/clock rules
    need; evidence records are tolerant and independently masked.
    """
    if not isinstance(body, dict):
        raise Rejected('invalid-request', '复查请求必须是 JSON 对象', 422)
    recheck_id = pick(body, RECHECK_ID_KEYS)
    if not isinstance(recheck_id, str) or not recheck_id.strip() or len(recheck_id) > _RECHECK_ID_MAX:
        raise Rejected('invalid-recheck-id', 'recheck_id must be a stable nonempty string (max 120)', 422)
    recheck_id = recheck_id.strip()
    at = integer(pick(body, AT_KEYS), 'at')

    options = body.get(OPTIONS_KEY, {})
    if options is None:
        options = {}
    if not isinstance(options, dict):
        raise Rejected('invalid-options', 'options must be an object', 422)

    receipt_value = pick(body, RECEIPT_KEYS)
    receipt_doc = receipt_value if isinstance(receipt_value, dict) else None
    receipt_hash = receipt_value if isinstance(receipt_value, str) and receipt_value.strip() else None
    if receipt_doc is None and _looks_like_receipt(body):
        # 调用方把整张签发回执（含其 receipt 凭据与 walking_access）直接作为
        # 复查请求体带回；此时请求体本身就是回执文档。
        receipt_doc = body
        if receipt_hash is None and isinstance(body.get('receipt'), str):
            receipt_hash = body['receipt']
    receipt_request_id = pick(body, RECEIPT_REF_KEYS)
    if receipt_request_id is None and isinstance(receipt_doc, dict):
        receipt_request_id = receipt_doc.get('request_id')
    if receipt_request_id is not None and not isinstance(receipt_request_id, str):
        raise Rejected('invalid-receipt-reference', 'receipt_request_id must be a string', 422)

    original_entrance = gate_key(pick(body, ENTRANCE_KEYS))
    if original_entrance is None and isinstance(receipt_doc, dict):
        for leg in receipt_doc.get('walking_access', []) if isinstance(receipt_doc.get('walking_access'), list) else []:
            entrance = gate_key(leg.get('entrance') or leg.get('gate') or leg.get('destination'))
            if entrance:
                original_entrance = entrance
                break

    step_free_required = None
    for value in (body.get('step_free'), options.get('step_free'), options.get('step-free'),
                  options.get('wheelchair'), options.get('accessible')):
        flag = _truthy_flag(value)
        if flag is not None:
            step_free_required = flag
            break
    if step_free_required is None:
        need = options.get('accessibility_need') or options.get('access_need')
        if isinstance(need, dict):
            step_free_required = _truthy_flag(need.get('step_free'))
        elif isinstance(need, (bool, str)):
            step_free_required = _truthy_flag(need)

    bundle = _extract_evidence_bundle(body)
    trusted_all = _source_tuple(body, TRUSTED_SOURCE_KEYS)
    trusted_notices = tuple(dict.fromkeys((*trusted_all, *_source_tuple(body, TRUSTED_NOTICE_KEYS))))
    trusted_inspections = tuple(dict.fromkeys((*trusted_all, *_source_tuple(body, TRUSTED_INSPECTION_KEYS))))

    ignored = []
    notices = []
    for index, record in enumerate(as_record_list(bundle.get('notices')), start=1):
        normalized, problem = normalize_notice(record, index, trusted_notices)
        if normalized is None:
            ignored.append({'kind': 'notice', 'index': index, 'reason': problem})
        else:
            notices.append(normalized)
    inspections = []
    for index, record in enumerate(as_record_list(bundle.get('inspections')), start=1):
        normalized, problem = normalize_inspection(record, index, at, trusted_inspections)
        if normalized is None:
            ignored.append({'kind': 'inspection', 'index': index, 'reason': problem})
        else:
            inspections.append(normalized)
    detours = []
    for index, record in enumerate(as_record_list(bundle.get('detours')), start=1):
        detours.append(normalize_detour(record, index))

    directory = body.get(DIRECTORY_KEYS[0]) if DIRECTORY_KEYS[0] in body else None
    for key in DIRECTORY_KEYS[1:]:
        if directory is None and key in body:
            directory = body[key]
    if not isinstance(directory, dict):
        directory = {}
    # 顶层也允许直接给出目录推荐事实。
    if not directory and any(key in body for key in ('directory_recommends', 'directory_recommendation', 'catalog_recommends')):
        recommendation = pick(body, ('directory_recommendation',)) or body.get('directory_recommends') or body.get('catalog_recommends')
        directory = {'recommends': recommendation}

    return RecheckRequest(
        recheck_id=recheck_id, at=at, raw=body, receipt=receipt_doc, receipt_hash=receipt_hash,
        receipt_request_id=receipt_request_id, original_entrance=original_entrance,
        step_free_required=step_free_required, options=dict(options),
        notices=tuple(notices), inspections=tuple(inspections), detours=tuple(detours),
        directory=directory, trusted_notice_sources=trusted_notices,
        trusted_inspection_sources=trusted_inspections, ignored=tuple(ignored),
    )


def _looks_like_receipt(body):
    has_payload = isinstance(body.get('items'), list) or isinstance(body.get('walking_access'), list)
    has_receipt_state = body.get('state') in ('directory-live', 'no-open-site')
    return has_payload or has_receipt_state
