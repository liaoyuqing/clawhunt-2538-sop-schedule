# 调度内核设计说明

## 1. 配置形状

模板只存两段：schedule 与 scan。

    {
      "schedule": {"kind": "cron", "expression": "0 9 * * 1", "timezone": "Asia/Shanghai"},
      "scan": {
        "object_type": "member",
        "named_query": "membership_expiring_within",
        "params": {"days": 60},
        "dedupe_window_days": 30
      }
    }

预设等价写法（内部展开成同一条 cron，调度器只有一条求值路径）：

| 预设 | 字段 | 展开 |
| --- | --- | --- |
| daily | at | m h * * * |
| weekly | at, weekdays（ISO 1..7） | m h * * 1,4 |
| monthly | at, day | m h d * * |

## 2. 命名查询注册表

注册表在 registry.py，是唯一知道 SQL 的地方：

| 名称 | 参数 | 语义 |
| --- | --- | --- |
| membership_expiring_within | days=90（1..365） | 会员到期日落在 [today, today+days] |
| health_score_dropped | points=10（1..100） | 上次评分减本次评分 >= points |
| monthly_maintenance | owner_role=steward | 该角色名下本月未做维护的会员 |

配置里只允许出现名称与已声明参数。校验分三层：

1. 结构层：trigger_config 只许有 schedule 与 scan，各自只许有白名单键，多一个键就拒；
2. 词法层：整棵配置树递归扫描，SQL 关键字键（sql / query / where / select / raw_sql / predicate / statement / filter）与 SQL 字面量（select、insert、update、delete、drop、truncate、union、from 后接标识符、注释符、结尾分号）一律拒；
3. 绑定层：参数逐个按声明类型强转，非整数、布尔冒充整数、越界、未声明参数都拒。

三层都在落库前完成，所以库里不可能存在一份带 SQL 的配置。

## 3. 一个批次

    lease.acquire(template_id, scheduled_for)     一条 INSERT ... ON CONFLICT ... RETURNING
      → 拿不到：退出，别的实例正在跑
    scheduler_run 插入 (template_id, scheduled_for) 唯一约束
      → 冲突且已完成：退出，这一轮跑过了
    scan_objects(...)                              命名查询 + 去重窗口
    create_instances(...)                          批量建 pending 实例
    next_run_at = schedule.next_after(...)
    lease.release(...)

租约与运行记录是两道互相独立的闸门：租约解决同一时刻的并发，运行记录解决租约过期后的重放（例如前一个进程跑到一半被杀）。每一步单独提交，所以租约一旦写下，另一个 worker 立刻能看到。

## 4. 去重窗口

去重以 (org_id, template_id, object_type, object_key) 为单位，回看 dedupe_window_days 天。窗口内已建过实例的对象进 deduped 列表，不进 would_create。

软删的实例同样计入历史：否则“删掉实例 → 下一轮又建回来”会变成重复生成器。要重新触发就缩短窗口或等窗口过去。

## 5. dry-run 与真跑一致

两者调用同一个 scan_objects，输入是同一份 config 与同一个 clock。dry-run 既不加租约也不写任何表，只是把 eligible / skipped 两份清单打印出来。

注意一个边界：dry-run 之后、真跑之前若上游数据变了，两次结果会不同。这是数据变化而不是实现分歧，测试 test_dry_run_matches_a_run_that_sees_a_shifted_window 把这个差异显式断言出来（新增对象只出现在真跑结果里，原有对象集合不变）。

## 6. 时钟

Clock 协议只有 now()。生产用 SystemClock，测试用 FrozenClock（advance 推进，不睡真实时间）。调度器与 dry-run 都只通过注入的 clock 取时间，没有任何 datetime.now() 直接调用。
