# STEP 转工程图

<a href="docs/poster.png"><img align="right" src="docs/poster.png" width="268" alt="STEP 转工程图宣传图，沉孔座三维模型与 A-A 剖视示意"></a>

给 Codex 一份 `.step` 或 `.stp`，用 Open CASCADE 从实体几何投影，生成带尺寸的矢量 PDF、毫米 DXF、PNG 预览和核对记录。

```text
$step-engineering-drawings 把附件里的沉孔座.stp 转成 A3 零件图。
剖面穿过孔轴，标清孔径、深度和孔位，回读 PDF 和 DXF 核对尺寸。
```

默认按 GB/T 制图习惯使用第一角投影、毫米、横向 A3 和自动比例。可用其他支持 Skill 的模型，也可直接运行 Python 脚本。[GPT-6.3 Astra 工作方法](astra.md)给出了从选视向、看局部到回查三维几何的步骤。

[快速安装](#安装与试跑) · [查看技能入口](SKILL.md) · [制图规范速查](references/制图规范速查.md) · [下载宣传图](docs/poster.png)

<br clear="right">

## 从模型到图纸

下方两张图由随仓库提供的模型直接生成。点击预览打开矢量 PDF。

| 四孔安装板 | 沉孔座与 A-A 剖视 |
| --- | --- |
| [![四孔安装板工程图](examples/安装板/DR-01.png)](examples/安装板/DR-01.pdf) | [![沉孔座工程图](examples/沉孔座/DR-02.png)](examples/沉孔座/DR-02.pdf) |
| [STEP](examples/安装板/安装板.step) · [PDF](examples/安装板/DR-01.pdf) · [DXF](examples/安装板/DR-01.dxf) · [核对记录](examples/安装板/核对.json) | [STP](examples/沉孔座/沉孔座.stp) · [PDF](examples/沉孔座/DR-02.pdf) · [DXF](examples/沉孔座/DR-02.dxf) · [核对记录](examples/沉孔座/核对.json) |

例如沉孔座，通孔直径 12 mm，沉孔直径 24 mm，深 6 mm。打开核对记录，可以逐项比较源几何、PDF 和 DXF 回量值，再看 A-A 剖视的台肩朝向。

## 安装与试跑

在 macOS 或 Linux 上准备 Git 和 uv。下例用于首次安装，已有同名技能时请先确认要使用的副本。其他环境见[运行说明](runbook.md)。

```sh
SKILL="$HOME/.codex/skills/step-engineering-drawings"
VENV="$HOME/.local/share/step-engineering-drawings/venv"
PY="$VENV/bin/python"
git clone https://github.com/PatientPython/step-engineering-drawings.git "$SKILL"
test -x "$PY" || uv venv --python 3.12 "$VENV"
uv pip install --python "$PY" -r "$SKILL/scripts/requirements.txt"
```

在新会话中附上模型，用上面的提示词调用。也可在同一终端运行以下命令，单独验证几何和出图环境。

```sh
WORK=$(mktemp -d)
"$PY" -B "$SKILL/scripts/draw_step.py" "$SKILL/examples/沉孔座/沉孔座.stp" "$WORK/图纸" --code DR-02
"$PY" -B "$SKILL/scripts/audit_deliverables.py" "$WORK/图纸" --csv "$WORK/复核.csv"
echo "$WORK/图纸"
```

输出目录需要是新目录。图中中文字体可用 `DRAW_FANGSONG` 指定，DXF 在接收端也要检查字体映射。跨平台使用前请确认 Python 环境有匹配的 CAD 内核二进制包。

## 哪些内容需要继续审图

- **板件与轴套**　脚本能为简单矩形板、规则直孔组、单个正面两级圆柱沉孔、简单轴套等生成针对性标注。核对孔组基准、孔深方向和遮挡。
- **复杂零件**　先出投影视图，再由模型或工程师按功能补剖视、局部和尺寸。可用 `--section`、`--detail` 和 `--manual`。见[按件深化](runbook.md)。
- **装配体**　先检查各根的坐标关系与装配层级，再补件号、明细、配合和安装尺寸。实例表需按实际装配关系整理。
- **制造信息**　材料、公差、粗糙度、热处理等需有设计依据。文件审计可检查图幅、文件配对、文字等项目，制造放行仍需工程审核。见[制图与布局](standards-and-layout.md)和[审图清单](review-and-qa.md)。

## 离线规范选编

[速查表](references/制图规范速查.md)和[页码索引](references/来源与页码.csv)覆盖 31 项标准，按图幅与图签、投影与剖视、尺寸与公差、装配与连接件分为四组。公开仓库不分发标准扫描页。可按编号在[全国标准信息公共服务平台](https://std.samr.gov.cn/)核对版本。

出图无需下载规范。若已有可合法使用、与索引中 31 个 SHA-256 一致的 PDF，可在安装后执行下列可选命令。把示例路径换成自己的目录，可同时传入多个文件或目录。

```sh
"$PY" -B "$SKILL/scripts/build_references.py" "/path/to/standards"
```

工具只读取本地文件，生成四册共 172 页，默认存入 `references/`，支持 `--out` 指定其他位置。缺页、文件指纹不匹配或目标已存在时停止。不同扫描版本建议按标准号和条号直接查阅。

## 字体来源

随附的 osifont 来自 [osifont 上游](https://github.com/hikikomori82/osifont/tree/2e9aa86a8a09b044e08c00f5a4a2505dc3ca9f6e)。[字体源文件](assets/source/osifont.sfd)、[字体许可与例外](assets/osifont-NOTICE.txt)和[许可全文](assets/GPL-3.0.txt)随仓库提供。这些许可文件针对该字体。
