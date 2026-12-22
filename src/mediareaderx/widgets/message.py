"""The page for a file that cannot be shown: what happened, and what to do next."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from mediareaderx import icons, ui_text
from mediareaderx.theme import tokens

ICON_PX = 48


class MessageView(QWidget):
    nextRequested = Signal()
    openRequested = Signal()
    revealRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.icon = QLabel(self)
        self.icon.setFixedSize(QSize(ICON_PX, ICON_PX))
        self.label = QLabel(self)
        ui_text.plain(self.icon, self.label)
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.label.setWordWrap(True)
        self.label.setMinimumWidth(240)
        self.label.setMaximumWidth(560)
        self.label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.next_btn = QPushButton("Next file", self)
        self.next_btn.clicked.connect(self.nextRequested)
        self.reveal_btn = QPushButton("Show in Explorer", self)
        self.reveal_btn.clicked.connect(self.revealRequested)
        self.open_btn = QPushButton("Open file", self)
        self.open_btn.clicked.connect(self.openRequested)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        for btn in (self.next_btn, self.reveal_btn, self.open_btn):
            buttons.addWidget(btn)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        layout.addStretch(2)
        layout.addWidget(self.icon, 0, Qt.AlignmentFlag.AlignHCenter)
        row = QHBoxLayout()  # a stretch either side lets the text use its full width before it wraps
        row.addStretch(1)
        row.addWidget(self.label, 100)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addLayout(buttons)
        layout.addStretch(3)
        self.restyle()

    def show_message(self, text: str, has_next: bool, file_exists: bool) -> None:
        self.label.setText(text)
        self.next_btn.setVisible(has_next)
        self.reveal_btn.setVisible(file_exists)

    def restyle(self) -> None:
        """The theme changed."""
        self.icon.setPixmap(icons.icon("problem", tokens().muted).pixmap(
            QSize(ICON_PX, ICON_PX), self.devicePixelRatioF()))
