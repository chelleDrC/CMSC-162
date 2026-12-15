# CleanCut: Batch Background Removal for Local Produce Photos

CMSC 162 Introduction to Image and Video Processing
Final Project: Background Subtraction

**Authors:** Richelle de Arce and Janelle Ojanola

CleanCut removes the background from every image in a folder and replaces it with a
transparent, solid-color, or picture background. It is aimed at small farmers and
local sellers who photograph their produce and products for online listings.

## Features

- **Folder of photos:** open a whole folder, cut out each photo, and save the ones you keep to an output folder in one step.
- **Three background fill options:** transparent (PNG), solid color, or another image.
- **Automatic object detection:** Canny edge detection finds the object, and GrabCut segments it.
- **Complete foreground:** a mask clean-up step closes gaps, keeps detached parts of the
  object, and fills small holes so the object is not cut.
- **Cast-shadow removal:** shadows on the table are detected by color and removed from the mask.
- **Repeatable results:** the same photo and settings always give the same cut-out.
- **You choose the object box:** each photo starts without a box. Draw a box around the object
  on the *Original* preview, or click **Auto-detect box** to let CleanCut find it. **Undo**
  (or Ctrl+Z) goes back one change.
- **Review before saving:** processed photos appear in a *Results* list with a thumbnail of the
  cut-out and a tick box. Untick the photos you do not want, and only the ticked ones are saved.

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

1. **Choose photos:** click *Choose Photo Folder* and select a folder of images
   (`.jpg`, `.png`, `.bmp`, `.tif`, `.webp`).
2. **Background:** pick *Transparent*, *Solid color* (click the color swatch to change the color),
   or *Image* (click *Browse...*). The background belongs to the selected photo, and changing it
   updates that photo's previews immediately.
3. **Adjustments:** these belong to the selected photo. *GrabCut* sets how many refinement passes
   run (more passes are slower), *Edge softness* sets how much the cut-out edge is blurred, and
   *Remove cast shadows* turns the shadow-removal step on or off. Hover over the (i) marks for a
   short explanation of each. Every photo starts with the defaults.
   Once a folder is chosen, *Apply to All Photos* (under the shadow checkbox) uses the selected
   photo's settings on every photo, gives photos without a box an automatic one (boxes you drew are
   kept), and cuts them all out, so every photo appears in the *Results* list. You can then change
   any single photo. *Undo Apply to All* puts the photos back to how they were before, except the
   ones you changed afterward.
4. **Remove backgrounds:** click a photo in the *Photos* list. It shows on the left with no box.
   Draw a box around the object (the box is neon red), or click *Auto-detect box*, and the photo
   is cut out right away. *Undo* (Ctrl+Z) steps back.
5. **Review and save:** every processed photo appears in the *Results* list with a thumbnail,
   a status (*Ready*, *Discarded*, *Saved*) and a tick box. Untick the photos you do
   not want, optionally choose an output folder (the default is a `cutouts` subfolder), and click
   *Save N selected* to write `<name>_cutout.png` files. The count above the list shows how many
   photos are selected.

Adjustments and the background belong to each photo. Changing them affects only the selected
photo, and each file is saved with its own adjustments and background.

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
cleancut/session.py        interface state without tkinter: drawn boxes with undo, results, ticked photos
samples/                   sample input photos and their credits
```

## License

The source code is released under the MIT License. See [LICENSE](LICENSE).
The sample photos keep their own licenses. See [samples/CREDITS.md](samples/CREDITS.md).
