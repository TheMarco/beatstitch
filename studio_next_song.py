"""Compare unused library songs against the end of the set, then audition a draft."""
from __future__ import annotations

import copy
from dataclasses import dataclass, replace
import math
from pathlib import Path

from PySide6.QtCore import Qt, QSignalBlocker
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QHBoxLayout, QHeaderView,
                              QLabel, QLineEdit, QPushButton, QSpinBox, QTableWidget,
                              QTableWidgetItem, QVBoxLayout)

import djmix
from studio_engine import Clip, layout
from studio_blend_choices import prepare_choice_comparison
from studio_blend_comparison import BlendComparison
from studio_cache import source_signature
from studio_order_dialog import OrderAudition
from studio_recommendations import _key
from studio_tempo_curve import clip_tempo_range, session_curve
from studio_transition_audio import prepare_blend
from studio_widgets import clock, display_key


@dataclass(frozen=True)
class Candidate:
    identity: str
    change: float | None
    fit: str
    shift: int = 0


def next_options(session, preferred_percent, max_shift):
    """Use the heard key, including any pitch edit, and tempo at the current end."""
    last = session.clips[-1]
    key = djmix.transpose(_key(session.tracks[last.track_id].key), last.shift)
    tempo = float(session_curve(session).bpm_at(layout(session)[-1]['end'] / djmix.SR))
    used = {clip.track_id for clip in session.clips}
    options = []
    for track in session.tracks.values():
        if track.id in used:
            continue
        source = _key(track.key)
        shift = 0
        if last.outro_percussive:
            fit, rank = 'Beats-only ending', 0
        elif not key or not source:
            fit, rank = 'Key unknown', 2
        elif relation := djmix.relationship(key, source):
            fit, rank = relation.replace('neighboring keys on the circle of fifths', 'neighboring keys').capitalize(), 0
        else:
            fit, rank = 'Possible key clash', 3
            for amount in range(1, max_shift + 1):
                for offset in (-amount, amount):
                    if djmix.relationship(key, djmix.transpose(source, offset)):
                        shift = offset
                        unit = 'semitone' if amount == 1 else 'semitones'
                        fit, rank = f'Fits with {shift:+d} {unit}', 1
                        break
                if shift:
                    break
        if track.bpm and math.isfinite(track.bpm) and 20 <= track.bpm <= 300:
            change = (tempo / track.bpm - 1) * 100
            score = (abs(change) > preferred_percent + 1e-8, rank, abs(shift), abs(change))
        else:
            score, change, fit, shift = (2, 0, 0, 0), None, 'Needs BPM', 0
        options.append((score, Candidate(track.id, change, fit, shift)))
    return tempo, [item for _, item in sorted(options, key=lambda item: item[0])]


def append_draft(session, candidate, bars, shift_key=False):
    """Find the longest valid requested overlap, preserving all previous cues and edits."""
    track = session.tracks[candidate.identity]
    offset = candidate.shift if shift_key else 0
    clip = Clip(track.id, track.cue_in, track.cue_out or track.duration,
                transpose=bool(offset), semitones=offset)
    draft = replace(session, clips=[*session.clips, clip])
    for length in range(bars, 0, -1):
        clip.blend_bars = length
        try:
            return draft, layout(draft)
        except djmix.MixError:
            if length == 1:
                raise
    raise djmix.MixError('Choose at least one bar of overlap.')


def label(value=''):
    widget = QLabel(value)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setWordWrap(True)
    return widget


class NextSongDialog(QDialog):
    def __init__(self, host):
        super().__init__(host)
        self.host, self.revision = host, host.revision
        self.draft = self.audition = self.cancel = None
        self.busy = self.closing = False
        self.heard_sources = None
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle('Choose the next song')
        self.setProperty('helpTopic', 'planning')
        self.help_window = None
        session = host.session
        clip = session.clips[-1]
        track = session.tracks[clip.track_id]
        key = display_key(djmix.transpose(_key(track.key), clip.shift)) or 'Key unknown'
        self.limit = host.mix_review.tempo_limit.value()
        tempo, self.options = next_options(session, self.limit, host.mix_review.pitch_limit.value())
        self.resize(860, 310 + 30 * min(10, max(3, len(self.options))))
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 18)
        box.setSpacing(10)
        header = label(f'After {track.name}')
        header.setProperty('role', 'title')
        box.addWidget(header)
        box.addWidget(label(f'{key}  ·  {tempo:g} BPM at the end of the mix. '
                            f'Songs within {self.limit:g}% of that tempo come first, then closer key matches.'))
        self.search = QLineEdit()
        self.search.setPlaceholderText('Search unused songs by name or key')
        self.search.setAccessibleName('Search unused library songs')
        self.search.setClearButtonEnabled(True)
        box.addWidget(self.search)
        self.table = QTableWidget(len(self.options), 5)
        self.table.setHorizontalHeaderLabels(['Song', 'BPM', 'Speed to match', 'Source key', 'Key fit'])
        self.table.setAccessibleName('Next song suggestions')
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.setToolTip('Speed compares each song with the current ending tempo. '
                              'Key matches use the key you hear. Listen to check estimates.')
        for row, option in enumerate(self.options):
            song = session.tracks[option.identity]
            change = option.change
            speed = '—' if change is None else ('Unchanged' if abs(change) < .05 else f'{change:+.1f}%')
            if change is not None and abs(change) > self.limit + 1e-8:
                speed += '  ⚠'
            values = (song.name, f'{song.bpm:g}' if change is not None else '—', speed,
                      display_key(song.key) or 'Unknown', option.fit)
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setToolTip(value if column != 2 else f'Change to reach {tempo:g} BPM. Your preference is ±{self.limit:g}%.')
                self.table.setItem(row, column, item)
        for column in range(1, 5):
            self.table.resizeColumnToContents(column)
        box.addWidget(self.table, 1)
        controls = QHBoxLayout()
        controls.addWidget(QLabel('Overlap'))
        self.bars = QSpinBox()
        self.bars.setRange(1, 32)
        self.bars.setValue(8)
        self.bars.setSuffix(' bars')
        self.bars.setAccessibleName('Requested overlap in bars')
        self.bars.setToolTip('How long both songs play together. Shorter clips may need fewer bars.')
        controls.addWidget(self.bars)
        self.pitch = QCheckBox()
        self.pitch.setToolTip('Shift the whole incoming song by this many semitones. Minor stays minor and major stays major.')
        controls.addWidget(self.pitch)
        controls.addStretch()
        box.addLayout(controls)
        self.details, self.status = label(), label()
        box.addWidget(self.details)
        box.addWidget(self.status)
        actions = QHBoxLayout()
        self.listen = QPushButton('Listen to blend')
        self.listen.setToolTip('Hear the transition with these settings before adding the song.')
        self.listen.clicked.connect(lambda: self.preview())
        self.compare = QPushButton('Compare keys A/B')
        self.compare.setToolTip('Switch instantly between original pitch and the suggested shift while the blend plays.')
        self.compare.clicked.connect(lambda: self.preview(compare=True))
        self.add = QPushButton('Add to end')
        self.add.setProperty('role', 'primary')
        self.add.clicked.connect(self.commit)
        self.add.setToolTip('Append this song with the displayed overlap and pitch. Undo removes it in one step.')
        self.back = QPushButton('Cancel')
        self.back.clicked.connect(self.reject)
        actions.addWidget(self.listen)
        actions.addWidget(self.compare)
        actions.addStretch()
        help_button = QPushButton('Help')
        help_button.setToolTip('Learn how key matching, overlap and A/B listening work. F1 opens the same guide.')
        help_button.clicked.connect(self.show_help)
        self.help_shortcut = QShortcut(QKeySequence('F1'), self)
        self.help_shortcut.activated.connect(self.show_help)
        actions.addWidget(help_button)
        actions.addWidget(self.back)
        actions.addWidget(self.add)
        box.addLayout(actions)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)
        self.search.textChanged.connect(self.filter)
        self.table.currentCellChanged.connect(self.select)
        self.table.cellDoubleClicked.connect(lambda *_: self.preview())
        self.pitch.toggled.connect(self.refresh)
        self.bars.valueChanged.connect(self.refresh)
        self.filter()

    def show_help(self):
        from studio_help import HelpDialog
        if self.help_window is None:
            self.help_window = HelpDialog(self)
        self.help_window.open_topic('planning')
        self.help_window.show()
        self.help_window.raise_()

    def filter(self, *_):
        query = self.search.text().casefold().strip()
        first = -1
        for row in range(len(self.options)):
            visible = any(query in self.table.item(row, i).text().casefold() for i in (0, 3))
            self.table.setRowHidden(row, not visible)
            if visible and first < 0:
                first = row
        row = self.table.currentRow()
        if row < 0 or self.table.isRowHidden(row):
            self.table.setCurrentCell(first, 0)
            if first < 0:
                self.select()

    def select(self, *_):
        if self.table.currentRow() == getattr(self, '_last_row', None):
            return
        self._last_row = self.table.currentRow()
        self.heard_sources = None
        with QSignalBlocker(self.pitch):
            self.pitch.setChecked(False)
        self.refresh()

    def refresh(self, *_):
        previous = self.draft
        self.draft = None
        self.listen.setEnabled(False)
        self.compare.hide()
        self.add.setEnabled(False)
        self.pitch.hide()
        self.details.clear()
        row = self.table.currentRow()
        if row < 0 or self.table.isRowHidden(row):
            self.status.setText('No matching unused songs. Try a shorter search.')
            return
        item = self.options[row]
        session = self.host.session
        track = session.tracks[item.identity]
        if item.change is None:
            self.status.setText('Analyze this song in the library or enter its BPM in Mix guide first.')
            return
        if not Path(track.path).is_file():
            self.status.setText('Source file missing. Reconnect this song in the library first.')
            return
        if item.shift:
            target = display_key(djmix.transpose(_key(track.key), item.shift))
            self.pitch.setText(f'Match key · {display_key(track.key)} → {target} ({item.shift:+d} st)')
            self.pitch.show()
        try:
            draft, positions = append_draft(session, item, self.bars.value(), self.pitch.isChecked())
        except djmix.MixError as error:
            self.status.setText(str(error))
            return
        if previous and previous.clips[-1].track_id == track.id:
            draft.clips[-1].id = previous.clips[-1].id
        self.draft = draft
        curve = session_curve(draft)
        start, end = curve.output_span(positions[-1]['start'], positions[-2]['end'])
        seconds = (end - start) / djmix.SR
        bars = draft.clips[-1].blend_bars
        low, high = clip_tempo_range(draft, -1, positions)
        tempo = f'{low:g}' if low == high else f'{low:.1f}–{high:.1f}'
        length = clock(curve.to_output(positions[-1]['end'] / djmix.SR))
        key = display_key(djmix.transpose(_key(track.key), draft.clips[-1].shift)) or 'Unknown key'
        self.details.setText(f'{bars} {"bar" if bars == 1 else "bars"} together ({seconds:.1f} s)  ·  '
                             f'{tempo} BPM  ·  {key}  ·  Mix length {length}')
        notes = []
        if bars < self.bars.value():
            notes.append(f'Overlap shortened to {bars} to fit the available audio.')
        if max(abs(bpm / track.bpm - 1) * 100 for bpm in (low, high)) > self.limit + 1e-8:
            notes.append(f'Speed change exceeds your {self.limit:g}% preference. Listen for distortion.')
        if item.shift and not self.pitch.isChecked():
            notes.append('Original pitch kept. Try Match key if you hear clashing notes.')
        elif item.fit in ('Key unknown', 'Possible key clash'):
            notes.append('Check the melodies by ear or try a shorter overlap.')
        self.status.setText(' '.join(notes) or 'Listen first or add now. You can undo the addition.')
        self.listen.setEnabled(True)
        self.compare.setVisible(bool(item.shift))
        self.add.setEnabled(True)

    def source_state(self):
        return [source_signature(self.draft.tracks[c.track_id].path) for c in self.draft.clips[-2:]]

    def ready(self):
        if self.busy or self.draft is None:
            return False
        if self.host.revision != self.revision:
            self.status.setText('Your mix changed. Close this window and choose again.')
            return False
        try:
            sources = self.source_state()
        except OSError:
            self.status.setText('One of the two files is unavailable. Reconnect it in the library first.')
            return False
        if self.heard_sources and self.heard_sources != sources:
            self.status.setText('A source changed since the preview. Close this window and check the source before adding it.')
            return False
        return sources

    def set_busy(self, busy):
        self.busy = busy
        for widget in (self.search, self.table, self.pitch, self.bars, self.listen, self.compare, self.add):
            widget.setEnabled(not busy)
        self.back.setText('Stop and close' if busy else 'Cancel')

    def preview(self, *, compare=False):
        sources = self.ready()
        if not sources:
            return
        # The two-song audition is pre-master, just like the blend editor.
        included = {clip.track_id for clip in self.draft.clips}
        snapshot = copy.deepcopy(replace(self.draft, mastering_enabled=False,
                                         tracks={k: self.draft.tracks[k] for k in included}))
        index = len(snapshot.clips) - 1
        if compare:
            option = self.options[self.table.currentRow()]
            if not option.shift:
                return
            clip = snapshot.clips[-1]
            original = replace(clip, transpose=False, semitones=0)
            shifted = replace(clip, transpose=True, semitones=option.shift)
            snapshot.clips[-1] = original
            alternative = replace(snapshot, clips=[*snapshot.clips[:-1], shifted])
            source = _key(snapshot.tracks[clip.track_id].key)
            labels = (f'A · Original · {display_key(source)}',
                      f'B · {display_key(djmix.transpose(source, option.shift))} ({option.shift:+d} st)')
        cache = self.host.data / 'audio-cache'
        self.set_busy(True)

        def work(progress, emit):
            if compare:
                return prepare_choice_comparison(snapshot, index, shifted, cache, progress)
            return prepare_blend(snapshot, index, cache, progress)

        def choose_pitch(chosen):
            if not self.ready():
                return False
            self.pitch.setChecked(chosen.transpose)
            return True

        def finished(report):
            self.set_busy(False)
            if self.closing:
                super(NextSongDialog, self).reject()
                return
            try:
                if sources != self.source_state() or self.revision != self.host.revision:
                    self.status.setText('The source or mix changed during preparation. Close this window and choose again.')
                    return
                self.heard_sources = sources
                self.status.setText('Preview ready. Add this version or try another setting.')
                if compare:
                    self.audition = BlendComparison(snapshot, alternative, index, self.host.bands, report,
                                                    self.host.output_preference, self.host.volume.value() / 100,
                                                    choose_pitch, self, pitch_choices=labels)
                else:
                    self.audition = OrderAudition(snapshot, index, self.host.bands, report,
                                                  self.host.output_preference, self.host.volume.value() / 100, self)
                self.audition.finished.connect(lambda _: setattr(self, 'audition', None))
                self.audition.open()
                self.audition.player.play()
            except Exception as error:
                self.failed(str(error))

        self.cancel = self.host.job(work, finished, rendering=True, cancellable=True,
                                    failed_callback=self.failed, progress_callback=self.status.setText,
                                    title='Comparing two keys' if compare else 'Preparing the next blend',
                                    reason='These previews play before final mastering. Your arrangement stays unchanged.')

    def failed(self, message):
        self.set_busy(False)
        if self.closing:
            super().reject()
        else:
            self.status.setText(message)

    def commit(self):
        if not self.ready():
            return
        clip = self.draft.clips[-1]
        host = self.host
        if host.edit(lambda: host.session.clips.append(clip), action='Add ' + host.session.tracks[clip.track_id].name):
            host.selected_id = clip.id
            host.refresh()
            host.timeline.fit()
            host.load_bands()
            self.accept()

    def reject(self):
        if self.busy:
            self.closing = True
            if self.cancel is not None:
                self.cancel.set()
        else:
            super().reject()
