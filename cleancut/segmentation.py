"""
Foreground segmentation: separates the main object of a photo from its background.

The pipeline for one image has four steps:

    1. find_object_box  - locate the object with Canny edge detection.
    2. grabcut_mask     - segment the object with GrabCut, started from that box.
    3. remove_shadows   - take cast shadows out of the mask.
    4. clean_mask       - repair the mask so the object stays complete
                          (closes gaps, keeps detached parts, fills small holes).

remove_background() runs all four steps and returns a soft alpha mask
(0 = background, 255 = foreground) with the same size as the input image.
"""

import cv2
import numpy as np

# GrabCut is run on a copy whose longest side is at most this many pixels.
# The mask is scaled back to full size afterwards, which keeps batches fast.
WORK_SIZE = 640


def find_object_box(image, margin=0.03):
    """
    Return the box (x, y, w, h) that surrounds the strongest edges in the image.

    Small edge fragments (texture, noise) are ignored by keeping only edge
    regions whose bounding box is at least 5% of the largest one. The box is
    padded and always leaves a thin border, because GrabCut learns the
    background colors from the pixels outside the box.
    """
    h, w = image.shape[:2]
    border = max(2, int(min(h, w) * margin))

    gray = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (5, 5), 0)
    edges = cv2.dilate(cv2.Canny(gray, 50, 150), None, iterations=2)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    boxes = [cv2.boundingRect(c) for c in contours]
    if boxes:
        largest = max(bw * bh for _, _, bw, bh in boxes)
        points = np.array([(x, y) for x, y, bw, bh in boxes if bw * bh >= 0.05 * largest
                           for x, y in ((x, y), (x + bw, y + bh))])
        x0, y0 = points.min(axis=0) - border
        x1, y1 = points.max(axis=0) + border
    else:
        x0, y0, x1, y1 = 0, 0, w, h

    # Clamp the box so that a border of background pixels always remains.
    x0, y0 = max(x0, border), max(y0, border)
    x1, y1 = min(x1, w - border), min(y1, h - border)
    return int(x0), int(y0), int(x1 - x0), int(y1 - y0)


def run_grabcut(image, labels, box, iterations, mode):
    """
    Run OpenCV's GrabCut and return a binary mask (0 or 255).

    GrabCut initialises its color models with random numbers. The seed is fixed
    so that the same photo always gives the same result.
    """
    cv2.setRNGSeed(0)
    bg_model, fg_model = np.zeros((1, 65)), np.zeros((1, 65))
    cv2.grabCut(image, labels, box, bg_model, fg_model, iterations, mode)
    is_foreground = (labels == cv2.GC_FGD) | (labels == cv2.GC_PR_FGD)
    return np.where(is_foreground, 255, 0).astype(np.uint8)


def grabcut_mask(image, box, iterations=5):
    """Segment the object inside the box; everything outside the box is background."""
    labels = np.zeros(image.shape[:2], np.uint8)
    return run_grabcut(image, labels, box, iterations, cv2.GC_INIT_WITH_RECT)


def remove_shadows(image, mask, box, tolerance=10, darkest=0.4, iterations=3):
    """
    Remove cast shadows that GrabCut labelled as foreground.

    A shadow is darker than the background but keeps the background's color
    (chromaticity). The background color is taken as the median Lab color of
    the pixels outside the box. A foreground pixel is shadow-like when its
    a*/b* color is within `tolerance` of the background and it is darker, but
    not below `darkest` times the background lightness. Darker pixels than that
    belong to a dark object (for example eggplant skin), not to a shadow.

    Shadow-like pixels are marked as "probable background" and GrabCut is run
    again, so its color models decide the final boundary.
    """
    lab = cv2.cvtColor(image, cv2.COLOR_BGR2LAB).astype(np.int16)
    x, y, w, h = box
    outside = np.ones(mask.shape, bool)
    outside[y:y + h, x:x + w] = False
    bg_l, bg_a, bg_b = np.median(lab[outside], axis=0)

    light, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    same_color = (np.abs(a - bg_a) < tolerance) & (np.abs(b - bg_b) < tolerance)
    shadow = (mask > 0) & same_color & (light < bg_l) & (light > darkest * bg_l)
    if shadow.sum() < 0.01 * mask.size:      # no significant shadow found
        return mask

    labels = np.where(mask > 0, cv2.GC_PR_FGD, cv2.GC_BGD).astype(np.uint8)
    labels[shadow] = cv2.GC_PR_BGD
    return run_grabcut(image, labels, None, iterations, cv2.GC_INIT_WITH_MASK)


def clean_mask(mask, min_part=0.05, max_hole=0.005):
    """
    Repair a binary mask so the foreground object is complete.

    min_part : pieces smaller than this fraction of the largest piece are removed
               as noise; larger pieces are kept as parts of the object.
    max_hole : background holes enclosed by the object and smaller than this
               fraction of the image are filled. Larger enclosed openings
               (for example the inside of a cup handle) stay transparent.
    """
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)   # close small gaps in the outline

    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask)
    if count > 1:
        areas = stats[1:, cv2.CC_STAT_AREA]
        keep = 1 + np.flatnonzero(areas >= min_part * areas.max())
        mask = np.where(np.isin(labels, keep), 255, 0).astype(np.uint8)

    h, w = mask.shape
    count, labels, stats, _ = cv2.connectedComponentsWithStats(255 - mask)
    for i in range(1, count):
        x, y, bw, bh, area = stats[i]
        touches_border = x == 0 or y == 0 or x + bw == w or y + bh == h
        if not touches_border and area < max_hole * h * w:
            mask[labels == i] = 255
    return mask


def remove_background(image, box=None, iterations=5, feather=1.5, shadows=True):
    """
    Compute the alpha mask of the main object in a BGR image.

    box        : optional (x, y, w, h) in full-image pixels drawn by the user;
                 when omitted the box is found automatically.
    iterations : number of GrabCut refinement rounds.
    shadows    : when True, cast shadows are removed from the mask.
    feather    : blur radius (pixels) that softens the cut-out edge.
    """
    h, w = image.shape[:2]
    scale = min(1.0, WORK_SIZE / max(h, w))
    small = cv2.resize(image, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA)

    if box is None:
        small_box = find_object_box(small)
    else:
        small_box = tuple(max(1, round(v * scale)) for v in box)

    mask = grabcut_mask(small, small_box, iterations)
    if shadows:
        mask = remove_shadows(small, mask, small_box)
    mask = clean_mask(mask)
    alpha = cv2.resize(mask, (w, h), interpolation=cv2.INTER_LINEAR)
    if feather > 0:
        alpha = cv2.GaussianBlur(alpha, (0, 0), feather)
    return alpha
