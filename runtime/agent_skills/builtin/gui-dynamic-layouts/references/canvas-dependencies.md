# Dependent areas: authoring on the Canvas

Apply when annotating tables, lists, windows, fields, scales and other elements
whose position, size, composition or measured value change.
The result of the work is Canvas objects, reference features, relations and
descriptions of dependencies. Computing new coordinates from this model belongs to
the later implementation in Code.

## What to express in the annotation

Distinguish three roles: a stable feature for search, an area that depends on the
found features, and changing content inside an area. For example, the label
"Quantity" helps to find the field, but the current number does not become a search
reference. For each area define explicitly what must change:

- the position as a whole with the size preserved;
- one or several edges, and therefore width/height;
- the number and arrangement of child rows/cells;
- text, number, fill or state with unchanged geometry.

Pick visible anchors for these dependencies: a header, separator, corner,
inner edge of a frame, constant label or icon. One anchor usually
explains a translation; for independent change of two edges, corresponding
anchors or an explicitly described rule are needed. Do not include a changing
number, selection, hover or a neighboring row in a feature that must stay stable.

## Create, connect and check objects

1. Read the catalogs `canvas.describe_region_tools`,
   `canvas.describe_feature_tools`, `canvas.describe_relations` and the current
   `canvas.inspect_objects`. Examine the pixels of the attached `image_id`.
   For a crop from `canvas.inspect_crop`, add the origin of `source_box` to the
   crop coordinates and use the parent `image_id` for markup, not the crop ID.
2. Create areas for the container and dependent fields with `canvas.create_regions`.
   Set `purpose` explicitly: `element` for an ordinary element or `selection_area`
   for a structural Selection Area. The initial frame shows the area on the
   attached image, not a future constant.
3. Create the necessary features with `canvas.create_feature`. Choose the kind by
   the observed structure and `allowed_kinds` of the catalog: `pattern` (template),
   `region`, `pixel` or `region_grid`. A `pattern` feature requires a saved project:
   save a new project before creating it.
   The feature of a thin separator and the feature of header text may differ.
   The name denotes the role, the description denotes what to look for and which
   edge/measure it determines.
4. Connect dependent areas to their features through `canvas.create_relation`
   with admissible endpoint types. Association links elements and features in any
   combination and expresses a feature's participation. Hierarchy links only two
   elements and expresses real parenthood; the child leaves its previous parent.
   If a feature needs to belong to a structural Selection Area, use
   `canvas.assign_feature_owner`.
   Ownership and participation in computing a boundary have different meanings.
5. Write the rules into the descriptions of areas and features and into the
   task for Code with stable IDs. Set `description` at creation; change it later with
   `canvas.set_annotation` for an element or `canvas.update_feature` for a feature.
   `canvas.create_relation` accepts no description. State the edge direction,
   offset and units, the source of each boundary, the changing measures,
   admissible visibility and the outcome when an anchor is missing or ambiguous. After creation use the
   actually returned IDs, not only names or row numbers.
6. Through `canvas.inspect_objects` and `canvas.inspect_features` check
   the real features, owners and relations, then save the project with
   `project.save_current`. The handoff to Code uses the returned `saved_receipt`.
   Changes go through the current source/revision guards, preview/apply and Undo.
   If the Canvas has changed, read `canvas.inspect_objects` again and pass the new
   revision.

The current associations and owner assignment do not by themselves execute a
resizing formula. Do not add invented `dynamic`, `anchor_left` or
other fields to tool arguments. If the formula is not represented by a typed
owner parameter, save the available objects and relations, describe the rule
explicitly and pass it to Code. This is a prepared dynamic model, not proof of an
already working automatic frame change. A text plan alone without
created Canvas objects is not enough for a completed annotation.

## Table example

Annotate the container, header and body viewport separately. For the table define
features of the panel's identity and boundaries, then features of the start/end of
the needed columns. Do not divide the whole table with a uniform grid if widths and
heights do not confirm it.

| Area | Features and dependency | What changes |
| --- | --- | --- |
| Body | Top: the lower boundary of the header with an offset; bottom: the visible edge of the viewport | Position and height of the available body |
| Column "Name" | Left/right: the corresponding separators; if absent, explicitly chosen header anchors with confirmed offsets | Width and position of the column |
| Name cell | Horizontal boundaries of the column, vertical boundaries of the current row | Reading field of the whole name |
| Row | Features of boundaries/text bands and the field of the record's full key | Position, height, existence of the record |

For the last column the right anchor is the inner edge of the table. An optional
neighboring column bounds the field even when its name is unknown. The name frame
covers the whole field up to the next boundary, not only the short text on the
sample. For right-aligned/centered headers the start of the glyph does not equal the
start of the field. Renaming, reordering columns, line wrapping and scrolling are
separate variants of model behavior, not a common translation of the first frame.

For repeating rows annotate the role/sample of a row and the way to determine
its boundaries; visible instances can be shown separately. Do not declare a row
index a permanent ID and do not promise invisible records beyond the viewport.

## Other dynamic elements

| Element | What to create on the Canvas | Dependency description |
| --- | --- | --- |
| Fill bar | Full track, start/end anchors, area of the changing fill | The scale length is defined by the track; the fill edge gives the measurement, zero is distinct from unknown |
| Counter/price/distance | Feature of a constant label or icon and the full value field | The field follows the label/container; number and units are read inside it |
| List of cards | Container, viewport, card features and fields of its key | Count, height and order of instances may change |
| Resizable window | Title feature, edges/corners and dependent inner areas | The edges set the size; visibility of the title does not prove visibility of all fields |

## Acceptance of the annotation and handoff

Check that every changing property is explained by named features
and relations. Consider another size, a long value, a new column order,
a new row and an overlap. If there are no additional images, mark these
variants as unverified; changing a frame by hand does not replace a new sample.
With partial overlap distinguish window identification, the visible area and
the availability of a specific value. A hidden anchor gets no coordinate by guess.

Pass to Code the IDs of areas/features/relations, the meaning of dependent edges,
units and offsets, rules of repetition and of the full key, the required output
values, the unknown/partial conditions and the available verification images. Code
implements the computations per this contract; Canvas authoring ends with a
verifiable saved model, without the need to write an executable program.
