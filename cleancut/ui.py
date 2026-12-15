"""
CleanCut main window (tkinter).

Layout:
    left   - five steps: choose photos, background, adjustments,
             remove backgrounds, review and save
    middle - "Photos": plain list of the input files (no previews)
             "Results": the processed photos only, each with a thumbnail of its
             cut-out and a tick box (ticked photos are saved, unticked are discarded)
    right  - "Original" preview (draw the object box on it) and "Result" preview

Every photo starts without an object box. The user draws one on the Original
preview, or clicks "Auto-detect box"; the photo is cut out as soon as it has a box.
"Save" writes only the photos that are still ticked in the Results list.
Masks are cached per image, so changing only the background fill redraws instantly.
The cut options (GrabCut, edge softness, cast shadows) and the background belong to each
photo: the controls show those of the selected photo, and changing them affects only that photo.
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
from .session import AUTO, BoxHistory, OptionsStore, ResultStore, fit_text

BG, PANEL, ACCENT, MUTED = "#f4f5f7", "#ffffff", "#4f46e5", "#6b7280"
BOX_COLOR, BOX_OUTLINE = "#FF073A", "#ffffff"        # neon red box with a white edge
CARD, CARD_SELECTED = "#ffffff", "#e0e7ff"
FONT, FONT_BOLD, FONT_SMALL = ("Segoe UI", 10), ("Segoe UI Semibold", 10), ("Segoe UI", 9)
THUMB = (80, 60)            # thumbnail size in the Results list (width, height)
SIDEBAR_WIDTH, LISTS_WIDTH = 300, 260
WRAP = SIDEBAR_WIDTH - 32 - 24     # text width inside the sidebar

BOX_PROMPT = "Draw a box around the object on the photo at the left,\nor click 'Auto-detect box'."
DEFAULT_FILL = ("transparent", (255, 255, 255), None)     # background mode, color (RGB), image file

ROW_MARK = {"pending": "○", "ready": "✓", "saved": "✓", "failed": "✗"}

TIP_GRABCUT = ("GrabCut is the method that separates the object from the background by color. "
               "Each pass re-checks its guess and sharpens the edge.\n\n"
               "Fewer passes: faster, but rougher edges and some background may be left.\n"
               "More passes: slower, cleaner edges.")
TIP_SOFTNESS = ("How much the edge of the cut-out is blurred.\n"
                "Low: crisp edge, can look jagged.\n"
                "High: soft edge that blends into the new background.")
TIP_APPLY = ("Current settings will be applied to all photos, and the box will be selected automatically. "
             "You can also draw boxes yourself later.")
TIP_UNDO_APPLY = ("Puts the photos back to how they were before Apply to All Photos. "
                  "Photos you changed afterward are left as they are.")
TIP_SHADOWS = ("Takes out the shadow an object casts on the table, so it is not kept as part of the object.\n"
               "Turn it off if it cuts into a dark object.")


def short_path(path):
    """Show only the last two parts of a long folder path."""
    return ".../" + "/".join(Path(path).parts[-2:])


def checkerboard(height, width, size=12):
    """Gray checkerboard used to show transparent areas on screen."""
    y, x = np.indices((height, width))
    tile = np.where((x // size + y // size) % 2, 205, 245).astype(np.uint8)
    return np.dstack([tile] * 3)


class Tooltip:
    """Small help text that appears while the mouse is over a widget."""

    def __init__(self, widget, text):
        self.widget, self.text, self.tip = widget, text, None
        widget.bind("<Enter>", self.show, add="+")
        widget.bind("<Leave>", self.hide, add="+")

    def show(self, _event=None):
        if self.tip:
            return
        x = self.widget.winfo_rootx() + 12
        y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.wm_geometry(f"+{x}+{y}")
        tk.Label(self.tip, text=self.text, justify="left", wraplength=280, bg="#111827", fg="#ffffff",
                 font=FONT_SMALL, padx=8, pady=6).pack()

    def hide(self, _event=None):
        if self.tip:
            self.tip.destroy()
            self.tip = None


class CleanCutApp:
    def __init__(self, root):
        self.root = root
        root.title("CleanCut - Batch Background Removal")
        width, height = int(root.winfo_screenwidth() * 0.9), int(root.winfo_screenheight() * 0.85)
        root.geometry(f"{width}x{height}+20+20")
        root.minsize(1000, 600)
        root.configure(bg=BG)

        self.paths = []          # image files in the input folder
        self.index = {}          # path -> position in self.paths
        self.history = BoxHistory()    # object box of each photo (not set / automatic / drawn), with undo
        self.store = ResultStore()     # masks and ticked photos
        self.options = OptionsStore()  # cut options of each photo
        self.made_with = {}      # path -> options its current mask was made with
        self._loading_options = False   # True while the program (not the user) sets the controls
        self.current = None      # path of the selected image
        self.image = None        # selected image (BGR)
        self._apply_undo = None  # state before the last "Apply to All Photos", or None
        self.fills = {}          # path -> background (mode, color, image file) of each photo
        self.bg_images = {}      # background image file -> picture (BGR)
        self.bg_path = None      # background image file shown in the controls
        self.fill_color = (255, 255, 255)
        self.output_dir = None
        self.output_chosen = False   # True once the user picks an output folder
        self.drag_start = None   # canvas point where a box drag started
        self.view_scale = 1.0    # canvas pixels per image pixel in the Original preview
        self.view_offset = (0, 0)
        self.busy = False        # True while a batch is processing or saving
        self.cards = {}          # path -> widgets of its card in the Results list
        self.thumb_src = {}      # path -> small copy of the photo, made when it is processed
        self.blank = tk.PhotoImage(width=THUMB[0], height=THUMB[1])
        self._list_sync = False  # True while the program (not the user) changes the Photos selection
        self._options_job = self._fill_job = None

        self.fill_mode = tk.StringVar(value="transparent")
        self.iterations = tk.IntVar(value=5)
        self.feather = tk.DoubleVar(value=1.5)
        self.shadows = tk.BooleanVar(value=True)
        self.status = tk.StringVar(value="Choose a photo folder to begin.")

        self._build_sidebar()
        self._build_lists()
        self._build_previews()
        self.sync_cards()
        self.update_box_controls()
        self.update_save_button()

        self.fill_mode.trace_add("write", lambda *_: self.fill_changed())
        for var in (self.iterations, self.feather, self.shadows):
            var.trace_add("write", lambda *_: self.options_changed())
        root.bind("<Control-z>", lambda _e: self.undo_box())
        root.bind_all("<MouseWheel>", self.on_wheel)

    # ------------------------------------------------------------------ layout

    def _section(self, parent, title):
        ttk.Label(parent, text=title, font=FONT_BOLD, background=PANEL).pack(anchor="w", pady=(12, 3))

    def _hint(self, parent, text, **pack):
        label = tk.Label(parent, text=text, fg=MUTED, bg=PANEL, font=FONT_SMALL, wraplength=WRAP, justify="left")
        label.pack(anchor="w", **pack)
        return label

    def _info(self, parent, text):
        """A small 'i' mark that shows a help text on hover."""
        icon = tk.Label(parent, text="ⓘ", fg=ACCENT, bg=PANEL, font=FONT, cursor="hand2")
        Tooltip(icon, text)
        return icon

    def _build_sidebar(self):
        self.side_outer = tk.Frame(self.root, bg=PANEL, width=SIDEBAR_WIDTH)
        self.side_outer.pack(side="left", fill="y")
        self.side_outer.pack_propagate(False)
        self.side_outer.grid_propagate(False)
        self.side_outer.grid_rowconfigure(0, weight=1)
        self.side_outer.grid_columnconfigure(0, weight=1)

        self.side_canvas = tk.Canvas(self.side_outer, bg=PANEL, highlightthickness=0, yscrollincrement=20)
        self.side_scroll = ttk.Scrollbar(self.side_outer, orient="vertical", command=self.side_canvas.yview)
        self.side_canvas.configure(yscrollcommand=self.side_scroll.set)
        self.side_canvas.grid(row=0, column=0, sticky="nsew")
        side = tk.Frame(self.side_canvas, bg=PANEL, padx=16, pady=4)
        window = self.side_canvas.create_window((0, 0), window=side, anchor="nw")

        def fit(_event=None):
            """Stretch the content to the panel and show a scroll bar only when it does not fit."""
            self.side_canvas.itemconfigure(window, width=self.side_canvas.winfo_width())
            self.side_canvas.configure(scrollregion=self.side_canvas.bbox("all"))
            too_tall = side.winfo_reqheight() > self.side_canvas.winfo_height()
            if too_tall and not self.side_scroll.winfo_ismapped():
                self.side_scroll.grid(row=0, column=1, sticky="ns")
            elif not too_tall and self.side_scroll.winfo_ismapped():
                self.side_scroll.grid_remove()

        side.bind("<Configure>", fit)
        self.side_canvas.bind("<Configure>", fit)

        style = ttk.Style()
        style.configure("TLabel", font=FONT, background=PANEL)
        style.configure("TRadiobutton", font=FONT, background=PANEL)
        style.configure("TCheckbutton", font=FONT, background=PANEL)
        style.configure("Accent.TButton", font=FONT_BOLD, foreground=ACCENT)

        # 1. photos
        self._section(side, "1. Choose photos")
        ttk.Button(side, text="Choose Photo Folder…", command=self.choose_input).pack(fill="x")
        self.input_label = ttk.Label(side, text="No folder selected", foreground=MUTED, wraplength=WRAP)
        self.input_label.pack(anchor="w", pady=(2, 0))

        # 2. background
        self._section(side, "2. Background")
        self._hint(side, "This applies to the selected photo only.", pady=(0, 4))
        ttk.Radiobutton(side, text="Transparent (PNG)", value="transparent", variable=self.fill_mode).pack(anchor="w")
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", pady=2)
        ttk.Radiobutton(row, text="Solid color", value="color", variable=self.fill_mode).pack(side="left")
        self.swatch = tk.Label(row, width=4, bg="#ffffff", relief="solid", bd=1, cursor="hand2")
        self.swatch.pack(side="left", padx=8)
        self.swatch.bind("<Button-1>", lambda _e: self.choose_color())
        Tooltip(self.swatch, "Click to choose the background color")
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", pady=2)
        ttk.Radiobutton(row, text="Image", value="image", variable=self.fill_mode).pack(side="left")
        ttk.Button(row, text="Browse…", command=self.choose_background).pack(side="left", padx=8)
        self.bg_label = ttk.Label(side, text="No image chosen", foreground=MUTED, wraplength=WRAP)
        self.bg_label.pack(anchor="w")

        # 3. cut options
        self._section(side, "3. Adjustments")
        self._hint(side, "These apply to the selected photo only.", pady=(0, 4))
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x")
        ttk.Label(row, text="GrabCut").pack(side="left")
        self._info(row, TIP_GRABCUT).pack(side="left", padx=4)
        ttk.Spinbox(row, from_=1, to=10, width=4, state="readonly", textvariable=self.iterations).pack(side="right")
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="Edge softness").pack(side="left")
        self._info(row, TIP_SOFTNESS).pack(side="left", padx=4)
        ttk.Scale(side, from_=0, to=5, variable=self.feather).pack(fill="x")
        row = tk.Frame(side, bg=PANEL)
        row.pack(fill="x", pady=4)
        ttk.Checkbutton(row, text="Remove cast shadows", variable=self.shadows).pack(side="left")
        self._info(row, TIP_SHADOWS).pack(side="left", padx=4)
        self._shadow_row = row
        # shown once a folder is chosen (see choose_input)
        self.apply_box = tk.Frame(side, bg=PANEL)
        line = tk.Frame(self.apply_box, bg=PANEL)
        line.pack(fill="x", pady=(2, 0))
        self.apply_btn = ttk.Button(line, text="Apply to All Photos", command=self.apply_to_all)
        self.apply_btn.pack(side="left")
        self._info(line, TIP_APPLY).pack(side="left", padx=4)
        self.undo_apply_btn = ttk.Button(self.apply_box, text="Undo Apply to All", state="disabled",
                                         command=self.undo_apply_all)
        self.undo_apply_btn.pack(anchor="w", pady=(4, 0))
        Tooltip(self.undo_apply_btn, TIP_UNDO_APPLY)

        # 4. remove backgrounds (one photo at a time)
        self._section(side, "4. Remove backgrounds")
        self._hint(side, "Click a photo, then draw a box around its object, or click Auto-detect box. "
                         "The photo is cut out right away.")

        # 5. save
        self._section(side, "5. Review and save")
        self._hint(side, "Select the photos to save in the Results list.", pady=(0, 4))
        ttk.Button(side, text="Choose Output Folder…", command=self.choose_output).pack(fill="x")
        self.output_label = ttk.Label(side, text="Default: <photo folder>/cutouts", foreground=MUTED, wraplength=WRAP)
        self.output_label.pack(anchor="w", pady=(2, 6))
        self.save_btn = ttk.Button(side, text="Save 0 selected", style="Accent.TButton", command=self.save_selected)
        self.save_btn.pack(fill="x")
        self.progress = ttk.Progressbar(side, mode="determinate")
        self.progress.pack(fill="x", pady=(8, 0))
        ttk.Label(side, textvariable=self.status, foreground=MUTED, wraplength=WRAP).pack(anchor="w", pady=(6, 12))

    def _build_lists(self):
        outer = tk.Frame(self.root, bg=BG, padx=8, pady=10, width=LISTS_WIDTH)
        outer.pack(side="left", fill="y")
        outer.pack_propagate(False)
        outer.grid_propagate(False)
        outer.grid_columnconfigure(0, weight=1)
        outer.grid_rowconfigure(1, weight=2)      # photo names
        outer.grid_rowconfigure(4, weight=3)      # results
        self.gallery_outer = outer

        # Photos: plain list of file names, no previews
        tk.Label(outer, text="Photos", font=FONT_BOLD, bg=BG).grid(row=0, column=0, sticky="w")
        names = tk.Frame(outer, bg=BG)
        names.grid(row=1, column=0, sticky="nsew", pady=(2, 8))
        names_scroll = ttk.Scrollbar(names, orient="vertical")
        names_scroll.pack(side="right", fill="y")
        self.listbox = tk.Listbox(names, font=FONT, activestyle="none", relief="flat", highlightthickness=0,
                                  selectbackground=ACCENT, exportselection=False, yscrollcommand=names_scroll.set)
        self.listbox.pack(side="left", fill="both", expand=True)
        names_scroll.config(command=self.listbox.yview)
        self.listbox.bind("<<ListboxSelect>>", self.on_list_select)

        # Results: processed photos with a thumbnail and a tick box
        header = tk.Frame(outer, bg=BG)
        header.grid(row=2, column=0, sticky="ew")
        tk.Label(header, text="Results", font=FONT_BOLD, bg=BG).pack(side="left")
        self.count_label = tk.Label(header, text="", fg=MUTED, bg=BG, font=FONT_SMALL)
        self.count_label.pack(side="right")
        tk.Label(outer, text="Select the photos to save", fg=MUTED, bg=BG, font=FONT_SMALL).grid(
            row=3, column=0, sticky="w")

        body = tk.Frame(outer, bg=BG)
        body.grid(row=4, column=0, sticky="nsew", pady=(2, 0))
        scroll = ttk.Scrollbar(body, orient="vertical")
        scroll.pack(side="right", fill="y")
        self.gallery_canvas = tk.Canvas(body, bg=BG, highlightthickness=0, takefocus=1, yscrollincrement=20,
                                        yscrollcommand=scroll.set)
        self.gallery_canvas.pack(side="left", fill="both", expand=True)
        scroll.config(command=self.gallery_canvas.yview)
        self.gallery = tk.Frame(self.gallery_canvas, bg=BG)
        window = self.gallery_canvas.create_window((0, 0), window=self.gallery, anchor="nw")
        self.gallery.bind("<Configure>", lambda _e: self.gallery_canvas.configure(
            scrollregion=self.gallery_canvas.bbox("all")))
        self.gallery_canvas.bind("<Configure>", lambda e: self.gallery_canvas.itemconfigure(window, width=e.width))
        self.gallery_canvas.bind("<Up>", lambda _e: self.move_selection(-1))
        self.gallery_canvas.bind("<Down>", lambda _e: self.move_selection(1))
        self.gallery_canvas.bind("<space>", lambda _e: self.toggle_keep(self.current))

    def _build_previews(self):
        frame = tk.Frame(self.root, bg=BG, padx=6, pady=10)
        frame.pack(side="left", fill="both", expand=True)
        frame.columnconfigure((0, 1), weight=1, uniform="col")
        frame.rowconfigure(1, weight=1)

        tk.Label(frame, text="Original  (draw a box around the object)", font=FONT_BOLD,
                 bg=BG).grid(row=0, column=0, sticky="w")
        tk.Label(frame, text="Result", font=FONT_BOLD, bg=BG).grid(row=0, column=1, sticky="w")
        self.original_view = tk.Canvas(frame, bg=PANEL, highlightthickness=0, cursor="crosshair")
        self.result_view = tk.Canvas(frame, bg=PANEL, highlightthickness=0)
        self.original_view.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        self.result_view.grid(row=1, column=1, sticky="nsew", padx=(6, 0))

        self.box_status = tk.Label(frame, text="", fg=MUTED, bg=BG, font=FONT_SMALL, anchor="w",
                                   justify="left", wraplength=330)
        self.box_status.grid(row=2, column=0, sticky="w", pady=(4, 0))
        bar = tk.Frame(frame, bg=BG)
        bar.grid(row=3, column=0, sticky="ew", pady=(2, 0))
        self.auto_btn = ttk.Button(bar, text="Auto-detect box", command=self.use_auto_box)
        self.auto_btn.pack(side="left")
        self.undo_btn = ttk.Button(bar, text="Undo", width=7, command=self.undo_box)
        self.undo_btn.pack(side="right")

        self.original_view.bind("<Configure>", lambda e: self.show_original())
        self.result_view.bind("<Configure>", lambda e: self.show_result())
        self.original_view.bind("<ButtonPress-1>", self.on_drag_start)
        self.original_view.bind("<B1-Motion>", self.on_drag)
        self.original_view.bind("<ButtonRelease-1>", self.on_drag_end)

    def on_wheel(self, event):
        """Scroll the sidebar or the Results list, whichever is under the mouse."""
        try:
            widget = self.root.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):
            return
        step = -2 if event.delta > 0 else 2
        while widget is not None:
            if widget is self.side_outer:
                self.side_canvas.yview_scroll(step, "units")
                return
            if widget is self.gallery_canvas or widget is self.gallery:
                self.gallery_canvas.yview_scroll(step, "units")
                return
            widget = widget.master

    # ------------------------------------------------------------ user actions

    def choose_input(self):
        if self.busy:
            return
        folder = filedialog.askdirectory(title="Choose the folder of input images")
        if not folder:
            return
        self.paths = list_images(folder)
        self.index = {path: i for i, path in enumerate(self.paths)}
        self.history.clear()
        self.store.reset(self.paths)
        self.thumb_src.clear()
        self.options.clear()
        self.made_with.clear()
        self.fills.clear()
        self._apply_undo = None
        self.current = self.image = None
        self.original_view.delete("all")
        self.result_view.delete("all")
        if not self.output_chosen:
            self.output_dir = Path(folder) / "cutouts"
        self.input_label.config(text=short_path(folder))
        self.output_label.config(text=short_path(self.output_dir))
        self.listbox.delete(0, "end")
        for path in self.paths:
            self.listbox.insert("end", self.row_text(path))
        for card in self.cards.values():
            card["frame"].destroy()
        self.cards.clear()
        self.sync_cards()
        self.reset_progress()
        self.status.set(f"{len(self.paths)} photo(s) found. Click a photo to begin.")
        self.update_box_controls()
        self.update_save_button()
        if self.paths:
            self.apply_box.pack(fill="x", after=self._shadow_row)
        else:
            self.apply_box.pack_forget()
        self.update_apply_buttons()
        if self.paths:
            self.select(self.paths[0])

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
            self.fill_changed()

    def choose_background(self):
        path = filedialog.askopenfilename(title="Background image",
                                          filetypes=[("Images", "*.jpg *.jpeg *.png *.bmp *.tif *.tiff *.webp")])
        if path:
            picture = read_image(path)
            if picture is None:
                self.status.set(f"{Path(path).name} could not be opened.")
                return
            self.bg_images[path] = picture
            self.bg_path = path
            self.bg_label.config(text=fit_text(Path(path).name, 38))
            self.fill_mode.set("image")
            self.fill_changed()

    def fill_changed(self):
        """The background of the selected photo changed: redraw it (several calls count as one)."""
        if self._loading_options or self.current is None:
            return
        self.mark_touched(self.current)
        self.fills[self.current] = (self.fill_mode.get(), self.fill_color, self.bg_path)
        self.store.saved.discard(self.current)      # a file saved earlier used the old background
        if self._fill_job is None:
            self._fill_job = self.root.after(5, self._refresh_fill)

    def _refresh_fill(self):
        self._fill_job = None
        if self.current is not None:
            self.refresh_item(self.current)
        self.show_result()

    def load_fill(self, path):
        """Show the background of this photo in the controls without treating it as a change."""
        mode, color, bg_path = self.fills.get(path, DEFAULT_FILL)
        self._loading_options = True
        self.fill_mode.set(mode)
        self.fill_color = color
        self.swatch.config(bg="#%02x%02x%02x" % tuple(color))
        self.bg_path = bg_path
        self.bg_label.config(text=fit_text(Path(bg_path).name, 38) if bg_path else "No image chosen")
        self._loading_options = False

    # ------------------------------------------------------------ apply to all

    def update_apply_buttons(self):
        idle = not self.busy
        undoable = self._apply_undo is not None and any(p not in self._apply_undo["touched"] for p in self.paths)
        self.apply_btn.config(state="normal" if idle and self.current is not None else "disabled")
        self.undo_apply_btn.config(state="normal" if idle and undoable else "disabled")

    def mark_touched(self, path):
        """A photo was changed by hand after Apply to All Photos, so Undo must leave it alone."""
        if self._apply_undo is not None and path is not None and path not in self._apply_undo["touched"]:
            self._apply_undo["touched"].add(path)
            self.update_apply_buttons()

    def apply_to_all(self):
        """Use the current settings on every photo, give photos without a box an automatic one, and cut them all out."""
        if self.busy or self.current is None:
            return
        if self._options_job is not None:           # the selected photo is covered below
            self.root.after_cancel(self._options_job)
            self._options_job = None
        new_options = (int(self.iterations.get()), round(float(self.feather.get()), 1), bool(self.shadows.get()))
        new_fill = (self.fill_mode.get(), self.fill_color, self.bg_path)
        self._apply_undo = {"touched": set(), "auto_set": [], "options": self.options.snapshot(),
                            "fills": dict(self.fills), "made_with": dict(self.made_with),
                            "masks": dict(self.store.masks), "thumb_src": dict(self.thumb_src),
                            "saved": set(self.store.saved), "failed": set(self.store.failed)}
        redo = []
        for path in self.paths:
            if self.fills.get(path, DEFAULT_FILL) != new_fill:
                self.store.saved.discard(path)        # a file saved earlier used the old background
            self.options.set(path, *new_options)
            self.fills[path] = new_fill
            if self.history.mode(path) == "unset" and self.history.set(path, AUTO):
                self._apply_undo["auto_set"].append(path)
            if path not in self.store.masks or self.made_with.get(path) != new_options:
                redo.append(path)
        self.kept_boxes = sum(1 for p in self.paths if self.history.has_custom(p))
        self.set_busy(True)
        self.update_box_controls()
        self.show_original()
        self.progress.config(maximum=max(1, len(redo)), value=0)
        self.root.after(10, self.apply_next, redo, 0, time.perf_counter())

    def apply_next(self, redo, index, start):
        if index == len(redo):
            self.set_busy(False)
            self.refresh_all()
            self.show_result()
            message = f"Applied to {len(self.paths)} photo(s)."
            if redo:
                message += f" {len(redo)} cut out ({time.perf_counter() - start:.1f} s)."
            if self.kept_boxes:
                message += f" {self.kept_boxes} kept the box you drew."
            self.status.set(message)
            self.finish_progress()
            return
        path = redo[index]
        self.status.set(f"Cutting out {index + 1}/{len(redo)}...")
        image = self.image if path == self.current else read_image(path)
        if image is None or not self.compute(path, image):
            self.store.fail(path)
        self.refresh_item(path)
        self.progress.config(value=index + 1)
        self.root.after(10, self.apply_next, redo, index + 1, start)

    def undo_apply_all(self):
        """Put the photos back to how they were before Apply to All Photos, except those changed since."""
        saved, self._apply_undo = self._apply_undo, None
        if saved is None or self.busy:
            return
        restored = 0
        for path in self.paths:
            if path in saved["touched"]:
                continue
            restored += 1
            if path in saved["options"]:
                self.options.set(path, *saved["options"][path])
            else:
                self.options.forget(path)
            for live, old in ((self.fills, saved["fills"]), (self.made_with, saved["made_with"]),
                              (self.store.masks, saved["masks"]), (self.thumb_src, saved["thumb_src"])):
                if path in old:
                    live[path] = old[path]
                else:
                    live.pop(path, None)
            for live, old in ((self.store.saved, saved["saved"]), (self.store.failed, saved["failed"])):
                live.add(path) if path in old else live.discard(path)
            if path in saved["auto_set"]:
                self.history.undo(path)                # back to "box not set"
        if self.current is not None and self.current not in saved["touched"]:
            self.load_options(self.current)
            self.load_fill(self.current)
        self.update_box_controls()
        self.show_original()
        self.refresh_all()
        self.show_result()
        self.update_apply_buttons()
        left = len(saved["touched"])
        self.status.set(f"Undid Apply to All Photos for {restored} photo(s)."
                        + (f" {left} you changed afterward were left as they are." if left else ""))

    def options_changed(self):
        """A cut option changed: it belongs to the selected photo, which is redone shortly."""
        if self._loading_options or self.current is None:
            return
        self.mark_touched(self.current)
        self.options.set(self.current, self.iterations.get(), self.feather.get(), self.shadows.get())
        if self._options_job is not None:
            self.root.after_cancel(self._options_job)
        self._options_job = self.root.after(600, self._refresh_options)     # wait until the slider stops moving

    def _refresh_options(self):
        self._options_job = None
        self.apply_options(self.current)

    def apply_options(self, path):
        """Cut this photo out again if its options differ from the ones its result was made with."""
        if (path is None or self.busy or not self.history.is_set(path) or path not in self.store.masks
                or self.options.get(path) == self.made_with.get(path)):
            return
        self.store.drop(path)
        self.refresh_item(path)
        if path == self.current:
            self.ensure_result(path)
            return
        image = read_image(path)
        if image is not None:
            self.compute(path, image)
        self.refresh_item(path)

    def load_options(self, path):
        """Show the options of this photo in the controls without treating it as a change."""
        passes, softness, shadows = self.options.get(path)
        self._loading_options = True
        self.iterations.set(passes)
        self.feather.set(softness)
        self.shadows.set(shadows)
        self._loading_options = False

    # --------------------------------------------- Photos list and Results list

    def row_text(self, path):
        return f"{ROW_MARK[self.store.state(path)]}  {path.name}"

    def update_list_row(self, path):
        i = self.index[path]
        text = self.row_text(path)
        if self.listbox.get(i) != text:
            self.listbox.delete(i)
            self.listbox.insert(i, text)
        if path == self.current:
            self._list_sync = True
            self.listbox.selection_clear(0, "end")
            self.listbox.selection_set(i)
            self._list_sync = False

    def on_list_select(self, _event=None):
        if self._list_sync:
            return
        selection = self.listbox.curselection()
        if selection:
            self.select(self.paths[selection[0]])

    def results(self):
        """The processed photos, in folder order. Only these appear in the Results list."""
        return [p for p in self.paths if p in self.store.masks]

    def sync_cards(self):
        """Make the Results list match the processed photos: add, remove and order the cards."""
        wanted = self.results()
        for path in list(self.cards):
            if path not in wanted:
                self.cards.pop(path)["frame"].destroy()
        for path in wanted:
            if path not in self.cards:
                self.cards[path] = self.make_card(path)
                self.refresh_card(path)
        for path in wanted:
            frame = self.cards[path]["frame"]
            frame.pack_forget()
            frame.pack(fill="x", pady=2)

    def make_card(self, path):
        card = tk.Frame(self.gallery, bg=CARD, bd=1, relief="solid", padx=4, pady=4)
        keep = tk.BooleanVar(value=self.store.keep.get(path, True))
        check = tk.Checkbutton(card, variable=keep, bg=CARD, activebackground=CARD,
                               command=lambda p=path: self.on_keep_toggled(p))
        check.pack(side="left")
        thumb = tk.Label(card, image=self.blank, bg=CARD, bd=0)
        thumb.pack(side="left")
        text = tk.Frame(card, bg=CARD)
        text.pack(side="left", fill="x", expand=True, padx=(6, 0))
        status = tk.Label(text, text="", anchor="w", bg=CARD, font=FONT)
        status.pack(fill="x")
        for widget in (card, thumb, text, status):
            widget.bind("<Button-1>", lambda _e, p=path: self.on_card_click(p))
        return {"frame": card, "check": check, "keep": keep, "thumb": thumb, "text": text,
                "status": status, "photo": self.blank}

    def on_card_click(self, path):
        """Clicking a card selects the photo and gives the Results list the keyboard (arrow keys, space)."""
        self.gallery_canvas.focus_set()
        self.select(path)

    def thumb_image(self, path):
        """Thumbnail of a processed photo: its cut-out with the current fill (faded when discarded)."""
        small = self.thumb_src.get(path)
        if small is None or path not in self.store.masks:
            return self.blank
        h, w = small.shape[:2]
        mask = cv2.resize(self.store.masks[path], (w, h), interpolation=cv2.INTER_AREA)
        shown = self.composite(path, small, mask, square=6)
        if not self.store.keep.get(path, True):
            shown = cv2.addWeighted(shown, 0.5, np.full_like(shown, 255), 0.5, 0)      # faded
        tile = np.full((THUMB[1], THUMB[0], 3), 245, np.uint8)
        top, left = (THUMB[1] - h) // 2, (THUMB[0] - w) // 2
        tile[top:top + h, left:left + w] = shown
        return ImageTk.PhotoImage(Image.fromarray(cv2.cvtColor(tile, cv2.COLOR_BGR2RGB)))

    def status_text(self, path):
        if not self.store.keep.get(path, True):
            return "Discarded"
        return {"ready": "Ready", "saved": "Saved ✓"}.get(self.store.state(path), "")

    def refresh_card(self, path):
        card = self.cards.get(path)
        if card is None:
            return
        card["photo"] = self.thumb_image(path)      # keep a reference so tkinter does not drop it
        card["thumb"].config(image=card["photo"])
        card["status"].config(text=self.status_text(path))
        card["keep"].set(self.store.keep.get(path, True))
        self.paint_card(path)

    def refresh_item(self, path):
        """Update everything that shows one photo: its row, its card and the save button."""
        self.update_list_row(path)
        if (path in self.cards) != (path in self.store.masks):
            self.sync_cards()
        self.refresh_card(path)
        self.update_save_button()

    def refresh_all(self):
        self.sync_cards()
        for path in self.cards:
            self.refresh_card(path)
        for path in self.paths:
            self.update_list_row(path)
        self.update_save_button()

    def paint_card(self, path):
        card = self.cards.get(path)
        if card is None:
            return
        color = CARD_SELECTED if path == self.current else CARD
        for key in ("frame", "check", "thumb", "text", "status"):
            card[key].config(bg=color)
        card["check"].config(activebackground=color)

    def on_keep_toggled(self, path):
        self.store.keep[path] = self.cards[path]["keep"].get()
        self.refresh_card(path)
        self.update_save_button()

    def toggle_keep(self, path):
        if path in self.cards:
            self.cards[path]["keep"].set(not self.cards[path]["keep"].get())
            self.on_keep_toggled(path)
        return "break"

    def move_selection(self, step):
        """Up/Down in the Results list: select the previous or next processed photo."""
        shown = self.results()
        if shown:
            index = shown.index(self.current) + step if self.current in shown else 0
            path = shown[max(0, min(len(shown) - 1, index))]
            self.select(path)
            self.scroll_to(path)
        return "break"

    def scroll_to(self, path):
        """Scroll the Results list so that the card of this photo is visible."""
        if path not in self.cards:
            return
        self.gallery.update_idletasks()
        frame = self.cards[path]["frame"]
        total = max(1, self.gallery.winfo_height())
        view_top, view_height = self.gallery_canvas.canvasy(0), self.gallery_canvas.winfo_height()
        top, bottom = frame.winfo_y(), frame.winfo_y() + frame.winfo_height()
        if top < view_top:
            self.gallery_canvas.yview_moveto(top / total)
        elif bottom > view_top + view_height:
            self.gallery_canvas.yview_moveto((bottom - view_height) / total)

    def update_save_button(self):
        ready = self.store.to_save(self.paths)
        shown = self.results()
        kept = sum(1 for p in shown if self.store.keep.get(p))
        self.count_label.config(text=f"{kept} of {len(shown)} selected" if shown else "")
        self.save_btn.config(text=f"Save {len(ready)} selected",
                             state="normal" if ready and not self.busy else "disabled")

    # ------------------------------------------------------- selecting a photo

    def select(self, path):
        """Show a photo. It is cut out right away only if it already has an object box."""
        image = read_image(path)
        if image is None:
            self.status.set(f"{path.name} could not be opened.")
            return
        if self._options_job is not None:        # a pending option change belongs to the photo we are leaving
            self.root.after_cancel(self._options_job)
            self._options_job = None
            self.apply_options(self.current)
        previous, self.current, self.image = self.current, path, image
        self.load_options(path)
        self.load_fill(path)
        self.update_apply_buttons()
        for p in (previous, path):
            if p is not None:
                self.paint_card(p)
        self._list_sync = True
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(self.index[path])
        self.listbox.see(self.index[path])
        self._list_sync = False
        self.show_original()
        self.update_box_controls()
        self.ensure_result(path)

    def ensure_result(self, path):
        """Cut out one photo if it has a box but no result, showing 'Processing...' meanwhile."""
        if self.store.is_ready(path):
            self.show_result()
            return
        if not self.history.is_set(path):
            self.status.set("Draw a box around the object, or click Auto-detect box.")
            self.show_result()
            return
        self.show_message("Processing…")
        self.status.set(f"Processing {path.name}...")
        self.root.update_idletasks()
        start = time.perf_counter()
        if self.compute(path, self.image):
            self.status.set(f"{path.name}: done in {time.perf_counter() - start:.2f} s")
        self.refresh_item(path)
        self.show_result()

    def compute(self, path, image):
        """Run the background removal for one photo and store its mask. Returns False on failure."""
        try:
            passes, softness, shadows = self.options.get(path)
            mask = remove_background(image, box=self.history.get(path),      # None means: find the box automatically
                                     iterations=passes, feather=softness, shadows=shadows)
        except Exception as error:      # one unusual photo must not stop the whole batch
            self.store.fail(path)
            self.status.set(f"{path.name} could not be processed ({error}).")
            return False
        self.store.put(path, mask)
        self.made_with[path] = self.options.get(path)
        h, w = image.shape[:2]
        scale = min(THUMB[0] / w, THUMB[1] / h)
        self.thumb_src[path] = cv2.resize(image, (max(1, round(w * scale)), max(1, round(h * scale))),
                                          interpolation=cv2.INTER_AREA)
        return True

    # ----------------------------------------------------- object box and undo

    def on_drag_start(self, event):
        if self.image is not None and not self.busy:
            self.drag_start = (event.x, event.y)

    def on_drag(self, event):
        if self.drag_start:
            self.original_view.delete("drag")
            self.draw_box(*self.drag_start, event.x, event.y, "drag", dash=(4, 2))

    def on_drag_end(self, event):
        """Convert the dragged rectangle to image pixels and cut this photo out with it."""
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
        if self.history.set(self.current, (left, top, right - left, bottom - top)):
            self.box_changed()
        else:
            self.show_original()

    def box_changed(self):
        """The box of the selected photo changed: forget its result and cut it out again (if it has a box)."""
        self.mark_touched(self.current)
        self.store.drop(self.current)
        self.refresh_item(self.current)
        self.show_original()
        self.update_box_controls()
        self.ensure_result(self.current)

    def undo_box(self):
        if self.current is not None and not self.busy and self.history.undo(self.current):
            self.box_changed()

    def use_auto_box(self):
        """Let the program find the object box for the selected photo."""
        if self.current is not None and not self.busy and self.history.set(self.current, AUTO):
            self.box_changed()

    def update_box_controls(self):
        path = self.current
        mode = self.history.mode(path) if path is not None else None
        self.box_status.config(text={
            None: "",
            "unset": "Object box: not set. Draw one on the photo, or click Auto-detect box.",
            "auto": "Object box: automatic. Draw a box to choose your own.",
            "custom": "Object box: custom."}[mode])
        self.auto_btn.config(state="normal" if mode in ("unset", "custom") and not self.busy else "disabled")
        can_undo = path is not None and self.history.can_undo(path) and not self.busy
        self.undo_btn.config(state="normal" if can_undo else "disabled")

    def draw_box(self, x0, y0, x1, y1, tag, dash=None):
        """Neon red box with a white edge under it, so it can be seen on any photo."""
        self.original_view.create_rectangle(x0, y0, x1, y1, outline=BOX_OUTLINE, width=4, tags=tag)
        self.original_view.create_rectangle(x0, y0, x1, y1, outline=BOX_COLOR, width=2, dash=dash, tags=tag)

    # --------------------------------------------------------- saving

    def set_busy(self, busy):
        self.busy = busy
        self.update_box_controls()
        self.update_save_button()
        self.update_apply_buttons()

    def reset_progress(self):
        if not self.busy:
            self.progress.config(value=0)

    def finish_progress(self):
        """Leave the full bar visible for a moment, then start over so it does not look stuck."""
        self.root.after(1500, self.reset_progress)

    def render(self, path, image, mask):
        """The photo with the background of that photo applied."""
        mode, color, bg_path = self.fills.get(path, DEFAULT_FILL)
        return apply_fill(image, mask, mode, color, self.bg_images.get(bg_path) if bg_path else None)

    def save_selected(self):
        """Save the ticked photos in the Results list, each with the options it was cut out with."""
        if self.busy:
            return
        ready = self.store.to_save(self.paths)
        if not ready:
            messagebox.showinfo("CleanCut", "Nothing to save yet. Cut out some photos first, "
                                            "then leave the ones you want ticked in the Results list.")
            return
        missing = [p.name for p in ready if self.fills.get(p, DEFAULT_FILL)[0] == "image"
                   and self.bg_images.get(self.fills[p][2]) is None]
        if missing:
            more = "…" if len(missing) > 3 else ""
            messagebox.showinfo("CleanCut", f"Choose a background image for: {', '.join(missing[:3])}{more}")
            return
        try:
            self.output_dir.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            messagebox.showerror("CleanCut", f"The output folder could not be created:\n{error}")
            return
        self.set_busy(True)
        self.progress.config(maximum=len(ready), value=0)
        self.batch_start, self.batch_failed = time.perf_counter(), 0
        self.root.after(10, self.save_next, ready, 0)

    def save_next(self, ready, index):
        if index == len(ready):
            message = f"Saved {len(ready) - self.batch_failed} photo(s) to {self.output_dir}."
            if self.batch_failed:
                message += f" {self.batch_failed} could not be saved."
            unprocessed = sum(1 for p in self.paths if p not in self.store.masks)
            if unprocessed:
                message += f" {unprocessed} photo(s) are not cut out yet."
            self.status.set(message)
            self.set_busy(False)
            self.finish_progress()
            return
        path = ready[index]
        self.status.set(f"Saving {index + 1}/{len(ready)}: {path.name}")
        image = read_image(path)
        try:
            if image is None or path not in self.store.masks:
                raise OSError("photo or result is no longer available")
            save_png(self.render(path, image, self.store.masks[path]), self.output_dir, path)
            self.store.saved.add(path)
        except OSError:
            self.batch_failed += 1
        self.refresh_item(path)
        self.progress.config(value=index + 1)
        self.root.after(10, self.save_next, ready, index + 1)

    # ---------------------------------------------------------------- display

    def composite(self, path, image, mask, square=12):
        """The photo with its background applied; transparency is shown over a checkerboard."""
        result = self.render(path, image, mask)
        if result.shape[2] == 4:
            a = result[..., 3:].astype(np.float32) / 255.0
            board = checkerboard(*result.shape[:2], size=square)
            result = (result[..., :3] * a + board * (1 - a)).astype(np.uint8)
        return result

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
        box = self.history.get(self.current)
        if box:
            x, y, w, h = (v * self.view_scale for v in box)
            ox, oy = self.view_offset
            self.draw_box(ox + x, oy + y, ox + x + w, oy + y + h, "box")

    def show_message(self, text):
        canvas = self.result_view
        canvas.delete("all")
        canvas.create_text(canvas.winfo_width() // 2, canvas.winfo_height() // 2, fill=MUTED, font=FONT,
                           text=text, justify="center")

    def show_result(self):
        if self.image is None:
            self.result_view.delete("all")
        elif self.current in self.store.failed:
            self.show_message("This photo could not be processed.")
        elif self.current in self.store.masks:
            self.draw(self.result_view, self.composite(self.current, self.image, self.store.masks[self.current]))
        elif not self.history.is_set(self.current):
            self.show_message(BOX_PROMPT)
        else:
            self.show_message("Processing…")
