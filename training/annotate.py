import argparse
import os
import tempfile
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

from .dataset import classes, images, label_rows


# 从已有采集组读图和标签，编辑器在缩放后的画布显示原图的归一化框。
class Editor:
    def __init__(self, group, names):
        self.names, self.group = names, group
        self.files = images(group / "images")
        if not self.files:
            raise ValueError("采集目录中没有图片")
        self.labels = group / "labels"
        self.labels.mkdir(exist_ok=True)
        self.index = next(
            (i for i, p in enumerate(self.files) if not (self.labels / (p.stem + ".txt")).exists()),
            0,
        )
        self.root = tk.Tk()
        self.canvas = tk.Canvas(self.root, highlightthickness=0)
        self.canvas.pack()
        row = ttk.Frame(self.root)
        row.pack(fill="x")
        self.choice = ttk.Combobox(row, values=names, state="readonly")
        self.choice.current(0)
        self.choice.pack(side="left")
        for name, action in [
            ("撤销末框", self.undo),
            ("保存并下一张", self.save),
            ("跳过", self.advance),
        ]:
            ttk.Button(row, text=name, command=action).pack(side="left")
        self.canvas.bind("<ButtonPress-1>", self.begin)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<ButtonRelease-1>", self.end)
        self.start = self.outline = None
        self.load()

    def load(self):
        path = self.files[self.index]
        with Image.open(path) as image:
            image.thumbnail(
                (
                    min(1200, self.root.winfo_screenwidth() - 32),
                    min(850, self.root.winfo_screenheight() - 130),
                )
            )
            self.w, self.h = image.size
            self.photo = ImageTk.PhotoImage(image)
        self.label = self.labels / (path.stem + ".txt")
        self.rows = label_rows(self.label, len(self.names)) if self.label.exists() else []
        self.root.title(f"{self.index + 1}/{len(self.files)}  {path.name}  ·  拖动绘制可见物体")
        self.redraw()

    def redraw(self):
        c = self.canvas
        c.configure(width=self.w, height=self.h)
        c.delete("all")
        c.create_image(0, 0, anchor="nw", image=self.photo)
        for cid, x, y, w, h in self.rows:
            x1, y1 = (x - w / 2) * self.w, (y - h / 2) * self.h
            c.create_rectangle(
                x1, y1, (x + w / 2) * self.w, (y + h / 2) * self.h, outline="lime", width=2
            )
            c.create_text(x1 + 2, y1 + 2, anchor="nw", fill="yellow", text=self.names[cid])

    def begin(self, event):
        self.start = (event.x, event.y)
        self.outline = self.canvas.create_rectangle(
            event.x, event.y, event.x, event.y, outline="yellow"
        )

    def drag(self, event):
        if self.start:
            self.canvas.coords(self.outline, *self.start, event.x, event.y)

    # 把鼠标拖动的两个角点换算成相对宽高，保证标注换到不同分辨率仍指向同一区域。
    def end(self, event):
        if not self.start:
            return
        x1, x2 = sorted((self.start[0], max(0, min(self.w, event.x))))
        y1, y2 = sorted((self.start[1], max(0, min(self.h, event.y))))
        if min(x2 - x1, y2 - y1) >= 2:
            self.rows.append(
                (
                    self.choice.current(),
                    (x1 + x2) / (2 * self.w),
                    (y1 + y2) / (2 * self.h),
                    (x2 - x1) / self.w,
                    (y2 - y1) / self.h,
                )
            )
        self.start = None
        self.redraw()

    def undo(self):
        if self.rows:
            self.rows.pop()
            self.redraw()

    def advance(self):
        if self.index + 1 == len(self.files):
            self.root.destroy()
        else:
            self.index += 1
            self.load()

    # 以 YOLO 标签格式写回当前图的所有框，撤销和保存是两步独立操作。
    def save(self):
        if not self.rows and not messagebox.askyesno("空标注", "确认这张图没有选定类别的目标？"):
            return
        with tempfile.NamedTemporaryFile("w", dir=self.labels, delete=False) as f:
            for cid, *box in self.rows:
                f.write(str(cid) + " " + " ".join(f"{v:.8f}" for v in box) + "\n")
        os.replace(f.name, self.label)
        self.advance()


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("group", type=Path)
    p.add_argument("--classes", type=Path, required=True)
    a = p.parse_args()
    Editor(a.group, classes(a.classes)).root.mainloop()
