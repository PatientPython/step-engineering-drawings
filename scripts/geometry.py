"""STEP 装入、特征识别、正投影消隐与真实平面剖切。"""
import argparse
import re
import numpy as np
from OCP.BRep import BRep_Builder
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.GeomAbs import GeomAbs_Plane, GeomAbs_Cylinder
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_IN
from OCP.TopoDS import TopoDS_Compound
from inspect_step import exact_bounds
from OCP.BRepAdaptor import BRepAdaptor_Curve
from OCP.GCPnts import GCPnts_QuasiUniformDeflection
from OCP.GeomAbs import GeomAbs_Line
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape, HLRBRep_PolyAlgo, HLRBRep_PolyHLRToShape
from OCP.TopAbs import TopAbs_EDGE
from OCP.TopExp import TopExp_Explorer
from OCP.TopoDS import TopoDS


def axis(name):
    """@brief 将有符号世界坐标轴名转为单位向量。"""
    if not re.fullmatch(r"[+-]?[XYZ]", name):
        raise argparse.ArgumentTypeError("方向应为 X、-X、Y、-Y、Z 或 -Z")
    return np.eye(3)["XYZ".index(name[-1])] * (-1 if name.startswith("-") else 1)


def project_view(shape, normal, horizontal, poly=False, hidden=False):
    """@brief 返回投影面毫米线串，按需另取不可见线。"""
    axes = gp_Ax2(gp_Pnt(), gp_Dir(*normal), gp_Dir(*horizontal))  # 法向朝观察者
    projector = HLRAlgo_Projector(axes)
    if poly:
        algo = HLRBRep_PolyAlgo()  # 大装配预先一次网格化
        algo.Load(shape)
        algo.Projector(projector)
        algo.Update()
        result = HLRBRep_PolyHLRToShape()
        result.Update(algo)
    else:
        algo = HLRBRep_Algo()  # 零件解析消隐
        algo.Add(shape)
        algo.Projector(projector)
        algo.Update()
        algo.Hide()
        result = HLRBRep_HLRToShape(algo)

    def curves(groups):
        """@brief 离散轮廓和边线。"""
        lines = []  # 只离散显示曲线，尺寸仍取原几何
        for edges in groups:
            if edges.IsNull():
                continue
            exp = TopExp_Explorer(edges, TopAbs_EDGE)  # 可见边及轮廓边
            while exp.More():
                curve = BRepAdaptor_Curve(TopoDS.Edge(exp.Current()))
                exp.Next()
                if curve.GetType() == GeomAbs_Line:
                    points = [curve.Value(t).Coord() for t in (curve.FirstParameter(), curve.LastParameter())]
                else:
                    sample = GCPnts_QuasiUniformDeflection(curve, 0.005)  # 显示弦高，模型毫米
                    if not sample.IsDone():
                        raise ValueError("曲线离散失败")
                    points = [sample.Value(i).Coord() for i in range(1, sample.NbPoints()+1)]
                if len(points) > 1:
                    lines.append(np.asarray(points)[:, :2])
        return lines

    lines = curves((result.VCompound(), result.OutLineVCompound()))
    if not lines:
        raise ValueError("投影未得到可见线")
    if hidden:
        return lines, curves((result.HCompound(), result.OutLineHCompound()))
    return lines


def compound(shapes):
    """@brief 保持各自由根位置不动，完整组成投影对象。"""
    if len(shapes) == 1:
        return shapes[0]
    builder, result = BRep_Builder(), TopoDS_Compound()
    builder.MakeCompound(result)
    for shape in shapes:
        builder.Add(result, shape)
    return result


def ranges(bounds, basis):
    """@brief 把轴对齐包络转为带符号正交轴坐标范围。仅用于坐标轴方向。"""
    return np.sort(bounds @ np.asarray(basis).T, axis=0)


def features(shape):
    """@brief 保留圆柱内外属性、轴向范围和张角，统计每个轴向的完整圆柱。"""
    exp = TopExp_Explorer(shape, TopAbs_FACE)
    cylinders, planes, others = [], [], 0
    while exp.More():
        face = TopoDS.Face(exp.Current())
        exp.Next()
        surface = BRepAdaptor_Surface(face)
        if surface.GetType() == GeomAbs_Plane:
            planes.append(surface.Plane().Axis().Direction().Coord())
        elif surface.GetType() == GeomAbs_Cylinder:
            cyl = surface.Cylinder()
            cylinders.append({"轴": cyl.Axis().Direction().Coord(), "轴点": cyl.Location().Coord(),
                              "直径": cyl.Radius()*2, "内表面": face.Orientation()==TopAbs_REVERSED,
                              "转角": surface.LastUParameter()-surface.FirstUParameter(),
                              "范围": exact_bounds(face).tolist()})
        else:
            others += 1
    return cylinders, planes, others


def choose_axes(span, cylinders, front, right):
    """@brief 优先正对主要孔组，否则正对包络大面，长边优先水平。"""
    scores = np.zeros(3)  # 仅计算世界坐标轴平行的孔轴
    for c in cylinders:
        if c["转角"] > 6.28:
            scores += (np.abs(c["轴"])>1-1e-10) * (2 if c["内表面"] else 1)
    if front is None:
        choices = [i for i in range(3) if right is None or not right[i]]
        idx = max(choices, key=lambda i: (scores[i], -span[i], i))
        front = np.eye(3)[idx]
    if right is None:
        idx = max((i for i in range(3) if not front[i]), key=lambda i: span[i])
        right = np.eye(3)[idx]
    if front@right:
        raise ValueError("主视法向和纸面右向必须正交")
    return front, right, np.cross(front,right)


def classify(shape, basis, bounds, facts):
    """@brief 保守识别矩形直通孔板与圆柱套。先判面型、封闭圆周和贯通，再核体积。"""
    cylinders, planes, other = facts
    u,v,n = basis
    lo,hi = ranges(bounds,basis)
    w,h,d = hi-lo
    if not other and len(planes)==7 and len(cylinders)==2 and all(
            c["内表面"] and abs(n@c["轴"])>1-1e-10 and abs(c["转角"]-2*np.pi)<1e-7 for c in cylinders):
        # 仅识别正面一级、后段贯穿的同轴圆柱沉孔，反面及叠孔留给进一步剖视。
        inner,rim = sorted(cylinders,key=lambda c:c["直径"])
        i0,i1 = ranges(np.asarray(inner["范围"]),basis)
        r0,r1 = ranges(np.asarray(rim["范围"]),basis)
        bore,seat = inner["直径"],rim["直径"]
        center = (r0[:2]+r1[:2])/2
        thickness = r1[2]-r0[2]
        if (np.allclose((i0[:2]+i1[:2])/2,center,atol=1e-6,rtol=0)
                and np.allclose([i0[2],i1[2],r1[2]],[lo[2],r0[2],hi[2]],atol=1e-6,rtol=0)
                and all(max(np.abs(p))>1-1e-10 for p in planes)
                and np.all(r0[:2]>lo[:2]) and np.all(r1[:2]<hi[:2]) and bore<seat):
            props = GProp_GProps()
            BRepGProp.VolumeProperties_s(shape,props)
            expected = w*h*d - np.pi/4*(seat**2*thickness+bore**2*(d-thickness))
            if np.isclose(expected,props.Mass(),rtol=1e-9,atol=1e-6):
                return "沉孔板",[(center,bore)]
    if other or len(planes) not in (2,6) or any(max(np.abs(p)) < 1-1e-10 for p in planes):
        return "一般零件", []
    holes, outer = [], []
    for c in cylinders:
        if abs(n@c["轴"]) < 1-1e-10 or abs(c["转角"]-2*np.pi)>1e-7:
            return "一般零件", []
        if not np.allclose(ranges(np.array(c["范围"]),basis)[:,2],[lo[2],hi[2]],rtol=0,atol=1e-6):
            return "一般零件", []
        center = np.array([u@c["轴点"],v@c["轴点"]])
        (holes if c["内表面"] else outer).append((center,c["直径"]))
    if len(planes)==6 and not outer:
        kind, area = "矩形板", w*h
    elif len(planes)==2 and len(outer)==1 and len(holes)<=1 and all(
            np.linalg.norm(center-outer[0][0])<1e-6 for center,_ in holes):
        kind, area = "轴套" if holes else "圆柱", np.pi*(outer[0][1]/2)**2
    else:
        return "一般零件", []
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape,props)
    expected = d*(area-sum(np.pi*(diam/2)**2 for center,diam in holes))
    if not np.isclose(expected,props.Mass(),rtol=1e-9,atol=1e-6):
        return "一般零件", []
    return kind,holes


def section(shape, bounds, basis, height):
    """@brief 俯视方向全剖，按主视下缘起算剖高，保留下侧。返回切后实体和实际材料域。"""
    from OCP.BRepAlgoAPI import BRepAlgoAPI_Common, BRepAlgoAPI_Section
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.BRepClass3d import BRepClass3d_SolidClassifier
    from OCP.gp import gp_Pln
    from shapely.geometry import LineString
    from shapely.ops import polygonize
    u,v,n = basis
    lo,hi = ranges(bounds,basis)
    y = lo[1]+height
    if not lo[1]<y<hi[1]:
        raise ValueError("剖切高度须在主视上下缘之间")
    a,b = bounds[0]-1,bounds[1]+1
    idx = np.argmax(abs(v))
    (b if v[idx]>0 else a)[idx] = y*v[idx]
    block = BRepPrimAPI_MakeBox(gp_Pnt(*a),gp_Pnt(*b)).Shape()
    half = BRepAlgoAPI_Common(shape,block)
    cut = BRepAlgoAPI_Section(shape,gp_Pln(gp_Pnt(*(v*y)),gp_Dir(*v)))
    if not half.IsDone() or not cut.IsDone():
        raise ValueError("剖切布尔运算失败，请核模型和剖切位置")
    edges = TopExp_Explorer(cut.Shape(),TopAbs_EDGE)
    segments = []  # 用真实切线构环，局部坐标为 (u,-n)
    while edges.More():
        curve = BRepAdaptor_Curve(TopoDS.Edge(edges.Current()))
        edges.Next()
        sample = GCPnts_QuasiUniformDeflection(curve,.003)
        if not sample.IsDone():
            raise ValueError("截线离散失败")
        points = np.array([sample.Value(i).Coord() for i in range(1,sample.NbPoints()+1)])
        if len(points)>1:
            segments.append(LineString((points@np.array([u,-n]).T).round(6)))
    classifier = BRepClass3d_SolidClassifier(shape)
    material = []
    for region in polygonize(segments):
        p = region.representative_point()
        classifier.Perform(gp_Pnt(*(u*p.x+v*y-n*p.y)),1e-7)
        if classifier.State()==TopAbs_IN:
            material.append(region)
    if not material:
        raise ValueError("剖切处未得到闭合材料域，请复查截面")
    return half.Shape(),material
