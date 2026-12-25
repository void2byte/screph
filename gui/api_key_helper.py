"""Shared helper for provider API key guidance in GUI forms."""

from __future__ import annotations

from ui_common import notifications
from ui_common.non_blocking_dialogs import show_non_blocking_dialog

from dataclasses import dataclass
from html import escape

from PySide6.QtCore import QCoreApplication, QSize, Qt, QT_TRANSLATE_NOOP, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStyle,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ui_common.assets import load_icon


@dataclass(frozen=True)
class OfficialLink:
    title: str
    url: str


@dataclass(frozen=True)
class ProviderKeyGuide:
    provider_id: str
    display_name: str
    acquire_url: str
    acquire_tooltip: str
    help_title: str
    page_icon_path: str
    summary: str
    steps: tuple[str, ...]
    notes: tuple[str, ...]
    sources: tuple[OfficialLink, ...]


_PROVIDER_GUIDES: dict[str, ProviderKeyGuide] = {
    "openai": ProviderKeyGuide(
        provider_id="openai",
        display_name="OpenAI",
        acquire_url="https://platform.openai.com/api-keys",
        acquire_tooltip=QT_TRANSLATE_NOOP("ApiKeyHelper", "Открыть страницу OpenAI API Keys"),
        help_title=QT_TRANSLATE_NOOP("ApiKeyHelper", "OpenAI: как получить API ключ"),
        page_icon_path="api_key/openai_page.svg",
        summary=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Справка собрана по официальным материалам OpenAI и подходит для быстрого "
                "получения рабочего secret key.",
            )
        ),
        steps=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Войдите в OpenAI Platform и откройте страницу API keys.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Создайте новый secret API key и сразу скопируйте его в Screph или в "
                "менеджер секретов.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "В Screph ключ сохраняется только в OpenAI-подключении настроек LLM.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Если ключ нужен только для этой машины, вставьте его в поле ниже и "
                "сохраните настройки.",
            ),
        ),
        notes=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "OpenAI рекомендует отдельный ключ для каждого участника команды, а не "
                "общий ключ на всех.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Не размещайте ключ в браузерном коде, мобильном клиенте или репозитории.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Если есть подозрение на утечку, сразу перевыпустите ключ на странице API "
                "keys.",
            ),
        ),
        sources=(
            OfficialLink(
                "OpenAI Help: Where do I find my API key?",
                "https://help.openai.com/en/articles/4936850-where-do-i-find-my-api-key",
            ),
            OfficialLink(
                "OpenAI Help: Best practices for API key safety",
                "https://help.openai.com/en/articles/5112595-best-practices-for-api-key-safety",
            ),
            OfficialLink(
                "OpenAI Platform: API keys",
                "https://platform.openai.com/api-keys",
            ),
        ),
    ),
    "anthropic": ProviderKeyGuide(
        provider_id="anthropic",
        display_name="Anthropic",
        acquire_url="https://platform.claude.com/settings/keys",
        acquire_tooltip=QT_TRANSLATE_NOOP("ApiKeyHelper", "Открыть страницу Anthropic API Keys"),
        help_title=QT_TRANSLATE_NOOP("ApiKeyHelper", "Anthropic: как получить API ключ"),
        page_icon_path="api_key/anthropic_page.svg",
        summary=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Справка основана на официальном Claude Platform guide и ведет к "
                "актуальной странице ключей Anthropic.",
            )
        ),
        steps=(
            QT_TRANSLATE_NOOP("ApiKeyHelper", "Создайте или откройте Anthropic Console account."),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Перейдите на страницу API Keys в Claude Platform и выпустите новый ключ.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Сохраните ключ в Screph или в безопасном хранилище секретов, а для "
                "локальной среды при желании используйте переменную ANTHROPIC_API_KEY.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "После сохранения проверьте ключ кнопкой проверки рядом с полем.",
            ),
        ),
        notes=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "В официальном quickstart Anthropic API key указан как обязательное "
                "условие перед первым API вызовом.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Ключ лучше держать на серверной стороне и не класть в исходный код или "
                "клиентские сборки.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Если работаете через несколько окружений, удобнее заводить отдельные "
                "ключи под разные задачи.",
            ),
        ),
        sources=(
            OfficialLink(
                "Claude API docs: Get started with Claude",
                "https://platform.claude.com/docs/en/get-started",
            ),
            OfficialLink(
                "Claude Platform: API Keys",
                "https://platform.claude.com/settings/keys",
            ),
        ),
    ),
    "gemini": ProviderKeyGuide(
        provider_id="gemini",
        display_name="Google Gemini",
        acquire_url="https://aistudio.google.com/app/apikey",
        acquire_tooltip=QT_TRANSLATE_NOOP(
            "ApiKeyHelper",
            "Открыть страницу Google AI Studio API Keys",
        ),
        help_title=QT_TRANSLATE_NOOP("ApiKeyHelper", "Gemini: как получить API ключ"),
        page_icon_path="api_key/gemini_page.svg",
        summary=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Справка пересказывает официальную документацию Google AI Studio по "
                "созданию и защите Gemini API keys.",
            )
        ),
        steps=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Откройте Google AI Studio и войдите в нужный Google account.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Если нужный Cloud project еще не виден, откройте Dashboard -> Projects и "
                "импортируйте проект по имени или ID.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "После импорта перейдите в Dashboard -> API Keys и создайте ключ в "
                "выбранном проекте.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Для локальной разработки можно сохранить ключ в переменной "
                "GEMINI_API_KEY, а для постоянной работы при необходимости дополнительно "
                "ограничить ключ в Google Cloud Console.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Вставьте ключ в Screph и проверьте его кнопкой проверки.",
            ),
        ),
        notes=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "По официальной docs, AI Studio показывает не все проекты автоматически: "
                "иногда их нужно сначала импортировать.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Google рекомендует не держать production API key в клиентском коде "
                "браузера или мобильного приложения.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Для дополнительной безопасности можно ограничить ключ по API и другим "
                "правилам в Cloud Console.",
            ),
        ),
        sources=(
            OfficialLink(
                "Google AI for Developers: Using Gemini API keys",
                "https://ai.google.dev/gemini-api/docs/api-key",
            ),
            OfficialLink(
                "Google AI Studio: API keys page",
                "https://aistudio.google.com/app/apikey",
            ),
            OfficialLink(
                "Google Cloud Console: credentials",
                "https://console.cloud.google.com/apis/credentials",
            ),
        ),
    ),
    "yandex_api_key": ProviderKeyGuide(
        provider_id="yandex_api_key",
        display_name="Yandex Cloud API key",
        acquire_url="https://yandex.cloud/en/docs/iam/operations/authentication/manage-api-keys",
        acquire_tooltip=QT_TRANSLATE_NOOP(
            "ApiKeyHelper",
            "Открыть инструкцию Yandex Cloud по созданию API ключа",
        ),
        help_title=QT_TRANSLATE_NOOP("ApiKeyHelper", "Yandex Cloud: как получить API ключ"),
        page_icon_path="api_key/yandex_page.svg",
        summary=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Справка основана на официальной документации Yandex Cloud IAM и подходит "
                "для API ключа сервисного аккаунта.",
            )
        ),
        steps=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Откройте Yandex Cloud management console и выберите нужную папку.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Перейдите в Identity and Access Management -> Service accounts.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Откройте нужный сервисный аккаунт или создайте новый и заранее выдайте "
                "ему роли, которые нужны вашему сценарию.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Нажмите Create new key -> Create API key, затем задайте описание, scopes "
                "и при необходимости срок действия.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Сразу сохраните ID и secret key: после закрытия диалога значение ключа "
                "больше не показывается.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Если вы используете SpeechKit, оставьте у аккаунта нужные AI/SpeechKit "
                "scope и заполните в Screph сам ключ, а при необходимости еще и Folder ID.",
            ),
        ),
        notes=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Yandex описывает API key как упрощенную аутентификацию сервисного "
                "аккаунта.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Этот способ особенно удобен, когда автоматическое получение IAM token "
                "недоступно или не нужно.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Если задаете свои scopes вручную, проверьте, что ключу разрешены нужные "
                "SpeechKit операции.",
            ),
        ),
        sources=(
            OfficialLink(
                "Yandex Cloud: Managing API keys",
                "https://yandex.cloud/en/docs/iam/operations/authentication/manage-api-keys",
            ),
            OfficialLink(
                "Yandex Cloud: API key concept",
                "https://yandex.cloud/en/docs/iam/concepts/authorization/api-key",
            ),
        ),
    ),
    "yandex_iam_token": ProviderKeyGuide(
        provider_id="yandex_iam_token",
        display_name="Yandex Cloud IAM token",
        acquire_url="https://yandex.cloud/en/docs/iam/operations/iam-token/create-for-sa",
        acquire_tooltip=QT_TRANSLATE_NOOP(
            "ApiKeyHelper",
            "Открыть инструкцию Yandex Cloud по получению IAM токена",
        ),
        help_title=QT_TRANSLATE_NOOP("ApiKeyHelper", "Yandex Cloud: как получить IAM токен"),
        page_icon_path="api_key/yandex_page.svg",
        summary=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Справка пересказывает официальную инструкцию Yandex Cloud по получению "
                "IAM token для сервисного аккаунта.",
            )
        ),
        steps=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Для ручного получения токена самый простой путь по документации Yandex "
                "Cloud — через YC CLI.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Установите и инициализируйте YC CLI, затем при необходимости настройте "
                "folder-id для нужной папки.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Создайте authorized key для сервисного аккаунта и настройте профиль CLI "
                "так, чтобы он работал от имени этого аккаунта.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Выполните команду yc iam create-token и скопируйте полученное значение в "
                "поле IAM токена.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Не забудьте отдельно заполнить Folder ID, если ваш сценарий его требует.",
            ),
        ),
        notes=(
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "По официальной документации срок жизни IAM token не превышает 12 часов, "
                "поэтому его нужно периодически обновлять.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "CLI в документации Yandex указан как самый простой способ, если внешняя "
                "система позволяет установить CLI.",
            ),
            QT_TRANSLATE_NOOP(
                "ApiKeyHelper",
                "Если нужен полностью автоматический выпуск, в той же документации есть "
                "альтернативный путь через JWT.",
            ),
        ),
        sources=(
            OfficialLink(
                "Yandex Cloud: Getting an IAM token for a service account",
                "https://yandex.cloud/en/docs/iam/operations/iam-token/create-for-sa",
            ),
        ),
    ),
}


def get_provider_key_guide(provider_id: str) -> ProviderKeyGuide:
    try:
        return _PROVIDER_GUIDES[provider_id]
    except KeyError as exc:
        raise KeyError(f"Unknown provider key guide: {provider_id}") from exc


def _links_html(links: tuple[OfficialLink, ...]) -> str:
    items = []
    for link in links:
        items.append(
            "<li><a href=\"{url}\">{title}</a></li>".format(
                url=escape(link.url, quote=True),
                title=escape(link.title),
            )
        )
    return "".join(items)


def _items_html(tag: str, items: tuple[str, ...]) -> str:
    return "".join(
        f"<{tag}>{escape(QCoreApplication.translate('ApiKeyHelper', item))}</{tag}>"
        for item in items
    )


def _render_help_html(guide: ProviderKeyGuide) -> str:
    return """
    <h3>{title}</h3>
    <p>{summary}</p>
    <h4>{steps_title}</h4>
    <ol>{steps}</ol>
    <h4>{notes_title}</h4>
    <ul>{notes}</ul>
    <h4>{sources_title}</h4>
    <ul>{sources}</ul>
    """.format(
        title=escape(guide.display_name),
        summary=escape(QCoreApplication.translate("ApiKeyHelper", guide.summary)),
        steps_title=escape(QCoreApplication.translate("ApiKeyHelper", "Пошагово")),
        notes_title=escape(QCoreApplication.translate("ApiKeyHelper", "Что важно помнить")),
        sources_title=escape(QCoreApplication.translate("ApiKeyHelper", "Официальные источники")),
        steps=_items_html("li", guide.steps),
        notes=_items_html("li", guide.notes),
        sources=_links_html(guide.sources),
    )


class ProviderKeyHelpDialog(QDialog):
    def __init__(self, guide: ProviderKeyGuide, parent: QWidget | None = None):
        super().__init__(parent)
        self._guide = guide
        self.setWindowTitle(QCoreApplication.translate("ApiKeyHelper", guide.help_title))
        self.resize(720, 520)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        intro = QLabel(
            self.tr("Ниже краткий пересказ официальной документации. "
            "Ссылки внизу ведут на страницы провайдера.")
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        browser = QTextBrowser(self)
        browser.setOpenExternalLinks(True)
        browser.setReadOnly(True)
        browser.setHtml(_render_help_html(guide))
        layout.addWidget(browser, 1)

        actions = QHBoxLayout()
        actions.setSpacing(8)

        open_button = QPushButton(self.tr("Открыть страницу получения ключа"), self)
        open_button.clicked.connect(
            lambda: open_provider_key_page(guide.provider_id, self)
        )
        actions.addWidget(open_button)
        actions.addStretch(1)

        close_button = QPushButton(self.tr("Закрыть"), self)
        close_button.clicked.connect(self.accept)
        actions.addWidget(close_button)

        layout.addLayout(actions)


def open_provider_key_page(provider_id: str, parent: QWidget | None = None) -> bool:
    guide = get_provider_key_guide(provider_id)
    opened = QDesktopServices.openUrl(QUrl(guide.acquire_url))
    if not opened:
        notifications.warning(
            parent,
            QCoreApplication.translate("ApiKeyHelper", "Не удалось открыть ссылку"),
            QCoreApplication.translate(
                "ApiKeyHelper",
                "Не получилось открыть страницу:\n{acquire_url}",
            ).format(acquire_url=guide.acquire_url),
        )
    return opened


def show_provider_key_help(provider_id: str, parent: QWidget | None = None) -> None:
    dialog = ProviderKeyHelpDialog(get_provider_key_guide(provider_id), parent)
    show_non_blocking_dialog(dialog, owner=parent)


def _make_small_button(
    *,
    icon_path: str | None,
    text_fallback: str,
    tooltip: str,
    standard_icon: QStyle.StandardPixmap,
    parent: QWidget | None,
) -> QToolButton:
    button = QToolButton(parent)
    button.setToolTip(tooltip)
    button.setCursor(Qt.CursorShape.PointingHandCursor)
    button.setFixedSize(28, 28)
    button.setIconSize(QSize(18, 18))
    button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
    button.setProperty("screph_allow_expanding_width", True)

    icon = load_icon(icon_path, standard_icon)
    if not icon.isNull():
        button.setIcon(icon)
    else:
        button.setText(text_fallback)

    return button


def _find_widget_index(layout: QHBoxLayout, widget: QWidget | None) -> int:
    if widget is None:
        return -1

    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item is not None and item.widget() is widget:
            return index
    return -1


def attach_provider_key_help(
    layout: QHBoxLayout,
    provider_id: str,
    parent: QWidget | None = None,
    *,
    before_widget: QWidget | None = None,
) -> tuple[QToolButton, QToolButton]:
    guide = get_provider_key_guide(provider_id)

    open_button = _make_small_button(
        icon_path=guide.page_icon_path,
        text_fallback="->",
        tooltip=QCoreApplication.translate("ApiKeyHelper", guide.acquire_tooltip),
        standard_icon=QStyle.StandardPixmap.SP_DialogOpenButton,
        parent=parent,
    )
    open_button.setObjectName(f"{provider_id}_key_link_button")
    open_button.clicked.connect(
        lambda _checked=False, pid=provider_id, p=parent: open_provider_key_page(
            pid, p
        )
    )

    help_button = _make_small_button(
        icon_path=None,
        text_fallback="?",
        tooltip=QCoreApplication.translate(
            "ApplicationMessages",
            "Показать справку по получению ключа {display_name}",
        ).format(display_name=guide.display_name),
        standard_icon=QStyle.StandardPixmap.SP_MessageBoxQuestion,
        parent=parent,
    )
    help_button.setObjectName(f"{provider_id}_key_help_button")
    help_button.clicked.connect(
        lambda _checked=False, pid=provider_id, p=parent: show_provider_key_help(
            pid, p
        )
    )

    insert_index = _find_widget_index(layout, before_widget)
    if insert_index >= 0:
        layout.insertWidget(insert_index, open_button)
        layout.insertWidget(insert_index + 1, help_button)
    else:
        layout.addWidget(open_button)
        layout.addWidget(help_button)

    return open_button, help_button
