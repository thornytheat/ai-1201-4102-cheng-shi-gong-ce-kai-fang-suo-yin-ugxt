# 城市公厕开放索引运行演练

当便民服务目录值班员验证一次变更时，先用命令行运行 `PYTHONPATH=src python3 -m civic_facilities demo`，核对初始回执和异常回执的 `release` 与 `state`。正常请求为 `loo borough:harbor`。撤下一条通告并把余下通告的结束时间改成未知，验证目录给出空结果和原因。

随后启动容器并调用 `/api/facilities/find`。用样例请求确认当前版本和 `navigation_facility`，再用管理员凭据发布 `sample_data/amendment.json`。正常场景返回 `directory-live`。样例事故后预期状态为 `no-open-site`，恢复请求预期为 `directory-live`。

完成时，检查正常与事故状态的原因和观测版本都能对账。重新启动同一数据目录，确认服务继续读取最后版本。遇到 409 时先读取 `/healthz`，审查操作的版本与标识再决定重试。

## 回执复查演练（M8）

运行 `python3 scripts/demo_receipt_recheck.py` 可在临时目录完整走一遍：播种目录 → 以 `request_id` 签发回执 → 提交“东门封闭通告 + 西门开放迟到巡检 + 街区核实含台阶绕行路”的复查。预期：无障碍市民得到 `hold`（`accessible-detour-blocked-by-stairs`，空指引与交接），普通行人得到 `reroute`（仅该回执改道西门，`guidance` 不出现东门，带 `continuation_receipt`）；同一 `recheck_id` 重试返回逐字节一致的报告且台账只有一行；换主体使用同一回执得到 403 `receipt-owner-mismatch`，同 id 换内容得到 409 `recheck-id-in-use`。HTTP 侧用 `POST /api/receipts/recheck`（或别名 `/api/facilities/recheck`），字段与裁决矩阵见 [RECEIPT-RECHECK.md](RECEIPT-RECHECK.md)，回归见 `tests/test_receipt_recheck.py`。
