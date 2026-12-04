# 编译与修复报告

- case: demo-latex-compact-2026
- engine: tectonic (tectonic 0.15.0Tectonic 0.15.0)
- runs: 4 | compiled_ok: True

## 工程结构

- main: `main.tex` | class: article | sources: main.tex, refs.bib

## 编译轮次

- run 1: exit 1, errors 1 (fixed: fix_cleveref_01)
- run 2: exit 1, errors 1 (fixed: fix_amssymb_01)
- run 3: exit 1, errors 1 (fixed: fix_booktabs_01)
- run 4: exit 0, errors 0

## 错误定位与根因

- [error] `main.tex@18` (undefined_command) — Undefined control sequence.
- [error] `main.tex@26` (undefined_command) — Undefined control sequence.
- [error] `main.tex@38` (undefined_command) — Undefined control sequence.
- [issue] `main.tex@31` (missing_bib_entry) — cites `missing2020` which has no .bib entry (needs the author, not a fix)
- [issue] `main.tex@?` (template_field_missing) — template requires \keywords but it is absent from every source; needs the author's real content

## 修复记录（每条带日志证据）

- add_package `main.tex@4`: <eof> → \usepackage{cleveref} % [build-doctor] added: package missin（证据 err_r1_01）
- add_package `main.tex@5`: <eof> → \usepackage{amssymb} % [build-doctor] added: package missing（证据 err_r2_02）
- add_package `main.tex@6`: <eof> → \usepackage{booktabs} % [build-doctor] added: package missin（证据 err_r3_03）

## 需人工确认（不编造）

- [missing_bib_entry] final compile still reports citation `missing2020` undefined; the author must supply the real entry/label, none is invented（main.tex@34-34）
- [template_field] template requires \keywords but it is absent from every source; needs the author's real content（main.tex@?）

## 可重复构建

```
SOURCE_DATE_EPOCH=946684800
tectonic --keep-logs --keep-intermediates main.tex
tectonic --keep-logs --keep-intermediates main.tex
tectonic --keep-logs --keep-intermediates main.tex
tectonic --keep-logs --keep-intermediates main.tex
```

## 审计

- 12 checks, 0 error, 0 warning
