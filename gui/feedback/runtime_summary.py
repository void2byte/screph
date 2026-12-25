"""One readable line about the computer, the same facts that the message carries."""

from PySide6.QtCore import QCoreApplication


def computer_summary(runtime) -> str:
    if runtime is None:
        return ""
    parts = [runtime.os_name, runtime.os_version, runtime.architecture]
    for screen in runtime.screens or ():
        text = f"{screen.width} × {screen.height}, {round(screen.scale * 100)} %"
        parts.append((QCoreApplication.translate("ContextReview", "основной экран {size}") if screen.primary else
                      QCoreApplication.translate("ContextReview", "экран {size}")).format(size=text))
    parts.append(runtime.gpu_name)
    if runtime.ui_language:
        parts.append(QCoreApplication.translate("ContextReview", "язык {name}").format(name=runtime.ui_language))
    if runtime.theme:
        parts.append(QCoreApplication.translate("ContextReview", "тёмная тема") if runtime.theme == "dark" else
                     QCoreApplication.translate("ContextReview", "светлая тема"))
    if runtime.revision:
        parts.append(QCoreApplication.translate("ContextReview", "исходники {revision}").format(
            revision=runtime.revision[:21]))
    return "; ".join(part for part in parts if part)
