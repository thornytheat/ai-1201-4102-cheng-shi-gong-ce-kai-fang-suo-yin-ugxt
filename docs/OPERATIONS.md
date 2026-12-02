# 城市公厕开放索引运行演练

当便民服务目录值班员验证一次变更时，先用命令行运行 `PYTHONPATH=src python3 -m civic_facilities demo`，核对初始回执和异常回执的 `release` 与 `state`。正常请求为 `loo borough:harbor`。撤下一条通告并把余下通告的结束时间改成未知，验证目录给出空结果和原因。

随后启动容器并调用 `/api/facilities/find`。用样例请求确认当前版本和 `navigation_facility`，再用管理员凭据发布 `sample_data/amendment.json`。正常场景返回 `directory-live`。样例事故后预期状态为 `no-open-site`，恢复请求预期为 `directory-live`。

完成时，检查正常与事故状态的原因和观测版本都能对账。重新启动同一数据目录，确认服务继续读取最后版本。遇到 409 时先读取 `/healthz`，审查操作的版本与标识再决定重试。
