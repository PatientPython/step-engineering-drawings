# 运行、按件深化与回读

## 一次配置

`SKILL` 指向当前技能根目录，包含 `scripts`、`assets` 和 `references`。脚本不依赖启动目录。以下为 macOS 和 Linux 的用户级安装示例，已具备兼容依赖时直接复用。使用 Windows 时可用 Python 3.12 的 `python -m venv` 建环境，解释器在 `Scripts/python.exe`，按同一依赖文件安装。

```sh
SKILL="$HOME/.codex/skills/step-engineering-drawings"
VENV="$HOME/.local/share/step-engineering-drawings/venv"
PY="$VENV/bin/python"
test -x "$PY" || uv venv --python 3.12 "$VENV"
uv pip install --python "$PY" -r "$SKILL/scripts/requirements.txt"
"$PY" -B "$SKILL/scripts/draw_step.py" --help
```

没有 uv 时用 `python3.12 -m venv "$VENV"` 和 `"$PY" -m pip install -r "$SKILL/scripts/requirements.txt"`。内核使用 cadquery-ocp-novtk 8 的绑定，7 系列集合接口不同。若系统没有匹配的二进制包，先换受支持的 Python 环境。不要把虚拟环境、缓存、输入文件或客户图框装入技能。

随附 osifont.ttf 及其[许可信息](assets/osifont-NOTICE.txt)。可设 `DRAW_OSIFONT` 和 `DRAW_FANGSONG` 指向有权使用的 TrueType 字体。中文依次选显式字体、本机可用仿宋、PyMuPDF 内置中文替代字体。替代会记在核对记录中，字体不符时先解决再定稿。PDF 嵌入所用字形，DXF 按字体文件名引用，接收端须核映射。不要把本机专有字体随包复制。

## 执行

按本次文件设置 `INPUT` 和独立的 `WORK`。下列命令按需选用，不必逐个运行。指定输出目录必须尚不存在。不指定时生成同名加“图纸”的目录，重跑追加流水号。文件名过长时默认图名使用临时图号，交付前填写简洁、明确的图名。

```sh
"$PY" -B "$SKILL/scripts/inspect_step.py" "$INPUT" --depth 2 --cylinders --csv "$WORK/源几何.csv"
"$PY" -B "$SKILL/scripts/draw_step.py" "$INPUT" "$WORK/初版"
"$PY" -B "$SKILL/scripts/draw_step.py" "$INPUT" "$WORK/另选视向" --front=-Y --right=X --size A2 --ratio 1:2 --code DR-01 --title 支承座
"$PY" -B "$SKILL/scripts/audit_deliverables.py" "$WORK/初版" --csv "$WORK/文件复核.csv"
```

| 选项 | 含义与边界 |
|---|---|
| `--front`、`--right` | 带正负号的 X/Y/Z 正交轴，前者朝观察者，后者朝纸面右侧。负号用等号传值。任意倾斜功能面先构造局部基或用 API 重投 |
| `--size`、`--ratio` | 横向 A3 至 A0。未给比例时试排常用标准比例，不对整张图做后缩放。默认预留标注通道，长引线和小特征还需看图 |
| `--root 2` | 只画第 2 自由根。从 1 起算，装配树子件序号不能用作根号。多根默认保持输入位置，不猜散件的装配关系 |
| `--section 24` | 从主视下缘沿纸面上向量量取模型 24 mm，保留下侧，从上往下看，全剖替换俯视。只用于单件解析投影。检查是否真正过轴，截线闭合与后方轮廓是否完整 |
| `--proof`、`--poly` | 前者只出可见线，兼容入口为 proof_sheet.py。后者用网格消隐，省略隐藏线。均限选向和初排 |
| `--code`、`--title`、`--material` | 图号默认取输入指纹简码，显式图号用字母、数字、点、下划线和连字符。材料缺省留空。正式图框按实际交付要求补全 |
| `--detail 文件.json` | 在当前图追加模型测点标注。加 `--manual` 可自行安排全部尺寸，避免自动尺寸和功能尺寸重复 |

`核对.json` 包含源指纹、长度单位、所选根、实体数、拓扑、圆柱面、各视图基向量和原点、补标内容、文件核对与需复查项。多实体另有 `装配实例.csv`，逐级列出装配路径、定义名、实体数和全局包络。按实际装配层级核对明细，不将父子行相加。源坐标经内核换算为毫米。变换、单位和实例路径在出图前用一处已知尺寸核准。自动识别用面型、完整圆周、轴向区间和体积作筛选，输出仍须看实际截面。

## 用三维点补标

取本件坐标，按下例格式生成 JSON 数组。示例是假想的支座，需改成当前模型的实测点。视图名必须与记录一致，剖视取 `A-A`。文件记录在本件输出旁。每次修改 JSON 后同源重出两种格式。

```json
[
  {"view":"主视","type":"x","points":[[20,40,32],[40,40,32]],"offset":9},
  {"view":"主视","type":"y","points":[[20,20,32],[20,40,32]],"offset":-8},
  {"view":"主视","type":"center","points":[[27,30,32],[33,30,32]]},
  {"view":"主视","type":"leader","points":[[40,40,32]],"offset":[19,10],"text":"A","width":9}
]
```

- `points` 均为模型空间三维毫米点。自动投影后落图，按 `x` 或 `y` 取两点在纸面对应方向上的真实投影长度。偏移为**纸面毫米**，横尺寸正偏移向上，纵尺寸正偏移向右，基于两点靠该侧的一点起量。可加 `"reference":true`。仅在两端确为相对母线且垂直于轴线时加 `"prefix":"⌀"`。
- `center` 两点给中心线的起止。`leader` 从目标点向纸面偏移向量指定的折点引出箭头，水平段长为 `width`。`note` 用一个测点、二维偏移和 `text` 定位文字。引线不验证可见性，尤其要回查装配遮挡。
- `--manual` 替换自动标注，剖视保留剖切代号与箭头，自行补绘中心线。角度、弧长、形位框、局部放大及复杂剖切可以直接在任务目录编写小脚本，先将技能的 scripts 目录加入 Python 模块搜索路径。复用 [geometry.py](scripts/geometry.py) 的投影与剖切和 [sheet.py](scripts/sheet.py) 的双格式图元，避免修改已安装的技能。

## 输出检查

- 出图器在保存后重新打开 PDF 和 DXF。先按绘制顺序比对两种格式的实心箭尖位置，包括剖切和引线。再用两端实心箭头坐标分别回量线性尺寸，在记录中输出 `PDF回量mm`、`DXF回量mm`。纸面匹配误差限 0.002 mm 是写出一致性检查。引线目标身份、测点选取、三维基准、注法与未标特征仍需核实。若文件检查失败，保留输出和原因，改正后重出。
- DXF 模型空间为整张纸的毫米图元，布局为 1:1 图纸视口。尺寸和曲线由可编辑图元组成，未保存关联式 CAD 尺寸约束。制造用原大轮廓需另从指定面导出原生曲线。
- 文件审计支持按文件名图号配对的单页 PDF、同名 DXF，或平铺目录。也支持 `02_PDF/` 与 `03_DXF/` 同结构分目录，多页配 `-01.dxf`、`-02.dxf`。默认单页逐张检查。合订给 `--booklet 合订.pdf`，沿用页用 `--insert '最终页码=相对路径'`。检查每页图号、书签、文本与渲染。
- `--require-text` 指定文字，`--forbidden` 指定逗号分隔的禁用词。指定 `--manifest` 时按相对路径、字节数、SHA256 核目录。原大平面 LINE/ARC 闭环检查用 `--profiles` 给文件名通配符。核验表写在受检目录外。外部 CAD 的文字块、字体、布局和插图可能不同，按[复核方法](review-and-qa.md)判断。
