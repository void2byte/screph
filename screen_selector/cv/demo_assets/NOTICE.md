# Screph CV teaching images — pack 1.0.0

This offline pack contains 12 established scikit-image demonstration images,
downloaded on 2026-09-08. Original encoded images total 3,181,383 bytes (3.034 MiB).
No scikit-image installation, model download, or network connection is required
to list or open the bundled examples.

The exact source revisions, download URLs, SHA-256 digests, image dimensions,
authors, license evidence, tasks and upstream transformations are recorded in
[manifest.json](manifest.json). Screph did not resize or recompress the files.
Its loader expands grayscale to RGB, composites alpha over white where present,
then returns a contiguous BGR uint8 copy; the original bytes remain unchanged.
The larger eagle sample deliberately retains its 1826 × 2019 detail for checking
different input dimensions. The starter selection contains six smaller images.

## Origins and rights

The primary dataset definitions are the official scikit-image v0.25.2
[`_fetchers.py`](https://github.com/scikit-image/scikit-image/blob/e8a42ba85aaf5fd9322ef9ca51bc21063b22fcae/skimage/data/_fetchers.py).
Its image digests were checked against the corresponding
[`_registry.py`](https://github.com/scikit-image/scikit-image/blob/e8a42ba85aaf5fd9322ef9ca51bc21063b22fcae/skimage/data/_registry.py).
Eleven image files use that commit. Eagle uses the official data repository's
commit `1e4f62ac31ba4553d176d4473a5967ad1b076d62`, as pinned in the registry.

| Image | Creator / source | Image rights documented upstream |
|---|---|---|
| Camera | Lav Varshney | CC0; replacement image introduced in scikit-image 0.18 |
| Coffee cup | Rachel Michetti; courtesy of Pikolo Espresso Bar | CC0 |
| Printed text | Retardo, English Wikipedia, Corner.png | Public-domain dedication by author |
| Cell in saline | Paul Müller and collaborators | CC0 |
| Chelsea the cat | Stefan van der Walt | CC0 |
| Horse silhouette | Andreas Preuss (marauder), Openclipart | CC0 |
| Brick wall | CC0Textures / ambientCG, Bricks25; scikit-image processing | CC0 source |
| Grass texture | linolafett, DeviantArt, Grass-01; scikit-image processing | CC0 source |
| Gravel texture | CC0Textures / ambientCG, Gravel04; scikit-image processing | CC0 source |
| Motion-blurred clock | Stefan van der Walt | Public-domain dedication by photographer |
| Rocket launch | SpaceX, DSCOVR / Falcon 9 photograph | Public-domain release by SpaceX |
| Golden eagle | Dayane Machado | CC0 |

The text image's author declaration is also available on the original
[Corner.png file page](https://commons.wikimedia.org/wiki/File:Corner.png).
Other original references documented by scikit-image include
[Grass-01](https://www.deviantart.com/linolafett/art/Grass-01-434853879),
[the horse](https://openclipart.org/detail/158377/horse-by-marauder) and
[the SpaceX photograph](https://www.flickr.com/photos/spacexphotos/16511594820/in/photostream/).

CC0 permits copying, modification and redistribution, including with Screph and
user-created projects. Its full terms are in [CC0-1.0.txt](licenses/CC0-1.0.txt),
reproduced from the pinned SPDX license-list-data v3.26.0 text and corresponding
to the [Creative Commons legal code](https://creativecommons.org/publicdomain/zero/1.0/legalcode).
The three public-domain entries use the individual releases cited above, not an
inferred CC0 label. The upstream scikit-image copyright/license notice, including
its BSD redistribution terms, is retained in
[scikit-image-LICENSE.txt](licenses/scikit-image-LICENSE.txt).
Names, logos and depicted entities do not imply endorsement of Screph or a user
project. The original rights statements remain applicable to copied images.

When an image becomes a persisted CV input, retain the catalog provenance and
notices returned by `CVDemoImage.provenance()` with the frozen pixels. A stored
project must not rely on the installation path or on a future version of this pack.

## Selection and reproduction

The set covers grayscale/contrast, color, object contours, morphology, texture,
edges/corners, photographed text, blur and natural scenes. These examples are
illustrative inputs, not ground-truth datasets or claims of algorithm accuracy.
Moon, page and colorwheel were excluded because the reviewed per-image dataset
definitions did not state sufficiently explicit image rights. Coins was excluded
because the reviewed definition only stated that no restrictions were known.
The camera image is the current CC0 replacement, not its earlier restricted namesake.

From the repository root, with the normal development environment:

```powershell
.\.venv\Scripts\python.exe scripts/dev/fetch_cv_demo_images.py fetch
.\.venv\Scripts\python.exe scripts/dev/fetch_cv_demo_images.py verify
```

`fetch --output-dir <fresh-directory>` reproduces the pack separately. Downloads
are finite, HTTPS-only, bound to the declared revisions, sizes and digests, and
checked before individual files replace their targets. `verify` is fully offline.
The application has no automatic repair or download path for a missing asset;
the catalog reports a specific error. The standard Nuitka data-directory manifest
includes this complete folder, with images and license notices, for both profiles.
