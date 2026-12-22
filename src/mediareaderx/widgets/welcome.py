"""Start screen: the two ways in, and the recent files as cards.

A card's picture is made after the window shows, by a protected helper only: nobody clicked these files, so the
app never decodes them in its own process. It never downloads a cloud-only file, asks a network drive, or
stores a picture on disk.
"""

from __future__ import annotations

import ctypes
import os
import threading
from collections import deque
from pathlib import Path

from PySide6.QtCore import QByteArray, QObject, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QToolButton,
                               QVBoxLayout, QWidget)

from mediareaderx import APP_NAME, sandbox, ui_text
from mediareaderx.cache import cache_key
from mediareaderx.resources import resource_dir
from mediareaderx.widgets.filmstrip import ICON, compose_tile, format_label, is_video

MAX_RECENT_SHOWN = 6
CARD_COLUMNS = 3
CARD_SIZE = QSize(160, 144)
LOGO_PX = 72

_DRIVE_FIXED, _DRIVE_RAMDISK = 3, 6
# Reading one of these makes OneDrive download the file: OFFLINE, RECALL_ON_OPEN, RECALL_ON_DATA_ACCESS.
_CLOUD_ONLY = 0x1000 | 0x40000 | 0x400000


def is_local_path(path: str) -> bool:
    """True for a fixed or RAM disk drive letter. UNC paths and mapped network drives are not
    local. GetDriveTypeW answers from local state, without touching the network."""
    if path.startswith(("\\\\", "//")):
        return False
    drive = os.path.splitdrive(path)[0]
    if not drive:
        return True  # relative path: local by definition
    try:
        return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") in (_DRIVE_FIXED, _DRIVE_RAMDISK)
    except (AttributeError, OSError):  # not Windows
        return True


def is_on_this_pc(path: str) -> bool:
    """A local file whose content is on the disk now. Looks at attributes only: that downloads nothing."""
    try:
        return is_local_path(path) and not getattr(os.stat(path), "st_file_attributes", 0) & _CLOUD_ONLY
    except OSError:
        return False


def _logo_pixmap(size: int, dpr: float) -> QPixmap:
    path = resource_dir() / "logo.svg"
    px = int(size * dpr)
    img = QImage(px, px, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    if path.is_file():
        painter = QPainter(img)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        QSvgRenderer(QByteArray(path.read_bytes())).render(painter)
        painter.end()
    pixmap = QPixmap.fromImage(img)
    pixmap.setDevicePixelRatio(dpr)
    return pixmap


class _PreviewSignals(QObject):
    done = Signal(str, object, int)  # path, QImage or None, video length in ms


def _make_preview(path: str, signals: _PreviewSignals) -> None:
    try:
        img, duration = sandbox.preview(path)
    except Exception:  # preview already guards; a worker must always report back
        img, duration = None, 0
    try:
        signals.done.emit(path, img, duration)
    except RuntimeError:
        pass  # the window closed meanwhile


class RecentCard(QToolButton):
    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        name = Path(path).name
        self.setObjectName("card")
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setIconSize(ICON)
        self.setFixedSize(CARD_SIZE)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        room = CARD_SIZE.width() - 24
        # "&" would underline the next letter.
        folder = Path(path).parent.name  # two cameras both write an IMG_0001.jpg
        self.setText(self.fontMetrics().elidedText(name, Qt.TextElideMode.ElideMiddle, room).replace("&", "&&"))
        # A button has one text colour, so the quieter second line is a label. Clicks go through it.
        self.folder = QLabel(self.fontMetrics().elidedText(folder, Qt.TextElideMode.ElideMiddle, room), self)
        self.folder.setObjectName("muted")
        ui_text.plain(self.folder)
        self.folder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.folder.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.folder.setGeometry(8, CARD_SIZE.height() - 30, CARD_SIZE.width() - 16, 20)
        self.failed = False  # no picture will come
        self.setToolTip(ui_text.tooltip(path))
        self.setAccessibleName(f"Open recent file {name}" + (f" in {folder}" if folder else ""))

    def show_picture(self, icon: QIcon) -> None:
        self.setIcon(icon)

    def show_empty(self) -> None:
        self.setIcon(compose_tile(None, format_label(Path(self.path)), is_video(self.path), self.failed))


class WelcomeView(QScrollArea):
    openFileRequested = Signal()
    openFolderRequested = Signal()
    recentRequested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)  # scrolls only when the window is too low for the cards
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.logo = QLabel(self)
        self.logo.setFixedSize(QSize(LOGO_PX, LOGO_PX))
        self.logo.setAccessibleName(f"{APP_NAME} logo")

        title = QLabel(APP_NAME, self)
        font = title.font()
        font.setPointSizeF(font.pointSizeF() * 1.8)
        font.setBold(True)
        title.setFont(font)
        intro = QLabel("Open a photo or a video. You can also drag files or a folder into this window.", self)
        intro.setObjectName("muted")
        intro.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.open_file_btn = QPushButton("Open file", self)
        self.open_file_btn.setObjectName("primary")
        self.open_file_btn.setToolTip("Open file (Ctrl+O)")
        self.open_file_btn.setDefault(True)
        self.open_file_btn.clicked.connect(self.openFileRequested)
        self.open_folder_btn = QPushButton("Open folder", self)
        self.open_folder_btn.setToolTip("Open folder (Ctrl+Shift+O)")
        self.open_folder_btn.clicked.connect(self.openFolderRequested)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        buttons.addWidget(self.open_file_btn)
        buttons.addWidget(self.open_folder_btn)
        buttons.addStretch(1)

        self.recent_title = QLabel("Recent files", self)
        ui_text.plain(self.logo, title, intro, self.recent_title)
        bold = self.recent_title.font()
        bold.setBold(True)
        self.recent_title.setFont(bold)
        self.recent_box = QGridLayout()
        self.recent_box.setSpacing(12)

        page = QWidget(self)
        column = QVBoxLayout(page)
        column.setContentsMargins(24, 24, 24, 24)
        column.setSpacing(0)
        middle = Qt.AlignmentFlag.AlignHCenter
        column.addStretch(2)
        column.addWidget(self.logo, 0, middle)
        column.addSpacing(12)
        column.addWidget(title, 0, middle)
        column.addSpacing(4)
        column.addWidget(intro, 0, middle)
        column.addSpacing(16)
        column.addLayout(buttons)
        column.addSpacing(32)
        recent = QVBoxLayout()
        recent.setSpacing(12)
        recent.addWidget(self.recent_title)
        recent.addLayout(self.recent_box)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addLayout(recent)
        row.addStretch(1)
        column.addLayout(row)
        column.addStretch(3)
        self.setWidget(page)

        self.recent_buttons: list[RecentCard] = []
        self._pictures: dict[str, tuple[tuple | None, QIcon]] = {}  # path -> (file version, tile): memory only
        self._queue: deque[str] = deque()
        self._running: str | None = None
        self._signals = _PreviewSignals(self)
        self._signals.done.connect(self._on_preview)

    def showEvent(self, event) -> None:
        self.logo.setPixmap(_logo_pixmap(LOGO_PX, self.devicePixelRatioF()))
        super().showEvent(event)

    def set_recent(self, paths: list[str]) -> None:
        self.cancel_previews()
        for btn in self.recent_buttons:
            self.recent_box.removeWidget(btn)
            btn.hide()
            btn.deleteLater()
        self.recent_buttons = []
        # Checking a network path can block for seconds (VPN off, dead share), so only local
        # files are checked here. A missing remote file shows "cannot be found" when clicked.
        existing = [p for p in paths if not is_local_path(p) or Path(p).exists()][:MAX_RECENT_SHOWN]
        self._pictures = {p: kept for p, kept in self._pictures.items() if p in existing}
        for i, path in enumerate(existing):
            card = RecentCard(path, self)
            card.show_empty()
            card.clicked.connect(lambda _=False, x=path: self.recentRequested.emit(x))
            self.recent_box.addWidget(card, i // CARD_COLUMNS, i % CARD_COLUMNS, Qt.AlignmentFlag.AlignLeft)
            self.recent_buttons.append(card)
        self.recent_title.setVisible(bool(existing))

    def restyle(self) -> None:
        """The theme changed: redraw the tiles that have no picture."""
        for card in self.recent_buttons:
            if card.path not in self._pictures:
                card.show_empty()

    # -- pictures ----------------------------------------------------------------
    def load_previews(self) -> None:
        """Make the cards' pictures, one at a time. The window calls this when protected decoding runs."""
        self._queue.clear()
        for card in self.recent_buttons:
            if not is_on_this_pc(card.path):
                continue
            version, icon = self._pictures.get(card.path, (None, None))
            if icon is not None and version == cache_key(Path(card.path)):
                card.show_picture(icon)
            elif card.path != self._running:
                self._queue.append(card.path)
        self._next()

    def cancel_previews(self) -> None:
        """A file opens: the helpers and the disk are for that file now."""
        self._queue.clear()

    def _next(self) -> None:
        if self._running is None and self._queue:
            self._running = self._queue.popleft()
            # A daemon thread, not a pool: closing the app never waits for a card.
            threading.Thread(target=_make_preview, args=(self._running, self._signals), name="recent-card",
                             daemon=True).start()

    def _on_preview(self, path: str, img: QImage | None, duration: int) -> None:
        self._running = None
        card = next((c for c in self.recent_buttons if c.path == path), None)
        if card is not None and img is None:
            card.failed = True  # not kept: a busy helper also gives nothing, so the next visit tries again
            card.show_empty()
        elif card is not None:  # no card: the list was cleared meanwhile, so keep nothing
            icon = compose_tile(img, format_label(Path(path), duration), is_video(path))
            self._pictures[path] = (cache_key(Path(path)), icon)
            card.show_picture(icon)
        self._next()
