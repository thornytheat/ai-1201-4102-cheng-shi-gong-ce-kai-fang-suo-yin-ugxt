# 城市公厕开放索引业务模块和回归

- 领域为 AI/ML - 搜索与推荐。
- 便民服务目录值班员由公厕开放通告与维护撤单生成带发布游标的可导航公厕清单。
- 状态路径为 更正与撤单 → 持久化倒排快照 → 开放时段 → 导航结果页。

## 功能模块

| 模块 | 工作内容 | 入口 | 核心文件 | 测试 |
| --- | --- | --- | --- | --- |
| M1 公厕发布簿 | 公厕发布簿 | `/api/facilities/find` | `src/civic_facilities/facility_releases/contracts.py` `src/civic_facilities/facility_releases/index_storage.py` `src/civic_facilities/facility_releases/service.py` | `tests/test_facility_releases.py` |
| M2 街区筛选 | 街区筛选 | `/api/facilities/find` | `src/civic_facilities/neighborhood_query/contracts.py` `src/civic_facilities/neighborhood_query/formulation.py` `src/civic_facilities/neighborhood_query/service.py` | `tests/test_neighborhood_query.py` |
| M3 通告倒排 | 通告倒排 | `/api/facilities/find` | `src/civic_facilities/location_postings/contracts.py` `src/civic_facilities/location_postings/matching.py` `src/civic_facilities/location_postings/service.py` | `tests/test_location_postings.py` |
| M4 街区覆盖 | 街区覆盖 | `/api/facilities/find` | `src/civic_facilities/street_coverage/contracts.py` `src/civic_facilities/street_coverage/conditions.py` `src/civic_facilities/street_coverage/service.py` | `tests/test_street_coverage.py` |
| M5 开放日历 | 开放日历 | `/api/facilities/find` | `src/civic_facilities/opening_calendar/contracts.py` `src/civic_facilities/opening_calendar/observations.py` `src/civic_facilities/opening_calendar/service.py` | `tests/test_opening_calendar.py` |
| M6 步行顺序 | 步行顺序 | `/api/facilities/find` | `src/civic_facilities/walking_priority/contracts.py` `src/civic_facilities/walking_priority/selection.py` `src/civic_facilities/walking_priority/service.py` | `tests/test_walking_priority.py` |
| M7 便民目录回执 | 便民目录回执 | `/api/facilities/find` | `src/civic_facilities/public_directory/contracts.py` `src/civic_facilities/public_directory/receipt.py` `src/civic_facilities/public_directory/service.py` | `tests/test_public_directory.py` |

## 边界条件与证据

| 类型 | 触发 | 影响 | 处理 | 处理位置 | 测试 |
| --- | --- | --- | --- | --- | --- |
| TRAP-54 | 发布版本与倒排错配 | 变更后历史版误用新倒排 | 按历史版本读取索引并验证回滚 | `src/civic_facilities/facility_releases/index_storage.py` | `tests/test_facility_releases.py::TestReleaseLedger::test_release_restores_previous_postings` |
| TRAP-45 | Unicode 展开偏移 | 用归一化字符位置切原文 | 保留原始字符区间 | `src/civic_facilities/neighborhood_query/formulation.py` | `tests/test_neighborhood_query.py::TestQueryIntake::test_offsets_point_back_to_original_input` |
| TRAP-53 | 批次内输入顺序变化 | 同一个检索被同批其他记录影响 | 按独立查询评分并确定性打破并列 | `src/civic_facilities/location_postings/matching.py` | `tests/test_location_postings.py::TestRetrieval::test_permuting_visible_records_keeps_same_order` |
| TRAP-44 | 异常行污染候选 | 无效时钟越过资格筛选 | 逐条掩码和记录原因 | `src/civic_facilities/street_coverage/conditions.py` | `tests/test_street_coverage.py::TestEligibility::test_malformed_dates_are_masked_independently` |
| TRAP-42 | 观察数据发生在请求以后 | 未来记录抬高线上值 | 观测和接收时间同时对齐 | `src/civic_facilities/opening_calendar/observations.py` | `tests/test_opening_calendar.py::TestOperationalSignals::test_invalid_source_clock_is_excluded` |
| TRAP-32 | 无效排序数值 | NaN 破坏顺序和 JSON | 在排序前拦截非有限值 | `src/civic_facilities/walking_priority/selection.py` | `tests/test_walking_priority.py::TestLiveSelection::test_irrelevant_numeric_outlier_does_not_propagate` |
| TRAP-19 | 异常发布中的业务前置条件 | 按正常流程继续下发项目 | 输出领域兜底或对应经核验的备用估算 | `src/civic_facilities/public_directory/receipt.py` | `tests/test_public_directory.py::TestIssuedResult::test_malformed_input_yields_an_auditable_fallback` |
