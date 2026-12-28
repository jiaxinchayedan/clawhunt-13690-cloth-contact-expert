# 参考成品 · 布料落向球体的接触与悬垂

零构建、零外链的网页成品：一块方形布料从 0.2 m 高处落到固定球体上，接触处不穿透，静止后给出下落用时、最大垂度、接触质点数、最大拉伸应变与撕裂标记。球半径与弹簧刚度两个滑块任一改动都重算重画。

## 启动

- 双击 `index.html`；
- 或在 `task/` 目录下运行 `python -m http.server 4173 --directory 03-reference`，再打开 `http://localhost:4173/`。
- 或在仓库根目录下运行 `python -m http.server 4173 --directory task/03-reference`，再打开同一个地址。

不需要联网，也不需要安装任何前端依赖。

## 构建

没有构建步骤。唯一需要重新生成的是数据文件，在 `task/` 目录下运行（在仓库根目录下给路径加 `task/` 前缀，结果相同）：

    python tools/make_cloth_cases.py

它先写出 `02-inputs/cloth_cases.csv`，再从 CSV 读回写出 `03-reference/src/cloth-cases.js`。只改了 CSV 时用（CSV 路径依次按当前目录、`task/`、仓库根目录解析）：

    python tools/make_cloth_cases.py --from-csv 02-inputs/cloth_cases.csv

## 文件

| 文件 | 作用 |
|---|---|
| `index.html` | 页面结构与装配脚本：滑块、暂停与重置、画质档、首帧预热、逐帧循环 |
| `src/cloth-cases.js` | 六组工况，由脚本从 CSV 写出 |
| `src/cloth.js` | 质点—弹簧网格、固定步长推进、撕裂、静止判定、相机、网格绘制 |
| `src/contact.js` | 球面位置约束、摩擦、退化情形的夹具、球体与接触阴影绘制 |
| `src/readouts.js` | 读数区、工况表、取数接口 |
| `assets/style.css` | 版式与色板，全部取值来自 CSS 变量 |

## 操作

- 球半径滑块：0–0.20 m，步长 0.005 m。拖到 0 时没有球面，布料由两条夹具夹住，纯悬垂。
- 弹簧刚度滑块：3–64 kN/m，对数刻度。拖到下限 3 kN/m 时布料撕裂。
- 暂停 / 继续：冻结或恢复推进。重置：按当前参数从初始位置重算。
- 工况表：点某一行，把该工况载入滑块与画布。
- 画质档：自动 / 高 / 中 / 低。只改每帧推进的步数、画布底稿分辨率与网格绘制密度，读数与档位无关。

## 取数接口

`window.CLOTH.snapshot()` 返回当前状态：参数、步数、状态、五项读数、全部质点位置、接触标记、断裂弹簧列表与工况表结果。

## 判定

在 `task/` 目录下：

    python 04-rubric/check.py

在仓库根目录下：

    python task/04-rubric/check.py

两种写法结果相同。两个可选参数：

- `--siblings <交付目录>`：跨单比对除了内置指纹快照，再读现场各单的 `02-inputs` 数据文件一起比。
- `--shots <目录>`：为 1366×768 与 1440×900 两个视口各存 4 张关键状态截图，文件名 `<宽>x<高>-<编号>-<状态>.png`，编号与状态依次是 `01-initial-paused`、`02-rest-default`、`03-tear-stiffness-min`、`04-degenerate-radius-zero`。

## 已知限制

- 撕裂上限：单次运行最多断开 12 根弹簧，缺口因此留在布面上。
- 球半径很小时（例如 0.03 m），中心弹簧超限断开，整块布从球上滑落，状态栏标「脱落 n 点」。
- 不含自碰撞与风场；刚度取值是弹簧网格的玩具量级，不对应真实织物。
