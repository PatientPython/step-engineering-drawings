"""用本地已有、指纹一致的 PDF 重建制图规范选编。"""

import argparse
import csv
import hashlib
from contextlib import ExitStack
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf

REF = Path(__file__).resolve().parents[1] / "references"  # 随技能移动的索引目录


def source_files(inputs, rows):
    """@brief 用文件指纹匹配原件，避免相同文件名或不同扫描版引起错页。"""
    needed = {r["源文件SHA256"]: r["来源文件名"] for r in rows}
    found = {}
    for path in inputs:
        if not path.exists():
            raise SystemExit(f"未找到输入路径 {path}")
        candidates = path.rglob("*") if path.is_dir() else [path]
        for pdf in candidates:
            if pdf.suffix.lower() != ".pdf" or not pdf.is_file():
                continue
            with pdf.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if digest in needed:
                found[digest] = pdf
                if len(found) == len(needed):
                    return found
    missing = [name for key, name in needed.items() if key not in found]
    raise SystemExit("缺少原件或 SHA-256 不符，未输出选编\n" + "\n".join(missing))


def build_volume(target, rows, sources):
    """@brief 依索引复制原页、应用转向并生成查阅书签。"""
    toc = []
    with ExitStack() as stack:
        out = stack.enter_context(pymupdf.open())
        docs = {}  # 仅保持本册用到的原件打开
        last = None
        for row in rows:
            digest = row["源文件SHA256"]
            if digest not in docs:
                docs[digest] = stack.enter_context(pymupdf.open(sources[digest]))
            src = docs[digest]
            page = int(row["原PDF页"]) - 1
            if not 0 <= page < len(src) or int(row["选编页"]) != len(out) + 1:
                raise ValueError(f"索引页码异常 {target.name} 第 {len(out) + 1} 页")
            out.insert_pdf(src, from_page=page, to_page=page,
                           links=False, annots=False, widgets=False)
            out[-1].set_rotation((src[page].rotation + int(row["显示顺时针增加度数"])) % 360)
            label = row["标准或文件"] + " " + row["查阅内容"]
            if label != last:
                toc.append([1, f"{label}（原 PDF 第 {page + 1} 页起）", len(out)])
                last = label
        out.set_toc(toc)
        out.set_metadata({"title": target.stem})
        out.save(target, garbage=4, deflate=True)


def main():
    """@brief 在暂存目录内完成全部选编后再移至目标目录。"""
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("inputs", type=Path, nargs="+", help="本地原件 PDF 或目录，可给多个")
    cli.add_argument("--out", type=Path, default=REF, help="默认写至技能 references 目录")
    args = cli.parse_args()
    with (REF / "来源与页码.csv").open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    volumes = {name: list(part) for name, part in groupby(rows, lambda r: r["选编文件"])}
    for name in volumes:
        if Path(name).name != name or not name.endswith(".pdf"):
            raise SystemExit(f"选编文件名异常 {name}")
        if (args.out / name).exists():
            raise SystemExit(f"已存在 {name}，请用 --out 指定其他目录")
    sources = source_files(args.inputs, rows)
    args.out.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.out) as staging:
        for name, part in volumes.items():
            build_volume(Path(staging) / name, part, sources)
        for name, part in volumes.items():
            (Path(staging) / name).rename(args.out / name)
            print(f"{name}  {len(part)} 页")


if __name__ == "__main__":
    main()
