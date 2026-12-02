from dataclasses import dataclass, field

from ..contracts import PublicAccessNeed, Rejected, finite, words

AREA = 'borough'


@dataclass(frozen=True)
class Token:
    text: str
    start: int
    end: int


@dataclass(frozen=True)
class PublicAccessNeedQuery:
    public_access_need: PublicAccessNeed
    site_terms: tuple[str, ...]
    site_area: str
    site_minimum: float
    required: frozenset[str]
    site_changes: tuple[dict, ...] = ()
    endpoints: tuple[str, ...] = ()
    followup: bool = False
    write_public_directory: str | None = None
    site_constraints: dict[str, float] = field(default_factory=dict)


@dataclass
class PublicAccessNeedDraft:
    text: str
    site_area: str
    site_minimum: float
    site_terms: tuple[str, ...] = ()
    site_changes: list[dict] = field(default_factory=list)
    endpoints: tuple[str, ...] = ()
    followup: bool = False
    write_public_directory: str | None = None


def start(public_access_need, rules):
    site_chosen = public_access_need.options.get(AREA, rules.get('borough_default', ''))
    if not isinstance(site_chosen, str) or len(site_chosen.strip()) > 64:
        raise Rejected('invalid-area', f'{AREA} must be a short string')
    site_minimum = finite(public_access_need.options.get('minimum', 0), 'minimum', maximum=100_000)
    required = words(public_access_need.options.get('public_access_need_requires', []), 'public_access_need_requires')
    return PublicAccessNeedDraft(public_access_need.text, site_chosen.strip().casefold(), site_minimum), frozenset(tag.casefold() for tag in required)


def review_areas(site_rules):
    areas = site_rules.get('borough_coverage', [])
    if not isinstance(areas, list) or len(areas) > 100:
        raise Rejected('invalid-areas', 'areas must be a bounded list')
    normal = [value.strip().casefold() for value in words(areas, 'borough_coverage')]
    if len(set(normal)) != len(normal) or any(len(value) > 64 for value in normal):
        raise Rejected('invalid-areas', 'area names must be distinct after normalization')
    if areas != normal:
        raise Rejected('invalid-areas', 'published areas must use their canonical lowercase names')
    default = site_rules.get('borough_default', '')
    if normal and default not in normal:
        raise Rejected('invalid-default-area', 'default_area must belong to published coverage')
    return normal


def allow_required_terms(required, site_rules):
    if 'public_access_need_allowed_facets' not in site_rules:
        return
    allowed = {tag.casefold() for tag in words(site_rules['public_access_need_allowed_facets'], 'public_access_need_allowed_facets')}
    if not required <= allowed:
        raise Rejected('invalid-required-tag', 'one or more constraints are outside this catalog')


PUBLIC_ACCESS_NEED = {'approach_m': (1500.0, 'max'), 'access_lane_cm': (250.0, 'min'), 'service_capacity': (80.0, 'min'), 'queue_wait_minutes': (60.0, 'max')}


def read_public_access_need(options):
    site_payload = options.get('public_access_need', {})
    if not isinstance(site_payload, dict):
        raise Rejected('invalid-site-requirements', 'supply requirements as named measurements')
    unknown = site_payload.keys() - PUBLIC_ACCESS_NEED.keys()
    if unknown:
        raise Rejected('unsupported-site-measurement', 'unrecognized measures: ' + ', '.join(sorted(unknown)))
    return {name: finite(value, name, maximum=PUBLIC_ACCESS_NEED[name][0])
            for name, value in site_payload.items()}
