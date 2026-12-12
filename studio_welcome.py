"""The empty workspace doubles as a drop target for starting a mix."""
import json

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

import studio_theme as T
from studio_about import LogoWidget
from studio_demo import bundled_project
from studio_widgets import TRACK_MIME, TRACKS_MIME, paint_envelope, peak_columns


class DemoWaves(QWidget):
    """A two-deck illustration drawn from the bundled project's saved peaks."""
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(96)
        self.setMaximumHeight(172)
        self.setAccessibleName('Demo arrangement with two overlapping blends')
        self.setToolTip('The demo has three songs. Each overlap fades one song out as the next one comes in.')
        try:
            data = json.loads(bundled_project().read_text(encoding='utf-8'))
            self.songs = [data['tracks'][clip['track_id']] for clip in data['clips']]
        except (OSError, KeyError, ValueError):
            self.songs = []

    def paintEvent(self, event):
        if len(self.songs) != 3:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        for i, song in enumerate(self.songs):
            rect = QRectF(i * .30 * w, (i % 2) * .51 * h, .40 * w, .49 * h)
            color = (T.CLIP_COLORS[5], T.CLIP_COLORS[7], T.ACCENT)[i]
            p.fillRect(rect, T.color(color, .12))
            p.fillRect(QRectF(rect.left(), rect.top(), rect.width(), 2), QColor(color))
            wave = rect.adjusted(1, 18, -1, -2)
            paint_envelope(p, wave, peak_columns(song['waveform'], 0, 1, int(wave.width())), color)
            p.setFont(T.font(12))
            p.setPen(QColor(color))
            p.drawText(rect.adjusted(7, 3, -4, 0), Qt.AlignmentFlag.AlignLeft, song['name'])
        p.setPen(QPen(T.color(T.TEXT, .55), 1, Qt.PenStyle.DashLine))
        for fraction in (.35, .65):
            p.drawLine(round(w * fraction), 0, round(w * fraction), h)


class Welcome(QFrame):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setObjectName('welcome')
        self.setAcceptDrops(True)
        self.setProperty('helpTopic', 'first-mix')
        self.setStyleSheet('QFrame#welcome {background: #101114; border: 2px solid transparent; border-radius: 8px;}'
                           'QPushButton[welcomeAction="true"] {min-height: 27px; min-width: 127px; font-size: 14px;}'
                           f'QFrame#welcome[dragging="true"] {{border-color: {T.ACCENT};}}')
        outer = QHBoxLayout(self)
        content = QWidget()
        content.setMaximumWidth(740)
        outer.addWidget(content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 16, 24, 16)
        layout.setSpacing(14)
        center = Qt.AlignmentFlag.AlignHCenter
        layout.addStretch(2)
        logo = LogoWidget()
        logo.setFixedSize(286, 95)
        logo.setAccessibleName('BeatStitch')
        layout.addWidget(logo, 0, center)
        self.title = QLabel()
        self.title.setStyleSheet('font-size: 27px; font-weight: 600')
        layout.addWidget(self.title, 0, center)
        self.description = QLabel()
        self.description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.description.setWordWrap(True)
        self.description.setStyleSheet(f'color: {T.TEXT_2}; font-size: 15px')
        layout.addWidget(self.description)
        self.waves = DemoWaves()
        layout.addWidget(self.waves, 3)
        actions = QHBoxLayout()
        actions.addStretch()

        def action(row, name, callback, tip, role='ghost'):
            control = QPushButton(name)
            control.setProperty('welcomeAction', row is actions)
            control.setProperty('role', role)
            control.setMinimumHeight(38 if row is actions else 30)
            control.setToolTip(tip)
            control.setAccessibleDescription(tip)
            control.setCursor(Qt.CursorShape.PointingHandCursor)
            control.clicked.connect(lambda: callback())
            row.addWidget(control)
            return control

        self.start = action(actions, 'Make a mix…', host.start_mix_guide,
                            'Pick songs, review tempo and order, then hear a draft before you decide.', 'primary')
        self.demo = action(actions, 'Try the 3-song demo', host.open_demo,
                           'Open three editable practice songs. Your previous work stays in Projects and recovery.', 'normal')
        self.demo.setProperty('helpTopic', 'demo')
        action(actions, 'Open project…', host.open_project, 'Open a saved BeatStitch project.', 'normal')
        actions.addStretch()
        layout.addLayout(actions)
        self.drop_note = QLabel()
        self.drop_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.drop_note.setProperty('role', 'secondary')
        layout.addWidget(self.drop_note)
        links = QHBoxLayout()
        links.addStretch()
        action(links, 'Add files…', host.import_files, 'Choose songs to import into the library.')
        action(links, 'Add folder…', host.import_folder, 'Import a music folder, including its subfolders.')
        self.downloads = action(links, 'Optional downloads…', host.show_downloads,
                                'Choose local beat, key and vocal detectors. You can start without them.')
        self.downloads.setProperty('helpTopic', 'downloads')
        action(links, 'Beginner course', lambda: host.show_help('beginner-course'), 'Learn with the offline guide.')
        links.addStretch()
        layout.addLayout(links)
        layout.addStretch(3)

    def refresh(self):
        count = len(self.host.session.tracks)
        chosen = len(self.host.library.selected_ids())
        self.title.setText('Choose your first songs' if count else 'Make your first mix')
        self.description.setText('Pick songs in the library, then let the guide suggest a tempo and order.\n'
                                 'You can hear each blend before you commit.' if count else
                                 'Start with two songs. BeatStitch matches the tempo and suggests an order.\n'
                                 'Listen to each blend and decide what to keep.')
        self.start.setText(f'Mix {chosen} selected songs…' if chosen >= 2 else 'Start Mix guide…')
        self.drop_note.setText('Or drag songs here from the library to arrange them yourself.' if count else
                              'Drop audio files or a music folder here to fill your library.')

    def hover_drop(self, active):
        self.setProperty('dragging', active)
        self.style().unpolish(self)
        self.style().polish(self)
        self.update()

    def dragEnterEvent(self, event):
        mime = event.mimeData()
        if mime.hasFormat(TRACKS_MIME) or mime.hasFormat(TRACK_MIME) or any(u.isLocalFile() for u in mime.urls()):
            self.hover_drop(True)
            event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self.hover_drop(False)

    def dropEvent(self, event):
        self.hover_drop(False)
        self.host.timeline.dropEvent(event)
