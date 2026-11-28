# -*- coding: utf-8 -*-
"""图册拍摄日期修复 —— 核心引擎。

职责：从一个 zip 图册里逐张读出拍摄时间（EXIF → XMP → 文件名），
然后把该时间写进新 zip 中每个条目的时间戳字段（MS-DOS date/time）。

设计约束（重要）：
  * 只读源 zip，绝不修改、绝不覆盖；输出永远是一个新文件。
  * 全程本地运算，不联网；像素数据不外发、不落盘。
  * 不依赖 exiftool，只依赖 Pillow（读 EXIF）。
  * 单个条目失败不静默丢弃 —— 整个操作中止并删除半成品。

zip 时间戳的现实限制（写进用户可见说明）：
  * MS-DOS 时间精度 2 秒，1979 年以前无法表示（下界钳到 1980-01-01）。
  * zip 里的时间是"无时区挂钟时间"，本工具按原样搬运，不做时区换算。
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import os
import re
import zipfile
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional, Sequence

# --------------------------------------------------------------------------- #
# 常量
# --------------------------------------------------------------------------- #

IMAGE_EXTS = frozenset({
    ".jpg", ".jpeg", ".jpe", ".jfif", ".png", ".webp",
    ".tif", ".tiff", ".heic", ".heif", ".bmp", ".gif", ".avif",
})

SRC_EXIF = "EXIF"
SRC_XMP = "XMP"
SRC_NAME = "文件名"
SRC_ORIG = "原值"
SRC_SKIP = "跳过"
SRC_BAD = "可疑"

# EXIF 标签号
TAG_DATETIME = 306
TAG_DATETIME_ORIGINAL = 36867
TAG_DATETIME_DIGITIZED = 36868
IFD_EXIF = 0x8769

Progress = Optional[Callable[[int, int, str], None]]


# --------------------------------------------------------------------------- #
# 数据结构
# --------------------------------------------------------------------------- #

@dataclass
class Item:
    """zip 内一个条目的扫描结论。"""
    index: int
    name: str
    is_dir: bool
    size: int
    orig_time: tuple                 # zip 原始 date_time
    shoot_time: Optional[dt.datetime] = None
    source: str = SRC_ORIG
    note: str = ""
    apply: bool = False              # 是否把 shoot_time 写进输出 zip

    @property
    def target(self) -> Optional[dt.datetime]:
        return self.shoot_time if self.apply else None


@dataclass
class ApplyResult:
    dst: str
    applied: int
    kept: int
    entries: int
    errors: list = field(default_factory=list)


# --------------------------------------------------------------------------- #
# 日期解析
# --------------------------------------------------------------------------- #

# 同时兼容 EXIF 的 "2024:05:12 12:34:56" 和 XMP 的 "2024-05-12T12:34:56"
_DT_RE = re.compile(r"(\d{4})[-:/.](\d{1,2})[-:/.](\d{1,2})[ T](\d{1,2}):(\d{1,2}):(\d{1,2})")


def _build(y: int, mo: int, d: int, h: int, mi: int, s: int) -> Optional[dt.datetime]:
    """构造 datetime，越界一律返回 None（宁可判无，不产出假日期）。"""
    if not (1900 <= y <= 2107):
        return None
    if not (1 <= mo <= 12 and 1 <= d <= 31):
        return None
    if not (0 <= h <= 23 and 0 <= mi <= 59 and 0 <= s <= 59):
        return None
    try:
        return dt.datetime(y, mo, d, h, mi, s)
    except ValueError:      # 2 月 30 日之类
        return None


def parse_datetime_string(value) -> Optional[dt.datetime]:
    if value is None:
        return None
    if isinstance(value, bytes):
        value = value.decode("ascii", "ignore")
    text = str(value).strip().strip("\x00")
    if not text or text.startswith("0000"):
        return None
    m = _DT_RE.search(text)
    if not m:
        return None
    return _build(*(int(g) for g in m.groups()))


# --------------------------------------------------------------------------- #
# 三级来源：EXIF → XMP → 文件名
# --------------------------------------------------------------------------- #

class NoPillowError(Exception):
    """Pillow 缺失或无法解析该格式。"""


_HEIC_MAGIC = (b"ftypheic", b"ftypheix", b"ftyphevc", b"ftypmif1", b"ftypmsf1", b"ftypavif")


def _exif_time(data: bytes):
    """返回 (datetime|None, 说明)。抛 NoPillowError 表示连像素都读不了。"""
    try:
        from PIL import Image            # 延迟导入：无 Pillow 时也允许 GUI 起来
    except ImportError as exc:           # pragma: no cover
        raise NoPillowError("未安装 Pillow，无法读取 EXIF") from exc

    head = data[:64]
    if any(magic in head for magic in _HEIC_MAGIC):
        raise NoPillowError("HEIC/AVIF 需额外安装 pillow-heif")

    try:
        image = Image.open(io.BytesIO(data))
    except Exception as exc:
        raise NoPillowError(f"无法解析图像（{type(exc).__name__}）") from exc

    try:
        with image:
            try:
                exif = image.getexif()
            except Exception:
                return None, "无 EXIF"
            if exif is None or len(exif) == 0:
                return None, "无 EXIF"

            sub: dict = {}
            try:
                sub = exif.get_ifd(IFD_EXIF) or {}
            except Exception:
                sub = {}

            # 优先级：拍摄 > 数字化 > 通用修改时间
            for tag, label in (
                (TAG_DATETIME_ORIGINAL, "DateTimeOriginal"),
                (TAG_DATETIME_DIGITIZED, "DateTimeDigitized"),
                (TAG_DATETIME, "DateTime"),
            ):
                raw = sub.get(tag)
                if raw is None:
                    raw = exif.get(tag)
                parsed = parse_datetime_string(raw)
                if parsed:
                    return parsed, f"EXIF {label}"
            return None, "EXIF 中无日期字段"
    except NoPillowError:
        raise
    except Exception as exc:
        return None, f"EXIF 读取异常：{exc}"


# XMP 里可当作拍摄时间的键（ModifyDate 不算拍摄时间，故意不取）
_XMP_KEYS = ("xmp:CreateDate", "photoshop:DateCreated", "exif:DateTimeOriginal")
_XMP_VAL = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})[T ](\d{1,2}):(\d{1,2}):(\d{1,2})")


def _xmp_time(data: bytes) -> Optional[dt.datetime]:
    head = data[:512 * 1024].decode("latin-1", "replace")
    if "xmp" not in head.lower():
        return None
    for key in _XMP_KEYS:
        pos = head.find(key)
        if pos < 0:
            continue
        m = _XMP_VAL.search(head[pos:pos + 240])
        if m:
            return _build(*(int(g) for g in m.groups()))
    return None


# 微信/相机等常见文件名里的时间
_EPOCH_RE = re.compile(r"(?:mmexport|wx_camera_|microMsg\.|wechat_)(1[0-9]{12})")
_STAMP_RE = re.compile(
    r"(?<!\d)(19\d{2}|20\d{2})[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])"
    r"[-_. T]?([01]\d|2[0-3])[-_.:]?([0-5]\d)[-_.:]?([0-5]\d)(?!\d)"
)


def parse_name_time(name: str) -> Optional[dt.datetime]:
    base = os.path.basename(name)

    m = _EPOCH_RE.search(base)
    if m:
        try:
            return dt.datetime.fromtimestamp(int(m.group(1)) / 1000.0)
        except (OverflowError, OSError, ValueError):
            pass

    m = _STAMP_RE.search(base)
    if m:
        return _build(*(int(g) for g in m.groups()))
    return None


def detect(data: bytes, name: str, *, use_xmp: bool = True,
           use_filename: bool = True):
    """返回 (datetime|None, source, note)。"""
    notes = []

    try:
        shot, note = _exif_time(data)
    except NoPillowError as exc:
        shot, note = None, str(exc)
        notes.append(note)
    else:
        if shot:
            return shot, SRC_EXIF, note
        notes.append(note)

    if use_xmp:
        shot = _xmp_time(data)
        if shot:
            return shot, SRC_XMP, "XMP CreateDate"

    if use_filename:
        shot = parse_name_time(name)
        if shot:
            return shot, SRC_NAME, "由文件名推断"

    return None, SRC_ORIG, "；".join(n for n in notes if n) or "无可用拍摄时间"


# --------------------------------------------------------------------------- #
# zip 条目名还原（中文乱码修正）
# --------------------------------------------------------------------------- #

def entry_name(info: zipfile.ZipInfo) -> str:
    """还原条目名。Windows 压缩工具常用 GBK 且不设 UTF-8 标志位，
    Python 会按 cp437 解成乱码，这里尝试用原始字节回到中文。"""
    if info.flag_bits & 0x800:            # 已标记 UTF-8，可信
        return info.filename
    try:
        raw = info.filename.encode("cp437")
    except UnicodeEncodeError:
        return info.filename
    if not raw or all(b < 0x80 for b in raw):
        return info.filename
    for enc in ("utf-8", "gbk", "big5"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return info.filename


# --------------------------------------------------------------------------- #
# MS-DOS 时间戳
# --------------------------------------------------------------------------- #

def _clamp_int(value, low: int, high: int, default: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return min(max(number, low), high)


def sanitize_dos(date_time: Sequence) -> tuple:
    """把任意 date_time 变成 zip 能安全写入的 6 元组（月/日为 0 的坏数据也兜住）。"""
    try:
        year, month, day, hour, minute, second = (tuple(date_time) + (0,) * 6)[:6]
    except Exception:
        return (1980, 1, 1, 0, 0, 0)
    return (
        _clamp_int(year, 1980, 2107, 1980),
        _clamp_int(month, 1, 12, 1),
        _clamp_int(day, 1, 31, 1),
        _clamp_int(hour, 0, 23, 0),
        _clamp_int(minute, 0, 59, 0),
        _clamp_int(second, 0, 58, 0) & ~1,     # DOS 只存偶数秒
    )


def to_dos(value: Optional[dt.datetime], fallback: Sequence) -> tuple:
    if value is None:
        return sanitize_dos(fallback)
    return sanitize_dos((value.year, value.month, value.day,
                         value.hour, value.minute, value.second))


def fmt_dos(date_time: Sequence) -> str:
    try:
        y, mo, d, h, mi, s = sanitize_dos(date_time)
    except Exception:                                   # pragma: no cover
        return "—"
    if y <= 1980 and mo <= 1 and d <= 1:
        return "—"
    return f"{y:04d}-{mo:02d}-{d:02d} {h:02d}:{mi:02d}:{s:02d}"


# --------------------------------------------------------------------------- #
# 扫描
# --------------------------------------------------------------------------- #

def scan_zip(zip_path: str, *, use_xmp: bool = True, use_filename: bool = True,
             max_entry_bytes: int = 128 * 1024 * 1024,
             progress: Progress = None) -> list:
    """扫描整个 zip，返回 Item 列表（不写任何文件、不落盘解压）。"""
    items = []
    with zipfile.ZipFile(zip_path) as zf:
        infos = zf.infolist()
        total = len(infos)
        for i, info in enumerate(infos):
            if progress:
                progress(i, total, info.filename)
            name = entry_name(info)
            item = Item(index=i, name=name, is_dir=info.is_dir(),
                        size=info.file_size, orig_time=info.date_time)
            ext = os.path.splitext(name)[1].lower()

            if item.is_dir:
                item.source, item.note = SRC_SKIP, "目录"
                items.append(item)
                continue
            if ext not in IMAGE_EXTS:
                item.source, item.note = SRC_SKIP, "非图片"
                items.append(item)
                continue
            if item.size > max_entry_bytes:
                item.source, item.note = SRC_SKIP, f"超过 {max_entry_bytes // 1048576} MB，跳过"
                items.append(item)
                continue

            try:
                data = zf.read(info)
            except Exception as exc:
                item.source, item.note = SRC_SKIP, f"读取失败：{exc}"
                items.append(item)
                continue

            shot, source, note = detect(data, name,
                                        use_xmp=use_xmp, use_filename=use_filename)
            item.shoot_time, item.source, item.note = shot, source, note

            if shot is None:
                item.apply = False
            elif shot > dt.datetime.now() + dt.timedelta(days=1):
                item.source = SRC_BAD
                item.note = f"{note}；时间在未来，默认不应用"
                item.apply = False
            else:
                item.apply = True

            items.append(item)
        if progress:
            progress(total, total, "")
    return items


def summarize(items: Iterable[Item]) -> dict:
    stats = {k: 0 for k in (SRC_EXIF, SRC_XMP, SRC_NAME, SRC_ORIG, SRC_BAD, SRC_SKIP)}
    apply_n = 0
    for it in items:
        stats[it.source] = stats.get(it.source, 0) + 1
        if it.apply and it.shoot_time:
            apply_n += 1
    stats["apply"] = apply_n
    stats["total"] = stats[SRC_EXIF] + stats[SRC_XMP] + stats[SRC_NAME] + \
        stats[SRC_ORIG] + stats[SRC_BAD]
    return stats


# --------------------------------------------------------------------------- #
# 写出新 zip
# --------------------------------------------------------------------------- #

def apply_zip(src: str, dst: str, items: Sequence[Item],
              progress: Progress = None) -> ApplyResult:
    """把 items 里的目标时间写进新 zip。任何条目失败 → 删半成品并抛错。"""
    src_abs, dst_abs = os.path.abspath(src), os.path.abspath(dst)
    if src_abs.lower() == dst_abs.lower():
        raise ValueError("输出不能覆盖源压缩包，请换一个文件名")

    by_index = {it.index: it for it in items}
    tmp = dst_abs + ".part"
    applied = kept = entries = 0

    try:
        with zipfile.ZipFile(src_abs) as zin:
            infos = zin.infolist()
            total = len(infos)
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zout:
                zout.comment = zin.comment
                for i, info in enumerate(infos):
                    if progress:
                        progress(i, total, info.filename)
                    item = by_index.get(i)
                    target = item.target if item else None
                    dos = to_dos(target, info.date_time)

                    payload = b"" if info.is_dir() else zin.read(info)

                    zi = zipfile.ZipInfo(
                        filename=item.name if item else entry_name(info),
                        date_time=dos,
                    )
                    zi.compress_type = info.compress_type
                    zi.external_attr = info.external_attr
                    zi.internal_attr = info.internal_attr
                    zi.create_system = info.create_system
                    zout.writestr(zi, payload)

                    entries += 1
                    if target:
                        applied += 1
                    else:
                        kept += 1
                if progress:
                    progress(total, total, "")
        os.replace(tmp, dst_abs)
    except BaseException:
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise

    return ApplyResult(dst=dst_abs, applied=applied, kept=kept, entries=entries)


def verify_zip(src: str, dst: str, items: Sequence[Item]) -> dict:
    """事后自证：条目数一致、内容 CRC 一致、目标条目时间戳确实改到位。"""
    problems = []
    by_index = {it.index: it for it in items}
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst) as b:
        ia, ib = a.infolist(), b.infolist()
        if len(ia) != len(ib):
            problems.append(f"条目数不一致：源 {len(ia)} → 新 {len(ib)}")
        else:
            for i, (x, y) in enumerate(zip(ia, ib)):
                if x.file_size != y.file_size:
                    problems.append(f"[{i}] {x.filename} 大小变了 {x.file_size}→{y.file_size}")
                elif x.CRC != y.CRC:
                    problems.append(f"[{i}] {x.filename} 内容 CRC 不一致")
                item = by_index.get(i)
                if item is not None and item.target:
                    want = to_dos(item.target, x.date_time)
                    if tuple(y.date_time) != tuple(want):
                        problems.append(
                            f"[{i}] {x.filename} 时间戳期望 {fmt_dos(want)} 实际 {fmt_dos(y.date_time)}")
        return {"ok": not problems, "problems": problems, "entries": len(ib)}


def write_csv(path: str, items: Sequence[Item]) -> str:
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["序号", "文件名", "大小(字节)", "zip原时间",
                         "拍摄时间", "来源", "是否应用", "备注"])
        for it in items:
            writer.writerow([
                it.index, it.name, it.size, fmt_dos(it.orig_time),
                it.shoot_time.strftime("%Y-%m-%d %H:%M:%S") if it.shoot_time else "",
                it.source, "是" if it.apply and it.shoot_time else "否", it.note,
            ])
    return os.path.abspath(path)


def default_output_path(src: str) -> str:
    root, ext = os.path.splitext(os.path.abspath(src))
    return f"{root}_已修{ext or '.zip'}"
