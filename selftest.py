# -*- coding: utf-8 -*-
"""自测：合成一个"时间戳全被改成今天"的图册 zip，跑完整流程，逐条断言。

跑法：  python selftest.py
退出码 0 = 全部通过。
"""

from __future__ import annotations

import hashlib
import io
import os
import shutil
import sys
import zipfile
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import photo_date_core as core          # noqa: E402

OUT = os.path.join(HERE, "_selftest")
BOGUS = (2026, 11, 28, 18, 30, 0)      # 模拟"修改日期变成今天"
results = []


def check(label: str, ok: bool, detail: str = "") -> None:
    results.append((label, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f"  -> {detail}" if detail else ""))


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def make_jpeg(shoot: dt.datetime | None) -> bytes:
    from PIL import Image
    im = Image.new("RGB", (24, 16), (110, 130, 150))
    buf = io.BytesIO()
    if shoot is None:
        im.save(buf, "JPEG", quality=60)
    else:
        exif = Image.Exif()
        exif[36867] = shoot.strftime("%Y:%m:%d %H:%M:%S")   # DateTimeOriginal
        exif[36868] = shoot.strftime("%Y:%m:%d %H:%M:%S")
        exif[306] = shoot.strftime("%Y:%m:%d %H:%M:%S")
        im.save(buf, "JPEG", quality=60, exif=exif.tobytes())
    return buf.getvalue()


def build_album(path: str) -> dict:
    """返回 {条目名: 期望的拍摄时间或 None}。"""
    t_exif = dt.datetime(2023, 11, 3, 9, 15, 43)      # 奇数秒，验证 2 秒截断
    t_cn = dt.datetime(2019, 6, 1, 8, 0, 0)
    entries = [
        ("IMG_20240512_123456.jpg", make_jpeg(t_exif), t_exif),
        ("子目录/微信图片_20210708112233.jpg", make_jpeg(None), dt.datetime(2021, 7, 8, 11, 22, 33)),
        ("中文名照片.jpg", make_jpeg(t_cn), t_cn),
        ("无EXIF.jpg", make_jpeg(None), None),
        ("坏文件.jpg", b"this is not an image at all", None),
        ("readme.txt", "not an image".encode(), None),
    ]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zi = zipfile.ZipInfo("子目录/", date_time=BOGUS)
        zi.external_attr = 0x10
        zf.writestr(zi, b"")
        for name, payload, _ in entries:
            zi = zipfile.ZipInfo(name, date_time=BOGUS)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(zi, payload)
    return {name: t for name, _, t in entries}


def main() -> int:
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(OUT)

    src = os.path.join(OUT, "album.zip")
    expected = build_album(src)
    print(f"合成图册：{src}\n")

    # ---------- 1. 扫描 ----------
    items = core.scan_zip(src)
    by_name = {it.name: it for it in items}
    print("扫描结果：")
    for it in items:
        print(f"  {it.index:>2}  {core.fmt_dos(it.orig_time)}  "
              f"{(it.shoot_time.strftime('%Y-%m-%d %H:%M:%S') if it.shoot_time else '—'):<20} "
              f"{it.source:<6} {it.name}  {it.note}")
    print()

    check("条目数 = 7（含 1 个目录项）", len(items) == 7, f"实际 {len(items)}")
    check("有 EXIF 的用 EXIF", by_name["IMG_20240512_123456.jpg"].source == core.SRC_EXIF,
          by_name["IMG_20240512_123456.jpg"].source)
    check("EXIF 优先于文件名（文件名写 2024，EXIF 是 2023）",
          by_name["IMG_20240512_123456.jpg"].shoot_time == dt.datetime(2023, 11, 3, 9, 15, 43),
          str(by_name["IMG_20240512_123456.jpg"].shoot_time))
    check("无 EXIF 时用中文文件名推断",
          by_name["子目录/微信图片_20210708112233.jpg"].shoot_time == dt.datetime(2021, 7, 8, 11, 22, 33),
          str(by_name["子目录/微信图片_20210708112233.jpg"].shoot_time))
    check("中文名条目未乱码", "中文名照片.jpg" in by_name)
    check("纯无来源的图不动",
          by_name["无EXIF.jpg"].source == core.SRC_ORIG and not by_name["无EXIF.jpg"].apply)
    check("坏图被容忍，不抛异常", by_name["坏文件.jpg"].source == core.SRC_ORIG)
    stats = core.summarize(items)
    check("统计：待改 3 项", stats["apply"] == 3, str(stats["apply"]))

    # ---------- 2. 写出 ----------
    src_hash = sha256(src)
    dst = os.path.join(OUT, "album_已修.zip")
    result = core.apply_zip(src, dst, items)
    print()
    check("输出文件已生成", os.path.isfile(dst))
    check("源包未被修改（sha256 一致）", sha256(src) == src_hash)
    check("没有残留 .part 半成品", not os.path.exists(dst + ".part"))
    check("条目数守恒", result.entries == 7, str(result.entries))
    check("改写 3 项 / 保持 4 项", (result.applied, result.kept) == (3, 4),
          f"{result.applied}/{result.kept}")

    # ---------- 3. 独立核对输出 zip 的时间戳 ----------
    print()
    with zipfile.ZipFile(dst) as zf:
        got = {i.filename: i.date_time for i in zf.infolist()}
        print("输出 zip 内的时间戳：")
        for name, dos in got.items():
            print(f"  {core.fmt_dos(dos)}  {name}")
    print()

    check("EXIF 图已改为 2023-11-03 09:15:42（43 秒按 DOS 精度截成 42）",
          got["IMG_20240512_123456.jpg"] == (2023, 11, 3, 9, 15, 42),
          str(got["IMG_20240512_123456.jpg"]))
    check("文件名推断图已改为 2021-07-08 11:22:32",
          got["子目录/微信图片_20210708112233.jpg"] == (2021, 7, 8, 11, 22, 32),
          str(got["子目录/微信图片_20210708112233.jpg"]))
    check("中文名图已改为 2019-06-01 08:00:00",
          got["中文名照片.jpg"] == (2019, 6, 1, 8, 0, 0),
          str(got["中文名照片.jpg"]))
    check("无来源的图保留原时间（未被瞎改）",
          got["无EXIF.jpg"] == BOGUS, str(got["无EXIF.jpg"]))
    check("非图片条目保留原时间", got["readme.txt"] == BOGUS, str(got["readme.txt"]))
    check("目录条目仍在", "子目录/" in got)

    # ---------- 4. 自检函数 ----------
    check_result = core.verify_zip(src, dst, items)
    check("内置自检通过（条目数/CRC/时间戳）", check_result["ok"],
          "; ".join(check_result["problems"][:3]))

    # ---------- 5. 取消勾选的效果 ----------
    for it in items:
        if it.name == "中文名照片.jpg":
            it.apply = False
    dst2 = os.path.join(OUT, "album_已修_少一项.zip")
    r2 = core.apply_zip(src, dst2, items)
    with zipfile.ZipFile(dst2) as zf:
        got2 = {i.filename: i.date_time for i in zf.infolist()}
    check("取消勾选的条目不写时间", got2["中文名照片.jpg"] == BOGUS, str(got2["中文名照片.jpg"]))
    check("其余仍正常改写", got2["IMG_20240512_123456.jpg"] == (2023, 11, 3, 9, 15, 42))
    check("计数同步为 2/5", (r2.applied, r2.kept) == (2, 5), f"{r2.applied}/{r2.kept}")

    # ---------- 6. 安全护栏 ----------
    print()
    try:
        core.apply_zip(src, src, items)
        check("拒绝覆盖源包", False, "没抛异常")
    except ValueError:
        check("拒绝覆盖源包", True)
    check("DOS 下界钳到 1980", core.to_dos(dt.datetime(1979, 5, 1, 12, 0, 0), BOGUS)
          == (1980, 5, 1, 12, 0, 0))
    check("坏时间元组被兜住", core.sanitize_dos((0, 0, 0, 0, 0, 0)) == (1980, 1, 1, 0, 0, 0),
          str(core.sanitize_dos((0, 0, 0, 0, 0, 0))))

    # ---------- 7. CSV ----------
    csv_path = core.write_csv(os.path.join(OUT, "report.csv"), items)
    with open(csv_path, encoding="utf-8-sig") as fh:
        lines = fh.read().splitlines()
    check("CSV 已导出且行数正确", len(lines) == 8, f"{len(lines)} 行")

    # ---------- 汇总 ----------
    failed = [r for r in results if not r[1]]
    print()
    print(f"===== {len(results) - len(failed)}/{len(results)} 通过 =====")
    if failed:
        for label, _, detail in failed:
            print(f"  未通过: {label}  {detail}")
    print(f"产物目录：{OUT}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
