---
name: latex-build-doctor
description: |
  把带编译错误的 LaTeX 工程编译通过并交付可编辑源码：错误逐条定位到文件与
  行号（不止第一条），修复必须有编译日志证据且限于白名单操作（补宏包、
  纠正工程内文件引用），缺失的 bib 条目与模板必填项只标注不编造，记录引擎
  版本、每轮命令、轮次与源码哈希使他人可重复构建。
---

# LaTeX 写作与编译（latex-build-doctor）

## 用途

围绕「LaTeX 写作与编译」的四个核心问题交付可核验的结果：

| 考察点 | 本 Skill 的做法 |
|---|---|
| 编译得通 | 引擎按 latexmk→pdflatex→xelatex→lualatex→tectonic 顺序探测；循环编译→定位→白名单修复→重跑，至收敛或轮次预算（6 轮） |
| 改得对 | 每条修复必须引用日志中的错误 id；补宏包只允许来自白名单映射（\toprule→booktabs、\cref→cleveref 等），且包名与日志证据一致；cleveref 强制排在 hyperref 之后 |
| 交得可用 | 交付 output/project/ 下可继续编辑的 .tex/.bib 源码（不是只有 PDF）；未解决项（缺 bib 条目、模板必填字段）显式标注需人工确认 |
| 复现得了 | buildinfo.json 记录引擎+版本、每轮完整 argv、轮次、SOURCE_DATE_EPOCH、全部源码 SHA256；按报告命令可逐字节重放 |

## 调用方式

```bash
python scripts/run_all.py --input <input-dir> --work <work-dir> --out <output-dir> \
    [--built-at 2026-01-01T00:00:00Z] [--no-engine]
```

输入目录（`/input`）应包含：

| 文件 | 必需 | 说明 |
|---|---|---|
| `case.json` | 是 | 案例元数据：`case_id`、`output_contract`、`constraints` |
| `task.md` | 否 | 任务说明（受众、格式要求） |
| `template*.md/.txt` | 可选 | 模板要求（含「必填 \keywords」等行即解析为必填字段） |
| `*.tex *.bib *.cls *.sty` | 是 | LaTeX 工程源码；随包白名单要求以 `.tex.txt`/`.bib.txt` 形式提交，运行时自动还原真名 |

输出目录（`/app/output`）：

| 文件 | 内容 |
|---|---|
| `project/` | 修复后的可编辑源码（编译中间产物与 PDF 留在 work 目录作为运行时产物） |
| `build-report.md` | 编译与修复报告：结构、逐轮结果、错误定位、修复记录、确认项、复现命令 |
| `diagnosis.json` | 错误/警告清单：id、类别、file@line、日志证据行号区间 |
| `fixes.json` | 修复记录（before/after/证据）+ 需人工确认清单 |
| `buildinfo.json` | 可重复构建清单（引擎、argv、轮次、epoch、源码哈希） |
| `qa-report.json` | 审计逐项结果与动作日志 |
| `result.json` | 结果契约：`case_id` + output_contract 全部字段 + status/uncertainty/changes |
| `SHA256SUMS` | 全部产物的哈希（随包以 .txt 后缀提交） |

`result.json` 的 `status`：`success`（最终轮编译通过且审计 0 error）/ `partial`（未收敛或无引擎，缺口如实说明）。

## 硬规则（审计兜底，12 项）

1. **ERROR_LOCALIZED / EVIDENCE_IN_LOG**：每条错误定位到 file@line（外部依赖类须在消息中点名缺失物），消息与上下文在 build-log.txt 的记录区间内可重放。
2. **FIX_EVIDENCED / FIX_SAFE**：修复引用真实错误 id；before/after 在输入与输出源码的记录行号上双向重放；包名必须与白名单映射和日志证据一致。
3. **NO_FABRICATED_CONTENT**：输出源码 ≡ 输入源码 + 已记录修复的逐行重放；未记录的一行改动都算失败。
4. **UNRESOLVED_EXPLICIT / CONVERGED**：最终轮仍存在的未定义引用/引文与白名单外的错误全部列入需人工确认；编译失败却什么都不标注 = 不诚实。
5. **BUILD_REPRODUCIBLE**：引擎、版本、每轮 argv、轮次、epoch、源码哈希齐备。

## 自查方法

```bash
python scripts/selfcheck.py --input examples/demo-case/input   # 17/17：审计重放 + 15 个篡改负例（无引擎可跑）
python src/reproduce.py                                        # 11/11：预算/语法/两轮一致/示例一致/自查/基线/无引擎路径
python scripts/baseline.py --input examples/demo-case/input --work .t/base   # 与"停在第一条错误"对照
```

无 TeX 引擎时 reproduce 的确定性/示例两行标记 SKIP，其余照常离线验证。

## 最小示例

`examples/demo-case/` 是一组完整输入输出：输入 5 个文件（main.tex.txt 带
三处宏包缺失、一个缺失 bib 条目的引用、一个模板必填字段；template-notes.md），
输出 9 个文件。示意（非正式案例结果）：4 轮编译，3 个错误全部定位
（\cref→cleveref、\mathbb→amssymb、\toprule→booktabs），3 个修复全有日志
证据，`missing2020` 引用与 `\keywords` 标注为需人工确认；审计 12 项 0 error。

## 异常处理

| 情况 | 行为 |
|---|---|
| 机器无 TeX 引擎 | 状态 partial；静态诊断照常产出，缺口写明"compile 未执行"；不伪造编译结果 |
| 未定义引用/引文持续到最终轮 | 不再重跑（rerun 无法解决），列入需人工确认交作者补条目 |
| 日志错误超出白名单修复集 | deferred 记录 + 需人工确认，不猜测改法 |
| 轮次预算用尽（6 轮） | 以最终轮为准报告 compiled_ok 与未决项 |
| 编译超时（150 s/轮） | 记录 timeout，按失败轮处理 |
| 修复后文件与日志不一致 | FIX_EVIDENCED 审计失败 → status=partial |

## 适用边界

- 输入为 UTF-8 文本工程（.tex/.bib/.cls/.sty）；图像等二进制资源按原样复制但不诊断。
- 修复只覆盖宏包缺失类与工程内文件名引用错误；公式含义、措辞、内容性修改不属于本 Skill。
- 中文注释/中文正文工程可用（XeLaTeX/LuaLaTeX 路径），但字体缺失问题只定位不代装字体。

## 审计项 → 交付质量对照

12 项审计不仅做守门，也直接对应交付质量的五个关注面（完整对照表见
`references/quality-rubric.md`）：

| 交付关注面 | 兜底审计项 |
|-|-|
| 编译得通 | CONVERGED / LOG_PRESENT |
| 改得对 | ERROR_LOCALIZED / EVIDENCE_IN_LOG / FIX_EVIDENCED / FIX_SAFE |
| 交得可用 | TEMPLATE_FIELDS / SOURCES_EDITABLE / UNRESOLVED_EXPLICIT |
| 没有编造 | NO_FABRICATED_CONTENT / STATUS_HONEST |
| 复现得了 | BUILD_REPRODUCIBLE |

使用者可以按这五行快速判断一次运行是否可信：任何一行对应的审计项失败，
result.json 的 status 都不会是 success。
