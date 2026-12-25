# Table structure and binding OCR to cells

## Contract

Input: the found container, separate header/body ROI, OCR boxes, the full record key and
columns. Output: ordered x/y boundaries, cells with partial visibility, OCR assignment
and the result of the record search: unique/absent_in_viewport/ambiguous/partial. The
visible row index is not a permanent record ID. The output scheme and pseudocode
describe an algorithm, not a Screph API.

## Annotation on Canvas

Before choosing an algorithm, create a model on Canvas. Separate stable features of
boundaries and headers from the changeable names, numbers and selection inside the table.
Read `canvas.describe_region_tools`, `canvas.describe_feature_tools`,
`canvas.describe_relations` and the current `canvas.inspect_objects`. Create
container/header/body, areas of the required columns and the features that define their
edges. Link areas with features by associations. To make a feature belong to a structural
Selection Area, use `canvas.assign_feature_owner` separately. Use real IDs.

In the description of each dependent area, state the source of the left/right/top/bottom
edge and the offsets in declared units. A cell area covers the full width of the field so
that a longer new name is not cut off at the width of the sample. Prefer visible
separators. If there are none, tie the edges to header features and account for text
alignment and inner padding. The last field is bounded by the table edge; an
unknown neighboring column also forms a boundary.

Annotate a sample/role of the repeating row and its fields. Define features of the
current row boundaries and of the full key. Use a uniform grid only when regularity is
confirmed; it does not replace variable row height. Describe the fixed
header, the scrollable body and partially visible rows separately. A visible panel title
identifies the panel but does not prove that its cells are readable.

A Canvas association is not an executable resize formula. Dependencies must be clear from
the saved objects, relations and descriptions. Save the project with
`project.save_current` and pass exactly this version to Code by the returned
`saved_receipt`. The following sections help to choose features/CV; implementing a
program is not a condition for completing the annotation.

## Choosing boundary features: lines and bands

1. Grayscale → binary foreground lines. Compare global/adaptive threshold: inversion is
   determined by polarity. Thin lines must not disappear.
2. Morphological opening with a horizontal kernel `(kx,1)` and a vertical `(1,ky)`
   extracts long boundaries. k is set by the minimum separator length: too large loses
   short boundaries, too small keeps letter strokes.
3. Projections of the masks along the axes give peaks; merge neighboring pixels of one
   thick line into a band, then take the center. Check line coverage across the
   container. Underlining and a group separator do not become a column.
4. Consecutive x/y boundaries form candidate cells. Check monotonic order, positive
   areas, clipped edges, merged cells and a fixed header. Do not fill in hidden rows by
   a regular pitch.

In Screph, start with the `line_rect_layout` operation. It returns horizontal and
vertical line segments as elements with the role `separator`. Set `min_line_length`
(16 px by default) above the length of letter strokes, merge the segments of one
separator and check them as in step 4. The `morph` step has only an elliptical `k×k`
kernel. Steps 2–3 therefore need an allowed Python step; read its contract with
`cv.describe_operation(category='step', key='python_code')`.

Without lines, group OCR boxes by y/baseline overlap, normalizing the distance by text
height. Columns are formed by groups of x-start/interval; right-aligned numbers require a
separate feature. A multiline record and a group header break a constant pitch. When
references are insufficient, keep partial instead of rounding coordinates to an assumed
grid.

## OCR assignment

[assignment.py.txt](assignment.py.txt) is an original offline example of unique word-area
assignment with an explicit runner-up margin. It takes xyxy boxes and thresholds chosen
by the caller, and returns `unique`, `ambiguous` or `unassigned`. The `text_ocr`
operation stores word boxes in `ocr_data` as `[x, y, width, height]`: convert them first.
Verified: a small word in a large cell,
intersection of two columns, overlapping merged-cell hypotheses, an empty layout and
invalid geometry. This is a check of box binding, not of OCR.
A completely empty visible cell must be stored in the layout without invented text.
A failed assignment removes neither the cell nor the original word from evidence.

[img2table 2.0 extractor](https://github.com/xavctn/img2table/blob/2.0.0/src/img2table/tables/extractor.py)
separates bordered/borderless paths and first estimates char length/line spacing.
This is more useful than a fixed kernel for all DPI; the numeric parameters from a
document must not be mechanically carried over to a GUI. Deskew requires inverse
coordinate mapping.

For each text box/cell pair, compute intersection/text_box_area. Assign a single cell
when coverage is sufficient and the margin over the next one is adequate. The center is
an additional feature; a clipped box may intersect two columns. Within a cell, sort lines
by y and words by x, keeping the raw fragments. Header mapping is determined by geometry,
not by the order of the OCR array. An empty cell differs from unreadable text and missing
OCR. A column outside the viewport receives no value.

Pseudocode, not an API:

```text
structure = infer_lines_or_text_bands(current_container)
assignments = unique_overlap_assignment(ocr_boxes, structure.cells)
rows = assemble_without_constant_height_assumption(assignments)
targets = exact_full_key_and_group(rows)
return unique / absent_in_viewport / ambiguous / partial
```

## Virtualization and parameters

After scroll, find the keys again. In the application program, store
(first_key,last_key,group) and the overlap of neighboring viewports; the same y in two
viewports does not mean the same record. Limit the number of scroll steps and the time.
An OCR failure does not prove the end of the list.
Parameters: line length/gap/thickness, threshold window, overlap coverage and margin,
text-height tolerance and viewport budget.

`layout_regions` builds up to 16 named regions from the boundaries found by an earlier
step, for example `line_rect_layout`. Header text can only narrow the choice of a
boundary; it never supplies the coordinate. One rule gives at most one region, so
determine a changing number of rows in an allowed Python step or in Code. The operation
rejects an image that was geometrically transformed earlier in the recipe or has no
spatial state.

## Acceptance

Positive: rearranged column, new viewport, wrapped text, variable-height rows. Negative:
empty, group header as a record, partial row, duplicate name, annual.csv.bak instead of
annual.csv, hidden column and text of a neighboring panel.
Count boundary error and OCR cell assignment separately from exact-key accuracy.
Fix the rules before checking independent variants. Two frames check the structure, not
real scroll/input. A real operation is always selected through the Screph catalog.

## Source and limit of adaptation

Reference: [img2table OCR cell assignment](https://github.com/xavctn/img2table/blob/6a6efc965f1e0eb7a39f0ad28eb04bb360a869e1/src/img2table/ocr/data.py),
[table image extraction](https://github.com/xavctn/img2table/blob/6a6efc965f1e0eb7a39f0ad28eb04bb360a869e1/src/img2table/tables/image.py).
The source binds OCR through intersection/word-area >0.5 with a confidence gate and
cell/parent grouping; the recipe adds explicit ambiguity and reading order within a row.
The source requires at least 2×2 cells for a bordered table and at least 2 rows and
3 columns for a borderless one. These limits are not carried over to one-/two-column GUI
lists.
The ideas are adapted; the pack contains neither source code nor an img2table backend.

[img2table exact line extraction](https://github.com/xavctn/img2table/blob/6a6efc965f1e0eb7a39f0ad28eb04bb360a869e1/src/img2table/tables/processing/bordered_tables/lines.py)
uses the path bilateralFilter → RGB-to-gray → Laplacian → threshold with masking of text
contours. Then oriented MORPH_OPEN, MORPH_CLOSE for hollow/dotted lines, MORPH_OPEN by
length and connectedComponentsWithStats extract components; row/column support is checked
against 0.5 of the component's width/height. Our recipe of binary ROI and axis
projections is a simplified original composition with different diagnostic checks, not a
reproduction of this edge/component algorithm.
