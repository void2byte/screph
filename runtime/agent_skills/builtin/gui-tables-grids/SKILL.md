---
name: gui-tables-grids
description: "Annotate tables and lists on Canvas: reference features, full column fields, dependent areas and repeating rows; define the OCR binding and dynamic structure for Code."
---

# Tables, grids and virtual lists

1. Separate the container, header, body viewport and fixed parts; define the full record key and the required columns.
2. Read [annotation and cell geometry](references/table-model.md). On Canvas, create features of separators/headers, full field areas and the real relations between them.
3. Describe which edges of the areas follow which features and how the current rows are determined. Do not derive the number of rows, their pitch or the field width from a single sample.
4. When authoring CV, choose operations from `cv.list_available_methods` and read their contracts with `cv.describe_operation`. Verify empty, partial and wrapped rows and group headers.
5. Save the project and pass to Code the saved IDs, the dependencies and the reading rules, not only fixed boxes.

Changes go through the Canvas/CV owner, the attached `image_id`, source/revision guards and the current task policy. External sources describe algorithms, not available tools or permission to install a backend.
