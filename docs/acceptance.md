# 验收标准逐条对照

| AC | 要求 | 用例 | 断言要点 |
| --- | --- | --- | --- |
| AC1 | 冻结时间测试：到达 cron 时间点后为符合条件的对象创建实例 | tests/test_ac1_frozen_time.py | 提前一分钟 tick 结果为空；到点 tick 为两个符合窗口的对象各建一条；triggered_at 与 scheduled_for 都等于 cron 时刻；next_run_at 推进一天 |
| AC2 | 两个 worker 同时运行时同一批次只执行一次 | tests/test_ac2_concurrent_workers.py | 两个独立 Session 在 Barrier 上同时放行；恰一个 created、一个 lease_busy；实例 5 条不重复；sop_scheduler_run 只有 1 行 |
| AC3 | dry-run 返回清单与实际执行创建的对象一致 | tests/test_ac3_dry_run.py | 先 dry-run 取 would_create 集合，再 tick，比对集合相等；dry-run 期间 sop_instance 为空 |
| AC4 | 去重窗口内同一对象不会被再次触发 | tests/test_ac4_dedupe.py | 窗口内第二轮 created=0 且 skipped=2；窗口外再跑 created=2；连续十轮只建 1 条 |

## 反向用例（证明检查会变红）

| 场景 | 期望 | 用例 |
| --- | --- | --- |
| named_query 写成一句 SELECT | 422 sql_not_allowed | tests/test_api.py::test_a_sql_payload_in_scan_is_rejected_with_422 |
| scan 里塞 where 键 | 422 sql_not_allowed | tests/test_api.py::test_a_sql_where_key_is_rejected_with_422 |
| 未注册的查询名 | 422 unknown_named_query | tests/test_api.py::test_an_unregistered_query_name_is_rejected_with_422 |
| 参数类型不对 | 422 invalid_query_param | tests/test_api.py::test_a_declared_but_wrong_typed_parameter_is_rejected_with_422 |
| 参数越界 / 布尔冒充整数 / 角色里带分号 | 422 invalid_query_param | tests/test_registry.py::test_parameter_type_and_range_are_enforced |
| PATCH 带 SQL | 422 且旧配置不被覆盖 | tests/test_api.py::test_patching_a_template_with_sql_is_rejected_and_the_old_config_survives |

## 并发用例的证伪能力

test_two_sessions_racing_the_same_batch_create_the_instances_once 断言的状态集合是 ["created", "lease_busy"]，不是“两个都成功”也不是“两个都失败”。如果把 lease.acquire 换成永远返回 token 的空实现，这条用例会变成两个 created、实例 10 条而失败；如果把租约实现改成先查后写（非原子），在 PostgreSQL 上同样会观察到两个 created。也就是说它确实在检验租约，而不是在复述“测试跑完了”。
