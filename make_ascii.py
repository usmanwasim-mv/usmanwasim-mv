"""Turns a portrait photo into ASCII art for the profile card (run once, on your own computer).

The card's face was made with:

    python make_ascii.py photo.png --face-only --crop 125,10,285,192 --neck 175 --rows 25 \
        --dark 80 --skin 0 --dither 0.6                                     -> writes ascii_art.txt

  --crop   the part of the photo to use: left,top,right,bottom in pixels
  --neck   how far down the crop (in pixels) the head ends, just under the chin
  --rows   how tall the art is, in lines (default 28)
  --face-only   only the head (hair, face, beard), nothing below the chin
  --dark   how dark the hair and beard are, 0-255 (lower keeps a busy background out)
  --skin   how much of the face is left empty, 0-1 (0 = light texture everywhere)
  --boost  above 1 = bolder features · --dither  0-1, how much neighbouring shades blend

Works best on a photo with dark hair against a lighter background. The person is cut out, so
the background stays empty. Each character-sized square of the photo gets the character that
matches it in shade and shape, from the characters the example card uses.
Needs Pillow, NumPy, SciPy and the Consolas font (Windows).
"""
import argparse

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps
from scipy import ndimage
from scipy.spatial import ConvexHull

FONT = r"C:\Windows\Fonts\consola.ttf"   # Consolas, the card's font
CELL_W, CELL_H = 9, 20                   # one character on the card: 8.8 x 20 px
SUB_R, SUB_C = 4, 3                      # each character is compared on a 4 x 3 grid of patches
# The characters the example card uses: lowercase letters, a few heavy capitals and light symbols.
CHARS = " `'\".,:;!|iljkhnmrwypgbd@%MNHW*^[]{}/\\"


def hull_mask(mask, shape):
    """The outline drawn around all the True pixels, filled in."""
    ys, xs = np.nonzero(mask)
    pts = np.column_stack([xs, ys])
    im = Image.new("L", (shape[1], shape[0]))
    ImageDraw.Draw(im).polygon([tuple(pts[i]) for i in ConvexHull(pts).vertices], fill=255)
    return np.asarray(im) > 0


def cut_out(L, neck, head_dark=105, body_dark=150, face_only=False):
    """True where the person is. L = the photo in greys."""
    h, w = L.shape
    # Head: the outline around the hair and the beard, which takes in the face between them.
    top = ndimage.binary_opening(L < head_dark, iterations=2)
    top[neck:] = False
    lab, n = ndimage.label(top)
    sizes = ndimage.sum(top, lab, range(1, n + 1))
    hair = lab == (np.argmax(sizes) + 1)
    hx = np.nonzero(hair.any(axis=0))[0]
    for i in range(1, n + 1):                 # beard and eyebrows: dark pieces under the hair
        xs = np.nonzero((lab == i).any(axis=0))[0]
        if sizes[i - 1] > 150 and xs.min() >= hx.min() - 10 and xs.max() <= hx.max() + 10:
            hair |= lab == i
    head = hull_mask(hair, L.shape)
    if face_only:
        return head, head

    # Body: the outline around the dark clothes that reach the bottom edge. It follows the
    # shoulder line and takes in the shirt.
    low = ndimage.binary_opening(L < body_dark, iterations=2)
    low[:neck] = False
    lab, _ = ndimage.label(low)
    ids = [i for i in np.unique(lab[-1, :]) if i and (lab == i).sum() > 500]
    body = hull_mask(np.isin(lab, ids), L.shape)

    # Join them by filling the short gap at the neck.
    person = np.pad(head | body, ((40, 40), (0, 0)), mode="edge")
    person = ndimage.binary_closing(person, structure=np.ones((61, 1)))[40:-40]
    person = ndimage.binary_fill_holes(np.pad(person, ((0, 1), (0, 0)), constant_values=True))[:-1]
    return person, head


def patches(a):
    """Average ink in a SUB_R x SUB_C grid of patches, per character cell. a: (..., CELL_H, CELL_W).
    Only the 16 px band a letter is drawn in counts, not the gap between lines."""
    s = a.shape[:-2]
    band = a[..., 2:18, :]
    return band.reshape(*s, SUB_R, 16 // SUB_R, SUB_C, CELL_W // SUB_C).mean(axis=(-3, -1)).reshape(*s, -1)


def best_chars(cells, inside, shapes, shape_weight, dither):
    """For each cell (rows x cols x patches), the character closest in shade first, then in shape.

    Letters usually carry more ink in the middle of their cell than at the top and bottom; that
    habit is taken out of each letter's shape, so tall letters such as j and g don't win every
    even patch. Dithering passes each cell's leftover shade on to its neighbours, which mixes
    the characters and blends the shades. `inside` marks the cells that are part of the person."""
    rows, cols, _ = cells.shape
    gm = shapes.mean(1)
    habit = ((shapes - gm[:, None]) / np.maximum(gm[:, None], 1e-6))[gm > 0.02].mean(0)
    own_shape = shapes - gm[:, None] - gm[:, None] * habit
    err = np.zeros((rows + 1, cols + 2))
    best = np.zeros((rows, cols), dtype=int)       # 0 = the space, first in the sorted list
    for r in range(rows):
        for c in range(cols):
            if not inside[r, c]:
                continue
            cell = cells[r, c]
            shade = cell.mean() + err[r, c + 1]
            score = (shade - gm) ** 2 * cell.size + shape_weight * ((cell - cell.mean() - own_shape) ** 2).sum(1)
            k = int(score.argmin())
            best[r, c] = k
            e = (shade - gm[k]) * dither
            err[r, c + 2] += e * 7 / 16
            err[r + 1, c] += e * 3 / 16
            err[r + 1, c + 1] += e * 5 / 16
            err[r + 1, c + 2] += e * 1 / 16
    return best


def glyph_shapes():
    """Every character drawn the way the card draws it, as patch averages: its shade and rough shape."""
    font = ImageFont.truetype(FONT, 16)
    chars = sorted(set(CHARS))
    shapes = []
    for ch in chars:
        im = Image.new("L", (CELL_W, CELL_H))
        ImageDraw.Draw(im).text((0, 2), ch, font=font, fill=255)
        shapes.append(patches(np.asarray(im, dtype=float) / 255))
    return chars, np.array(shapes)


def to_ascii(path, crop, neck, rows=28, face_only=False, head_dark=105, skin=0.45, boost=1.0,
             shape_weight=0.4, dither=0.5):
    photo = Image.open(path).convert("RGB").crop(crop)
    L = np.asarray(photo.convert("L"), dtype=float)
    person, head = cut_out(L, neck, head_dark, face_only=face_only)

    # Ink = how dark each spot is, so hair, eyebrows, eyes and beard are drawn. The head and the
    # body each get their own contrast. Then the lightest part (skin) is set to no ink at all,
    # which leaves the face open and clean, like the example card.
    inv = Image.fromarray(np.uint8(255 - L))
    face = np.asarray(ImageOps.equalize(inv, mask=Image.fromarray(np.uint8((person & head) * 255))))
    rest = face if face_only else np.asarray(
        ImageOps.equalize(inv, mask=Image.fromarray(np.uint8((person & ~head) * 255))))
    ink = np.clip((np.where(head, face, rest) / 255 - skin) / (0.97 - skin), 0, 1) ** (1 / boost)
    ink[~person] = 0

    # Cut the picture into character-sized squares. Each square gets the character that matches
    # it best in shade AND rough shape, patch by patch: dark areas mix @ M % N H, mid-tones
    # k j | !, light edges ' , . and slopes / \. So the shades blend like in the example card.
    h, w = L.shape
    cols = round(rows * w / h * 20 / 8.8)
    big = Image.fromarray(np.uint8(ink * 255)).resize((cols * CELL_W, rows * CELL_H), Image.Resampling.LANCZOS)
    big = big.filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=2))
    cells = (np.asarray(big, dtype=float) / 255).reshape(rows, CELL_H, cols, CELL_W).transpose(0, 2, 1, 3)
    chars, shapes = glyph_shapes()
    cells = patches(cells) * shapes.mean(1).max()          # full ink = the darkest character
    inside = np.asarray(Image.fromarray(np.uint8(person * 255)).resize((cols, rows), Image.Resampling.BOX)) > 100
    best = best_chars(cells, inside, shapes, shape_weight, dither)
    lines = ["".join(chars[i] for i in row).rstrip() for row in best]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    indent = min(len(l) - len(l.lstrip()) for l in lines if l)   # drop the empty margin on the left
    return "\n".join(l[indent:] for l in lines) + "\n"


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("photo")
    ap.add_argument("--crop", required=True, help="left,top,right,bottom")
    ap.add_argument("--neck", type=int, required=True)
    ap.add_argument("--rows", type=int, default=28)
    ap.add_argument("--face-only", action="store_true", help="only the head: hair, face and beard")
    ap.add_argument("--dark", type=int, default=105, help="how dark hair and beard are (0-255)")
    ap.add_argument("--skin", type=float, default=0.45, help="share of the face left empty (0-1)")
    ap.add_argument("--boost", type=float, default=1.0, help="above 1 = bolder features")
    ap.add_argument("--shape", type=float, default=0.4, help="how much the shape counts next to the shade")
    ap.add_argument("--dither", type=float, default=0.5, help="0-1, how much neighbouring shades blend")
    ap.add_argument("--out", default="ascii_art.txt")
    a = ap.parse_args()
    art = to_ascii(a.photo, tuple(int(v) for v in a.crop.split(",")), a.neck, a.rows, a.face_only, a.dark,
                   a.skin, a.boost, a.shape, a.dither)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write(art)
    print(art)
