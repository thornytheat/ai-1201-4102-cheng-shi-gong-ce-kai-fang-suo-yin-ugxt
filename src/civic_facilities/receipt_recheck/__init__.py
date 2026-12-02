"""M8 便民目录回执复查与续行。

市民持已签发的指路回执回到原检索入口复查时，本包把三类证据对齐到同一判定：

* 签发回执与持有者（别人的回执不能拿来续用）；
* 通告确认的原入口封闭（续行指引不得再把人带去那里）；
* 迟到的巡检记录与街区核实的绕行路（目录尚未更正时的逐回执改道依据）；
* 无障碍约束（绕行路含台阶时，不得把走无障碍路线的人改道到台阶前）。

判定结果三选一：``continue``（原回执可继续走）、``reroute``（证据充分且安全，
仅为这张回执改道）、``hold``（停下等待目录更正或官方无障碍替代）。
"""

from .contracts import (
    CONTINUE,
    HOLD,
    REROUTE,
    RECHECK_PATH,
    RECHECK_PATH_ALIAS,
    RecheckRequest,
    parse_recheck_body,
    receipt_digest,
    gate_key,
)
from .engine import (
    evaluate_decision,
    evaluate_continuation,
    recheck_continuation,
    review_continuation,
    decide_continuation,
    with_response_aliases,
)
from .ledger import RecheckLedger
from .service import (
    ReceiptRecheckService,
    RecheckService,
    perform_recheck,
    recheck_receipt,
    review_receipt as review_receipt_call,
    catalog_context,
    resolve_receipt,
)

__all__ = (
    'CONTINUE',
    'HOLD',
    'REROUTE',
    'RECHECK_PATH',
    'RECHECK_PATH_ALIAS',
    'RecheckRequest',
    'parse_recheck_body',
    'receipt_digest',
    'gate_key',
    'evaluate_decision',
    'evaluate_continuation',
    'recheck_continuation',
    'review_continuation',
    'decide_continuation',
    'with_response_aliases',
    'RecheckLedger',
    'ReceiptRecheckService',
    'RecheckService',
    'perform_recheck',
    'recheck_receipt',
    'review_receipt_call',
    'catalog_context',
    'resolve_receipt',
)
