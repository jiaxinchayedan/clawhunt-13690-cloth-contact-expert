#!/usr/bin/env python3
"""合成 6 组布料工况，写出 02-inputs/cloth_cases.csv 与 03-reference/src/cloth-cases.js。

用法（命令不依赖当前目录；下面按 task/ 目录下的写法，仓库根目录下给路径加 task/ 前缀）：
    python tools/make_cloth_cases.py
        写出 CSV，再从 CSV 读回写出 JS（两份都写到默认位置）。
    python tools/make_cloth_cases.py --from-csv 02-inputs/cloth_cases.csv --js 03-reference/src/cloth-cases.js
        只从已有 CSV 写出 JS（CSV 路径依次按当前目录、task/、仓库根目录解析）。
    python tools/make_cloth_cases.py --csv A.csv --js B.js
        两份都写到指定位置（先写 CSV，再由 CSV 写 JS）。

数据来源：6 组工况全部由本脚本合成，没有实测数据。取值范围：
    nx, ny        11–19（奇数，保证有唯一的中心质点）
    rest_len      0.03–0.05 m
    stiffness     32000–48000 N/m
    ball_radius   0–0.20 m
    tear_strain   0.12–0.32
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

TASK = Path(__file__).resolve().parent.parent
CSV_DEFAULT = TASK / "02-inputs" / "cloth_cases.csv"
JS_DEFAULT = TASK / "03-reference" / "src" / "cloth-cases.js"

COLUMNS = ["case_id", "nx", "ny", "rest_len", "stiffness", "ball_radius", "tear_strain"]

# case_id, nx, ny, rest_len(m), stiffness(N/m), ball_radius(m), tear_strain
CASES = [
    ("C1", 15, 15, "0.04", "32000", "0.18", "0.30"),  # 默认：中等网格、默认球半径
    ("C2", 19, 19, "0.03", "40000", "0.18", "0.28"),  # 密网格
    ("C3", 11, 11, "0.05", "48000", "0.15", "0.32"),  # 粗网格、较小球
    ("C4", 15, 15, "0.04", "32000", "0.20", "0.30"),  # 最大球半径
    ("C5", 15, 15, "0.04", "32000", "0.10", "0.12"),  # 较小球、低阈值：会撕裂
    ("C6", 13, 13, "0.04", "40000", "0.00", "0.30"),  # 球半径为零：退化为纯悬垂
]

INT_RE = re.compile(r"-?\d+")


def csv_text() -> str:
    lines = [",".join(COLUMNS)]
    for row in CASES:
        lines.append(",".join(str(v) for v in row))
    return "\n".join(lines) + "\n"


def read_csv(text: str) -> list[list]:
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if lines[0].split(",") != COLUMNS:
        raise SystemExit("CSV 表头与约定不符：" + lines[0])
    rows = []
    for ln in lines[1:]:
        cells = ln.split(",")
        if len(cells) != len(COLUMNS):
            raise SystemExit("CSV 列数不符：" + ln)
        row = [cells[0]]
        for cell in cells[1:]:
            row.append(int(cell) if INT_RE.fullmatch(cell) else float(cell))
        rows.append(row)
    return rows


def js_literal(value) -> str:
    if isinstance(value, str):
        return "'" + value + "'"
    if isinstance(value, int):
        return str(value)
    return repr(float(value))


def js_text(rows: list[list]) -> str:
    out = [
        "/* 由 tools/make_cloth_cases.py 从 02-inputs/cloth_cases.csv 写出，请勿手改。 */",
        "(function (root) {",
        "  'use strict';",
        "  var CLOTH = root.CLOTH = root.CLOTH || {};",
        "  CLOTH.CASES = {",
        "    source: '02-inputs/cloth_cases.csv',",
        "    columns: [" + ", ".join("'" + c + "'" for c in COLUMNS) + "],",
        "    rows: [",
    ]
    for row in rows:
        out.append("      [" + ", ".join(js_literal(v) for v in row) + "],")
    out += [
        "    ]",
        "  };",
        "})(window);",
        "",
    ]
    return "\n".join(out)


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description="合成布料工况表并写出 CSV 与 JS")
    ap.add_argument("--csv", type=Path, default=None, help="CSV 输出位置")
    ap.add_argument("--js", type=Path, default=JS_DEFAULT, help="JS 输出位置")
    ap.add_argument("--from-csv", type=Path, default=None, help="只从这份 CSV 写出 JS")
    args = ap.parse_args(argv)

    if args.from_csv is not None:
        src = args.from_csv
        for cand in (src, TASK / src, TASK.parent / src):
            if cand.exists():
                src = cand  # 依次按当前目录、task/、仓库根目录解析，命令不依赖当前目录
                break
        rows = read_csv(src.read_text(encoding="utf-8"))
    else:
        csv_path = args.csv if args.csv is not None else CSV_DEFAULT
        text = csv_text()
        write(csv_path, text)
        rows = read_csv(text)

    write(args.js, js_text(rows))

    cols = list(zip(*rows))
    print("wrote %d cases" % len(rows))
    for name, col in zip(COLUMNS[1:], cols[1:]):
        print("  %-12s %s .. %s" % (name, min(col), max(col)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
