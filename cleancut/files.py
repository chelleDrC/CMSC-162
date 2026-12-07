"""
Folder and file helpers for batch processing.

OpenCV's imread/imwrite cannot open paths with non-ASCII characters on Windows,
so images are read and written through NumPy byte buffers instead.
"""

from pathlib import Path

import cv2
import numpy as np

IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".bmp", ".tif", ".tiff", ".webp"}


def list_images(folder):
    """Return the image files in a folder, sorted by name."""
    return sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in IMAGE_TYPES)


def read_image(path):
    """Read an image file as a BGR array (any alpha channel is dropped)."""
    return cv2.imdecode(np.fromfile(str(path), np.uint8), cv2.IMREAD_COLOR)


def save_png(image, folder, source_path):
    """Save the result as '<original name>_cutout.png' in the output folder and return its path."""
    out_path = Path(folder) / f"{Path(source_path).stem}_cutout.png"
    cv2.imencode(".png", image)[1].tofile(str(out_path))
    return out_path
