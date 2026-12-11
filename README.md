> [!WARNING]
> **DO NOT MERGE THIS BRANCH INTO `main`.**
> This branch holds only the CMSC 162 Final Project. It does not share history with `main`.

# CleanCut: Batch Background Removal for Local Produce Photos

CMSC 162 Introduction to Image and Video Processing, Final Project
(Project 1: Background Subtraction)

**Authors:** Richelle de Arce and Janelle Ojanola

CleanCut removes the background from every image in a folder and replaces it with a
transparent, solid-color, or picture background. It is aimed at small farmers and
local sellers who photograph their produce and products for online listings.

## Features

- **Batch processing:** all images in the input folder are processed and saved to an output folder.
- **Three background fill options:** transparent (PNG), solid color, or another image.
- **Automatic object detection:** Canny edge detection finds the object, and GrabCut segments it.
- **Complete foreground:** a mask clean-up step closes gaps, keeps detached parts of the
  object, and fills small holes so the object is not cut.
- **Cast-shadow removal:** shadows on the table are detected by color and removed from the mask.
- **Repeatable results:** the same photo and settings always give the same cut-out.
- **Manual correction:** if an automatic result is wrong, drag a box around the object
  on the *Original* preview and that image is segmented again.

## Requirements

- Python 3.10 or newer (with `tkinter`, which is included in standard Python installs)
- Packages: OpenCV, NumPy, Pillow

```
pip install -r requirements.txt
```

## Running

```
python main.py
```

## How to use

1. **Choose Input Folder:** select a folder of images (`.jpg`, `.png`, `.bmp`, `.tif`, `.webp`).
   By default, results go to a `cutouts` subfolder, or you can use **Choose Output Folder**.
2. **New Background:** pick *Transparent*, *Solid color* (with **Pick Color**), or *Image*
   (with **Pick Background Image**). Changing the fill updates the preview immediately.
3. **Preview Selected:** processes the highlighted image and shows the result.
   If part of the object is missing or extra background remains, drag a box around the
   object on the *Original* preview. **Reset Box to Auto** returns to automatic detection.
4. **Process All and Save:** processes every image and saves `<name>_cutout.png` files.
   The status line reports the total time and the average time per image.

Options:

- *GrabCut iterations* sets how many refinement rounds run (more rounds are slower but more accurate).
- *Edge softness* sets how much the cut-out edge is blurred.
- *Remove cast shadows* turns the shadow-removal step on or off.

Sample photos are in `samples/`. Their authors and licenses are listed in
[samples/CREDITS.md](samples/CREDITS.md).

## How it works

| Step | Function | Technique |
|------|----------|-----------|
| 1. Locate the object | `find_object_box` | Gaussian blur, Canny edge detection, contour bounding boxes |
| 2. Segment | `grabcut_mask` | GrabCut (Gaussian mixture color models + graph cut) |
| 3. Remove shadows | `remove_shadows` | Lab color comparison with the background, then a second GrabCut pass |
| 4. Clean the mask | `clean_mask` | Morphological closing, connected components, hole filling |
| 5. Fill background | `apply_fill` | Alpha blending: `out = a * object + (1 - a) * background` |

Segmentation runs on a copy whose longest side is 640 px. The mask is then scaled back
to full size, which keeps batches fast.

## Code layout

```
main.py                    entry point
cleancut/segmentation.py   steps 1-4: object box, GrabCut, shadow removal, mask clean-up
cleancut/compositing.py    step 5: transparent / color / image fill
cleancut/files.py          folder listing, image reading and saving
cleancut/ui.py             tkinter window
docs/                      final project report
samples/                   sample input photos and their credits
```

## License

The source code is released under the MIT License. See [LICENSE](LICENSE).
The sample photos keep their own licenses. See [samples/CREDITS.md](samples/CREDITS.md).
