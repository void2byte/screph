"""Human-readable review of typed Canvas changes."""

from PySide6.QtCore import QT_TRANSLATE_NOOP, QCoreApplication


def canvas_change_title(kind):
    titles = {
        "canvas.inspect_crop": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Рассмотреть фрагмент изображения"),
        "canvas.move_objects": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Переместить объекты Canvas"),
        "canvas.set_object_bbox": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Изменить границы объекта Canvas"),
        "canvas.set_element_shape": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Изменить форму рамок Canvas"),
        "canvas.align_objects": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Выровнять объекты Canvas"),
        "canvas.distribute_objects": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Распределить объекты Canvas"),
        "canvas.transfer_markup": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Перенести разметку на другой кадр"),
        "canvas.replace_markup_image": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Заменить изображение под разметкой"),
        "canvas.describe_feature_tools": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Правила признаков Canvas"),
        "canvas.inspect_features": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Прочитать признаки Canvas"),
        "canvas.inspect_feature_assets": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Проверить файлы признаков Canvas"),
        "canvas.refresh_feature_assets": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Пересохранить файлы признака Canvas"),
        "canvas.create_feature": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Создать признак Canvas"),
        "canvas.update_feature": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Изменить признак Canvas"),
        "canvas.describe_relations": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Виды связей Canvas"),
        "canvas.create_relation": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Создать связь Canvas"),
        "canvas.remove_relation": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Удалить связь Canvas"),
        "canvas.assign_feature_owner": QT_TRANSLATE_NOOP('AgentCanvasChangeDetails', "Назначить владельца признака"),
    }
    return QCoreApplication.translate("AgentCanvasChangeDetails", titles[kind]) if kind in titles else ""


def canvas_change_details(kind, preview):
    if not canvas_change_title(kind):
        return None
    lines = [canvas_change_title(kind)]
    if "consequences" in preview:
        lines.extend(_markup_transfer_lines(preview))
    elif "changes" in preview:
        lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Границы: x, y, ширина, высота — в пикселях исходного изображения."))
        for row in preview["changes"]:
            noun = QCoreApplication.translate('AgentCanvasChangeDetails', "Рамка") if row["object_kind"] == "element" else QCoreApplication.translate('AgentCanvasChangeDetails', "Признак")
            if kind == "canvas.set_element_shape":
                shapes = {
                    "rect": QCoreApplication.translate('AgentCanvasChangeDetails', "Прямоугольник"),
                    "ellipse": QCoreApplication.translate('AgentCanvasChangeDetails', "Эллипс"),
                }
                lines.append(f"{noun} {row['id']}  {shapes[row['before_shape']]} → {shapes[row['after_shape']]}  {_box(row['after'])}")
            else:
                lines.append(f"{noun} {row['id']}: {_box(row['before'])} → {_box(row['after'])}")
    elif "feature" in preview:
        feature = preview["feature"]
        labels = {"id": QCoreApplication.translate('AgentCanvasChangeDetails', "ID"), "kind": QCoreApplication.translate('AgentCanvasChangeDetails', "Тип"), "name": QCoreApplication.translate('AgentCanvasChangeDetails', "Имя"), "description": QCoreApplication.translate('AgentCanvasChangeDetails', "Описание"),
                  "point": QCoreApplication.translate('AgentCanvasChangeDetails', "Пиксель"), "target_point": QCoreApplication.translate('AgentCanvasChangeDetails', "Целевая точка"), "geometry": QCoreApplication.translate('AgentCanvasChangeDetails', "Границы"),
                  "color": QCoreApplication.translate('AgentCanvasChangeDetails', "Цвет"), "summary": QCoreApplication.translate('AgentCanvasChangeDetails', "Измерения"), "owner_element_id": QCoreApplication.translate('AgentCanvasChangeDetails', "Владелец")}
        kinds = {"pixel": QCoreApplication.translate('AgentCanvasChangeDetails', "Пиксель"), "region": QCoreApplication.translate('AgentCanvasChangeDetails', "Регион"), "region_grid": QCoreApplication.translate('AgentCanvasChangeDetails', "Сетка региона"), "pattern": QCoreApplication.translate('AgentCanvasChangeDetails', "Шаблон")}
        for key, label in labels.items():
            value = feature.get(key)
            if value is None or value == "" or value == {}:
                continue
            if key == "kind":
                value = kinds.get(value, value)
            elif key == "geometry":
                value = _box(value)
            elif key in {"point", "target_point"}:
                value = f"{value['x']}, {value['y']}"
            elif key == "color":
                value = f"{value.get('hex', '')} · RGB {value.get('rgb', [])}"
            elif key == "summary":
                value = QCoreApplication.translate('AgentCanvasChangeDetails', "Площадь: {area} px²; средний RGB: {rgb}").format(
                    area=value.get("area_px", "—"), rgb=value.get("mean_rgb", "—"))
            lines.append(f"{label}: {value}")
        grid = feature.get("grid") or {}
        if grid:
            lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Сетка: {rows} × {cols}").format(**grid))
        for key, value in feature.get("requested_changes", {}).items():
            if key == "target_point":
                value = f"{value['x']}, {value['y']}"
            lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Новое значение — {field}: {value}").format(field=labels.get(key, key), value=value))
        if feature.get("kind") == "pattern":
            lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Фрагмент изображения будет сохранён в ресурсах проекта вместе с признаком."))
    elif "effects" in preview:
        args = preview.get("arguments") or {}
        if kind == "canvas.create_relation":
            relation = QCoreApplication.translate('AgentCanvasChangeDetails', "Иерархия") if args["relation_type"] == "hierarchy" else QCoreApplication.translate('AgentCanvasChangeDetails', "Ассоциация")
            lines.append(f"{relation}: {_ref(args['source'])} → {_ref(args['target'])}")
        elif kind == "canvas.remove_relation":
            lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Связь для удаления: {id}").format(id=args["edge_id"]))
            relation = preview.get("before_relation") or {}
            if relation:
                lines.append(f"{_ref(relation['source'])} → {_ref(relation['target'])}")
                if relation.get("type") == "hierarchy":
                    lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Дочерняя рамка будет отсоединена от родителя."))
        else:
            lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Признак {id}, владелец: {before} → {after}").format(
                id=args["feature_id"], before=preview.get("before_owner_id") or QCoreApplication.translate('AgentCanvasChangeDetails', "Нет"),
                after=args["area_id"]))
        if preview.get("detached_edge_ids"):
            lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Прежние связи с родителями будут удалены: {ids}").format(ids=", ".join(preview["detached_edge_ids"])))
    else:
        return None
    if preview.get("undo_available"):
        lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Изменения можно отменить одним Undo в истории проекта."))
    return "\n".join(lines)


def _markup_transfer_lines(preview):
    source, target, counts = preview["from"], preview["to"], preview["counts"]
    consequences = preview["consequences"]
    frame = lambda row: ", ".join(str(index) for index in row.get("frame_indices") or ()) or QCoreApplication.translate('AgentCanvasChangeDetails', "вне таймлайна")
    lines = [
        QCoreApplication.translate('AgentCanvasChangeDetails', "С кадра {source} на кадр {target} ({width}×{height}), смещение {dx}, {dy}.").format(
            source=frame(source), target=target.get("frame_index") if target.get("frame_index") is not None else frame(target),
            width=target["size"][0], height=target["size"][1], dx=preview["offset"]["dx"], dy=preview["offset"]["dy"]),
        QCoreApplication.translate('AgentCanvasChangeDetails', "Переходит: {move}; обрезается по краю: {clip}; сдвигается внутрь: {fit}; остаётся на исходном кадре: {keep}; "
           "удаляется: {delete}; исключено: {excluded}.").format(**counts),
        QCoreApplication.translate('AgentCanvasChangeDetails', "Номера и имена объектов сохраняются."),
    ]
    if consequences["hierarchy_split_count"]:
        lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Родитель и потомок окажутся на разных кадрах: {count} пар.").format(
            count=consequences["hierarchy_split_count"]))
    if consequences["relations_becoming_cross_frame_count"]:
        lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Связей между разными кадрами станет больше на {count}.").format(
            count=consequences["relations_becoming_cross_frame_count"]))
    if consequences["cv_binding_count"]:
        differs = sum(1 for row in consequences["cv_bindings"] for image in row["reference_images"]
                      if image.get("checked") and not image.get("pixels_equal"))
        lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Привязок обработки: {count}. Эталоны остаются прежними, результаты нужно пересчитать; "
                        "эталонов, не совпадающих с новым изображением: {differs}.").format(
            count=consequences["cv_binding_count"], differs=differs))
    if consequences["feature_assets_stale"]:
        lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Вырезки признаков будут сняты с нового кадра при сохранении: {count}.").format(
            count=len(consequences["feature_assets_stale"])))
    if consequences["clip_groups_to_review"]:
        lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Группы клипов без целевого кадра: {count}.").format(
            count=len(consequences["clip_groups_to_review"])))
    remaining = consequences["source_frame"]
    lines.append(QCoreApplication.translate('AgentCanvasChangeDetails', "Исходный кадр освобождается от разметки.") if remaining["released"] else
                 QCoreApplication.translate('AgentCanvasChangeDetails', "На исходном кадре останется объектов: {count}.").format(count=remaining["remaining_count"]))
    return lines


def _box(value):
    return ", ".join(f"{value[key]:g}" for key in ("x", "y", "w", "h"))


def _ref(value):
    noun = QCoreApplication.translate("AgentCanvasChangeDetails", "Рамка") if value["kind"] == "element" else QCoreApplication.translate("AgentCanvasChangeDetails", "Признак")
    return f"{noun} {value['id']}"
