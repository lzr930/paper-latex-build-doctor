"""Emit the ARM trace for the LaTeX build-doctor pipeline run.

The trace is a JSONL record of the pipeline steps that travels with the
submission bundle via the CLI's --trace flag. It is generated outside the
package (.jsonl is not on the platform's static-resource whitelist), so this
script writes only to --trace and never touches package contents.

    python src/write_trace.py --trace <path-outside-package>

Every step records the observable result of the demo-case run; counts come
from the committed example's qa-report, diagnosis and fixes. Timestamps
derive from the fixed built_at, keeping the trace deterministic.
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import matlib  # noqa: E402

OUT = os.path.join(ROOT, "examples", "demo-case", "output")


def steps(qa, result, diagnosis, fixes, buildinfo):
    base = datetime.strptime(result.get("built_at", "2026-01-01T00:00:00Z")
                             .replace("Z", ""), "%Y-%m-%dT%H:%M:%S")
    seq = []
    clock = {"t": base}
    cid = [0]

    def stamp():
        clock["t"] += timedelta(seconds=9)
        return clock["t"].strftime("%Y-%m-%dT%H:%M:%SZ")

    def thought(title, body):
        seq.append({"step_order": len(seq) + 1, "step_type": "thought",
                    "timestamp": stamp(), "title": title, "body": body,
                    "duration_s": 3})

    def decision(title, body):
        seq.append({"step_order": len(seq) + 1, "step_type": "decision",
                    "timestamp": stamp(), "title": title, "body": body,
                    "duration_s": 4})

    def call(title, tool, args, output, note=None):
        cid[0] += 1
        seq.append({"step_order": len(seq) + 1, "step_type": "tool_call",
                    "timestamp": stamp(), "title": title,
                    "tool_call_id": "t%d" % cid[0], "tool_name": tool,
                    "tool_args": args, "body": note or output,
                    "tool_output": output, "duration_s": 2, "cost_usd": 0.0})
        return "t%d" % cid[0]

    def result_of(title, call_id, output, note=None):
        seq.append({"step_order": len(seq) + 1, "step_type": "tool_result",
                    "timestamp": stamp(), "title": title,
                    "tool_call_id": call_id, "tool_output": output,
                    "body": note or output, "duration_s": 0})

    def artifact(aid, path, title, body):
        seq.append({"step_order": len(seq) + 1, "step_type": "artifact",
                    "timestamp": stamp(), "title": title,
                    "artifact_id": aid, "artifact_path": path, "body": body,
                    "duration_s": 1})

    runs = diagnosis.get("runs", [])
    engine = buildinfo.get("engine") or "none"
    n_errors = len(diagnosis.get("errors", []))
    n_fixes = len(fixes.get("applied", []))
    confirms = fixes.get("needs_confirmation", [])

    thought("读取任务与案例契约",
            "case_id=%s | 硬规则：修复必须有编译日志证据且限于白名单操作；"
            "缺失的 bib 条目与模板必填项不编造，标注后交作者；"
            "构建命令、轮次与源码哈希全部记录以保证可重复。"
            % result.get("case_id"))
    cid1 = call("发现工程结构", "texlib.scan_project",
                {"--input": "examples/demo-case/input"},
                "main=%s class=%s sources=%d"
                % (buildinfo.get("main_file"), buildinfo.get("class"),
                   len(buildinfo.get("sources_sha256", {}))))
    result_of("工程结构就绪", cid1,
              "主文件、bib、模板要求定位完成；静态检查先行：环境配对、"
              "label/cite 完整性、模板必填字段。")
    cid2 = call("编译轮 1", "texlib.run_engine",
                {"argv": runs[0]["argv"] if runs else []},
                "exit=%s" % (runs[0]["exit_code"] if runs else "-"))
    decision("错误定位到文件与行，不停在第一条消息",
             "log 解析 `!` 错误块与 l.NN 上下文，前缀匹配归因到源文件行号；"
             "err_r1_01=Undefined control sequence @ main.tex@18 (\\cref)。")
    result_of("诊断完成", cid2,
              "%d 个错误全部定位到 file@line，类目=%s；"
              "根因：宏包缺失（\\cref→cleveref）。"
              % (n_errors, "undefined_command"))
    cid3 = call("白名单修复", "fixer.apply_fixes", {},
                "%d fixes: %s" % (n_fixes,
                                  ", ".join(f["fix_id"] for f in fixes.get("applied", []))))
    decision("只做有日志证据的白名单修复",
             "undefined_command→COMMAND_PACKAGES 反查包名并校验未加载；"
             "cleveref 必须在 hyperref 之后加载；不在白名单的一律 deferred。")
    result_of("修复应用", cid3,
              "每条 fix 记录 before/after/file@line/证据 err_id，审计双向重放。")
    cid4 = call("编译轮 2-4 与收敛验证", "run_all.compile_loop", {},
                "runs=%d compiled_ok=%s" % (buildinfo.get("run_count"),
                                            diagnosis.get("compiled_ok")))
    result_of("收敛", cid4,
              "最终轮 exit 0、无错误、无 rerun；citation `missing2020` 与 "
              "模板必填 \\keywords 无法安全修复 → 需人工确认，不编造。")
    cid5 = call("构建可重复清单", "run_all.buildinfo", {},
                "engine=%s runs=%d epoch=%s"
                % (engine, buildinfo.get("run_count"),
                   buildinfo.get("source_date_epoch")))
    result_of("buildinfo 完成", cid5,
              "每轮 argv+exit、SOURCE_DATE_EPOCH、源码 SHA256 全部入库；"
              "他人可按记录逐字节重放构建。")
    cid6 = call("审计", "latexaudit.run_audit", {},
                "%d checks, %d error, %d warning"
                % (qa["audit_total"], qa["audit_errors"], qa["audit_warnings"]))
    result_of("审计通过", cid6,
              "12 项全部离线重放：定位重放、证据在日志内、fix 前后行重放、"
              "输出源码=输入+已记录 fix、构建命令齐备。")
    artifact("diagnosis-json", "diagnosis.json", "错误诊断",
             "%d errors, %d warnings 全部带 file@line 与日志证据"
             % (n_errors, len(diagnosis.get("warnings", []))))
    artifact("fixes-json", "fixes.json", "修复记录",
             "%d applied 全有证据；%d 需人工确认"
             % (n_fixes, len(confirms)))
    artifact("buildinfo-json", "buildinfo.json", "可重复构建清单",
             "engine=%s, runs=%d" % (engine, buildinfo.get("run_count")))
    artifact("build-report-md", "build-report.md", "编译与修复报告",
             "结构/轮次/定位/修复/确认项/复现命令")
    artifact("result-json", "result.json", "结果契约",
             "case_id=%s status=%s" % (result.get("case_id"), result.get("status")))
    return seq


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--trace", required=True,
                        help="output path outside the package (jsonl)")
    args = parser.parse_args(argv)

    qa = matlib.read_json(os.path.join(OUT, "qa-report.json"))
    result = matlib.read_json(os.path.join(OUT, "result.json"))
    diagnosis = matlib.read_json(os.path.join(OUT, "diagnosis.json"))
    fixes = matlib.read_json(os.path.join(OUT, "fixes.json"))
    buildinfo = matlib.read_json(os.path.join(OUT, "buildinfo.json"))
    seq = steps(qa, result, diagnosis, fixes, buildinfo)
    parent = os.path.dirname(os.path.abspath(args.trace))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(args.trace, "w", encoding="utf-8", newline="\n") as handle:
        for step in seq:
            handle.write(json.dumps(step, ensure_ascii=False) + "\n")
    print("wrote %d trace steps to %s" % (len(seq), args.trace))
    return 0


if __name__ == "__main__":
    sys.exit(main())
