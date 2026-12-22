"""Main window part: menus, toolbar, shortcuts, the recent files menu and the Help pages."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
from PySide6.QtWidgets import QAbstractButton, QMessageBox

from mediareaderx import APP_NAME, __version__, sandbox, ui_text
from mediareaderx.config import log_dir
from mediareaderx.formats import IMAGE_EXTS, RAW_EXTS, SVG_EXTS, VIDEO_EXTS, MediaKind, kind_of
from mediareaderx.theme import THEMES
from mediareaderx.window_presentation import SLIDESHOW_SECONDS

MAX_RECENT = 10
_SANDBOX_TEXT = {"on": "on (decoders run in locked-down helper processes)",
                 "fallback": "not available on this PC", "failed": "could not start (files do not open)",
                 "off": "off", "new": "starting"}


def _printable(path: Path) -> bool:
    return kind_of(path) not in (None, MediaKind.VIDEO)


def _newest_first(paths: list[str]) -> list[str]:
    """The first ``MAX_RECENT`` different paths, in the order given."""
    kept: dict[str, str] = {}
    for path in paths:
        kept.setdefault(path.casefold(), path)
    return list(kept.values())[:MAX_RECENT]


class ActionsMixin:
    def _action(self, text: str, slot, shortcuts=(), checkable=False, icon_name: str | None = None) -> QAction:
        act = QAction(text, self)
        act.setShortcuts([QKeySequence(s) for s in shortcuts])
        act.setCheckable(checkable)
        act.triggered.connect(slot)
        self._set_tooltip(act)
        if icon_name:
            self._icon_actions[icon_name] = act
        self.addAction(act)
        return act

    @staticmethod
    def _set_tooltip(act: QAction) -> None:
        """Toolbar buttons are icon-only, so the tooltip carries the name and the key."""
        label = act.text().replace("&", "").removesuffix("...")
        key = act.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
        act.setToolTip(f"{label} ({key})" if key else label)  # static text: labels and keys from this file

    def _build_actions(self) -> None:
        a = self._action
        self.act_open = a("&Open...", self.open_dialog, [QKeySequence.StandardKey.Open], icon_name="open")
        self.act_open_folder = a("Open &folder...", self.open_folder_dialog, ["Ctrl+Shift+O"])
        self.act_slideshow = a("&Slideshow", self.toggle_slideshow, ["F5"], checkable=True)
        self.act_save = a("&Save a copy as JPG/PNG...", self.save_copy, ["Ctrl+S"])
        self.act_print = a("&Print...", self.print_dialog, [QKeySequence.StandardKey.Print])
        self.act_strip_gps = a("Remove location (GPS) when saving", lambda on: self.settings.setValue(
            "strip_gps", on), checkable=True)
        self.act_delete = a("Move to Recycle &Bin", self.delete_current, ["Del"])
        self.act_reveal = a("Show in &Explorer", self.reveal_in_explorer, ["Ctrl+Shift+E"])
        self.act_exit = a("E&xit", self.close, [QKeySequence.StandardKey.Quit])
        self.act_copy = a("&Copy picture", self.copy, [QKeySequence.StandardKey.Copy])
        self.act_copy_path = a("Copy file &path", self.copy_path, ["Ctrl+Shift+C"])
        self.act_prev = a("&Previous file", lambda: self._go(self.nav.step(-1)), ["Left", "PgUp"], icon_name="prev")
        self.act_next = a("&Next file", lambda: self._go(self.nav.step(1)), ["Right", "PgDown"], icon_name="next")
        self.act_first = a("&First file", lambda: self._go(self.nav.first()), ["Home"])
        self.act_last = a("&Last file", lambda: self._go(self.nav.last()), ["End"])
        self.act_zoom_in = a("Zoom &in", lambda: self.image_view.zoom_by(1.25), ["+", "Ctrl++", "="],
                             icon_name="zoom_in")
        self.act_zoom_out = a("Zoom &out", lambda: self.image_view.zoom_by(0.8), ["-", "Ctrl+-"],
                              icon_name="zoom_out")
        self.act_fit = a("&Fit to window", self.image_view.fit_to_window, ["F", "Ctrl+0"], icon_name="fit")
        self.act_actual = a("&Actual size (100%)", self.image_view.actual_size, ["1", "Ctrl+1"])
        self.act_rot_right = a("Rotate &right", lambda: self._rotate(90), ["R"], icon_name="rotate_right")
        self.act_rot_left = a("Rotate le&ft", lambda: self._rotate(-90), ["Shift+R"], icon_name="rotate_left")
        self.act_full = a("F&ull screen", self.toggle_fullscreen, ["F11"], checkable=True)
        self.act_live = a("Play &Live Photo", self.toggle_live_photo, ["L"], checkable=True, icon_name="live")
        self.act_loop = a("&Loop video", self.video_view.loop_btn.toggle, ["Ctrl+L"])
        self.act_slower = a("&Slower", lambda: self.video_view.change_speed(-1), ["["])
        self.act_faster = a("F&aster", lambda: self.video_view.change_speed(1), ["]"])
        self.act_meta = self.meta_panel.toggleViewAction()
        self.act_meta.setText("&Metadata panel")
        self.act_meta.setShortcut("I")
        self._set_tooltip(self.act_meta)
        self._icon_actions["info"] = self.act_meta
        self.addAction(self.act_meta)
        self.act_strip = self.filmstrip.toggleViewAction()
        self.act_strip.setText("&Thumbnail strip")
        self.act_strip.setShortcut("T")
        self._set_tooltip(self.act_strip)
        self._icon_actions["strip"] = self.act_strip
        self.addAction(self.act_strip)

        bar = self.menuBar()
        file_menu = bar.addMenu("&File")
        file_menu.addActions([self.act_open, self.act_open_folder])
        self.recent_menu = file_menu.addMenu("Open &recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        file_menu.addSeparator()
        file_menu.addActions([self.act_save, self.act_strip_gps])
        file_menu.addAction(self.act_print)
        file_menu.addSeparator()
        file_menu.addActions([self.act_delete, self.act_reveal])
        file_menu.addSeparator()
        file_menu.addAction(self.act_exit)
        edit = bar.addMenu("&Edit")
        edit.addActions([self.act_copy, self.act_copy_path])
        view = bar.addMenu("&View")
        view.addActions([self.act_prev, self.act_next, self.act_first, self.act_last])
        view.addSeparator()
        view.addActions([self.act_zoom_in, self.act_zoom_out, self.act_fit, self.act_actual,
                         self.act_rot_left, self.act_rot_right])
        view.addSeparator()
        view.addActions([self.act_live, self.act_meta, self.act_strip, self.act_full, self.act_slideshow])
        interval_menu = view.addMenu("Slideshow &interval")
        interval_group = QActionGroup(self)
        current_interval = self.slideshow_seconds
        for seconds in SLIDESHOW_SECONDS:
            act = interval_menu.addAction(f"{seconds} seconds", lambda s=seconds: self.settings.setValue(
                "slideshow_seconds", s))
            act.setCheckable(True)
            act.setChecked(seconds == current_interval)
            interval_group.addAction(act)
        theme_menu = view.addMenu("T&heme")
        group = QActionGroup(self)
        for key, label in THEMES.items():
            act = theme_menu.addAction(label, lambda k=key: self.set_theme(k))
            act.setCheckable(True)
            act.setChecked(key == self.theme)
            group.addAction(act)
        video = bar.addMenu("&Video")
        video.addActions([self.act_slower, self.act_faster, self.act_loop])
        help_menu = bar.addMenu("&Help")
        help_menu.addAction("&Keyboard shortcuts", self.show_shortcuts)
        help_menu.addAction("Supported &formats", self.show_formats)
        help_menu.addAction("Open &log folder", lambda: os.startfile(log_dir()))
        help_menu.addAction(f"&About {APP_NAME}", self.show_about)

        tb = self.addToolBar("Main")
        tb.setObjectName("MainToolbar")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        tb.setIconSize(QSize(20, 20))
        tb.addActions([self.act_open, self.act_prev, self.act_next])
        self._image_tools_line = tb.addSeparator()
        tb.addActions([self.act_zoom_out, self.act_zoom_in, self.act_fit, self.act_rot_left, self.act_rot_right])
        tb.addSeparator()
        tb.addActions([self.act_live, self.act_meta, self.act_strip])

        # Space plays/pauses a video, or moves to the next photo.
        QShortcut(QKeySequence("Space"), self, self._on_space)
        for key in ("Return", "Enter"):
            QShortcut(QKeySequence(key), self, self._press_focused_button)
        for keys, fn in ((("K",), self.video_view.toggle_play),
                         (("Shift+Right",), lambda: self.video_view.step(5000)),
                         (("Shift+Left",), lambda: self.video_view.step(-5000)),
                         (("M",), self.video_view.toggle_mute)):
            for key in keys:
                QShortcut(QKeySequence(key), self, lambda f=fn: self._if_video(f))
        QShortcut(QKeySequence("Escape"), self, self._on_escape)
        self._apply_icons()
        self._sync_actions()

    def _if_video(self, fn) -> None:
        if self.stack.currentIndex() == self.PAGE_VIDEO:
            fn()

    def _press_focused_button(self) -> bool:
        """Space and Enter press the focused button on the start screen and the message page."""
        focus = self.focusWidget()
        if self.stack.currentIndex() not in (self.PAGE_WELCOME, self.PAGE_MESSAGE) or not isinstance(
                focus, QAbstractButton) or not self.stack.isAncestorOf(focus):
            return False
        focus.click()
        return True

    def _on_space(self) -> None:
        if self._press_focused_button():
            return
        if self.stack.currentIndex() == self.PAGE_VIDEO:
            self.video_view.toggle_play()
        else:
            self._go(self.nav.step(1))

    def _sync_actions(self) -> None:
        page = self.stack.currentIndex()
        is_image = page == self.PAGE_IMAGE and self._current_image is not None
        is_video = page == self.PAGE_VIDEO
        for act in (self.act_zoom_in, self.act_zoom_out, self.act_fit, self.act_actual,
                    self.act_rot_left, self.act_rot_right):
            act.setEnabled(is_image)
            act.setVisible(is_image)  # image-only tools leave the toolbar for video
        self._image_tools_line.setVisible(is_image)
        self.act_save.setEnabled(is_image)
        self.act_print.setEnabled(any(_printable(p) for p in self.nav.files))
        for act in (self.act_loop, self.act_slower, self.act_faster):
            act.setEnabled(is_video)
        self.act_copy.setEnabled(is_image or (self.current is not None and self.current.is_file()))
        has_file = self.current is not None
        for act in (self.act_reveal, self.act_copy_path, self.act_delete):
            act.setEnabled(has_file)
        self.act_prev.setEnabled(self.nav.index > 0)
        self.act_next.setEnabled(0 <= self.nav.index < len(self.nav.files) - 1)
        self.act_first.setEnabled(self.act_prev.isEnabled())
        self.act_last.setEnabled(self.act_next.isEnabled())
        self.act_live.setEnabled(self.companion is not None)
        self.act_live.setVisible(self.companion is not None)

    def _recent(self) -> list[str]:
        value = self.settings.value("recent", [])
        saved = [value] if isinstance(value, str) else list(value or [])
        return _newest_first([*self._recent_unsaved, *saved])

    def _remember_recent(self) -> bool:
        return self.settings.value("remember_recent", True, type=bool)

    def _set_remember_recent(self, on: bool) -> None:
        """Off: forget the recent files and the last folder now, and store no paths from here on."""
        self.settings.setValue("remember_recent", on)
        if not on:
            self._clear_recent()
            self.settings.remove("last_dir")

    def _clear_recent(self) -> None:
        self._recent_timer.stop()
        self._recent_unsaved = []
        self.settings.setValue("recent", [])
        self.welcome.set_recent([])  # the cards and their pictures go too

    def _add_recent(self, path: Path) -> None:
        if not self._remember_recent():
            return
        # Saved when browsing pauses: writing settings.ini took 23 ms of every step (measured, 1.7).
        self._recent_unsaved = _newest_first([str(path), *self._recent_unsaved])
        if not self._recent_timer.isActive():
            self._recent_timer.start()

    def _save_recent(self) -> None:
        """Add the new files to the list on disk, which another running copy of the app may have changed."""
        self._recent_timer.stop()
        if not self._recent_unsaved:
            return
        self.settings.sync()
        if self._remember_recent():
            self.settings.setValue("recent", self._recent())
        self._recent_unsaved = []

    def _fill_recent_menu(self) -> None:
        self.recent_menu.clear()
        items = self._recent()
        for i, item in enumerate(items, 1):
            act = self.recent_menu.addAction(f"&{i % 10}  {Path(item).name}", lambda p=item: self.open_path(p))
            act.setToolTip(ui_text.tooltip(item))
            act.setStatusTip(item)
        if not items:
            self.recent_menu.addAction("No recent files").setEnabled(False)
        else:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction("Clear list", self._clear_recent)
        remember = self.recent_menu.addAction("Remember recent files and folders", self._set_remember_recent)
        remember.setCheckable(True)
        remember.setChecked(self._remember_recent())

    def show_shortcuts(self) -> None:
        QMessageBox.information(self, "Keyboard shortcuts", (
            "Ctrl+O   Open a file      Ctrl+Shift+O   Open a folder\n"
            "Left / Right, PgUp / PgDn   Previous / next file\n"
            "Home / End   First / last file in the folder\n"
            "Space   Next photo, or play/pause a video\n"
            "+ / -, mouse wheel   Zoom      F   Fit      1   Actual size\n"
            "R / Shift+R   Rotate right / left (the file is not changed)\n"
            "Ctrl+C   Copy picture      Ctrl+Shift+C   Copy file path\n"
            "Ctrl+S   Save a copy as JPG/PNG      Ctrl+P   Print (several pictures on one A4 page)\n"
            "Ctrl+click / Shift+click a thumbnail   Select several pictures to print\n"
            "Del   Move to Recycle Bin\n"
            "I   Metadata panel      T   Thumbnail strip\n"
            "F11   Full screen      F5   Slideshow      Esc   Leave full screen or slideshow\n"
            "L   Play Live Photo\n"
            "Shift+Left / Right   Back / forward 5 s      [ / ]   Slower / faster\n"
            "Ctrl+L   Loop video      M   Mute"))

    def show_formats(self) -> None:
        def join(exts):
            return ", ".join(e.lstrip(".").upper() for e in sorted(exts))

        QMessageBox.information(self, "Supported formats", ui_text.box_text(
            f"Images: {join(IMAGE_EXTS)}\n\nVector: {join(SVG_EXTS)}\n\n"
            f"Camera RAW: {join(RAW_EXTS)}\n\nVideo: {join(VIDEO_EXTS)}\n"
            "(H.265/HEVC, H.264, VP9, AV1, MPEG-4 and other common formats)"))

    def show_about(self) -> None:
        QMessageBox.about(self, f"About {APP_NAME}", (
            f"<b>{APP_NAME}</b> {__version__}<br><br>"
            "Offline viewer for HEIC, AVIF, JPEG XL, camera RAW and modern video.<br>"
            "No telemetry. Files never leave this computer.<br>"
            f"Protected decoding: {_SANDBOX_TEXT.get(sandbox.state(), 'starting')}.<br><br>"
            "Built with Qt (LGPL), Pillow, libheif, libjxl, LibRaw and FFmpeg.<br>"
            "See THIRD_PARTY_NOTICES.txt in the install folder.<br><br>"
            "<a href='https://github.com/xav-art/Media-reader-x'>github.com/xav-art/Media-reader-x</a>"))
