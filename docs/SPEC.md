# 城市公厕开放索引接口与数据

倒排相关性结合前缀补全。导航条目中的页游标绑定查询、时间、权限与发布版本。

## 请求与回复

`POST /api/facilities/find` 传入 `query`、整数 Unix 秒 `at`、可选 `request_id`、`limit`、`revision`、`previous` 和 `options`。`borough` 选择查询区，示例用 `harbor`。`options.public_access_need` 可加边界条件。`access_kind_filter` 只能选择发布配置登记的来源。完整可运行请求在 `sample_data/request.json`。

输出结果包含判定时刻、发布版、当前生效版、状态、候选脱落原因与结果凭据。每个 `navigation_facility` 都指向明确的行版本。业务测量字段可随记录携带 `approach_m`、`access_lane_cm`、`service_capacity`、`queue_wait_minutes`。额外计算值 `approach_eta_minutes` 的单位是 `minutes`，并注明规则版本和参与计算的观察批次。

搜索尽量使用发布版与请求时刻确定的输入。相同请求标识携带不同内容或跨当前版本重放时返回 409。分页游标随目录版本失效。问答引用以 Unicode 字符位置切取原文。

### 回执复查与续行

`POST /api/receipts/recheck`（别名 `/api/facilities/recheck`）供市民持已签发回执回到原检索入口复查。请求含 `recheck_id`、整数 Unix 秒 `at`、`receipt_request_id`（原检索的 `request_id`）或回执哈希、可选 `entrance`、`options.step_free`，以及 `notices`（封闭通告）、`inspections`（巡检记录）、`detours`（街区核实绕行路）和 `directory`（目录当前推荐）。

回复以 `decision`（`continue` / `reroute` / `hold`）与 `can_continue` 明确这趟路能否接着走，并给出中文 `message`、`guidance`/`walking_access` 续行腿、`reasons`、`evidence`、`handoff` 与 `continuation_receipt`。规则：回执归属由服务端按 `decisions.owner` 判定，他人回执返回 403 `receipt-owner-mismatch`；通告确认原入口封闭后，指引不得指向该入口（输出硬守卫，违例 500）；`recheck_id` 同一主体同一内容只生效一次，重试返回同一报告，异内容或异主体返回 409 `recheck-id-in-use`；未来观测与不可信来源逐条掩码；改道必须同时具备时效内开放巡检与街区核实绕行路，且满足无障碍约束——含台阶的绕行路不得发给需要无障碍的行人，此时裁决 `hold` 等待目录更正。`reroute` 只对该张回执生效（`reroute.scope=this-receipt-only`，不更新目录）。完整字段与裁决矩阵见 [RECEIPT-RECHECK.md](RECEIPT-RECHECK.md)。

## 发布与查询状态

持久化采用SQLite WAL 事务与持久化倒排快照。`base` 控制预期版本，`operation_id` 使写入可重试。`upsert` 写入完整行，`remove` 从目录中撤下，`ban` 是不可由回滚恢复的撤销。`settings` 是合并进版本配置的完整顶层字段集合。普通有效窗口统一使用左闭右开区间。`POST /api/rollbacks` 需要 `base`、`to` 与 `operation_id`，回滚生成新版本。

`GET /healthz` 返回就绪状态和版本。`GET /routes` 返回已启用接口。读取请求须用 `application/json`，变更通过环境变量配置的操作员凭据授权。成功为 200，校验错误包含 `error` 与 `message`，过期游标和状态冲突为 409。
