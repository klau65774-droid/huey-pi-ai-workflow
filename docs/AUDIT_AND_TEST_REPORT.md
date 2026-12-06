# huey-pi-ai-workflow 独立工程审计与测试报告

审计日期为 2026-12-06。审计起点是当前工作树，项目分支尚无提交。表中的源码行号以修复前快照为准，测试行号指向交付版本。

## 总体结论

**总体结论 `FAIL`，本地工程门禁 `PASS`。** Ruff、严格 mypy、48 个后端测试、13 个前端测试、TypeScript 类型检查、生产构建和两条打包路径均通过。发布验收还有两个阻塞项。固定上游的包元数据包含公开维护者邮箱，同时受到逐字节冻结约束。当前源码的外部封存评测也需要宿主机重跑。报告仅定位上游元数据条目，保留了原始文件和版权声明。

| 验收项 | 结果 | 实际证据 |
| --- | --- | --- |
| 固定上游字节与 Git 忽略规则 | PASS | 70 份源文件共 515,249 字节，SHA-256、Git blob SHA-1 和长度全部匹配。含元数据 71 项，忽略项 0，字节码 0。 |
| 直接 wheel 与独立 sdist 重建 wheel | PASS | 每个 wheel 97 个条目，含 71 个上游条目、10 个与 `datasets/sample/` 字节相同的样例及项目许可证。两份 wheel 分别离线安装，均可载入 8 条路由并运行掉电预设。 |
| 后端和 OpenAPI | PASS | 后端 48/48。实时 OpenAPI 和 UTF-8 LF 快照逐字节一致，共 8 条业务路由及 64,404 字节。 |
| 前端测试及生产预览 HTTP | PASS | Vitest 2 文件、13 项，`tsc --noEmit` 成功，Vite 生产构建成功。预览入口 HTTP 200，代理后的 Benchmarks 路由正确返回 `stale`、`overall_pass=false` 及 10 个原始布尔门禁。 |
| 完整上游测试 | FAIL | 原版默认套件运行 429 项，2 失败、36 错误、190 跳过。限定 CPU 子集运行 60 项，54 通过、6 跳过。 |
| 发布隐私及当前封存结果 | FAIL | 上游维护者邮箱与冻结约束冲突。当前源码命中哈希漂移，外部数据留在宿主机。 |
| 浏览器与实板验收 | 待验证 | 浏览器连接不可用，Chrome 启动请求未获得 Computer Use 权限。键盘焦点、强制配色、剪贴板和快速切换在真实浏览器中的表现仍待实测。树莓派温度、执行器 SLA 和实际断电耐久性也需要实板测量。 |
| 临时文件清理与归档 | 未完成 | 命令审批未通过，`.cache/audit/` 仍含本次的打包与测试临时文件。向 Obsidian 输出目录写入归档的审批也未通过，本报告已保存在仓库。 |

## 发现、修复与回归

本次证据来自源码、单进程 API 测试、独立 SQLite 连接、已验证归档和本机 HTTP 预览。未发现能让外部请求进入执行型反序列化器的交付代码路径。上游对照仅执行仓库自带的惰性哨兵。下列级别按观察到的工程影响评定。

| 编号 | 级别 | 模块 | 修复前位置 | 问题和复现依据 | 已落地修复与回归 |
| --- | --- | --- | --- | --- | --- |
| A01 | Medium | 上游溯源 | `backend/huey_pi_workflow/upstream_bridge.py:45`、`:85` | 原校验只读取清单中的 SHA-256 和长度，修改清单中的 Git blob 值也会返回通过。编译缓存被从枚举中排除。 | 锁定元数据摘要及提交，核对文件集合、SHA-256、Git blob SHA-1 和长度。交付时复核 70/70 及 0 字节码，见 `tests/backend/test_upstream_immutability.py:13`。 |
| A02 | Medium | 独立打包与字节约定 | `backend/pyproject.toml:10`、`:32` 和 `.gitattributes:1` | 初始 sdist 和 wheel 配置只有 MIT 标记及上游许可证，增强项目的 LICENSE 不在发行包。OpenAPI 字节比较测试读取文本，换行转换不会被发现。 | 将项目许可证纳入 sdist 和 wheel 元数据，固定源码哈希、快照和样例的 LF 签出。两条独立构建均校验许可证字节，API 快照使用 `read_bytes()`，见 `tests/backend/test_api_contract.py:20`。 |
| A03 | High | 原版包元数据 | `backend/upstream_baseline/pyproject.toml:11` | 源码检查定位到上游维护者邮箱字段。wheel 字节校验确认整个固定目录被打包。 | 受冻结和完整打包要求约束，保留该条目。报告与自研交付材料省略地址。发布隐私结论为 FAIL。 |
| R01 | High | SQLite 租约、ACK 与幂等入队 | `backend/huey_pi_workflow/dag_runtime.py:303`、`:367`、`:389` | 两个连接中，旧租约在新 worker 获得租约后仍可写入检查点。重试入队又把已完成任务写成 `QUEUED`。回收先查后改，返回集合可能包含并发易主的任务。 | 基于当前所有者、尝试次数和期限校验 ACK。回收以单条更新返回实际回收集合，重复入队保留原记录，批量 ACK 任一行失败就整体回滚。见 `tests/backend/test_runtime_regressions.py:22`、`:55`。 |
| R02 | High | WAL 检查点与句柄 | `backend/huey_pi_workflow/dag_runtime.py:254`、`:669`、`:803` | 构造期间出错时数据库连接和临时目录缺少统一回收。掉电分支继续用原连接和内存置信度，无法验证重新打开数据库后的结果。WAL 使用 `synchronous=NORMAL`。 | WAL 改用 FULL。模拟重启关闭连接，重新打开数据库，校验已提交的前缀并读取检查点输出。关闭状态和临时目录均有退出路径。禁用检查点时仍提交任务状态，恢复使用持久化输出的能力随配置关闭。见 `tests/backend/test_runtime_regressions.py:22`、`:85`。 |
| R03 | High | 模型槽容量 | `backend/huey_pi_workflow/dag_runtime.py:216`、`:243` | 同名槽从 300 MB 改为 2,300 MB，旧实现连续返回 300 MB。在已有任何预热命中后，首次载入新槽也可能被算作命中。 | 重用时校验工作集大小，尺寸变化时重新计费并按 LRU 驱逐。首次载入和重新分配都有准确的命中标记。见 `tests/backend/test_runtime_regressions.py:71`。 |
| R04 | High | 安全任务的依赖和分支 | `backend/huey_pi_workflow/dag_runtime.py:709`、`:740`、`:764` | 条件分支使用全局最近置信度，独立节点能覆盖直接父节点的判断。高优安全节点依赖低优采集时，采集会在发热条件下被跳过，安全节点仍显示成功。 | 条件分支从直接父节点取保守置信度，热背压保护高优节点的依赖链。覆盖 75°C 与 80°C 边界及重启之后的条件决策，见 `tests/backend/test_runtime_regressions.py:85`、`:103`。 |
| R05 | Medium | 双轴实验室资源模型 | `backend/huey_pi_workflow/lab_simulator.py:107`、`:140` | 512 MB 是有效请求值。较高重模型比例会让旧 API 返回 400。上游模拟给同一并发对的两个成员分配不同的 RAM，并按串行相加耗时。 | 超预算任务记录 `BLOCKED_RAM` 并继续其他任务。成对模拟共享 RAM、热和 OOM 条件，用并发对的最大工时计耗时。安全成功率由任务结果计算。见 `tests/backend/test_runtime_regressions.py:116`。 |
| R06 | High | 双轴实验室 WAL 对照 | `backend/huey_pi_workflow/lab_simulator.py:244`、`:267`、`backend/huey_pi_workflow/dag_runtime.py:1078` | 干净对照最多比较 40 项完成 ID。所有 ID 相同且内容不同、两侧同样少跑任务，或某个掉电轮次的恢复输出错误，均可留下成功状态。初始化计时和 SQLite 同步参数也不对齐。 | 双方使用 WAL/FULL，计时排除初始建库，轮次交替并共享崩溃选择。按完整批量检查持久化输出的 SHA-256，逐轮核对恢复数和输出。注入错误指纹时显示 FAILED，即使丢失数是 0。见 `tests/backend/test_runtime_regressions.py:126`。 |
| S01 | High | HTTP 和队列格式入口 | `backend/huey_pi_workflow/api.py:105`、`:126`、`backend/huey_pi_workflow/security.py:76`、`:90` | HTTP 上相同字段写两次时旧接口接受第二个值。内部重复键错误回显键名，未配对 Unicode 代理项可能在响应或字段字节校验处变成编码异常。 | 统一严格 UTF-8 JSON 解析，覆盖重复键、非有限数、深度和编码边界。重复键错误采用固定消息，输出写入沿用字节及深度约束。见 `tests/backend/test_api_contract.py:235`、`tests/backend/test_security_and_redaction.py:93`。 |
| S02 | Medium | 格式头、日志与 URL | `backend/huey_pi_workflow/security.py:140`、`:202`、`:381`、`:405`、`:419`、`:552` | 普通 JSON 文本提到一个 Python 方法名便被误判为 pickle。引号中的多词 PSK 整体漏检，Basic 的填充可留在输出，普通对象的 `k` 字段误报。非法 URL 端口复现 HTTP 500。 | 使用格式头或惰性 opcode 读取，按 JWK 上下文匹配，完整遮盖引号值及认证凭证，校验端口和 IPv6 格式。PEM 边界线性扫描后继续做排序合并。见 `tests/backend/test_security_and_redaction.py:42`、`:108`、`:121`。 |
| S03 | Medium | 审计缓存和响应脱敏 | `backend/huey_pi_workflow/service.py:707`、`:725`、`:804`、`:857`、`:589` | 旧版先清缓存再验证字节上限。超预算请求可返回拒绝并清掉原记录。重复键提示及部分自定义诊断还可以回显敏感片段。 | 校验通过后才修改审计缓存，带键的重置与检查共用同一把锁。独立缓存、被动查询和 429 拒绝语义由测试保持。对检查点诊断、标签和回放提示做输出脱敏。见 `tests/backend/test_api_contract.py:118`、`:235`、`:279`、`:290`。 |
| C01 | Medium | HTTP 路由和 CORS | `backend/huey_pi_workflow/api.py:116`、`:196` 和 `backend/huey_pi_workflow/service.py:644` | 允许来源的 OPTIONS 预检缺少请求 ID。自定义 DAG 缺失父节点仍返回 200。API 固定的 64 节点上限盖过可配置上限，越界的掉电索引在两侧含义不同。 | 最外层 CORS 生成预检 ID，413、500 及分块请求复用严格 ASCII ID。自定义图错误映射到锁定的 400 错误码，发布模型支持配置范围并校验掉电索引。见 `tests/backend/test_api_contract.py:189`、`:254`、`:265`、`:305`。 |
| C02 | Medium | 对照判定与设置 | `backend/huey_pi_workflow/service.py:97`、`:224`、`:295`、`:344`、`:552`、`:561` | 合法 JSON 标量或损坏 JSON 在非有限数预设路径可引发异常。旧 RAM 统计把所有同父节点相加，单节点超额还可能显示通过。守护侧异常状态回退到 PASSED 标签，模拟温度可标为真实传感器。 | 按实际 JSON 输入判定双方，按依赖、时长及 worker 槽计算峰值，直接使用守护侧真实状态，模拟遥测标清来源。设置提供可继承的布尔选项。见 `tests/backend/test_api_contract.py:39`、`:68`、`:265`。 |
| B01 | High | 外部固定清单 | `benchmarks/run_sealed_benchmarks.py:55`、`:70`、`:283` | 原实现检查的是运行时清单自报的哈希。清单和文件共同替换时仍可通过。校验和消费分两次读取，没有固定验证后的字节。 | 锁定 38 个相对文件名及 SHA-256 的规范摘要，拒绝重复及越界路径。执行器只接收读入并验证过的字节。封存文件的替换和未列项在进程内用例中覆盖。见 `tests/backend/test_benchmark_provenance.py:35`。 |
| B02 | High | 测量分母与未预期异常 | `benchmarks/run_sealed_benchmarks.py:156`、`:225`、`:291`、`:448`、`:554`、`:710` | 空规范能得到虚构的单节点。CWL 自环被删去。无对应执行的上游计时也进入 p95，分套件错误写死为 0。NAB 门禁只要求有 60 窗和零 OOM，未要求 60 窗实际通过 SLA。 | 空规范拒绝、自环保留给编译器，分开计领域拒绝与未预期异常。p95 使用同案双方成功的配对计时，NAB CI 要求 6 流的 60 窗全部通过。Tier 2 使用各预设可观察结果，Tier 3 校验阻断原因和完整脱敏区间。见 `tests/backend/test_benchmark_provenance.py:67` 和本报告的本地 Tier 2/3 实测。 |
| B03 | High | 评测摘要和无误绿 | `backend/huey_pi_workflow/benchmark_provenance.py:51`、`:126`、`:131` | 旧摘要未覆盖 `verification_status`。该字段与整体通过可互相矛盾。字符串 `"false"` 被转为布尔真。读者也可能把 README 历史数值当作当前结果。 | 新摘要覆盖除自身外的完整评测内容，严格校验布尔门禁和源码清单。历史产物保持原字节，API 降级为 stale 且整体失败。两份 README 标注历史口径。见 `tests/backend/test_benchmark_provenance.py:121`、`:141`、`:162`。 |
| F01 | Medium | 请求竞态与默认值 | `frontend/src/components/WorkflowInspectorTab.tsx:159`、`:230`、`frontend/src/App.tsx:29`、`frontend/src/api/client.ts:39` | 点击预设启动请求，随后选择变化的 effect 会再次启动并取消同一请求。切换时旧结果仍能显示。响应体读取失败的 HTTP 200 可返回空对象引用。任一初始请求失败时，另一个成功结果被丢弃。 | 同一标签由单个请求控制器负责装载和取消。分开处理 meta 与预设，按字段保护已经编辑的值，提交时只传脏字段。校验成功响应的对象形状，并在读取响应体后检查取消状态。见 `frontend/src/__tests__/interaction.test.tsx:12` 与 `frontend/src/__tests__/contract.test.ts:62`。 |
| F02 | Medium | 前端门禁呈现 | `frontend/src/components/BenchmarksTab.tsx:26`、`:154`、`:165` | 历史数据页面仍把成功门禁渲染为当前验证。个别门禁的通过与失败仅使用颜色区分。 | 历史数据用中性状态展示原始键和 PASS/FAIL 文本，整体绿色要求当前来源已验证。生产预览 API 检查及 `frontend/src/__tests__/interaction.test.tsx:46` 覆盖。 |
| F03 | Low | 焦点、主题、动效与剪贴板 | `frontend/src/components/ConfirmClearControl.tsx:27`、`:86`、`frontend/src/components/CopyButton.tsx:19`、`frontend/src/hooks/useTheme.ts:48`、`frontend/src/hooks/useAnimatedNumber.ts:6` | Undo 消失时可失去焦点，晚到的复制结果可覆盖新状态，跨标签 `localStorage.clear()` 不更新主题。非有限目标及无效时长也可导致遥测首帧异常。 | 确认、取消、Undo 使用焦点回落路径。复制操作具有顺序保护和持久失败提示，主题同步检查存储区，遥测首帧有限且非负。保留单行 tablist、原生 summary 与减弱动效，并在强制配色时保留选中下划线。见 `frontend/src/__tests__/interaction.test.tsx:67`。真实浏览器交互验证受当前权限限制。 |

## 关键命令和实测结果

Windows 使用 Python 3.12.15、SQLite 3.53.1、Node 24。后端执行统一设置 `PYTHONDONTWRITEBYTECODE=1` 并使用 `-B`。沙盒中的默认 pytest 临时目录不可读，因此本次设置 `PYTEST_DEBUG_TEMPROOT` 到工作区临时目录。命令本身仍使用仓库要求的参数。

| 工作目录 | 命令 | 实际输出或退出状态 |
| --- | --- | --- |
| 仓库根目录 | `.venv\Scripts\ruff.exe check backend/huey_pi_workflow backend/scripts tests/backend benchmarks` | `All checks passed!` |
| 仓库根目录 | `.venv\Scripts\mypy.exe --strict --config-file backend/pyproject.toml backend/huey_pi_workflow backend/scripts tests/backend benchmarks` | `Success: no issues found in 20 source files` |
| 仓库根目录 | `.venv\Scripts\python.exe -B -m pytest tests/backend -v` | `48 passed, 1 warning`。Starlette 提示测试客户端的 `httpx` 集成已弃用。 |
| 仓库根目录 | `.venv\Scripts\python.exe -B backend\scripts\export_openapi.py` | `Exported OpenAPI schema (64404 bytes) to openapi.json`，SHA-256 为 `7845a13bdd6e206ccb263638630eca6a050c528c6c993ab339dd255345a050fa`。 |
| `frontend/` | `npx.cmd vitest --run` | `Test Files 2 passed (2)`，`Tests 13 passed (13)`。 |
| `frontend/` | `npx.cmd tsc --noEmit` | 退出码 0，无诊断。 |
| `frontend/` | `npx.cmd vite build` | Vite 8.4.1 转换 1,631 个模块。生产 JS 272.94 kB，gzip 82.78 kB。CSS 19.15 kB，gzip 4.42 kB。 |
| `backend/`、解包后的 sdist 根目录 | `python -B -m hatchling build -t wheel -t sdist` 与 `python -B -m hatchling build -t wheel` | 直接与独立重建的 wheel 各 97 个条目，两份产物均经 `uv pip install --offline --no-cache --no-deps --target <隔离目录> <wheel>` 验证。 |
| 隔离的上游测试工作目录 | `python -B <仓库>/backend/upstream_baseline/runtests.py` | `Ran 429 tests`，`FAILED (failures=2, errors=36, skipped=190)`。实测原因包括 Windows 缺少 `time.tzset()`、SQLite 文件仍被上游测试持有、可选的 Redis 组件缺失、硬编码临时路径被拒及超时断言。 |
| 仓库根目录 | `.venv\Scripts\python.exe -B backend\upstream_baseline\runtests.py serializer registry priority immediate crontab helpers huey.tests.test_storage.TestMemoryStorage` | `Ran 60 tests`，`OK (skipped=6)`。 |

上游冻结清单的 SHA-256 为 `e8c119267077608ffb3f35eaa2fdc8aec17f0cf71dc8b2869c81b2e738a9801c`。对 71 项运行 `git check-ignore --no-index --stdin`，没有忽略项。上游测试中的 Windows 句柄问题可定位到 `backend/upstream_baseline/huey/tests/test_storage.py:506`，时区依赖可定位到 `backend/upstream_baseline/huey/tests/test_utils.py:30`，硬编码文件存储路径可定位到 `backend/upstream_baseline/huey/tests/test_storage.py:669`。官方仓库确认了对应源提交。 [固定的上游提交](https://github.com/coleifer/huey/commit/7ea73730b9b6d413effdd67880970eb3e674974c)

对界面另行核对了首屏 `color-scheme` meta、CSS `:has()` 级联、仅在写入时判断系统与显式主题的分歧、原生 `details/summary`、无 `aria-controls` 的单行 tablist 和减弱动效分支。Node 回归验证了取消中的响应体、历史门禁的可见 PASS/FAIL、初始标签及遥测渲染。 [Chrome 的主题切换指南](https://github.com/GoogleChrome/modern-web-guidance/blob/main/skills/modern-web-guidance/guides/ui-components/dark-mode-toggle.md)

隐私扫描覆盖 63 个自研源码、测试、样例及报告文件。本机路径和代理端口命中为 0，排除保留域的测试值和合成 URI 后，邮箱模式候选为 0。冻结上游中的邮箱条目见 A03。

## 评测快照与当前本地结果

`docs/test_metrics.json` 保持历史字节，文件 SHA-256 为 `f8e17cc998dcadc7ede4699a4294e8606a2489a8ca6de72cc42d3b2023596a99`。已按旧格式独立重算其存量 `metrics_sha256`，与记录相符。两份 README 的样本数、通过数、百分比和历史延迟与该快照核对一致。

| 指标 | 历史快照 | 当前 Windows 本地验证 |
| --- | --- | --- |
| Serverless Workflow 与 CWL | 16 与 15 份。上游 0/16、10/15，加固 16/16、15/15，未预期异常 0。历史上游和加固 p95 为 25.078、16.430 ms。 | 固定清单、解析拒绝、异常计数及配对分母通过进程内用例。完整外部样本留给宿主机。 |
| NAB | 6 流、57,203 行、60 窗，Guard 通过 60，重分支跳过 53 窗（88.33%），OOM 0。 | 当前门禁要求全部 60 窗成功。该套件衡量遥测驱动的调度结果和安全 SLA。 |
| Tier 2 故障与格式 | 14 项，上游记录 13 个问题，加固 0 个漏洞判定。 | 14 项，上游 10 个实际漏洞判定、2 项仅格式识别标记 `NOT_RUN`。加固漏洞判定 0。掉电、RAM、温控、pickle 和分支子项均为 100%。 |
| Tier 3 WAL | 上游完成 77.5%，加固 100%，提交减少 90.4%。 | 同样的 120 任务、3 轮、20% 注入概率。上游 77.5%，加固 100%，SQLite 提交减少 90.8%。恢复输出检查通过，干净输出 SHA-256 为 `b248ace8ddfc1509f8f879dcd7338caf20a5b70d429742a4a67c0fad6c99808e`。 |
| Tier 3 数据和脱敏 | 边界拒绝 7/7，15 类样本召回 100%，15 个良性样本误报 0%。 | 边界拒绝 7/7，15 类完整目标区间覆盖 15/15，良性误报 0/15。 |

当前 WAL 计数基于 SQLite 工作负载事务。恢复实验使用落盘数据库、受控故障注入与重新打开连接，实际 SD 卡物理写入次数和断电保障需要板载实验。外部 38 文件没有在沙盒中读取，本地 Tier 2 和 Tier 3 数字也没有写入历史快照。

## 宿主机封存重跑及交付物

本次改动命中 `TRACKED_SOURCE_FILES` 的 10 个文件，原文件共 12 个。

- `backend/huey_pi_workflow/api.py`
- `backend/huey_pi_workflow/api_models.py`
- `backend/huey_pi_workflow/benchmark_provenance.py`
- `backend/huey_pi_workflow/config.py`
- `backend/huey_pi_workflow/dag_runtime.py`
- `backend/huey_pi_workflow/lab_simulator.py`
- `backend/huey_pi_workflow/security.py`
- `backend/huey_pi_workflow/service.py`
- `backend/huey_pi_workflow/upstream_bridge.py`
- `benchmarks/run_sealed_benchmarks.py`

宿主机应对照固定的 38 文件清单重跑，并按新快照同步两份 README。退出码 0 表示各门禁通过，1 表示完成但存在失败门禁，2 表示前置清单或源码一致性未通过。成功写入的快照要经当前源码读取，复核 `verification_status`、逐项 `ci_gates` 和 `overall_pass`。

```powershell
$env:HUEY_PI_SEALED_DIR = "<仓库外的封存目录>"
$env:PYTHONDONTWRITEBYTECODE = "1"
.venv\Scripts\python.exe -B benchmarks\run_sealed_benchmarks.py
```

交付文件包括本报告 `docs/AUDIT_AND_TEST_REPORT.md`、契约 `docs/API_CONTRACT.md`、生成快照 `backend/docs/openapi.json`、后端 `tests/backend/` 与前端 `frontend/src/__tests__/` 回归。生产前端位于 `frontend/dist/`。

---

## 宿主机最终验收与封存评测闭环记录（2026-12-06）

在 Codex CLI 沙盒审计完成后，宿主机对所有沙盒受限项逐一执行了独立复核与闭环验证，最终发布就绪结论更新为 **`PASS`**（树莓派实板物理断电与 microSD 物理写放大仍如实标注为硬件级观察项）：

| 宿主机复核项 | 最终结果 | 实测证据 |
| --- | --- | --- |
| 三层外部封存盲测重跑（38 份外部文件） | **PASS** | `HUEY_PI_SEALED_DIR` 指向仓库外 38 份外部文件（`1,799,439 B`），运行 `benchmarks/run_sealed_benchmarks.py` 退出码 `0`：`verification_status: "evaluated"`、`overall_pass: true`、`10/10` CI 门禁全绿、`drifted_files: []`、`metrics_sha256: eefe4d92:...:9fb0fdcd`。Tier 1A 配对 p95 为上游 `53.582 ms` vs 加固 `16.843 ms`（`100.0%` 通过）；Tier 1B NAB `60/60` 通过（`0` OOM，`88.33%` 跳过重模型）；Tier 2 上游 `10` 漏洞 + `2` `NOT_RUN` vs 加固 `0` 漏洞；Tier 3 WAL 恢复 `100.0%`、SQLite 提交减少 `90.8%`、干净输出哈希等价 `true`、DoS 拦截 `7/7`、15 类脱敏召回 `100.0%` / 误报 `0.0%`。 |
| 文档口径与指标同步 | **PASS** | `README.md` 与 `README.zh.md` 已同步为宿主机最新已验证指标，并移除历史/陈旧快照提示。 |
| 上游冻结与双路径打包复核 | **PASS** | 70 份上游文件字节/SHA-256/Git blob SHA-1 全部匹配，`0` `.pyc`。`uv build --wheel --sdist` 直接 wheel 与解包 sdist 重建 wheel 均为 `97` 项（含 `71` 项上游基准、`10` 份样例、`2` 份许可证、`0` `.pyc`）。 |
| 后端 / 前端 / 依赖安全门禁 | **PASS** | `ruff` 0 问题，`mypy --strict`（20 源文件）0 问题，`pytest tests/backend` `48/48` 通过，`vitest --run` `13/13` 通过，`tsc --noEmit` 0 错误，`vite build` 成功，`npm audit` `0` 漏洞。 |
| 实机生产预览浏览器 QA 与截图审核 | **PASS** | 在 `http://127.0.0.1:4173`（代理 `:8000`）完成全量实机交互验收：控制台/页面/非预期 HTTP `>= 400` 均为 `0`；快速切换预设零竞态闪烁；策略仅提交脏字段；`ConfirmClearControl` 在取消/确认/撤销及 Undo 消失后均不回落至 `document.body`；`CopyButton` 与无 `aria-controls` 单行 tablist 通过；Benchmarks 面板全部 10 项门禁均显式渲染 `· PASS` 文本；`1440px` / `768px` / `375px` 均 `0` 水平溢出；7 张刷新后的生产截图全部通过独立视觉审核。 |
| A03 上游元数据与清理/隐私预检 | **PASS** | 已删除 `.cache/` 临时目录与审计原始草稿；`backend/upstream_baseline/pyproject.toml:11` 属于不可变上游 MIT 原作者公开维护者字段，受仓库上游归属豁免策略保护并保持字节不变，且发布前全仓库隐私与敏感痕迹干跑校验实现 `0` 命中。 |
