# organic-mechanism-draw

[![DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.25690739.svg)](https://doi.org/10.5281/zenodo.25690739)

[English](README.md) | [简体中文](README.zh-CN.md)

面向 AI Agent 与命令行工作流的有机反应机理及圆形催化循环绘图技能，基于 [t-0hmura/reaction-draw](https://github.com/t-0hmura/reaction-draw)（`v2.1.0+` / commit `bcd4b8cc3d`，Apache-2.0）与 **Octet Draw**（Apache-2.0）开发。

通过简写 JSON 配置即可生成同步的可编辑 **ChemDraw（`.cdxml`）**、矢量图（**`.svg`**）与高清位图（**`.png`**，默认 300 DPI），全程无需安装桌面版 ChemDraw。

## 开发基础与新增升级

本项目以 `t-0hmura/reaction-draw` 作为底层化学结构与反应布局引擎（在首次 `setup` 时自动拉取并打补丁），在此基础上新增了 **4 个独立模块** 和 **3 处底层补丁升级**：

### 新增模块
1. **圆形催化循环引擎（`scripts/cycle_draw.py`）**
   - 通过 `"layout": "cycle"` 自动触发，支持顺/逆时针圆环排布催化中间体，原生生成 ChemDraw 弧形主环 `<arrow>`、C¹ 相切进出 / U 型交换 / 弧线 / S 型支路箭头（`tangent_entry`、`tangent_exit`、`tangent_u`、`arc`、`s_curve`）、彩色分子 `<fragment>`、带框产物（`"box": true`）以及自动碰撞检查。
2. **简写机理语法编译器（`scripts/mech_compile.py`）**
   - 支持可复用的 SMILES 片段宏（`macros`）、全局基团缩写（`abbrevs`，自动绑定至 `[*:N]` 哑原子）、弯箭头简写（`base:11 -> sub:10`、`rad:1 -1> sub:2`、`ox:1-2 -> [ox:1, ox:4]`、`@bend`）与元组式反应箭头（`["S1", "S2", "-H2O"]`），自动展开为标准 format-2 JSON 并通过 `--check-input` 校验。
3. **弯箭头避障与电荷位置后处理（`scripts/charge_arrow_post.py`）**
   - 在底层渲染完成后执行几何避障优化：将单/双/三键平行线宽、原子标签和相邻箭头纳入间隙检测，约束箭头指向角度，必要时自动将重叠电荷移至空位，并同步更新 `.cdxml`、`.svg` 与 `.png`。
4. **统一 CLI 与自动重试审计流水线（`scripts/mech_cli.py`）**
   - 将 `setup`、`compile`、`render`、`audit`、`cycle`、`build` 整合为统一命令行工具，内置 `fast → thorough → full` 自动升级重试、单次超时保护（`--step-timeout`，默认 180 秒）、催化循环自动分流，并输出结构化审计报告 `audit.json`。

### 对上游引擎的 3 处补丁（`references/reaction_draw_upgrades.patch.txt`）
1. **4/5 元环与线性物种的规范对齐（`molecule_layout.py`、`layout.py`）**
   - 在原版 6 元环/碳链 30° 网格基础上，扩展支持四元环 0°/90° 正摆、五元环 0°/90° 边对称直立（优先并环桥键），以及共线线性物种（如炔烃、腈鎓离子）0° 水平摆放。
2. **跨物种同行基线对齐（`layout.py`）**
   - 当相邻步骤的 `species.id` 发生变化时，回退按共享原子编号（atom map）对齐水平基线，保持骨架高度一致。
3. **ChemDraw 左向基团缩写连接端修复（`octet/chemdraw_compat.py`）**
   - 同步翻转 `.cdxml` 中朝左连接的缩写文本顺序（`LabelDisplay="Right"`，如 `OMe` → `MeO`、`OEt` → `EtO`），确保在 ChemDraw 中打开时化学键连接在正确的原子端。

## 示例效果

### 多步离子型裂解反应（`examples/eschenmoser_tanabe.json`）
5 步转化、14 条弯箭头：

![Eschenmoser-Tanabe 裂解机理](assets/eschenmoser_tanabe.png)

### 圆形催化循环（`examples/suzuki_cycle.json`）
弧形主环箭头、相切进出/U 型支路箭头、彩色分子片段与带框产物：

![Suzuki-Miyaura 催化循环](assets/suzuki_cycle.png)

## 运行依赖

- **Python 3.10+** 与 **`git`**
- Python 包：**`rdkit`** 与 **`playwright`**（需安装 Chromium 浏览器）
- 可选：**`uv`**

## 快速开始

### 安装为 AI Agent Skill

**macOS / Linux：**
```bash
git clone https://github.com/m1racle-DgY/organic-mechanism-draw.git
cd organic-mechanism-draw
chmod +x install_mac_linux.sh
./install_mac_linux.sh          # 默认安装到 ~/.agents、~/.claude 与 ~/.gemini
# 也可仅安装到单个目录：./install_mac_linux.sh claude
```

**Windows (PowerShell)：**
```powershell
git clone https://github.com/m1racle-DgY/organic-mechanism-draw.git
cd organic-mechanism-draw
.\install_windows.ps1           # 或：.\install_windows.ps1 -Agent claude
```

### 命令行直接运行

```bash
# 1. 首次运行：克隆并自动为上游 reaction-draw 引擎打补丁
python3 organic-mechanism-draw/scripts/mech_cli.py setup --output ./setup_status.json

# 2. 绘制多步反应机理
python3 organic-mechanism-draw/scripts/mech_cli.py build \
  --input examples/eschenmoser_tanabe.json \
  --output ./out_eschenmoser \
  --dpi 300 \
  --step-timeout 180

# 3. 绘制圆形催化循环
python3 organic-mechanism-draw/scripts/mech_cli.py build \
  --input examples/suzuki_cycle.json \
  --output ./out_suzuki \
  --dpi 300
```

运行完成后会在 `--output` 目录输出 `figure.cdxml`、`figure.png`、`figure.svg` 与 `audit.json`。

## 仓库结构

```text
organic-mechanism-draw/
├── SKILL.md                                    # Agent 技能说明
├── references/
│   ├── spec_cheatsheet.md                      # 简写语法速查
│   └── reaction_draw_upgrades.patch.txt        # 上游规范对齐与 ChemDraw 兼容补丁
└── scripts/
    ├── mech_cli.py                             # 统一 CLI（setup / compile / render / audit / cycle / build）
    ├── mech_compile.py                         # 简写语法 -> format-2 JSON 编译器
    ├── charge_arrow_post.py                    # 弯箭头避障与电荷位置后处理
    └── cycle_draw.py                           # 圆形催化循环 CDXML/SVG/PNG 引擎
examples/
├── eschenmoser_tanabe.json                     # Eschenmoser-Tanabe 裂解示例
└── suzuki_cycle.json                           # Suzuki-Miyaura 催化循环示例
assets/
├── eschenmoser_tanabe.png
└── suzuki_cycle.png
```

## 开源协议与致谢

本项目采用 **Apache License 2.0** 协议开源，完整上游声明详见 `LICENSE` 与 `NOTICE`。

底层化学绘图引擎基于 [t-0hmura/reaction-draw](https://github.com/t-0hmura/reaction-draw)（Apache-2.0）与 **Octet Draw**（Apache-2.0）。
