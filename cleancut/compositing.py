"""
Background fill: places the cut-out object on a new background.

Three fill modes are supported:
    "transparent" - the alpha mask becomes the PNG transparency channel.
    "color"       - the object is blended over a solid color.
    "image"       - the object is blended over another picture.
"""

import cv2
import numpy as np


def fit_background(background, height, width):
    """Scale and center-crop a background picture so it covers (height, width) without stretching."""
    bh, bw = background.shape[:2]
    scale = max(width / bw, height / bh)
    resized = cv2.resize(background, (int(np.ceil(bw * scale)), int(np.ceil(bh * scale))))
    top = (resized.shape[0] - height) // 2
    left = (resized.shape[1] - width) // 2
    return resized[top:top + height, left:left + width]


def apply_fill(image, alpha, mode, color=(255, 255, 255), background=None):
    """
    Combine a BGR image and its alpha mask according to the fill mode.

    color      : (R, G, B) used by the "color" mode.
    background : BGR picture used by the "image" mode.
    Returns a BGRA image for "transparent", otherwise a BGR image.
    """
    if mode == "transparent":
        return np.dstack([image, alpha])

    h, w = image.shape[:2]
    if mode == "image" and background is not None:
        new_bg = fit_background(background, h, w)
    else:
        new_bg = np.full_like(image, color[::-1])   # RGB -> BGR

    # Alpha blending: output = a * foreground + (1 - a) * background
    a = alpha[..., None].astype(np.float32) / 255.0
    return (image * a + new_bg * (1.0 - a)).astype(np.uint8)
