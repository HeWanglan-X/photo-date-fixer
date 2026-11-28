# -*- coding: utf-8 -*-
"""GUI 冒烟测试：真建 Tk 窗口，走完「扫描 → 执行」两步，断言界面与产物。

跑法：  python gui_smoke.py
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import os
import sys
import time
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
GUI = os.path.join(HERE, "photo_date_tool.pyw")
ALBUM = os.path.join(HERE, "_selftest", "album.zip")
OUTZIP = os.path.join(HERE, "_selftest", "gui_out.zip")

results = []


def check(label, ok, detail=""):
    results.append((label, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {label}" + (f"  -> {detail}" if detail else ""))


def load_gui_module():
    loader = importlib.machinery.SourceFileLoader("pdt_gui", GUI)
    spec = importlib.util.spec_from_loader("pdt_gui", loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def pump(root, predicate, timeout=40.0):
    end = time.time() + timeout
    while time.time() < end:
        root.update()
        if predicate():
            return True
        time.sleep(0.02)
    return False


def main() -> int:
    if not os.path.isfile(ALBUM):
        print("先跑 selftest.py 生成合成图册")
        return 2
    if os.path.exists(OUTZIP):
        os.remove(OUTZIP)

    mod = load_gui_module()
    check("模块导入成功（含 ttk 主题探测）", hasattr(mod, "App"))

    root = tk.Tk()
    app = mod.App(root)
    root.update()
    check("窗口构建成功", root.winfo_exists() == 1)
    check("表格列数 = 7", len(app.tree["columns"]) == 7, str(len(app.tree["columns"])))
    check("初始状态：执行按钮禁用", str(app.btn_apply["state"]) == "disabled")

    # 让弹窗不阻塞
    mod.messagebox.askyesno = lambda *a, **k: True
    mod.messagebox.showinfo = lambda *a, **k: None
    mod.messagebox.showwarning = lambda *a, **k: None
    mod.messagebox.showerror = lambda *a, **k: None

    # ---- 扫描 ----
    app.src_path.set(ALBUM)
    app.dst_path.set(OUTZIP)
    app.do_scan()
    ok = pump(root, lambda: bool(app.items))
    check("扫描线程回填结果", ok, f"{len(app.items)} 项")
    check("表格行数 = 7", len(app.tree.get_children()) == 7,
          str(len(app.tree.get_children())))
    check("执行按钮已启用", str(app.btn_apply["state"]) == "normal",
          str(app.btn_apply["state"]))

    first = app.tree.get_children()[1]
    vals = app.tree.item(first, "values")
    check("表格显示拍摄时间与来源", vals[4].startswith("2023-11-03") and vals[5] == "EXIF",
          f"{vals[4]} / {vals[5]}")

    # ---- 双击切换 ----
    before = sum(1 for it in app.items if it.apply)
    target = next(it for it in app.items if it.shoot_time)
    target.apply = not target.apply
    app._refresh_row(target)
    app._update_stat()
    after = sum(1 for it in app.items if it.apply)
    check("勾选切换生效", after == before - 1, f"{before} → {after}")
    target.apply = True
    app._refresh_row(target)
    app._update_stat()
    root.update()

    # ---- 执行 ----
    app.do_apply()
    ok = pump(root, lambda: os.path.isfile(OUTZIP) and not app.busy, timeout=60)
    check("执行完成并生成输出 zip", ok and os.path.isfile(OUTZIP))

    import photo_date_core as core
    chk = core.verify_zip(ALBUM, OUTZIP, app.items)
    check("输出 zip 自检通过", chk["ok"], "; ".join(chk["problems"][:3]))

    log_text = app.log.get("1.0", "end")
    check("日志含自检通过记录", "自检通过" in log_text)
    check("日志提到不联网", "不联网" in log_text)

    root.destroy()
    failed = [r for r in results if not r[1]]
    print(f"\n===== {len(results) - len(failed)}/{len(results)} 通过 =====")
    for label, _, detail in failed:
        print(f"  未通过: {label}  {detail}")
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
