"""在同一张毫米图纸上生成 PDF 与可编辑 DXF。所有输入坐标均为纸面毫米，左下为原点。"""
import io
import os
from pathlib import Path
import ezdxf
import numpy as np
import pymupdf as fitz
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from audit_deliverables import ISO_FORMATS

# 图层线宽，单位为纸面毫米。
WEIGHTS = {"FRAME": .70, "VISIBLE": .50, "THIN": .25, "CENTER": .25, "HIDDEN": .25,
           "DIM": .25, "HATCH": .25, "TEXT": .25}


def fonts():
    """@brief 工程字体随包，中文优先显式字体和本机仿宋，缺失时明确记录替代。"""
    latin = Path(os.getenv("DRAW_OSIFONT", Path(__file__).resolve().parents[1]/"assets/osifont.ttf"))
    local = [Path("/Applications/wpsoffice.app/Contents/Resources/office6/fonts/FangS-SC.ttf"),
             Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts/simfang.ttf"]
    custom = os.getenv("DRAW_FANGSONG")
    cjk = Path(custom) if custom else next((f for f in local if f.is_file()), None)
    for key, path in [("OSIFONT", latin), ("CJK", cjk)]:
        source = str(path) if path else io.BytesIO(fitz.Font("china-s").buffer)
        pdfmetrics.registerFont(TTFont(key, source))
    return {"OSIFONT": latin.name, "CJK": cjk.name if cjk else "DroidSansFallback.ttf"}, not cjk


def number(value):
    """@brief 自动尺寸最多显示四位小数，完整读数另存。"""
    return f"{value:.4f}".rstrip("0").rstrip(".")


class Sheet:
    """双格式图元。供通用布局和按件定制的剖视、尺寸及明细复用。"""

    def __init__(self, out, code, size, title):
        """@brief 配置输出文件、纸幅、层和字样。"""
        self.w, self.h = ISO_FORMATS[size]
        self.size, self.code, self.title = size, code, title
        self.margin = 5 if size == "A3" else 10
        self.dh = 5 if size in ("A0", "A1") else 3.5
        self.names, self.substitute = fonts()
        self.dimensions = []  # 纸面箭尖、源尺寸与文字
        self.pdf, self.dxf = out / f"{code}.pdf", out / f"{code}.dxf"
        self.cv = Canvas(str(self.pdf), pagesize=(self.w*mm, self.h*mm), pageCompression=1,
                         initialFontName="OSIFONT")
        self.cv.setTitle(f"{code} {title}")
        self.cv.scale(mm, mm)
        self.cv.setLineJoin(1)
        self.doc = ezdxf.new("R2010")
        self.doc.units = 4
        self.model = self.doc.modelspace()
        for name, weight in WEIGHTS.items():
            self.doc.layers.add(name, lineweight=round(weight*100))
        for name, font in self.names.items():
            self.doc.styles.new(name, dxfattribs={"font": font})

    def line(self, points, layer="THIN", fill=False):
        """@brief 同步输出折线或实心箭头三角形。"""
        path = self.cv.beginPath()
        path.moveTo(*points[0])
        for point in points[1:]:
            path.lineTo(*point)
        self.cv.setLineWidth(WEIGHTS[layer])
        self.cv.drawPath(path, stroke=int(not fill), fill=int(fill))
        if fill:
            self.model.add_solid(points, dxfattribs={"layer": layer})
        else:
            self.model.add_lwpolyline(points, dxfattribs={"layer": layer})

    def dash(self, points, layer="HIDDEN"):
        """@brief 沿累计弧长分段，避免曲线被离散后每段重新起笔。"""
        from shapely.geometry import LineString
        from shapely.ops import substring
        line = LineString(points)
        if line.length < 1e-6:
            return
        pattern = (9., 1., .8, 1.) if layer == "CENTER" else (3., 1.3)
        count = max(1, round((line.length-pattern[0])/sum(pattern)))  # 两端均留画线
        factor = line.length/(count*sum(pattern)+pattern[0])
        start = 0.
        for j in range(count*len(pattern)+1):
            end = start + pattern[j % len(pattern)]*factor
            if j % 2 == 0:
                self.line(list(substring(line, start, end).coords), layer)
            start = end

    def text(self, x, y, text, angle=0., limit=None, height=None):
        """@brief 文字中心对齐，按字形选择字体，旋转同时作用于字序与基线。"""
        runs = []  # 字符、字样、字号、横向压缩率、进位、高度
        for char in str(text):
            key = "OSIFONT" if ord(char) in pdfmetrics.getFont("OSIFONT").face.charToGlyph else "CJK"
            face = pdfmetrics.getFont(key).face
            if not face.charToGlyph.get(ord(char)) and not char.isspace():
                raise ValueError(f"{key} 缺字 {char}，请显式指定可用字体")
            h = height or self.dh
            chinese = key == "CJK"
            em = (h/0.7 if chinese else h*1000/face.capHeight)
            factor = 2**-.5 if chinese else 1.
            advance = pdfmetrics.stringWidth(char, key, em)*factor + (1.5 if chinese else .5)
            runs.append((char, key, em, factor, advance, h))
        length = sum(r[4] for r in runs)
        if limit and length > limit:
            raise ValueError(f"文字超过格宽 {text}，请用 --title 或 --code 提供简称或扩大图签")
        rad = np.deg2rad(angle)
        u = np.array([np.cos(rad), np.sin(rad)])  # 基线方向
        v = np.array([-u[1], u[0]])
        cursor = -length/2
        for char, key, em, factor, advance, h in runs:
            origin = [x, y] + cursor*u - h/2*v
            cursor += advance
            if char.isspace():
                continue
            self.cv.saveState()
            self.cv.translate(*origin)
            self.cv.rotate(angle)
            self.cv.scale(factor, 1)
            self.cv.setFont(key, em)
            self.cv.drawString(0, 0, char)
            self.cv.restoreState()
            cap = em*pdfmetrics.getFont(key).face.capHeight/1000
            self.model.add_text(char, dxfattribs={"style": key, "layer": "TEXT", "height": cap,
                                                 "width": factor, "insert": origin, "rotation": angle})

    def arrow(self, tip, direction, length=3.5):
        """@brief 在目标点绘制实心箭头，方向指向箭尖。"""
        u = np.array(direction, float)/np.linalg.norm(direction)
        tail = np.array(tip) - length*u
        wing = np.array([-u[1], u[0]]) * length/6
        self.line([tip, tail+wing, tail-wing], "DIM", fill=True)

    def dim(self, start, end, level, value, vertical=False, prefix="", reference=False):
        """@brief 从两界线落点标线性尺寸。尺寸值来自三维，窄处用外置箭头。"""
        u = np.array([0., 1.]) if vertical else np.array([1., 0.])
        v = np.array([-u[1], u[0]])  # 文字向上或向左
        a, b = sorted((np.asarray(start), np.asarray(end)), key=lambda p: p@u)
        tips = []
        for point in (a,b):
            tip = point.astype(float).copy()
            tip[int(not vertical)] = level
            tips.append(tip)
            side = np.sign((tip-point)@v)
            if side:
                self.line([point + .8*side*v, tip + 2*side*v], "DIM")
        p,q = tips
        label = prefix + number(value)
        if reference:
            label = f"({label})"
        short = (q-p)@u < 9 + self.dh*len(label)
        ext = 6 if short else 0
        self.line([p-ext*u, q+ext*u], "DIM")
        d = u if short else -u
        self.arrow(p, d)
        self.arrow(q, -d)
        center = (p+q)/2 if (q-p)@u > self.dh*len(label)+1 else q+u*(5+self.dh*len(label)/2)
        self.text(*(center + v*(1.2+self.dh/2)), label, 90 if vertical else 0)
        self.dimensions.append({"标注": label, "源值mm": float(value), "箭尖mm": [p.tolist(),q.tolist()]})

    def leader(self, tip, elbow, label, width):
        """@brief 从面或轮廓引出标注，文字位于水平线之上。"""
        self.arrow(tip, np.subtract(tip,elbow))
        self.line([tip, elbow, np.add(elbow,[width,0])], "DIM")
        self.text(elbow[0]+width/2, elbow[1]+self.dh/2+1.2, label, limit=width)

    def frame(self, ratio, status, material=""):
        """@brief 带装订边、对中符号、图名图号、材料与签署留位的通用图框。"""
        w,h,m = self.w,self.h,self.margin
        x = w-m
        self.line([(25,m),(x,m),(x,h-m),(25,h-m),(25,m)], "FRAME")
        for a,b in [((0,h/2),(30,h/2)),((w,h/2),(x-5,h/2)),((w/2,0),(w/2,m+5)),((w/2,h),(w/2,h-m-5))]:
            self.line([a,b], "VISIBLE")
        self.line([(x-180,m),(x-180,m+36),(x,m+36)], "VISIBLE")
        for dy in (12,24):
            self.line([(x-180,m+dy),(x,m+dy)])
        for dx in (156,76,52):
            self.line([(x-dx,m),(x-dx,m+36)])
        for i,row in enumerate([("图名",self.title,"比例",ratio),("图号",self.code,"材料",material),
                                ("制图","","校核","")]):
            for text,center,cell in zip(row,(168,116,64,26),(24,80,24,52)):
                self.text(x-center,m+30-12*i,text,limit=cell-3)
        self.text(112,m+24,"第一角投影   mm   "+self.size)
        self.text(112,m+11,status,limit=150)

    def save(self):
        """@brief 输出整张 1:1 打印视口，另从成品 PDF 回读预览。"""
        self.cv.showPage()
        self.cv.save()
        w,h = self.w,self.h
        center = (w/2,h/2)
        self.doc.set_modelspace_vport(height=h*1.1, center=center)
        page = self.doc.layout()
        page.page_setup(size=(w,h), margins=(0,0,0,0), units="mm", scale=(1,1), name="ISO_"+self.size)
        page.set_plot_flags(page.PRINT_LINEWEIGHTS)
        self.doc.layers.add("VIEWPORT", plot=0)
        page.add_viewport(center,(w,h),center,h,dxfattribs={"layer":"VIEWPORT"})
        self.doc.saveas(self.dxf)
        with fitz.open(self.pdf) as proof:
            proof[0].get_pixmap(matrix=fitz.Matrix(2400/(w*mm),2400/(w*mm))).save(self.pdf.with_suffix(".png"))
