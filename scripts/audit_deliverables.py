#!/usr/bin/env python3
"""通用工程图交付目录自动化审计脚本（PDF + DXF + 字体 + 视口 + 文本重叠 + 合订本）。

运行 python audit_deliverables.py <单张PDF或单版目录>
"""

import argparse
import csv
import hashlib
from pathlib import Path, PureWindowsPath
import ezdxf
import numpy as np
import pymupdf as fitz

# 标准 ISO A0-A3 纸幅（宽 × 高，mm）
ISO_FORMATS = {
    "A0": (1189.0, 841.0),
    "A1": (841.0, 594.0),
    "A2": (594.0, 420.0),
    "A3": (420.0, 297.0),
}

def match_paper_size(width_mm: float, height_mm: float, atol: float = 0.05):
    """@brief 匹配标准横向或纵向 ISO 图幅。
    @param width_mm 页面宽度（mm）。
    @param height_mm 页面高度（mm）。
    @param atol 允许的毫米容差。
    @return (图幅名, 标准宽, 标准高)；未匹配时返回 None。
    """
    dims = np.array([width_mm, height_mm], dtype=float)
    for name, (w, h) in ISO_FORMATS.items():
        if np.allclose(dims, (w, h), atol=atol, rtol=0):
            return name, w, h
        if np.allclose(dims, (h, w), atol=atol, rtol=0):
            return name, h, w
    return None


def overlap_pairs(page, shrink_pt=1.0):
    """@brief 先筛行框，再按文字绘制边界排除行内空白、上下偏差和行距造成的误报。
    @return 行框候选数及仍相交的文字对。只筛查不同文本行，不检查穿线。
    """
    log = page.get_bboxlog()  # MuPDF 文字绘制框各边含 1 pt 扩边
    glyphs = {}  # 按字符原点关联绘制框，无法关联时保留原始框
    for span in page.get_texttrace():
        kind, bounds = log[span["seqno"]][:2]
        if kind == "fill-text" and len(span["chars"]) == 1:
            glyphs[span["chars"][0][2]] = fitz.Rect(bounds) + (1, 1, -1, -1)

    lines = []  # 每行的候选范围及非空字符
    hits = []  # 待目检的位置，坐标为 PDF 点
    candidates = 0  # 原始行框相交数
    for block in page.get_text("rawdict", flags=fitz.TEXTFLAGS_RAWDICT & ~fitz.TEXT_PRESERVE_IMAGES)["blocks"]:
        for line in block.get("lines", []):
            chars = [c for s in line["spans"] for c in s["chars"] if c["c"].strip()]  # 逐字落图
            if not chars:
                continue
            rect = fitz.Rect(line["bbox"]) + (shrink_pt, shrink_pt, -shrink_pt, -shrink_pt)
            for prev, others in lines:
                if not rect.intersects(prev):
                    continue
                candidates += 1
                for c in chars:
                    ink = glyphs.get(c["origin"], fitz.Rect(c["bbox"]))  # 当前字的绘制框
                    for d in others:
                        if ink.intersects(glyphs.get(d["origin"], fitz.Rect(d["bbox"]))):
                            hits.append((c["c"], d["c"], c["origin"]))
                            break
                    else:
                        continue
                    break
            lines.append((rect, chars))
    return candidates, hits


def count_text_overlaps(page, shrink_pt: float = 1.0) -> int:
    """@brief 保留旧核验脚本使用的接口，返回复筛后相交的行对数。"""
    return len(overlap_pairs(page, shrink_pt)[1])


def audit_single_sheet(pdf_path: Path, dxf_path: Path, forbidden_terms: list[str], check_overlap: bool,
                       *, page_number=None, key=None, required=()):
    """@brief 检查单张或指定的合页文件页码（从 1 起），兼容既有四参数调用。
    @return (记录行字典, 失败问题列表)。
    """
    issues = []  # 文件问题
    key = key or pdf_path.stem.split(" ")[0]  # 图号，合页可单独指定
    page_index = (page_number or 1) - 1  # PDF 内部从零计页

    # 阶段 1：审计 PDF 纸幅、字体、矢量图元、禁用词与文本重叠
    with fitz.open(pdf_path) as doc:
        if page_number is None and len(doc) != 1:
            issues.append(f"PDF 页数为 {len(doc)}（应为 1）")
        page = doc[page_index]
        w_mm = page.rect.width * 25.4 / 72.0
        h_mm = page.rect.height * 25.4 / 72.0
        matched = match_paper_size(w_mm, h_mm)
        if matched is None:
            issues.append(f"非标准图幅: {w_mm:.2f}×{h_mm:.2f} mm")
            size_name, exp_w, exp_h = "CUSTOM", w_mm, h_mm
        else:
            size_name, exp_w, exp_h = matched

        fonts = page.get_fonts()
        # 只检查实际出字的字体，忽略绘图库自动登记但未使用的默认字体。
        used = {span["font"] for span in page.get_texttrace() if span["chars"]}
        embedded = {f[3].split("+")[-1] for f in fonts if doc.extract_font(f[0])[3]}
        missing_fonts = sorted(used - embedded)
        if not used:
            issues.append("未检出可读字形")
        if missing_fonts:
            issues.append(f"缺少嵌入字体: {missing_fonts}")

        raw_text = "".join(page.get_text().split())
        if key not in raw_text:
            issues.append(f"PDF 文本层未检测到图号 {key}")
        for term in required:
            if term not in raw_text:
                issues.append(f"PDF 缺少指定文字 {term}")
        if not any(kind.endswith("-path") for kind, _ in page.get_bboxlog()):
            issues.append("PDF 未检测到矢量绘图路径")

        hit_forbidden = [t for t in forbidden_terms if t and t.lower() in raw_text.lower()]
        if hit_forbidden:
            issues.append(f"检测到内部过程词: {hit_forbidden}")

        pdf_img_count = len(page.get_images())
        candidates, hits = overlap_pairs(page) if check_overlap else ("跳过", [])  # 仅作相交筛查
        overlap_count = len(hits)
        if hits:
            for first, second, (x, y) in hits[:5]:
                issues.append(f"文字框待核 {first}/{second} 左上原点 ({x*25.4/72:.2f}, {y*25.4/72:.2f}) mm")

    # 阶段 2：审计同名 DXF 单位、audit 完整性、1:1 图纸空间视口与外部位图引用
    dxf_entities = 0
    dxf_errors = -1
    dxf_fixes = -1
    dxf_img_count = 0
    dxf_sha = ""
    if not dxf_path.is_file():
        issues.append(f"缺少同名 DXF: {dxf_path}")
    else:
        dxf_doc = ezdxf.readfile(dxf_path)
        auditor = dxf_doc.audit()
        dxf_errors = len(auditor.errors)
        dxf_fixes = len(auditor.fixes)
        dxf_entities = len(dxf_doc.modelspace())
        # 本写入器按同一顺序绘制字符。文字数量相同仍可能换了尺寸或版次。
        dxf_text = "".join("".join(t.dxf.text.split()) for t in dxf_doc.modelspace().query("TEXT"))
        if dxf_text != raw_text:
            issues.append("PDF 和 DXF 模型空间 TEXT 去空白后的字符序列不一致")
        if dxf_doc.units != 4:
            issues.append(f"DXF $INSUNITS={dxf_doc.units}（应为 4/mm）")
        if dxf_errors or dxf_fixes:
            issues.append(f"DXF audit 非零: errors={dxf_errors}, fixes={dxf_fixes}")

        layout = dxf_doc.layout()
        vps = [v for v in layout.query("VIEWPORT") if v.dxf.id != 1]
        if len(vps) != 1:
            issues.append(f"整张打印布局应有一个非默认视口，实际 {len(vps)} 个")
        else:
            vp = vps[0]
            center = [exp_w / 2, exp_h / 2]  # 原点在图纸左下角
            if (vp.dxf.status <= 0 or not np.allclose([list(vp.dxf.center)[:2],
                    list(vp.dxf.view_center_point)[:2]], [center, center], rtol=0, atol=0.1)
                    or vp.dxf.view_twist_angle != 0):
                issues.append("DXF 视口未开启、偏心或旋转")
            if layout.dxf.plot_paper_units != 1:
                issues.append("DXF 图纸空间纸张单位非 mm")
            if (layout.dxf.scale_numerator != layout.dxf.scale_denominator
                    or layout.dxf.scale_denominator <= 0 or layout.dxf.plot_rotation != 0):
                issues.append("DXF 布局打印比例非 1:1 或打印方向旋转")
            if not np.allclose([layout.dxf.paper_width, layout.dxf.paper_height], [exp_w, exp_h], atol=0.1, rtol=0):
                issues.append(f"DXF 纸幅 {layout.dxf.paper_width}×{layout.dxf.paper_height} 与 PDF {exp_w}×{exp_h} 不一致")
            if not np.allclose([vp.dxf.width, vp.dxf.height, vp.dxf.view_height], [exp_w, exp_h, exp_h], atol=0.1, rtol=0):
                issues.append("DXF 视口尺寸与 1:1 图幅不匹配")

        img_refs = list(dxf_doc.modelspace().query("IMAGE"))
        dxf_img_count = len(img_refs)
        for ref in img_refs:
            name = ref.image_def.dxf.filename  # 保留跨系统的相对路径
            if Path(name).is_absolute() or PureWindowsPath(name).anchor:
                issues.append(f"DXF 使用非相对图片路径: {name}")
            rel_img = dxf_path.parent / name.replace(chr(92), "/")
            if not rel_img.is_file():
                issues.append(f"DXF 外部图像引用丢失: {ref.image_def.dxf.filename}")
        if dxf_img_count != pdf_img_count:
            issues.append(f"图像数不一致: PDF={pdf_img_count}, DXF={dxf_img_count}")
        dxf_sha = hashlib.sha256(dxf_path.read_bytes()).hexdigest()

    row = {
        "图号": key,
        "文件": pdf_path.stem,
        "源页": page_index + 1,
        "DXF": dxf_path.name,
        "行框初筛数": candidates,
        "图幅": size_name,
        "图宽/mm": round(w_mm, 2),
        "图高/mm": round(h_mm, 2),
        "DXF实体数": dxf_entities,
        "DXF审计错误": dxf_errors,
        "DXF审计修复": dxf_fixes,
        "所用字体嵌入": "是" if not missing_fonts else "否",
        "文本重叠数": overlap_count if check_overlap else "跳过",
        "外部图片引用数": dxf_img_count,
        "PDF_SHA256": hashlib.sha256(pdf_path.read_bytes()).hexdigest(),
        "DXF_SHA256": dxf_sha,
        "状态": "PASS" if not issues else "; ".join(issues),
    }
    return row, issues


def measure_dimensions(pdf, dxf, dimensions, scale):
    """@brief 回读本工具输出的实心箭尖。按纸面位置找回两端，再分别换算并与源长度比较。"""
    with fitz.open(pdf) as doc:
        page = doc[0]
        # 本绘制器的每个填充三角形均以箭尖为第一个点。
        tips = [path["items"][0][1] for path in page.get_drawings() if path["type"]=="f"
                and len(path["items"])==2 and path["items"][0][0]=="l"]
        pdf_tips = [[p.x*25.4/72,(page.rect.height-p.y)*25.4/72] for p in tips]
        text = "".join(page.get_text().split())
    model = ezdxf.readfile(dxf).modelspace()
    cad_tips = [tuple(e.dxf.vtx0)[:2] for e in model.query("SOLID")]
    errors = []
    # 全图箭头同序产生，连同剖切箭头与孔引线一起验证，线性尺寸另对源位置。
    if len(pdf_tips)!=len(cad_tips):
        errors.append("PDF 与 DXF 实心箭头数量不同")
    elif cad_tips:
        delta = np.linalg.norm(np.asarray(pdf_tips)-np.asarray(cad_tips),axis=1)
        for i in np.flatnonzero(delta>.002):
            errors.append(f"PDF 与 DXF 第 {i+1} 个箭尖相差 {delta[i]:.4f} mm")
    for dim in dimensions:
        label = dim["标注"]
        if label not in text:
            errors.append(f"标注文字未读回 {label}")
        for name,points in (("PDF",pdf_tips),("DXF",cad_tips)):
            if not points:
                errors.append(f"{name} 缺少尺寸箭头")
                break
            delta = np.linalg.norm(np.asarray(points)[None,:,:]-np.asarray(dim["箭尖mm"])[:,None,:],axis=2)
            indices = delta.argmin(axis=1)
            if delta.min(axis=1).max()>.002 or indices[0]==indices[1]:
                errors.append(f"{name} 尺寸 {label} 箭尖缺失或位置不符")
                continue
            a,b = np.asarray(points)[indices]
            value = float(np.linalg.norm(a-b)/scale)
            dim[name+"回量mm"] = round(value,7)
            if abs(value-dim["源值mm"])*scale>.002:
                errors.append(f"{name} 尺寸 {label} 两箭尖间距不符")
    return errors


def page_pairs(pdf, dxf):
    """@brief 单页取同名 DXF，多页用 -01、-02，合页编号从图号末尾剥离纸幅。"""
    with fitz.open(pdf) as doc:
        pages = len(doc)  # 来源页数
    key = pdf.stem.split(" ")[0]  # 图签编号
    if pages == 1:
        return [(pdf, 1, dxf, key)]
    if key.rsplit("-", 1)[-1] in ISO_FORMATS:
        key = key.rsplit("-", 1)[0]
    return [(pdf, i, dxf.with_name(f"{dxf.stem}-{i:02d}.dxf"), key) for i in range(1, pages + 1)]


def collect(target, inserts, book):
    """@brief 显式组合单张、分目录图册和沿用页，不递归混读历史版本或附页。"""
    if target.is_file():
        source = next((p for p in target.parents if p.name == "02_PDF"), None)
        sibling = target if source is None else source.parent / "03_DXF" / target.relative_to(source)
        return page_pairs(target, sibling.with_suffix(".dxf")), set()
    nested = (target / "02_PDF").is_dir()  # 图册与单张平铺目录分开
    source = target / "02_PDF" if nested else target
    dest = target / "03_DXF" if nested else target
    pdfs = sorted(source.rglob("*.pdf") if nested else source.glob("*.pdf"))
    pdfs = [pdf for pdf in pdfs if book is None or pdf.resolve() != book.resolve()]  # 平铺目录也可包含合订本
    if not pdfs:
        raise ValueError(f"没有找到图纸 PDF: {source}")
    pairs = []  # 按最终页次排列
    for pdf in pdfs:
        pairs.extend(page_pairs(pdf, dest / pdf.relative_to(source).with_suffix(".dxf")))
    previous_end = 0  # 各组插页用最终页码，不得相互覆盖
    for spec in inserts:
        number, name = spec.split("=", 1)  # 插入点是最终页码
        pos = int(number) - 1
        path = target / name  # 沿用 PDF 与配套 DXF 同目录
        if not previous_end <= pos <= len(pairs) or any(p[0].resolve() == path.resolve() for p in pairs):
            raise ValueError(f"沿用页次越界或重复: {spec}")
        additions = page_pairs(path, path.with_suffix(".dxf"))  # 沿用的分张映射
        pairs[pos:pos] = additions
        previous_end = pos + len(additions)
    dxfs = set(dest.rglob("*.dxf") if nested else dest.glob("*.dxf"))
    return pairs, dxfs.difference(p[2] for p in pairs)


def check_booklet(book, pairs):
    """@brief 核对每张书签指向、图号、页幅、文本与渲染，不以页数相等代替校验。"""
    issues = []  # 逐页错误
    with fitz.open(book) as doc:
        toc = doc.get_toc()  # 每页一书签
        if len(doc) != len(pairs) or len(toc) != len(pairs):
            issues.append(f"图目 {len(pairs)} 页，合订 {len(doc)} 页，书签 {len(toc)} 个")
        for i, (pdf, page, _, key) in enumerate(pairs[:len(doc)]):
            if i >= len(toc) or toc[i][2] != i + 1 or key not in toc[i][1]:
                issues.append(f"第 {i+1} 页书签目标或图号不符，应为 {key}")
            with fitz.open(pdf) as source:
                a, b = source[page-1], doc[i]  # 按源文件逐张回读
                if (a.rect != b.rect or a.get_text() != b.get_text()
                        or a.get_pixmap(dpi=144, colorspace=fitz.csGRAY).digest
                        != b.get_pixmap(dpi=144, colorspace=fitz.csGRAY).digest):
                    issues.append(f"第 {i+1} 页与 {pdf.name} 第 {page} 页不一致")
        print(f"合订 {book.name} | 页数={len(doc)} 书签={len(toc)} SHA256={hashlib.sha256(book.read_bytes()).hexdigest()}")
    return issues


def profile_loops(path):
    """@brief 对平面 LINE / ARC 原大轮廓，检查每端唯一配对及闭环数。"""
    from scipy.spatial import cKDTree

    doc = ezdxf.readfile(path)  # 原大轮廓没有打印视口要求
    audit = doc.audit()
    if doc.units != 4 or audit.errors or audit.fixes:
        raise ValueError("毫米单位或 DXF 完整性不符")
    ends = []  # 按每段的起、终点成对入列
    for entity in doc.modelspace():
        if entity.dxftype() == "LINE":
            ends.extend((entity.dxf.start, entity.dxf.end))
        elif entity.dxftype() == "ARC":
            ends.extend((entity.start_point, entity.end_point))
        else:
            raise ValueError(f"不支持的原大轮廓图元 {entity.dxftype()}")
    if not ends:
        raise ValueError("原大轮廓为空")
    points = np.asarray([tuple(pt) for pt in ends])  # 世界坐标毫米
    near = cKDTree(points).query_ball_point(points, 1e-6)  # 导出端点拼接容差，不是零件公差
    if any(len(indices) != 2 for indices in near):
        raise ValueError("轮廓有断口或多重端点")
    jump = [sum(pair) - i for i, pair in enumerate(near)]  # 端点的唯一邻接端
    unseen = set(range(len(ends) // 2))  # 未遍历的边
    loops = 0  # 独立环数
    while unseen:
        start = cur = 2 * next(iter(unseen))
        while cur // 2 in unseen:
            unseen.remove(cur // 2)
            cur = jump[cur ^ 1]
        if cur != start:
            raise ValueError("端点遍历未回到起点")
        loops += 1
    return loops


def check_manifest(target, manifest):
    """@brief 按交付清单逐文件比对，避免附件缺失或整套错版仍通过页数检查。"""
    with manifest.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not {"相对路径", "字节数", "SHA256"}.issubset(reader.fieldnames or []):
            raise ValueError("清单须含相对路径、字节数、SHA256 三列")
        rows = list(reader)  # 清单自身不参与哈希
    expected = {row["相对路径"]: row for row in rows}
    if not expected or len(expected) != len(rows):
        raise ValueError("交付清单为空或有重复路径")
    actual = {p.relative_to(target).as_posix(): p for p in target.rglob("*")
              if p.is_file() and p != manifest}  # 只读取目标目录内实际枚举到的文件
    issues = [f"清单缺件 {k}" for k in sorted(expected.keys() - actual.keys())]
    issues.extend(f"清单外文件 {k}" for k in sorted(actual.keys() - expected.keys()))
    for name in sorted(actual.keys() & expected.keys()):
        path, row = actual[name], expected[name]
        if path.is_symlink() or path.stat().st_size != int(row["字节数"]):
            issues.append(f"清单字节数不符或为符号链接 {name}")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != row["SHA256"].lower():
            issues.append(f"清单 SHA256 不符 {name}")
    print(f"交付清单 {len(expected)} 项，实有 {len(actual)} 项，差异 {len(issues)} 项（不含清单自身）")
    return issues


def main():
    """@brief 只读核验一个版本，报告未配对的图纸和指定的合订本异常。"""
    parser = argparse.ArgumentParser(description="回读单张 PDF、分张 DXF 或一版图册")
    parser.add_argument("deliver_dir", type=Path, help="PDF 文件、平铺目录或含 02_PDF 和 03_DXF 的目录")
    parser.add_argument("--booklet", help="相对图册根的合订 PDF，指定时必须存在")
    parser.add_argument("--insert", action="append", default=[], metavar="页码=路径", help="按升序插入沿用 PDF，路径相对图册根")
    parser.add_argument("--profiles", help="图纸以外的原大 DXF 文件名通配符，仅 LINE、ARC")
    parser.add_argument("--manifest", help="交付文件校验 CSV，相对目标目录，清单本身除外")
    parser.add_argument("--require-text", action="append", default=[], help="指定每张都应有的无空格文字，可重复")
    parser.add_argument("--forbidden", default="", help="逗号分隔的过程词")
    parser.add_argument("--no-overlap", action="store_true", help="跳过异行文字框检查，报告中标明")
    parser.add_argument("--csv", type=Path, help="按页导出文件检查结果，其他检查见标准输出和退出码")
    args = parser.parse_args()
    target = args.deliver_dir  # 单文件或单版目录
    if target.is_file() and (args.insert or args.booklet or args.profiles or args.manifest):
        parser.error("插页、原大轮廓、交付清单和合订检查请传图册目录")
    if args.manifest and args.csv and args.csv.resolve().is_relative_to(target.resolve()):
        parser.error("核对清单时请将新 CSV 写在受检目录之外")
    book = target / args.booklet if args.booklet else None
    pairs, extra = collect(target, args.insert, book)
    forbidden = [t.strip() for t in args.forbidden.split(",") if t.strip()]
    rows, errors = [], []  # 单页记录与全任务问题
    for i, (pdf, number, dxf, code) in enumerate(pairs, 1):
        row, issues = audit_single_sheet(pdf, dxf, forbidden, not args.no_overlap,
                                         page_number=number, key=code, required=args.require_text)
        rows.append(row)
        print(f"[{i}] {code} 第{number}张 {row['图幅']} DXF={row['DXF实体数']} "
              f"行框={row['行框初筛数']} 复筛={row['文本重叠数']} {row['状态']}")
        errors.extend(f"{pdf.name} 第{number}张 {msg}" for msg in issues)
    profiles = [p for p in sorted(extra) if args.profiles and p.match(args.profiles)]  # 显式区分原大轮廓
    if args.profiles and not profiles:
        errors.append(f"未匹配到指定原大轮廓 {args.profiles}")
    for path in sorted(extra.difference(profiles)):
        errors.append(f"未配对的 DXF: {path}")
    for path in profiles:
        try:
            print(f"原大 {path.name} | 闭环={profile_loops(path)} SHA256={hashlib.sha256(path.read_bytes()).hexdigest()}")
        except ValueError as exc:
            errors.append(f"{path.name} {exc}")
    if book and book.is_file():
        errors.extend(check_booklet(book, pairs))
    elif args.booklet:
        errors.append(f"缺少指定合订本 {book}")
    elif target.is_dir():
        print("未检查合订本，请用 --booklet 指定")
    if args.manifest:
        errors.extend(check_manifest(target, target / args.manifest))
    if args.csv:
        if args.csv.suffix.lower() != ".csv":
            parser.error("核验表扩展名须为 .csv")
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    for error in errors:
        print(f"[FAIL] {error}")
    print(f"{'FAIL' if errors else 'PASS'} | 文件检查 {len(rows)} 张，原大轮廓 {len(profiles)} 份，问题 {len(errors)} 项")
    raise SystemExit(int(bool(errors)))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, ezdxf.DXFError, fitz.FileDataError) as exc:
        raise SystemExit(f"核验中止: {exc}") from exc
