# -*- coding: utf-8 -*-
"""图册拍摄日期修复 —— 图形界面。

双击本文件（或同目录的「启动工具.bat」）即可运行。
核心逻辑全部在 photo_date_core.py，本文件只负责交互与展示。
"""

from __future__ import annotations

import os
import queue
import sys
import threading
import traceback
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import photo_date_core as core

APP_TITLE = "图册拍摄日期修复 —— 本地工具（不联网）"

TAG_COLORS = {
    core.SRC_EXIF: "#1a7f37",
    core.SRC_XMP: "#0a6ebd",
    core.SRC_NAME: "#b26a00",
    core.SRC_ORIG: "#6b6b6b",
    core.SRC_BAD: "#c1121f",
    core.SRC_SKIP: "#9a9a9a",
}


def human_size(n: int) -> str:
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024.0
        if n < 1024:
            return f"{n:.1f} {unit}"
    return f"{n:.1f} TB"


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.items: list = []
        self.src_path = tk.StringVar()
        self.dst_path = tk.StringVar()
        self.opt_xmp = tk.BooleanVar(value=True)
        self.opt_name = tk.BooleanVar(value=True)
        self.msgq: queue.Queue = queue.Queue()
        self.busy = False

        root.title(APP_TITLE)
        root.geometry("1080x680")
        root.minsize(900, 620)

        self._build_ui()
        self._poll_queue()
        root.after(200, self._startup_note)

    # ------------------------------------------------------------------ UI --

    def _build_ui(self) -> None:
        pad = dict(padx=8, pady=4)
        outer = ttk.Frame(self.root, padding=10)
        outer.pack(fill="both", expand=True)

        # 源文件
        row = ttk.Frame(outer)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="图册压缩包：", width=12).pack(side="left")
        ttk.Entry(row, textvariable=self.src_path).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="浏览…", command=self.pick_src, width=8).pack(side="left", padx=(6, 0))

        # 输出文件
        row = ttk.Frame(outer)
        row.pack(fill="x", **pad)
        ttk.Label(row, text="输出到：", width=12).pack(side="left")
        ttk.Entry(row, textvariable=self.dst_path).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="另存为…", command=self.pick_dst, width=8).pack(side="left", padx=(6, 0))

        # 选项 + 操作
        row = ttk.Frame(outer)
        row.pack(fill="x", **pad)
        ttk.Checkbutton(row, text="EXIF 缺失时读 XMP", variable=self.opt_xmp).pack(side="left")
        ttk.Checkbutton(row, text="EXIF/XMP 都缺失时用文件名推断",
                        variable=self.opt_name).pack(side="left", padx=(12, 0))

        # 按钮从右往左装，视觉上才是 ① ② ③
        self.btn_apply = ttk.Button(row, text="③ 执行修改", command=self.do_apply,
                                    width=14, state="disabled")
        self.btn_apply.pack(side="right", padx=(0, 6))
        self.btn_csv = ttk.Button(row, text="② 导出 CSV 报告", command=self.do_csv,
                                  width=16, state="disabled")
        self.btn_csv.pack(side="right", padx=(0, 6))
        self.btn_scan = ttk.Button(row, text="① 扫描预览", command=self.do_scan, width=14)
        self.btn_scan.pack(side="right")

        # 进度条
        self.progress = ttk.Progressbar(outer, mode="determinate", maximum=100)
        self.progress.pack(fill="x", padx=8, pady=(2, 6))

        # 状态栏：先占住底部，窗口缩小时不会被挤出
        self.status = tk.StringVar(value="选择一个 .zip 图册，然后点「① 扫描预览」。")
        ttk.Label(outer, textvariable=self.status, anchor="w").pack(
            side="bottom", fill="x", pady=(4, 0))

        # 日志：同样贴底
        logf = ttk.LabelFrame(outer, text="日志")
        logf.pack(side="bottom", fill="x", pady=(8, 4))
        self.log = tk.Text(logf, height=6, wrap="word", state="disabled",
                           font=("Consolas", 9))
        lsb = ttk.Scrollbar(logf, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=lsb.set)
        self.log.pack(side="left", fill="both", expand=True)
        lsb.pack(side="right", fill="y")

        # 表格：吃掉剩余空间
        table = ttk.Frame(outer)
        table.pack(fill="both", expand=True)

        cols = ("idx", "name", "size", "orig", "shoot", "source", "applied")
        heads = {"idx": "#", "name": "文件（zip 内路径）", "size": "大小",
                 "orig": "zip 原时间", "shoot": "拍摄时间", "source": "来源",
                 "applied": "是否修改"}
        widths = {"idx": 45, "name": 420, "size": 80, "orig": 140,
                  "shoot": 140, "source": 70, "applied": 75}

        self.tree = ttk.Treeview(table, columns=cols, show="headings", height=14)
        for c in cols:
            self.tree.heading(c, text=heads[c])
            anchor = "w" if c == "name" else "center"
            self.tree.column(c, width=widths[c], anchor=anchor,
                             stretch=(c == "name"))
        for src, color in TAG_COLORS.items():
            self.tree.tag_configure(src, foreground=color)

        vsb = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(table, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        self.tree.bind("<Double-1>", self.toggle_row)

    # --------------------------------------------------------------- 交互 --

    def _startup_note(self) -> None:
        self.logln("提示：表格里双击任意一行 = 切换该文件是否要改（✓ / 空）。")
        try:
            import PIL
            self.logln(f"Pillow {PIL.__version__} 就绪，Python {sys.version.split()[0]}")
        except ImportError:
            self.logln("警告：未安装 Pillow，无法读取 EXIF，只能靠文件名推断。")
        self.logln("本工具不联网：照片像素不离开本机，也不上传任何地方。")

    def logln(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", text.rstrip() + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def pick_src(self) -> None:
        path = filedialog.askopenfilename(
            title="选择图册压缩包",
            filetypes=[("压缩包", "*.zip"), ("所有文件", "*.*")],
        )
        if not path:
            return
        self.src_path.set(path)
        self.dst_path.set(core.default_output_path(path))
        self.items = []
        self._fill_table([])
        self.btn_csv.configure(state="disabled")
        self.btn_apply.configure(state="disabled")
        self.status.set(f"已选择：{os.path.basename(path)}　点「① 扫描预览」开始。")

    def pick_dst(self) -> None:
        init = self.dst_path.get() or core.default_output_path(self.src_path.get() or "album.zip")
        path = filedialog.asksaveasfilename(
            title="输出压缩包另存为",
            defaultextension=".zip",
            initialfile=os.path.basename(init),
            initialdir=os.path.dirname(init) or None,
            filetypes=[("压缩包", "*.zip")],
        )
        if path:
            self.dst_path.set(path)

    def toggle_row(self, event) -> None:
        row = self.tree.identify_row(event.y)
        if not row or self.busy:
            return
        item = self.items[int(row)]
        if not item.shoot_time:
            return
        if item.source == core.SRC_BAD:
            self.status.set("该条时间落在未来，属于可疑数据，不予应用。")
            return
        item.apply = not item.apply
        self._refresh_row(item)
        self._update_stat()

    # --------------------------------------------------------------- 任务 --

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.btn_scan.configure(state=state)
        if busy:
            self.btn_apply.configure(state="disabled")
            self.btn_csv.configure(state="disabled")
        else:
            has = bool(self.items)
            self.btn_csv.configure(state="normal" if has else "disabled")
            can = any(it.apply and it.shoot_time for it in self.items)
            self.btn_apply.configure(state="normal" if can else "disabled")

    def do_scan(self) -> None:
        src = self.src_path.get().strip()
        if not src or not os.path.isfile(src):
            messagebox.showwarning("缺少输入", "请先选择一个存在的 .zip 图册。")
            return
        if not self.dst_path.get().strip():
            self.dst_path.set(core.default_output_path(src))

        self.items = []
        self._fill_table([])
        self.progress.configure(value=0)
        self._set_busy(True)
        self.status.set("正在扫描（只读，不解压到磁盘）…")
        self.logln(f"开始扫描：{src}")

        use_xmp = self.opt_xmp.get()
        use_name = self.opt_name.get()

        def work():
            try:
                items = core.scan_zip(
                    src, use_xmp=use_xmp, use_filename=use_name,
                    progress=lambda i, n, name: self.msgq.put(("progress", i, n)),
                )
                self.msgq.put(("scan_done", items))
            except Exception as exc:
                self.msgq.put(("error", "扫描失败", exc, traceback.format_exc()))

        threading.Thread(target=work, daemon=True).start()

    def do_csv(self) -> None:
        if not self.items:
            return
        init = os.path.join(os.path.dirname(self.src_path.get() or "."), "拍摄日期报告.csv")
        path = filedialog.asksaveasfilename(
            title="导出扫描报告", defaultextension=".csv",
            initialfile=os.path.basename(init), initialdir=os.path.dirname(init) or None,
            filetypes=[("CSV", "*.csv")],
        )
        if not path:
            return
        try:
            out = core.write_csv(path, self.items)
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc))
            return
        self.logln(f"报告已导出：{out}")
        self.status.set("报告已导出。")

    def do_apply(self) -> None:
        src = self.src_path.get().strip()
        dst = self.dst_path.get().strip() or core.default_output_path(src)
        if not os.path.isfile(src):
            messagebox.showwarning("缺少输入", "源压缩包不存在。")
            return
        if os.path.abspath(src).lower() == os.path.abspath(dst).lower():
            messagebox.showerror("路径冲突", "输出文件不能与源压缩包同名，否则会覆盖原包。")
            return

        n = sum(1 for it in self.items if it.apply and it.shoot_time)
        if n == 0:
            messagebox.showwarning("无可修改项", "没有任何条目被标记为要修改。")
            return
        if os.path.exists(dst):
            if not messagebox.askyesno("文件已存在", f"{os.path.basename(dst)} 已存在，覆盖吗？"):
                return

        if not messagebox.askyesno(
            "确认写入",
            f"将为 {n} 个条目写入拍摄时间。\n\n"
            f"源包（不会被修改）：{src}\n输出（新文件）：{dst}\n\n继续？",
        ):
            return

        self.progress.configure(value=0)
        self._set_busy(True)
        self.status.set("正在写出新压缩包…")
        snapshot = list(self.items)

        def work():
            try:
                result = core.apply_zip(
                    src, dst, snapshot,
                    progress=lambda i, t, name: self.msgq.put(("progress", i, t)),
                )
                check = core.verify_zip(src, dst, snapshot)
                self.msgq.put(("apply_done", result, check))
            except Exception as exc:
                self.msgq.put(("error", "写出失败", exc, traceback.format_exc()))

        threading.Thread(target=work, daemon=True).start()

    # --------------------------------------------------------------- 队列 --

    def _poll_queue(self) -> None:
        try:
            while True:
                msg = self.msgq.get_nowait()
                kind = msg[0]

                if kind == "progress":
                    _, i, total = msg
                    self.progress.configure(value=(100.0 * i / total) if total else 0)

                elif kind == "scan_done":
                    self.items = msg[1]
                    self._fill_table(self.items)
                    self._set_busy(False)
                    self.progress.configure(value=100)
                    stats = core.summarize(self.items)
                    self.logln(
                        f"扫描完成：图片 {stats['total']} 张 —— "
                        f"EXIF {stats[core.SRC_EXIF]} / XMP {stats[core.SRC_XMP]} / "
                        f"文件名 {stats[core.SRC_NAME]} / 无来源 {stats[core.SRC_ORIG]} / "
                        f"可疑 {stats[core.SRC_BAD]}；非图片或目录 {stats[core.SRC_SKIP]} 项。"
                    )
                    self.logln(f"默认勾选可修改 {stats['apply']} 项。核对无误后点「③ 执行修改」。")
                    self.status.set(
                        f"扫描完成：{stats['apply']} 项将被修改。双击某行可切换是否修改。")

                elif kind == "apply_done":
                    result, check = msg[1], msg[2]
                    self._set_busy(False)
                    self.progress.configure(value=100)
                    self.logln(f"已写出：{result.dst}")
                    self.logln(f"条目 {result.entries} 个，改写时间 {result.applied} 个，"
                               f"保持原时间 {result.kept} 个。")
                    if check["ok"]:
                        self.logln(f"自检通过：{check['entries']} 个条目全部核对一致"
                                   f"（条目数、内容 CRC、目标时间戳）。")
                        self.status.set("完成，自检通过。源压缩包未被修改。")
                        messagebox.showinfo(
                            "完成",
                            f"已生成新压缩包：\n{result.dst}\n\n"
                            f"改写时间 {result.applied} 项，保持原样 {result.kept} 项。\n"
                            f"自检通过（{check['entries']} 条目全部核对一致）。\n\n"
                            f"源压缩包没有被修改。",
                        )
                    else:
                        self.logln("自检发现异常：")
                        for p in check["problems"][:20]:
                            self.logln("  - " + p)
                        self.status.set(f"完成但自检有 {len(check['problems'])} 处异常，请看日志。")
                        messagebox.showwarning(
                            "完成，但自检有异常",
                            f"输出文件：{result.dst}\n\n"
                            + "\n".join(check["problems"][:10])
                            + "\n\n请把日志发我看看。",
                        )

                elif kind == "error":
                    _, title, exc, tb = msg
                    self._set_busy(False)
                    self.progress.configure(value=0)
                    self.logln(f"{title}：{exc}")
                    for line in tb.strip().splitlines()[-6:]:
                        self.logln("  " + line)
                    self.status.set(f"{title}，详见日志。")
                    messagebox.showerror(title, f"{exc}\n\n（详细堆栈已写入下方日志）")
        except queue.Empty:
            pass
        self.root.after(80, self._poll_queue)

    # --------------------------------------------------------------- 表格 --

    def _fill_table(self, items) -> None:
        self.tree.delete(*self.tree.get_children())
        for it in items:
            self.tree.insert("", "end", iid=str(it.index), tags=(it.source,),
                             values=self._row_values(it))
        if not items:
            self.status.set("尚无扫描结果。")

    def _row_values(self, it) -> tuple:
        return (
            it.index,
            it.name,
            human_size(it.size) if not it.is_dir else "<目录>",
            core.fmt_dos(it.orig_time),
            it.shoot_time.strftime("%Y-%m-%d %H:%M:%S") if it.shoot_time else "—",
            it.source,
            "✓" if (it.apply and it.shoot_time) else "",
        )

    def _refresh_row(self, it) -> None:
        iid = str(it.index)
        if self.tree.exists(iid):
            self.tree.item(iid, values=self._row_values(it), tags=(it.source,))

    def _update_stat(self) -> None:
        n = sum(1 for it in self.items if it.apply and it.shoot_time)
        self.status.set(f"已勾选 {n} 项将被修改（双击行可切换）。")
        self.btn_apply.configure(state="normal" if n else "disabled")


def main() -> None:
    root = tk.Tk()
    try:
        style = ttk.Style()
        if "vista" in style.theme_names():
            style.theme_use("vista")
    except tk.TclError:
        pass
    app = App(root)

    # 支持把 zip 直接拖到启动器上：带参数进来就自动填好并扫描
    if len(sys.argv) > 1 and os.path.isfile(sys.argv[1]):
        target = sys.argv[1]
        app.src_path.set(target)
        app.dst_path.set(core.default_output_path(target))
        root.after(300, app.do_scan)

    root.mainloop()


if __name__ == "__main__":
    main()
