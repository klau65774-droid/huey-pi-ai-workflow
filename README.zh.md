# huey-pi-ai-workflow

> **语言**：[English](README.md) | **简体中文**

**面向树莓派 4B（4 GB RAM）的离线断电可恢复、内存/温控感知嵌入式 AI Workflow DAG 调度引擎与对照控制台** —— 基于固定未修改的 [`coleifer/huey`](https://github.com/coleifer/huey)（`MIT`，commit `7ea73730`，70 个文件哈希字节级校验）构建。

全链路 **100% 本地 CPU 确定性运行**，**零 Redis、零 Docker、零 PyTorch 重依赖、零付费外部 LLM API**，既可在 Windows / Linux 开发机本地完成全量开发与盲测，也可直接打包安装到 **树莓派 4B（4 GB RAM / Cortex-A72 ARM64）** 硬件部署。

---

## 为什么面向树莓派 4B 4 GB 做这层加固（上游已复现痛点）

将未修改的 `coleifer/huey`（`7ea73730`）直接用于树莓派 4B 4 GB 嵌入式 AI 多阶段流水线时，会触发 4 类可稳定复现的工程故障：

1. **掉电 / OOM 导致在途 AI 任务永久丢失（`huey/storage.py:936-948`）**：`SqliteStorage.dequeue()` 在任务执行前就执行 `DELETE FROM task WHERE id = ?`。树莓派推理途中一旦断电或被 Linux OOM-Killer 终止，当前阶段与后续整条 `then()` 流水线全部蒸发（恢复率 `0%`）。
2. **默认 `pickle.loads()` 序列化安全风险（`huey/serializer.py:5,28,31`）**：本地队列数据库若被损坏或篡改，反序列化时可直接触发 `__reduce__` 任意代码执行（RCE），且日志未对 Wi-Fi 密码、MQTT 凭证、JWT/API Key 做脱敏。
3. **缺少 4 GB 内存模型槽互斥与 80°C 温控背压（`huey/consumer.py:86-145`）**：并发 Worker 盲目同时拉起量化小模型（如 1.82 GB SLM + 0.96 GB 视觉模型 = 2.78 GB > 2.56 GB 可用 AI 预算）直接打爆 OOM；在 SoC 超 80°C 降频时仍持续执行低优后台索引任务，导致关键安全执行器饥饿超时。
4. **仅支持线性 `then()` 链（`huey/api.py:517-519,895-899`）**：无法表达多父节点 Fan-In 融合与置信度条件级联（如 `TinyVLM` 置信度 `>= 0.75` 时跳过 1.8 GB 重模型），无环路检测，且逐条 SQLite 自动提交会加剧树莓派 microSD 卡写放大。

---

## 系统架构

```mermaid
flowchart LR
    Sensor["树莓派 4B 传感器 / 摄像头 / 遥测流"] --> Guard["严格 RFC-8259 JSON & 防 Pickle 门禁"]
    Guard --> Compiler["Kahn 拓扑 DAG 编译器（环路与节点预算检查）"]
    Compiler --> WAL["DurableEdgeStore（SQLite WAL · 微批 Lease/ACK · 步骤检查点）"]
    WAL --> Gov["树莓派 4B 4GB 治理器（LRU 模型槽互斥 · thermal_zone0 75°C/80°C 背压）"]
    Gov --> Cascade["置信度级联路由（TinyVLM -> 条件 Fallback -> Fuse -> 安全执行器）"]
    Cascade --> Redact["15 类 OOD 边缘凭证脱敏器（Wi-Fi / MQTT / JWT / PEM / API Key）"]
    Redact --> UI["FastAPI + React 19 对照控制台（原版 coleifer/huey vs 加固引擎）"]
```

---

## 生产构建实测截图

| Workflow 对照台（深色 · 1440px） | Workflow 对照台（浅色 · 1440px） |
| :---: | :---: |
| ![Workflow Inspector Dark](docs/screenshots/01_inspector_dark_desktop.png) | ![Workflow Inspector Light](docs/screenshots/02_inspector_light_desktop.png) |

| 树莓派 4B 资源与 WAL 实验室（1440px） | 安全审计与 15 类脱敏沙盒（1440px） |
| :---: | :---: |
| ![Pi 4B Resource Lab](docs/screenshots/03_resource_lab_dark_desktop.png) | ![Security and Redact](docs/screenshots/04_security_dark_desktop.png) |

| 封存盲测基准面板（`10/10` CI 门禁） | 平板（`768px`）与手机（`375px`） |
| :---: | :---: |
| ![Benchmarks Dashboard](docs/screenshots/05_benchmarks_dark_desktop.png) | ![Tablet 768](docs/screenshots/06_inspector_tablet_768.png) ![Mobile 375](docs/screenshots/07_inspector_mobile_375.png) |

---

## 三层外部封存盲测结果（`10/10` CI 门禁全绿）

全部 38 份外部数据集文件（`1,799,439 B`，严格存放在仓库之外）在进入评测前均于内存中对照固定 38 文件 SHA-256 规范清单校验，且 [docs/test_metrics.json](docs/test_metrics.json) 中 12 个受控源码文件哈希与当前工作树零漂移一致（`verification_status: "evaluated"`、`overall_pass: true`、`drifted_files: []`、`metrics_sha256: eefe4d92:...:9fb0fdcd`）：

| 评测层级与外部数据集 | 开源许可 | 未修改 `coleifer/huey` (`7ea73730`) | `huey-pi-ai-workflow` | 验收门禁 |
| :--- | :--- | ---: | ---: | :--- |
| **Tier 1A · CNCF Serverless Workflow**（`16` 份规范） | Apache-2.0 | `0/16` (`0.0%`) | **`16/16` (`100.0%`)** | **PASS**（`0` 异常） |
| **Tier 1A · CWL v1.2 一致性 DAG**（`15` 份规范） | Apache-2.0 | `10/15` (`66.67%`) | **`15/15` (`100.0%`)** | **PASS**（`0` 异常） |
| **Tier 1A · 外部工作流规范汇总**（`31` 份规范） | Apache-2.0 | `32.26%` (`p95 53.582 ms`，`10` 组配对) | **`100.0%`** (`p95 16.843 ms`，`10` 组配对) | **PASS**（+67.74 pp） |
| **Tier 1B · Numenta NAB 真实遥测流**（`6` 份 CSV，`57,203` 行，`60` 窗） | MIT | `0/60` (`0.0%`) | **`60/60` (`100.0%`)** · **`0` OOM** · **`88.33%` 跳过重模型**（`53/60`） | **PASS** |
| **Tier 2 · 树莓派 4B 故障与安全对抗**（`14` 项） | 确定性对抗 | `10` 个实际漏洞（`2` 项仅格式检测标记 `NOT_RUN`） | **`0` 个脆弱点**（掉电恢复 / 4GB 零 OOM / 80°C SLA / 防 Pickle 全 `100.0%`） | **PASS** |
| **Tier 3 · 交替多轮 SQLite WAL 持久性**（`120` 任务 × `3` 轮，`20%` 崩溃） | 确定性压测 | `77.5%` 恢复 | **`100.0%` 恢复** · **SQLite 提交减少 `90.8%`**（干净输出哈希等价 `true`） | **PASS** |
| **Tier 3 · DAG / JSON / 内存 DoS 预算**（`7` 项探针） | 确定性探针 | 无边界 | **`7/7` (`100.0%` 拦截)** | **PASS** |
| **Tier 3 · 15 类 OOD 边缘日志脱敏**（`15` 敏感 vs `15` 良性诱饵） | 确定性对抗 | `0%`（明文） | **`100.0%` 完整区间召回 · `0.0%` 良性误报** | **PASS** |

---

## REST API 路由总览（全部 8 条路由）

实时 `app.openapi()` 与 [backend/docs/openapi.json](backend/docs/openapi.json) 逐字节一致（完整契约见 [docs/API_CONTRACT.md](docs/API_CONTRACT.md)）：

| 方法 | 路径 | 说明 |
| :--- | :--- | :--- |
| `GET` | `/health` | 健康检查（`{"status": "ok"}`） |
| `GET` | `/api/v1/meta` | 服务版本、70 文件上游哈希证明、实时 `HUEY_PI_*` 树莓派 4B 默认预算 |
| `GET` | `/api/v1/presets` | 获取 8 个树莓派 4B 4 GB 嵌入式 AI Workflow 场景预设 |
| `POST` | `/api/v1/inspect/preset` | 双引擎并排执行指定预设（原版 `coleifer/huey` vs 加固引擎） |
| `POST` | `/api/v1/inspect/custom` | 对自定义 DAG JSON、故障注入配置与硬件策略做并排检查 |
| `POST` | `/api/v1/lab/simulate` | 执行双轴实验室压测（4 GB 模型槽与温控背压 + 交替多轮 SQLite WAL 掉电基准） |
| `POST` | `/api/v1/security/audit` | 防 Pickle / 严格 JSON 审计、独立 `audit_sandbox` 幂等重放与 15 类 OOD 脱敏 |
| `GET` | `/api/v1/benchmarks` | 返回带密码学溯源校验的三层基准数据与原始 `ci_gates` |

---

## 三步快速启动（Windows / Linux / 树莓派 4B ARM64）

### 1. 安装后端并运行确定性测试

```powershell
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe fastapi "uvicorn[standard]" "pydantic>=2.8" "pydantic-settings>=2.4" anyio httpx pytest ruff mypy pyyaml hatchling
uv pip install --python .venv\Scripts\python.exe --no-deps -e backend
$env:PYTHONDONTWRITEBYTECODE = "1"
.\.venv\Scripts\python.exe -B -m pytest tests/backend -v
```

### 2. 启动后端服务与 React 19 控制台

```powershell
# 终端 1：启动 FastAPI（:8000）
.\.venv\Scripts\python.exe -B -m uvicorn huey_pi_workflow.api:app --host 127.0.0.1 --port 8000

# 终端 2：启动前端控制台（:5173，自动代理 /api 与 /health 到 :8000）
cd frontend
npm install
npm run dev
```

### 3. 复现外部封存三层盲测

数据集获取与校验详见 [datasets/README.md](datasets/README.md) 与 [docs/USAGE_GUIDE.md](docs/USAGE_GUIDE.md)：

```powershell
$env:HUEY_PI_SEALED_DIR = "<外部封存数据集目录>"
.\.venv\Scripts\python.exe -B benchmarks\run_sealed_benchmarks.py
```

---

## 开源许可与上游署名

本项目采用 **MIT License**（见 [LICENSE](LICENSE)）。

`backend/upstream_baseline/` 中包含原封不动的 [`coleifer/huey`](https://github.com/coleifer/huey)（commit `7ea73730b9b6d413effdd67880970eb3e674974c`）：
`Copyright (c) 2017 Charles Leifer`（MIT License）。
