from __future__ import annotations

import threading
from pathlib import Path
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox

import customtkinter as ctk
from PIL import Image, ImageTk
from psd_tools import PSDImage

from src.engine import (
    EdgeMode,
    SliceConfig,
    SliceMode,
    compute_tile_boxes,
    slice_image,
)
from src.i18n import Translator

Image.MAX_IMAGE_PIXELS = None

SUPPORTED_EXTENSIONS = (
    ("Supported images", "*.psd *.png *.jpg *.jpeg *.tif *.tiff *.webp"),
    ("PSD", "*.psd"),
    ("PNG", "*.png"),
    ("JPEG", "*.jpg *.jpeg"),
    ("TIFF", "*.tif *.tiff"),
    ("WEBP", "*.webp"),
    ("All files", "*.*"),
)


def _read_source_dimensions(path: Path) -> tuple[int, int]:
    """Read original dimensions without decoding all pixels when possible."""
    if path.suffix.lower() == ".psd":
        psd = PSDImage.open(path)
        return int(psd.width), int(psd.height)
    with Image.open(path) as img:
        return img.size


def _build_preview_image(path: Path, max_side: int = 900) -> Image.Image:
    """Build a lightweight thumbnail for the grid preview."""
    if path.suffix.lower() == ".psd":
        psd = PSDImage.open(path)
        composite = psd.composite()
        if composite is None:
            raise ValueError(f"Unable to composite PSD: {path}")
        img = composite.convert("RGBA")
    else:
        with Image.open(path) as raw:
            img = raw.convert("RGBA")

    img.thumbnail((max_side, max_side), Image.Resampling.BILINEAR)
    return img


class TileSlicerApp(ctk.CTk):
    def __init__(self) -> None:
        super().__init__()

        self.i18n = Translator("en")
        self.lang_var = tk.StringVar(value="EN")

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("blue")

        self.geometry("1160x740")
        self.minsize(960, 640)

        self._source_dims: tuple[int, int] | None = None
        self._preview_pil: Image.Image | None = None
        self._preview_tk: ImageTk.PhotoImage | None = None
        self._worker_thread: threading.Thread | None = None
        self._preview_after_id: str | None = None
        self._is_running = False
        self._last_output_dir: Path | None = None
        self._last_count: int | None = None

        self._build_variables()
        self._build_layout()
        self._bind_traces()
        self._toggle_mode_fields()
        self._apply_language()

    def _build_variables(self) -> None:
        self.input_var = tk.StringVar()
        self.output_var = tk.StringVar(value=str(Path("output").resolve()))
        self.prefix_var = tk.StringVar()

        self.mode_var = tk.StringVar(value="grid")
        self.rows_var = tk.StringVar(value="3")
        self.cols_var = tk.StringVar(value="4")
        self.tile_w_var = tk.StringVar(value="2048")
        self.tile_h_var = tk.StringVar(value="2048")
        self.edge_var = tk.StringVar(value="crop")

        self.resize_mode_var = tk.StringVar(value="scale")
        self.scale_var = tk.StringVar(value="100")
        self.max_width_var = tk.StringVar(value="8192")

        self.format_var = tk.StringVar(value="PNG")
        self.quality_var = tk.IntVar(value=90)
        self.bg_var = tk.StringVar(value="#FFFFFF")

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=0, minsize=380)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        self.controls = ctk.CTkScrollableFrame(self, label_text="")
        self.controls.grid(row=0, column=0, sticky="nsew", padx=(12, 6), pady=12)
        self.controls.grid_columnconfigure(1, weight=1)

        row = 0

        self.lang_label = ctk.CTkLabel(self.controls, text="")
        self.lang_label.grid(row=row, column=0, sticky="w", padx=6, pady=(6, 6))
        self.lang_menu = ctk.CTkOptionMenu(
            self.controls,
            values=["EN", "FR"],
            variable=self.lang_var,
            command=self._on_language_change,
            width=90,
        )
        self.lang_menu.grid(row=row, column=1, columnspan=2, sticky="e", padx=(4, 6), pady=(6, 6))
        row += 1

        self.source_lbl = ctk.CTkLabel(self.controls, text="")
        self.source_lbl.grid(row=row, column=0, sticky="w", padx=6, pady=(6, 2))
        ctk.CTkEntry(self.controls, textvariable=self.input_var).grid(row=row, column=1, sticky="ew", padx=4, pady=(6, 2))
        ctk.CTkButton(self.controls, text="...", width=36, command=self._pick_input).grid(row=row, column=2, padx=(0, 6), pady=(6, 2))
        row += 1

        self.dims_label = ctk.CTkLabel(self.controls, text="", text_color="#9aa5b1", anchor="w")
        self.dims_label.grid(row=row, column=0, columnspan=3, sticky="w", padx=6, pady=(0, 8))
        row += 1

        self.output_lbl = ctk.CTkLabel(self.controls, text="")
        self.output_lbl.grid(row=row, column=0, sticky="w", padx=6, pady=2)
        ctk.CTkEntry(self.controls, textvariable=self.output_var).grid(row=row, column=1, sticky="ew", padx=4, pady=2)
        ctk.CTkButton(self.controls, text="...", width=36, command=self._pick_output).grid(row=row, column=2, padx=(0, 6), pady=2)
        row += 1

        self.prefix_lbl = ctk.CTkLabel(self.controls, text="")
        self.prefix_lbl.grid(row=row, column=0, sticky="w", padx=6, pady=(2, 8))
        self.prefix_entry = ctk.CTkEntry(self.controls, textvariable=self.prefix_var)
        self.prefix_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(4, 6), pady=(2, 8))
        row += 1

        self.pre_resize_lbl = ctk.CTkLabel(self.controls, text="", font=ctk.CTkFont(weight="bold"))
        self.pre_resize_lbl.grid(row=row, column=0, columnspan=3, sticky="w", padx=6, pady=(6, 2))
        row += 1

        self.resize_seg = ctk.CTkSegmentedButton(
            self.controls,
            values=["scale", "max_width"],
            variable=self.resize_mode_var,
            command=lambda _v: self._toggle_resize_fields(),
        )
        self.resize_seg.grid(row=row, column=0, columnspan=3, sticky="ew", padx=6, pady=4)
        row += 1

        self.scale_lbl = ctk.CTkLabel(self.controls, text="")
        self.scale_lbl.grid(row=row, column=0, sticky="w", padx=6, pady=2)
        self.scale_entry = ctk.CTkEntry(self.controls, textvariable=self.scale_var)
        self.scale_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(4, 6), pady=2)
        row += 1

        self.maxw_lbl = ctk.CTkLabel(self.controls, text="")
        self.maxw_lbl.grid(row=row, column=0, sticky="w", padx=6, pady=(2, 8))
        self.maxw_entry = ctk.CTkEntry(self.controls, textvariable=self.max_width_var)
        self.maxw_entry.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(4, 6), pady=(2, 8))
        row += 1

        self.mode_lbl = ctk.CTkLabel(self.controls, text="", font=ctk.CTkFont(weight="bold"))
        self.mode_lbl.grid(row=row, column=0, columnspan=3, sticky="w", padx=6, pady=(6, 2))
        row += 1

        self.mode_seg = ctk.CTkSegmentedButton(
            self.controls,
            values=["grid", "fixed"],
            variable=self.mode_var,
            command=lambda _v: self._toggle_mode_fields(),
        )
        self.mode_seg.grid(row=row, column=0, columnspan=3, sticky="ew", padx=6, pady=4)
        row += 1

        self.grid_frame = ctk.CTkFrame(self.controls, fg_color="transparent")
        self.grid_frame.grid(row=row, column=0, columnspan=3, sticky="ew", padx=4, pady=2)
        self.grid_frame.grid_columnconfigure((1, 3), weight=1)
        self.rows_lbl = ctk.CTkLabel(self.grid_frame, text="")
        self.rows_lbl.grid(row=0, column=0, padx=4)
        ctk.CTkEntry(self.grid_frame, textvariable=self.rows_var, width=64).grid(row=0, column=1, padx=4, sticky="ew")
        self.cols_lbl = ctk.CTkLabel(self.grid_frame, text="")
        self.cols_lbl.grid(row=0, column=2, padx=4)
        ctk.CTkEntry(self.grid_frame, textvariable=self.cols_var, width=64).grid(row=0, column=3, padx=4, sticky="ew")
        row += 1

        self.fixed_frame = ctk.CTkFrame(self.controls, fg_color="transparent")
        self.fixed_frame.grid(row=row, column=0, columnspan=3, sticky="ew", padx=4, pady=2)
        self.fixed_frame.grid_columnconfigure((1, 3), weight=1)
        self.tile_w_lbl = ctk.CTkLabel(self.fixed_frame, text="")
        self.tile_w_lbl.grid(row=0, column=0, padx=4)
        ctk.CTkEntry(self.fixed_frame, textvariable=self.tile_w_var, width=72).grid(row=0, column=1, padx=4, sticky="ew")
        self.tile_h_lbl = ctk.CTkLabel(self.fixed_frame, text="")
        self.tile_h_lbl.grid(row=0, column=2, padx=4)
        ctk.CTkEntry(self.fixed_frame, textvariable=self.tile_h_var, width=72).grid(row=0, column=3, padx=4, sticky="ew")
        self.edges_lbl = ctk.CTkLabel(self.fixed_frame, text="")
        self.edges_lbl.grid(row=1, column=0, padx=4, pady=(6, 0))
        self.edge_seg = ctk.CTkSegmentedButton(
            self.fixed_frame,
            values=["crop", "pad"],
            variable=self.edge_var,
        )
        self.edge_seg.grid(row=1, column=1, columnspan=3, padx=4, pady=(6, 0), sticky="ew")
        row += 1

        self.export_lbl = ctk.CTkLabel(self.controls, text="", font=ctk.CTkFont(weight="bold"))
        self.export_lbl.grid(row=row, column=0, columnspan=3, sticky="w", padx=6, pady=(10, 2))
        row += 1

        self.format_lbl = ctk.CTkLabel(self.controls, text="")
        self.format_lbl.grid(row=row, column=0, sticky="w", padx=6, pady=2)
        ctk.CTkOptionMenu(
            self.controls,
            values=["PNG", "JPEG", "TIFF", "WEBP"],
            variable=self.format_var,
        ).grid(row=row, column=1, columnspan=2, sticky="ew", padx=(4, 6), pady=2)
        row += 1

        self.quality_lbl = ctk.CTkLabel(self.controls, text="")
        self.quality_lbl.grid(row=row, column=0, sticky="w", padx=6, pady=2)
        self.quality_val_lbl = ctk.CTkLabel(self.controls, text="90", width=36)
        self.quality_val_lbl.grid(row=row, column=2, sticky="e", padx=(0, 6))
        ctk.CTkSlider(
            self.controls,
            from_=1,
            to=100,
            variable=self.quality_var,
            command=lambda v: self.quality_val_lbl.configure(text=str(int(float(v)))),
        ).grid(row=row, column=1, sticky="ew", padx=4, pady=2)
        row += 1

        self.bg_lbl = ctk.CTkLabel(self.controls, text="")
        self.bg_lbl.grid(row=row, column=0, sticky="w", padx=6, pady=(2, 8))
        bg_row = ctk.CTkFrame(self.controls, fg_color="transparent")
        bg_row.grid(row=row, column=1, columnspan=2, sticky="ew", padx=(4, 6), pady=(2, 8))
        bg_row.grid_columnconfigure(0, weight=1)
        ctk.CTkEntry(bg_row, textvariable=self.bg_var).grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.bg_white_btn = ctk.CTkButton(bg_row, text="", width=54, command=lambda: self.bg_var.set("#FFFFFF"))
        self.bg_white_btn.grid(row=0, column=1, padx=2)
        self.bg_black_btn = ctk.CTkButton(bg_row, text="", width=54, command=lambda: self.bg_var.set("#000000"))
        self.bg_black_btn.grid(row=0, column=2, padx=2)
        self.bg_pick_btn = ctk.CTkButton(bg_row, text="", width=54, command=self._pick_color)
        self.bg_pick_btn.grid(row=0, column=3, padx=(2, 0))
        row += 1

        self.run_btn = ctk.CTkButton(
            self.controls,
            text="",
            height=40,
            font=ctk.CTkFont(weight="bold"),
            command=self._start_slicing,
        )
        self.run_btn.grid(row=row, column=0, columnspan=3, sticky="ew", padx=6, pady=(10, 6))

        right = ctk.CTkFrame(self)
        right.grid(row=0, column=1, sticky="nsew", padx=(6, 12), pady=12)
        right.grid_rowconfigure(0, weight=1)
        right.grid_columnconfigure(0, weight=1)

        self.canvas = tk.Canvas(right, bg="#181a1f", highlightthickness=0)
        self.canvas.grid(row=0, column=0, sticky="nsew", padx=8, pady=(8, 4))
        self.canvas.bind("<Configure>", lambda _e: self._schedule_preview_redraw())

        footer = ctk.CTkFrame(right, fg_color="transparent")
        footer.grid(row=1, column=0, sticky="ew", padx=8, pady=(4, 8))
        footer.grid_columnconfigure(0, weight=1)

        self.summary_lbl = ctk.CTkLabel(footer, text="", anchor="w")
        self.summary_lbl.grid(row=0, column=0, sticky="w", pady=(0, 4))

        self.progress = ctk.CTkProgressBar(footer)
        self.progress.set(0)
        self.progress.grid(row=1, column=0, sticky="ew", pady=(0, 4))

        self.status_lbl = ctk.CTkLabel(footer, text="", text_color="#9aa5b1", anchor="w")
        self.status_lbl.grid(row=2, column=0, sticky="w")

    def _on_language_change(self, value: str) -> None:
        self.i18n.lang = "fr" if value == "FR" else "en"
        self._apply_language()

    def _apply_language(self) -> None:
        t = self.i18n.t
        self.title(t("app_title"))
        self.controls.configure(label_text=t("panel_settings"))
        self.lang_label.configure(text=t("language"))
        self.source_lbl.configure(text=t("source"))
        self.output_lbl.configure(text=t("output"))
        self.prefix_lbl.configure(text=t("prefix"))
        self.prefix_entry.configure(placeholder_text=t("prefix_placeholder"))
        self.pre_resize_lbl.configure(text=t("pre_resize"))
        self.scale_lbl.configure(text=t("resize_scale"))
        self.maxw_lbl.configure(text=t("resize_max_width"))
        self.mode_lbl.configure(text=t("slice_mode"))
        self.rows_lbl.configure(text=t("rows"))
        self.cols_lbl.configure(text=t("cols"))
        self.tile_w_lbl.configure(text=t("tile_width"))
        self.tile_h_lbl.configure(text=t("tile_height"))
        self.edges_lbl.configure(text=t("edges"))
        self.export_lbl.configure(text=t("export"))
        self.format_lbl.configure(text=t("format"))
        self.quality_lbl.configure(text=t("quality"))
        self.bg_lbl.configure(text=t("background"))
        self.bg_white_btn.configure(text=t("bg_white"))
        self.bg_black_btn.configure(text=t("bg_black"))
        self.bg_pick_btn.configure(text=t("bg_pick"))
        self.run_btn.configure(text=t("running_button") if self._is_running else t("run_button"))

        if self._source_dims is None:
            self.dims_label.configure(text=t("dimensions_empty"))
        else:
            w, h = self._source_dims
            self.dims_label.configure(text=t("dimensions_value", w=f"{w:,}", h=f"{h:,}"))

        if not self._is_running:
            if self._last_count is not None and self._last_output_dir is not None:
                self.status_lbl.configure(text=t("status_done", count=self._last_count, output=self._last_output_dir))
            else:
                self.status_lbl.configure(text=t("status_ready"))

        self._schedule_preview_redraw()

    def _bind_traces(self) -> None:
        for var in (
            self.rows_var,
            self.cols_var,
            self.tile_w_var,
            self.tile_h_var,
            self.edge_var,
            self.scale_var,
            self.max_width_var,
        ):
            var.trace_add("write", lambda *_args: self._schedule_preview_redraw())

    def _toggle_resize_fields(self) -> None:
        is_scale = self.resize_mode_var.get() == "scale"
        self.scale_entry.configure(state="normal" if is_scale else "disabled")
        self.maxw_entry.configure(state="disabled" if is_scale else "normal")
        self._schedule_preview_redraw()

    def _toggle_mode_fields(self) -> None:
        if self.mode_var.get() == "grid":
            self.fixed_frame.grid_remove()
            self.grid_frame.grid()
        else:
            self.grid_frame.grid_remove()
            self.fixed_frame.grid()
        self._schedule_preview_redraw()

    def _pick_input(self) -> None:
        path_str = filedialog.askopenfilename(
            title=self.i18n.t("dialog_open_title"),
            filetypes=SUPPORTED_EXTENSIONS,
        )
        if not path_str:
            return
        path = Path(path_str)
        self.input_var.set(str(path))
        if not self.prefix_var.get().strip():
            self.prefix_var.set(path.stem)

        try:
            self._source_dims = _read_source_dimensions(path)
            w, h = self._source_dims
            self.dims_label.configure(text=self.i18n.t("dimensions_value", w=f"{w:,}", h=f"{h:,}"))
            self.status_lbl.configure(text=self.i18n.t("status_preview_loading"))
            self._preview_pil = _build_preview_image(path)
            self.status_lbl.configure(text=self.i18n.t("status_preview_ready"))
        except Exception as exc:
            self._source_dims = None
            self._preview_pil = None
            self.dims_label.configure(text=self.i18n.t("dimensions_error"))
            messagebox.showerror(self.i18n.t("err_read_title"), str(exc))

        self._redraw_preview()

    def _pick_output(self) -> None:
        folder = filedialog.askdirectory(title=self.i18n.t("dialog_output_title"))
        if folder:
            self.output_var.set(folder)

    def _pick_color(self) -> None:
        color = colorchooser.askcolor(color=self.bg_var.get(), title=self.i18n.t("dialog_color_title"))
        if color and color[1]:
            self.bg_var.set(color[1].upper())

    def _parse_int(self, var: tk.StringVar, fallback: int, minimum: int = 1) -> int:
        try:
            return max(minimum, int(var.get().strip()))
        except ValueError:
            return fallback

    def _parse_float(self, var: tk.StringVar, fallback: float, minimum: float = 0.1) -> float:
        try:
            return max(minimum, float(var.get().strip().replace(",", ".")))
        except ValueError:
            return fallback

    def _build_config(self) -> SliceConfig:
        input_path = Path(self.input_var.get().strip())
        if not input_path.is_file():
            raise ValueError(self.i18n.t("err_invalid_input"))

        output_dir = Path(self.output_var.get().strip() or "output")
        mode: SliceMode = "fixed" if self.mode_var.get() == "fixed" else "grid"
        edge_mode: EdgeMode = "pad" if self.edge_var.get() == "pad" else "crop"

        if self.resize_mode_var.get() == "max_width":
            scale_percent = 100.0
            max_width: int | None = self._parse_int(self.max_width_var, 8192)
        else:
            scale_percent = self._parse_float(self.scale_var, 100.0)
            max_width = None

        prefix = self.prefix_var.get().strip() or None

        return SliceConfig(
            input_path=input_path,
            output_dir=output_dir,
            mode=mode,
            rows=self._parse_int(self.rows_var, 3),
            cols=self._parse_int(self.cols_var, 4),
            tile_width=self._parse_int(self.tile_w_var, 2048),
            tile_height=self._parse_int(self.tile_h_var, 2048),
            edge_mode=edge_mode,
            scale_percent=scale_percent,
            max_width=max_width,
            output_format=self.format_var.get(),
            quality=int(self.quality_var.get()),
            background_color=self.bg_var.get().strip() or "#FFFFFF",
            prefix=prefix,
        )

    def _effective_dimensions(self) -> tuple[int, int] | None:
        if self._source_dims is None:
            return None
        w, h = self._source_dims
        if self.resize_mode_var.get() == "max_width":
            max_w = self._parse_int(self.max_width_var, 0, minimum=0)
            if max_w > 0 and w > max_w:
                ratio = max_w / w
                return max(1, round(w * ratio)), max(1, round(h * ratio))
            return w, h

        scale = self._parse_float(self.scale_var, 100.0)
        if abs(scale - 100.0) > 1e-6:
            ratio = scale / 100.0
            return max(1, round(w * ratio)), max(1, round(h * ratio))
        return w, h

    def _schedule_preview_redraw(self) -> None:
        if self._preview_after_id is not None:
            self.after_cancel(self._preview_after_id)
        self._preview_after_id = self.after(60, self._redraw_preview)

    def _redraw_preview(self) -> None:
        self._preview_after_id = None
        self.canvas.delete("all")

        eff_dims = self._effective_dimensions()
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())

        if self._preview_pil is None or eff_dims is None:
            self.canvas.create_text(
                cw // 2,
                ch // 2,
                text="Select an image to preview the grid",
                fill="#7f8c9a",
                font=("Segoe UI", 13),
            )
            self.summary_lbl.configure(text=self.i18n.t("tiles_empty"))
            return

        eff_w, eff_h = eff_dims
        fit_scale = min((cw - 24) / eff_w, (ch - 24) / eff_h)
        fit_scale = max(fit_scale, 1e-6)
        draw_w = max(1, int(eff_w * fit_scale))
        draw_h = max(1, int(eff_h * fit_scale))
        offset_x = (cw - draw_w) // 2
        offset_y = (ch - draw_h) // 2

        resized_thumb = self._preview_pil.resize((draw_w, draw_h), Image.Resampling.BILINEAR)
        self._preview_tk = ImageTk.PhotoImage(resized_thumb)
        self.canvas.create_image(offset_x, offset_y, anchor="nw", image=self._preview_tk)

        dummy_cfg = SliceConfig(
            input_path=Path("dummy.png"),
            output_dir=Path("output"),
            mode="fixed" if self.mode_var.get() == "fixed" else "grid",
            rows=self._parse_int(self.rows_var, 3),
            cols=self._parse_int(self.cols_var, 4),
            tile_width=self._parse_int(self.tile_w_var, 2048),
            tile_height=self._parse_int(self.tile_h_var, 2048),
            edge_mode="pad" if self.edge_var.get() == "pad" else "crop",
        )
        boxes = compute_tile_boxes(eff_w, eff_h, dummy_cfg)

        for box in boxes:
            x0 = offset_x + box.left * fit_scale
            y0 = offset_y + box.top * fit_scale
            x1 = offset_x + box.right * fit_scale
            y1 = offset_y + box.bottom * fit_scale
            self.canvas.create_rectangle(x0, y0, x1, y1, outline="#38bdf8", width=1)

        self.summary_lbl.configure(
            text=self.i18n.t("tiles_summary", w=f"{eff_w:,}", h=f"{eff_h:,}", count=len(boxes))
        )

    def _start_slicing(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return

        try:
            config = self._build_config()
        except ValueError as exc:
            messagebox.showwarning(self.i18n.t("warn_invalid_params_title"), str(exc))
            return

        self._is_running = True
        self.run_btn.configure(state="disabled", text=self.i18n.t("running_button"))
        self.progress.set(0)
        self.status_lbl.configure(text=self.i18n.t("status_loading"))

        def worker() -> None:
            try:
                def on_progress(done: int, total: int, filename: str) -> None:
                    self.after(0, lambda d=done, t=total, f=filename: self._on_progress(d, t, f))

                paths = slice_image(config, on_progress=on_progress)
                self.after(0, lambda count=len(paths), out=config.output_dir: self._on_done(count, out))
            except Exception as exc:
                self.after(0, lambda err=str(exc): self._on_error(err))

        self._worker_thread = threading.Thread(target=worker, daemon=True)
        self._worker_thread.start()

    def _on_progress(self, done: int, total: int, filename: str) -> None:
        self.progress.set(done / max(1, total))
        self.status_lbl.configure(text=self.i18n.t("status_progress", done=done, total=total, filename=filename))

    def _on_done(self, count: int, output_dir: Path) -> None:
        self._is_running = False
        self._last_count = count
        self._last_output_dir = output_dir
        self.run_btn.configure(state="normal", text=self.i18n.t("run_button"))
        self.progress.set(1)
        self.status_lbl.configure(text=self.i18n.t("status_done", count=count, output=output_dir))
        messagebox.showinfo(self.i18n.t("done_title"), self.i18n.t("done_msg", count=count, output=output_dir))

    def _on_error(self, error_msg: str) -> None:
        self._is_running = False
        self.run_btn.configure(state="normal", text=self.i18n.t("run_button"))
        self.status_lbl.configure(text=self.i18n.t("status_error"))
        messagebox.showerror(self.i18n.t("err_slice_title"), error_msg)


def run_gui() -> None:
    app = TileSlicerApp()
    app.mainloop()