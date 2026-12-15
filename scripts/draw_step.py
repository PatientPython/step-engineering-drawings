#!/usr/bin/env python3
"""从 STEP 生成 GB/T 第一角投影工程图审阅稿、毫米 DXF、预览及几何核对记录。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import tempfile
import numpy as np
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepMesh import BRepMesh_IncrementalMesh
from shapely import affinity
from shapely.geometry import LineString, MultiLineString
from shapely.ops import unary_union
from audit_deliverables import ISO_FORMATS, audit_single_sheet, measure_dimensions
from geometry import axis, choose_axes, classify, compound, features, project_view, ranges, section
from inspect_step import write_instances, count_solids, exact_bounds, iter_children, label_name, read_step
from sheet import Sheet, number

# 视图严格按此顺序排布，轴测独立居中。
NAMES = ("主视", "右视", "俯视", "正等轴测")


def layout(boxes, size, ratio):
    """@brief 预留图签、引线与尺寸通道，按标准倍率从大到小试排。"""
    ratios = [ratio] if ratio else [f"{a}:1" for a in (50,20,10,5,2,1)] + [
        f"1:{a*10**k}" for k in range(6) for a in (2,5,10)]
    w,h = ISO_FORMATS[size]
    margin = 5 if size=="A3" else 10
    start,stop = np.array([42.,margin+49]), np.array([w-margin-58,h-margin-31])
    for text in ratios:
        if not re.fullmatch(r"\d+(?:\.\d+)?:\d+(?:\.\d+)?",text):
            raise ValueError("比例应写成 1:2 或 2:1 等格式")
        a,b = map(float,text.split(":"))
        if min(a,b)<=0:
            raise ValueError("比例必须为正")
        scale = a/b
        main,side,top,iso = (box*scale for box in boxes)
        gap = 44 if w<800 else 56
        # 同列主俯对正，同排主右等高。左下轴测不挤入标注区。
        col = max(np.ptp(side[:,0]),np.ptp(iso[:,0]))
        row = max(np.ptp(top[:,1]),np.ptp(iso[:,1]))
        left = main[0,0]-gap-col/2
        bottom = main[0,1]-gap-row/2
        offsets = np.array([[0,0],[left-side[:,0].mean(),0],[0,bottom-top[:,1].mean()],
                            [left,bottom]-iso.mean(0)])
        total = np.vstack([box*scale+offset for box,offset in zip(boxes,offsets)])
        if (np.ptp(total,axis=0)<=stop-start).all():
            return text,scale,offsets+(start+stop-total.max(0)-total.min(0))/2
    raise ValueError("图组放不下，请换标准比例或更大图幅")


def draw_hidden(sheet, visible, hidden):
    """@brief 从虚线中去除与可见线重合的部分，同时合并同位隐藏边。"""
    if not hidden:
        return
    mask = MultiLineString(visible).buffer(.04,quad_segs=1)
    rest = unary_union(MultiLineString(hidden)).difference(mask)
    for line in getattr(rest,"geoms",[rest]):
        if line.geom_type=="LineString" and line.length>.2:
            sheet.dash(list(line.coords))


def hatch(sheet, regions, scale, offset):
    """@brief 在变换后的材料域裁切 45 度剖面线，不填孔。"""
    for region in regions:
        poly = affinity.translate(affinity.scale(region,scale,scale,origin=(0,0)),*offset)
        x,y,r,t = poly.bounds
        spacing = 3.0*np.sqrt(2)  # 法向间距 3 mm
        for k in np.arange(np.floor((y-r)/spacing)*spacing,t-x,spacing):
            part = poly.intersection(LineString([(x,x+k),(r,r+k)]))
            for seg in getattr(part,"geoms",[part]):
                if seg.geom_type=="LineString" and seg.length>.15:
                    sheet.line(list(seg.coords),"HATCH")


def annotate(sheet, boxes, shifts, scale, kind, holes, notes, seat):
    """@brief 标注解析包络。通过面型与体积核验的回转体、直孔板才自动标内径和孔位。"""
    front,side,top = [box*scale+origin for box,origin in zip(boxes[:3],shifts)]
    (x,y),(r,t) = front
    w,h = np.ptp(boxes[0],axis=0)
    depth = np.ptp(boxes[1][:,0])
    ref = kind in ("装配","一般零件")
    round_part = kind in ("圆柱","轴套")
    # 包络位置由实轮廓的极值处提供，尺寸沿测量方向仍取实体的解析包络。
    def overall(index,vertical,level,dim,prefix=""):
        """@brief 取最接近标注侧的两个真实投影端点。"""
        pts = sheet.points[index]
        ends = []
        for val in boxes[index][:,int(vertical)]:
            target = shifts[index,int(vertical)] + val*scale
            delta = abs(pts[:,int(vertical)]-target)
            candidates = pts[delta<delta.min()+.01]
            p = candidates[abs(candidates[:,int(not vertical)]-level).argmin()].copy()
            p[int(vertical)] = target
            ends.append(p)
        sheet.dim(*ends,level,dim,vertical,prefix,ref)
    overall(0,False,t+17,w,"⌀" if round_part else "")
    if not round_part:
        overall(0,True,x-18,h)
    overall(1,False,side[1,1]+17,depth)
    if round_part:
        for i,rect in enumerate((front,side,top)):
            low,high = rect
            c = rect.mean(0)
            if i!=2:
                sheet.dash([(low[0]-3,c[1]),(high[0]+3,c[1])],"CENTER")
            if i!=1:
                sheet.dash([(c[0],low[1]-3),(c[0],high[1]+3)],"CENTER")
        if holes:
            # 内径放在轴向视图，界线起于孔壁。
            diam = holes[0][1]
            cx,cy = front.mean(0)
            sheet.dim([cx-diam*scale/2,cy],[cx+diam*scale/2,cy],y-14,diam,prefix="⌀")
        return
    if not holes:
        return
    centers = np.array([c for c,d in holes])*scale+shifts[0]
    diameters = [round(d,6) for c,d in holes]
    # 轴线同时投影到侧视和俯视，避免只在正视孔口加中心标记。
    for pos in np.unique(centers[:,0].round(6)):
        sheet.dash([(pos,top[0,1]-3),(pos,top[1,1]+3)],"CENTER")
    for pos in np.unique(centers[:,1].round(6)):
        sheet.dash([(side[0,0]-3,pos),(side[1,0]+3,pos)],"CENTER")
    for (cx,cy),diam in zip(centers,diameters):
        if seat:
            diam = seat[0]
        radius = diam*scale/2+2.5
        sheet.dash([(cx-radius,cy),(cx+radius,cy)],"CENTER")
        sheet.dash([(cx,cy-radius),(cx,cy+radius)],"CENTER")
    if len(set(diameters))>1:
        notes.append("多规格孔，逐组补直径、数量、定位与引线")
        return
    xs,ys = [np.unique(centers[:,k].round(6)) for k in (0,1)]
    if min(np.diff(np.r_[x,xs]).min(),np.diff(np.r_[y,ys]).min()) < 8 or len(xs)+len(ys)>10:
        notes.append("孔组过密，需孔表或局部放大后标注位置")
    else:
        for k,coords in enumerate((xs,ys)):
            prev = np.array([x,y])
            for q in coords:
                points = centers[np.isclose(centers[:,k],q,atol=1e-5,rtol=0)]
                point = points[points[:,1-k].argmax() if k else points[:,1-k].argmin()]
                if k and prev[1]==y:
                    prev[0] = r
                sheet.dim(prev,point,r+14 if k else y-14,(point[k]-prev[k])/scale,bool(k))
                prev = point
    if seat:
        # 剖视横轴与主视一致，正面在剖视下方，孔深从入口端面起量。
        outer,deep = seat
        mid = centers[0,0]
        bottom,upper = top[:,1]
        for diam,cy,level in [(diameters[0],upper,upper+6),(outer,bottom,bottom-10)]:
            radius = diam*scale/2
            sheet.dim([mid-radius,cy],[mid+radius,cy],level,diam,prefix="⌀")
        sheet.dim([r,bottom],[mid+outer*scale/2,bottom+deep*scale],r+13,deep,True)
        return
    center = centers[np.lexsort((centers[:,1],centers[:,0]))[-1]]
    elbow = np.array([r+24,t+4])
    tip = center+(elbow-center)*diameters[0]*scale/2/np.linalg.norm(elbow-center)
    label = (f"{len(holes)}×" if len(holes)>1 else "")+"⌀"+number(diameters[0])
    sheet.leader(tip,elbow,label,max(24,(len(label)+1)*sheet.dh))


def add_details(sheet,views,scale,details):
    """@brief 将世界坐标测点投回指定视图，偏移用纸面毫米。禁止传入线性尺寸替代值。"""
    for item in details:
        view = views[item["view"]]
        u,n = np.array(view["向右"]),np.array(view["法向"])
        basis = np.array([u,np.cross(n,u)])
        pts = np.asarray(item["points"],float)
        if pts.ndim!=2 or pts.shape[1]!=3 or not np.isfinite(pts).all():
            raise ValueError("测点须为三维有限坐标")
        uv = pts@basis.T
        paper = uv*scale+view["原点mm"]
        op = item["type"]
        if op in ("x","y"):
            k = int(op=="y")
            delta = abs(uv[1,k]-uv[0,k])
            offset = float(item["offset"])
            if delta<1e-6 or not offset or item["view"]=="正等轴测":
                raise ValueError("无有效正投影长度、偏移为零或在轴测图中标注")
            level = (max if offset>0 else min)(paper[:,1-k])+offset
            sheet.dim(*paper,level,delta,bool(k),item.get("prefix",""),item.get("reference",False))
        elif op=="center":
            sheet.dash(paper,"CENTER")
        elif op=="leader":
            sheet.leader(paper[0],paper[0]+item["offset"],item["text"],item["width"])
        elif op=="note":
            sheet.text(*(paper[0]+item["offset"]),item["text"])
        else:
            raise ValueError(f"未知补标类型 {op}")


def build(args,folder):
    """@brief 读回全部根，识别可证实特征，投影并保存可复算记录。"""
    units = []  # 原文件声明
    doc,tool,roots = read_step(args.step,units)
    selected = list(enumerate(roots,1))
    if args.root is not None:
        if not 1<=args.root<=len(roots):
            raise ValueError("指定自由根超出实际数量")
        selected = [selected[args.root-1]]
    shape = compound([tool.GetShape_s(root) for _,root in selected])
    solids = count_solids(shape)
    if not solids:
        raise ValueError("没有可用实体。请检查曲面开口、导出范围和 STEP 来源")
    bounds = exact_bounds(shape)
    facts = features(shape)
    n,u,v = choose_axes(np.ptp(bounds,axis=0),facts[0],args.front,args.right)
    basis = (u,v,n)
    notes = []
    valid = BRepCheck_Analyzer(shape).IsValid()
    if not valid:
        notes.append("拓扑检查未通过，查清无效面和边后重出")
    if len(selected)>1 or solids>1 or any(list(iter_children(root)) for _,root in selected):
        kind,holes = "装配",[]
        write_instances(selected,folder/"装配实例.csv")
        notes.append("核对实例和装配姿态，补件号、明细、接口尺寸和必要的装配剖视")
    elif valid:
        kind,holes = classify(shape,basis,bounds,facts)
    else:
        kind,holes = "一般零件",[]
    seat = None
    if kind=="沉孔板":
        height = float(holes[0][0][1]-ranges(bounds,basis)[0,1])
        if not args.poly and not args.proof and (args.section is None or abs(args.section-height)<1e-6):
            args.section = height
            rim = max(facts[0],key=lambda c:c["直径"])
            seat = rim["直径"],float(np.ptp(np.asarray(rim["范围"])@n))
        else:
            kind,holes = "一般零件",[]
    if kind=="一般零件" and not (args.proof or args.manual):
        notes.append("已标外形参考尺寸，按实际特征补定位、深度、回转尺寸及必要的局部视图")
    if not units or len(units)>1:
        notes.append("核实源长度单位及换算结果")
    if args.poly:
        notes.append("网格投影省略不可见线，关键视图需解析复投")
        if not BRepMesh_IncrementalMesh(shape,.065,False,.10,True).IsDone():
            raise ValueError("网格化失败")
    if args.section is not None and (kind=="装配" or args.poly or args.proof):
        raise ValueError("自动全剖仅用于单件解析制图。装配请按实例区分剖与不剖")
    directions = [(n,u),(u,-n),(v,u),(n+u+v,u-n)]
    regions,projections,boxes = [],[],[]
    for i,(normal,right) in enumerate(directions):
        view_shape = shape
        if i==2 and args.section is not None:
            view_shape,regions = section(shape,bounds,basis,args.section)
        if i==3 or args.proof or args.poly or (i==2 and regions):
            lines = project_view(view_shape,normal,right,args.poly)
            hidden = []
        else:
            lines,hidden = project_view(view_shape,normal,right,hidden=True)
        projections.append((lines,hidden))
        pts = np.vstack(lines)
        boxes.append(ranges(bounds,(right,np.cross(normal,right))) if i<3 else
                     np.array([pts.min(0),pts.max(0)]))
        if i<3 and not args.poly and np.max(abs(boxes[-1]-[pts.min(0),pts.max(0)]))>.025:
            notes.append(NAMES[i]+"可见边与包络不一致，复核消隐或剖后范围")
    ratio,scale,shifts = layout(boxes,args.size,args.ratio)
    sheet = Sheet(folder,args.code,args.size,args.title)
    sheet.points = []
    views = {}
    for i,((lines,hidden),(normal,right),offset) in enumerate(zip(projections,directions,shifts)):
        paths = [p*scale+offset for p in lines]
        sheet.points.append(np.vstack(paths))
        draw_hidden(sheet,paths,[p*scale+offset for p in hidden])
        if i==2 and regions:
            hatch(sheet,regions,scale,offset)
        for path in paths:
            sheet.line(path,"VISIBLE")
        views["A-A" if i==2 and regions else NAMES[i]] = {
            "法向": (normal/np.linalg.norm(normal)).tolist(),"向右":(right/np.linalg.norm(right)).tolist(),
            "原点mm":offset.tolist(),"线串数":len(paths),"隐藏线串数":len(hidden)}
    cut = args.section
    if cut is not None:
        front,side,top = [box*scale+origin for box,origin in zip(boxes[:3],shifts)]
        (x,y),(r,t) = front
        level = y+cut*scale
        for xx in (x-5,r+5):
            sheet.line([(xx,level),(xx,level+8)],"VISIBLE")
            sheet.arrow([xx,level],[0,-1])
            sheet.text(xx,level+13,"A")
        sheet.text(top[:,0].mean(),top[1,1]+(18 if seat else 10),"A-A")
    if args.proof:
        notes.append("视向校样未标注")
    elif not args.manual:
        annotate(sheet,boxes,shifts,scale,kind,holes,notes,seat)
    details = []
    if args.detail:
        details = json.loads(args.detail.read_text(encoding="utf-8"))
        add_details(sheet,views,scale,details)
    if sheet.substitute:
        notes.append("未找到仿宋，中文临时使用 Droid Sans Fallback，定稿请设置 DRAW_FANGSONG 并核 DXF 字体")
    status = "视向校样" if args.proof else ("装配图" if kind=="装配" else "零件图")+"   审阅"
    sheet.frame(ratio,status,args.material)
    sheet.save()
    row,issues = audit_single_sheet(sheet.pdf,sheet.dxf,[],True)
    measured = measure_dimensions(sheet.pdf,sheet.dxf,sheet.dimensions,scale)
    issues.extend(measured)
    if measured:
        row["状态"] = "；".join(issues)
    result = {"源文件":args.step.name, "SHA256":hashlib.sha256(args.step.read_bytes()).hexdigest(),
              "源长度单位":units,"输出单位":"mm","文件根数":len(roots),"投影根":[[i,label_name(root)] for i,root in selected],
              "实体数":solids,"拓扑有效":valid,"类型":kind,"包络上下界mm":bounds.tolist(),"圆柱面":facts[0],
              "比例":ratio,"倍率":scale,"纸面原点":"左下","视图":views,"网格消隐":args.poly,
              "剖高mm":args.section,"截面材料面积mm2":sum(g.area for g in regions) if regions else None,
              "补标":details,"尺寸":sheet.dimensions,"识别直通孔":[{"中心uv":c.tolist(),"直径":d} for c,d in holes],
              "字体":sheet.names,"文件检查":row,"需复查":notes,"状态":status}
    (folder/"核对.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
    return issues,notes


def main(proof=False):
    """@brief 接收单个 STEP，缺省在源文件旁创建新的图纸目录。"""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step",type=Path)
    parser.add_argument("out",type=Path,nargs="?",help="新输出目录，默认在输入旁创建")
    parser.add_argument("--code",help="图号，默认使用文件指纹生成临时标识")
    parser.add_argument("--title",help="图名，默认取文件名")
    parser.add_argument("--manual",action="store_true",help="用 --detail 替换自动尺寸，保留剖切标记")
    parser.add_argument("--detail",type=Path,help="按三维测点补标的 JSON 文件")
    parser.add_argument("--material",default="",help="仅填写有依据的材料")
    parser.add_argument("--front",type=axis,help="主视朝向观察者法向，例如 --front=-Y")
    parser.add_argument("--right",type=axis,help="纸面右方，例如 --right=X")
    parser.add_argument("--section",type=float,help="用真实全剖替换俯视，输入从主视下缘向上的高度 mm")
    parser.add_argument("--ratio",help="留空自动选比例")
    parser.add_argument("--size",choices=ISO_FORMATS,default="A3")
    parser.add_argument("--root",type=int,help="只画指定根，从 1 开始，默认保留全部")
    parser.add_argument("--poly",action="store_true",help="网格消隐初排，省略隐藏线")
    parser.add_argument("--proof",action="store_true",default=proof,help="仅出视向校样")
    args = parser.parse_args()
    if args.proof and (args.manual or args.detail):
        parser.error("视向校样模式不使用补标文件")
    if args.manual and not args.detail:
        parser.error("--manual 需指定 --detail")
    if not args.step.is_file() or args.step.suffix.lower() not in (".step",".stp"):
        parser.error("请提供一个可读的 STEP 或 STP 文件")
    args.code = args.code or "D-"+hashlib.sha256(args.step.read_bytes()).hexdigest()[:8].upper()
    if not re.fullmatch(r"[A-Za-z0-9_.-]+",args.code) or args.code in (".",".."):
        parser.error("图号文件名请用字母、数字、连字符、下划线或点")
    args.title = args.title or (args.step.stem if len(args.step.stem)<=(8 if args.size in ("A0","A1") else 12) else args.code)
    dest = args.out or args.step.with_name(args.step.stem+"-图纸")
    if dest.exists():
        if args.out:
            parser.error("输出目录已存在，请使用新目录")
        dest = next(dest.with_name(dest.name+f"-{i}") for i in range(2,10000)
                    if not dest.with_name(dest.name+f"-{i}").exists())
    dest.parent.mkdir(parents=True,exist_ok=True)
    # 在同一文件系统内完整落盘后再交付，以免异常时留下半张图。
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        folder = Path(tmp)/"sheet"
        folder.mkdir()
        issues,notes = build(args,folder)
        folder.rename(dest)
    print(dest.resolve())
    for note in notes:
        print("复查",note)
    if issues:
        raise SystemExit("文件检查待处理 "+str(issues))
    print("文件检查通过，继续核对图面和实际特征")


if __name__=="__main__":
    main()
