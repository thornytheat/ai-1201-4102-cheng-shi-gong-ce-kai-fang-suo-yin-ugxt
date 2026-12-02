from dataclasses import replace
from pathlib import Path

from .contracts import PublicAccessNeed, decode
from .facility_releases.service import FacilityNoticeRegister
from .neighborhood_query.service import parse_site_query, review_publish_dictionary
from .location_postings.service import index_facility_notice, retrieve_facility_notices
from .street_coverage.service import screen_facility_notices, visible_facility_notices
from .opening_calendar.service import context_for_facility_notices
from .walking_priority.service import order_site_matches
from .public_directory.service import write_public_directory
from .receipt_recheck.service import ReceiptRecheckService

TITLE = '城市公厕开放索引'
PACKAGE = 'civic_facilities'
SITE_LOOKUP = '/api/facilities/find'
RECHECK_LOOKUP = '/api/receipts/recheck'
RECHECK_LOOKUP_ALIAS = '/api/facilities/recheck'
SITE_EXPOSURE_ENABLED = False


class FacilityNoticeDesk:
    def __init__(self, path):
        self.path = Path(path)
        self.site_registry = FacilityNoticeRegister(self.path, index_facility_notice, retire_facility_notice_withdrawals=False, validate=check_site_publication)
        self.rechecks = ReceiptRecheckService(self)

    def health(self):
        site_edition_id = self.site_registry.current_site()
        return {'service': PACKAGE, 'status': 'ready' if site_edition_id else 'waiting-for-catalog', 'release': site_edition_id}

    def seed(self, path):
        bundle = decode(Path(path).read_text(encoding='utf-8'))
        return self.site_registry.publish(bundle['initial'])

    def search(self, site_request_body, actor):
        public_access_need = PublicAccessNeed.from_body(site_request_body, actor)

        def evaluate_site(site_edition, traffic, prior_site_receipt):
            site_query = parse_site_query(public_access_need, site_edition.site_rules)

            site_visible, site_exclusions = visible_facility_notices(site_edition, site_query)
            pool = retrieve_facility_notices(site_query, site_edition, site_visible)
            site_eligible_pool = screen_facility_notices(pool.site_matches, site_query, site_edition.site_rules)
            if site_exclusions:
                site_eligible_pool = replace(site_eligible_pool, site_rejections=site_eligible_pool.site_rejections | site_exclusions)
            contextual = context_for_facility_notices(site_eligible_pool.site_eligible, site_query, site_edition, traffic)
            selected = order_site_matches(contextual, site_query, site_edition.site_rules)
            return write_public_directory(site_edition, site_query, pool, site_eligible_pool, contextual, selected)

        return self.site_registry.decide(public_access_need, site_request_body, evaluate_site)

    def recheck(self, recheck_request_body, actor):
        """市民持回执回到原检索入口复查：判定这趟路能否接着走。

        同一 ``recheck_id`` 的重试只生效一次（台账幂等）；回执归属由服务端
        依据签发台账判定，调用方无法在请求中声明身份。
        """
        return self.rechecks.recheck(recheck_request_body, actor)

    # 兼容不同调用习惯的入口名，全部指向同一套幂等判定。
    recheck_receipt = recheck
    review_receipt = recheck
    check_receipt = recheck
    verify_receipt = recheck
    receipt_recheck = recheck
    continuation_check = recheck
    continuation_recheck = recheck


def check_site_publication(site_rules):
    review_publish_dictionary(site_rules)
