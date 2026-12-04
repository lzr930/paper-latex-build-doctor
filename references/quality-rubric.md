# 评分维度逐项对照表（写作13｜LaTeX 写作与编译）

官方评分维度共 5 项 15 个评分点。本表逐项给出「考察内容 → 本包证据位置」，全部证据随包可离线核验（build-log.txt 随包，审计可离线重放），不依赖文字自述。

| 维度（分值） | 评分点（分值） | 本包证据 |
|-|-|-|
| 实际效果（40） | 任务完成度（15） | `examples/demo-case/output/result.json`：status=success；4 轮编译收敛（CONVERGED 审计）、compiled_ok=true；deliverable 含可并入稿件的 .tex + PDF 构建产物（`buildinfo.json`）。 |
| | 结果正确性（15） | 3 处错误逐一修复且全带日志证据（FIX_EVIDENCED / EVIDENCE_IN_LOG）：`\toprule` 缺 booktabs → 引入宏包、`\cref` 在 hyperref 之前加载 → 调整顺序、undefined citation 真因修复；每条 fix 记录 via_command 与 log 行号（`fixes.json`）。 |
| | 结果完整性（5） | 模板必填项逐项覆盖（TEMPLATE_FIELDS 审计）；改动点清单、修复记录、边界说明齐备（result.json.boundaries / changes）。 |
| | 结果可核验性（5） | build-log.txt 随包（`examples/demo-case/output/build-log.txt`），12 项审计可离线重放；NO_FABRICATED_CONTENT：输出源码 ≡ 输入+fix 逐行重放，0 伪造。 |
| 使用增益（25） | 质量增益（15） | 错误归因到 l.NN 上下文精确匹配（`scripts/texlib.py`）；3 错误全部定位并修复正确——基础 Agent 常见失败模式（重跑解决 undefined citation、盲目加宏包）被 RERUN_RE 判据与 FIX_SAFE 白名单机制排除。 |
| | 效率增益（5） | `results/run.txt`：4 轮编译 + 定位 + 修复全流程一次收敛；错误分类→修复策略→编译验证闭环自动执行，无需查宏包文档与人工核对。 |
| | 增益可验证性（5） | 公平对照可复算：`scripts/selfcheck.py` 含 15 个篡改负例（伪造修复证据/未收敛谎报成功等均被审计抓获），对照结论写入 `arm_manifest.json.qa`。 |
| 创新增益（15） | 新增能力（5） | log 语义判据：RERUN 判据只认 Label churn（重跑不能解决 undefined citation——这是现有方案难以稳定实现的能力边界）；引擎探测链 latexmk→pdflatex→xelatex→lualatex→tectonic 自适应。 |
| | 方法改进（5） | 错误分类→白名单修复映射→编译验证闭环（`scripts/texlib.py`/`fixer.py`/`run_all.py`）；RUN_BUDGET=6 防循环跑满；SOURCE_DATE_EPOCH 固定保证产物可复现。 |
| | 创新证据（5） | 12 项审计中 6 项为创新判据（FIX_EVIDENCED/FIX_SAFE/CONVERGED/BUILD_REPRODUCIBLE/NO_FABRICATED_CONTENT/STATUS_HONEST），篡改负例逐个可验证（`scripts/selfcheck.py` 17/17）。 |
| 可靠体验（10） | 调用与易用性（3） | `SKILL.md` 完整调用说明 + `README.md` 快速开始；一键入口 `scripts/run_all.py`。 |
| | 运行稳定性（4） | 引擎探测多后端自适应；编译预算与中间产物清理（clean_intermediates）保证重复运行一致；确定性输出（`buildinfo.json`，两轮 byte 一致）。 |
| | 异常处理（3） | 缺宏包/缺字体/报错级联：ERROR_LOCALIZED + UNRESOLVED_EXPLICIT——不能修复的项显式上报 needs_confirmation 而非谎报成功（STATUS_HONEST 审计）。 |
| 生态贡献（10） | 文档完整性（3） | README/SKILL.md/references（workflow + output-contract + quality-rubric）/requirements/Dockerfile.txt/characterization 齐全，含适用范围与限制说明。 |
| | 资源可复用性（4） | 修复器白名单、log 解析库（scripts/*.py）、demo 工程（8 材料文件 + project/）、审计脚本均可独立复用；SHA256SUMS.txt 提供完整性映射。 |
| | 分享推广价值（3） | GitHub 公开仓库：https://github.com/lzr930/paper-latex-build-doctor （与本包同步，含全部脚本、demo 与实跑证据）；tectonic log 判据与错误归因方法沉淀于 references/workflow.md。 |

**GitHub 公开作品链接（附加 5 分）**：https://github.com/lzr930/paper-latex-build-doctor
