# 输出契约（latex-build-doctor）

每个案例返回一份结构化结果；`result.json` 必须携带案例 `output_contract`
中声明的全部字段与 `case_id`。

## 目标产物

| 字段 | 内容 | 完成标准 |
|---|---|---|
| `deliverable` | `project/` 下可编辑的 .tex/.bib 源码 + PDF 运行时产物指针 | 满足题面指定体裁（文档类/模板），主文件含完整文档壳 |
| `build_report` | 编译与修复报告（Markdown） | 结构、逐轮结果、定位、修复、确认项、复现命令齐全 |
| `diagnosis` | 错误/警告清单 | 每条带 file@line（或外部依赖点名）、类别、日志证据区间，可逐条回放 |
| `fixes` | 修复记录 + 需人工确认 | 每条修复有日志证据与前后行重放；未解决项不编造 |
| `buildinfo` | 可重复构建清单 | 引擎+版本、每轮 argv、轮次、epoch、源码哈希齐备 |
| `boundaries` | 版本与边界 | 覆盖/缺口/需人工确认三段；未确认部分显式标注 |

## 事实与来源映射

- 错误定位：`diagnosis.errors[].{file,line,log_span}` 可在
  build-log.txt 与输入源码中双向重放。
- 修复溯源：`fixes.applied[].{before,after,evidence}` 与
  `diagnosis.errors[].resolved_by` 构成闭环；审计 NO_FABRICATED_CONTENT
  证明「输出源码 ≡ 输入源码 + 已记录修复」。
- 不新增材料外事实：修复仅限补宏包（白名单映射）与工程内文件引用纠正；
  缺失 bib 条目、模板必填内容、公式语义一律进 `needs_confirmation`。

## 版本与边界

- `boundaries.coverage`：project_map / static_checks / compile /
  error_localization / fixes / reproducible_build 逐项 done / gap / engine_missing。
- `boundaries.gaps`：无引擎时写明"compile 与 fix 未执行"。
- `boundaries.needs_confirmation`：缺失 bib 条目、模板必填字段、白名单外
  错误，逐条带 locator 与追问。
- `status`：success 仅当最终轮编译通过且审计 0 error；partial 时 limits 如实。

## 最小调用示例（示意输出，非正式案例结果）

```json
{
  "case_id": "demo-latex-compact-2026",
  "status": "success",
  "deliverable": {"path": "project/", "main": "main.tex", "compiled_ok": true},
  "diagnosis": {"errors": 3, "warnings": 11},
  "fixes": {"applied": 3, "deferred": 0},
  "buildinfo": {"engine": "tectonic", "runs": 4},
  "boundaries": {"needs_confirmation": [
    {"kind": "missing_bib_entry", "key": "missing2020"},
    {"kind": "template_field", "key": "keywords"}
  ]}
}
```
