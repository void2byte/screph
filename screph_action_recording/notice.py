"""What a person is told while a window is recorded. The capture panel and the overlay say the same."""

from __future__ import annotations

from screph_process.messages import translate

NOTICE_SECONDS = 15.0


def notice_texts(*, hotkeys: bool = True, remote: bool = False, place: str = "") -> dict:
    """Texts of the overlay in the language of the calling program.

    ``remote`` tells that the frames leave the recorded machine; ``place`` names the machine or the
    folder that receives them.
    """
    lines = [
        translate("ActionRecording", "Записываются клики, колесо и клавиши в выбранном окне и снимки этого "
                                     "окна до, во время и после каждого действия."),
        translate("ActionRecording", "Рамка коротко мигает, когда сделан снимок."),
    ]
    if hotkeys:
        lines += [
            translate("ActionRecording", "Ctrl+Alt+S добавляет в запись ещё один снимок."),
            translate("ActionRecording", "Ctrl+Alt+P ставит запись на паузу и продолжает её."),
        ]
    lines += [
        translate("ActionRecording", "Набранный текст записывается без символов. Но на снимках видно всё, что "
                                     "видно в окне: перед вводом пароля поставьте запись на паузу."),
        translate("ActionRecording", "Действия в других окнах не записываются."),
    ]
    if remote and place:
        lines += [
            translate("ActionRecording", "Снимки сразу уходят на компьютер {0} и там сохраняются.").format(place),
            translate("ActionRecording", "Остановить запись можно на компьютере {0}, в программе, которая её "
                                         "включила.").format(place),
        ]
    else:
        if place:
            lines.append(translate("ActionRecording", "Снимки сохраняются в папку {0}").format(place))
        lines.append(translate("ActionRecording", "Остановить запись можно в программе, которая её включила."))
    return {
        "recording": (translate("ActionRecording", "Запись действий · Ctrl+Alt+S: снимок") if hotkeys
                      else translate("ActionRecording", "Запись действий")),
        "paused": (translate("ActionRecording", "Запись на паузе · Ctrl+Alt+P: продолжить") if hotkeys
                   else translate("ActionRecording", "Запись на паузе")),
        "saved": translate("ActionRecording", "Снимок добавлен в запись"),
        "title": translate("ActionRecording", "Идёт запись действий"),
        "lines": lines,
        "footer": translate("ActionRecording", "Подсказка исчезнет сама. Наведите на неё курсор, чтобы дочитать, "
                                               "уберите курсор или нажмите крестик, чтобы закрыть."),
    }
