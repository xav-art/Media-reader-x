"""Tests for 1.7: theme tokens, start screen cards, strip reuse of decoded pictures, the lazy player, folder scan."""

import os
import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QElapsedTimer, QPoint, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mediareaderx import folder as fmod
from mediareaderx import sandbox, theme
from mediareaderx.folder import list_media, natural_key
from mediareaderx.main_window import MainWindow
from mediareaderx.widgets import welcome as wmod
from mediareaderx.widgets.video_view import VideoView


def wait_until(predicate, timeout_ms=20000):
    timer = QElapsedTimer()
    timer.start()
    while not predicate():
        if timer.elapsed() > timeout_ms:
            return False
        QCoreApplication.processEvents()
    return True


@pytest.fixture
def album(samples, tmp_path):
    dest = tmp_path / "album"
    shutil.copytree(samples, dest)
    return dest


@pytest.fixture
def window(qapp):
    w = MainWindow()
    w.show()
    yield w
    w.close()
    theme.apply_theme("system")


def _shown(w):
    return w.stack.currentIndex() == w.PAGE_IMAGE and w._current_image is not None


# -- theme -------------------------------------------------------------------------------
def _contrast(a: str, b: str) -> float:
    def lum(h):
        parts = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        parts = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    hi, lo = sorted((lum(a), lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


@pytest.mark.parametrize("t", [theme.DARK, theme.LIGHT], ids=["dark", "light"])
def test_tokens_meet_wcag_aa(t):
    for surface in (t.canvas, t.base, t.surface, t.raised):
        assert _contrast(t.text, surface) >= 4.5 and _contrast(t.muted, surface) >= 4.5
        assert _contrast(t.ring, surface) >= 3  # focus, selection, slider
        assert _contrast(t.outline, surface) >= 3  # edges of controls
    assert _contrast(theme.INK, theme.CORAL) >= 4.5  # the primary button


def test_live_theme_switch_reaches_every_part(window, album):
    window.open_path(album / "sample.png")
    for name, t in (("dark", theme.DARK), ("light", theme.LIGHT), ("dark", theme.DARK)):
        window.set_theme(name)
        assert theme.tokens() is t
        assert t.canvas in window.filmstrip.list.styleSheet()  # 1.6: the strip kept the old colours
        assert t.surface in QApplication.instance().styleSheet()
        img = window.video_view.play_btn.icon().pixmap(48, 48).toImage()
        solid = [img.pixelColor(x, y) for x in range(48) for y in range(48) if img.pixelColor(x, y).alpha() > 200]
        assert solid and _contrast(solid[0].name(), t.surface) >= 4.5  # 1.6: black play icon on the dark bar


def test_a_windows_contrast_theme_keeps_its_colours(qapp, monkeypatch):
    monkeypatch.setattr(theme, "high_contrast", lambda: True)
    theme.apply_theme("dark")
    assert qapp.styleSheet() == "" and theme.tokens() not in (theme.DARK, theme.LIGHT)
    assert qapp.palette().resolveMask() == QPalette().resolveMask()  # nothing of ours set over Windows' colours
    monkeypatch.undo()
    theme.apply_theme("system")
    assert qapp.styleSheet()


# -- start screen cards -------------------------------------------------------------------
def test_cards_load_pictures_from_helpers_and_clear_with_the_list(window, album):
    window._add_recent(album / "h264.mp4")
    window._add_recent(album / "sample.heic")
    window._show_welcome()
    assert [c.path for c in window.welcome.recent_buttons] == [str(album / "sample.heic"), str(album / "h264.mp4")]
    sandbox.start()
    assert wait_until(lambda: len(window.welcome._pictures) == 2, 40000)
    window._clear_recent()
    assert not window.welcome.recent_buttons and not window.welcome._pictures
    assert not window.welcome.recent_title.isVisible()


def test_a_preview_that_ends_after_the_list_is_cleared_is_dropped(window, album):
    path = str(album / "sample.png")
    window.welcome.set_recent([path])
    window._clear_recent()
    img = QImage(8, 8, QImage.Format.Format_RGB32)
    img.fill(QColor("red"))
    window.welcome._on_preview(path, img, 0)
    assert not window.welcome._pictures


@pytest.mark.parametrize("state", ["fallback", "off", "failed"])
def test_cards_never_decode_in_the_app(window, album, monkeypatch, state):
    import mediareaderx.thumbnails as th

    monkeypatch.setattr(sandbox._pool, "state", state)
    monkeypatch.setattr(sandbox._pool, "failed_at", float("inf"))
    monkeypatch.setattr(th, "make_thumbnail", lambda *a, **k: pytest.fail("decoded in the app's process"))
    calls = []
    monkeypatch.setattr(window.welcome, "load_previews", lambda: calls.append(1))
    window._add_recent(album / "sample.png")
    window._show_welcome()
    assert not calls
    assert sandbox.preview(album / "sample.png") == (None, 0)
    assert sandbox.preview(album / "h264.mp4") == (None, 0)


def test_cloud_only_files_are_not_read(tmp_path, monkeypatch):
    path = tmp_path / "a.jpg"
    path.write_bytes(b"x")
    assert wmod.is_on_this_pc(str(path))

    class Stat:
        st_file_attributes = 0x400000

    monkeypatch.setattr(wmod.os, "stat", lambda p: Stat())
    assert not wmod.is_on_this_pc(str(path))


def test_opening_a_file_stops_the_card_queue(window, album):
    window.welcome._queue.extend(["x", "y"])
    window.open_path(album / "sample.png")
    assert not window.welcome._queue


def test_space_and_enter_press_the_focused_card(window, album):
    window._add_recent(album / "sample.png")
    window._show_welcome()
    window.activateWindow()
    assert wait_until(lambda: window.welcome.recent_buttons[0].isVisible())
    window.welcome.recent_buttons[0].setFocus()
    window._on_space()
    assert window.current == album / "sample.png"
    window._show_welcome()
    assert wait_until(lambda: window.welcome.recent_buttons[0].isVisible())
    window.welcome.recent_buttons[0].setFocus()
    assert window._press_focused_button()


def test_card_shows_an_ampersand(qapp):
    card = wmod.RecentCard(r"C:\x\a&b.jpg")
    assert card.text() == "a&&b.jpg" and card.folder.text() == "x"  # the folder tells two IMG_0001.jpg apart


# -- the strip reuses what the viewer decoded -------------------------------------------------
def test_strip_does_not_decode_what_the_viewer_decodes(window, album, monkeypatch):
    from mediareaderx.widgets import filmstrip as smod

    asked = []
    real = smod.make_thumbnail
    monkeypatch.setattr(smod, "make_thumbnail", lambda p: asked.append(Path(p).name) or real(p))
    window.open_path(album / "sample.heic")
    assert wait_until(lambda: str(album / "sample.heic") in window.filmstrip._cache)
    assert _shown(window) and "sample.heic" not in asked


def test_strip_makes_its_own_thumbnails_after_a_decode_error(window, album, monkeypatch):
    import mediareaderx.window_loading as mw

    monkeypatch.setattr(mw, "decode", lambda *a: (_ for _ in ()).throw(mw.DecodeError("damaged")))
    window.open_path(album / "sample.heic")
    assert wait_until(lambda: window.stack.currentIndex() == window.PAGE_MESSAGE)
    assert not window.filmstrip._expected
    assert wait_until(lambda: str(album / "sample.heic") in window.filmstrip._cache)


def test_every_visible_tile_gets_a_picture(window, album):
    window.open_path(album / "sample.avif")
    strip = window.filmstrip
    stills = [str(p) for p in list_media(album) if p.suffix.lower() in (".heic", ".avif", ".jxl", ".png")]
    assert wait_until(lambda: all(p in strip._cache for p in stills), 40000)


# -- the lazy player ---------------------------------------------------------------------------
def test_photos_never_make_a_player(window, album):
    window.open_path(album / "sample.png")
    assert wait_until(lambda: _shown(window))
    window.toggle_fullscreen(True)
    window.toggle_fullscreen(False)
    assert window.video_view._player is None


def test_choices_made_before_the_first_video_reach_the_player(qapp):
    v = VideoView()
    v.volume_percent = 35
    v.mute_btn.setChecked(True)
    v.loop_btn.setChecked(True)
    v.set_rate(1.5)
    player = v.player
    assert abs(v.audio.volume() - 0.35) < 0.01 and v.audio.isMuted()
    assert player.playbackRate() == 1.5 and player.loops() == -1
    v.deleteLater()


def test_volume_survives_a_session_without_video(qapp):
    w = MainWindow()
    w.video_view.volume_percent = 25
    w.close()
    w = MainWindow()
    assert w.video_view.volume_percent == 25 and w.video_view._player is None
    w.close()


def test_a_click_on_the_seek_bar_seeks(qapp):
    v = VideoView()
    v.resize(800, 300)
    v.show()
    v.seek.setRange(0, 1000)
    moves = []
    v.seek.sliderMoved.connect(moves.append)
    QTest.mouseClick(v.seek, Qt.MouseButton.LeftButton, pos=QPoint(v.seek.width() * 3 // 4, v.seek.height() // 2))
    assert moves and abs(moves[0] - 750) < 40  # 1.6: the handle moved one page and the video stayed
    v.close()


# -- error page --------------------------------------------------------------------------------
def test_error_page_offers_what_is_possible(window, album):
    bad = album / "a_bad.jpg"
    bad.write_bytes(b"nope" * 50)
    window.open_path(bad)
    assert wait_until(lambda: window.stack.currentIndex() == window.PAGE_MESSAGE)
    page = window.message_view
    assert page.next_btn.isVisible() and page.reveal_btn.isVisible() and page.open_btn.isVisible()
    page.next_btn.click()
    assert window.current != bad
    window.open_path(album / "gone.png")
    assert not page.reveal_btn.isVisible()


# -- folder scan ----------------------------------------------------------------------------------
def test_one_unreadable_entry_does_not_empty_the_folder(tmp_path, monkeypatch):
    class Entry:
        def __init__(self, name, fail):
            self.name, self.fail = name, fail

        def is_file(self):
            if self.fail:
                raise PermissionError("denied")
            return True

    class Scan(list):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return None

    monkeypatch.setattr(fmod.os, "scandir", lambda f: Scan([Entry("a.jpg", False), Entry("b.jpg", True)]))
    assert [p.name for p in list_media(tmp_path)] == ["a.jpg"]


def test_folders_named_like_pictures_are_not_files(tmp_path):
    (tmp_path / "x.jpg").mkdir()
    (tmp_path / "y.jpg").write_bytes(b"x")
    assert [p.name for p in list_media(tmp_path)] == ["y.jpg"]


def test_superscript_digits_in_a_name(tmp_path):
    names = ["5" + chr(0xB2) + ".jpg", chr(0xB2) + "5.jpg", "10.jpg", "9.jpg"]  # int() refuses a superscript two
    assert sorted((Path(n) for n in names), key=natural_key)[0] == Path(names[0])
    assert os.path.splitext(names[0])[1] == ".jpg"


# -- recent files are saved when browsing pauses ------------------------------------------------------
def test_recent_files_are_saved_after_a_pause_and_on_close(qapp, album):
    w = MainWindow()
    w._recent_timer.setInterval(50)
    w.open_path(album / "sample.png")
    assert w._recent()[0] == str(album / "sample.png") and not w.settings.value("recent")
    assert wait_until(lambda: w.settings.value("recent"), 3000)
    w._recent_timer.setInterval(60000)
    w.open_path(album / "sample.avif")
    w.close()
    w = MainWindow()
    assert w._recent()[0] == str(album / "sample.avif")
    w.open_path(album / "sample.png")
    w._set_remember_recent(False)  # nothing that waits to be saved may come back
    w.close()
    w = MainWindow()
    assert not w._recent()
    w.close()


def test_two_running_copies_keep_each_others_recent_files(qapp, album):
    a, b = MainWindow(), MainWindow()
    a._add_recent(album / "one.png")
    b._add_recent(album / "two.png")
    a._save_recent()
    b._save_recent()
    assert [Path(p).name for p in b._recent()] == ["two.png", "one.png"]
    a._add_recent(album / "three.png")
    b._set_remember_recent(False)
    b.settings.sync()
    a._save_recent()  # the other copy turned remembering off meanwhile
    assert not a._recent()
    a.close()
    b.close()


# -- found by the judges ---------------------------------------------------------------------------------
def test_slideshow_from_a_photo_does_not_stick_on_a_looping_video(window, album, monkeypatch):
    monkeypatch.setattr(MainWindow, "slideshow_seconds", property(lambda self: 0))
    window.video_view.loop_btn.setChecked(True)
    photo = album / "IMG_0001.HEIC"
    for p in album.iterdir():
        if p.name not in ("IMG_0001.HEIC", "h264.mp4"):
            p.unlink()
    window.open_path(photo)
    assert wait_until(lambda: _shown(window))
    window.act_slideshow.trigger()
    assert window.video_view.suppress_loop
    window.open_path(album / "h264.mp4")
    assert window.video_view.player.loops() == 1
    assert wait_until(lambda: window.current == photo)
    window.toggle_slideshow(False)
    assert window.video_view.player.loops() == -1


def test_strip_tile_comes_back_for_a_photo_from_the_viewer_cache(window, album):
    path = album / "sample.heic"
    window.open_path(path)
    assert wait_until(lambda: str(path) in window.filmstrip._cache)
    window.filmstrip._cache.clear()
    window.open_path(path)  # from the viewer's cache: nothing decodes it, so nothing would offer it later
    assert str(path) in window.filmstrip._cache


def test_opening_a_missing_file_leaves_no_tile_waiting(window, album):
    window.open_path(album / "sample.avif")
    window.open_path(album / "gone.png")
    strip = window.filmstrip
    assert not strip._expected
    slow = [str(p) for p in window.nav.files if p.suffix.lower() in (".heic", ".avif", ".jxl")][:3]
    assert slow and wait_until(lambda: all(p in strip._cache for p in slow))


def test_a_file_without_a_preview_looks_different_from_one_that_loads(window, album):
    strip = window.filmstrip
    path = album / "sample.png"
    window.open_path(path)
    waiting = strip._empty_tile(str(path)).cacheKey()
    strip._cache.pop(str(path), None)
    strip._mark_failed(str(path))
    assert strip._item(str(path)).icon().cacheKey() != waiting


def test_a_video_without_a_picture_says_so_and_is_tried_again(window, album):
    strip = window.filmstrip
    path = str(album / "h264.mp4")
    window.open_path(album / "sample.png")
    waiting = strip._placeholder("MP4", True).cacheKey()
    strip._cache.pop(path, None)
    strip._on_video_failed(path)
    assert strip._item(path).icon().cacheKey() != waiting
    assert path not in strip._failed  # a busy helper is no reason to give up
    strip.refresh()
    assert wait_until(lambda: path in strip._cache) and path not in strip._no_picture


def test_start_screen_tiles_follow_the_theme_and_failures_are_not_kept(qapp, tmp_path):
    from mediareaderx.widgets.welcome import WelcomeView

    photo = tmp_path / "a.jpg"
    photo.write_bytes(b"x")
    view = WelcomeView()
    theme.apply_theme("dark")
    view.set_recent([str(photo)])
    card = view.recent_buttons[0]
    view._on_preview(str(photo), None, 0)
    assert card.failed and not view._pictures
    before = card.icon().cacheKey()
    theme.apply_theme("light")
    view.restyle()
    assert card.icon().cacheKey() != before
    theme.apply_theme("system")


def test_failed_delete_brings_the_strip_tile_back(window, album, monkeypatch):
    path = album / "sample.heic"
    window.open_path(path)
    assert wait_until(lambda: str(path) in window.filmstrip._cache)
    window.filmstrip._cache.clear()
    window.filmstrip.release(path)
    window.filmstrip.offer(str(path), QImage(8, 8, QImage.Format.Format_RGB32))
    assert str(path) not in window.filmstrip._cache  # dropped while the file moves
    window.filmstrip.end_release(path)
    window.open_path(path)
    assert str(path) in window.filmstrip._cache


def test_disabled_icons_are_quieter(qapp):
    from mediareaderx import icons

    theme.apply_theme("dark")
    icon = icons.icon("next", theme.DARK.text)

    def solid(mode):
        img = icon.pixmap(48, 48, mode).toImage()
        return next(img.pixelColor(x, y).name() for x in range(48) for y in range(48)
                    if img.pixelColor(x, y).alpha() == 255)

    assert solid(QIcon.Mode.Normal) == theme.DARK.text.lower()
    assert solid(QIcon.Mode.Disabled) == theme.DARK.disabled.lower()
    theme.apply_theme("system")


def test_the_user_can_still_size_the_metadata_columns(window, album):
    window.open_path(album / "sample.png")
    assert wait_until(lambda: _shown(window))
    tree = window.meta_panel.tree
    assert not tree.isHeaderHidden()
    tree.header().resizeSection(0, 77)  # as a drag of the divider does
    window.open_path(album / "sample.avif")
    assert wait_until(lambda: _shown(window))
    assert tree.columnWidth(0) == 77


def test_every_picture_the_stylesheet_names_exists(qapp):
    import re

    for t in (theme.DARK, theme.LIGHT):
        names = re.findall(r'url\("([^"]+)"\)', theme.stylesheet(t))
        assert len(names) >= 6 and all(Path(n).is_file() for n in names)
