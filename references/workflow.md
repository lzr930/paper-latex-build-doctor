# 工作流（latex-build-doctor）

## 阶段一：发现与静态检查（无引擎也能做）

1. `discover`：扫描输入目录，case.json/task.md/template-notes 定位；工程源码
   以运行时真名还原（`.tex.txt → .tex`）复制到 work 根目录，保持相对路径结构。
2. `texlib.scan_project`：主文件 = 含 `\documentclass` 的 .tex；收集
   `\input/\include` 子文件、`\bibliography/\addbibresource` 的 .bib、类与样式文件。
3. `static.run_static_checks`（全部带 file@line 定位）：
   - 环境配对：注释感知的 `\begin/\end` 栈匹配，乱序关闭与未闭合都报告；
   - 引用完整性：`\ref/\eqref/\cref/...` 目标必须有 `\label`；`\cite` 键必须在 .bib 中；
   - 模板必填：template-notes 中「必填 \xxx」行解析为必填字段清单；
   - 文档壳：主文件须有 `\begin{document}/\end{document}`。

## 阶段二：编译循环（engine → log → diagnosis → fix → rerun）

1. 引擎探测顺序 latexmk → pdflatex → xelatex → lualatex → tectonic；无引擎 →
   状态 partial（诚实缺口），静态结果照常输出。
2. 每轮 `texlib.run_engine`：`SOURCE_DATE_EPOCH=946684800`、捕获 .log 或
   stdout/stderr、记录完整 argv 与退出码。轮次预算 6，单轮超时 150 s。
3. `texlib.parse_log`：解析 `!` 错误块（`l.NN` 行号 + 上下文快照）、
   undefined reference/citation 警告、Overfull box、rerun 警告。错误归因：
   先按上下文快照在源码中做精确/前缀匹配；missing file 类从消息中点名。
   `dedupe_cascade`：每轮首个错误标记 primary，后续视为可能的级联。
4. `fixer.plan_fixes`：只对 primary 且命中白名单的错误出修复方案：
   - `File 'x.sty' not found` → 直接补 \usepackage{x}（名字来自日志）；
   - `Undefined control sequence` → 取上下文**最后一个**控制序列，
     经 COMMAND_PACKAGES 反查包名并确认未加载；cleveref 强制插到 hyperref 之后；
   - 缺失文件且工程内有唯一近名文件 → 改正引用（rename_file）；
   - 其余（缺 bib 条目、未知命令、模板字段）→ deferred，不猜。
5. `fixer.apply_fixes`：只改 work 副本；每条记录 fix_id/kind/file@line/
   before/after/reason/evidence(err ids)。错误条目写回 resolved_by。
6. 收敛判据：exit 0 + 无解析错误 + 无"Label(s) may have changed"型 rerun
   警告。**持续存在的未定义引用不算 rerun 问题**（重跑无济于事），循环终止，
   交 needs_confirmation。plain 引擎路径下若引文未解析且未跑过 bibtex → 插入
   bibtex 轮（记录 argv）。

## 阶段三：产物与审计（全部离线可重放）

1. output/project/ 只保留源码（.aux/.log/.bbl/.pdf/.xdv 等留在 work 作运行时产物）。
2. build-log.txt：逐轮 header（argv+exit）+ 原始日志拼接，区间记录在
   diagnosis.entries.log_span —— 审计据此在无引擎机器上重放证据。
3. buildinfo.json：engine+version、逐轮 argv/exit、轮次、epoch、源码 SHA256、
   PDF 名与哈希（运行时）。
4. `latexaudit.run_audit`（12 项）逐条核验：定位重放、证据在日志、修复前后行
   双侧重放、包名与白名单映射一致、未解决项显式、输出源码 ≡ 输入+已记录修复、
   模板字段、状态诚实。任何 error → status=partial。
5. result.json：case_id + output_contract 全部字段；boundaries/uncertainty
   携带全部需人工确认项与缺口。

## 失败路径

- 无引擎：status=partial，gaps 写明；静态诊断与工程结构照常交付。
- 编译失败且白名单无解：deferred + needs_confirmation，CONVERGED 审计要求
  "失败必须被标注"，否则判不诚实。
- 轮次预算用尽：以最终轮为准；未决项如实列出。
