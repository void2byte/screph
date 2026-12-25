"""Human-readable analysis with the dialog's existing translation context."""

from PySide6.QtCore import QCoreApplication

def analysis_text(dialog, result):
    if "models" in result:
        lines = [QCoreApplication.translate("CalibrationDialog", "Сравнение моделей на одном наборе")]
        details = []
        for item in result["models"]:
            name = QCoreApplication.translate("CalibrationDialog", "Обычный объектив · Brown") if item["model"] == "pinhole_brown5" else QCoreApplication.translate("CalibrationDialog", "Fisheye")
            if item["status"] != "ok":
                lines.append(QCoreApplication.translate("CalibrationDialog", "{model}: расчёт не удался.").format(model=name))
                details.append(name + ": " + item.get("reason", ""))
                continue
            report = item["result"]
            heldout = report.get("heldout_rms")
            lines.append(QCoreApplication.translate("CalibrationDialog", "{model}: ошибка расчёта {training:.3f} px; проверки {validation} px.").format(
                model=name, training=report["training_rms"], validation="—" if heldout is None else f"{heldout:.3f}"))
            details.extend(name + ": " + dialog._warning(warning) for warning in report.get("warnings", ()))
        lines.append(QCoreApplication.translate("CalibrationDialog", "Выберите модель во вкладке «Мишень и кадры» и добавьте минимум три новых проверочных ракурса. Использованные для выбора кадры переведены в расчёт. Выбор модели не выполнен автоматически."))
        return "\n\n".join(lines), "\n".join(details)
    profile = dialog.extensions.validation_profile
    name = profile.name if profile else result["profile_digest"][:12]
    summary = QCoreApplication.translate("CalibrationDialog", "Профиль «{name}» проверен на {count} новых кадрах. Ошибка проекции: {rms:.3f} px.\nK и D сохранены без пересчёта. Проверка относится к проекции мишени; точность физических размеров требует отдельного эталона.").format(
        name=name, count=len(result["views"]), rms=result["rms_px"])
    names = {sample.uid: sample.name for sample in dialog.session.samples}
    details = [QCoreApplication.translate("CalibrationDialog", "Точный профиль: {digest}").format(digest=result["profile_digest"]), QCoreApplication.translate("CalibrationDialog", "Ошибка по кадрам, px:")]
    details.extend(f"{names.get(view['uid'], view['uid'])}: {view['rms_px']:.3f}" for view in result["views"])
    return summary, "\n".join(details)
