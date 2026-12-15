# 从工具库生成 ProofMesh 离线快照（纯 Rust 工具链）

运维侧直接使用与目标 Host 同版本的 Rust 二进制（`pm-service` 内置 `toolkit_snapshot` 与 `toolkit_review`）及 Git 生成并校验快照，**不再依赖任何 Python 脚本**。Host 本身不访问 Git，不执行工具库中的任何脚本。

```sh
toolkit=../goldbach-grh-circle-toolkit
revision=$(git -C "$toolkit" rev-parse 'HEAD^{commit}')
cargo run --locked --manifest-path rust/Cargo.toml -p pm-service --example toolkit_snapshot -- \
  --toolkit-dir "$toolkit" --revision "$revision" \
  --source-repo https://github.com/goldbach-proofs-resources/goldbach-grh-circle-toolkit \
  --out /srv/proofmesh/toolkit-catalog.json
```

`dev` 分支已合入 [#673](https://github.com/ProofMesh-org/ProofMesh/pull/673)（文献条目支持）与 [#677](https://github.com/ProofMesh-org/ProofMesh/pull/677)（`search_verified_lemmas`）。如需兼容尚未包含 `#673` 的旧版 Host，可显式加 `--without-literature` 生成两类快照。生成器在进程内直接调用生产加载器 `ToolkitCatalog::from_json_str` 完成全量校验，失败时报错并保留上一个文件。

可将生成步骤交给部署侧定时任务，例如每三小时先 fetch 经批准的上游分支，解析完整提交 SHA，再从该提交生成文件。对比上次成功部署的 SHA，未变化时跳过。只有校验和原子替换成功后，才滚动重启设置了 `PROOFMESH_TOOLKIT_CATALOG=/srv/proofmesh/toolkit-catalog.json` 的 Host。

## 已合入的 parity 工具库（main@cf8654a）

当前 Schema v2 快照从工具库 `main@cf8654ab20f1d8a3180a2a84d544f8990fc24f5f` 生成，共 1179 条（552 kit / 413 barrier / 214 literature），其中三套 parity 核心库均已合入并可通过 `only_importable=true` 精确检索：

| 工具库 | 合并 PR / SHA | Stage | Symbols | 关键内容 |
| --- | --- | --- | --- | --- |
| `VaughanHeathBrownKitCore` | #777 / `a480ff67ef8a6d210ed0222decedc6a059b896da` | `verify` | 15 | Vaughan identity、有限和分解、Type I/II 双重和重索引 |
| `LargeSieveDispersionKitCore` | #780 / `3565d1f7fdff99dd9381c9bf1176b5cde9756c31` | `harmonic` | 12 | L² 对偶、Schur test、Halász–Montgomery 大值、双线性色散 |
| `ReflectedCorrelationKitCore` | #781 / `cf8654ab20f1d8a3180a2a84d544f8990fc24f5f` | `explicit-bounds` | 33 | 反射对称、模 6 分块、gcd 分片/Möbius 展开、离散 Abel |

三套库的模块均为最小精准 Mathlib 导入、无 `sorry`/自定义 `axiom`/`native_decide`/GRH，`#print axioms` 仅为 `[propext, Classical.choice, Quot.sound]`。实测 `ToolkitCatalog::search` 对三套库各返回 1 条精确命中（`reuse_mode=reference_or_request_import`，0 barrier hits）；`only_importable=true` 的宽查询（Vaughan / sieve / reflected / parity / Möbius / zeta）只返回 kit，零 `research_reference` / `literature_caveated` / `barrier_warning` 泄漏。MCP `initialize` 的 `DECOMPOSITION_GUIDANCE` 已要求先调用 `check_route_barriers`、检索时使用 `only_importable=true`、晋升前调用 `validate_parity_promotion`，并由 `pm-service/tests/mcp_service.rs` 的初始化握手指令回归测试锁定。

## Planner 复核路线

1. 在拆题前和连续失败后调用 `search_toolkit_catalog(query="parity", kind="barrier")`。外部台账的 FALSE 等状态仅针对台账中描述的具体命题。Schema v2 快照可用 `family_id`、`parity_class`、`shift_regime`、`representation_kind`、`target_shift_regime` 精确过滤；响应中的 `uniformity_warning` 与 `barrier_hits` 直接给出目标 shift 的均匀性警示与失败总账雷达。新路线可先用只读的 `check_route_barriers(route_description=..., parity_class=..., shift_regime=...)` 查精确壁垒命中；Planner / Admin 用 `validate_parity_promotion(candidate=...)` 预检候选 JSON，R2 空心归约与 `InsufficientEvidence` 一律返回 `promoted:false` 与拒绝码。
2. 复制命中的完整壁垒 ID，例如 `B09-grh-pointwise-single-log-gap`，将其作为 `query` 搜索 `kind="literature"`。查看 `audit_status`、`unrefereed`、`provenance_tier` 和假设。用 `next_offset` 翻页。
3. 按 `related_toolkit_modules` 搜索 `kind="kit"` 并传目标 `task_id`。同时用 `search_verified_lemmas` 查集群已验证的引理。文献只提供思路，只有 Host 给出 `direct_import` 时才直接导入。
4. 需要离线复核材料时，运行下列纯 Rust 命令：

```sh
cargo run --locked --manifest-path rust/Cargo.toml -p pm-service --example toolkit_review -- \
  --catalog /srv/proofmesh/toolkit-catalog.json \
  --barrier B09-grh-pointwise-single-log-gap
```

## 合并后提炼

在运维侧的合并后流程中，可把 `get_merged_proof` 的 JSON 结果对象保存在私有目录，运行下列命令生成低优先级工单草案（仅当 `tool_maker` 非空时进入人工复核队列，用模块名和 `source_sha256` 去重）：

```sh
cargo run --locked --manifest-path rust/Cargo.toml -p pm-service --example toolkit_review -- \
  --merged-proof ./merged.json --threshold 800
```

只处理已通过编译检查、状态为 `MERGED` 且超过阈值的 Lean 源码。输出只含定位信息和检查清单，不回显证明正文。此工具不运行外部证明、不自动发单或发布。

## 输入约定

生成器直接读取 Git 提交对象，忽略工作树和暂存区。它合并 `docs/tool_catalog.json` 与 `docs/catalog.d/`、`docs/route_barriers_2026.json` 与 `docs/route_barriers.d/`，并投影 `docs/literature/index.d/` 的审计和分类字段。Lean 和 Mathlib 版本取自根目录或 `.github/ci-lean-env/` 的同一组文件。输出按种类、ID 排序。重名、格式错误、符号链接、非法 `source_repo`、超限（64 MiB）或校验失败时立即停止。
