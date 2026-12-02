# 回执复查与续行（M8）

市民持公厕指路回执回到**原检索入口**（同一个便民目录值班台，`FacilityNoticeDesk`）申请复查。
复查结论必须直接回答：**这趟路现在能不能接着走**；在东门封闭、证据相互冲突时，
系统在“停下等目录更正”与“仅为这张回执改道”之间给出可审计裁决。

实现位于 `src/civic_facilities/receipt_recheck/`，并在
`src/civic_facilities/public_directory/recheck.py` 提供 M7 兼容导出；
回归测试见 `tests/test_receipt_recheck.py`，端到端演示见
`scripts/demo_receipt_recheck.py`。

## 入口

| 入口 | 调用 |
| --- | --- |
| 值班台服务 | `FacilityNoticeDesk(path).recheck(body, reader)`（别名 `recheck_receipt` / `review_receipt` / `continuation_check`） |
| HTTP | `POST /api/receipts/recheck`（别名 `POST /api/facilities/recheck`），读者令牌或本机匿名读者均可；归属由服务端按签发台账判定 |
| CLI | `python3 -m civic_facilities --db var/catalog.sqlite --subject <市民> recheck request.json`（别名子命令 `receipt-recheck`） |
| 纯判定 | `civic_facilities.receipt_recheck.evaluate_continuation(body)` / `evaluate_decision(request, receipt_doc, catalog)` |

## 请求体（规范字段）

```json
{
  "recheck_id": "rc-east-001",
  "at": 1796103600,
  "receipt_request_id": "当初检索的 request_id",
  "entrance": "east-gate",
  "options": {"step_free": true},
  "notices": [
    {"id": "notice-east-closed", "entrance": "east-gate", "state": "closed",
     "confirmed": true, "authority": "CIV-ENG-07", "announced_at": 1796101200,
     "source": "municipal-notice"}
  ],
  "inspections": [
    {"id": "patrol-west-late", "gate": "west-gate", "status": "open",
     "observed_at": 1796103000, "received_at": 1796103300, "source": "field-log"}
  ],
  "detours": [
    {"id": "block-bypass-west", "to": "west-gate", "navigation_uri": "/walking/block-bypass-west",
     "distance_m": 620.0, "step_free": false, "stairs": 14, "has_steps": true,
     "verified": true, "verified_by": "neighborhood-block", "verified_at": 1796102400}
  ],
  "directory": {"release": 1, "recommends": ["east-gate"], "corrected": false}
}
```

解析层对字段别名（`gate/entrance/entry`、`status/state`、中英文门名与状态词、
`evidence` 嵌套包等）保持宽容；顶层信封严格校验 `recheck_id` 与 `at`。
单条坏证据（状态不可读、缺观测时间、观测时间晚于复查时刻、来源不在允许名单）
被逐条掩码到 `evidence.ignored`，不污染整张判定。

## 裁决矩阵

| 条件 | `decision` | `can_continue` | 去向 |
| --- | --- | --- | --- |
| 原入口没有生效的确认封闭通告 | `continue` | `true` | 沿用签发回执的 `walking_access` 路线 |
| 原入口已封闭；存在**时效内巡检证实开放**的替代门，且存在**街区核实**的绕行路；无障碍需求满足 | `reroute` | `true` | 仅本回执的新指引（`guidance` / `walking_access`），目标为替代门 |
| 同上但旅行者需要无障碍，而唯一绕行路含台阶/无障碍未核实 | `hold` | `false` | 空指引 + `handoff`，等待目录更正或官方无障碍绕行 |
| 已封闭但替代门缺开放巡检、绕行路未核实、巡检显示替代门也关闭等 | `hold` | `false` | 空指引 + 结构化原因与交接 |

判定优先级与安全不变量：

1. **归属**：回执通过 `receipt_request_id`（检索 `request_id`）或回执哈希
   （响应里的 24 位 `receipt` 凭据）在 `decisions` 台账中定位签发记录，
   其 `owner` 必须等于当前读者的 `owner_key`；不符返回 `403 receipt-owner-mismatch`。
   调用方无法在请求体里声明身份或角色。
2. **封闭通告**：`closed + confirmed`（通告默认为官方确认；显式 `confirmed:false`
   降级）且 `announced_at <= at < reopened_at` 的通告构成生效封闭。
3. **不再带去封闭处**：任何输出指引腿的入口/目标都不得命中封闭门；引擎在返回前
   执行 `_assert_guidance_safe` 硬守卫，违反即 `500 continuation-guidance-unsafe`。
   封闭门同时出现在 `closed_entrances` 与 `forbidden_entrances`。
4. **证据时效**：巡检 `observed_at > at`（未来记录）或 `received_at > at` 一律
   排除（TRAP-42 同原则）；“迟到”是相对目录发布而言，只要观测时刻不晚于复查
   时刻即可用于逐回执改道。来源允许名单通过 `trusted_sources` /
   `trusted_inspection_sources` 配置。
5. **无障碍守卫**：`options.step_free`（或回执被引用腿的 `step_free_verified`、
   整张回执全部步行腿均无障碍）判定本次行程的无障碍需求。绕行路只有在
   `step_free is true` 且 `stairs=0` 且无 `has_steps` 时才算安全；台阶事实与
   显式无障碍标记冲突时以台阶为准。
6. **逐回执改道而非改目录**：`reroute` 报告的 `reroute.scope = "this-receipt-only"`、
   `directory_updated = false`，并附 `directory-still-recommends-closed-entrance`
   警告（当目录推荐仍含原入口，或回执发布版与当前版相同且无更正）。目录更正前，
   该改道不扩散到其他回执。
7. **幂等**：复查记录写入同一 SQLite 库的 `receipt_rechecks` 表
   （`recheck_id PRIMARY KEY, owner, fingerprint, response`）。同一
   `recheck_id` + 同一主体 + 同一内容重试，原样返回首次报告（含
   `continuation_receipt`），表中只有一行；同一 id 用于不同内容或不同主体返回
   `409 recheck-id-in-use`。并发重试由 `BEGIN IMMEDIATE` 串行化后共享同一条记录。

## 响应关键字段

`decision`（同时以 `state` / `verdict` / `continuation` / `action` / `outcome`
输出同一规范值 `continue|reroute|hold`）、`can_continue`（别名
`continuable` / `trip_can_continue`）、`code` / `primary_code` 主原因码、
`reasons`（原因计数）与 `reason_codes`、中文 `message`、`guidance`（别名
`continuations` / `routes` / `directions`）、与既有回执同形的 `walking_access`、
`closed_entrances` / `forbidden_entrances`、`original_entrance`、
`alternative_entrance`、`reroute` 改道依据块、`blocked_alternatives`、
`evidence`（三类证据 id 与被掩码记录）、`warnings`、`handoff`、
`recheck_id`、`receipt_request_id`、`receipt`（原回执凭据）、
`release` / `live_release`、`continuation_receipt`（本复查报告的 24 位凭据）。

常见错误码：`invalid-recheck-id` / `invalid-integer` / `invalid-options`（422）、
`receipt-required`（422）、`receipt-not-found`（404）、
`receipt-invalid`（409，回执哈希与内容不符）、
`receipt-owner-mismatch`（403）、`recheck-id-in-use`（409）。

## 演练

```sh
# 全链路场景演示（临时目录，不落仓库数据）
python3 scripts/demo_receipt_recheck.py

# 或走 HTTP：先 seed 并签发带 request_id 的回执，再 POST 复查
PYTHONPATH=src python3 -m civic_facilities serve --seed sample_data/field_catalog.json --port 18201
curl -sf http://127.0.0.1:18201/routes
```
