#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""04-rubric/check.py — 13690「布料落向球体的接触与悬垂」自动判定。

用法（不依赖当前目录，两种写法结果相同）：
    在 task/ 目录下：python 04-rubric/check.py [--root TASK_DIR] [--shots DIR] [--json FILE] [--siblings DIR]
    在仓库根目录下：python task/04-rubric/check.py [--root TASK_DIR] [--shots DIR] [--json FILE] [--siblings DIR]

每条断言输出一行：编号、PASS / FAIL / SKIP、实测值。全部通过时退出码 0；任一 FAIL 时退出码 1；
缺依赖或页面打不开时打印 SKIP 并以退出码 2 结束，不会当成通过。

读数不取页面自报的值：check.py 自带一份独立的质点—弹簧求解器（Python 实现，与页面的 JS 求解器
算法一致但互不调用），从 02-inputs/cloth_cases.csv 重算六组工况与各滑块状态，再与页面读数比对。
像素统计只用标准库解 PNG，不引入 numpy 或 Pillow。
"""
from __future__ import annotations

import argparse
import functools
import hashlib
import http.server
import json
import math
import re
import struct
import subprocess
import sys
import tempfile
import threading
import zlib
from pathlib import Path

# 中文 Windows 上输出接管道或重定向时，控制台编码（GBK）编不了的字符不能让它崩：
# 编不了的字符按 \uXXXX 写出；输出里的符号一律用 ASCII，不用「−」（U+2212）这类。
for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(errors="backslashreplace")
    except (AttributeError, ValueError):
        pass
try:
    sys.stdout.reconfigure(newline="\n")  # 判定输出统一用 LF
except (AttributeError, ValueError):
    pass

# ---------------------------------------------------------------- 合同常量

G = 9.81
DT = 1.0 / 600.0
HDT = 0.5 * DT
DROP = 0.2
SHEAR = 0.5
DRAG = 20.0
MU = 0.6
CONTACT_TOL = 1e-6
Y_OUT = -1.6
REST_SPEED = 2e-3
REST_STEPS = 90
TEAR_LIMIT = 12
MAX_STEPS = 6000
SQRT2 = math.sqrt(2.0)

CAM_POS = (0.85, 1.36, 2.10)
CAM_TGT = (0.0, 0.06, 0.0)
HALF_H = 0.50
HALF_W = 0.56
DIM_OFFSET = 24      # 垂度尺寸线画在两个被测点投影右侧的像素数（cloth.js 的 CLOTH.DIM.offset）
DIM_TOL = 1e-4       # 「高度取最低」的容差：与最低高度相差不超过 0.1 mm 的都算最低（cloth.js 的 CLOTH.DIM.tol）
REST_TIMEOUT = 90000  # 等待页面进入静止的毫秒数

VIEWPORTS = [(1366, 768), (1440, 900)]

EXPECTED_FILES = [
    "01-brief/需求原文.md",
    "02-inputs/cloth_cases.csv",
    "02-inputs/参考图-版面.svg",
    "03-reference/index.html",
    "03-reference/src/cloth-cases.js",
    "03-reference/src/cloth.js",
    "03-reference/src/contact.js",
    "03-reference/src/readouts.js",
    "03-reference/assets/style.css",
    "03-reference/README.md",
    "04-rubric/rubric.md",
    "04-rubric/check.py",
    "05-licenses/来源与授权.md",
    "tools/make_cloth_cases.py",
]
CSV_COLUMNS = ["case_id", "nx", "ny", "rest_len", "stiffness", "ball_radius", "tear_strain"]
SKIP_DIRS = {".git", "__pycache__", ".vscode", ".idea", "node_modules", ".pytest_cache"}
TEXT_SUFFIXES = {".md", ".py", ".js", ".css", ".html", ".csv", ".svg", ".json", ".txt", ""}

REGISTRY = [
    ("S1.a", "S1", "四部分目录与逐字文件清单"),
    ("S1.b", "S1", "R1–R8 与 rubric 双向覆盖"),
    ("S1.c", "S1", "rubric 三组条数与断言编号"),
    ("S1.d", "S1", "仓库卫生"),
    ("S2.a", "S2", "零构建零外链"),
    ("S2.b", "S2", "cloth-cases.js 由脚本从 CSV 写出"),
    ("S2.c", "S2", "file:// 打开无 error、无对外请求"),
    ("S2.d", "S2", "本地服务打开无 error、无对外请求"),
    ("S4.a", "S4", "来源与授权登记齐全"),
    ("S4.b", "S4", "授权口径"),
    ("S5.a", "S5", "场景句与页面标题"),
    ("S5.b", "S5", "与本批其余各单输入数据不重复"),
    ("V1.a", "V1", "画布与读数区上下排布且不相交"),
    ("V1.b", "V1", "无横向滚动条"),
    ("V1.c", "V1", "工况表同屏可见"),
    ("V2.a", "V2", "文字框离视口四边 ≥ 14px"),
    ("V2.b", "V2", "文字重叠 ≤ 32%"),
    ("V2.c", "V2", "页面截图亮度标准差 ≥ 4.5"),
    ("V2.d", "V2", "画布上有布面与球体像素"),
    ("V2.e", "V2", "接触处有阴影"),
    ("V2.f", "V2", "蓝紫像素占比 < 12%"),
    ("V2.g", "V2", "颜色来自 CSS 变量或为低饱和中性色"),
    ("V2.h", "V2", "文字对比度"),
    ("V2.i", "V2", "垂度尺寸线对齐与引线"),
    ("V3.a", "V3", "字号、字重、行高等于版式规范"),
    ("V3.b", "V3", "线宽、间距、圆角、强调色等于版式规范"),
    ("V3.c", "V3", "渲染字高 ≥ 规范的 0.98 倍"),
    ("V3.d", "V3", "无 linear 过渡或动画，时长 120–280ms"),
    ("F1.a", "F1", "球半径滑块改动后重算重画"),
    ("F1.b", "F1", "刚度滑块改动后重算重画"),
    ("F2.a", "F2", "暂停冻结推进与画面"),
    ("F2.b", "F2", "重置回到初始并回到同一静止状态"),
    ("F2.c", "F2", "取数接口与 DOM 读数一致"),
    ("F3.a", "F3", "工况表派生字段等于独立重算"),
    ("F3.b", "F3", "工况表按最大应变降序"),
    ("F3.c", "F3", "撕裂标记与阈值一致"),
    ("F4.a", "F4", "默认工况不撕裂"),
    ("F4.b", "F4", "刚度下限：最大应变 > 阈值"),
    ("F4.c", "F4", "刚度下限：弹簧断开且读数标撕裂"),
    ("F4.d", "F4", "刚度下限：网格出现缺口"),
    ("F5.a", "F5", "球半径为 0：接触 0 且无穿透"),
    ("F5.b", "F5", "球半径为 0：夹具夹持的纯悬垂"),
    ("F5.c", "F5", "切档与返回默认工况后读数不变"),
    ("Q1.a", "Q1", "下落用时与 √(2h/g) 相差 < 2%"),
    ("Q1.b", "Q1", "下落用时与独立重算一致"),
    ("Q2.a", "Q2", "静止后无穿透"),
    ("Q3.a", "Q3", "接触质点数读数等于约束生效的质点数"),
]
AIDS = [a for a, _, _ in REGISTRY]
GROUP_TITLE = {
    "S1": "S1 目录与覆盖", "S2": "S2 启动与运行", "S4": "S4 来源与授权", "S5": "S5 场景与不重复",
    "V1": "V1 版式与同屏", "V2": "V2 画面自检与色板", "V3": "V3 量化审美线",
    "F1": "F1 两个滑块联动", "F2": "F2 暂停、重置与取数接口", "F3": "F3 工况表派生字段",
    "F4": "F4 撕裂边界", "F5": "F5 退化边界",
    "Q1": "Q1 下落用时", "Q2": "Q2 不穿透", "Q3": "Q3 接触质点数",
}

# --- 跨单输入数据指纹（由开发期脚本写入，勿手改） ---
EMBEDDED_SIBLINGS = [
    {
        "order": "2026-12-22-p11629-loading-svg-animation",
        "file": "load_stages.csv",
        "sha256": "8978270d956d0e04f8f294c4c394913887c78b2b3022ee9d70e46c294eae4212",
        "columns": {"attempt": [1.0, 3.0], "ms": [520.0, 2400.0]},
        "values_hash": {"attempt": "d4ab5ad55f1dc0ff", "ms": "a7edda926df8e8e1"},
    },
    {
        "order": "2026-12-22-p12288-product-intro-video",
        "file": "卖点.csv",
        "sha256": "9ef6fb9600a90acc9b0d81e27697110a9fabdede23f49cb80639ebce16e8b97b",
        "columns": {"序号": [1.0, 3.0], "入场秒": [2.2, 2.8]},
        "values_hash": {"序号": "d4ab5ad55f1dc0ff", "入场秒": "940b792e5470c4be"},
    },
    {
        "order": "2026-12-22-p12288-product-intro-video",
        "file": "时间轴.csv",
        "sha256": "cd130b2f10433127d21faa25ea1054188b49c95378e7b5bfa130284d7ab6333c",
        "columns": {"起始秒": [0.0, 6.5], "结束秒": [2.0, 8.0]},
        "values_hash": {"起始秒": "9828cbb302e1237e", "结束秒": "9e8566ce42d76f99"},
    },
    {
        "order": "2026-12-22-p13477-projectile-motion",
        "file": "projectile_cases.csv",
        "sha256": "cbf8fbf7bf64cc185ac4d5679f602b4e389ae8e0e938322acf39cb51cf82048d",
        "columns": {"v0": [13.5, 24.5], "angle_deg": [26.0, 62.0], "gravity": [1.62, 24.79]},
        "values_hash": {"v0": "05e63b41d38fb4a9", "angle_deg": "47dd9724ed92890f", "gravity": "b1dc9864553fc081"},
    },
    {
        "order": "2026-12-22-p14197-pixel-perfect-replica",
        "file": "sessions.csv",
        "sha256": "a769a3a59e4190bc6c82934b0db37065c837bd7ea4f49b6bfe107e7a4eeb236a",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-22-p14197-pixel-perfect-replica",
        "file": "标注.json",
        "sha256": "3eed8e7a8cd915be133d0e88aa8e77a8856a00d32f0464fc0c4b3c0c6a16a2a6",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-22-p8281-ceramic-shop-site",
        "file": "catalog.csv",
        "sha256": "cfea7e22d20e6ad34d3335eb599eae55be27cccf59c6663d9fe89eb644004987",
        "columns": {"price_cents": [0.0, 39700.0]},
        "values_hash": {"price_cents": "5088a4bb5b3eb115"},
    },
    {
        "order": "2026-12-23-p14193-pixel-perfect-replica",
        "file": "sessions.csv",
        "sha256": "22a0d0a2ed9def81976bc3b6921eb78406454b83bdabe4ffad8f6850893be236",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-23-p14193-pixel-perfect-replica",
        "file": "标注.json",
        "sha256": "637981c7d35e425950e1b33b86d6e972ba09a2a2fd29d08a02d22bed5bbd1094",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-24-p8287-wild-clay-shop",
        "file": "catalog.csv",
        "sha256": "49dbfe42f13cc4ffd2452da4e0426e02092af506440469eccf63d0bdc3cf6365",
        "columns": {"price_cents": [0.0, 38800.0]},
        "values_hash": {"price_cents": "3a1240feae556359"},
    },
    {
        "order": "2026-12-25-p10016-tower-defense-lanes-expert",
        "file": "towers.csv",
        "sha256": "f04229bffda64797ab64666314e4ae07ed4b26ec5b74cbf78e732b7f6625308b",
        "columns": {"level": [1.0, 2.0], "cost": [50.0, 90.0], "damage": [2.0, 13.0], "range": [125.0, 175.0], "splash": [0.0, 70.0], "slow": [0.0, 0.5]},
        "values_hash": {"level": "96314fde454a591c", "cost": "ccc86221cad8e3b0", "damage": "78c4125392204d93", "range": "ebf0ec6a424649f7", "splash": "aaad5bf1d57a49ce", "slow": "74fc54ddac9185f3"},
    },
    {
        "order": "2026-12-25-p10016-tower-defense-lanes-expert",
        "file": "waves.csv",
        "sha256": "d344f556605426389b99d92e3468343cd46dd6fe364600fe0243aab6abb76d8e",
        "columns": {"wave": [1.0, 5.0], "spawn_idx": [0.0, 5.0], "hp": [18.0, 240.0], "armor": [0.0, 5.0], "speed": [36.0, 90.0], "reward": [6.0, 24.0], "delay_s": [0.0, 2.0]},
        "values_hash": {"wave": "1b63322f7f3174be", "spawn_idx": "c37d95e79be602ac", "hp": "2b455a6e9e386ef4", "armor": "be53e9b774441086", "speed": "53c7d6c2a0ebe9df", "reward": "c7a87a441e30566a", "delay_s": "414a11ce2acfdac6"},
    },
    {
        "order": "2026-12-25-p11622-loading-svg-animation",
        "file": "load_stages.csv",
        "sha256": "6602f968ec1efb84a35f027a5609beafc281c9db93a20cf7b9f2756aa24b363d",
        "columns": {"attempt": [1.0, 3.0], "ms": [300.0, 3460.0]},
        "values_hash": {"attempt": "d4ab5ad55f1dc0ff", "ms": "c4319c4b626610c7"},
    },
    {
        "order": "2026-12-25-p12279-product-intro-video",
        "file": "卖点.csv",
        "sha256": "a5c698812fa1f56e54143663356985e00bcda04b5f6384f289f42a24c3d37b42",
        "columns": {"条序": [1.0, 3.0], "出现秒": [2.1, 3.3]},
        "values_hash": {"条序": "d4ab5ad55f1dc0ff", "出现秒": "23698a80f9bb3086"},
    },
    {
        "order": "2026-12-25-p12279-product-intro-video",
        "file": "时间轴.csv",
        "sha256": "e48485fd8d5a18c7c96263ef8c832fa75b54c9ccee4197cc382514e5e4d8e99d",
        "columns": {"段序": [1.0, 4.0], "开始秒": [0.0, 6.2], "结束秒": [1.8, 8.0]},
        "values_hash": {"段序": "b64f695e84c8fb23", "开始秒": "21037fa887b7e198", "结束秒": "96f3b181ad367414"},
    },
    {
        "order": "2026-12-25-p12875-character-showcase",
        "file": "parts.csv",
        "sha256": "796de4b94c14542ab91855be5f489891498278ab48734ae9e6293ef731360277",
        "columns": {"size": [0.36, 0.36]},
        "values_hash": {"size": "9985f05598d29c6a"},
    },
    {
        "order": "2026-12-25-p12875-character-showcase",
        "file": "poses.csv",
        "sha256": "574e635974bfb45224a67de87b36a06e3bf6394f4ce826f6d364a76b572a1820",
        "columns": {"angle": [-24.0, 150.0]},
        "values_hash": {"angle": "7cfd830aad0526a1"},
    },
    {
        "order": "2026-12-25-p14257-three-d-engineering-expert",
        "file": "零件表.json",
        "sha256": "5fbeee7631b31e50ff47e18c7832f3306ed999023104354e1ff265e23d8125b3",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-26-p11623-loading-svg-animation",
        "file": "load_stages.csv",
        "sha256": "cc1f3fc5e9b12f5538e35d6dbcc141fed2d7bda766bf1459bae03bdc60386189",
        "columns": {"attempt": [1.0, 3.0], "ms": [580.0, 2370.0]},
        "values_hash": {"attempt": "d4ab5ad55f1dc0ff", "ms": "01ef18c7ade8483f"},
    },
    {
        "order": "2026-12-26-p11624-loading-svg-animation",
        "file": "load_stages.csv",
        "sha256": "b88099067b18aa27bf4bfafb3fdc47cd24e966c9633d28bbc8e6b37a8e9ce19d",
        "columns": {"attempt": [1.0, 3.0], "ms": [380.0, 2970.0]},
        "values_hash": {"attempt": "d4ab5ad55f1dc0ff", "ms": "5786b7f557186bc8"},
    },
    {
        "order": "2026-12-26-p12280-product-intro-video",
        "file": "卖点.csv",
        "sha256": "bb711a1eb5c81f8b89d7b4fb4f33638c535cefa3b31bc9dae5102b522e64cd45",
        "columns": {"卖点号": [1.0, 3.0], "入场时刻": [2.4, 3.6]},
        "values_hash": {"卖点号": "d4ab5ad55f1dc0ff", "入场时刻": "14ccb303eb36fc4f"},
    },
    {
        "order": "2026-12-26-p12280-product-intro-video",
        "file": "时间轴.csv",
        "sha256": "6b6a6a48565055390cb23da066fdd1945abfd7d93ccc36f8d9737e6517f8ea8c",
        "columns": {"镜号": [1.0, 4.0], "入点秒": [0.0, 6.3], "出点秒": [1.9, 8.0], "验帧秒": [0.8, 7.2]},
        "values_hash": {"镜号": "b64f695e84c8fb23", "入点秒": "2d44c3b198f39956", "出点秒": "0f06571e7a943a19", "验帧秒": "5c82abc69eba9a5e"},
    },
    {
        "order": "2026-12-26-p12281-product-intro-video",
        "file": "卖点.csv",
        "sha256": "7533826da77317e940c2425127764b2fde0fb0b270e91f2ed56eb3357c2ae21c",
        "columns": {"序号": [1.0, 3.0], "入场秒": [1.5, 2.5]},
        "values_hash": {"序号": "d4ab5ad55f1dc0ff", "入场秒": "70bf307408a57a3c"},
    },
    {
        "order": "2026-12-26-p12281-product-intro-video",
        "file": "时间轴.csv",
        "sha256": "24de691f7108a0d4a360e5e2586d233a04ce8a03fc1fa84694cb7bced57b3b99",
        "columns": {"镜头": [1.0, 4.0], "起始秒": [0.0, 6.2], "结束秒": [1.4, 8.0]},
        "values_hash": {"镜头": "b64f695e84c8fb23", "起始秒": "b9e7122bae820b90", "结束秒": "72cd6888c2cd43a5"},
    },
    {
        "order": "2026-12-26-p12945-game-scene",
        "file": "lighting.csv",
        "sha256": "344968addf24f6c22beb164f45aef1abf7850c5fdb00aa066a3f6749fbc262b2",
        "columns": {"fog_density": [0.012, 0.02], "hemi_intensity": [0.31, 0.63], "sun_intensity": [0.38, 0.96], "fire_intensity": [0.29, 2.54]},
        "values_hash": {"fog_density": "61a0c8873f825fc4", "hemi_intensity": "f9087a5cc65563b6", "sun_intensity": "9eaccd02c0aef43c", "fire_intensity": "cfd648596b035885"},
    },
    {
        "order": "2026-12-26-p12945-game-scene",
        "file": "props.csv",
        "sha256": "ff1f5792f2f048501947b3b39df145998ac1a57b8ac2b0b232f6255a018794d4",
        "columns": {"pos_x": [-8.6, 8.7], "pos_z": [-8.69, 8.47], "radius": [0.56, 1.15], "height": [1.28, 5.55]},
        "values_hash": {"pos_x": "f8a4694c59ec3044", "pos_z": "aece31463b430c3d", "radius": "73600fc2fb91573d", "height": "025daf1a68978f4e"},
    },
    {
        "order": "2026-12-26-p14303-poster-replica-hard",
        "file": "ticket_tiers.csv",
        "sha256": "5bbf8c72b7bdb48e054f7059e6905849f0c935df34f4030ff60561144fe4e5fa",
        "columns": {"price_yuan": [280.0, 480.0], "quota": [200.0, 500.0], "sold": [96.0, 500.0]},
        "values_hash": {"price_yuan": "8ddf576d488f2f16", "quota": "cea8906d7dafe53e", "sold": "78d83c776a4ef450"},
    },
    {
        "order": "2026-12-26-p14303-poster-replica-hard",
        "file": "海报标注.json",
        "sha256": "260bff5cd0dd8dfb87f8737a72db238b73b025d8d12feee9b10158b2862c94da",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-26-p8463-online-course-site-hard",
        "file": "schedule.csv",
        "sha256": "8a4f87533789166caf780b9e4faa0d83d526b33af35a06d356dfde32e6cb0f1f",
        "columns": {"price_cents": [58000.0, 258000.0], "seats": [8.0, 20.0], "enrolled": [4.0, 14.0], "early_bird": [0.0, 1.0]},
        "values_hash": {"price_cents": "9bcf5cfae7f92098", "seats": "be4f6dd9a15e7250", "enrolled": "7acae94108d6fa22", "early_bird": "46f9d2fee9cdb34d"},
    },
    {
        "order": "2026-12-27-p10096-card-battle-duel-hard",
        "file": "cards.csv",
        "sha256": "eebf5e34abd92dbfd43ec5ea741ceca944fdddf59f3cfc91f15088811faa0895",
        "columns": {"cost": [1.0, 2.0], "value": [1.0, 6.0]},
        "values_hash": {"cost": "96314fde454a591c", "value": "6a2e595d8263b6c4"},
    },
    {
        "order": "2026-12-27-p10096-card-battle-duel-hard",
        "file": "foes.csv",
        "sha256": "3d432fdbf9f26776c1387c0d7436730b1f87f6b02eb3540be41e56dbc68ca426",
        "columns": {"stage": [1.0, 3.0], "foe_hp": [27.0, 44.0]},
        "values_hash": {"stage": "d4ab5ad55f1dc0ff", "foe_hp": "31ee7d9cf804ab03"},
    },
    {
        "order": "2026-12-27-p12283-product-intro-video",
        "file": "卖点.csv",
        "sha256": "2cfea45c6f88d8aeaae37497796f8ff53c05ec89ce43b565d9ddd53b0a8ff5a9",
        "columns": {"编号": [1.0, 3.0], "滑入秒": [1.8, 2.9]},
        "values_hash": {"编号": "d4ab5ad55f1dc0ff", "滑入秒": "8b066daffa41c62e"},
    },
    {
        "order": "2026-12-27-p12283-product-intro-video",
        "file": "时间轴.csv",
        "sha256": "23467517da781d4a31775cf9513cd31721d283cbdc13c6429aad319fa7be6542",
        "columns": {"段号": [1.0, 4.0], "起秒": [0.0, 6.8], "止秒": [1.6, 8.0], "曲线秒数": [0.3, 0.6]},
        "values_hash": {"段号": "b64f695e84c8fb23", "起秒": "a696a4fb70b05319", "止秒": "a833c2a078318469", "曲线秒数": "893395e00d7e7d53"},
    },
    {
        "order": "2026-12-27-p12812-product-showcase",
        "file": "colorways.csv",
        "sha256": "fb354991ef001579396034832b3cf53b11274ed649a0113ea243be36dc4d0a21",
        "columns": {"height_mm": [182.0, 220.0], "diameter_mm": [69.0, 72.0], "capacity_ml": [480.0, 540.0]},
        "values_hash": {"height_mm": "14dc1ba4d4b21294", "diameter_mm": "1bcc559828d42500", "capacity_ml": "7be42e4e2ac09a62"},
    },
    {
        "order": "2026-12-27-p14309-poster-replica-hard",
        "file": "ticket_tiers.csv",
        "sha256": "f998626cfbfda60303964400c6a8095a71bc6d941997f22f5bda76cfe61c1616",
        "columns": {"price_yuan": [199.0, 529.0], "quota": [120.0, 400.0], "sold": [64.0, 400.0]},
        "values_hash": {"price_yuan": "c3b3089bebadbc0d", "quota": "28a8b74c4408fa17", "sold": "632b9cce0f1e031a"},
    },
    {
        "order": "2026-12-27-p14309-poster-replica-hard",
        "file": "海报标注.json",
        "sha256": "f64f637bc0ff7056692440b9cefeb5abe875e6cd46a9723298fed2fc8d8efeb9",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-28-p10751-quote-board-a-hard",
        "file": "quote_daily.csv",
        "sha256": "81d27b6ac5e90ccc75284852c99883cb538cb0c9fc2119427d944907aedb679e",
        "columns": {"prev_close": [16.79, 250.62], "close": [16.79, 250.62], "high": [16.97, 250.96], "low": [16.63, 244.75], "volume_lots": [0.0, 52606.0], "turnover_cents": [0.0, 34583200000.0]},
        "values_hash": {"prev_close": "649dc9061983ef21", "close": "82863503dee8731a", "high": "6dd726a67dcc67b7", "low": "6472805c47f77b4a", "volume_lots": "5671cf8c17446d3b", "turnover_cents": "3d4150742053adfc"},
    },
    {
        "order": "2026-12-28-p10755-sales-board-hard",
        "file": "sales_daily.csv",
        "sha256": "ed1c504e9243cba60b11c85b3e3d4159ed6a2be44c7a889c26947e632cc03216",
        "columns": {"orders": [14.0, 260.0], "gross_cents": [152068.0, 7896723.0], "discount_cents": [14500.0, 367032.0], "refund_cents": [5825.0, 12500000.0]},
        "values_hash": {"orders": "4730c8babcf0100c", "gross_cents": "8dcbba821b40fc57", "discount_cents": "9d6c2b12a383157b", "refund_cents": "4415cc1e9e847c75"},
    },
    {
        "order": "2026-12-28-p10764-quote-board-b-hard",
        "file": "quote_daily.csv",
        "sha256": "bbdd5978e1946e6c491231f2c426e6d1a535334cfedcab99dd53591654d41fcf",
        "columns": {"prev_close": [14.13, 225.19], "close": [14.13, 225.19], "high": [14.45, 227.79], "low": [13.96, 224.01], "volume_lots": [0.0, 56300.0], "turnover_cents": [0.0, 22868046000.0]},
        "values_hash": {"prev_close": "180c8631a9922877", "close": "970cf33a606582fa", "high": "6670a3ef381bb357", "low": "5721f6a695ba1be4", "volume_lots": "0adab121d0b916f5", "turnover_cents": "987f38f91ff42b24"},
    },
    {
        "order": "2026-12-28-p11634-loading-svg-hard",
        "file": "load_trace.csv",
        "sha256": "d7b335ae51deedab1a5bc691fffe62117786f0260c7b9cd04226350e56f9499b",
        "columns": {"attempt": [1.0, 4.0], "ms": [576.0, 2037.0]},
        "values_hash": {"attempt": "b64f695e84c8fb23", "ms": "de89bab77f2600c4"},
    },
    {
        "order": "2026-12-28-p11638-loading-svg-b-hard",
        "file": "load_trace.csv",
        "sha256": "c90af33de4c5791b772d95c995130fa03debea0d597d19363a95775158d6f793",
        "columns": {"stage": [1.0, 6.0], "attempt": [1.0, 4.0], "ms": [413.0, 1374.0]},
        "values_hash": {"stage": "6a2e595d8263b6c4", "attempt": "b64f695e84c8fb23", "ms": "1c88842d0d3eb062"},
    },
    {
        "order": "2026-12-28-p11667-chart-anim-a-hard",
        "file": "bike_monthly.csv",
        "sha256": "9b9a11ec69ea1fab3b42ba491e95f2709e4cbfffc09cc25f331f6dcb1098eedd",
        "columns": {"rides": [45721.0, 577520.0]},
        "values_hash": {"rides": "5fee6115998164c9"},
    },
    {
        "order": "2026-12-28-p11669-chart-anim-b-hard",
        "file": "bike_monthly.csv",
        "sha256": "3bf6e5dafa922c7fbcb9eb2178c91c79173c09322d92ae7abb26b2fad75b65dd",
        "columns": {"rides": [102000.0, 590700.0]},
        "values_hash": {"rides": "22d217d1a74e2a2f"},
    },
    {
        "order": "2026-12-28-p11836-handdrawn-illustration-hard",
        "file": "stitch_plan.csv",
        "sha256": "dd5021a347a4fb4238867ea15f2c61819fffb6fec4bb2f997f75dceb47eabaa5",
        "columns": {"order": [1.0, 12.0], "length_px": [88.0, 885.4], "stitches": [0.0, 21.0], "duration_ms": [250.0, 2415.0]},
        "values_hash": {"order": "28e427a190232ce4", "length_px": "8c54c11451d82ea1", "stitches": "93110701689430c1", "duration_ms": "df45d1d3708204d0"},
    },
    {
        "order": "2026-12-28-p12442-holiday-card-video-expert",
        "file": "card_copy.json",
        "sha256": "c5300adca3c1b08e1a9dfa90e970e7e0624ea5492945a127fe661f0657db59d7",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-28-p12442-holiday-card-video-expert",
        "file": "lanterns.csv",
        "sha256": "5d5bbc99d10090513b864e513e209d6edbee1a67d3938ba928f872fc1d793eb7",
        "columns": {"x": [130.0, 1797.0], "y": [266.0, 358.0], "size": [78.0, 116.0], "light_s": [0.6, 7.0]},
        "values_hash": {"x": "003f2bcf6c433022", "y": "b9dd7bbb26f44292", "size": "c750c0871e1978fc", "light_s": "fe265e9e6e20b8b3"},
    },
    {
        "order": "2026-12-28-p13012-molecule-3d",
        "file": "atoms.csv",
        "sha256": "991e69fd976647f999242abc33d5af5e8d6e611d487df4a47f7cd7588883b839",
        "columns": {"x_nm": [-0.0363, 0.2967], "y_nm": [-0.1028, 0.1348], "z_nm": [-0.089, 0.089]},
        "values_hash": {"x_nm": "16389475e7166568", "y_nm": "61cce9b2b635b240", "z_nm": "804d5fc06a98c1db"},
    },
    {
        "order": "2026-12-28-p13012-molecule-3d",
        "file": "bonds.csv",
        "sha256": "3a6131d72e61ff6a7c744dff7a1cde99542e2b83b5bb0606b387ee7c2601eda8",
        "columns": {"length_nm": [0.096, 0.153]},
        "values_hash": {"length_nm": "77ee2a225570c6c9"},
    },
    {
        "order": "2026-12-28-p13671-cloth-simulation",
        "file": "params.csv",
        "sha256": "19a292b01dd5bc18beb74d81c6f2a4d7d110803f9cf29fcf551ae48ad1f46372",
        "columns": {"value": [1e-06, 280.0]},
        "values_hash": {"value": "6f83324142e9c967"},
    },
    {
        "order": "2026-12-28-p14357-ui-kit-replica-expert",
        "file": "令牌表.csv",
        "sha256": "53397b065830ccb0f4d3d1896ee2234614164bff5bf41860a4cc311c0a804c3a",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-28-p14357-ui-kit-replica-expert",
        "file": "标注.json",
        "sha256": "f77c8c9b0eaee1821886199802b72b56ff546cf29a901d68668d4eee64c89228",
        "columns": {},
        "values_hash": {},
    },
    {
        "order": "2026-12-28-p8373-charging-site-a-expert",
        "file": "cases.csv",
        "sha256": "a0b96d1887d4cf0f81afd539dc652ba1f8a0f931a4bef1e5b2dc953ace1442cb",
        "columns": {"power_kw": [120.0, 300.0], "pile_count": [7.0, 30.0], "parking_spaces": [30.0, 166.0], "daily_hours": [2.7, 8.4], "invest_cents": [46256400.0, 424137900.0], "monthly_saving_cents": [780000.0, 16392200.0]},
        "values_hash": {"power_kw": "2110fe4d0a1acaef", "pile_count": "59d1ac6c2109d509", "parking_spaces": "d2be1e3259d46578", "daily_hours": "a9bfbb31ad774d74", "invest_cents": "ea5798c4893d6b5f", "monthly_saving_cents": "3a778e77b67bbb36"},
    },
    {
        "order": "2026-12-28-p8374-charging-site-b-expert",
        "file": "cases.csv",
        "sha256": "a15ff6fe7f46d6c0029d75eb8b62b83785c86dedfe463910997856ad9dcf9ce4",
        "columns": {"power_kw": [40.0, 280.0], "pile_count": [9.0, 48.0], "parking_spaces": [50.0, 405.0], "daily_hours": [3.5, 13.0], "invest_cents": [47250000.0, 847200000.0], "monthly_saving_cents": [1350000.0, 33930000.0]},
        "values_hash": {"power_kw": "93779e9f9e94f9e2", "pile_count": "a5f589c36dc919a9", "parking_spaces": "eab50320b93687f1", "daily_hours": "c80c6427d0e26690", "invest_cents": "5e630d1cdeeadc99", "monthly_saving_cents": "58a11c985b1f9c19"},
    },
    {
        "order": "2026-12-28-p8644-real-estate-expert",
        "file": "listings.csv",
        "sha256": "6c04634cae085f72bc71f53950a5902497ac7b7a08890946d825a0679c5a777a",
        "columns": {"area_sqm": [94.0, 220.0], "price_wan": [229.0, 900.0], "built_year": [1999.0, 2025.0]},
        "values_hash": {"area_sqm": "10a3b89650bb831d", "price_wan": "07870fcc95ff483d", "built_year": "b2576d2e84cf24e4"},
    },
    {
        "order": "2026-12-28-p9935-platformer-hard",
        "file": "levels.csv",
        "sha256": "56bebf41d9f664762864ee70aad30271a35b5fc7163be6f004136c8bd837510c",
        "columns": {"level": [1.0, 3.0], "x": [0.0, 1140.0], "y": [200.0, 520.0], "w": [18.0, 400.0], "h": [14.0, 240.0], "dx": [0.0, 220.0], "dy": [-160.0, 0.0], "period_s": [0.0, 5.0]},
        "values_hash": {"level": "d4ab5ad55f1dc0ff", "x": "f7255a93a174e5e9", "y": "4602de47a5cde952", "w": "86d2147c6de52c9a", "h": "c9bcac3677f464f8", "dx": "7f499fea1bc5a270", "dy": "6f167a5e282e495c", "period_s": "5abb29083d495724"},
    },
]
# --- 指纹结束 ---

RESULTS: dict[str, list[tuple[str, str, bool]]] = {}


def rec(aid: str, ctx: str, ok: bool, measured: str) -> None:
    RESULTS.setdefault(aid, []).append((ctx, measured, bool(ok)))


def skip(aid: str, ctx: str, why: str) -> None:
    RESULTS.setdefault(aid, []).append((ctx, why, None))


# ---------------------------------------------------------------- 独立求解器

class Cloth:
    """与页面 cloth.js + contact.js 同算法的独立实现（Python）。"""

    def __init__(self, nx: int, ny: int, rest_len: float, stiffness: float, ball_radius: float, tear_strain: float):
        self.nx, self.ny = nx, ny
        self.N = nx * ny
        self.L0 = float(rest_len)
        self.k = float(stiffness)
        self.R = float(ball_radius)
        self.tear = float(tear_strain)
        self.mode = "ball" if self.R > 0 else "clamp"
        self.y0 = (self.R if self.mode == "ball" else 0.0) + DROP
        w = (nx - 1) * self.L0
        d = (ny - 1) * self.L0
        N = self.N
        self.pos = [0.0] * (3 * N)
        self.vel = [0.0] * (3 * N)
        self.acc = [0.0] * (3 * N)
        self.pstart = [0.0] * (3 * N)
        self.fixed = [0] * N
        self.contact = [0] * N
        self.attached = [1] * N
        self.gone = [0] * N
        pos = self.pos
        for j in range(ny):
            for i in range(nx):
                o = 3 * (j * nx + i)
                pos[o] = -w / 2 + i * self.L0
                pos[o + 1] = self.y0
                pos[o + 2] = -d / 2 + j * self.L0
                if self.mode == "clamp" and (i == 0 or i == nx - 1):
                    self.fixed[j * nx + i] = 1
        si: list[int] = []
        sj: list[int] = []
        sl: list[float] = []
        sk: list[float] = []
        self.sh = [-1] * N
        self.sv = [-1] * N
        self.s1 = [-1] * N
        self.s2 = [-1] * N
        k = self.k
        L0 = self.L0
        for j in range(ny):
            for i in range(nx):
                a = j * nx + i
                if i + 1 < nx:
                    self.sh[a] = len(si)
                    si.append(a); sj.append(a + 1); sl.append(L0); sk.append(k)
                if j + 1 < ny:
                    self.sv[a] = len(si)
                    si.append(a); sj.append(a + nx); sl.append(L0); sk.append(k)
                if i + 1 < nx and j + 1 < ny:
                    self.s1[a] = len(si)
                    si.append(a); sj.append(a + nx + 1); sl.append(L0 * SQRT2); sk.append(k * SHEAR)
                    self.s2[a] = len(si)
                    si.append(a + 1); sj.append(a + nx); sl.append(L0 * SQRT2); sk.append(k * SHEAR)
        self.si, self.sj, self.sl, self.sk = si, sj, sl, sk
        self.ns = len(si)
        self.alive = [1] * self.ns
        self.break_strain = [0.0] * self.ns
        adj: list[list[tuple[int, int]]] = [[] for _ in range(N)]
        for s in range(self.ns):
            adj[si[s]].append((sj[s], s))
            adj[sj[s]].append((si[s], s))
        self.adj = adj
        self.broken: list[int] = []
        self.torn = False
        self.peak = 0.0
        self.strain_now = 0.0
        self.step_no = 0
        self.damping_on = self.mode == "clamp"
        self.first_contact_step = None
        self.fall_time = None
        self.rest_counter = 0
        self.contact_count = 0
        self.status = "falling" if self.mode == "ball" else "settling"
        self.center = (ny // 2) * nx + (nx // 2)

    def step(self) -> None:
        pos, vel, pstart, acc = self.pos, self.vel, self.pstart, self.acc
        N = self.N
        fixed, gone = self.fixed, self.gone
        for i in range(N):
            o = 3 * i
            pstart[o] = pos[o]
            pstart[o + 1] = pos[o + 1]
            pstart[o + 2] = pos[o + 2]
            if fixed[i] or gone[i]:
                continue
            pos[o] += vel[o] * HDT
            pos[o + 1] += vel[o + 1] * HDT
            pos[o + 2] += vel[o + 2] * HDT
        for i in range(N):
            o = 3 * i
            acc[o] = 0.0
            acc[o + 1] = -G
            acc[o + 2] = 0.0
        peak = 0.0
        si, sj, sl, sk, alive = self.si, self.sj, self.sl, self.sk, self.alive
        broken = self.broken
        tear = self.tear
        sqrt = math.sqrt
        for s in range(self.ns):
            if not alive[s]:
                continue
            a3 = 3 * si[s]
            b3 = 3 * sj[s]
            dx = pos[b3] - pos[a3]
            dy = pos[b3 + 1] - pos[a3 + 1]
            dz = pos[b3 + 2] - pos[a3 + 2]
            ln = sqrt(dx * dx + dy * dy + dz * dz)
            if ln < 1e-12:
                continue
            ext = ln - sl[s]
            strain = ext / sl[s]
            if strain > tear and len(broken) < TEAR_LIMIT:
                alive[s] = 0
                broken.append(s)
                self.break_strain[s] = strain
                self.torn = True
                if strain > peak:
                    peak = strain
                continue
            if strain > peak:
                peak = strain
            f = sk[s] * ext / ln
            fx = f * dx
            fy = f * dy
            fz = f * dz
            acc[a3] += fx
            acc[a3 + 1] += fy
            acc[a3 + 2] += fz
            acc[b3] -= fx
            acc[b3 + 1] -= fy
            acc[b3 + 2] -= fz
        if peak > self.peak:
            self.peak = peak
        self.strain_now = peak
        damp = (1.0 - DRAG * DT) if self.damping_on else 1.0
        for i in range(N):
            if fixed[i] or gone[i]:
                continue
            o = 3 * i
            for m in range(3):
                vm = (vel[o + m] + acc[o + m] * DT) * damp
                vel[o + m] = vm
                pos[o + m] += vm * HDT
        self.step_no += 1
        if self.fall_time is None and self.mode == "ball":
            fall = self.y0 - pos[3 * self.center + 1]
            if fall >= DROP:
                tp = (self.step_no - 1) * DT
                prev = 0.5 * G * tp * tp
                frac = (DROP - prev) / (fall - prev) if fall > prev else 1.0
                self.fall_time = (self.step_no - 1 + frac) * DT
        self._contact()
        self._bookkeeping()

    def _contact(self) -> None:
        pos, vel, pstart = self.pos, self.vel, self.pstart
        R = self.R
        cnt = 0
        if self.mode == "ball":
            hit = False
            for i in range(self.N):
                o = 3 * i
                x = pos[o]
                y = pos[o + 1]
                z = pos[o + 2]
                d = math.sqrt(x * x + y * y + z * z)
                if d < R:
                    hit = True
                    if d > 1e-12:
                        nx = x / d
                        ny = y / d
                        nz = z / d
                    else:
                        nx, ny, nz = 0.0, 1.0, 0.0
                    depth = R - d
                    px = nx * R
                    py = ny * R
                    pz = nz * R
                    vn = vel[o] * nx + vel[o + 1] * ny + vel[o + 2] * nz
                    if vn < 0:
                        ddx = x - pstart[o]
                        ddy = y - pstart[o + 1]
                        ddz = z - pstart[o + 2]
                        dn = ddx * nx + ddy * ny + ddz * nz
                        tx = ddx - dn * nx
                        ty = ddy - dn * ny
                        tz = ddz - dn * nz
                        lt = math.sqrt(tx * tx + ty * ty + tz * tz)
                        if lt > 1e-15:
                            lim = MU * depth
                            removed = lt if lt <= lim else lim
                            f = removed / lt
                            px -= tx * f
                            py -= ty * f
                            pz -= tz * f
                            dd = math.sqrt(px * px + py * py + pz * pz)
                            if dd > 1e-12:
                                s = R / dd
                                px *= s
                                py *= s
                                pz *= s
                            else:
                                px, py, pz = nx * R, ny * R, nz * R
                            vel[o] -= vn * nx
                            vel[o + 1] -= vn * ny
                            vel[o + 2] -= vn * nz
                            sc = 1.0 - f
                            vel[o] *= sc
                            vel[o + 1] *= sc
                            vel[o + 2] *= sc
                        else:
                            vel[o] -= vn * nx
                            vel[o + 1] -= vn * ny
                            vel[o + 2] -= vn * nz
                    pos[o] = px
                    pos[o + 1] = py
                    pos[o + 2] = pz
                    self.contact[i] = 1
                else:
                    self.contact[i] = 1 if d <= R + CONTACT_TOL else 0
                cnt += self.contact[i]
            if hit and not self.damping_on:
                self.damping_on = True
                self.first_contact_step = self.step_no
                self.status = "settling"
        self.contact_count = cnt

    def _attached_set(self) -> list[int]:
        N = self.N
        att = [0] * N
        stack: list[int] = []
        if self.mode == "ball":
            for i in range(N):
                if self.contact[i]:
                    att[i] = 1
                    stack.append(i)
        else:
            for i in range(N):
                if self.fixed[i]:
                    att[i] = 1
                    stack.append(i)
        adj, alive = self.adj, self.alive
        while stack:
            i = stack.pop()
            for j, s in adj[i]:
                if alive[s] and not att[j]:
                    att[j] = 1
                    stack.append(j)
        return att

    def _bookkeeping(self) -> None:
        if not self.damping_on:
            return
        if self.broken:
            att = self._attached_set()
            self.attached = att
        elif self.mode == "ball" and self.contact_count == 0:
            att = [0] * self.N
            self.attached = att
        else:
            att = self.attached
        pos, vel = self.pos, self.vel
        vmax = 0.0
        pending = False
        for i in range(self.N):
            if self.fixed[i]:
                continue
            if att[i]:
                o = 3 * i
                sp = math.sqrt(vel[o] * vel[o] + vel[o + 1] * vel[o + 1] + vel[o + 2] * vel[o + 2])
                if sp > vmax:
                    vmax = sp
            else:
                if pos[3 * i + 1] < Y_OUT:
                    self.gone[i] = 1
                    for _j, s in self.adj[i]:
                        self.alive[s] = 0
                else:
                    pending = True
        if vmax < REST_SPEED and not pending:
            self.rest_counter += 1
        else:
            self.rest_counter = 0
        if self.rest_counter >= REST_STEPS:
            self.status = "rest"

    def run_to_rest(self) -> "Cloth":
        while self.status != "rest" and self.step_no < MAX_STEPS:
            self.step()
        return self

    def stats(self) -> dict:
        top = self.R if self.mode == "ball" else self.y0
        pos = self.pos
        ymin = None
        mind = float("inf")
        att = det = gone = 0
        for i in range(self.N):
            if self.gone[i]:
                gone += 1
            if not self.attached[i]:
                det += 1
                continue
            att += 1
            o = 3 * i
            y = pos[o + 1]
            if ymin is None or y < ymin:
                ymin = y
            dd = math.sqrt(pos[o] * pos[o] + y * y + pos[o + 2] * pos[o + 2])
            if dd < mind:
                mind = dd
        measured = not (self.mode == "ball" and self.first_contact_step is None)
        sag = (top - ymin) if (measured and ymin is not None) else None
        return {
            "status": self.status, "steps": self.step_no, "time": self.step_no * DT,
            "fall_time": self.fall_time, "sag": sag, "contact": self.contact_count,
            "peak": self.peak, "now": self.strain_now, "torn": self.torn,
            "broken": len(self.broken), "detached": det, "attached": att, "gone": gone,
            "min_dist": mind, "mode": self.mode, "y0": self.y0,
            "first_contact_step": self.first_contact_step,
            "pos": list(pos),
        }

    def cell_open(self, i: int, j: int) -> bool:
        a = j * self.nx + i
        return not (self.alive[self.sh[a]] and self.alive[self.sv[a]] and self.alive[self.sv[a + 1]]
                    and self.alive[self.sh[a + self.nx]] and self.alive[self.s1[a]] and self.alive[self.s2[a]])


def run_case(row: dict) -> dict:
    c = Cloth(row["nx"], row["ny"], row["rest_len"], row["stiffness"], row["ball_radius"], row["tear_strain"])
    c.run_to_rest()
    st = c.stats()
    st["cloth"] = c
    return st


# ---------------------------------------------------------------- 相机（与 cloth.js 同式）

def camera(W: float, H: float) -> dict:
    fx = CAM_TGT[0] - CAM_POS[0]
    fy = CAM_TGT[1] - CAM_POS[1]
    fz = CAM_TGT[2] - CAM_POS[2]
    fl = math.sqrt(fx * fx + fy * fy + fz * fz)
    fx /= fl
    fy /= fl
    fz /= fl
    rx = -fz
    rz = fx
    rl = math.sqrt(rx * rx + rz * rz)
    rx /= rl
    rz /= rl
    ux = -rz * fy
    uy = rz * fx - rx * fz
    uz = rx * fy
    scale = min(H / (2 * HALF_H), W / (2 * HALF_W)) * fl
    return {"W": W, "H": H, "scale": scale, "pos": CAM_POS, "f": (fx, fy, fz), "r": (rx, 0.0, rz), "u": (ux, uy, uz)}


def project(cam: dict, x: float, y: float, z: float) -> tuple[float, float, float]:
    dx = x - cam["pos"][0]
    dy = y - cam["pos"][1]
    dz = z - cam["pos"][2]
    r, u, f = cam["r"], cam["u"], cam["f"]
    xc = dx * r[0] + dy * r[1] + dz * r[2]
    yc = dx * u[0] + dy * u[1] + dz * u[2]
    zc = dx * f[0] + dy * f[1] + dz * f[2]
    return (cam["W"] / 2 + (xc / zc) * cam["scale"], cam["H"] / 2 - (yc / zc) * cam["scale"], zc)


# ---------------------------------------------------------------- PNG 与颜色

def read_png(data: bytes) -> tuple[int, int, int, list[bytes]]:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("不是 PNG")
    pos = 8
    idat = bytearray()
    w = h = ct = None
    while pos < len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == b"IHDR":
            w, h, _bd, ct, _c, _f, il = struct.unpack(">IIBBBBB", body)
            if il != 0:
                raise ValueError("不支持隔行 PNG")
        elif typ == b"IDAT":
            idat += body
    raw = zlib.decompress(bytes(idat))
    nch = {2: 3, 6: 4}[ct]
    stride = w * nch
    rows: list[bytes] = []
    prev = bytearray(stride)
    p = 0
    for _y in range(h):
        ftype = raw[p]
        line = bytearray(raw[p + 1:p + 1 + stride])
        p += 1 + stride
        if ftype == 1:
            for i in range(nch, stride):
                line[i] = (line[i] + line[i - nch]) & 255
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                line[i] = (line[i] + (((line[i - nch] if i >= nch else 0) + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                a = line[i - nch] if i >= nch else 0
                b = prev[i]
                c = prev[i - nch] if i >= nch else 0
                pp = a + b - c
                pa = abs(pp - a)
                pb = abs(pp - b)
                pc = abs(pp - c)
                pr = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
                line[i] = (line[i] + pr) & 255
        rows.append(bytes(line))
        prev = line
    return w, h, nch, rows


class Image:
    def __init__(self, data: bytes):
        self.w, self.h, self.nch, self.rows = read_png(data)

    def rgb(self, x: int, y: int) -> tuple[int, int, int]:
        x = min(max(x, 0), self.w - 1)
        y = min(max(y, 0), self.h - 1)
        o = x * self.nch
        r = self.rows[y]
        return (r[o], r[o + 1], r[o + 2])

    def patch(self, cx: float, cy: float, half: int = 2) -> tuple[float, float, float]:
        x0, y0 = int(round(cx)) - half, int(round(cy)) - half
        n = 0
        sr = sg = sb = 0
        for y in range(y0, y0 + 2 * half + 1):
            for x in range(x0, x0 + 2 * half + 1):
                if 0 <= x < self.w and 0 <= y < self.h:
                    r, g, b = self.rgb(x, y)
                    sr += r
                    sg += g
                    sb += b
                    n += 1
        return (sr / n, sg / n, sb / n) if n else (0.0, 0.0, 0.0)

    def luma_stats(self) -> tuple[float, float]:
        nch = self.nch
        total = 0
        total2 = 0
        count = 0
        for row in self.rows:
            r = row[0::nch]
            g = row[1::nch]
            b = row[2::nch]
            lum = [(a * 299 + c * 587 + d * 114) // 1000 for a, c, d in zip(r, g, b)]
            total += sum(lum)
            total2 += sum(v * v for v in lum)
            count += len(lum)
        mean = total / count
        var = total2 / count - mean * mean
        return mean, math.sqrt(max(var, 0.0))

    def downscale(self, width: int) -> "Image":
        tw = width
        th = max(1, int(round(self.h * tw / self.w)))
        out_rows: list[bytes] = []
        nch = self.nch
        for ty in range(th):
            y0 = ty * self.h // th
            y1 = max(y0 + 1, (ty + 1) * self.h // th)
            line = bytearray()
            for tx in range(tw):
                x0 = tx * self.w // tw
                x1 = max(x0 + 1, (tx + 1) * self.w // tw)
                sr = sg = sb = 0
                n = 0
                for y in range(y0, y1):
                    row = self.rows[y]
                    for x in range(x0, x1):
                        o = x * nch
                        sr += row[o]
                        sg += row[o + 1]
                        sb += row[o + 2]
                        n += 1
                line += bytes((sr // n, sg // n, sb // n))
            out_rows.append(bytes(line))
        img = Image.__new__(Image)
        img.w, img.h, img.nch, img.rows = tw, th, 3, out_rows
        return img

    def count(self, pred) -> int:
        nch = self.nch
        n = 0
        for row in self.rows:
            for x in range(self.w):
                o = x * nch
                if pred(row[o], row[o + 1], row[o + 2]):
                    n += 1
        return n


def hsv(r: int, g: int, b: int) -> tuple[float, float, float]:
    rf, gf, bf = r / 255.0, g / 255.0, b / 255.0
    mx = max(rf, gf, bf)
    mn = min(rf, gf, bf)
    d = mx - mn
    if d == 0:
        h = 0.0
    elif mx == rf:
        h = (60 * ((gf - bf) / d)) % 360
    elif mx == gf:
        h = 60 * ((bf - rf) / d) + 120
    else:
        h = 60 * ((rf - gf) / d) + 240
    s = d / mx if mx > 0 else 0.0
    return h, s, mx


def is_blue_purple(r: int, g: int, b: int) -> bool:
    h, s, v = hsv(r, g, b)
    return 225.0 <= h <= 300.0 and s >= 0.30 and 0.06 <= v <= 0.90


def lum(r: float, g: float, b: float) -> float:
    return (r * 299 + g * 587 + b * 114) / 1000.0


def is_cloth(r: float, g: float, b: float) -> bool:
    return r >= g >= b and (r - b) >= 5 and 95 <= lum(r, g, b) <= 215


def parse_color(text: str) -> tuple[float, float, float, float] | None:
    t = text.strip()
    m = re.fullmatch(r"rgba?\(([^)]+)\)", t)
    if m:
        parts = [p.strip() for p in m.group(1).replace("/", ",").split(",")]
        vals = [float(p) for p in parts]
        return (vals[0], vals[1], vals[2], vals[3] if len(vals) > 3 else 1.0)
    m = re.fullmatch(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})", t)
    if m:
        h = m.group(1)
        if len(h) == 3:
            h = "".join(ch * 2 for ch in h)
        return (float(int(h[0:2], 16)), float(int(h[2:4], 16)), float(int(h[4:6], 16)), 1.0)
    return None


def rel_lum(rgb: tuple[float, float, float]) -> float:
    def ch(v: float) -> float:
        v /= 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(v) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(fg: tuple[float, float, float], bg: tuple[float, float, float]) -> float:
    a = rel_lum(fg) + 0.05
    b = rel_lum(bg) + 0.05
    return a / b if a > b else b / a


def saturation(rgb: tuple[float, float, float]) -> float:
    mx = max(rgb)
    mn = min(rgb)
    return (mx - mn) / mx if mx > 0 else 0.0


# ---------------------------------------------------------------- 小工具

def fmt_fall(t) -> str:
    return "—" if t is None else f"{t:.4f}"


def fmt_sag(v) -> str:
    return "—" if v is None else f"{v * 1000:.1f}"


def fmt_strain(v: float) -> str:
    return f"{v * 100:.1f}"


def read_csv_rows(path: Path) -> list[dict]:
    lines = [ln for ln in path.read_text(encoding="utf-8").split("\n") if ln.strip()]
    header = lines[0].split(",")
    if header != CSV_COLUMNS:
        raise ValueError("CSV 表头不符：" + lines[0])
    rows = []
    for ln in lines[1:]:
        cells = ln.split(",")
        rows.append({
            "id": cells[0], "nx": int(cells[1]), "ny": int(cells[2]), "rest_len": float(cells[3]),
            "stiffness": float(cells[4]), "ball_radius": float(cells[5]), "tear_strain": float(cells[6]),
        })
    return rows


def walk_files(root: Path) -> list[Path]:
    out = []
    for p in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in p.relative_to(root).parts):
            continue
        if p.is_file():
            out.append(p)
    return out


def quad_contains(px: float, py: float, quad: list[tuple[float, float]]) -> bool:
    sign = 0
    for i in range(4):
        x0, y0 = quad[i]
        x1, y1 = quad[(i + 1) % 4]
        cr = (x1 - x0) * (py - y0) - (y1 - y0) * (px - x0)
        if cr != 0:
            s = 1 if cr > 0 else -1
            if sign == 0:
                sign = s
            elif s != sign:
                return False
    return True


def fmt_num(v: float) -> str:
    return ("%.4f" % v).rstrip("0").rstrip(".") if isinstance(v, float) else str(v)


# ---------------------------------------------------------------- 静态检查

def check_static(root: Path) -> None:
    ctx = "静态"
    brief = (root / "01-brief" / "需求原文.md").read_text(encoding="utf-8")
    rubric = (root / "04-rubric" / "rubric.md").read_text(encoding="utf-8")
    lic = (root / "05-licenses" / "来源与授权.md").read_text(encoding="utf-8")

    # S1.a 目录与文件清单
    actual = [p.relative_to(root).as_posix() for p in walk_files(root)]
    missing = [f for f in EXPECTED_FILES if f not in actual]
    extra = [f for f in actual if f not in EXPECTED_FILES]
    parts = [d for d in ("01-brief", "02-inputs", "03-reference", "04-rubric") if (root / d).is_dir()]
    ga = root.parent / ".gitattributes"
    ga_ok = ga.is_file() and "* text=auto eol=lf" in ga.read_text(encoding="utf-8")
    ok = not missing and not extra and len(parts) == 4 and ga_ok
    rec("S1.a", ctx, ok, f"文件 {len(actual)} 个（合同 {len(EXPECTED_FILES)} 个），缺 {len(missing)}，多 {len(extra)}，"
                        f"四部分目录 {len(parts)}/4，.gitattributes {'就位' if ga_ok else '缺失'}")

    # S1.b R1–R8 与 rubric 双向覆盖
    r_in_brief = sorted(set(re.findall(r"^## (R[1-8]) ", brief, re.M)))
    crit_r: dict[str, list[str]] = {}
    for m in re.finditer(r"^### ((?:V[1-3]|F[1-5]|Q[1-3])) .*?^- 对应要求：(.+)$", rubric, re.M | re.S):
        crit_r[m.group(1)] = re.findall(r"R[1-8]", m.group(2))
    for m in re.finditer(r"^\| (S[1-5]) \|.*\| (R[1-8]) \|$", rubric, re.M):
        crit_r[m.group(1)] = [m.group(2)]
    covered = sorted({r for rs in crit_r.values() for r in rs})
    no_r = [c for c, rs in crit_r.items() if not rs]
    unknown = sorted(set(covered) - set(r_in_brief))
    table_rs = set(re.findall(r"^\| (R[1-8]) ", rubric, re.M))
    ok = (r_in_brief == [f"R{i}" for i in range(1, 9)] and covered == r_in_brief and not no_r and not unknown
          and table_rs == set(r_in_brief))
    rec("S1.b", ctx, ok, f"需求原文 {len(r_in_brief)} 条要求，rubric 覆盖 {len(covered)} 条，"
                        f"无对应要求的判据 {len(no_r)} 条，指向不存在要求的 {len(unknown)} 条，对照表 {len(table_rs)} 条")

    # S1.c rubric 三组条数与断言编号
    counts = {}
    for name in ("视觉", "功能", "定量"):
        m = re.search(rf"^## {name}（(\d+) 条）$(.*?)(?=^## |\Z)", rubric, re.M | re.S)
        counts[name] = (int(m.group(1)) if m else -1, len(re.findall(r"^### ", m.group(2), re.M)) if m else 0)
    crit_ids = re.findall(r"^### ((?:V[1-3]|F[1-5]|Q[1-3])) ", rubric, re.M)
    complete = []
    for cid in crit_ids:
        m = re.search(rf"^### {cid} .*?^- 判定办法：.+?^- 达标条件：.+?^- 断言：(.+?)$", rubric, re.M | re.S)
        complete.append(bool(m))
    listed = sorted(set(re.findall(r"\b([SVFQ][1-5]\.[a-z])\b", rubric)))
    not_in_check = [a for a in listed if a not in AIDS]
    not_in_rubric = [a for a in AIDS if a not in listed]
    ok = (counts == {"视觉": (3, 3), "功能": (5, 5), "定量": (3, 3)} and len(crit_ids) == 11 and all(complete)
          and not not_in_check and not not_in_rubric)
    rec("S1.c", ctx, ok, f"视觉 {counts['视觉'][1]}/{counts['视觉'][0]}、功能 {counts['功能'][1]}/{counts['功能'][0]}、"
                        f"定量 {counts['定量'][1]}/{counts['定量'][0]} 条；判据 {len(crit_ids)} 条，三要素齐全 {sum(complete)} 条；"
                        f"断言编号 rubric {len(listed)} 个、check.py {len(AIDS)} 个，缺 {len(not_in_check) + len(not_in_rubric)} 个")

    # S1.d 仓库卫生
    files = walk_files(root)
    if ga.is_file():
        files.append(ga)
    bad_enc = []
    bad_eol = []
    bad_path = []
    bad_secret = []
    drive = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
    unix = re.compile("/" + "Users" + "/|/" + "home" + "/|" + r"\\\\" + "Users" + r"\\\\")
    secret = re.compile("gh" + "p_|" + "sk" + "-|BEGIN " + "PRIVATE KEY|api" + "_key|access" + "_token")
    for p in files:
        rel = p.relative_to(root.parent).as_posix()
        data = p.read_bytes()
        if p.suffix.lower() in TEXT_SUFFIXES or p.name == ".gitattributes":
            if data[:3] == b"\xef\xbb\xbf":
                bad_enc.append(rel)
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                bad_enc.append(rel)
                continue
            if "\r\n" in text:
                bad_eol.append(rel)
            if drive.search(text) or unix.search(text):
                bad_path.append(rel)
            if secret.search(text):
                bad_secret.append(rel)
    junk = [p.relative_to(root).as_posix() for p in files
            if p.name.endswith((".tmp", ".bak", ".orig", "~")) or p.name in ("Thumbs.db", ".DS_Store")]
    cache_dirs = [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_dir() and p.name in SKIP_DIRS]
    ok = not (bad_enc or bad_eol or bad_path or bad_secret or junk or cache_dirs)
    rec("S1.d", ctx, ok, f"检查 {len(files)} 个文件：BOM/编码问题 {len(bad_enc)}，CRLF {len(bad_eol)}，"
                        f"绝对路径 {len(bad_path)}，密钥样式 {len(bad_secret)}，临时文件 {len(junk)}，缓存或编辑器目录 {len(cache_dirs)}")

    # S2.a 零构建零外链
    html = (root / "03-reference" / "index.html").read_text(encoding="utf-8")
    js_files = [root / "03-reference" / "src" / n for n in ("cloth.js", "contact.js", "readouts.js")]
    js_all = "\n".join(p.read_text(encoding="utf-8") for p in js_files) + html
    css = (root / "03-reference" / "assets" / "style.css").read_text(encoding="utf-8")
    ext = re.findall(r"""(?:src|href)\s*=\s*["'](?:https?:)?//[^"']+""", html)
    module = "type=\"module\"" in html or re.search(r"^\s*import\s", js_all, re.M) is not None
    net = re.search(r"\bfetch\(|XMLHttpRequest|WebSocket|importScripts", js_all) is not None
    css_ext = "@import" in css or "url(" in css
    refs = re.findall(r"""(?:src|href)\s*=\s*["']([^"'#]+)["']""", html)
    missing_refs = [r for r in refs if not (root / "03-reference" / r).is_file()]
    hex_in_js = re.findall(r"#[0-9a-fA-F]{3,8}\b", "\n".join(p.read_text(encoding="utf-8") for p in js_files))
    ok = not (ext or module or net or css_ext or missing_refs or hex_in_js)
    rec("S2.a", ctx, ok, f"外链 {len(ext)}，模块脚本/import {'有' if module else '无'}，网络调用 {'有' if net else '无'}，"
                        f"CSS 外部引用 {'有' if css_ext else '无'}，引用文件缺失 {len(missing_refs)}，脚本内色值字面量 {len(hex_in_js)}")

    # S2.b cloth-cases.js 由脚本从 CSV 写出
    csv_path = root / "02-inputs" / "cloth_cases.csv"
    js_path = root / "03-reference" / "src" / "cloth-cases.js"
    gen = root / "tools" / "make_cloth_cases.py"
    with tempfile.TemporaryDirectory() as td:
        tdp = Path(td)
        r1 = subprocess.run([sys.executable, str(gen), "--from-csv", str(csv_path), "--js", str(tdp / "from-csv.js")],
                            capture_output=True, text=True, encoding="utf-8")
        r2 = subprocess.run([sys.executable, str(gen), "--csv", str(tdp / "gen.csv"), "--js", str(tdp / "gen.js")],
                            capture_output=True, text=True, encoding="utf-8")
        same_js = r1.returncode == 0 and (tdp / "from-csv.js").read_bytes() == js_path.read_bytes()
        same_csv = r2.returncode == 0 and (tdp / "gen.csv").read_bytes() == csv_path.read_bytes()
    rows = read_csv_rows(csv_path)
    js_text = js_path.read_text(encoding="utf-8")
    m = re.search(r"rows:\s*\[(.*?)\n\s*\]", js_text, re.S)
    js_rows = []
    if m:
        for m2 in re.finditer(r"\[\s*'([^']+)'\s*,\s*([^\]]+)\]", m.group(1)):
            js_rows.append([m2.group(1)] + [float(x) for x in m2.group(2).split(",")])
    js_ok = len(js_rows) == len(rows) == 6 and all(
        r[0] == q["id"] and r[1] == q["nx"] and r[2] == q["ny"] and abs(r[3] - q["rest_len"]) < 1e-12
        and abs(r[4] - q["stiffness"]) < 1e-9 and abs(r[5] - q["ball_radius"]) < 1e-12 and abs(r[6] - q["tear_strain"]) < 1e-12
        for r, q in zip(js_rows, rows))
    ok = same_js and same_csv and js_ok
    rec("S2.b", ctx, ok, f"脚本从仓库 CSV 写出的 JS 与仓库 JS {'逐字节一致' if same_js else '不一致'}；"
                        f"脚本合成的 CSV 与仓库 CSV {'逐字节一致' if same_csv else '不一致'}；JS 行数 {len(js_rows)}、CSV 行数 {len(rows)}，数值一致 {js_ok}")

    # S4.a 登记齐全
    reg_files = [p.relative_to(root).as_posix() for p in walk_files(root / "02-inputs")] + \
                [p.relative_to(root).as_posix() for p in walk_files(root / "03-reference")]
    unregistered = [f for f in reg_files if f not in lic]
    rec("S4.a", ctx, not unregistered, f"02-inputs 与 03-reference 共 {len(reg_files)} 个文件，未登记 {len(unregistered)} 个")

    # S4.b 授权口径
    need = ["训练", "评测", "改写", "不转售", "无实测数据", "不引第三方运行时库"]
    lack = [w for w in need if w not in lic]
    rec("S4.b", ctx, not lack, f"授权说明含 {'、'.join(need)}；缺 {len(lack)} 项")

    # S5.a 场景句（页面标题部分在浏览器检查里补）
    scene = "【本单场景】布料模拟；难度：专家。" in brief
    self_made = "自拟委托" in brief
    rec("S5.a", ctx, scene and self_made, f"需求原文场景句 {'在' if scene else '缺'}，自拟委托声明 {'在' if self_made else '缺'}")

    # S5.b 跨单比对
    check_s5b(root, ctx)


def sibling_sources(siblings: Path | None) -> list[tuple[str, Path]]:
    out = []
    if siblings is None or not siblings.is_dir():
        return out
    own = ROOT.parent.parent.resolve()
    own_check = (ROOT / "04-rubric" / "check.py").read_bytes()
    for order in sorted(siblings.iterdir()):
        if order.resolve() == own:
            continue
        their_check = order / "repo" / "task" / "04-rubric" / "check.py"
        if their_check.is_file() and their_check.read_bytes() == own_check:
            continue  # 自己这一单的副本：按 check.py 的内容识别，从别处 clone 出来跑时也不会把自己算进去
        inp = order / "repo" / "task" / "02-inputs"
        if not inp.is_dir():
            continue
        for p in sorted(inp.rglob("*")):
            if p.is_file() and p.suffix.lower() in (".csv", ".tsv", ".json"):
                out.append((order.name, p))
    return out


def values_digest(values: list[float]) -> str:
    """一列的取值集合摘要：四舍五入到 9 位小数、去重、排序后取 sha256。内置指纹靠它比「取值集合是否完全相同」。"""
    return hashlib.sha256(json.dumps(sorted({round(v, 9) for v in values})).encode("utf-8")).hexdigest()[:16]


def bounds_equal(a: list[float], b: list[float]) -> bool:
    return abs(a[0] - b[0]) <= 1e-9 and abs(a[1] - b[1]) <= 1e-9


def data_fingerprint(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None
    if path.suffix.lower() == ".json":
        try:
            obj = json.loads(text)
        except json.JSONDecodeError:
            return None
        rows = obj if isinstance(obj, list) else obj.get("rows") or obj.get("data") or []
        cols: dict[str, list[float]] = {}
        for r in rows:
            if isinstance(r, dict):
                for k, v in r.items():
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        cols.setdefault(k, []).append(float(v))
        return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(), "columns": {k: [min(v), max(v)] for k, v in cols.items()},
                "values_hash": {k: values_digest(v) for k, v in cols.items()}}
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if len(lines) < 2:
        return None
    sep = "\t" if path.suffix.lower() == ".tsv" else ","
    header = [h.strip() for h in lines[0].split(sep)]
    cols = {}
    for ln in lines[1:]:
        cells = ln.split(sep)
        for h, c in zip(header, cells):
            try:
                val = float(c)
            except ValueError:
                continue
            cols.setdefault(h, []).append(val)
    return {"sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            "columns": {k: [min(v), max(v)] for k, v in cols.items()},
            "values_hash": {k: values_digest(v) for k, v in cols.items()}}


def check_s5b(root: Path, ctx: str) -> None:
    mine_path = root / "02-inputs" / "cloth_cases.csv"
    mine = data_fingerprint(mine_path)
    live = sibling_sources(SIBLINGS)
    sources: list[tuple[str, dict, bool]] = []
    for order, p in live:
        fp = data_fingerprint(p)
        if fp is not None:
            sources.append((f"{order}/{p.name}", fp, True))
    for rec_ in EMBEDDED_SIBLINGS:
        sources.append((f"{rec_['order']}/{rec_['file']}（内置指纹）",
                        {"sha256": rec_["sha256"], "columns": rec_["columns"],
                         "values_hash": rec_.get("values_hash", {})}, False))
    n_embedded = len(EMBEDDED_SIBLINGS)
    if n_embedded == 0:
        rec("S5.b", ctx, False, "没有可比对的他单输入数据（既无现场目录也无内置指纹）")
        return
    problems = []
    same_cols = 0
    for label, fp, _live in sources:
        if fp["sha256"] == mine["sha256"]:
            problems.append(f"{label} 内容完全相同")
        for name, h in mine["values_hash"].items():
            for oname, oh in fp["values_hash"].items():
                if h == oh:
                    same_cols += 1
                    problems.append(f"{label} 的列 {oname} 与本单列 {name} 取值集合完全相同")
                elif name == oname and oname in fp["columns"] and bounds_equal(fp["columns"][oname], mine["columns"][name]):
                    problems.append(f"{label} 的同名列 {name} 取值范围相同")
    n_live = sum(1 for s in sources if s[2])
    n_cols = sum(len(fp["columns"]) for _l, fp, _x in sources)
    ok = not problems
    msg = (f"比对 {len(sources)} 个他单数据文件（内置指纹 {n_embedded}、现场 {n_live}），"
           f"共 {n_cols} 个数值列；内容摘要、取值集合、同名列上下界三项都不同的才算不重复，重复 {len(problems)} 处")
    if problems:
        msg += "：" + "；".join(problems[:3])
    rec("S5.b", ctx, ok, msg)


# ---------------------------------------------------------------- 浏览器检查

JS_TEXT_BOXES = """
() => {
  const out = {boxes: [], overlaps: [], w: innerWidth, h: innerHeight};
  const nodes = [];
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n;
  while ((n = walker.nextNode())) {
    if (!n.nodeValue.trim()) continue;
    const el = n.parentElement;
    if (!el || el.closest('[aria-hidden="true"],[data-bleed]')) continue;
    let op = 1, cur = el, hidden = false;
    while (cur && cur.nodeType === 1) {
      const cs = getComputedStyle(cur);
      if (cs.display === 'none' || cs.visibility !== 'visible') { hidden = true; break; }
      op *= parseFloat(cs.opacity);
      cur = cur.parentElement;
    }
    if (hidden || op < 0.55) continue;
    const range = document.createRange();
    range.selectNodeContents(n);
    const rects = Array.from(range.getClientRects()).filter(r => r.width > 0.5 && r.height > 0.5);
    const idx = nodes.length;
    nodes.push(el);
    for (const r of rects) out.boxes.push({x0: r.left, y0: r.top, x1: r.right, y1: r.bottom, text: n.nodeValue.trim().slice(0, 24), idx});
  }
  for (let a = 0; a < out.boxes.length; a++) for (let b = a + 1; b < out.boxes.length; b++) {
    const A = out.boxes[a], B = out.boxes[b];
    const iw = Math.max(0, Math.min(A.x1, B.x1) - Math.max(A.x0, B.x0));
    const ih = Math.max(0, Math.min(A.y1, B.y1) - Math.max(A.y0, B.y0));
    const inter = iw * ih;
    if (inter <= 0) continue;
    const ratio = inter / Math.min((A.x1 - A.x0) * (A.y1 - A.y0), (B.x1 - B.x0) * (B.y1 - B.y0));
    if (ratio > 0.32) {
      const ea = nodes[A.idx], eb = nodes[B.idx];
      out.overlaps.push({a: A.text, b: B.text, ratio: ratio, related: ea === eb || ea.contains(eb) || eb.contains(ea)});
    }
  }
  return out;
}
"""

JS_COLORS = """
() => {
  function effBg(el) {
    const stack = [];
    let cur = el;
    while (cur && cur.nodeType === 1) {
      const cs = getComputedStyle(cur);
      const m = cs.backgroundColor.match(/rgba?\\(([^)]+)\\)/);
      if (m) {
        const p = m[1].split(',').map(parseFloat);
        const a = p.length > 3 ? p[3] : 1;
        if (a > 0) { stack.push([p[0], p[1], p[2], a]); if (a >= 1) break; }
      }
      cur = cur.parentElement;
    }
    let rgb = [255, 255, 255];
    for (let i = stack.length - 1; i >= 0; i--) {
      const [r, g, b, a] = stack[i];
      rgb = [rgb[0] * (1 - a) + r * a, rgb[1] * (1 - a) + g * a, rgb[2] * (1 - a) + b * a];
    }
    return rgb;
  }
  const out = [];
  for (const el of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility !== 'visible') continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;
    const props = ['color', 'background-color', 'border-top-color', 'border-right-color', 'border-bottom-color', 'border-left-color', 'outline-color'];
    const colors = {};
    for (const p of props) colors[p] = cs.getPropertyValue(p);
    let text = '';
    for (const nd of el.childNodes) if (nd.nodeType === 3) text += nd.nodeValue.trim();
    const name = el.tagName.toLowerCase() + (el.id ? '#' + el.id : '') + (el.className && typeof el.className === 'string' ? '.' + el.className.split(' ')[0] : '');
    out.push({name, colors, text: text.slice(0, 20), fontSize: parseFloat(cs.fontSize), fontWeight: parseInt(cs.fontWeight, 10), bg: effBg(el)});
  }
  return out;
}
"""

JS_TIMING = """
() => {
  const bad = [], all = [];
  for (const el of document.querySelectorAll('body *')) {
    const cs = getComputedStyle(el);
    const name = el.tagName.toLowerCase() + (el.className && typeof el.className === 'string' ? '.' + el.className.split(' ')[0] : '');
    for (const [fn, dur] of [['transition-timing-function', 'transition-duration'], ['animation-timing-function', 'animation-duration']]) {
      const fns = cs.getPropertyValue(fn).split(',').map(s => s.trim());
      const durs = cs.getPropertyValue(dur).split(',').map(s => s.trim());
      fns.forEach((f, i) => {
        const d = durs[Math.min(i, durs.length - 1)];
        const ms = d.endsWith('ms') ? parseFloat(d) : parseFloat(d) * 1000;
        if (ms > 0) all.push({el: name, fn: f, ms});
        if (f === 'linear') bad.push({el: name, why: 'linear', ms});
        if (ms > 0 && (ms < 120 || ms > 280)) bad.push({el: name, why: 'duration', ms});
      });
    }
  }
  const anims = document.getAnimations().map(a => {
    const kf = a.effect.getKeyframes();
    return {easing: kf.map(k => k.easing).join(' | '), duration: a.effect.getComputedTiming().duration};
  });
  for (const a of anims) {
    if (a.easing.split(' | ').includes('linear')) bad.push({el: 'animation', why: 'linear', ms: a.duration});
    if (a.duration < 120 || a.duration > 280) bad.push({el: 'animation', why: 'duration', ms: a.duration});
  }
  return {bad, count: all.length, anims};
}
"""

JS_LAYOUT = """
() => {
  const r = (id) => { const b = document.getElementById(id).getBoundingClientRect(); return [b.left, b.top, b.right, b.bottom]; };
  return {canvas: r('stage'), readouts: r('readouts'), table: r('cases'), sw: document.documentElement.scrollWidth, sh: document.documentElement.scrollHeight, w: innerWidth, h: innerHeight};
}
"""

JS_TYPE = """
(sel) => {
  const el = document.querySelector(sel);
  const rg = document.createRange();
  rg.selectNodeContents(el);
  const b = rg.getBoundingClientRect();
  const cs = getComputedStyle(el);
  return {x: b.x, y: b.y, w: b.width, h: b.height, fs: cs.fontSize, fw: cs.fontWeight, lh: cs.lineHeight};
}
"""

# 慢帧：把每帧推迟 50 ms，用来实测自动降档（帧时间超过 30 ms 时自动档降一档）。
THROTTLE_JS = """
(() => {
  const raf = window.requestAnimationFrame.bind(window);
  window.requestAnimationFrame = (cb) => setTimeout(() => raf(() => cb(performance.now())), 50);
})();
"""


class Browser:
    def __init__(self, page, tag: str, base: str):
        self.page = page
        self.tag = tag
        self.base = base
        self.errors: list[str] = []
        self.requests: list[str] = []
        page.on("console", lambda m: self.errors.append(m.text) if m.type == "error" else None)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("request", lambda r: self.requests.append(r.url))

    def snap(self) -> dict:
        return self.page.evaluate("window.CLOTH.snapshot()")

    def dom(self) -> dict:
        return self.page.evaluate("""() => { const t = (id) => document.getElementById(id).textContent;
            return {fall: t('ro-fall'), sag: t('ro-sag'), contact: t('ro-contact'), strain: t('ro-strain'), tear: t('ro-tear'), status: t('status')}; }""")

    def wait_rest(self, timeout: int = REST_TIMEOUT) -> None:
        self.page.wait_for_function("window.CLOTH.snapshot().status === 'rest' && !window.CLOTH.snapshot().paused",
                                    polling=200, timeout=timeout)

    def canvas_png(self) -> bytes:
        return self.page.locator("#stage").screenshot()

    def canvas_size(self) -> tuple[float, float]:
        return self.page.evaluate("(() => { const b = document.getElementById('stage').getBoundingClientRect(); return [b.width, b.height]; })()")


def visual_checks(b: Browser) -> None:
    page, tag = b.page, b.tag
    lay = page.evaluate(JS_LAYOUT)
    c, r, t = lay["canvas"], lay["readouts"], lay["table"]
    rec("V1.a", tag, c[3] <= r[1] and not (c[2] > r[0] and r[2] > c[0] and c[3] > r[1] and r[3] > c[1]),
        f"画布 y {c[1]:.0f}–{c[3]:.0f}，读数区 y {r[1]:.0f}–{r[3]:.0f}")
    rec("V1.b", tag, lay["sw"] <= lay["w"], f"scrollWidth {lay['sw']}，视口宽 {lay['w']}")
    rec("V1.c", tag, t[0] >= 0 and t[1] >= 0 and t[2] <= lay["w"] and t[3] <= lay["h"],
        f"工况表 x {t[0]:.0f}–{t[2]:.0f}，y {t[1]:.0f}–{t[3]:.0f}，视口 {lay['w']}×{lay['h']}")

    tb = page.evaluate(JS_TEXT_BOXES)
    margins = [min(bx["x0"], bx["y0"], tb["w"] - bx["x1"], tb["h"] - bx["y1"]) for bx in tb["boxes"]]
    least = min(margins) if margins else 0.0
    rec("V2.a", tag, len(tb["boxes"]) >= 30 and least >= 14, f"文字框 {len(tb['boxes'])} 个，离视口四边最小 {least:.1f}px")
    bad = [o for o in tb["overlaps"] if not o["related"]]
    worst = max((o["ratio"] for o in tb["overlaps"] if not o["related"]), default=0.0)
    rec("V2.b", tag, not bad, f"重叠超过 32% 的非祖先–后代文字对 {len(bad)} 个，最大重叠 {worst * 100:.1f}%")

    png = page.screenshot()
    img = Image(png)
    mean, std = img.luma_stats()
    rec("V2.c", tag, std >= 4.5, f"页面截图 {img.w}×{img.h}，亮度均值 {mean:.1f}、标准差 {std:.2f}")

    small = img.downscale(320)
    n_bp = small.count(is_blue_purple)
    share = n_bp / (small.w * small.h)
    rec("V2.f", tag, share < 0.12, f"320×{small.h} 截图里蓝紫像素 {n_bp} 个，占 {share * 100:.2f}%")

    css = (ROOT / "03-reference" / "assets" / "style.css").read_text(encoding="utf-8")
    var_colors = set()
    for name, val in re.findall(r"(--[\w-]+)\s*:\s*([^;]+);", css):
        col = parse_color(val)
        if col is not None:
            var_colors.add((name, col))
    allowed = {c for _n, c in var_colors}
    els = page.evaluate(JS_COLORS)
    bad_color = []
    n_color = 0
    worst_contrast = (99.0, "")
    bad_contrast = []
    for el in els:
        for prop, val in el["colors"].items():
            col = parse_color(val)
            if col is None or col[3] == 0:
                continue
            n_color += 1
            if col not in allowed and saturation(col[:3]) > 0.12:
                bad_color.append(f"{el['name']} {prop}={val}")
        if el["text"]:
            fg = parse_color(el["colors"]["color"])
            ratio = contrast(fg[:3], tuple(el["bg"]))
            large = el["fontSize"] >= 24 or (el["fontSize"] >= 18.66 and el["fontWeight"] >= 700)
            need = 3.0 if large else 4.5
            if ratio < worst_contrast[0]:
                worst_contrast = (ratio, el["name"])
            if ratio < need:
                bad_contrast.append(f"{el['name']} {ratio:.2f}<{need}")
    n_text = sum(1 for e in els if e["text"])
    rec("V2.g", tag, len(els) >= 50 and not bad_color, f"可见元素 {len(els)} 个、颜色取值 {n_color} 个，声明的 CSS 变量色 {len(allowed)} 个，"
                                                      f"既非变量色又非低饱和中性色 {len(bad_color)} 个")
    rec("V2.h", tag, n_text >= 30 and not bad_contrast, f"带文字的元素 {n_text} 个，最低对比度 {worst_contrast[0]:.2f}:1（{worst_contrast[1]}），"
                                                       f"不达标 {len(bad_contrast)} 个")

    # V3.a / V3.c：版式规范的字号层级与渲染字高
    spec_rows = parse_type_spec()
    roles = [("页面标题", "h1[data-type=title]"), ("区块标题", "h2[data-type=section]"), ("正文", ".field label[data-type=body]"),
             ("辅助文字", ".ro-label[data-type=aux]"), ("读数数值", "#ro-fall")]
    bad_style = []
    meas = []
    for role, sel in roles:
        want = spec_rows.get(role)
        info = page.evaluate(JS_TYPE, sel)
        if want is None:
            bad_style.append(f"{role} 规范缺失")
            continue
        if (info["fs"] != f"{want['size']}px" or info["fw"] != str(want["weight"]) or info["lh"] != f"{want['lh']}px"):
            bad_style.append(f"{role} {info['fs']}/{info['fw']}/{info['lh']}")
        clip = {"x": max(0, info["x"] - 1), "y": max(0, info["y"] - 1), "width": info["w"] + 2, "height": info["h"] + 2}
        ink, _w, _h = ink_height(Image(page.screenshot(clip=clip)))
        meas.append((role, ink, want["ink"]))
    rec("V3.a", tag, not bad_style, "；".join(f"{role} {page.evaluate(JS_TYPE, sel)['fs']}/{page.evaluate(JS_TYPE, sel)['fw']}/{page.evaluate(JS_TYPE, sel)['lh']}" for role, sel in roles)
        + f"；不符 {len(bad_style)} 项")
    low = [m for m in meas if m[1] < 0.98 * m[2]]
    rec("V3.c", tag, not low, "；".join(f"{role} 实测 {ink}px / 规范 {want}px" for role, ink, want in meas))

    # V3.b：线宽、间距、圆角、强调色
    vals = page.evaluate("""() => {
      const g = (sel, prop) => getComputedStyle(document.querySelector(sel)).getPropertyValue(prop);
      return {
        cardBorder: g('.card', 'border-top-width'), cardRadius: g('.card', 'border-top-left-radius'),
        btnRadius: g('.btn', 'border-top-left-radius'), chipRadius: g('.chip', 'border-top-left-radius'),
        curBorder: g('tbody tr.current td:first-child', 'border-left-width'), curColor: g('tbody tr.current td:first-child', 'border-left-color'),
        btnBg: g('#btn-pause', 'background-color'), mainGap: g('.main', 'column-gap'), colGap: g('.stagecol', 'row-gap'),
        roGap: g('.readouts', 'column-gap'), pagePadT: g('.page', 'padding-top'), pagePadL: g('.page', 'padding-left'),
        pagePadR: g('.page', 'padding-right'), roPadL: g('.ro', 'padding-left'), fieldGap: g('.field', 'row-gap'),
        thBorder: g('#cases thead th', 'border-bottom-width'), tdBorder: g('#cases tbody td', 'border-bottom-width'),
        thPad: g('#cases thead th', 'padding-left'), tdPad: g('#cases tbody td', 'padding-left'),
        btnGap: g('.buttons', 'column-gap'), chipGap: g('.chips', 'column-gap')
      };
    }""")
    spec = parse_layout_spec()
    accent = parse_color(spec["accent"])
    checks = [
        ("卡片边框", vals["cardBorder"], f"{spec['line1']}px"),
        ("当前行左边线", vals["curBorder"], f"{spec['line2']}px"),
        ("卡片圆角", vals["cardRadius"], f"{spec['radius_card']}px"),
        ("按钮圆角", vals["btnRadius"], f"{spec['radius_ctl']}px"),
        ("标签圆角", vals["chipRadius"], f"{spec['radius_ctl']}px"),
        ("主栏间距", vals["mainGap"], f"{spec['space'][3]}px"),
        ("列内间距", vals["colGap"], f"{spec['space'][2]}px"),
        ("读数区间距", vals["roGap"], f"{spec['space'][2]}px"),
        ("页面上边距", vals["pagePadT"], f"{spec['space'][3]}px"),
        ("页面左边距", vals["pagePadL"], f"{spec['space'][3]}px"),
        ("页面右边距", vals["pagePadR"], f"{spec['space'][3]}px"),
        ("读数卡片内边距", vals["roPadL"], f"{spec['space'][2]}px"),
        ("字段行距", vals["fieldGap"], f"{spec['space'][0]}px"),
        ("表头分隔线", vals["thBorder"], f"{spec['line1']}px"),
        ("行分隔线", vals["tdBorder"], f"{spec['line1']}px"),
        ("表头单元格内边距", vals["thPad"], f"{spec['space'][1]}px"),
        ("行单元格内边距", vals["tdPad"], f"{spec['space'][1]}px"),
        ("按钮间距", vals["btnGap"], f"{spec['space'][1]}px"),
        ("标签间距", vals["chipGap"], f"{spec['space'][1]}px"),
    ]
    bad_b = [f"{n} {got}≠{want}" for n, got, want in checks if got != want]
    if parse_color(vals["btnBg"]) != accent:
        bad_b.append(f"主操作按钮底色 {vals['btnBg']}")
    if parse_color(vals["curColor"]) != accent:
        bad_b.append(f"当前行边线色 {vals['curColor']}")
    rec("V3.b", tag, not bad_b, f"线宽 {vals['cardBorder']}/{vals['curBorder']}/{vals['thBorder']}/{vals['tdBorder']}，圆角 {vals['cardRadius']}/{vals['btnRadius']}，"
                                f"间距 {vals['mainGap']}/{vals['colGap']}/{vals['roGap']}/{vals['fieldGap']}/{vals['thPad']}/{vals['btnGap']}/"
                                f"{vals['pagePadL']}/{vals['roPadL']}，强调色 {vals['btnBg']}；实测 {len(checks)} 项，不符 {len(bad_b)} 项")

    tm = page.evaluate(JS_TIMING)
    fns = sorted({a["easing"] for a in tm["anims"]})
    rec("V3.d", tag, not tm["bad"] and tm["count"] >= 2,
        f"非零时长的过渡/动画声明 {tm['count']} 条，运行中的动画 {len(tm['anims'])} 个（{', '.join(fns) or '无'}），违规 {len(tm['bad'])} 条")


def ink_height(img: Image) -> tuple[int, int, int]:
    cnt: dict[int, int] = {}
    lum_rows = []
    for y in range(img.h):
        row = img.rows[y]
        vals = [lum(row[x * img.nch], row[x * img.nch + 1], row[x * img.nch + 2]) for x in range(img.w)]
        lum_rows.append(vals)
        for v in vals:
            cnt[int(v)] = cnt.get(int(v), 0) + 1
    bg = max(cnt, key=cnt.get)
    rows = [y for y in range(img.h) if any(abs(v - bg) > 40 for v in lum_rows[y])]
    return ((rows[-1] - rows[0] + 1) if rows else 0), img.w, img.h


def parse_type_spec() -> dict:
    text = (ROOT / "01-brief" / "需求原文.md").read_text(encoding="utf-8")
    out = {}
    for line in text.split("\n"):
        m = re.match(r"^\| (页面标题|区块标题|正文|辅助文字|读数数值) \| (\d+)px \| (\d+) \| (\d+)px \| (\d+)px \|$", line)
        if m:
            out[m.group(1)] = {"size": int(m.group(2)), "weight": int(m.group(3)), "lh": int(m.group(4)), "ink": int(m.group(5))}
    return out


def parse_layout_spec() -> dict:
    text = (ROOT / "01-brief" / "需求原文.md").read_text(encoding="utf-8")
    sp = re.search(r"间距取 ([\d /]+) px", text)
    rc = re.search(r"圆角：卡片 (\d+)px，控件 (\d+)px", text)
    ac = re.search(r"强调色 (#[0-9A-Fa-f]{6})", text)
    ln = re.search(r"关键线条：(\d+)px .*?；(\d+)px ", text)
    return {
        "space": [int(x) for x in sp.group(1).split("/")] if sp else [],
        "radius_card": int(rc.group(1)) if rc else -1,
        "radius_ctl": int(rc.group(2)) if rc else -1,
        "accent": ac.group(1) if ac else "#000000",
        "line1": int(ln.group(1)) if ln else -1,
        "line2": int(ln.group(2)) if ln else -1,
    }


def compare_state(snap: dict, port: dict) -> tuple[bool, str]:
    diffs = []
    if snap["status"] != "rest" or port["status"] != "rest":
        diffs.append(f"状态 {snap['status']}/{port['status']}")
    if snap["step"] != port["steps"]:
        diffs.append(f"步数 {snap['step']}/{port['steps']}")
    if snap["contactCount"] != port["contact"]:
        diffs.append(f"接触 {snap['contactCount']}/{port['contact']}")
    if abs(snap["peakStrain"] - port["peak"]) > 1e-9:
        diffs.append(f"峰值 {snap['peakStrain']}/{port['peak']}")
    if abs(snap["strainNow"] - port["now"]) > 1e-9:
        diffs.append(f"当前应变 {snap['strainNow']}/{port['now']}")
    for key, pk in (("sag", "sag"), ("fallTime", "fall_time")):
        a, b_ = snap[key], port[pk]
        if (a is None) != (b_ is None) or (a is not None and abs(a - b_) > 1e-9):
            diffs.append(f"{key} {a}/{b_}")
    if snap["torn"] != port["torn"] or snap["brokenCount"] != port["broken"]:
        diffs.append(f"撕裂 {snap['torn']}/{port['torn']} 断裂 {snap['brokenCount']}/{port['broken']}")
    pmax = max(abs(a - b_) for a, b_ in zip(snap["positions"], port["pos"]))
    if pmax > 1e-9:
        diffs.append(f"位置最大差 {pmax:.2e}")
    msg = (f"步数 {snap['step']}，接触 {snap['contactCount']}，峰值 {snap['peakStrain']:.4f}，垂度 {fmt_sag(snap['sag'])} mm，"
           f"位置最大差 {pmax:.1e}，不一致 {len(diffs)} 项")
    return not diffs, msg


def dom_matches(dom: dict, port: dict) -> tuple[bool, str]:
    want = {"fall": fmt_fall(port["fall_time"]), "sag": fmt_sag(port["sag"]), "contact": str(port["contact"]),
            "strain": fmt_strain(port["peak"]), "tear": "撕裂" if port["torn"] else "未撕裂"}
    bad = [f"{k} 页面 {dom[k]!r} / 重算 {v!r}" for k, v in want.items() if dom[k] != v]
    return not bad, "；".join(f"{k} {dom[k]}" for k in want) + (f"；不一致 {len(bad)} 项" if bad else "；五项一致")


def contact_recount(snap: dict) -> int:
    R = snap["params"]["ballRadius"]
    if not R > 0:
        return 0
    pos = snap["positions"]
    n = 0
    for i in range(len(pos) // 3):
        x, y, z = pos[3 * i], pos[3 * i + 1], pos[3 * i + 2]
        if math.sqrt(x * x + y * y + z * z) <= R + CONTACT_TOL:
            n += 1
    return n


def min_dist(snap: dict) -> float:
    pos = snap["positions"]
    return min(math.sqrt(pos[3 * i] ** 2 + pos[3 * i + 1] ** 2 + pos[3 * i + 2] ** 2) for i in range(len(pos) // 3))


def cell_quads(snap: dict, cloth: Cloth, cam: dict) -> tuple[list[dict], list[dict]]:
    """返回 (绘制的单元, 开口的单元)，每个单元带四角像素坐标、深度与中心。"""
    pos = snap["positions"]
    nx, ny = snap["params"]["nx"], snap["params"]["ny"]
    dead = {b_["index"] for b_ in snap["broken"]}
    for s in dead:
        cloth.alive[s] = 0
    drawn, opened = [], []
    for j in range(ny - 1):
        for i in range(nx - 1):
            ids = [j * nx + i, j * nx + i + 1, (j + 1) * nx + i + 1, (j + 1) * nx + i]
            pts = [project(cam, pos[3 * a], pos[3 * a + 1], pos[3 * a + 2]) for a in ids]
            cx = sum(pos[3 * a] for a in ids) / 4
            cy = sum(pos[3 * a + 1] for a in ids) / 4
            cz = sum(pos[3 * a + 2] for a in ids) / 4
            cpx, cpy, cdepth = project(cam, cx, cy, cz)
            item = {"i": i, "j": j, "quad": [(p[0], p[1]) for p in pts], "depth": sum(p[2] for p in pts) / 4,
                    "center": (cx, cy, cz), "cpx": cpx, "cpy": cpy, "cdepth": cdepth}
            (opened if cloth.cell_open(i, j) else drawn).append(item)
    return drawn, opened


def occluded(drawn: list[dict], px: float, py: float, depth: float) -> bool:
    for q in drawn:
        if q["depth"] < depth - 1e-6 and quad_contains(px, py, q["quad"]):
            return True
    return False


def sample_cell(img: Image, drawn: list[dict], item: dict) -> tuple[float, float, float] | None:
    if occluded(drawn, item["cpx"], item["cpy"], item["cdepth"]):
        return None
    if not (2 <= item["cpx"] < img.w - 2 and 2 <= item["cpy"] < img.h - 2):
        return None
    return img.patch(item["cpx"], item["cpy"], 1)


def canvas_checks(b: Browser, snap: dict, port: dict) -> None:
    """默认工况静止时的画布像素检查：布面与球体像素、接触处阴影。"""
    tag = b.tag
    w, h = b.canvas_size()
    cam = camera(w, h)
    img = Image(b.canvas_png())
    n_cloth = img.count(lambda r, g, bl: is_cloth(r, g, bl))
    n_ball = img.count(lambda r, g, bl: lum(r, g, bl) < 70)
    rec("V2.d", tag, n_cloth >= 3000 and n_ball >= 300, f"画布 {img.w}×{img.h}：布面色像素 {n_cloth}，球体暗像素 {n_ball}")
    drawn, _opened = cell_quads(snap, port["cloth"], cam)
    contact_cells = [q for q in drawn if all(snap["contact"][a] for a in
                     (q["j"] * snap["params"]["nx"] + q["i"], q["j"] * snap["params"]["nx"] + q["i"] + 1,
                      (q["j"] + 1) * snap["params"]["nx"] + q["i"] + 1, (q["j"] + 1) * snap["params"]["nx"] + q["i"]))]
    free_cells = [q for q in drawn if not any(snap["contact"][a] for a in
                  (q["j"] * snap["params"]["nx"] + q["i"], q["j"] * snap["params"]["nx"] + q["i"] + 1,
                   (q["j"] + 1) * snap["params"]["nx"] + q["i"] + 1, (q["j"] + 1) * snap["params"]["nx"] + q["i"]))]
    got = {}
    for name, cells in (("接触", contact_cells), ("非接触", free_cells)):
        vals = []
        for q in sorted(cells, key=lambda q: q["cdepth"]):
            rgb = sample_cell(img, drawn, q)
            if rgb is not None:
                vals.append((lum(*rgb), q))
            if len(vals) >= 12:
                break
        got[name] = vals
    if got["接触"] and got["非接触"]:
        lc = sum(v for v, _ in got["接触"]) / len(got["接触"])
        lf = sum(v for v, _ in got["非接触"]) / len(got["非接触"])
        rec("V2.e", tag, lc + 6 <= lf, f"接触单元亮度均值 {lc:.1f}（{len(got['接触'])} 个），非接触单元 {lf:.1f}（{len(got['非接触'])} 个）")
    else:
        rec("V2.e", tag, False, f"取不到可采样单元：接触 {len(got['接触'])}、非接触 {len(got['非接触'])}")


def gap_check(b: Browser, snap: dict, port: dict) -> None:
    tag = b.tag
    w, h = b.canvas_size()
    cam = camera(w, h)
    img = Image(b.canvas_png())
    drawn, opened = cell_quads(snap, port["cloth"], cam)
    if not opened:
        rec("F4.d", tag, False, "没有开口单元")
        return
    gap = None
    for q in sorted(opened, key=lambda q: q["cdepth"]):
        rgb = sample_cell(img, drawn, q)
        if rgb is not None:
            gap = (rgb, q)
            break
    nx = snap["params"]["nx"]
    neighbors = []
    for q in drawn:
        if any(abs(q["i"] - o["i"]) + abs(q["j"] - o["j"]) == 1 for o in opened):
            neighbors.append(q)
    ctrl = None
    for q in sorted(neighbors, key=lambda q: q["cdepth"]):
        rgb = sample_cell(img, drawn, q)
        if rgb is not None:
            ctrl = (rgb, q)
            break
    if gap is None or ctrl is None:
        rec("F4.d", tag, False, f"开口单元 {len(opened)} 个，取不到可见样本（缺口 {gap is not None}，对照 {ctrl is not None}）")
        return
    gr, gq = gap
    cr, cq = ctrl
    ok = (not is_cloth(*gr)) and is_cloth(*cr)
    rec("F4.d", tag, ok, f"开口单元 {len(opened)} 个；缺口处单元 ({gq['i']},{gq['j']}) 取色 rgb({gr[0]:.0f},{gr[1]:.0f},{gr[2]:.0f})"
        f"{'是布面色' if is_cloth(*gr) else '不是布面色'}；相邻完好单元 ({cq['i']},{cq['j']}) 取色 rgb({cr[0]:.0f},{cr[1]:.0f},{cr[2]:.0f})"
        f"{'是布面色' if is_cloth(*cr) else '不是布面色'}")


def is_accent(r: int, g: int, b: int) -> bool:
    return abs(r - 14) <= 40 and abs(g - 116) <= 40 and abs(b - 144) <= 40


def is_bluish(r: int, g: int, b: int) -> bool:
    return b - r >= 40 and b >= 140


def is_sub(r: int, g: int, b: int) -> bool:
    return abs(r - 87) <= 12 and abs(g - 83) <= 12 and abs(b - 74) <= 12


def js_round(v: float) -> int:
    return math.floor(v + 0.5)


def dimension_check(b: Browser, snap: dict) -> None:
    """V2.i：垂度尺寸线在画面上对齐两个被测点，上下引线都存在，线宽 2px。量的是画布上的真实像素。"""
    tag = b.tag
    w, h = b.canvas_size()
    cam = camera(w, h)
    img = Image(b.canvas_png())
    pos = snap["positions"]
    att = snap["attached"]
    n = len(att)
    ys = [pos[3 * i + 1] for i in range(n) if att[i]]
    if not ys or snap["sag"] is None:
        rec("V2.i", tag, False, "没有附着的质点，量不到尺寸线")
        return
    ymin = min(ys)
    bot = None
    bi = -1
    low_all = None
    xmax = None
    for i in range(n):
        if not att[i]:
            continue
        p = project(cam, pos[3 * i], pos[3 * i + 1], pos[3 * i + 2])
        if xmax is None or p[0] > xmax:
            xmax = p[0]
        if low_all is None or p[1] > low_all:
            low_all = p[1]
        if pos[3 * i + 1] <= ymin + DIM_TOL and (bot is None or p[1] > bot[1]):
            bot = p
            bi = i
    if snap["params"]["mode"] == "ball":
        top = project(cam, 0.0, snap["supportTop"], 0.0)
    else:
        half_w = (snap["params"]["nx"] - 1) * snap["params"]["restLen"] / 2
        top = project(cam, half_w, snap["supportTop"], pos[3 * bi + 2])
    yt, yb = js_round(top[1]), js_round(bot[1])
    xd = min(max(xmax, top[0]) + DIM_OFFSET, w - 140)
    xi = js_round(xd)
    rows = [y for y in range(img.h) if any(is_accent(*img.rgb(x, y)) for x in (xi - 1, xi, xi + 1))]
    if not rows:
        rec("V2.i", tag, False, f"x={xi} 处没有量到尺寸线")
        return
    line_top, line_bot = min(rows), max(rows)

    def leader(y: int, x0: float) -> int:
        return sum(1 for x in range(js_round(x0) + 1, xi)
                   if 0 <= x < img.w and 0 <= y < img.h and is_sub(*img.rgb(x, y)))

    n_top = leader(yt, top[0])
    n_bot = leader(yb, bot[0])
    ym = (line_top + line_bot) // 2
    bg_l = img.rgb(xi - 6, ym)[0]
    bg_r = img.rgb(xi + 6, ym)[0]

    def cover(x: int) -> float:
        bg = bg_l if x < xd else bg_r
        return min(1.0, max(0.0, (bg - img.rgb(x, ym)[0]) / (bg - 14.0)))

    width = sum(cover(x) for x in range(xi - 3, xi + 4))
    dev_top = abs(line_top - yt)
    dev_bot = abs(line_bot - yb)
    dev_low = abs(line_bot - low_all)
    ok = dev_top <= 2 and dev_bot <= 2 and dev_low <= 8 and n_top >= 3 and n_bot >= 3 and 1.6 <= width <= 2.4
    rec("V2.i", tag, ok, f"尺寸线 x={xi}，上端 y={line_top}（支撑顶面参考点 {yt}，差 {dev_top}px），"
                       f"下端 y={line_bot}（最低质点 {yb}，差 {dev_bot}px；布面最低点投影 {low_all:.1f}，差 {dev_low:.1f}px），"
                       f"上引线 {n_top} 像素、下引线 {n_bot} 像素，线宽 {width:.1f}px")


def functional(b: Browser, port: dict) -> None:
    page, tag = b.page, b.tag
    base_png = None

    # ---- 默认工况
    b.wait_rest()
    snap = b.snap()
    dom = b.dom()
    base_png = b.canvas_png()
    title = page.evaluate("() => [document.title, document.querySelector('.chips').textContent]")
    ok_title = ("布料模拟" in title[0] and "Visual Coding 物理与工程仿真" in title[0] and "专家" in title[0]
                and "布料模拟" in title[1] and "Visual Coding 物理与工程仿真" in title[1] and "专家" in title[1])
    rec("S5.a", tag, ok_title, f"页面标题「{title[0]}」，标签「{' '.join(title[1].split())}」")

    canvas_checks(b, snap, port["C1"])
    dimension_check(b, snap)

    p1 = port["C1"]
    rec("F4.a", tag, (not snap["torn"]) and snap["brokenCount"] == 0 and snap["peakStrain"] < snap["params"]["tearStrain"],
        f"默认工况峰值 {snap['peakStrain']:.4f}，阈值 {snap['params']['tearStrain']:.2f}，断裂 {snap['brokenCount']} 根")

    exact = math.sqrt(2 * DROP / G)
    fall_dom = float(dom["fall"])
    err = abs(fall_dom - exact) / exact
    first_contact = snap["firstContactStep"] * DT
    rec("Q1.a", tag, err < 0.02 and snap["fallTime"] <= first_contact + 1e-12,
        f"DOM 读数 {dom['fall']} s，√(2h/g) = {exact:.4f} s，相对误差 {err * 100:.3f}%，首次接触 {first_contact:.4f} s")
    dq = abs(snap["fallTime"] - p1["fall_time"])
    rec("Q1.b", tag, dq <= 5e-5 and dom["fall"] == fmt_fall(p1["fall_time"]),
        f"接口 {snap['fallTime']:.6f} s，独立重算 {p1['fall_time']:.6f} s，相差 {dq:.1e} s")

    states = [("默认", snap)]
    md = min_dist(snap)
    rec("Q2.a", tag, md >= snap["params"]["ballRadius"] - 1e-3, f"默认：最小距离 {md:.6f} m ≥ R - 1e-3 = {snap['params']['ballRadius'] - 1e-3:.6f} m")
    rc = contact_recount(snap)
    rec("Q3.a", tag, rc == int(dom["contact"]) == snap["contactCount"], f"默认：按位置重数 {rc}，DOM 读数 {dom['contact']}，接口 {snap['contactCount']}")

    # F2.c：接口数值按读数规则格式化后与 DOM 一致，且能由位置重算
    fmt_ok = (fmt_fall(snap["fallTime"]) == dom["fall"] and fmt_sag(snap["sag"]) == dom["sag"]
              and str(snap["contactCount"]) == dom["contact"] and fmt_strain(snap["peakStrain"]) == dom["strain"]
              and ("撕裂" if snap["torn"] else "未撕裂") == dom["tear"])
    extra = page.evaluate("""() => ({cap: document.getElementById('ro-strain-cap').textContent,
        tearCap: document.getElementById('ro-tear-cap').textContent,
        label: document.getElementById('sag-label').textContent,
        hidden: document.getElementById('sag-label').hidden})""")
    want_status = "静止" + (" · 撕裂" if snap["torn"] else "") + \
        (f" · 脱落 {snap['detachedCount']} 点" if snap["detachedCount"] > 0 else "")
    text_ok = (dom["status"] == want_status and extra["cap"] == "阈值 " + fmt_strain(snap["params"]["tearStrain"]) + " %"
               and extra["tearCap"] == "断裂 " + str(snap["brokenCount"]) + " 根"
               and extra["label"] == "垂度 " + fmt_sag(snap["sag"]) + " mm" and not extra["hidden"])
    alive_now = recompute_strain_now(snap, p1["cloth"])
    pos_sag = recompute_sag(snap)
    ok = fmt_ok and text_ok and abs(alive_now - snap["strainNow"]) <= 1e-9 and (pos_sag is None) == (snap["sag"] is None) and \
        (pos_sag is None or abs(pos_sag - snap["sag"]) <= 1e-9) and rc == snap["contactCount"]
    rec("F2.c", tag, ok, f"接口格式化与 DOM {'一致' if fmt_ok else '不一致'}；状态栏「{dom['status']}」、阈值说明「{extra['cap']}」、"
                       f"断裂根数「{extra['tearCap']}」、垂度标签「{extra['label']}」与接口{'一致' if text_ok else '不一致'}；"
                       f"由位置重算的当前最大应变 {alive_now:.4f}（接口 {snap['strainNow']:.4f}）、"
                       f"垂度 {fmt_sag(pos_sag)} mm（接口 {fmt_sag(snap['sag'])} mm）、接触 {rc}")

    # F3：工况表
    rows = page.evaluate("""() => Array.from(document.querySelectorAll('#cases tbody tr')).map(tr => Array.from(tr.children).map(td => td.textContent))""")
    table = {r["id"]: r for r in snap["table"]}
    bad_rows = []
    for cells in rows:
        cid = cells[0]
        pr = port[cid]
        want = [cid, f"{pr['cloth'].nx}×{pr['cloth'].ny}", f"{pr['cloth'].k / 1000:.1f}", f"{pr['cloth'].R:.3f}",
                str(pr["contact"]), fmt_strain(pr["peak"]), fmt_sag(pr["sag"]), "撕裂" if pr["torn"] else "否"]
        if cells != want:
            bad_rows.append(f"{cid} 页面 {cells} / 重算 {want}")
    ok = len(rows) == 6 and not bad_rows and all(abs(table[c[0]]["peakStrain"] - port[c[0]]["peak"]) <= 1e-9 for c in rows)
    rec("F3.a", tag, ok, f"工况表 {len(rows)} 行，与独立重算不一致 {len(bad_rows)} 行"
        + ("：" + "；".join(bad_rows[:2]) if bad_rows else ""))
    strains = [float(c[5]) for c in rows]
    rec("F3.b", tag, strains == sorted(strains, reverse=True), f"行序应变 {' > '.join(c[5] for c in rows)}")
    flags_ok = all((c[7] == "撕裂") == (float(c[5]) / 100 > port[c[0]]["cloth"].tear) for c in rows)
    rec("F3.c", tag, flags_ok, "；".join(f"{c[0]} {c[5]}% / 阈值 {port[c[0]]['cloth'].tear * 100:.0f}% → {c[7]}" for c in rows))

    # ---- 跳段：点工况表 C2 行载入，再回默认工况
    cur_js = "() => { const r = document.querySelector('#cases tbody tr.current'); return r ? r.getAttribute('data-case') : null; }"
    page.click("tr[data-case='C2']")
    b.wait_rest()
    sc2 = b.snap()
    dc2 = b.dom()
    cur = page.evaluate(cur_js)
    ok_state, msg_state = compare_state(sc2, port["C2"])
    ok_dom, msg_dom = dom_matches(dc2, port["C2"])
    rec("F3.a", tag, ok_state and ok_dom and cur == "C2", f"点 C2 行后：{msg_state}；{msg_dom}；当前行标记 {cur}")
    page.click("tr[data-case='C1']")
    b.wait_rest()
    sb1 = b.snap()
    db1 = max(abs(a - c) for a, c in zip(sb1["positions"], snap["positions"]))
    cur1 = page.evaluate(cur_js)
    rec("F5.c", tag, b.dom() == dom and db1 <= 1e-12 and cur1 == "C1",
        f"跳到 C2 再回默认工况：读数{'相同' if b.dom() == dom else '不同'}、位置最大差 {db1:.1e}、当前行标记 {cur1}")

    # ---- F2.a 暂停
    page.evaluate("document.getElementById('btn-reset').click()")
    page.wait_for_function("window.CLOTH.snapshot().step >= 40", polling=50)
    page.evaluate("document.getElementById('btn-pause').click()")
    s1 = b.snap()
    label1 = page.evaluate("document.getElementById('btn-pause').textContent")
    shot1 = Image(b.canvas_png())
    page.wait_for_timeout(300)
    s2 = b.snap()
    shot2 = Image(b.canvas_png())
    same_px = shot1.rows == shot2.rows
    page.evaluate("document.getElementById('btn-pause').click()")
    label2 = page.evaluate("document.getElementById('btn-pause').textContent")
    page.wait_for_timeout(300)
    s_res = b.snap()
    resumed = s_res["step"] > s2["step"] and not s_res["paused"]
    rec("F2.a", tag, s1["paused"] and s2["paused"] and s1["step"] == s2["step"] and same_px and s1["status"] != "rest"
        and label1 == "继续" and label2 == "暂停" and resumed,
        f"暂停后 300 ms 内步数变化 {s2['step'] - s1['step']}，两次画布截图 {'逐像素相同' if same_px else '不同'}，按钮文字「{label1}」；"
        f"点继续后 300 ms 内步数{'增加' if resumed else '没有增加'}，按钮文字「{label2}」")

    # ---- F2.b 重置
    page.evaluate("document.getElementById('btn-reset').click(); document.getElementById('btn-pause').click();")
    s0 = b.snap()
    d0 = b.dom()
    y0 = snap["params"]["ballRadius"] + DROP
    flat = all(abs(s0["positions"][3 * i + 1] - y0) <= 1e-12 for i in range(len(s0["positions"]) // 3))
    page.evaluate("document.getElementById('btn-pause').click()")
    b.wait_rest()
    s3 = b.snap()
    d3 = max(abs(a - c) for a, c in zip(s3["positions"], snap["positions"]))
    init_ok = d0["fall"] == "—" and d0["sag"] == "—" and d0["status"] == "已暂停"
    rec("F2.b", tag, s0["step"] == 0 and s0["paused"] and flat and init_ok and d3 <= 1e-12 and s3["step"] == snap["step"] and b.dom() == dom,
        f"重置后步数 {s0['step']}、暂停态 {s0['paused']}、全部质点回到初始平面 {flat}；初始暂停态读数：下落用时「{d0['fall']}」、垂度「{d0['sag']}」、"
        f"状态「{d0['status']}」；再次静止后与首次静止位置最大差 {d3:.1e}，读数{'相同' if b.dom() == dom else '不同'}")

    # ---- F1.a 球半径 0.10
    page.focus("#radius")
    for _ in range(16):
        page.keyboard.press("ArrowLeft")
    b.wait_rest()
    sa = b.snap()
    da = b.dom()
    ok_state, msg_state = compare_state(sa, port["R010"])
    ok_dom, msg_dom = dom_matches(da, port["R010"])
    png_a = b.canvas_png()
    rec("F1.a", tag, abs(sa["params"]["ballRadius"] - 0.10) < 1e-12 and ok_state and ok_dom and png_a != base_png,
        f"球半径 {sa['params']['ballRadius']:.3f} m：{msg_state}；{msg_dom}；画布与默认工况{'不同' if png_a != base_png else '相同'}")

    # ---- F1.b 刚度上限
    page.focus("#stiffness")
    page.keyboard.press("End")
    b.wait_rest()
    sb = b.snap()
    db = b.dom()
    ok_state, msg_state = compare_state(sb, port["K64000"])
    ok_dom, msg_dom = dom_matches(db, port["K64000"])
    png_b = b.canvas_png()
    k500 = page.evaluate("CLOTH.sliderToStiffness(500)")
    t32000 = page.evaluate("CLOTH.stiffnessToSlider(32000)")
    log_ok = abs(k500 - 13900) <= 100 and 770 <= t32000 <= 778
    rec("F1.b", tag, abs(sb["params"]["stiffness"] - 64000) < 1e-9 and abs(sb["params"]["ballRadius"] - 0.10) < 1e-12
        and ok_state and ok_dom and png_b != png_a and log_ok,
        f"刚度 {sb['params']['stiffness']:.0f} N/m、球半径 {sb['params']['ballRadius']:.3f} m：{msg_state}；{msg_dom}；"
        f"画布与上一状态{'不同' if png_b != png_a else '相同'}；刻度映射 t=500 → {k500:.0f} N/m（线性刻度会是 33500），t(32 kN/m) = {t32000}")

    # ---- 小球 0.05（先回默认工况恢复刚度）
    page.click("tr[data-case='C1']")
    page.focus("#radius")
    for _ in range(26):
        page.keyboard.press("ArrowLeft")
    b.wait_rest()
    ss = b.snap()
    ds = b.dom()
    ok_state, msg_state = compare_state(ss, port["R005"])
    ok_dom, msg_dom = dom_matches(ds, port["R005"])
    rec("F1.a", tag, abs(ss["params"]["ballRadius"] - 0.05) < 1e-12 and ok_state and ok_dom,
        f"球半径 {ss['params']['ballRadius']:.3f} m：{msg_state}；{msg_dom}")
    mds = min_dist(ss)
    rec("Q2.a", tag, mds >= ss["params"]["ballRadius"] - 1e-3, f"小球 0.05 m：最小距离 {mds:.6f} m ≥ R - 1e-3 = {ss['params']['ballRadius'] - 1e-3:.6f} m")
    rcs = contact_recount(ss)
    rec("Q3.a", tag, rcs == int(ds["contact"]) == ss["contactCount"], f"小球 0.05 m：按位置重数 {rcs}，DOM 读数 {ds['contact']}，接口 {ss['contactCount']}")

    # ---- 球半径上限 0.20
    page.keyboard.press("End")
    b.wait_rest()
    sm = b.snap()
    dm = b.dom()
    ok_state, msg_state = compare_state(sm, port["R020"])
    ok_dom, msg_dom = dom_matches(dm, port["R020"])
    rec("F1.a", tag, abs(sm["params"]["ballRadius"] - 0.20) < 1e-12 and ok_state and ok_dom,
        f"球半径 {sm['params']['ballRadius']:.3f} m（上限）：{msg_state}；{msg_dom}")

    # ---- 小球边界 0.03：中心弹簧超限断开，整块布滑落
    page.focus("#radius")
    for _ in range(34):
        page.keyboard.press("ArrowLeft")
    b.wait_rest()
    s03 = b.snap()
    d03 = b.dom()
    ok_state, msg_state = compare_state(s03, port["R003"])
    rec("F4.c", tag, abs(s03["params"]["ballRadius"] - 0.03) < 1e-12 and s03["torn"] and s03["detachedCount"] > 0
        and "脱落" in d03["status"] and ok_state,
        f"球半径 {s03['params']['ballRadius']:.3f} m：撕裂 {s03['torn']}，脱落 {s03['detachedCount']} 点，状态「{d03['status']}」，"
        f"垂度读数 {d03['sag']}；{msg_state}")

    # ---- F4 刚度下限（默认球半径）
    page.click("tr[data-case='C1']")
    page.focus("#stiffness")
    page.keyboard.press("Home")
    b.wait_rest()
    sk = b.snap()
    dk = b.dom()
    thr = sk["params"]["tearStrain"]
    rec("F4.b", tag, abs(sk["params"]["ballRadius"] - 0.18) < 1e-12 and sk["peakStrain"] > thr and float(dk["strain"]) / 100 > thr,
        f"刚度 {sk['params']['stiffness']:.0f} N/m、球半径 {sk['params']['ballRadius']:.3f} m：峰值 {sk['peakStrain']:.4f}（读数 {dk['strain']}%）> 阈值 {thr:.2f}")
    brk = sk["broken"]
    span = f"{min(x['strain'] for x in brk):.3f}–{max(x['strain'] for x in brk):.3f}" if brk else "无"
    pc = port["K3000"]["cloth"]
    page_brk = sorted((x["index"], x["strain"]) for x in brk)
    port_brk = sorted((s, pc.break_strain[s]) for s in pc.broken)
    same_break = len(page_brk) == len(port_brk) and all(
        a[0] == b_[0] and abs(a[1] - b_[1]) <= 1e-9 for a, b_ in zip(page_brk, port_brk))
    ok = (len(brk) > 0 and all(x["strain"] > thr for x in brk) and dk["tear"] == "撕裂" and sk["torn"]
          and len(brk) == port["K3000"]["broken"] and sk["brokenCount"] == len(brk)
          and all(sk["alive"][x["index"]] == 0 for x in brk) and sk["alive"].count(0) == len(brk) and same_break)
    rec("F4.c", tag, ok, f"断开 {len(brk)} 根（独立重算 {port['K3000']['broken']} 根），断开时应变 {span}，"
                       f"断开的弹簧编号与独立重算{'一致' if same_break else '不一致'}，"
                       f"读数「{dk['tear']}」，状态「{dk['status']}」")
    gap_check(b, sk, port["K3000"])
    mdk = min_dist(sk)
    rec("Q2.a", tag, mdk >= sk["params"]["ballRadius"] - 1e-3, f"刚度下限：最小距离 {mdk:.6f} m ≥ R - 1e-3 = {sk['params']['ballRadius'] - 1e-3:.6f} m")
    rck = contact_recount(sk)
    rec("Q3.a", tag, rck == int(dk["contact"]) == sk["contactCount"], f"刚度下限：按位置重数 {rck}，DOM 读数 {dk['contact']}，接口 {sk['contactCount']}")

    # ---- F5 球半径为 0（先回默认工况恢复刚度）
    page.click("tr[data-case='C1']")
    page.focus("#radius")
    page.keyboard.press("Home")
    b.wait_rest()
    sz = b.snap()
    dz = b.dom()
    rc0 = contact_recount(sz)
    md0 = min_dist(sz)
    rec("F5.a", tag, sz["params"]["ballRadius"] == 0 and sz["params"]["mode"] == "clamp" and rc0 == 0 == sz["contactCount"] == int(dz["contact"]) and md0 >= -1e-3,
        f"球半径 {sz['params']['ballRadius']}：模式 {sz['params']['mode']}，按位置重数 {rc0}，读数 {dz['contact']}，最小距离 {md0:.4f} m")
    ok_state, msg_state = compare_state(sz, port["R0"])
    ok_dom, msg_dom = dom_matches(dz, port["R0"])
    w, h = b.canvas_size()
    cam = camera(w, h)
    img = Image(b.canvas_png())
    cx, cy, cz = project(cam, 0.0, 0.0, 0.0)
    rr = cam["scale"] * 0.05 / math.sqrt(sum(v * v for v in CAM_POS) - 0.05 * 0.05)
    dark = 0
    n = 0
    for yy in range(int(cy - rr), int(cy + rr) + 1):
        for xx in range(int(cx - rr), int(cx + rr) + 1):
            if (xx - cx) ** 2 + (yy - cy) ** 2 <= rr * rr and 0 <= xx < img.w and 0 <= yy < img.h:
                n += 1
                if lum(*img.rgb(xx, yy)) < 70:
                    dark += 1
    half_w = (sz["params"]["nx"] - 1) * sz["params"]["restLen"] / 2
    half_d = (sz["params"]["ny"] - 1) * sz["params"]["restLen"] / 2
    ca = project(cam, half_w, sz["supportTop"], half_d)
    cb = project(cam, half_w, sz["supportTop"], half_d + 0.03)
    cm = project(cam, half_w, sz["supportTop"], half_d + 0.015)  # 夹具伸出布边的那一段，不被布面盖住
    expect_run = 4 * math.hypot(cb[0] - ca[0], cb[1] - ca[1]) / abs(cb[0] - ca[0])
    xm, ym = js_round(cm[0]), js_round(cm[1])
    run_px = sum(1 for y in range(ym - 10, ym + 11) if 0 <= y < img.h and 0 <= xm < img.w and lum(*img.rgb(xm, y)) < 128)
    clamp_ok = abs(run_px - expect_run) <= 1.5
    rec("F5.b", tag, dz["fall"] == "—" and sz["fallTime"] is None and ok_state and ok_dom and dark == 0 and n > 100 and clamp_ok,
        f"下落用时「{dz['fall']}」；{msg_state}；{msg_dom}；原点处 0.05 m 投影圆内暗像素 {dark}/{n}；"
        f"夹具线竖向 {run_px}px（4px 线在该倾角下应为 {expect_run:.1f}px）")
    dimension_check(b, sz)

    # ---- F5.c 切档与返回
    page.click("tr[data-case='C1']")
    page.select_option("#tier", "2")
    b.wait_rest()
    st = b.snap()
    dt_ = b.dom()
    page.select_option("#tier", "auto")
    page.click("tr[data-case='C1']")
    b.wait_rest()
    sr = b.snap()
    dr = b.dom()
    d_tier = max(abs(a - c) for a, c in zip(st["positions"], snap["positions"]))
    d_back = max(abs(a - c) for a, c in zip(sr["positions"], snap["positions"]))
    rec("F5.c", tag, st["tier"] == 2 and dt_ == dom and d_tier <= 1e-12 and dr == dom and d_back <= 1e-12 and sr["tier"] == 0,
        f"低档（tier {st['tier']}）读数与默认{'相同' if dt_ == dom else '不同'}、位置最大差 {d_tier:.1e}；"
        f"返回默认工况后读数{'相同' if dr == dom else '不同'}、位置最大差 {d_back:.1e}、tier {sr['tier']}")


def recompute_strain_now(snap: dict, cloth: Cloth) -> float:
    pos = snap["positions"]
    dead = {x["index"] for x in snap["broken"]}
    best = 0.0
    for s in range(cloth.ns):
        if s in dead:
            continue
        a3, b3 = 3 * cloth.si[s], 3 * cloth.sj[s]
        dx = pos[b3] - pos[a3]
        dy = pos[b3 + 1] - pos[a3 + 1]
        dz = pos[b3 + 2] - pos[a3 + 2]
        ln = math.sqrt(dx * dx + dy * dy + dz * dz)
        st = (ln - cloth.sl[s]) / cloth.sl[s]
        if st > best:
            best = st
    return best


def recompute_sag(snap: dict):
    if snap["params"]["mode"] == "ball" and snap["firstContactStep"] is None:
        return None
    pos = snap["positions"]
    att = snap["attached"]
    ys = [pos[3 * i + 1] for i in range(len(att)) if att[i]]
    if not ys:
        return None
    return snap["supportTop"] - min(ys)


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):  # noqa: D401
        return


def start_server(directory: Path):
    handler = functools.partial(QuietHandler, directory=str(directory))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, srv.server_address[1]


def run_browser(root: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        for aid in BROWSER_AIDS:
            skip(aid, "浏览器", f"缺少 Playwright：{exc}")
        return
    rows = read_csv_rows(root / "02-inputs" / "cloth_cases.csv")
    base = {r["id"]: r for r in rows}
    c1 = base["C1"]
    port = {r["id"]: run_case(r) for r in rows}
    port["R010"] = run_case({**c1, "ball_radius": 0.10})
    port["K64000"] = run_case({**c1, "stiffness": 64000.0, "ball_radius": 0.10})
    port["K3000"] = run_case({**c1, "stiffness": 3000.0})
    port["R005"] = run_case({**c1, "ball_radius": 0.05})
    port["R020"] = run_case({**c1, "ball_radius": 0.20})
    port["R003"] = run_case({**c1, "ball_radius": 0.03})
    port["R0"] = run_case({**c1, "ball_radius": 0.0})

    ref = root / "03-reference"
    file_url = ref.as_uri() + "/index.html"
    srv, portno = start_server(ref)
    http_url = f"http://127.0.0.1:{portno}/index.html"
    try:
        with sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as exc:  # noqa: BLE001
                for aid in BROWSER_AIDS:
                    skip(aid, "浏览器", f"浏览器启动失败：{exc}")
                return
            plans = [
                ("file", file_url, VIEWPORTS[0], "full"),
                ("file", file_url, VIEWPORTS[1], "light"),
                ("http", http_url, VIEWPORTS[0], "full"),
                ("file", file_url, VIEWPORTS[0], "auto"),
            ]
            aborted = False
            for proto, url, vp, mode in plans:
                tag = f"{proto} {vp[0]}×{vp[1]}" + (" 慢帧" if mode == "auto" else "")
                if aborted:
                    for aid in BROWSER_AIDS:
                        rec(aid, tag, False, "前一个计划超时、页面没有进入静止，已跳过")
                    continue
                ctx = browser.new_context(viewport={"width": vp[0], "height": vp[1]}, device_scale_factor=1)
                page = ctx.new_page()
                if mode == "auto":
                    page.add_init_script(THROTTLE_JS)
                b = Browser(page, tag, url.rsplit("/", 1)[0] + "/")
                try:
                    page.goto(url)
                except Exception as exc:  # noqa: BLE001
                    for aid in BROWSER_AIDS:
                        skip(aid, tag, f"页面打不开：{exc}")
                    ctx.close()
                    continue
                try:
                    page.wait_for_function("window.CLOTH && window.CLOTH.snapshot && window.CLOTH.snapshot().status === 'rest'",
                                           polling=200, timeout=REST_TIMEOUT)
                except Exception as exc:  # noqa: BLE001
                    aborted = True
                    for aid in BROWSER_AIDS:
                        if aid in ("S2.c", "S2.d"):
                            continue
                        rec(aid, tag, False, f"页面打开后未进入静止：{str(exc)[:80]}；控制台 error {len(b.errors)} 条")
                    ext = [u for u in b.requests if not u.startswith(b.base) and not u.startswith("data:")]
                    rec("S2.c" if proto == "file" else "S2.d", tag, not b.errors and not ext,
                        f"控制台 error {len(b.errors)} 条，对外请求 {len(ext)} 个，本地请求 {len(b.requests)} 个")
                    ctx.close()
                    continue
                try:
                    if mode == "full":
                        visual_checks(b)
                        functional(b, port)
                    elif mode == "light":
                        visual_checks(b)
                        snap = b.snap()
                        dom = b.dom()
                        canvas_checks(b, snap, port["C1"])
                        dimension_check(b, snap)
                        p1 = port["C1"]
                        rec("F4.a", tag, (not snap["torn"]) and snap["brokenCount"] == 0 and snap["peakStrain"] < snap["params"]["tearStrain"],
                            f"默认工况峰值 {snap['peakStrain']:.4f}，阈值 {snap['params']['tearStrain']:.2f}，断裂 {snap['brokenCount']} 根")
                        exact = math.sqrt(2 * DROP / G)
                        err = abs(float(dom["fall"]) - exact) / exact
                        rec("Q1.a", tag, err < 0.02 and snap["fallTime"] <= snap["firstContactStep"] * DT + 1e-12,
                            f"DOM 读数 {dom['fall']} s，√(2h/g) = {exact:.4f} s，相对误差 {err * 100:.3f}%")
                        dq = abs(snap["fallTime"] - p1["fall_time"])
                        rec("Q1.b", tag, dq <= 5e-5 and dom["fall"] == fmt_fall(p1["fall_time"]),
                            f"接口 {snap['fallTime']:.6f} s，独立重算 {p1['fall_time']:.6f} s，相差 {dq:.1e} s")
                        md = min_dist(snap)
                        rec("Q2.a", tag, md >= snap["params"]["ballRadius"] - 1e-3, f"默认：最小距离 {md:.6f} m ≥ R - 1e-3")
                        rc = contact_recount(snap)
                        rec("Q3.a", tag, rc == int(dom["contact"]) == snap["contactCount"], f"默认：按位置重数 {rc}，DOM 读数 {dom['contact']}，接口 {snap['contactCount']}")
                    else:
                        snap = b.snap()
                        dom = b.dom()
                        ok_state, msg_state = compare_state(snap, port["C1"])
                        ok_dom, msg_dom = dom_matches(dom, port["C1"])
                        rec("F5.c", tag, snap["tierMode"] == "auto" and snap["tier"] == 2 and ok_state and ok_dom,
                            f"帧时间约 50 ms 时自动档降到 tier {snap['tier']}（模式 {snap['tierMode']}）：{msg_state}；{msg_dom}")
                except Exception as exc:  # noqa: BLE001
                    if "Timeout" in type(exc).__name__:
                        aborted = True
                    for aid in BROWSER_AIDS:
                        if aid in ("S2.c", "S2.d"):
                            continue
                        if not any(c == tag for c, _m, _s in RESULTS.get(aid, [])):
                            rec(aid, tag, False, f"场景中断：{type(exc).__name__}：{str(exc)[:100]}")
                ext = [u for u in b.requests if not u.startswith(b.base) and not u.startswith("data:")]
                aid = "S2.c" if proto == "file" else "S2.d"
                rec(aid, tag, not b.errors and not ext,
                    f"控制台 error {len(b.errors)} 条，对外请求 {len(ext)} 个，本地请求 {len(b.requests)} 个")
                ctx.close()
            browser.close()
    finally:
        srv.shutdown()


SHOT_STATES = ("01-initial-paused", "02-rest-default", "03-tear-stiffness-min", "04-degenerate-radius-zero")


def run_shots(root: Path, shots: Path) -> None:
    """截图留档：两个视口各 4 个状态，文件名 <宽>x<高>-<编号>-<状态>.png。只在 --shots 时运行，不产生断言。"""
    from playwright.sync_api import sync_playwright
    shots.mkdir(parents=True, exist_ok=True)
    url = (root / "03-reference").as_uri() + "/index.html"
    rest = "window.CLOTH.snapshot().status === 'rest' && !window.CLOTH.snapshot().paused"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for vp in VIEWPORTS:
            ctx = browser.new_context(viewport={"width": vp[0], "height": vp[1]}, device_scale_factor=1)
            page = ctx.new_page()
            page.goto(url)
            page.wait_for_function("window.CLOTH && window.CLOTH.snapshot")

            def snap(name: str) -> None:
                page.evaluate("() => { if (document.activeElement) document.activeElement.blur(); }")
                page.mouse.move(2, 2)
                page.wait_for_timeout(150)
                page.screenshot(path=str(shots / f"{vp[0]}x{vp[1]}-{name}.png"))

            page.evaluate("document.getElementById('btn-reset').click(); document.getElementById('btn-pause').click();")
            snap("01-initial-paused")
            page.evaluate("document.getElementById('btn-pause').click();")
            page.wait_for_function(rest, polling=200, timeout=REST_TIMEOUT)
            snap("02-rest-default")
            page.focus("#stiffness")
            page.keyboard.press("Home")
            page.wait_for_function(rest, polling=200, timeout=REST_TIMEOUT)
            snap("03-tear-stiffness-min")
            page.click("tr[data-case='C1']")
            page.focus("#radius")
            page.keyboard.press("Home")
            page.wait_for_function(rest, polling=200, timeout=REST_TIMEOUT)
            snap("04-degenerate-radius-zero")
            ctx.close()
        browser.close()
    print(f"截图留档：{shots} 下 {len(VIEWPORTS) * len(SHOT_STATES)} 张（{'、'.join(SHOT_STATES)}）")


# ---------------------------------------------------------------- 输出

def summarize() -> int:
    lines = []
    status_of: dict[str, str] = {}
    for aid, group, title in REGISTRY:
        entries = RESULTS.get(aid)
        if not entries:
            status_of[aid] = "SKIP"
            lines.append((group, aid, "SKIP", title, "未执行"))
            continue
        sts = [s for _c, _m, s in entries]
        if any(s is False for s in sts):
            st = "FAIL"
        elif any(s is None for s in sts):
            st = "SKIP"
        else:
            st = "PASS"
        status_of[aid] = st
        measured = " ｜ ".join(f"{c}：{m}" for c, m, _s in entries)
        lines.append((group, aid, st, title, measured))
    print("== 13690 自动判定 ==")
    last = None
    for group, aid, st, title, measured in lines:
        if group != last:
            print(f"\n[{GROUP_TITLE[group]}]")
            last = group
        print(f"{aid:6s} {st:4s} {title}  实测：{measured}")
    n_pass = sum(1 for v in status_of.values() if v == "PASS")
    n_fail = sum(1 for v in status_of.values() if v == "FAIL")
    n_skip = sum(1 for v in status_of.values() if v == "SKIP")
    groups = []
    for group in dict.fromkeys(g for _a, g, _t in REGISTRY):
        ids = [a for a, g, _t in REGISTRY if g == group]
        if any(status_of[a] == "FAIL" for a in ids):
            gs = "FAIL"
        elif any(status_of[a] == "SKIP" for a in ids):
            gs = "SKIP"
        else:
            gs = "PASS"
        groups.append(f"{group} {gs}")
    print("\n== 合计 ==")
    print("按判据：" + " ｜ ".join(groups))
    print(f"合计：{n_pass} 项 PASS，{n_fail} 项 FAIL，{n_skip} 项 SKIP")
    if n_fail:
        return 1
    if n_skip:
        return 2
    return 0


def main(argv: list[str]) -> int:
    global ROOT, SIBLINGS
    ap = argparse.ArgumentParser(description="13690 自动判定")
    ap.add_argument("--root", type=Path, default=None, help="task/ 目录（默认取脚本上一级）")
    ap.add_argument("--shots", type=Path, default=None, help="截图留档目录：两个视口各 4 张 <宽>x<高>-<编号>-<状态>.png")
    ap.add_argument("--json", type=Path, default=None, help="把逐条结果写成 JSON")
    ap.add_argument("--siblings", type=Path, default=None, help="本批各单交付目录的上一级（用于跨单输入比对）")
    args = ap.parse_args(argv)
    ROOT = (args.root or Path(__file__).resolve().parent.parent).resolve()
    if args.siblings is not None:
        SIBLINGS = args.siblings.resolve()
    else:
        SIBLINGS = None
    if args.shots is not None:
        args.shots.mkdir(parents=True, exist_ok=True)
    try:
        check_static(ROOT)
    except Exception as exc:  # noqa: BLE001
        for aid in STATIC_AIDS:
            if aid not in RESULTS:
                rec(aid, "静态", False, f"静态检查中断：{type(exc).__name__}：{str(exc)[:120]}")
    run_browser(ROOT)
    if args.shots is not None:
        try:
            run_shots(ROOT, args.shots)
        except Exception as exc:  # noqa: BLE001
            print(f"截图留档失败：{type(exc).__name__}：{exc}", file=sys.stderr)
    code = summarize()
    if args.json is not None:
        args.json.write_text(json.dumps({a: RESULTS.get(a) for a in AIDS}, ensure_ascii=False, indent=1), encoding="utf-8")
    return code


ROOT = Path(__file__).resolve().parent.parent
SIBLINGS: Path | None = None
STATIC_AIDS = {"S1.a", "S1.b", "S1.c", "S1.d", "S2.a", "S2.b", "S4.a", "S4.b", "S5.b"}
BROWSER_AIDS = [a for a in AIDS if a not in STATIC_AIDS]

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
