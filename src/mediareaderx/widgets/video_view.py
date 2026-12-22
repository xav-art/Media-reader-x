"""Video player built on Qt Multimedia's bundled FFmpeg backend.

The FFmpeg libraries ship inside PySide6, so HEVC and VP9 play without the
Windows Store codec extensions and without admin rights. AV1 plays only when
the GPU can decode it; ``av1check`` turns a silent AV1 failure into a message.

The control bar exists from the start. The player, its sound output and the video surface are made for the
first video only (``_ensure_player``): they are about a tenth of the start-up time, and most sessions only
show photos. That is why this module imports Qt Multimedia inside functions.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtWidgets import (QHBoxLayout, QLabel, QMenu, QSlider, QStyle, QStyleOptionSlider, QToolButton,
                               QVBoxLayout, QWidget)

from mediareaderx import icons
from mediareaderx.metadata import MetaItem, fmt_ms

if TYPE_CHECKING:
    from PySide6.QtMultimedia import QMediaPlayer

log = logging.getLogger(__name__)


SPEEDS = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
ICON_PX = 20


class SeekSlider(QSlider):
    """A click on the track jumps to that place. (Qt's own slider moves one page and tells nobody, so the
    handle moved but the video did not.)"""

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.maximum() > self.minimum():
            opt = QStyleOptionSlider()
            self.initStyleOption(opt)
            handle = self.style().subControlRect(QStyle.ComplexControl.CC_Slider, opt,
                                                 QStyle.SubControl.SC_SliderHandle, self)
            if not handle.contains(event.position().toPoint()):
                span = max(1, self.width() - handle.width())
                self.setSliderPosition(QStyle.sliderValueFromPosition(
                    self.minimum(), self.maximum(), round(event.position().x() - handle.width() / 2), span))
                self.sliderMoved.emit(self.sliderPosition())
        super().mousePressEvent(event)  # now on the handle: the drag goes on from here


class VideoView(QWidget):
    metadataReady = Signal(list)
    failed = Signal(str)
    ended = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._player: QMediaPlayer | None = None  # see _ensure_player
        self.audio = self.video = self._sink = None
        self._rate = 1.0
        self._icon_color = "#808080"
        self._force_loop = False
        self._av1_watch = False  # read by _apply_loops; the rest of the AV1 watch state is set up below

        self.play_btn = QToolButton(self)
        self.play_btn.setToolTip("Play/Pause (Space)")
        self.play_btn.setAccessibleName("Play or pause")
        self.play_btn.clicked.connect(self.toggle_play)

        self.seek = SeekSlider(Qt.Orientation.Horizontal, self)
        self.seek.setAccessibleName("Playback position")
        self.seek.sliderMoved.connect(self._user_seek)
        self.time_label = QLabel("0:00 / 0:00", self)
        self.time_label.setObjectName("videoTime")
        self.time_label.setTextFormat(Qt.TextFormat.PlainText)

        self.mute_btn = QToolButton(self)
        self.mute_btn.setCheckable(True)
        self.mute_btn.setToolTip("Mute (M)")
        self.mute_btn.setAccessibleName("Mute")
        self.mute_btn.toggled.connect(self._on_mute)
        self.volume = QSlider(Qt.Orientation.Horizontal, self)
        self.volume.setRange(0, 100)
        self.volume.setFixedWidth(100)
        self.volume.setAccessibleName("Volume")
        self.volume.valueChanged.connect(self._on_volume)
        self.volume.setValue(80)

        self.loop_btn = QToolButton(self)
        self.loop_btn.setText("Loop")
        self.loop_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.loop_btn.setCheckable(True)
        self.loop_btn.setToolTip("Repeat the video (Ctrl+L)")
        self.loop_btn.setAccessibleName("Loop")
        self.loop_btn.toggled.connect(lambda _on: self._apply_loops())

        self.speed_btn = QToolButton(self)
        self.speed_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        # The value itself ("1.5x") is the label; the menu arrow only crowds it.
        self.speed_btn.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0; }")
        self.speed_btn.setMinimumWidth(48)
        self.speed_btn.setToolTip("Playback speed ([ slower, ] faster)")
        self.speed_btn.setAccessibleName("Playback speed")
        menu = QMenu(self.speed_btn)
        for rate in SPEEDS:
            menu.addAction(f"{rate:g}x", lambda r=rate: self.set_rate(r))
        self.speed_btn.setMenu(menu)
        self.set_rate(1.0)

        self.controls = QWidget(self)  # one bar, so full screen can hide and show it as a unit
        self.controls.setObjectName("videoControls")
        self.controls.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        controls = QHBoxLayout(self.controls)
        controls.setContentsMargins(12, 8, 12, 8)
        controls.setSpacing(8)
        for btn in (self.play_btn, self.loop_btn, self.mute_btn):
            btn.setIconSize(QSize(ICON_PX, ICON_PX))
        for w in (self.play_btn, self.seek, self.time_label, self.speed_btn, self.loop_btn,
                  self.mute_btn, self.volume):
            w.setParent(self.controls)
            controls.addWidget(w)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addStretch(1)
        layout.addWidget(self.controls)
        self.suppress_loop = False  # the slideshow needs every clip to end

        # AV1 watch: armed on LoadedMedia for an AV1 track, ended by the first valid frame (see av1check).
        self._av1_watch = False
        self._av1_decided = False  # per file: stop() re-sends LoadedMedia, which must not arm the watch again
        self._av1_seeked = False  # set by _user_seek: a seek to the end before any frame is not proof
        self._av1_played = 0
        self._av1_last_pos = 0
        self._frame_slot = False
        self._tint()

    # -- the player, made for the first video ------------------------------------
    @property
    def player(self) -> QMediaPlayer:
        return self._ensure_player()

    def _ensure_player(self) -> QMediaPlayer:
        if self._player is not None:
            return self._player
        from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
        from PySide6.QtMultimediaWidgets import QVideoWidget

        player = QMediaPlayer(self)
        self.audio = QAudioOutput(self)
        player.setAudioOutput(self.audio)
        self.video = QVideoWidget(self)
        self.video.setAccessibleName("Video")
        player.setVideoOutput(self.video)
        self._sink = self.video.videoSink()
        layout = self.layout()
        layout.takeAt(0)  # the empty space held for the video
        layout.insertWidget(0, self.video, 1)
        player.durationChanged.connect(self._on_duration)
        player.positionChanged.connect(self._on_position)
        player.playbackStateChanged.connect(self._on_state)
        player.mediaStatusChanged.connect(self._on_status)
        player.errorOccurred.connect(self._on_error)
        self._player = player
        # What the user chose, or the settings restored, before the player existed.
        self.audio.setVolume(self.volume.value() / 100)
        self.audio.setMuted(self.mute_btn.isChecked())
        player.setPlaybackRate(self._rate)
        self._apply_loops()
        return player

    # -- public API --------------------------------------------------------------
    def open(self, path: str | Path, autoplay: bool = True, force_loop: bool = False) -> None:
        """Play ``path``. ``force_loop`` (Live Photos) loops regardless of the Loop button."""
        self._force_loop = force_loop
        self._disarm_av1()  # before setSource: nothing from the previous file may count
        self._av1_decided = False
        self._apply_loops()
        self.set_rate(1.0)
        self.player.setSource(QUrl.fromLocalFile(str(path)))
        if autoplay:
            self.player.play()

    def set_icon_color(self, color) -> None:
        """Re-tint the icons after a theme change."""
        self._icon_color = color
        self._tint()

    def _tint(self) -> None:
        self.play_btn.setIcon(icons.icon("pause" if self._playing() else "play", self._icon_color))
        self.mute_btn.setIcon(icons.icon("muted" if self.mute_btn.isChecked() else "volume", self._icon_color))
        self.loop_btn.setIcon(icons.icon("loop", self._icon_color))

    def _playing(self) -> bool:
        return self._player is not None and self._player.isPlaying()

    def _apply_loops(self) -> None:
        if self._player is None:
            return  # applied when it is made
        from PySide6.QtMultimedia import QMediaPlayer

        # No loop while the AV1 watch runs: a video-only clip without a decoder never moves its position and,
        # looping, never ends either, so only a single play can reach EndOfMedia and decide.
        looping = not self.suppress_loop and not self._av1_watch and (self._force_loop or self.loop_btn.isChecked())
        self.player.setLoops(QMediaPlayer.Loops.Infinite if looping else QMediaPlayer.Loops.Once)

    def set_suppress_loop(self, on: bool) -> None:
        self.suppress_loop = on
        self._apply_loops()

    @property
    def rate(self) -> float:
        return self._rate

    def set_rate(self, rate: float) -> None:
        self._rate = rate
        if self._player is not None:
            self._player.setPlaybackRate(rate)
        self.speed_btn.setText(f"{rate:g}x")

    def change_speed(self, direction: int) -> None:
        """Step to the next slower (-1) or faster (+1) preset speed."""
        current = min(range(len(SPEEDS)), key=lambda i: abs(SPEEDS[i] - self.rate))
        self.set_rate(SPEEDS[max(0, min(len(SPEEDS) - 1, current + direction))])

    def stop(self) -> None:
        if self._player is None:
            return
        self._disarm_av1()
        self._player.stop()
        self._player.setSource(QUrl())

    def toggle_play(self) -> None:
        if self._playing():
            self.player.pause()
        else:
            self.player.play()

    def step(self, ms: int) -> None:
        self._user_seek(max(0, min(self.player.duration(), self.player.position() + ms)))

    def _user_seek(self, pos: int) -> None:
        if self._av1_watch:
            self._av1_seeked = True  # a seek to the end before any frame is not proof (see _on_status)
        self.player.setPosition(pos)

    def toggle_mute(self) -> None:
        self.mute_btn.toggle()

    @property
    def volume_percent(self) -> int:
        return self.volume.value()

    @volume_percent.setter
    def volume_percent(self, value: int) -> None:
        self.volume.setValue(max(0, min(100, int(value))))

    # -- slots -------------------------------------------------------------------
    def _on_mute(self, muted: bool) -> None:
        if self.audio is not None:
            self.audio.setMuted(muted)
        self._tint()

    def _on_volume(self, value: int) -> None:
        if self.audio is not None:
            self.audio.setVolume(value / 100)

    def _on_duration(self, duration: int) -> None:
        self.seek.setRange(0, duration)
        self._on_position(self.player.position())

    def _on_position(self, pos: int) -> None:
        if not self.seek.isSliderDown():
            self.seek.setValue(pos)
        self.time_label.setText(f"{fmt_ms(pos)} / {fmt_ms(self.player.duration())}")
        if self._av1_watch:
            from mediareaderx import av1check

            # Jumps count as zero time but are not user seeks: without a decoder, a video-only clip's position
            # jumps straight to its end. Only _user_seek marks a seek.
            self._av1_played += av1check.played_step(self._av1_last_pos, pos)
            self._av1_last_pos = pos
            if av1check.no_picture(self._av1_played, self.player.duration(), ended=False):
                self._av1_failed()

    def _on_state(self, _state) -> None:
        self._tint()

    # -- AV1 watch ---------------------------------------------------------------
    def _arm_av1(self) -> None:
        if self._av1_decided:
            return
        self._av1_watch = True
        self._av1_seeked = False
        self._av1_played = 0
        self._av1_last_pos = self.player.position()
        if not self._frame_slot:
            self._sink.videoFrameChanged.connect(self._on_frame)
            self._frame_slot = True
        self._apply_loops()

    def _disarm_av1(self) -> None:
        self._av1_watch = False
        if self._frame_slot:  # no Python call per frame once the question is answered
            self._sink.videoFrameChanged.disconnect(self._on_frame)
            self._frame_slot = False

    def _on_frame(self, frame) -> None:
        # Qt sends an empty frame on stop and on a new source: only a real picture proves the decoder works.
        # A frame of the previous file can still arrive after open() (queued from the render thread). It is
        # harmless because the new file's LoadedMedia, which arms the watch, comes later: loading is asynchronous.
        if self._av1_watch and frame.isValid():
            from mediareaderx import av1check

            self._av1_decided = True
            self._disarm_av1()
            self._apply_loops()  # the decoder works: Loop and Live Photo looping apply again
            av1check.mark_available()

    def _av1_failed(self) -> None:
        from mediareaderx import av1check

        played = self._av1_played
        self._av1_decided = True  # before stop(): its LoadedMedia must not arm the watch again
        self._disarm_av1()
        av1check.mark_unavailable()
        log.warning("AV1 video showed no frame after %d ms of playing", played)
        self.player.stop()  # keeps the source; no sound behind the message
        self.failed.emit(av1check.MESSAGE)

    def _on_status(self, status) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        from mediareaderx import av1check

        if status == QMediaPlayer.MediaStatus.LoadedMedia:
            if av1check.is_av1(self.player):
                self._arm_av1()
            self.metadataReady.emit(self.metadata_items())
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            if self._av1_watch and not self._av1_seeked:
                self._av1_failed()  # instead of ended: the slideshow must not open the next file first
            else:
                self.ended.emit()
        elif status == QMediaPlayer.MediaStatus.InvalidMedia:
            self.failed.emit("This video could not be played. The file may be damaged or use an unsupported codec.")

    def _skip_sound_track(self) -> bool:
        """After an error: when the active sound track is in a format Qt does not know (Apple spatial audio, see
        videoprobe.NO_DECODER), use the next track, or play without sound. False when the sound is not the cause."""
        from PySide6.QtMultimedia import QMediaFormat, QMediaMetaData

        active, tracks = self.player.activeAudioTrack(), self.player.audioTracks()
        unknown = QMediaFormat.audioCodecName(QMediaFormat.AudioCodec.Unspecified)
        if not 0 <= active < len(tracks) or tracks[active].stringValue(QMediaMetaData.Key.AudioCodec) != unknown:
            return False
        log.info("Sound track %d cannot be decoded: skipped", active)
        self.player.setActiveAudioTrack(active + 1 if active + 1 < len(tracks) else -1)
        return True

    def _on_error(self, error, message: str) -> None:
        from PySide6.QtMultimedia import QMediaPlayer

        if error == QMediaPlayer.Error.FormatError and self._skip_sound_track():
            return
        self.failed.emit(message or "Playback failed.")

    def metadata_items(self) -> list[MetaItem]:
        from PySide6.QtMultimedia import QMediaMetaData

        K = QMediaMetaData.Key
        enum_keys = (K.FileFormat, K.VideoCodec, K.AudioCodec)
        md = self.player.metaData()
        rows = [MetaItem("Video", "Duration", fmt_ms(self.player.duration()))]

        def add(section: str, label: str, key) -> None:
            try:
                # PySide6 cannot convert enum-typed values (container, codecs)
                # through value(), so read those as Qt's display string.
                value = md.stringValue(key) if key in enum_keys else md.value(key)
            except RuntimeError:
                return
            if value in (None, "", 0) or (isinstance(value, QSize) and value.isEmpty()):
                return
            if isinstance(value, QSize):
                value = f"{value.width()} x {value.height()} px"
            elif key in (K.VideoBitRate, K.AudioBitRate):
                value = f"{int(value) / 1000:.0f} kbit/s"
            elif key == K.VideoFrameRate:
                value = f"{float(value):.2f} fps"
            elif hasattr(value, "toString"):
                value = value.toString(Qt.DateFormat.ISODate)
            rows.append(MetaItem(section, label, str(value)))

        for section, label, key in [
            ("Video", "Container", K.FileFormat), ("Video", "Resolution", K.Resolution),
            ("Video", "Video codec", K.VideoCodec), ("Video", "Frame rate", K.VideoFrameRate),
            ("Video", "Video bitrate", K.VideoBitRate), ("Video", "Orientation", K.Orientation),
            ("Video", "Audio codec", K.AudioCodec), ("Video", "Audio bitrate", K.AudioBitRate),
            ("Video", "Date", K.Date), ("Video", "Title", K.Title),
            ("Video", "Comment", K.Comment), ("Video", "Language", K.Language),
        ]:
            add(section, label, key)
        if not self.player.hasAudio():
            rows.append(MetaItem("Video", "Audio", "None"))
        return rows
