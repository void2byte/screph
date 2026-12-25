# Overlap of a scrolling area

Take two fresh body ROIs of the same geometry; separate the fixed header/footer,
cursor and animation. Determine the direction: a positive d means that
`previous[d:,:]` corresponds to `current[:H-d,:]`, the content moves up.
Check a finite range of d, a minimum overlap height and the validity of each
compared area. A signed/float difference is mandatory for uint8 images.

1. From row features (mean/std/gradient) obtain several candidates.
2. Compare dense pixels only within their overlap, normalize the error by the number
   of compared pixels. Do not reward a small overlap with a low SAD sum.
3. Check the best and an independent runner-up, sufficient texture and preservation
   of row keys. Periodic stripes may give several equally good
   d; a blank frame does not confirm the absence of motion.
4. For an ambiguous/cut frame return relocalize/unobservable. Do not substitute
   the previous shift, a quarter of the height or the expected wheel delta.
5. Store a stitch as a derivative with separate source frames, offsets and seams.
   Do not click on it: find the same full key on the current viewport,
   check uniqueness and the coordinate contract before the action.

[scrollshot 2566b49](https://github.com/jbonney/scrollshot/blob/2566b49837c5e82f26fcaa6d77222a01ac8df095/src/stitch.rs)
uses row SAD voting and seam; on failure it substitutes the previous scroll
or H/4. This branch is not carried over. [scrollsnap 059d8aa](https://github.com/Haruhiyuki/scrollsnap/blob/059d8aa9fa63e3e43f81984362fb3fa76fcb016d/src/scrollsnap/alignment.py)
separates coarse signatures/dense refinement, overlap and competing score.
The threshold numbers and claimed accuracy of the sources are not carried over
without trials.

A local check of our own formula: unique synthetic rows with a known
d=5 gave the minimum MAE=0 only for 5; periodic rows gave several
zero minima. This is a check of the overlap math, not a qualification of scrolling
or stitching of a real interface. Screph has no dedicated
operation for matching scrolled frames.
