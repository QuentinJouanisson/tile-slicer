from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Literal

from PIL import Image, ImageColor
from psd_tools import PSDImage

# Autorise les images très haute résolution (ex. 28000x18000 px)
Image.MAX_IMAGE_PIXELS = None

SliceMode = Literal["grid", "fixed"]
EdgeMode = Literal["crop", "pad"]
ProgressCallback = Callable[[int, int, str], None]


@dataclass(slots=True)
class SliceConfig:
    input_path: Path
    output_dir: Path
    mode: SliceMode = "grid"
    # Mode "grid"
    rows: int = 3
    cols: int = 4
    # Mode "fixed"
    tile_width: int = 2048
    tile_height: int = 2048
    edge_mode: EdgeMode = "crop"
    # Pré-redimensionnement en amont (0 = désactivé)
    scale_percent: float = 100.0
    max_width: int | None = None
    # Export
    output_format: str = "PNG"
    quality: int = 90
    background_color: str = "#FFFFFF"
    prefix: str | None = None


@dataclass(slots=True)
class TileBox:
    row: int
    col: int
    left: int
    top: int
    right: int
    bottom: int


def load_image(path: Path) -> Image.Image:
    """Charge une image PSD ou raster en mémoire (Pillow)."""
    suffix = path.suffix.lower()
    if suffix == ".psd":
        psd = PSDImage.open(path)
        composite = psd.composite()
        if composite is None:
            raise ValueError(f"Impossible de composer le PSD : {path}")
        return composite.convert("RGBA")

    img = Image.open(path)
    img.load()
    return img


def apply_upstream_resize(
    img: Image.Image,
    scale_percent: float = 100.0,
    max_width: int | None = None,
) -> Image.Image:
    """Réduit la résolution avant découpe pour gagner en RAM et en vitesse."""
    width, height = img.size
    target_w, target_h = width, height

    if max_width is not None and max_width > 0 and width > max_width:
        ratio = max_width / width
        target_w = max(1, round(width * ratio))
        target_h = max(1, round(height * ratio))
    elif scale_percent > 0 and abs(scale_percent - 100.0) > 1e-6:
        ratio = scale_percent / 100.0
        target_w = max(1, round(width * ratio))
        target_h = max(1, round(height * ratio))

    if (target_w, target_h) == (width, height):
        return img

    resampling = getattr(Image, "Resampling", Image).LANCZOS
    return img.resize((target_w, target_h), resample=resampling)


def compute_tile_boxes(
    width: int,
    height: int,
    config: SliceConfig,
) -> list[TileBox]:
    """Calcule les coordonnées (left, top, right, bottom) de chaque tuile."""
    boxes: list[TileBox] = []

    if config.mode == "grid":
        cols = max(1, config.cols)
        rows = max(1, config.rows)
        for r in range(rows):
            top = (r * height) // rows
            bottom = ((r + 1) * height) // rows
            for c in range(cols):
                left = (c * width) // cols
                right = ((c + 1) * width) // cols
                boxes.append(TileBox(r, c, left, top, right, bottom))
        return boxes

    if config.mode == "fixed":
        tw = max(1, config.tile_width)
        th = max(1, config.tile_height)
        rows = (height + th - 1) // th
        cols = (width + tw - 1) // tw
        for r in range(rows):
            top = r * th
            bottom = min(height, (r + 1) * th)
            for c in range(cols):
                left = c * tw
                right = min(width, (c + 1) * tw)
                boxes.append(TileBox(r, c, left, top, right, bottom))
        return boxes

    raise ValueError(f"Mode de découpe inconnu : {config.mode}")


def _prepare_tile_for_format(
    tile: Image.Image,
    output_format: str,
    background_color: str,
) -> Image.Image:
    fmt = output_format.upper()
    if fmt in {"JPEG", "JPG"}:
        bg_rgb = ImageColor.getrgb(background_color)
        if tile.mode in {"RGBA", "LA"} or (tile.mode == "P" and "transparency" in tile.info):
            rgba = tile.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (*bg_rgb, 255))
            return Image.alpha_composite(bg, rgba).convert("RGB")
        return tile.convert("RGB")
    return tile


def slice_image(
    config: SliceConfig,
    on_progress: ProgressCallback | None = None,
) -> list[Path]:
    """Exécute le pipeline complet : chargement, resize, découpe et export."""
    input_path = Path(config.input_path)
    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    prefix = config.prefix or input_path.stem
    fmt = config.output_format.upper()
    ext = "jpg" if fmt == "JPEG" else fmt.lower()

    img = load_image(input_path)
    img = apply_upstream_resize(img, config.scale_percent, config.max_width)

    width, height = img.size
    boxes = compute_tile_boxes(width, height, config)
    total = len(boxes)
    saved_paths: list[Path] = []

    for idx, box in enumerate(boxes, start=1):
        tile = img.crop((box.left, box.top, box.right, box.bottom))

        if config.mode == "fixed" and config.edge_mode == "pad":
            target_size = (config.tile_width, config.tile_height)
            if tile.size != target_size:
                pad_mode = "RGBA" if img.mode == "RGBA" else "RGB"
                pad_color = (
                    (0, 0, 0, 0)
                    if pad_mode == "RGBA"
                    else ImageColor.getrgb(config.background_color)
                )
                padded = Image.new(pad_mode, target_size, pad_color)
                padded.paste(tile, (0, 0))
                tile = padded

        prepared = _prepare_tile_for_format(tile, fmt, config.background_color)
        filename = f"{prefix}_r{box.row:02d}_c{box.col:02d}.{ext}"
        out_path = output_dir / filename

        save_kwargs: dict[str, object] = {}
        if fmt in {"JPEG", "JPG", "WEBP"}:
            save_kwargs["quality"] = config.quality
        if fmt == "PNG":
            save_kwargs["optimize"] = True

        prepared.save(out_path, format=fmt, **save_kwargs)
        saved_paths.append(out_path)

        if on_progress is not None:
            on_progress(idx, total, filename)

    return saved_paths