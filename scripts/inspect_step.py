#!/usr/bin/env python3
"""通用 STEP 模型回读与几何取证脚本。

运行 python inspect_step.py <STEP文件或目录>
"""

import argparse
import csv
import hashlib
from pathlib import Path
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepBndLib import BRepBndLib
from OCP.Bnd import Bnd_Box
from OCP.GeomAbs import GeomAbs_Cone, GeomAbs_Cylinder
from OCP.IFSelect import IFSelect_RetDone
from OCP.OCP.collections import Sequence_TDF_Label as TDF_LabelSequence, Sequence_TCollection_AsciiString as Strings
from OCP.STEPCAFControl import STEPCAFControl_Reader
from OCP.TCollection import TCollection_ExtendedString as ES
from OCP.TDF import TDF_Label
from OCP.TDataStd import TDataStd_Name
from OCP.TDocStd import TDocStd_Document
from OCP.TopAbs import TopAbs_FACE, TopAbs_SOLID
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS
from OCP.XCAFDoc import XCAFDoc_DocumentTool as DT
from OCP.XCAFDoc import XCAFDoc_ShapeTool as ST


def label_name(label):
    """@brief 读取 XCAF 标签的具名属性。
    @param label OCP TDF_Label 对象。
    @return 标签名称字符串；无名称属性时返回空串。
    """
    attr = TDataStd_Name()
    return attr.Get().ToExtString() if label.FindAttribute(TDataStd_Name.GetID_s(), attr) else ""


def read_step(path: Path, units=None):
    """@brief 使用 XCAF 读取 STEP 文件并返回根标签与几何。
    @param path STEP 文件路径。
    @return (doc, shape_tool, root_labels) 三元组。
    """
    doc = TDocStd_Document(ES("XmlXCAF"))
    shape_tool = DT.ShapeTool_s(doc.Main())
    reader = STEPCAFControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise RuntimeError(f"无法打开 STEP 文件 {path}")
    if units is not None:
        lengths = Strings()  # 文件中各形状表示的长度单位
        reader.Reader().FileUnits(lengths, Strings(), Strings())
        units.extend(lengths.Value(i).ToCString() for i in range(1, lengths.Length()+1))
    if not reader.Transfer(doc):
        raise RuntimeError(f"无法读取 STEP 文件: {path}")
    seq = TDF_LabelSequence()
    shape_tool.GetFreeShapes(seq)
    roots = [seq.Value(i) for i in range(1, seq.Length() + 1)]
    if not roots:
        raise ValueError(f"没有可读取的自由根形状: {path}")
    return doc, shape_tool, roots


def iter_children(label):
    """@brief 遍历装配体标签的直接子组件。
    @param label 装配体 TDF_Label。
    @return 依次产出 (序号, 相对位姿, 引用标签, 实例名)。
    """
    seq = TDF_LabelSequence()
    ST.GetComponents_s(label, seq)
    for i in range(1, seq.Length() + 1):
        comp = seq.Value(i)
        ref = TDF_Label()
        if not ST.GetReferredShape_s(comp, ref):
            raise ValueError(f"无法解析 {label_name(label)} 的第 {i} 个子项")
        yield i, ST.GetLocation_s(comp), ref, label_name(comp)


def exact_bounds(shape):
    """@brief 计算几何体的精确三维轴对齐包络框（mm）。
    @param shape OCP TopoDS_Shape。
    @return shape=(2, 3) 的 [min, max] 坐标数组；空几何返回 None。
    """
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, box, False, False)
    if box.IsVoid():
        return None
    return np.array([box.CornerMin().Coord(), box.CornerMax().Coord()], dtype=float)


def count_solids(shape) -> int:
    """@brief 统计几何体中包含的实体（TopAbs_SOLID）数量。"""
    exp = TopExp_Explorer(shape, TopAbs_SOLID)
    total = 0
    while exp.More():
        total += 1
        exp.Next()
    return total


def write_instances(selected, path):
    """@brief 导出含每级实例和装配变换的核查表，名称和实体数不直接充当采购数量。"""
    def visit(label, parent, prefix, name):
        """@brief 累乘父级放置，读取当前定义下的所有组件。"""
        shape = ST.GetShape_s(label).Moved(parent)
        children = list(iter_children(label))
        box = exact_bounds(shape)
        if box is None:
            raise ValueError(f"空组件 {prefix}")
        writer.writerow([prefix,label_name(label),name,len(children),count_solids(shape),
                         *np.round(box.ravel(),6)])
        for i,rel,ref,inst in children:
            visit(ref,shape.Location().Multiplied(rel),f"{prefix}.{i}",inst)

    from OCP.TopLoc import TopLoc_Location
    with path.open("w",encoding="utf-8-sig",newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["实例路径","定义名","实例名","直接子项","实体数","Xmin","Ymin","Zmin","Xmax","Ymax","Zmax"])
        for index,root in selected:
            visit(root,TopLoc_Location(),str(index),"")


def dump_tree(label, loc, prefix, depth):
    """@brief 递归打印装配树各层子件的参考名、实例名与包络。"""
    for idx, rel, ref, inst_name in iter_children(label):
        world_loc = loc.Multiplied(rel)
        shape = ST.GetShape_s(ref).Moved(world_loc)
        b = exact_bounds(shape)
        span = np.ptp(b, axis=0).round(2).tolist() if b is not None else None
        node_id = ".".join(map(str, prefix + [idx]))
        bounds = b.round(3).tolist() if b is not None else None  # 全局坐标可区分同名左右实例
        print(f"  [{node_id}] {label_name(ref)} | {inst_name} | span={span} | bbox={bounds}")
        if depth > 1:
            dump_tree(ref, shape.Location(), prefix + [idx], depth - 1)


def dump_cylinders_and_cones(shape):
    """@brief 提取并打印几何体中的圆柱面直径/轴心与圆锥面范围（单位 mm）。"""
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    while exp.More():
        face = TopoDS.Face(exp.Current())
        exp.Next()
        surf = BRepAdaptor_Surface(face)
        stype = surf.GetType()
        if stype not in (GeomAbs_Cylinder, GeomAbs_Cone):
            continue
        b = exact_bounds(face)
        if stype == GeomAbs_Cylinder:
            cyl = surf.Cylinder()
            loc = np.round(cyl.Location().Coord(), 3).tolist()
            axis = np.round(cyl.Axis().Direction().Coord(), 3).tolist()
            print(f"  [圆柱] D={cyl.Radius() * 2:.3f} mm | origin={loc} | axis={axis} | bbox={np.round(b, 2).tolist()}")
        else:
            cone = surf.Cone()
            print(f"  [圆锥] semi_angle={np.degrees(cone.SemiAngle()):.2f} deg | bbox={np.round(b, 2).tolist()}")


def main():
    """@brief 按自由根逐个回读，避免把第一个零件当作整份输入。"""
    parser = argparse.ArgumentParser(description="回读 STEP 装配树、实体数、精确三向包络与回转特征")
    parser.add_argument("target", type=Path, help="STEP 文件或包含 STEP 的目录")
    parser.add_argument("--depth", type=int, default=0, help="打印装配树展开深度（默认 0 不展开）")
    parser.add_argument("--cylinders", action="store_true", help="提取圆柱面与圆锥面几何参数")
    parser.add_argument("--csv", type=Path, default=None, help="将汇总结果导出为 UTF-8-SIG CSV 文件")
    args = parser.parse_args()

    # 阶段 1：收集待检 STEP 文件列表
    if args.target.is_dir():
        step_files = sorted(p for p in args.target.rglob("*") if p.is_file() and p.suffix.lower() in {".step", ".stp"})
        base_dir = args.target
    else:
        step_files = [args.target]
        base_dir = args.target.parent

    if not step_files:
        raise SystemExit(f"未在 {args.target} 中找到 .step / .stp 文件")

    # 阶段 2：逐文件读取并汇总几何与指纹
    rows = [["文件标识", "根名称", "直接子项数", "实体数", "X包络/mm", "Y包络/mm", "Z包络/mm", "SHA256", "相对路径", "根序号"]]
    for path in step_files:
        doc, shape_tool, roots = read_step(path)
        digest = hashlib.sha256(path.read_bytes()).hexdigest()  # 输入文件指纹，各根共享
        rel = str(path.relative_to(base_dir))  # 输入路径
        key = path.stem  # 文件名标识，未必是装配件号
        for index, root in enumerate(roots, 1):
            shape = shape_tool.GetShape_s(root)  # 自由根几何
            children = list(iter_children(root))  # 直接子组件
            solids_n = count_solids(shape)  # 实体数不作采购数量
            b = exact_bounds(shape)  # 世界坐标范围
            if b is None:
                raise ValueError(f"{path} 第 {index} 根无几何包络")
            span = np.ptp(b, axis=0)  # 三轴尺寸
            print(
                f"{key:8s} | 根[{index}/{len(roots)}]={label_name(root)} | 子项={len(children):3d} | 实体={solids_n:4d} "
                f"| 包络={span[0]:.3f}×{span[1]:.3f}×{span[2]:.3f} mm | sha256={digest[:12]}"
            )
            rows.append([key, label_name(root), len(children), solids_n, *np.round(span, 3), digest, rel, index])
            if args.depth > 0:
                dump_tree(root, shape.Location(), [index], args.depth)
            if args.cylinders:
                dump_cylinders_and_cones(shape)

    # 阶段 3：按需写出 CSV 核对表
    if args.csv is not None:
        args.csv.parent.mkdir(parents=True, exist_ok=True)
        with args.csv.open("w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerows(rows)
        print(f"已写出 CSV 核对表: {args.csv}（共 {len(step_files)} 份 STEP，{len(rows) - 1} 个自由根）")


if __name__ == "__main__":
    main()
