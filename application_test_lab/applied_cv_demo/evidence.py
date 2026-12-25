"""Publication identity and independent photographic checks; never computes a replacement result."""
from hashlib import sha256
import json

import cv2
import numpy as np


def digest(array):
    return sha256(np.ascontiguousarray(array).tobytes()).hexdigest()


def verify_publication(expected, packet):
    request, result, publication, receipt, mask = packet
    if not result.ok or result.value is None or result.value.request is not request:
        raise AssertionError("Worker не подтвердил текущий запрос")
    if not publication or not publication.accepted or receipt is None:
        raise AssertionError("CV owner не подтвердил публикацию результата")
    checks = (
        request.mode == receipt.method_id == expected["method"],
        request.ui_mode == receipt.ui_mode == "single_method",
        not request.live_preview and request.force_save,
        bool(result.request.job_id) and receipt.job_id == result.request.job_id,
        receipt.owner_id == request.owner_id == expected["owner"],
        receipt.context_key == request.context_revision == expected["context"],
        receipt.parameter_revision == request.automatic_revision,
        receipt.input_json == request.input_token_json,
        receipt.params_json == request.params_json,
        json.loads(request.params_json) == expected["params"],
        receipt.recipe_hash == publication.execution_recipe_hash == request.execution_recipe_hash,
        request.execution_recipe().lineage == expected["lineage"],
        tuple(request.roi_rect) == expected["rect"],
        np.array_equal(request.image, expected["image"]),
        all(request.roi_input_token().get(k) == v for k, v in expected["token"].items()),
    )
    if not all(checks):
        raise AssertionError("Не совпали источник, область, параметры или identity запуска")
    if (not isinstance(mask, np.ndarray) or mask.dtype != np.uint8
            or mask.shape != expected["image"].shape[:2] or not np.isin(mask, (0, 255)).all()
            or not np.array_equal(mask, result.value.frame.mask)
            or receipt.mask_digest != digest(mask)):
        raise AssertionError("Показанная маска отличается от принятого результата")
    return mask.copy()


def patch_fractions(mask, contract):
    x0, y0, _, _ = contract.roi
    measurements = {}
    for name, (x, y, w, h), minimum, maximum in contract.patches:
        x, y = x - x0, y - y0
        if min(x, y) < 0 or x + w > mask.shape[1] or y + h > mask.shape[0] or min(w, h) < 1:
            raise AssertionError("Отмеченный фрагмент выходит за результат: " + name)
        patch = mask[y:y+h, x:x+w]
        measurements[name] = {"foreground_fraction": float(np.count_nonzero(patch) / patch.size),
                              "expected_range": [minimum, maximum]}
    return measurements


def verify_photo(mask, contract, *, final, previous=None, metrics=None):
    measurements = patch_fractions(mask, contract)
    evidence = {"patches": measurements, "annotation_source_sha256": contract.sha256,
                "roi": list(contract.roi), "mask_sha256": digest(mask)}
    if final:
        for name, values in measurements.items():
            minimum, maximum = values["expected_range"]
            if not minimum <= values["foreground_fraction"] <= maximum:
                raise AssertionError("Маска не прошла независимую проверку фрагмента: " + name)
        if previous is not None:
            before = patch_fractions(previous, contract)
            for name in contract.clean_patches:
                if measurements[name]["foreground_fraction"] >= before[name]["foreground_fraction"]:
                    raise AssertionError("Помехи отмеченного фрагмента не уменьшились: " + name)
            evidence["changed_pixels"] = int(np.count_nonzero(mask != previous))
            if not evidence["changed_pixels"]:
                raise AssertionError("Настройка не изменила маску")
    if contract.centers:
        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        detected = []
        clipped = []
        for contour in contours:
            moments = cv2.moments(contour)
            if not moments["m00"]:
                x, y, width, height = cv2.boundingRect(contour)
                touches_border = x == 0 or y == 0 or x + width == mask.shape[1] or y + height == mask.shape[0]
                if not final and touches_border:
                    clipped.append([x, y, width, height])
                    continue
                raise AssertionError("Контур окружности не имеет площади")
            center = (moments["m10"]/moments["m00"], moments["m01"]/moments["m00"])
            _, radius = cv2.minEnclosingCircle(contour)
            detected.append((*center, float(radius)))
        x0, y0, _, _ = contract.roi
        evidence.update(circle_count=len(detected), manually_visible_coins=len(contract.centers),
                        circles_source_px=[[x+x0,y+y0,r] for x,y,r in detected],
                        mask_component_count=len(contours), clipped_border_contours=clipped,
                        circle_geometry_verified=final)
        if final:
            if len(detected) != len(contract.centers):
                raise AssertionError("Число окружностей не совпадает с числом монет")
            remaining = list(detected)
            for (x,y), expected_radius in zip(contract.centers, contract.radii, strict=True):
                distances = [float(np.hypot(cx+x0-x,cy+y0-y)) for cx,cy,_ in remaining]
                index = int(np.argmin(distances))
                if distances[index] > 25 or abs(remaining[index][2]-expected_radius) > 20:
                    raise AssertionError("Найденная окружность не совпадает с границей отдельной монеты")
                remaining.pop(index)
            if metrics is None or int(metrics.get("circles", -1)) != len(contract.centers):
                raise AssertionError("Счётчик окружностей не совпадает с независимой геометрией маски")
    return evidence
