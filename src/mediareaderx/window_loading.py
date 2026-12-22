"""Main window part: background decoding, preloading and full resolution on demand."""

from __future__ import annotations

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, Signal
from PySide6.QtGui import QGuiApplication, QImage
from PySide6.QtWidgets import QApplication, QMessageBox

from mediareaderx import APP_NAME, ui_text
from mediareaderx.cache import cache_key
from mediareaderx.decoded import DecodedImage, DecodeError
from mediareaderx.formats import MediaKind, kind_of
from mediareaderx.sandbox import decode  # decoders run in protected helpers
from mediareaderx.widgets.filmstrip import ICON, TILE_SCALE

log = logging.getLogger(__name__)

PRELOAD_OFFSETS = (1, -1, 2)  # next first: people mostly move forward
PRIORITY_CURRENT, PRIORITY_PRELOAD = 10, 0
NO_PRELOAD_EXTS = frozenset({".gif", ".apng"})  # animations can be hundreds of MB: decode only on demand
FALLBACK_SCREEN_SIDE = 2560


def screen_side() -> int:
    """The longest side, in device pixels, of the largest screen: the size of a screen copy."""
    sides = [round(max(s.size().width(), s.size().height()) * s.devicePixelRatio())
             for s in QGuiApplication.screens()]
    return max(sides, default=0) or FALLBACK_SCREEN_SIDE


def small_copy(frame: QImage) -> QImage:
    """The picture at the size of a strip tile: it spares the strip a second decode of the same file."""
    size = ICON * TILE_SCALE
    if frame.width() <= size.width() and frame.height() <= size.height():
        return frame
    return frame.scaled(size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)


class _DecodeSignals(QObject):
    # path, DecodedImage or None, cache key, error or None, True for a full-resolution decode
    finished = Signal(str, object, object, object, bool)


class _DecodeTask(QRunnable):
    """Decode one file on the pool: the open file, a neighbour ahead of time, or (``max_side``
    None) the open file at full resolution for zoom.

    Every outcome is reported through ``signals.finished`` (never an escaping exception),
    so the window always leaves "Loading" and bookkeeping is always cleared.
    """

    def __init__(self, path: Path, signals: _DecodeSignals, max_side: int | None):
        super().__init__()
        self.path, self.signals, self.max_side = path, signals, max_side
        self.started = False  # read on the GUI thread to tell queued tasks from running ones

    def run(self) -> None:
        self.started = True
        key = cache_key(self.path)  # before decoding: see cache.cache_key
        image, message = None, None
        try:
            image = decode(self.path, self.max_side)
            if self.max_side is not None:
                image.small = small_copy(image.frames[0])
        except DecodeError as exc:
            message = str(exc)
        except Exception:  # decode() maps known errors; anything else is a bug, never a hang
            log.exception("Decode task failed")
            message = f"{APP_NAME} cannot open this image. To see why, select Help > Open log folder."
        try:
            self.signals.finished.emit(str(self.path), image, key, message, self.max_side is None)
        except RuntimeError:
            pass  # the window closed while this file decoded


class LoadingMixin:
    def _start_decode(self, path: Path, priority: int) -> None:
        task = _DecodeTask(path, self._decode_signals, self._max_side)
        self._inflight[str(path)] = task
        self._pool.start(task, priority)

    def _request_full(self) -> None:
        """Zoom passed what the screen copy holds: decode the open photo at full resolution."""
        if self.current is None or not self.image_view.reduced or self._full_image is not None:
            return
        if self._full_wanted == (self._token, str(self.current)):
            return
        self._full_wanted = (self._token, str(self.current))
        self._pool.start(_DecodeTask(self.current, self._decode_signals, None), PRIORITY_CURRENT + 1)

    def _full_frame(self) -> QImage | None:
        """The frame on screen at full resolution, rotated as shown. Decodes now if needed (copy, save)."""
        if self.image_view.reduced and self.current is not None:
            if self._full_image is None:
                QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
                try:
                    self._full_image = decode(self.current)
                except (DecodeError, MemoryError) as exc:
                    log.warning("Full-resolution decode failed: %s", exc)
                    QMessageBox.warning(self, APP_NAME, ui_text.box_text(str(exc)))
                    return None
                finally:
                    QApplication.restoreOverrideCursor()
            self.image_view.upgrade(self._full_image)
        return self.image_view.current_frame()

    def _cancel_queued_decodes(self) -> None:
        """Drop decodes that have not started (stale files, old preloads). Running ones finish."""
        self._pool.clear()
        self._inflight = {p: t for p, t in self._inflight.items() if t.started}

    def _neighbours_to_load(self) -> list[Path]:
        """The files next to the open one that a preload would decode now."""
        found = []
        if not 0 <= self.nav.index < len(self.nav.files):
            return found
        for offset in PRELOAD_OFFSETS:
            i = self.nav.index + offset
            if not 0 <= i < len(self.nav.files):
                continue
            path = self.nav.files[i]
            if (kind_of(path) in (None, MediaKind.VIDEO) or path.suffix.lower() in NO_PRELOAD_EXTS
                    or path in self._cache):
                continue
            found.append(path)
        return found

    def _preload_neighbours(self) -> None:
        for path in self._to_preload:
            if str(path) not in self._inflight:
                self._start_decode(path, PRIORITY_PRELOAD)

    def _on_task_finished(self, path: str, image: DecodedImage | None, key, message: str | None,
                          full: bool) -> None:
        if full:  # never cached: only the open photo keeps full resolution
            if self._full_wanted == (self._token, path):
                self._full_wanted = None
                if image is not None:
                    self._full_image = image
                    self.image_view.upgrade(image)
                else:
                    log.warning("Full-resolution decode failed: %s", message)
            return
        self._inflight.pop(path, None)
        self._to_preload = [p for p in self._to_preload if str(p) != path]
        if image is not None:
            self._cache.put(Path(path), image, key)
        self.filmstrip.offer(path, image.small if image is not None else None)
        if self._awaiting != (self._token, path):
            return  # a preload, or a file the user has already moved past
        self._awaiting = None
        if image is not None:
            self._on_decoded(self._token, image)
        else:
            log.warning("Decode failed: %s", message)
            self.filmstrip.expect(())  # no neighbour is preloaded after an error: the strip makes its own
            self.filmstrip.offer(path, None)
            self._show_message(message or f"{APP_NAME} cannot open this image.")
            self._schedule_slide()  # a damaged file must not stop the slideshow
