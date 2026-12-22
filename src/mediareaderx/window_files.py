"""Main window part: what the user does with the open file: copy, save, print, delete, show in Explorer."""

from __future__ import annotations

import logging
import subprocess
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QDeadlineTimer, QEventLoop, QFile, QMimeData, Qt, QThread, QUrl
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from mediareaderx import APP_NAME, recycle, ui_text
from mediareaderx.export import ExportError, export_image
from mediareaderx.logging_setup import describe_file
from mediareaderx.window_actions import _printable

log = logging.getLogger(__name__)

TRASH_WAIT_MS = 2000  # a RAW or PSD decode keeps its file open for up to about 1.5 s
TRASH_POLL_MS = 50


def _move_to_trash(path: Path) -> bool:
    """Move ``path`` to the Recycle Bin. Never deletes permanently.

    Windows refuses the move while any process has the file open: an antivirus scan of a new file, Explorer's
    preview, or our own readers (a RAW or PSD decode, a video thumbnail grab, which runs on this thread). So try
    again for up to 2 s, and keep processing our own events meanwhile so that our readers can finish and close
    the file. User input waits: the caller shows a busy cursor.
    """
    deadline = QDeadlineTimer(TRASH_WAIT_MS)
    while True:
        if QFile.moveToTrash(str(path)):
            return True
        if not path.exists() or deadline.hasExpired():
            return False
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents, TRASH_POLL_MS)
        QThread.msleep(TRASH_POLL_MS)


class FilesMixin:
    def copy(self) -> None:
        tree = self.meta_panel.tree
        if tree.hasFocus() and tree.selectedItems():
            self.meta_panel.copy_selection()
            return
        clipboard = QGuiApplication.clipboard()
        frame = self._full_frame() if self.stack.currentIndex() == self.PAGE_IMAGE else None
        if frame is not None:
            clipboard.setImage(frame)
            self.statusBar().showMessage("Picture copied. Paste it into Teams, Outlook or any document.", 4000)
        elif self.current and self.current.is_file():
            mime = QMimeData()
            mime.setUrls([QUrl.fromLocalFile(str(self.current))])
            clipboard.setMimeData(mime)
            self.statusBar().showMessage("File copied. Paste it into a folder, chat or email.", 4000)

    def copy_path(self) -> None:
        if self.current:
            QGuiApplication.clipboard().setText(str(self.current))
            self.statusBar().showMessage("File path copied.", 3000)

    def save_copy(self) -> None:
        image, src = self._current_image, self.current
        if image is None or src is None:
            return
        target, chosen = QFileDialog.getSaveFileName(
            self, "Save a copy", str(src.with_suffix(".jpg")), "JPEG image (*.jpg);;PNG image (*.png)")
        if not target:
            return
        frame = self._full_frame()  # after the file dialog: Cancel never costs a full decode
        if frame is None:
            return
        dest = Path(target)
        if dest.suffix.lower() not in (".jpg", ".jpeg", ".png"):
            dest = dest.with_suffix(".png" if "PNG" in chosen else ".jpg")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            export_image(frame, dest, source=src, exif_bytes=image.exif_bytes,
                         strip_gps=self.act_strip_gps.isChecked())
        except ExportError as exc:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "Save a copy", ui_text.box_text(str(exc)))
            return
        QApplication.restoreOverrideCursor()
        log.info("Saved copy as %s", describe_file(dest))
        self.statusBar().showMessage(f"Saved {dest.name}", 5000)
        if dest.parent == src.parent:  # show the new file in the strip
            self.nav.refresh()
            self.nav.set_current(src)
            self.filmstrip.set_files(self.nav.files, self.nav.index)
            self._sync_actions()
            self._update_status()

    def print_dialog(self) -> None:
        """Ctrl+P: pictures of this folder on A4 pages. Ctrl+click in the strip picks several."""
        from mediareaderx.widgets.print_dialog import PrintDialog  # Qt's print support loads on first use

        files = [p for p in self.nav.files if _printable(p)]
        if not files:
            return
        chosen = {p for p in self.filmstrip.selected_files() if _printable(p)}
        if len(chosen) < 2:  # no multi-select: start with the open picture
            chosen = {self.current} if self.current in files else set()
        rotations = {}
        if self.current is not None and self.stack.currentIndex() == self.PAGE_IMAGE and self.image_view.rotation:
            rotations[self.current] = self.image_view.rotation
        if self.act_slideshow.isChecked():
            self.toggle_slideshow(False)
        if self.immersive:
            self.toggle_fullscreen(False)
        dialog = PrintDialog(files, chosen, rotations, self.settings, self)
        dialog.exec()
        dialog.deleteLater()  # a parented dialog would otherwise keep its previews until the app closes

    def delete_current(self) -> None:
        """Move the file (and a Live Photo's video) to the Recycle Bin. Never deletes permanently."""
        path, companion = self.current, self.companion
        if path is None or not path.exists() or self._deleting:
            return
        # Where Windows cannot recycle, Qt's move deletes permanently, without a prompt: refuse up front.
        if (reason := recycle.refusal(path)) is not None:
            log.info("Delete refused: no Recycle Bin for %s", describe_file(path))
            QMessageBox.information(self, "Move to Recycle Bin", ui_text.box_text(reason))
            return
        self._token += 1
        self._full_image = self._full_wanted = None
        self.video_view.stop()  # release the file handle before moving it
        for p in (path, companion):
            if p is not None:
                self.filmstrip.release(p)  # a video thumbnail grab of this file ends now
        # _move_to_trash processes events while it waits. Meanwhile no slideshow step, drop or close may open
        # another file (they check _deleting), and the full-screen idle timer must not stack a cursor on ours.
        self._deleting = True
        self._slide_timer.stop()
        idle_was_active = self._idle_timer.isActive()
        self._idle_timer.stop()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            moved = _move_to_trash(path)
            # The Live Photo clip goes only with its photo, never on its own.
            companion_left = bool(moved and companion and companion.exists() and not _move_to_trash(companion))
        finally:
            QApplication.restoreOverrideCursor()
            self._deleting = False
            for p in (path, companion):
                if p is not None:
                    self.filmstrip.end_release(p)
            if idle_was_active:
                self._idle_timer.start()
        if self._close_pending:  # honour the close now; no dialog, no new file on a closing window
            self._close_pending = False
            if moved:
                log.info("Moved %s to Recycle Bin", describe_file(path))
            self.close()
            return
        if not moved and path.exists():
            QMessageBox.warning(self, "Move to Recycle Bin", ui_text.box_text(
                f"\"{path.name}\" could not be moved to the Recycle Bin, so it was not deleted.\n\n"
                "The file may be open in another app."))
            self.open_path(path)
            return
        if moved:
            log.info("Moved %s to Recycle Bin", describe_file(path))
            done = f"Moved {path.name} to the Recycle Bin."
        else:  # Windows reported a failure, but the file is gone: say so, and do not claim the Recycle Bin has it
            log.warning("Move to Recycle Bin failed, but the file is gone: %s", describe_file(path))
            done = f"{path.name} is gone, but Windows did not confirm that it is in the Recycle Bin."
        if companion_left:
            log.warning("Live Photo video not moved to Recycle Bin: %s", describe_file(companion))
            done += f" Its Live Photo video {companion.name} is still in the folder."
        self.filmstrip.invalidate(path)
        self._cache.discard(path)
        nav = self.nav
        if 0 <= nav.index < len(nav.files) and nav.files[nav.index] == path:
            nxt = nav.remove_current()
        else:  # defensive: the folder position changed during the wait; drop the deleted entry
            nav.remove(path)
            nxt = nav.files[nav.index] if nav.files and 0 <= nav.index < len(nav.files) else None
        self.statusBar().showMessage(done, 8000)
        if nxt is not None:
            self.open_path(nxt)
        else:
            self.current = self.companion = self._current_image = None
            self.image_view.clear()
            self.meta_panel.clear()
            self.filmstrip.set_files([], -1)
            self.setWindowTitle(APP_NAME)
            self._show_welcome()

    def reveal_in_explorer(self) -> None:
        if self.current and self.current.exists():
            subprocess.Popen(["explorer", "/select,", str(self.current)])  # noqa: S603,S607
