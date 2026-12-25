"""Procedural arcade artwork; rewards are painted behind the live target."""

from __future__ import annotations

import math

from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPalette, QPen

from .absurd_numbers import Reward
from .hamster import HamsterFortune
from .tank_report import TankReport
from .rendering import RasterCache, pixmap_for
from .sprites import SpriteAtlas


class ArcadePainter(QObject):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rasters = RasterCache()
        self.sprites = SpriteAtlas(self.rasters)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.rasters.clear()
        self.names = {
            "million": self.tr("Миллион"),
            "billion": self.tr("Миллиард"),
            "trillion": self.tr("Триллион"),
            "quadrillion": self.tr("Квадриллион"),
            "quintillion": self.tr("Квинтиллион"),
            "trilliard": self.tr("Триллиард"),
            "sextillion": self.tr("Секстиллион"),
            "septillion": self.tr("Септиллион"),
            "octillion": self.tr("Октиллион"),
            "nonillion": self.tr("Нониллион"),
            "decillion": self.tr("Дециллион"),
            "vigintillion": self.tr("Вигинтиллион"),
            "centillion": self.tr("Центиллион"),
            "googol": self.tr("Гугол"),
            "googolplex": self.tr("Гуголплекс"),
            "skewes": self.tr("Первое число Скьюза"),
            "skewes2": self.tr("Второе число Скьюза"),
            "graham": self.tr("Число Грэма"),
            "tree": self.tr("TREE(3)"),
            "beaver": self.tr("Бобёр BB(11111)"),
            "rayo": self.tr("Число Райо"),
            "million_billions": self.tr("Миллион миллиардов"),
            "trillion_thousands": self.tr("Триллион тысяч"),
            "hundred_thousand_thousands": self.tr("Сто тысяч тысяч"),
            "thousand_thousands": self.tr("Тыща тыщ"),
            "million_billion_billions": self.tr("Миллион миллиардов миллиардов"),
            "lots_of_millions": self.tr("Стотыщ миллионов"),
        }
        self.object_names = {
            "servo_skull": self.tr("Сервочереп"),
            "squig": self.tr("Боевой сквиг"),
            "pylon": self.tr("Пилон протоссов"),
            "siege_golem": self.tr("Осадный голем"),
            "leman_russ": self.tr("Танк «Леман Русс»"),
            "hyperion": self.tr("Крейсер «Гиперион»"),
            "death_star": self.tr("Звезда Смерти"),
        }

    def tank_claim_text(self, claim) -> str:
        amount = (
            self.names[str(claim.reward.value)]
            if claim.reward.kind == "number"
            else str(claim.reward.value)
        )
        return self.tr("{object}: +{amount}").format(
            object=self.object_names[claim.object_key], amount=amount
        )

    def tank_report(
        self, painter: QPainter, report: TankReport, bounds: QRectF, palette: QPalette
    ) -> None:
        painter.save()
        cell_w, cell_h = bounds.width() / 6, bounds.height() / 12
        for claim in report.stamps.values():
            painter.save()
            painter.translate(
                (claim.slot % 6 + 0.5) * cell_w, (claim.slot // 6 + 0.5) * cell_h
            )
            painter.rotate((claim.slot % 5 - 2) * 5)
            color = palette.color(QPalette.ColorRole.Text)
            color.setAlpha(36)
            painter.setPen(color)
            self._text(
                painter,
                QRectF(-cell_w * 0.48, -cell_h / 2, cell_w * 0.96, cell_h),
                self.tank_claim_text(claim).upper(),
                18,
                bold=True,
            )
            painter.restore()
        width = min(bounds.width() - 24, 510)
        height = 68 + len(report.totals) * 22
        box = QRectF((bounds.width() - width) / 2, 38, width, height)
        fill = palette.color(QPalette.ColorRole.Base)
        fill.setAlpha(235)
        painter.setBrush(fill)
        painter.setPen(QPen(palette.color(QPalette.ColorRole.Mid), 1.5))
        painter.drawRoundedRect(box, 12, 12)
        painter.setPen(palette.color(QPalette.ColorRole.Text))
        self._text(
            painter,
            QRectF(box.left() + 10, box.top() + 6, width - 20, 22),
            self.tr("СВОДКА ПОТЕРЬ"),
            12,
            bold=True,
        )
        self._text(
            painter,
            QRectF(box.left() + 10, box.top() + 29, width - 20, 22),
            self.tr("Попаданий: {count}").format(count=report.hits),
            9,
        )
        for index, (key, total) in enumerate(report.totals.items()):
            y = box.top() + 57 + index * 22
            self._text(
                painter,
                QRectF(box.left() + 8, y, width * 0.42 - 8, 20),
                self.object_names[key],
                10,
            )
            self._text(
                painter,
                QRectF(box.left() + width * 0.42, y, width * 0.58 - 10, 20),
                total.numeric_text(decimals=0),
                10,
                bold=True,
            )
        painter.restore()

    def tank_popups(
        self, painter: QPainter, report: TankReport, bounds: QRectF, palette: QPalette
    ) -> None:
        painter.save()
        width = min(bounds.width() - 24, 510)
        box = QRectF(
            (bounds.width() - width) / 2, 38, width, 68 + len(report.totals) * 22
        )
        for claim in report.popups:
            painter.save()
            painter.setOpacity(min(1, (report.POPUP_SECONDS - claim.age) / 0.7))
            w = min(bounds.width() - 16, 420)
            x = min(max(8, claim.x - w / 2), bounds.width() - w - 8)
            y = min(max(8, claim.y - 68 - claim.age * 8), bounds.height() - 52)
            popup = QRectF(x, y, w, 46)
            if popup.intersects(box):
                popup.moveTop(box.bottom() + 8)
            self._card(
                painter,
                popup,
                self.tank_claim_text(claim),
                palette,
                self._gold(palette),
                15,
            )
            painter.restore()
        painter.restore()

    def reward_text(self, reward: Reward) -> str:
        if reward.kind == "cash":
            return "+0.05 $" if reward.value == 5 else "+5 $"
        if reward.kind in ("number", "subtract"):
            return (
                ("−" if reward.kind == "subtract" else "+")
                + self.names[str(reward.value)]
                + " $"
            )
        if reward.kind == "negative":
            return self.tr("БАЛАНС СО ЗНАКОМ МИНУС")
        if reward.kind == "multiply":
            return self.tr("БАЛАНС ×{factor}").format(factor=reward.value)
        if reward.kind == "divide":
            return self.tr("БАЛАНС ÷{factor}").format(factor=reward.value)
        if reward.value == "googol":
            return self.tr("БАЛАНС ^ ГУГОЛ")
        return (
            self.tr("БАЛАНС В КВАДРАТЕ")
            if reward.value == 2
            else self.tr("БАЛАНС В КУБЕ")
        )

    @staticmethod
    def _gold(palette: QPalette) -> QColor:
        return QColor(
            "#f4c967"
            if palette.color(QPalette.ColorRole.Base).lightness() < 128
            else "#98651c"
        )

    def _text(
        self,
        painter: QPainter,
        box: QRectF,
        text: str,
        size: float,
        *,
        bold: bool = False,
    ) -> None:
        self.rasters.text(painter, box, text, size, bold)

    def _card(
        self,
        painter: QPainter,
        box: QRectF,
        headline: str,
        palette: QPalette,
        color: QColor,
        text_size: float,
    ) -> None:
        dpr = painter.device().devicePixelRatioF()
        dimensions = QSize(math.ceil(box.width()), math.ceil(box.height()))
        key = (
            "card",
            text_size,
            headline,
            color.rgba(),
            palette.cacheKey(),
            painter.font().toString(),
            dimensions.width(),
            dimensions.height(),
            dpr,
        )

        def render():
            image = pixmap_for(dimensions, dpr)
            p = QPainter(image)
            p.setFont(painter.font())
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            rect = QRectF(1, 1, box.width() - 2, box.height() - 2)
            p.setBrush(palette.brush(QPalette.ColorRole.Base))
            p.setPen(QPen(color, 1))
            p.drawRoundedRect(rect, 8, 8)
            self._text(p, rect.adjusted(8, 2, -8, -2), headline, text_size, bold=True)
            p.end()
            return image

        painter.drawPixmap(box.topLeft(), self.rasters.get(key, render))

    def background(
        self,
        painter: QPainter,
        fortune: HamsterFortune,
        bounds: QRectF,
        palette: QPalette,
    ) -> None:
        painter.save()
        tint = self._gold(palette)
        tint.setAlpha(10)
        painter.fillRect(bounds, tint)
        cell_w = bounds.width() / fortune.WALL_COLUMNS
        cell_h = bounds.height() / fortune.WALL_ROWS
        for stamp in fortune.stamps.values():
            painter.save()
            x = (stamp.slot % fortune.WALL_COLUMNS + 0.5) * cell_w
            y = (stamp.slot // fortune.WALL_COLUMNS + 0.5) * cell_h
            painter.translate(x, y)
            painter.rotate(stamp.angle)
            color = (
                self._gold(palette)
                if stamp.slot % 2
                else palette.color(QPalette.ColorRole.Text)
            )
            if stamp.reward.kind in ("negative", "subtract", "divide"):
                color = QColor("#db7684")
            color.setAlpha(36)
            painter.setPen(color)
            self._text(
                painter,
                QRectF(-cell_w * 0.48, -cell_h / 2, cell_w * 0.96, cell_h),
                self.reward_text(stamp.reward).upper(),
                21,
                bold=True,
            )
            painter.restore()
        painter.restore()

    def backdrop_pulse(
        self,
        painter: QPainter,
        fortune: HamsterFortune,
        bounds: QRectF,
        palette: QPalette,
    ) -> None:
        painter.save()
        # The latest total briefly blooms across the backdrop, then subsides.
        if fortune.payouts:
            last = fortune.payouts[-1]
            painter.save()
            painter.setOpacity(max(0, 1 - last.age / 1.8) * 0.12)
            painter.setPen(self._gold(palette))
            self._text(
                painter,
                bounds.adjusted(
                    24, bounds.height() * 0.36, -24, -bounds.height() * 0.36
                ),
                fortune.balance.numeric_text() + " $",
                74,
                bold=True,
            )
            painter.restore()
        painter.restore()

    def dashboard(
        self,
        painter: QPainter,
        fortune: HamsterFortune,
        bounds: QRectF,
        palette: QPalette,
    ) -> None:
        painter.save()
        width = min(bounds.width() - 24, 560)
        box = QRectF((bounds.width() - width) / 2, 38, width, 110)
        fill = palette.color(QPalette.ColorRole.Base)
        fill.setAlpha(225)
        painter.setBrush(fill)
        painter.setPen(QPen(self._gold(palette), 1.5))
        painter.drawRoundedRect(box, 16, 16)
        self._text(
            painter,
            box.adjusted(14, 4, -14, -84),
            self.tr("БАЛАНС"),
            10,
            bold=True,
        )
        if fortune.balance.sign < 0:
            painter.setPen(QColor("#c45870"))
        self._text(
            painter,
            box.adjusted(14, 28, -14, -28),
            fortune.balance.numeric_text() + " $",
            28,
            bold=True,
        )
        painter.setPen(palette.color(QPalette.ColorRole.Text))
        rank = self.tr("Начислений: {count}").format(count=fortune.clicks)
        if fortune.balance.sign < 0:
            rank = self.tr("Задолженность")
        elif fortune.balance.tier:
            rank = self.names[fortune.balance.number.key]
        self._text(painter, box.adjusted(14, 82, -14, -4), rank, 11)
        # A row of lit coins grows with the next five-hit celebration.
        for index in range(5):
            color = self._gold(palette)
            color.setAlpha(210 if index < fortune.clicks % 5 else 45)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(
                QPointF(box.left() + 18 + index * 9, box.top() + 72), 2.5, 2.5
            )
        painter.restore()

    def coin(self, painter: QPainter, radius: float = 7, spin: float = 0) -> None:
        extent = math.ceil(radius + 2)
        spin_frame = max(2, round(abs(math.cos(spin)) * 10))
        self.sprites.draw(
            painter,
            "coin",
            QRectF(-extent, -extent, extent * 2, extent * 2),
            spin_frame,
        )

    def effects(
        self,
        painter: QPainter,
        fortune: HamsterFortune,
        bounds: QRectF,
        palette: QPalette,
    ) -> None:
        for coin in fortune.coins:
            painter.save()
            painter.setOpacity(min(1, (1.5 - coin.age) * 2))
            dpr = painter.device().devicePixelRatioF()
            painter.translate(round(coin.x * dpr) / dpr, round(coin.y * dpr) / dpr)
            self.coin(painter, 7, coin.spin)
            painter.restore()
        for payout in fortune.payouts:
            painter.save()
            painter.setOpacity(min(1, (fortune.POPUP_SECONDS - payout.age) / 0.7))
            width = min(bounds.width() - 16, 390)
            x = min(max(8, payout.x - width / 2), bounds.width() - width - 8)
            y = min(max(8, payout.y - 74 - payout.age * 10), bounds.height() - 58)
            box = QRectF(x, y, width, 50)
            dashboard_width = min(bounds.width() - 24, 560)
            dashboard = QRectF(
                (bounds.width() - dashboard_width) / 2, 38, dashboard_width, 110
            )
            if box.intersects(dashboard):
                box.moveTop(dashboard.bottom() + 8)
            self._card(
                painter,
                box,
                self.reward_text(payout.reward).upper(),
                palette,
                QColor("#c45870") if payout.loss else self._gold(palette),
                18,
            )
            painter.restore()

    def cursor(
        self,
        painter: QPainter,
        start: tuple[int, int],
        cursor: QPointF,
        moving: bool,
        time: float,
    ) -> None:
        painter.save()
        painter.translate(*start)
        self.sprites.draw(painter, "wallet", QRectF(-16, -14, 32, 28))
        if not moving:
            painter.translate(0, -10)
            self.coin(painter, 6)
        painter.restore()
        if moving:
            painter.save()
            painter.translate(cursor + QPointF(12, -12))
            self.coin(painter, 8, time * 8)
            painter.restore()
