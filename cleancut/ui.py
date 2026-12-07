"""
CleanCut main window (tkinter).

Layout:
    left   - controls: folders, new background, options, actions, progress
    middle - list of images found in the input folder
    right  - "Original" preview (drag on it to draw the object box) and "Result" preview

Masks are cached per image, so changing only the background fill redraws the
result instantly without running the segmentation again.
"""

import time
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, filedialog, messagebox, ttk

import cv2
import numpy as np
from PIL import Image, ImageTk

from .compositing import apply_fill
from .files import list_images, read_image, save_png
from .segmentation import remove_background

BG, PANEL, ACCENT, MUTED, BOX_COLOR = "#f4f5f7", "#ffffff", "#4f46e5", "#6b7280", "#f59e0b"
FONT, FONT_BOLD = ("Segoe UI", 10), ("Segoe UI Semibold", 10)


def short_path(path):
    """Show only the last two parts of a long folder path."""
    return ".../" + "/".join(Path(path).parts[-2:])


def checkerboard(height, width, size=12):
    """Gray checkerboard used to show transparent areas on screen."""
    y, x = np.indices((height, width))
    tile = np.where((x // size + y // size) % 2, 205, 245).astype(np.uint8)
    return np.dstack([tile] * 3)


class CleanCutApp:
    def __init__(self, root):
        self.root = root
        root.title("CleanCut - Batch Background Removal")
        width, height = int(root.winfo_screenwidth() * 0.9), int(root.winfo_screenheight() * 0.85)
        root.geometry(f"{width}x{height}+20+20")
        root.minsize(1000, 600)
        root.configure(bg=BG)

        self.paths = []          # image files in the input folder
        self.masks = {}          # path -> alpha mask (cache)
        self.boxes = {}          # path -> (x, y, w, h) drawn by the user
        self.current = None      # path of the selected image
        self.image = None        # selected image (BGR)
        self.background = None   # picture for the "image" fill mode (BGR)
        self.fill_color = (255, 255, 255)
        self.output_dir = None
        self.output_chosen = False   # True once the user picks an output folder
        self.drag_start = None   # canvas point where a box drag started
        self.view_scale = 1.0    # canvas pixels per image pixel in the Original preview
        self.view_offset = (0, 0)

        self.fill_mode = tk.StringVar(value="transparent")
        self.iterations = tk.IntVar(value=5)
        self.feather = tk.DoubleVar(value=1.5)
        self.shadows = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Choose an input folder to begin.")

        self._build_controls()
        self._build_list()
        self._build_previews()

        self.fill_mode.trace_add("write", lambda *_: self.show_result())
        for var in (self.iterations, self.feather, self.shadows):
            var.trace_add("write", lambda *_: self.masks.clear())   # settings changed: recompute masks

    # ------------------------------------------------------------------ layout

    def _section(self, parent, title):
        ttk.Label(parent, text=title, font=FONT_BOLD, background=PANEL).pack(anchor="w", pady=(10, 2))

    def _build_controls(self):
        side = tk.Frame(self.root, bg=PANEL, padx=16, pady=8, width=270)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)

        style = ttk.Style()
        style.configure("TLabel", font=FONT, background=PANEL)
        style.configure("TRadiobutton", font=FONT, background=PANEL)
        style.configure("TCheckbutton", font=FONT, background=PANEL)
        style.configure("Accent.TButton", font=FONT_BOLD, foreground=ACCENT)

        self._section(side, "1. Folders")
        ttk.Button(side, text="Choose Input Folder", command=self.choose_input).pack(fill="x")
        self.input_label = ttk.Label(side, text="No folder selected", foreground=MUTED, wraplength=230)
        self.input_label.pack(anchor="w", pady=(2, 6))
        ttk.Button(side, text="Choose Output Folder", command=self.choose_output).pack(fill="x")
        self.output_label = ttk.Label(side, text="Default: <input>/cutouts", foreground=MUTED, wraplength=230)
        self.output_label.pack(anchor="w", pady=2)

        self._section(side, "2. New Background")
        for text, value in (("Transparent (PNG)", "transparent"), ("Solid color", "color"), ("Image", "image")):
            ttk.Radiobutton(side, text=text, value=value, variable=self.fill_mode).pack(anchor="w")
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Pick Color", command=self.choose_color).pack(side="left")
        self.swatch = tk.Label(row, width=4, bg="#ffffff", relief="solid", bd=1)
        self.swatch.pack(side="left", padx=8)
        ttk.Button(side, text="Pick Background Image", command=self.choose_background).pack(fill="x")
        self.bg_label = ttk.Label(side, text="None", foreground=MUTED, wraplength=230)
        self.bg_label.pack(anchor="w", pady=2)

        self._section(side, "3. Options")
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x")
        ttk.Label(row, text="GrabCut iterations").pack(side="left")
        ttk.Spinbox(row, from_=1, to=10, width=4, state="readonly", textvariable=self.iterations).pack(side="right")
        ttk.Label(side, text="Edge softness").pack(anchor="w", pady=(6, 0))
        ttk.Scale(side, from_=0, to=5, variable=self.feather).pack(fill="x")
        ttk.Checkbutton(side, text="Remove cast shadows", variable=self.shadows).pack(anchor="w", pady=4)

        self._section(side, "4. Run")
        ttk.Button(side, text="Preview Selected", command=self.preview_selected).pack(fill="x")
        ttk.Button(side, text="Reset Box to Auto", command=self.reset_box).pack(fill="x", pady=4)
        ttk.Button(side, text="Process All and Save", style="Accent.TButton",
                   command=self.process_all).pack(fill="x", pady=(4, 8))
        self.progress = ttk.Progressbar(side, mode="determinate")
        self.progress.pack(fill="x")
        ttk.Label(side, textvariable=self.status, foreground=MUTED, wraplength=230).pack(anchor="w", pady=6)

    def _build_list(self):
        frame = tk.Frame(self.root, bg=BG, padx=10, pady=10)
        frame.pack(side="left", fill="y")
        tk.Label(frame, text="Images", font=FONT_BOLD, bg=BG).pack(anchor="w")
        self.listbox = tk.Listbox(frame, width=24, font=FONT, activestyle="none", relief="flat",
                                  selectbackground=ACCENT, highlightthickness=0)
        self.listbox.pack(fill="y", expand=True)
        self.listbox.bind("<<ListboxSelect>>", self.on_select)

    def _build_previews(self):
        frame = tk.Frame(self.root, bg=BG, padx=6, pady=10)
        frame.pack(side="left", fill="both", expand=True)
        frame.columnconfigure((0, 1), weight=1, uniform="col")
        frame.rowconfigure(1, weight=1)

        tk.Label(frame, text="Original  (drag to draw the object box)", font=FONT_BOLD, bg=BG).grid(row=0, column=0, sticky="w")
        tk.Label(frame, text="Result", font=FONT_BOLD, bg=BG).grid(row=0, column=1, sticky="w")
        self.original_view = tk.Canvas(frame, bg=PANEL, highlightthickness=0, cursor="crosshair")
        self.result_view = tk.Canvas(frame, bg=PANEL, highlightthickness=0)
        self.original_view.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        self.result_view.grid(row=1, column=1, sticky="nsew", padx=(6, 0))

        self.original_view.bind("<Configure>", lambda e: self.show_original())
        self.result_view.bind("<Configure>", lambda e: self.show_result())
        self.original_view.bind("<ButtonPress-1>", self.on_drag_start)
        self.original_view.bind("<B1-Motion>", self.on_drag)
        self.original_view.bind("<ButtonRelease-1>", self.on_drag_end)

    # ------------------------------------------------------------ user actions

    def choose_input(self):
        folder = filedialog.askdirectory(title="Choose the folder of input images")
        if not folder:
            return
        self.paths = list_images(folder)
        self.masks.clear()
        self.boxes.clear()
        if not self.output_chosen:
            self.output_dir = Path(folder) / "cutouts"
        self.input_label.config(text=short_path(folder))
        self.output_label.config(text=short_path(self.output_dir))
        self.listbox.delete(0, "end")
        for path in self.paths:
            self.listbox.insert("end", path.name)
        self.status.set(f"{len(self.paths)} image(s) found.")
        if self.paths:
            self.listbox.selection_set(0)
            self.on_select()

    def choose_output(self):
        folder = filedialog.askdirectory(title="Choose where to save the results")
        if folder:
            self.output_dir = Path(folder)
            self.output_chosen = True
            self.output_label.config(text=short_path(folder))

    def choose_color(self):
        rgb, hex_color = colorchooser.askcolor(color=self.swatch.cget("bg"), title="Background color")
        if rgb:
            self.fill_color = tuple(int(v) for v in rgb)
            self.swatch.config(bg=hex_color)
            self.fill_mode.set("color")
            self.show_result()

    def choose_background(self):
        path = filedialog.askopenfilename(title="Background image",
                                          filetypes=[("Images", "*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp")])
        if path:
            self.background = read_image(path)
            self.bg_label.config(text=Path(path).name)
            self.fill_mode.set("image")
            self.show_result()

    def on_select(self, _event=None):
        selection = self.listbox.curselection()
        if not selection:
            return
        self.current = self.paths[selection[0]]
        self.image = read_image(self.current)
        self.show_original()
        self.show_result()

    def preview_selected(self):
        if self.current is None:
            return
        start = time.perf_counter()
        self.status.set("Processing...")
        self.root.update_idletasks()
        self.get_mask(self.current, self.image)
        self.status.set(f"{self.current.name}: done in {time.perf_counter() - start:.2f} s")
        self.show_result()

    def reset_box(self):
        if self.current is not None:
            self.boxes.pop(self.current, None)
            self.masks.pop(self.current, None)
            self.show_original()
            self.preview_selected()

    # ----------------------------------------------------- box drawing (mouse)

    def on_drag_start(self, event):
        if self.image is not None:
            self.drag_start = (event.x, event.y)

    def on_drag(self, event):
        if self.drag_start:
            self.original_view.delete("drag")
            self.original_view.create_rectangle(*self.drag_start, event.x, event.y,
                                                outline=BOX_COLOR, width=2, dash=(4, 2), tags="drag")

    def on_drag_end(self, event):
        """Convert the dragged rectangle to image pixels and segment again with it."""
        if not self.drag_start:
            return
        (x0, y0), (x1, y1) = self.drag_start, (event.x, event.y)
        self.drag_start = None
        ox, oy = self.view_offset
        to_image = lambda v, o: int((v - o) / self.view_scale)
        h, w = self.image.shape[:2]
        left, right = sorted((max(0, to_image(x0, ox)), min(w - 1, to_image(x1, ox))))
        top, bottom = sorted((max(0, to_image(y0, oy)), min(h - 1, to_image(y1, oy))))
        if right - left < 10 or bottom - top < 10:     # a click, not a drag
            self.show_original()
            return
        self.boxes[self.current] = (left, top, right - left, bottom - top)
        self.masks.pop(self.current, None)
        self.show_original()
        self.preview_selected()

    # ------------------------------------------------------------- processing

    def get_mask(self, path, image):
        """Return the cached mask of an image, computing it first if needed."""
        if path not in self.masks:
            self.masks[path] = remove_background(image, box=self.boxes.get(path),
                                                 iterations=self.iterations.get(),
                                                 feather=self.feather.get(),
                                                 shadows=self.shadows.get())
        return self.masks[path]

    def render(self, image, mask):
        return apply_fill(image, mask, self.fill_mode.get(), self.fill_color, self.background)

    def process_all(self):
        """Process every image one at a time, letting the window refresh between images."""
        if not self.paths:
            messagebox.showinfo("CleanCut", "Choose an input folder first.")
            return
        if self.fill_mode.get() == "image" and self.background is None:
            messagebox.showinfo("CleanCut", "Pick a background image first.")
            return
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.progress.config(maximum=len(self.paths), value=0)
        self.batch_start = time.perf_counter()
        self.root.after(10, self.process_next, 0)

    def process_next(self, index):
        if index == len(self.paths):
            elapsed = time.perf_counter() - self.batch_start
            self.status.set(f"Saved {len(self.paths)} image(s) to {self.output_dir} in {elapsed:.1f} s "
                            f"({elapsed / len(self.paths):.2f} s per image).")
            self.show_result()
            return
        path = self.paths[index]
        self.status.set(f"Processing {index + 1}/{len(self.paths)}: {path.name}")
        image = self.image if path == self.current else read_image(path)
        save_png(self.render(image, self.get_mask(path, image)), self.output_dir, path)
        self.listbox.delete(index)
        self.listbox.insert(index, f"✓ {path.name}")
        self.progress.config(value=index + 1)
        self.root.after(10, self.process_next, index + 1)

    # ---------------------------------------------------------------- display

    def draw(self, canvas, image):
        """Fit an image into a canvas, centered; return (scale, offset)."""
        canvas.delete("all")
        cw, ch = canvas.winfo_width(), canvas.winfo_height()
        h, w = image.shape[:2]
        scale = min(cw / w, ch / h)
        size = (max(1, int(w * scale)), max(1, int(h * scale)))
        rgb = cv2.cvtColor(cv2.resize(image, size, interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)
        canvas.photo = ImageTk.PhotoImage(Image.fromarray(rgb))   # keep a reference
        offset = ((cw - size[0]) // 2, (ch - size[1]) // 2)
        canvas.create_image(*offset, image=canvas.photo, anchor="nw")
        return scale, offset

    def show_original(self):
        if self.image is None:
            return
        self.view_scale, self.view_offset = self.draw(self.original_view, self.image)
        box = self.boxes.get(self.current)
        if box:
            x, y, w, h = (v * self.view_scale for v in box)
            ox, oy = self.view_offset
            self.original_view.create_rectangle(ox + x, oy + y, ox + x + w, oy + y + h,
                                                outline=BOX_COLOR, width=2)

    def show_result(self):
        canvas = self.result_view
        if self.current not in self.masks:
            canvas.delete("all")
            canvas.create_text(canvas.winfo_width() // 2, canvas.winfo_height() // 2, fill=MUTED, font=FONT,
                               text="Not processed yet.\nClick 'Preview Selected'." if self.image is not None else "")
            return
        result = self.render(self.image, self.masks[self.current])
        if result.shape[2] == 4:   # show transparency over a checkerboard
            a = result[..., 3:].astype(np.float32) / 255.0
            board = checkerboard(*result.shape[:2])
            result = (result[..., :3] * a + board * (1 - a)).astype(np.uint8)
        self.draw(canvas, result)
