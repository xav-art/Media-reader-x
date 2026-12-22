"""Main window part: distraction-free full screen, its overlay, and the slideshow."""

from __future__ import annotations

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QApplication, QToolBar

IDLE_HIDE_MS = 2500  # full screen: hide cursor and video controls after this idle time
OVERLAY_MS = 2000
SLIDESHOW_SECONDS = (3, 5, 10)


class PresentationMixin:
    @property
    def immersive(self) -> bool:
        return self._saved_layout is not None

    def toggle_fullscreen(self, checked: bool) -> None:
        """Full screen shows only the photo or video. Menus, panels and the toolbar come back on exit."""
        if checked and not self.immersive:
            self._leave_welcome()  # snapshot the user's panels, not the welcome screen's empty ones
            self._saved_layout = self.saveState()
            self._saved_window_state = self.windowState()  # come back maximized if it was
            for bar in (self.menuBar(), self.statusBar(), self.findChild(QToolBar, "MainToolbar")):
                bar.hide()
            self.meta_panel.hide()
            self.filmstrip.hide()
            self.image_view.setBackgroundBrush(QColor("black"))  # photo viewers show photos on black
            self.showFullScreen()
            self._idle_timer.start()
            self._show_overlay()
        elif not checked and self.immersive:
            if self._saved_window_state & Qt.WindowState.WindowMaximized:
                self.showMaximized()
            else:
                self.showNormal()
            self.menuBar().show()
            self.statusBar().show()
            self.restoreState(self._saved_layout)  # toolbar and panels as they were
            self._saved_layout = None
            self.image_view.setBackgroundBrush(QBrush())
            self._idle_timer.stop()
            self._wake()
            self.overlay.hide()
        self.act_full.setChecked(self.immersive)

    def _on_idle(self) -> None:
        """Full screen, no mouse movement: hide the pointer and the video controls."""
        if self.immersive and not self._cursor_hidden:
            QApplication.setOverrideCursor(Qt.CursorShape.BlankCursor)
            self._cursor_hidden = True
            self.video_view.controls.hide()

    def _wake(self) -> None:
        if self._cursor_hidden:
            QApplication.restoreOverrideCursor()
            self._cursor_hidden = False
        self.video_view.controls.show()
        if self.immersive:
            self._idle_timer.start()

    def _show_overlay(self) -> None:
        if not self.immersive or self.current is None:
            return
        parts = [self.nav.position_text, self.current.name]
        if self.act_slideshow.isChecked():
            parts.append(f"Slideshow, {self.slideshow_seconds} s")
        self.overlay.setText("   ".join(p for p in parts if p))
        self.overlay.adjustSize()
        self.overlay.move(self.stack.mapToGlobal(QPoint(16, 16)))
        self.overlay.raise_()
        self.overlay.show()
        self._overlay_timer.start(OVERLAY_MS)

    def _on_escape(self) -> None:
        if self.act_slideshow.isChecked():
            self.toggle_slideshow(False)
        elif self.immersive:
            self.toggle_fullscreen(False)
        elif self.act_live.isChecked():
            self.act_live.setChecked(False)
            self.toggle_live_photo(False)

    @property
    def slideshow_seconds(self) -> int:
        value = self._int_setting("slideshow_seconds", 5)
        return value if value in SLIDESHOW_SECONDS else 5

    def toggle_slideshow(self, checked: bool) -> None:
        """F5: full screen, one file after another. Videos play to the end. Esc stops."""
        if checked:
            if not self.nav.files:
                self.act_slideshow.setChecked(False)
                self.statusBar().showMessage("Open a file or a folder first. Then start the slideshow.", 4000)
                return
            self.act_slideshow.setChecked(True)
            self._slideshow_entered_fullscreen = not self.immersive
            if not self.immersive:
                self.toggle_fullscreen(True)
            self._show_overlay()
            # Every video must end, the one on screen and those still to come, whatever the Loop button says.
            self.video_view.set_suppress_loop(True)
            if self.stack.currentIndex() != self.PAGE_VIDEO:
                self._schedule_slide()
        else:
            self.act_slideshow.setChecked(False)
            self._slide_timer.stop()
            self.video_view.set_suppress_loop(False)
            if self._slideshow_entered_fullscreen:
                self.toggle_fullscreen(False)
            self._slideshow_entered_fullscreen = False

    def _schedule_slide(self) -> None:
        """Images and error pages wait the interval; videos advance when they end."""
        if self.act_slideshow.isChecked() and self.stack.currentIndex() != self.PAGE_VIDEO and not self._deleting:
            self._slide_timer.start(self.slideshow_seconds * 1000)

    def _on_video_ended(self) -> None:
        if self.act_slideshow.isChecked() and not self._deleting:
            self._slideshow_next()

    def _slideshow_next(self) -> None:
        if not self.act_slideshow.isChecked() or not self.nav.files:
            return
        nxt = self.nav.step(1) or self.nav.files[0]  # wrap to the start
        if nxt == self.current:  # a single file: show it again after the interval
            self._schedule_slide()
            return
        self.open_path(nxt)
