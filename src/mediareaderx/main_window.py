"""Main window: routes files to the image canvas or the video player.

The class is put together from parts, one module each: window_actions (menus, toolbar, Help), window_loading
(background decoding), window_files (copy, save, print, delete) and window_presentation (full screen, slideshow).
This module holds the state they share, and what happens when a file opens."""

from __future__ import annotations

import logging
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QEvent, QSettings, Qt, QThreadPool, QTimer
from PySide6.QtGui import QAction, QCloseEvent, QDragEnterEvent, QDropEvent, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel, QMainWindow, QStackedWidget

from mediareaderx import APP_NAME, content, icons, sandbox, ui_text
from mediareaderx.cache import DecodedCache, budget_for_screen
from mediareaderx.config import settings_file
from mediareaderx.decoded import DecodedImage
from mediareaderx.folder import FolderNav, list_media
from mediareaderx.formats import MediaKind, dialog_filter, kind_of
from mediareaderx.logging_setup import describe_file
from mediareaderx.metadata import file_items
from mediareaderx.theme import apply_theme
from mediareaderx.widgets.filmstrip import Filmstrip
from mediareaderx.widgets.image_view import ImageView
from mediareaderx.widgets.message import MessageView
from mediareaderx.widgets.metadata_panel import MetadataPanel
from mediareaderx.widgets.video_view import VideoView
from mediareaderx.widgets.welcome import WelcomeView
from mediareaderx.window_actions import ActionsMixin
from mediareaderx.window_files import FilesMixin
from mediareaderx.window_loading import (PRELOAD_OFFSETS, PRIORITY_CURRENT, LoadingMixin, _DecodeSignals, _DecodeTask,
                                         screen_side)
from mediareaderx.window_presentation import IDLE_HIDE_MS, PresentationMixin

log = logging.getLogger(__name__)

META_PANEL_PX = 300  # the photo stays the focal point
LAYOUT_VERSION = 2
SAVE_RECENT_MS = 1500
FIRST_START_S = 200  # two background tries of 90 s each (sandbox.READY_TIMEOUT_S), then a margin
STATUS_DOT = "   " + chr(0xB7) + "   "  # a middle dot


class MainWindow(ActionsMixin, LoadingMixin, FilesMixin, PresentationMixin, QMainWindow):
    PAGE_WELCOME, PAGE_IMAGE, PAGE_VIDEO, PAGE_MESSAGE = range(4)

    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setAcceptDrops(True)
        self.settings = QSettings(str(settings_file()), QSettings.Format.IniFormat)
        # Fail closed once protected decoding has worked on this PC (see sandbox.py).
        self._first_run = not self.settings.value("sandbox/worked", False, type=bool)
        sandbox.configure(worked_before=not self._first_run)
        sandbox.notifier.stateChanged.connect(self._on_sandbox_state)
        self.theme = apply_theme(str(self.settings.value("theme", "system")))
        self._applying_theme = False
        self._icon_actions: dict[str, QAction] = {}
        QGuiApplication.styleHints().colorSchemeChanged.connect(self._on_scheme_changed)
        self.current: Path | None = None
        self.companion: Path | None = None
        self.nav = FolderNav()
        self._token = 0
        self._video_waiting: int | None = None  # the _token of a video that waits for the first checker
        self._video_wait_end = 0.0
        self._video_wait_timer = QTimer(self)
        self._video_wait_timer.setInterval(100)
        self._video_wait_timer.timeout.connect(self._on_video_wait)
        self._current_image: DecodedImage | None = None
        # Photos are decoded and preloaded as screen copies (about 10x less memory at 48 MP).
        # Full resolution is decoded for the open photo only, when zoom, copy or save needs it.
        self._max_side = screen_side()
        self._full_image: DecodedImage | None = None
        self._full_wanted: tuple[int, str] | None = None  # (token, path) of a running full decode
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(2)
        # The open photo, its preloaded neighbours, and one more to step back without a decode.
        self._cache = DecodedCache(budget_for_screen(self._max_side, len(PRELOAD_OFFSETS) + 2))
        # Queued or running decodes by path. One signals object, owned by the window, for all of them.
        self._inflight: dict[str, _DecodeTask] = {}
        self._to_preload: list[Path] = []  # neighbours of the open file that still need a decode
        self._awaiting: tuple[int, str] | None = None  # (token, path) the screen is waiting for
        self._decode_signals = _DecodeSignals(self)
        self._decode_signals.finished.connect(self._on_task_finished)

        self._recent_unsaved: list[str] = []  # opened since the last save, newest first
        self._recent_timer = QTimer(self)
        self._recent_timer.setSingleShot(True)
        self._recent_timer.setInterval(SAVE_RECENT_MS)
        self._recent_timer.timeout.connect(self._save_recent)
        self._slide_timer = QTimer(self)
        self._slide_timer.setSingleShot(True)
        self._slide_timer.timeout.connect(self._slideshow_next)
        self._deleting = False  # set while delete_current waits for a file to close
        self._close_pending = False  # the user closed the window during that wait
        self._slideshow_entered_fullscreen = False
        self._saved_layout: QByteArray | None = None
        self._saved_window_state = Qt.WindowState.WindowNoState
        self._idle_timer = QTimer(self)
        self._idle_timer.setSingleShot(True)
        self._idle_timer.setInterval(IDLE_HIDE_MS)
        self._idle_timer.timeout.connect(self._on_idle)
        self._cursor_hidden = False
        self._docks_before_welcome: tuple[bool, bool] | None = None

        self.stack = QStackedWidget(self)
        self.welcome = WelcomeView(self)
        self.welcome.openFileRequested.connect(self.open_dialog)
        self.welcome.openFolderRequested.connect(self.open_folder_dialog)
        self.welcome.recentRequested.connect(self.open_path)
        self.image_view = ImageView(self)
        self.video_view = VideoView(self)
        self.message_view = MessageView(self)
        self.message = self.message_view.label
        self.message_view.nextRequested.connect(lambda: self._go(self.nav.step(1)))
        self.message_view.openRequested.connect(self.open_dialog)
        self.message_view.revealRequested.connect(self.reveal_in_explorer)
        for w in (self.welcome, self.image_view, self.video_view, self.message_view):
            self.stack.addWidget(w)
        self.setCentralWidget(self.stack)
        # Full-screen overlay: file name and position, shown briefly after each move. It is a
        # borderless tool window, not a child widget: Windows draws video on a native surface
        # that would cover a child widget (review R18, confirmed in the packaged app).
        self.overlay = QLabel(self, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                              | Qt.WindowType.WindowDoesNotAcceptFocus)
        ui_text.plain(self.overlay)
        self.overlay.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.overlay.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.overlay.setStyleSheet("background: rgba(12, 17, 32, 200); color: white; padding: 8px 12px;"
                                   " border-radius: 6px;")
        self.overlay.hide()
        self._overlay_timer = QTimer(self)
        self._overlay_timer.setSingleShot(True)
        self._overlay_timer.timeout.connect(self.overlay.hide)

        self.meta_panel = MetadataPanel(self)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.meta_panel)
        self.filmstrip = Filmstrip(self)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, self.filmstrip)
        self.filmstrip.fileActivated.connect(self.open_path)
        self.status = QLabel(self)
        ui_text.plain(self.status)
        self.statusBar().addWidget(self.status, 1)

        self.image_view.zoomChanged.connect(lambda _z: self._update_status())
        self.image_view.detailNeeded.connect(self._request_full)
        self.video_view.metadataReady.connect(self._on_video_metadata)
        self.video_view.failed.connect(self._on_video_failed)
        self.video_view.loop_btn.toggled.connect(lambda on: self.settings.setValue("video_loop", on))
        self.video_view.ended.connect(self._on_video_ended)
        self._build_actions()
        self._restore_settings()
        self._show_welcome()
        QApplication.instance().installEventFilter(self)  # mouse buttons and full-screen activity

    # -- UI construction -----------------------------------------------------
    def changeEvent(self, event) -> None:
        # Windows applies a colour scheme asynchronously, so re-tint on every palette change.
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ThemeChange) and self._icon_actions:
            self._apply_icons()
        super().changeEvent(event)

    def _apply_icons(self) -> None:
        color = QApplication.palette().color(QPalette.ColorRole.ButtonText)
        for name, act in self._icon_actions.items():
            act.setIcon(icons.icon(name, color))
        self.video_view.set_icon_color(color)

    def _restyle(self) -> None:
        """After a theme change: the widgets that paint, or style, themselves."""
        self.filmstrip.restyle()
        self.message_view.restyle()
        self.welcome.restyle()

    def _on_scheme_changed(self, _scheme) -> None:
        """Windows switched light/dark: follow it when the theme is "Same as Windows"."""
        if self.theme == "system" and not self._applying_theme:
            self._applying_theme = True
            apply_theme("system")
            self._restyle()
            self._applying_theme = False
        self._apply_icons()

    # -- opening files -------------------------------------------------------
    def open_dialog(self) -> None:
        start = self.settings.value("last_dir", str(Path.home() / "Pictures"))
        path, _ = QFileDialog.getOpenFileName(self, "Open media", start, dialog_filter())
        if path:
            self.open_path(path)

    def open_folder_dialog(self) -> None:
        start = self.settings.value("last_dir", str(Path.home() / "Pictures"))
        folder = QFileDialog.getExistingDirectory(self, "Open folder", start)
        if folder:
            self.open_folder(folder)

    def open_folder(self, folder: str | Path) -> None:
        """Show the first supported file of ``folder``, in File Explorer order."""
        folder = Path(folder)
        files = list_media(folder)
        if files:
            self.open_path(files[0])
            return
        self.current = None
        self.nav = FolderNav()
        self.filmstrip.set_files([], -1)
        self.setWindowTitle(f"{folder.name} - {APP_NAME}")
        self._show_message(f"The folder \"{folder.name}\" has no photos or videos that {APP_NAME} can open.")

    def _go(self, path: Path | None) -> None:
        if path is not None:
            self.open_path(path)

    def open_path(self, path: str | Path) -> None:
        path = Path(path)
        if path.is_dir():
            self.open_folder(path)
            return
        if not self.immersive:
            self._leave_welcome()
        kind = kind_of(path)
        log.info("Opening %s as %s", describe_file(path), kind.value if kind else "unknown")
        focus = self.focusWidget()
        if focus is not None and self.stack.isAncestorOf(focus):
            self.stack.setFocus()  # else Qt moves the focus, with its ring, to a button of the page that opens
        self._token += 1
        self.welcome.cancel_previews()
        self.video_view.stop()
        self.image_view.clear()
        self.meta_panel.clear()
        self.act_live.setChecked(False)
        self.current, self.companion, self._current_image = path, None, None
        self._full_image = self._full_wanted = None  # full resolution is for the open photo only
        if self._remember_recent() and self.settings.value("last_dir") != str(path.parent):  # rewrites settings.ini
            self.settings.setValue("last_dir", str(path.parent))
        self.setWindowTitle(f"{path.name} - {APP_NAME}")

        self._awaiting = None
        self._cancel_queued_decodes()
        self.filmstrip.expect(())  # those pictures will not come
        if kind is None:
            self._show_message(f"'{path.suffix or path.name}' is not a supported file type.\n"
                               "See Help > Supported formats.")
            self.filmstrip.refresh()
            self._schedule_slide()  # the slideshow skips files it cannot show
            return
        if not path.is_file():
            self.nav.remove(path)  # gone: also keeps the slideshow's next/wrap target valid
            self._show_message("The file cannot be found. It may have been moved or deleted.")
            self.filmstrip.refresh()
            self._schedule_slide()
            return
        self._add_recent(path)
        self.nav.set_current(path)
        if kind is not MediaKind.VIDEO and len(self.nav.files) > 1:
            sandbox.warm_viewers()  # browsing a folder: a second helper preloads neighbours in parallel
        cached = self._cache.get(path) if kind is not MediaKind.VIDEO else None
        self._to_preload = self._neighbours_to_load() if kind is not MediaKind.VIDEO else []
        if kind is not MediaKind.VIDEO:
            self.filmstrip.expect(self._to_preload if cached is not None else [path, *self._to_preload])
        self.filmstrip.set_files(self.nav.files, self.nav.index)
        if cached is not None:  # nothing decodes this file now, so nothing else would offer it
            self.filmstrip.offer(str(path), cached.small)
        self._show_overlay()
        if kind is MediaKind.VIDEO:
            self._show_video(path)
        elif cached is not None:
            self._on_decoded(self._token, cached)  # preloaded: show at once
            return
        else:
            self.status.setText(f"Loading {path.name}...")
            self._awaiting = (self._token, str(path))
            if str(path) not in self._inflight:  # a running preload of this file is reused, not repeated
                self._start_decode(path, PRIORITY_CURRENT)
        self._sync_actions()

    # -- showing a file ------------------------------------------------------

    def _on_sandbox_state(self, state: str) -> None:
        if state == "on":
            if not self.settings.value("sandbox/worked", False, type=bool):
                self.settings.setValue("sandbox/worked", True)
            self._load_recent_previews()
        elif state == "fallback":
            self.statusBar().showMessage(sandbox.FALLBACK_NOTICE, 15000)

    def _wait_for_checker(self) -> None:
        """The first video checker on this PC is still starting (an antivirus can make that slow): the open video
        plays when it is ready, like a photo that is still loading. It asks for the checker itself, not for the
        "on" state: the photo helper starts at the same time and can be first."""
        if self._video_waiting != self._token:
            self._video_waiting = self._token
            self._video_wait_end = time.monotonic() + FIRST_START_S
        self.status.setText(f"Loading {self.current.name}...")
        self._video_wait_timer.start()

    def _video_wait_over(self) -> bool:
        return self._video_waiting == self._token and time.monotonic() > self._video_wait_end

    def _on_video_wait(self) -> None:
        if self._video_waiting != self._token:  # another file was opened, or this one deleted
            self._video_wait_timer.stop()
        elif time.monotonic() > self._video_wait_end:
            self._video_wait_timer.stop()
            self._show_message(sandbox.BUSY)
            self._schedule_slide()
        elif not sandbox.checker_starting():
            self._video_wait_timer.stop()
            self._show_video(self.current)
            self._sync_actions()

    def _show_video(self, path: Path, force_loop: bool = False) -> bool:
        """Play ``path`` if its content is a known container with allowed codecs. False (and a message) if not."""
        first_start = self._first_run and sandbox.state() == "new"
        if self._first_run and not force_loop and sandbox.checker_starting():
            self._wait_for_checker()
            return False
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            # A fresh protected helper reads the codec list first: FFmpeg here only sees what passed.
            notice = sandbox.check_video(path)
        except Exception as exc:  # Refused, or anything unexpected: never leave the wait cursor on
            QApplication.restoreOverrideCursor()
            if first_start and str(exc) == sandbox.BUSY and not force_loop and not self._video_wait_over():
                self._wait_for_checker()
                return False
            if not isinstance(exc, content.Refused):
                log.exception("Video check failed")
                exc = content.Refused(f"{APP_NAME} cannot check this video. To see why, select Help > Open log folder.")
            log.warning("Video refused: %s", describe_file(path))
            if force_loop:  # a Live Photo clip: keep showing the photo
                self.status.setText(str(exc))
            else:
                self._show_message(str(exc))
                self._schedule_slide()
            return False
        QApplication.restoreOverrideCursor()
        if not force_loop:  # a Live Photo clip loops and never ends: there the timer still moves the slideshow on
            self._slide_timer.stop()  # started while this video waited: the slideshow moves on when it ends
        self.stack.setCurrentIndex(self.PAGE_VIDEO)
        self.video_view.open(path, autoplay=True, force_loop=force_loop)
        self._set_status(self.nav.position_text, path.name, notice)
        self._sync_actions()
        return True

    def _on_decoded(self, token: int, image: DecodedImage) -> None:
        if token != self._token:
            return  # a newer file was opened while this one decoded
        self.stack.setCurrentIndex(self.PAGE_IMAGE)
        self.image_view.set_image(image)
        self.meta_panel.set_items(image.metadata)
        self.companion = self.nav.companion_of(self.current) if self.current else None
        self._current_image = image
        self._sync_actions()
        self._update_status()
        self._preload_neighbours()
        self._schedule_slide()

    def _on_video_metadata(self, items: list) -> None:
        if self.act_live.isChecked():
            return  # keep the photo's metadata while previewing its motion clip
        self.meta_panel.set_items(file_items(self.current) + items if self.current else items)

    def _on_video_failed(self, message: str) -> None:
        log.warning("Video failed: %s", message)
        if self.act_live.isChecked():  # a Live Photo clip: back to the photo, as for a refused clip
            self.act_live.setChecked(False)
            self.toggle_live_photo(False)
            self.status.setText(message)
            return
        self._show_message(message)
        self._schedule_slide()

    def _show_welcome(self) -> None:
        self.welcome.set_recent(self._recent())
        self.stack.setCurrentIndex(self.PAGE_WELCOME)
        self.status.setText("")
        # Empty panels add nothing here; hide them until a file opens, without changing the user's choice.
        # In full screen they are already hidden, and restoreState brings the real choice back on exit.
        if self._docks_before_welcome is None and not self.immersive:
            # isHidden, not isVisible: before the window is shown nothing is "visible" yet.
            self._docks_before_welcome = (not self.meta_panel.isHidden(), not self.filmstrip.isHidden())
            self.meta_panel.hide()
            self.filmstrip.hide()
        self._sync_actions()
        self._load_recent_previews()

    def _load_recent_previews(self) -> None:
        if sandbox.state() == "on" and self.stack.currentIndex() == self.PAGE_WELCOME:
            self.welcome.load_previews()

    def _leave_welcome(self) -> None:
        if self._docks_before_welcome is not None:
            meta, strip = self._docks_before_welcome
            self._docks_before_welcome = None
            self.meta_panel.setVisible(meta)
            self.filmstrip.setVisible(strip)

    def _show_message(self, text: str) -> None:
        self.message_view.show_message(text, has_next=self.nav.step(1) is not None,
                                       file_exists=self.current is not None and self.current.exists())
        self.stack.setCurrentIndex(self.PAGE_MESSAGE)
        self.status.setText(self.nav.position_text)
        self._sync_actions()

    def _update_status(self) -> None:
        if self.stack.currentIndex() != self.PAGE_IMAGE or not self.current or not self._current_image:
            return
        img = self._current_image
        parts = [self.nav.position_text, self.current.name, img.format_name,
                 f"{img.size.width()} x {img.size.height()}", f"{self.image_view.zoom * 100:.0f}%"]
        if self.image_view.rotation:
            parts.append(f"rotated {self.image_view.rotation}°")
        if self.companion:
            parts.append("Live Photo (press L)")
        if img.notice:
            parts.append(img.notice)  # e.g. "PNG file named .heic": opened as what it really is
        self._set_status(*parts)

    def _set_status(self, *parts: str | None) -> None:
        self.status.setText(STATUS_DOT.join(p for p in parts if p))


    # -- commands ------------------------------------------------------------
    def _rotate(self, degrees: int) -> None:
        self.image_view.rotate_by(degrees)
        self._update_status()

    def set_theme(self, name: str) -> None:
        self._applying_theme = True
        self.theme = apply_theme(name)
        self._restyle()
        self._applying_theme = False
        self.settings.setValue("theme", self.theme)
        self._apply_icons()

    def toggle_live_photo(self, checked: bool) -> None:
        if not self.companion:
            return
        if checked:
            if not self._show_video(self.companion, force_loop=True):
                self.act_live.setChecked(False)
        else:
            self.video_view.stop()
            self.stack.setCurrentIndex(self.PAGE_IMAGE)
            self._update_status()
        self._sync_actions()


    # -- events and settings -------------------------------------------------

    def _int_setting(self, key: str, default: int) -> int:
        """A hand-edited or damaged settings.ini must never stop the app from starting."""
        try:
            return int(self.settings.value(key, default))
        except (TypeError, ValueError):
            log.warning("Ignored invalid setting %s", key)
            return default

    # -- events and settings ---------------------------------------------------
    def eventFilter(self, obj, event) -> bool:
        if self.immersive and event.type() in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress,
                                               QEvent.Type.Wheel):
            self._wake()
        if (event.type() == QEvent.Type.MouseButtonPress and self.isActiveWindow()
                and event.button() in (Qt.MouseButton.BackButton, Qt.MouseButton.ForwardButton)):
            self._go(self.nav.step(-1 if event.button() == Qt.MouseButton.BackButton else 1))
            return True
        return super().eventFilter(obj, event)

    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        if self._deleting:  # OLE drops arrive even while user input waits: never open a file mid-delete
            event.ignore()
            return
        urls = [u for u in event.mimeData().urls() if u.isLocalFile()]
        if urls:
            self.open_path(urls[0].toLocalFile())  # a folder opens its first file

    def _restore_settings(self) -> None:
        geometry = self.settings.value("geometry")
        if geometry is None or not self.restoreGeometry(geometry):
            self._fit_to_screen()
        state = self.settings.value("window_state")
        # Layouts saved before LAYOUT_VERSION had a much wider metadata panel: start fresh once.
        if state is not None and self._int_setting("layout_version", 1) >= LAYOUT_VERSION:
            self.restoreState(state)
        else:
            QTimer.singleShot(0, lambda: self.resizeDocks([self.meta_panel], [META_PANEL_PX],
                                                          Qt.Orientation.Horizontal))
        self.video_view.volume_percent = self._int_setting("volume", 80)
        self.video_view.loop_btn.setChecked(self.settings.value("video_loop", False, type=bool))
        # On by default (privacy by default): a shared copy does not reveal where the photo was taken.
        self.act_strip_gps.setChecked(self.settings.value("strip_gps", True, type=bool))

    def _fit_to_screen(self) -> None:
        """First start: 1200 x 820, but never larger than 90% of the screen (small laptops, 150% scaling)."""
        screen = self.screen().availableGeometry()
        w = min(1200, int(screen.width() * 0.9))
        h = min(820, int(screen.height() * 0.9))
        self.resize(w, h)
        self.move(screen.x() + (screen.width() - w) // 2, screen.y() + (screen.height() - h) // 2)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self._deleting:  # a taskbar close during the Recycle Bin wait: delete_current closes when it is done
            event.ignore()
            self._close_pending = True
            return
        QApplication.instance().removeEventFilter(self)
        self._video_wait_timer.stop()
        if self.act_slideshow.isChecked():
            self.toggle_slideshow(False)
        if self.immersive:
            self.toggle_fullscreen(False)  # saves the normal layout, not the full-screen one
        self._leave_welcome()  # save the user's panel choice, not the welcome screen's
        self.video_view.stop()
        self.filmstrip.shutdown()
        self.welcome.cancel_previews()
        self._save_recent()
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("window_state", self.saveState())
        self.settings.setValue("layout_version", LAYOUT_VERSION)
        self.settings.setValue("volume", self.video_view.volume_percent)
        self._pool.clear()  # queued preloads and stale decodes: never start them
        self._pool.waitForDone(3000)  # only the decodes already running
        super().closeEvent(event)
