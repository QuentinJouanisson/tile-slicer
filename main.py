from __future__ import annotations

import argparse
import sys
from pathlib import Path

from src.engine import SliceConfig, slice_image


def main() -> None:
    if len(sys.argv) == 1 or (len(sys.argv) == 2 and sys.argv[1] == "--gui"):
        from src.gui import run_gui

        run_gui()
        return

    parser = argparse.ArgumentParser(description="large image slicer")
    parser.add_argument("input", type=Path, help="Source image (PSD, PNG, JPG, TIFF, WEBP)")
    parser.add_argument("-o", "--output", type=Path, default=Path("output"), help="Output directory")
    parser.add_argument("--mode", choices=["grid", "fixed"], default="grid")
    parser.add_argument("--rows", type=int, default=3)
    parser.add_argument("--cols", type=int, default=4)
    parser.add_argument("--tile-w", type=int, default=2048)
    parser.add_argument("--tile-h", type=int, default=2048)
    parser.add_argument("--edge", choices=["crop", "pad"], default="crop")
    parser.add_argument("--scale", type=float, default=100.0, help="Percentage before slicing")
    parser.add_argument("--max-width", type=int, default=None)
    parser.add_argument("--format", default="PNG", help="PNG, JPEG, TIFF, WEBP")
    parser.add_argument("--quality", type=int, default=90)
    parser.add_argument("--bg", default="#FFFFFF", help="Background color for JPEG/padding")
    parser.add_argument("--lang", choices=["en", "fr"], default="en", help="Language for messages")
    args = parser.parse_args()

    config = SliceConfig(
        input_path=args.input,
        output_dir=args.output,
        mode=args.mode,
        rows=args.rows,
        cols=args.cols,
        tile_width=args.tile_w,
        tile_height=args.tile_h,
        edge_mode=args.edge,
        scale_percent=args.scale,
        max_width=args.max_width,
        output_format=args.format,
        quality=args.quality,
        background_color=args.bg,
    )

    def progress(done: int, total: int, name: str) -> None:
        print(f"[{done}/{total}] {name}")

    paths = slice_image(config, on_progress=progress)
    print(f"Terminé : {len(paths)} tuiles générées dans {args.output}")


if __name__ == "__main__":
    main()