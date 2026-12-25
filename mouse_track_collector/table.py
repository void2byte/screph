"""Read-only trajectory statistics with stable source rows for sorting/removal."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt

from screph_input.mouse_tracks import MouseTrack


class TrackTableModel(QAbstractTableModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.tracks: list[MouseTrack] = []
        self._stats: list[tuple] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.tracks)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else 8

    def _statistics(self, track: MouseTrack) -> tuple:
        curve = track.curve_length
        return (
            len(track.points),
            track.duration_ms,
            round(track.direct_distance, 1),
            round(curve, 1),
            round(track.direct_distance / curve, 3),
            round(track.direct_distance * 1000 / track.duration_ms, 1),
            track.button_rect[2] if track.button_rect else None,
        )

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        value = (
            index.row() + 1
            if index.column() == 0
            else self._stats[index.row()][index.column() - 1]
        )
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.UserRole):
            return value if value is not None else "—"
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if orientation == Qt.Orientation.Vertical:
            return section + 1
        return (
            self.tr("Трек"),
            self.tr("Точки"),
            self.tr("Время, мс"),
            self.tr("Расстояние, px"),
            self.tr("Путь, px"),
            self.tr("Прямолинейность"),
            self.tr("Скорость, px/с"),
            self.tr("Мишень, px"),
        )[section]

    def append(self, track: MouseTrack) -> None:
        stats = self._statistics(track)
        row = len(self.tracks)
        self.beginInsertRows(QModelIndex(), row, row)
        self.tracks.append(track)
        self._stats.append(stats)
        self.endInsertRows()

    def replace(self, tracks: list[MouseTrack]) -> None:
        stats = [self._statistics(t) for t in tracks]
        self.beginResetModel()
        self.tracks = list(tracks)
        self._stats = stats
        self.endResetModel()

    def remove(self, rows: list[int]) -> None:
        for row in sorted(set(rows), reverse=True):
            self.beginRemoveRows(QModelIndex(), row, row)
            del self.tracks[row]
            del self._stats[row]
            self.endRemoveRows()

    def retranslate_ui(self):
        self.headerDataChanged.emit(Qt.Orientation.Horizontal, 0, 7)
