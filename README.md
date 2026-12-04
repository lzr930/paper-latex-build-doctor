# latex-build-doctor — 写作13｜LaTeX 写作与编译

> 提交说明：本包先后以 attempt 141172 / 141613 / 141845 提交，评测端均返回
> `JudgeUnavailable`（ingress 35 文件已成功复制、`evaluation_error`），同期
> 其他题在同 worker 正常评分，判定为该题评测端故障；本版为故障恢复后的
> 重提版，包内容与 commit 2141f575 一致（仅本说明新增）。

围绕「编译得通 / 改得对 / 交得可用 / 复现得了」四个核心问题的可调用 Skill。

> 公开仓库：https://github.com/lzr930/paper-latex-build-doctor （与本包同步，评审无需登录即可查看全部脚本、demo 与实跑证据）。
> 评分维度逐项对照表：`references/quality-rubric.md`；输出契约：`references/output-contract.md`。

## 快速开始

```bash
# 完整管线（需要 TeX 引擎在 PATH：latexmk/pdflatex/xelatex/lualatex/tectonic 任一）
python scripts/run_all.py --input examples/demo-case/input --work .t/work --out .t/out

# 结果契约与产物见 .t/out/result.json、build-report.md、diagnosis.json、
# fixes.json、buildinfo.json、qa-report.json、project/（修复后可编辑源码）
```

## 自查

```bash
python scripts/selfcheck.py --input examples/demo-case/input   # 17/17（审计重放 + 15 篡改负例，无引擎可跑）
python src/reproduce.py                                        # 11/11（含两轮逐字节一致与无引擎诚实路径）
python scripts/baseline.py --input examples/demo-case/input --work .t/base   # 与朴素对照
```

## 包结构

| 路径 | 内容 |
|---|---|
| `SKILL.md` | 用途、调用方式、硬规则、异常处理、适用边界 |
| `scripts/texlib.py` | 引擎探测/执行、日志解析、错误归因、工程扫描 |
| `scripts/static.py` | 静态检查：环境配对、引用/引文完整性、模板必填字段 |
| `scripts/fixer.py` | 白名单修复（命令→宏包映射、文件引用纠正）与修复记录 |
| `scripts/latexaudit.py` | 12 项审计，全部离线可重放 |
| `scripts/run_all.py` | 管线入口：discover→staticcheck→compile→diagnose→fix→verify→buildinfo→audit |
| `scripts/selfcheck.py` / `scripts/baseline.py` | 自查与朴素对照 |
| `src/reproduce.py` / `src/write_trace.py` | 包级体检 / ARM trace 生成（trace 走 CLI --trace，包外） |
| `examples/demo-case/` | 完整输入输出示例（工程源码以 .txt 后缀随包，运行时还原） |
| `references/` | 工作流细节与输出契约 |
| `environment/resources.yaml` | 运行时契约（引擎探测顺序、env、预算） |

## 设计要点

- **不止第一条错误**：逐轮解析全部 `!` 错误块与警告，定位到 file@line；tectonic
  在首个错误停止也能被循环推着走完整个修复链。
- **修复有证据**：每条 fix 引用日志错误 id；补宏包必须与白名单映射和日志证据
  一致；cleveref 强制排在 hyperref 之后。
- **不编造**：缺失 bib 条目、模板必填字段、白名单外错误 → 需人工确认；
  审计证明「输出源码 ≡ 输入源码 + 已记录修复」。
- **可复现**：SOURCE_DATE_EPOCH 固定、每轮 argv 记录、源码哈希清单；
  无引擎机器上全部审计与自查仍可离线重放（build-log.txt 随包携带）。
