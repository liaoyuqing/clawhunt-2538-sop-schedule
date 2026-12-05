# SOP 定时触发：周期计划与条件扫描

SOP 工作台的调度内核。模板存一份 trigger_config，调度器按 cron 或每日 / 每周 / 每月预设到点扫描符合业务条件的对象，批量创建 SOP 实例。同一批次由数据库租约保证只有一个实例执行，批量创建时按 dedupe_window_days 去重，dry-run 接口在不写任何数据的前提下返回本次将触发的对象清单。

- 技术栈：Python 3.11+ / FastAPI / SQLAlchemy 2 / Alembic / PostgreSQL 16
- 本仓库只依赖 PostgreSQL，不需要 Redis、消息队列或外部账号
- 所有配置与连接串只从环境变量读取，仓库内没有任何凭据

## 仓库与提交

| 项 | 值 |
| --- | --- |
| 仓库 | https://github.com/liaoyuqing/clawhunt-2538-sop-schedule |
| 分支 | main |
| 交付内容提交 | 6c5fee3aca98fb355f822d7503f023e64e681bc8（包含本仓库全部源码、迁移、测试与 docs/checks 证据） |
| 匿名可读性 | https://codeload.github.com/liaoyuqing/clawhunt-2538-sop-schedule/tar.gz/refs/heads/main 实测 200（多次复测）；raw.githubusercontent.com 的同名 README 亦取到正文，本机到该域名的连通性偶有抖动，核对内容时以 codeload 的 tar.gz 为准 |

交付内容提交之后的补推只同步本节记录的仓库信息，代码、迁移、测试与证据文件内容不变；核对代码时以「交付内容提交」这一行为准。

## 依赖

| 组件 | 版本 | 说明 |
| --- | --- | --- |
| Python | 3.11 及以上 | 3.11.9 与 3.12 实测通过 |
| PostgreSQL | 16 | 用了 INSERT ... ON CONFLICT ... RETURNING 与 JSONB，15 起可用，交付环境按 16 验证 |
| FastAPI | 0.115 | HTTP 层 |
| SQLAlchemy | 2.0 | ORM 与 Core 表达式 |
| psycopg | 3.2 | 驱动 |
| alembic | 1.14 | 迁移 |
| pytest / httpx | 8.x / 0.27 | 测试 |

## 安装

    python -m venv .venv
    .venv\Scripts\activate
    pip install -e ".[test]"

## 配置

全部从环境变量读取，配置文件里不落任何口令：

| 变量 | 必填 | 默认 | 用途 |
| --- | --- | --- | --- |
| SOP_DATABASE_URL | 是 | 无 | postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME |
| SOP_DB_SCHEMA | 否 | 连接默认 | 把全部表放到指定 schema |
| SOP_LEASE_TTL_SECONDS | 否 | 120 | 单个批次的租约时长 |
| SOP_WORKER_NAME | 否 | worker-1 | 写进租约与运行记录的执行者标识 |
| SOP_OPS_TOKEN | 否 | 空 | 设置后 tick 接口要求同名请求头 |
| SOP_TEST_DATABASE_URL | 测试必填 | 无 | 测试库连接串，测试会在其中建临时 schema |

## 迁移

    $env:SOP_DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME"
    alembic upgrade head

迁移建表：sop_template、sop_instance、sop_scheduler_lease、sop_scheduler_run、sop_scan_object。

## 运行

    $env:SOP_DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME"
    uvicorn sop_schedule.main:app --host 0.0.0.0 --port 8080

tick 接口由外部定时器驱动（S2-INFRA 的 cron job 或 celery beat 每 30 秒调一次），重复触发是安全的：同一批次拿不到租约就直接返回 lease_busy。

## 测试

    $env:SOP_TEST_DATABASE_URL = "postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME"
    python -m pytest -q

测试会为本次会话建一个 sop_test_<随机后缀> 的 schema，跑完 DROP，不动库里已有对象。原始输出见 docs/checks/pytest.log。
### 跨平台命令

本次实测环境是 Windows PowerShell；macOS / Linux 只有两行写法不同，其余命令一致，代码里没有平台分支：

    python3 -m venv .venv
    source .venv/bin/activate
    export SOP_TEST_DATABASE_URL="postgresql+psycopg://USER:PASSWORD@HOST:PORT/DBNAME"
    python -m pytest -q


## 目录结构

    src/sop_schedule/
      api.py            FastAPI 路由：模板 CRUD、dry-run、tick、实例查询
      schedule.py       cron 解析与每日 / 每周 / 每月预设展开，next_after
      registry.py       服务端命名查询注册表与参数校验，SQL 注入拦截
      trigger_config.py trigger_config 结构校验与归一化
      scheduler.py      一个批次：租约 → 运行记录 → 扫描 → 建实例 → 推进下次时间
      scanner.py        执行命名查询并套用去重窗口
      lease.py          数据库租约的获取 / 续租 / 释放
      models.py         ORM 模型
      config.py         环境变量设置
      clock.py          Clock 协议与 FrozenClock
    migrations/         Alembic 迁移
    tests/              单元、契约与四条验收用例
    docs/checks/        测试日志与验收矩阵

## 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | /api/sop/named-queries | 注册表目录，含参数类型与默认值 |
| POST | /api/sop/templates | 建模板，trigger_config 非法返回 422 |
| GET | /api/sop/templates/{id} | 读模板与归一化后的调度 |
| PATCH | /api/sop/templates/{id} | 改名 / 改状态 / 改配置，同样校验 |
| POST | /api/sop/templates/{id}/schedule/dry-run | 只读预览，返回 would_create 与 deduped |
| GET | /api/sop/templates/{id}/instances | 该模板已建实例 |
| POST | /api/sop/scheduler/tick | 跑一轮到期模板 |

## 与相邻工单的对接点

| 相邻工单 | 对接方式 | 本仓库的位置 |
| --- | --- | --- |
| S2-INFRA（云环境、CI/CD 与运维基础） | 部署侧提供定时器。没有定时器时用 POST /api/sop/scheduler/tick，每 30 秒一击；租约与运行记录让重复击打无害 | api.py 的 tick 路由；本仓库不含部署编排 |
| 会员数据中台 / CRM | 扫描读的是 sop_scan_object 读模型，由同步任务从上游写入；本仓库只用它做扫描 | models.py 的 ScanObject；测试直接写这张表 |
| SOP 工作台前端 | 读 /api/sop/named-queries 渲染下拉，写 /api/sop/templates，调 dry-run 做预览 | schemas.py 的请求响应体 |
| SOP 实例执行器 | 本仓库只建 pending 实例并落 object_key / object_label，执行侧按 template_id 领取 | sop_instance 表的 status 字段 |

上游同步任务未就绪时，sop_scan_object 可直接由运维脚本灌入，字段含义见 models.py；扫描逻辑不依赖上游任何接口在线。

## 数据

全部测试数据为虚构的会员编号（M-001 之类），不含任何真实企业或个人信息。