"""Transport routing checks: mix, source and transition listening must stay distinct."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch
import numpy as np

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QUrl
from PySide6.QtMultimedia import QMediaPlayer
from PySide6.QtWidgets import QApplication
from PySide6.QtTest import QSignalSpy, QTest

from desktop_app import Studio
from studio_engine import Clip, Session, Track


class Player:
    def __init__(self):
        self.url, self.pos = QUrl(), 0
        self.state = QMediaPlayer.PlaybackState.PausedState
        self.loops = QMediaPlayer.Loops.Once
        self.play_count = 0
        self.position_calls = []
        self.media_state = QMediaPlayer.MediaStatus.LoadedMedia

    def source(self): return self.url
    def setSource(self, url): self.url, self.pos = url, 0
    def position(self): return self.pos
    def setPosition(self, value): self.pos = value; self.position_calls.append(value)
    def duration(self): return 300000
    def playbackState(self): return self.state
    def mediaStatus(self): return self.media_state
    def pause(self): self.state = QMediaPlayer.PlaybackState.PausedState
    def stop(self): self.pause(); self.pos = 0
    def play(self): self.state = QMediaPlayer.PlaybackState.PlayingState; self.play_count += 1
    def setLoops(self, loops): self.loops = loops


class ListeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        # Undo can request waveform work too. These transport tests use empty
        # source fixtures and must not start unrelated decoders during teardown.
        bands = patch.object(Studio, "load_bands")
        bands.start(); self.addCleanup(bands.stop)
        self.w = Studio(self.root)
        self.addCleanup(self.close_window)
        self.real_player = self.w.player
        self.w.player = Player()
        self.w.source_audition.player = Player()
        source = self.root / "song.wav"
        source.touch()
        self.track = Track("a", str(source), "Song", 240, 128, "C minor", cue_out=240)
        self.w.session = Session(tracks={"a": self.track}, clips=[Clip("a", 0, 240) for _ in range(3)])
        self.w.selected_id = self.w.session.clips[2].id
        self.w.refresh()

    def close_window(self):
        self.real_player.stop()
        self.real_player.setSource(QUrl())
        self.w.close()
        self.assertFalse(self.w.jobs)
        self.assertFalse(self.w.band_workers)
        self.app.processEvents()  # Deliver queued layout callbacks while their widgets exist.
        self.w.deleteLater()
        # Closing a QWidget hides it; it does not destroy its QMediaPlayer.
        # Dispose the native decoder before TemporaryDirectory removes the WAV.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def record(self, kind="mix", index=None, start=0, duration=300):
        path = self.root / f"{kind}-{index}.wav"
        path.touch()
        result = dict(path=str(path), revision=self.w.revision, kind=kind, transition=index,
                      start=start, duration=duration, title=kind)
        self.w.rendered_assets[(kind, index)] = result
        return result

    def test_seek_outside_playing_blend_never_starts_a_full_render(self):
        w = self.w
        w.activate_audio(self.record('transition', index=2, start=420, duration=40), 430, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        with patch.object(w, 'start_render') as render, patch.object(w, 'render_full') as full:
            w.seek_timeline(75)
            render.assert_not_called(); full.assert_not_called()
        self.assertEqual(w.mix_cursor, 75)
        self.assertTrue(w.player.source().isEmpty())
        self.assertIsNone(w.pending_playback)
        self.assertIn('Press Play mix', w.status.text_full())

    def test_seek_inside_prepared_blend_reuses_it_and_preserves_playing_state(self):
        w = self.w
        w.activate_audio(self.record('transition', index=2, start=420, duration=40), 425, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        w.refresh_prepared_audio(); start, end = w.audio_span
        target = (start + end) / 2
        with patch.object(w, 'start_render') as render, patch.object(w, 'render_full') as full:
            w.seek_timeline(target)
            render.assert_not_called(); full.assert_not_called()
        self.assertEqual(w.listen_kind, 'transition')
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        self.assertAlmostEqual(w.playback_reference(), target, places=3)
        w.player.pause(); w.seek_timeline(target + 1)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PausedState)

    def test_seek_with_prepared_full_mix_reuses_it_without_processing(self):
        w = self.w; w.activate_audio(self.record(), 25, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        with patch.object(w, 'start_render') as render:
            w.seek_timeline(150)
            render.assert_not_called()
        self.assertEqual(w.listen_kind, 'mix')
        self.assertEqual(w.player.position(), 150000)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)

    def test_main_play_prepares_full_mix_from_unrendered_playhead(self):
        w = self.w
        w.seek_timeline(75)
        with patch.object(w, "start_render") as render, patch.object(w, "preview") as preview:
            w.toggle_play()
            self.assertIsNone(render.call_args.args[1])
            self.assertEqual(w.mix_cursor, 75)
            preview.assert_not_called()

    def test_mix_cursor_survives_transition_and_main_play_restores_mix(self):
        w = self.w
        mix = self.record()
        w.activate_audio(mix, 75, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(w.player.position(), 75000)
        blend = self.record("transition", 2, 210, 30)
        w.activate_audio(blend, 210, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        w.player.setPosition(12000)
        w.sync_position()
        self.assertEqual(w.mix_cursor, 75)
        w.toggle_play()
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual((w.listen_kind, w.player.position()), ("mix", 75000))
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)

    def test_cached_transition_loops_but_main_mix_does_not(self):
        w = self.w
        self.record("transition", 2, 442.5, 30)
        w.loop_blend.setChecked(True)
        with patch.object(w, "start_render") as render:
            w.preview()
            w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
            render.assert_not_called()
        self.assertEqual(w.player.loops, QMediaPlayer.Loops.Infinite)
        w.activate_audio(self.record(), 0, True)
        self.assertEqual(w.player.loops, QMediaPlayer.Loops.Once)

    def test_pause_and_resume_same_blend_without_seeking_or_rendering(self):
        w = self.w
        w.activate_audio(self.record('transition', 2, 442.5, 30), 442.5, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        w.player.setPosition(8500)
        with patch.object(w, 'refresh_audio_outputs'), patch.object(w, 'start_render') as render:
            w.preview()
            w.update_play_icon()
            self.assertEqual(w.preview_btn.text(), 'Resume blend')
            w.preview()
            self.assertEqual(w.player.position(), 8500)
            self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
            render.assert_not_called()

    def test_click_original_waveform_cues_without_modifying_or_starting_mix(self):
        w = self.w
        w.library.select_id('a')
        wave = w.preview_strip
        wave.setFixedWidth(300)
        before = w.session.to_dict()
        QTest.mouseClick(wave, Qt.MouseButton.LeftButton, pos=QPoint(75, 32))
        w.source_audition.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(w.source_audition.player.position(), 60000)
        self.assertEqual(wave.position_ms, 60000)
        self.assertEqual(w.source_audition.player.play_count, 0)
        self.assertEqual(w.session.to_dict(), before)
        self.assertIsNone(wave.origin)

    def test_export_requires_confirmation_for_existing_implicit_extension(self):
        w = self.w
        destination = self.root / 'mix.wav'
        destination.write_bytes(b'original')
        with patch('desktop_app.QFileDialog.getSaveFileName', side_effect=[
                (str(self.root / 'mix'), ''), (str(destination), '')]), patch.object(w, 'start_export') as export:
            w.choose_export_path('wav', True)
            export.assert_not_called()
            self.assertEqual(destination.read_bytes(), b'original')
            w.notice.actions_row.itemAt(0).widget().click()
            export.assert_called_once_with(destination, 'wav', True)

    def test_review_before_export_does_not_open_file_picker_or_write_audio(self):
        from studio_export_ui import ExportDialog
        def review(dialog):
            dialog.review.click()
            return dialog.result()
        with patch.object(ExportDialog, 'exec', review), patch.object(self.w, 'resume_review') as walk, \
                patch('desktop_app.QFileDialog.getSaveFileName') as picker, patch.object(self.w, 'start_export') as export:
            self.w.export_mix()
        walk.assert_called_once()
        picker.assert_not_called()
        export.assert_not_called()

    def test_edit_never_plays_stale_mix_and_preserves_cursor(self):
        w = self.w
        w.activate_audio(self.record(), 75, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        w.set_transition_value("in", "blend_bars", 12)
        self.assertEqual(w.mix_cursor, 75)
        count = w.player.play_count
        with patch.object(w, "start_render") as render:
            w.toggle_play()
            render.assert_called_once()
        self.assertEqual(w.player.play_count, count)

    def test_metadata_and_disabled_pitch_edits_keep_playing_but_audio_edits_stop(self):
        w = self.w
        w.activate_audio(self.record(), 75, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.track.name, self.track.key = 'New title', 'G minor'
        self.track.beat_grid = {'bpm': 128, 'anchor': 2}
        w.session.clips[0].semitones = 3  # Transposition is disabled.
        w.changed()
        self.assertEqual(w.audio_revision, w.revision)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        self.assertEqual(w.player.position(), 75000)
        w.session.clips[0].transpose = True
        w.changed()
        self.assertEqual(w.audio_revision, -1)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PausedState)

    def test_unchanged_pair_keeps_playing_when_upstream_duration_changes(self):
        from studio_render_cache import listening_recipe
        w = self.w
        recipe = listening_recipe(w.session, 'transition', 2)
        record = {**self.record('transition', 2), **recipe}
        w.activate_audio(record, recipe['start'] + 2, True)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        w.session.clips[0].cue_out -= 10
        w.changed()
        self.assertEqual(w.audio_revision, w.revision)
        self.assertAlmostEqual(w.audio_origin, recipe['start'] - 10)
        self.assertEqual(w.player.position(), 2000)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        w.session.clips.insert(0, Clip('a', 0, 240))
        w.changed()
        self.assertEqual(w.audio_revision, w.revision)
        self.assertEqual(w.listen_transition, 3)
        self.assertEqual(w.loaded_label, 'Transition 3 → 4')
        # A changed source is different sound, even without an app edit.
        Path(self.track.path).write_bytes(b'changed source')
        self.assertFalse(w.refresh_prepared_audio())
        self.assertEqual(w.audio_revision, -1)

    def test_appending_song_preserves_prepared_pair_but_invalidates_full_mix(self):
        w = self.w
        blend = w.cached_audio('transition', 1)  # No audio yet.
        self.assertIsNone(blend)
        self.record('mix')
        w.cached_audio('mix')
        self.record('transition', 1)
        blend = w.cached_audio('transition', 1)
        w.session.clips.append(Clip('a', 0, 240))
        w.changed()
        self.assertEqual(w.cached_audio('transition', 1)['path'], blend['path'])
        self.assertIsNone(w.cached_audio('mix'))

    def test_source_audition_does_not_add_or_modify_clips(self):
        w = self.w
        original = w.session.to_dict()
        source = w.source_audition
        source.set_track(self.track)
        source.listen_at(210)
        source.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(source.player.position(), 210000)
        self.assertEqual(source.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        self.assertEqual(w.session.to_dict(), original)
        source.seek_to(5000)
        self.assertEqual(source.player.position(), 5000)
        with patch.object(w, "start_render"):
            w.toggle_play()
        self.assertEqual(source.player.playbackState(), QMediaPlayer.PlaybackState.PausedState)

    def test_source_keyboard_seek_moves_audio_in_seconds_without_starting_playback(self):
        source = self.w.source_audition
        source.set_track(self.track)
        source.player.setSource(QUrl.fromLocalFile(str(Path(self.track.path).resolve())))
        before = self.w.session.to_dict()
        for key, expected in [(Qt.Key.Key_Right, 1000), (Qt.Key.Key_PageUp, 11000),
                              (Qt.Key.Key_End, 240000), (Qt.Key.Key_Home, 0)]:
            QTest.keyClick(source.seek, key)
            self.assertEqual(source.player.position(), expected)
            self.assertEqual(source.player.play_count, 0)
        self.assertEqual(self.w.session.to_dict(), before)

    def test_focused_source_home_does_not_trigger_window_mix_rewind(self):
        w = self.w
        source = w.source_audition
        source.set_track(self.track)
        source.player.setSource(QUrl.fromLocalFile(str(Path(self.track.path).resolve())))
        source.seek_to(12000)
        w.seek_timeline(75)
        w.show(); w.activateWindow(); source.seek.setFocus(); QApplication.processEvents()
        QTest.keyClick(source.seek, Qt.Key.Key_Home)
        self.assertEqual(source.player.position(), 0)
        self.assertEqual(w.mix_cursor, 75)
        self.assertEqual(source.player.play_count, 0)

    def test_source_seek_before_loading_stays_silent_and_preserves_play_intent(self):
        source = self.w.source_audition
        source.set_track(self.track)
        source.player.media_state = QMediaPlayer.MediaStatus.LoadingMedia
        announce = QSignalSpy(source.aboutToPlay)
        source.seek_to(17000)
        self.assertFalse(source.pending_play)
        self.assertEqual(announce.count(), 0)
        source.position_changed(0)  # Decoder has not reached the requested time yet.
        self.assertEqual(source.seek.value(), 17000)
        source.toggle()  # An explicit Listen preserves the pending seek.
        self.assertEqual(source.pending_position, 17000)
        self.assertTrue(source.pending_play)
        self.assertEqual(announce.count(), 1)
        QTest.keyClick(source.seek, Qt.Key.Key_Right)
        self.assertEqual(source.pending_position, 18000)
        self.assertTrue(source.pending_play)
        self.assertEqual(source.player.play_count, 0)
        source.player.media_state = QMediaPlayer.MediaStatus.LoadedMedia
        source.media_ready(source.player.media_state)
        self.assertEqual(source.player.position(), 18000)
        self.assertEqual(source.player.play_count, 1)

    def test_source_position_updates_and_song_changes_do_not_seek_or_play(self):
        source = self.w.source_audition
        source.set_track(self.track)
        source.player.setSource(QUrl.fromLocalFile(str(Path(self.track.path).resolve())))
        source.player.pos = 90000
        source.position_changed(90000)
        self.assertEqual(source.seek.value(), 90000)
        self.assertEqual(source.player.position_calls, [])
        short = Track('short', self.track.path, 'Short', 5, 128, 'C minor', cue_out=5)
        source.set_track(short)
        self.assertEqual(source.seek.value(), 0)
        self.assertEqual(source.player.position_calls, [])
        self.assertFalse(source.pending_play)
        self.assertEqual(source.player.play_count, 0)

    def test_review_visits_each_transition_without_changing_mix(self):
        w = self.w
        original = w.session.to_dict()
        with patch.object(w, "preview") as preview:
            w.review_transitions()
            self.assertEqual(w.transition_index(), 1)
            w.next_review_transition()
            self.assertEqual(w.transition_index(), 2)
            self.assertEqual(preview.call_count, 2)
            w.next_review_transition()
        self.assertFalse(w.reviewing)
        self.assertEqual(w.session.to_dict(), original)

    def test_saved_listening_notes_are_optional_undoable_and_do_not_process_or_interrupt_audio(self):
        from studio_render_cache import listening_recipe
        w = self.w
        w.show_listening_notes()
        self.assertFalse(w.listening_notes_dialog.save.isEnabled())
        w.listening_notes_dialog.reject()
        self.prepared_review()
        before = listening_recipe(w.session, 'transition', 1)['fingerprint']
        state, plays, seeks = w.player.state, w.player.play_count, list(w.player.position_calls)
        w.show_listening_notes(); dialog = w.listening_notes_dialog
        self.assertTrue(dialog.save.isEnabled())
        self.assertFalse(dialog.isModal())
        dialog.answers['timing'].setCurrentIndex(dialog.answers['timing'].findData('fits'))
        dialog.comment.setPlainText('Check the bass again later.')
        with patch.object(w, 'start_render') as render, patch.object(w, 'job') as job:
            dialog.save_notes()
            render.assert_not_called(); job.assert_not_called()
        self.assertEqual(len(w.session.listening_notes), 1)
        self.assertEqual(w.session.listening_notes[0]['judgments'],
                         {'timing': 'fits', 'harmony': 'unchecked', 'content': 'unchecked'})
        self.assertEqual((w.player.state, w.player.play_count, w.player.position_calls), (state, plays, seeks))
        self.assertEqual(listening_recipe(w.session, 'transition', 1)['fingerprint'], before)
        self.assertTrue(w.notes_audio_ready(1))
        self.assertIsNone(w.listening_notes_dialog)
        self.assertEqual(w.listening_review.kept, {})
        w.show_listening_notes()
        self.assertEqual(w.listening_notes_dialog.answers['timing'].currentData(), 'fits')
        w.listening_notes_dialog.reject()
        path = self.root / 'with-notes.djmix'
        self.assertTrue(w.write_project(path))
        import json
        reopened = Session.from_dict(json.loads(path.read_text()))
        self.assertEqual(reopened.listening_notes, w.session.listening_notes)
        w.undo(); self.assertEqual(w.session.listening_notes, [])
        w.redo(); self.assertEqual(len(w.session.listening_notes), 1)

    def test_notes_never_carry_old_answers_into_a_changed_sound_or_different_project(self):
        from studio_engine import preview_range
        w = self.w; self.prepared_review()
        w.show_listening_notes(); dialog = w.listening_notes_dialog
        dialog.answers['harmony'].setCurrentIndex(dialog.answers['harmony'].findData('unsure'))
        dialog.comment.setPlainText('Previous reminder'); dialog.save_notes()
        w.show_listening_notes(); dialog = w.listening_notes_dialog
        w.edit(lambda: setattr(w.session.clips[1], 'bass_swap', False))
        self.assertFalse(dialog.save.isEnabled())
        start, end = preview_range(w.session, 1)
        record = self.record('transition', 1, start / 48000, (end - start) / 48000)
        w.activate_audio(record, start / 48000, False)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertFalse(dialog.save.isEnabled())
        self.assertIn('changed', dialog.message.text())
        dialog.reject(); w.show_listening_notes(); dialog = w.listening_notes_dialog
        self.assertTrue(dialog.save.isEnabled())
        self.assertEqual(dialog.answers['harmony'].currentData(), 'unchecked')
        self.assertIn('Previous reminder', dialog.previous.text())
        old_session = w.session
        w.session = Session(); w.reset_listening()
        self.assertIsNone(w.listening_notes_dialog)
        self.assertEqual(len(old_session.listening_notes), 1)
        self.assertEqual(w.session.listening_notes, [])

    def test_notes_refuse_changed_sources_and_empty_or_overlong_answers(self):
        w = self.w; self.prepared_review(); w.show_listening_notes()
        dialog = w.listening_notes_dialog
        dialog.save_notes()
        self.assertIn('Choose an answer', dialog.message.text())
        self.assertEqual(w.session.listening_notes, [])
        dialog.comment.setPlainText('x' * 2001); dialog.save_notes()
        self.assertIn('2,000', dialog.message.text())
        dialog.comment.setPlainText('A real reminder')
        Path(self.track.path).write_bytes(b'replaced source')
        with patch.object(w, 'start_render') as render:
            dialog.save_notes(); render.assert_not_called()
        self.assertIn('changed', dialog.message.text())
        self.assertEqual(w.session.listening_notes, [])

    def test_return_in_listening_checklist_does_not_start_audio_or_save_implicit_answers(self):
        w = self.w; w.show_listening_notes(); dialog = w.listening_notes_dialog
        dialog.show(); self.app.processEvents()
        with patch.object(w, 'preview') as preview:
            QTest.keyClick(dialog, Qt.Key.Key_Return)
            dialog.answers['timing'].setFocus()
            QTest.keyClick(dialog.answers['timing'], Qt.Key.Key_Down)
            QTest.keyClick(dialog.answers['timing'], Qt.Key.Key_Return)
            dialog.comment.setFocus(); QTest.keyClick(dialog.comment, Qt.Key.Key_Return)
            preview.assert_not_called()
        self.assertEqual(w.session.listening_notes, [])
        self.assertFalse(dialog.listen.autoDefault())
        self.assertFalse(dialog.save.autoDefault())
        with patch.object(w, 'show_help') as help_guide:
            dialog.activateWindow(); self.app.processEvents()
            QTest.keyClick(dialog, Qt.Key.Key_F1)
            help_guide.assert_called_once_with('transitions')

    def prepared_review(self):
        from studio_engine import preview_range
        for index in (1, 2):
            start, end = preview_range(self.w.session, index)
            self.record('transition', index, start / 48000, (end - start) / 48000)
        self.w.review_transitions()
        self.w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)

    def test_review_waits_for_decision_and_revisits_unchecked_only(self):
        w = self.w
        original = w.session.to_dict()
        self.prepared_review()
        self.assertTrue(w.review_keep.isEnabled())
        w.media_ready(QMediaPlayer.MediaStatus.EndOfMedia)
        QApplication.processEvents()
        self.assertEqual(w.transition_index(), 1)
        w.keep_review_transition()
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        self.assertEqual(w.transition_index(), 2)
        self.assertEqual(len(w.listening_review.kept), 1)
        self.assertEqual(w.review_keep.text(), 'Keep and finish')
        self.assertIn('finish this pass', w.review_keep.toolTip())
        self.assertEqual(w.review_next.text(), 'Finish')
        self.assertIn('unchecked blends', w.review_next.toolTip())
        w.next_review_transition()
        self.assertFalse(w.reviewing)
        self.assertIn('1 still to check', w.review_label.text())
        w.resume_review()
        self.assertEqual(w.transition_index(), 2)
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        w.keep_review_transition()
        self.assertEqual(len(w.listening_review.kept), 2)
        self.assertIn('0 still to check', w.review_label.text())
        self.assertEqual(w.session.to_dict(), original)
        self.assertEqual(w.history, [])

    def test_review_change_returns_to_same_pair_with_undo_and_requires_listening(self):
        w = self.w
        self.prepared_review()
        w.keep_review_transition()
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        original = w.session.to_dict()
        w.change_review_transition()
        editor = w.transition_editor
        self.assertIsNotNone(editor)
        editor.bass.setChecked(False)
        with patch.object(w, 'start_render') as render:
            editor.apply_changes()
            QApplication.processEvents()
            self.assertTrue(w.reviewing)
            self.assertEqual(w.transition_index(), 2)
            self.assertEqual(render.call_args.kwargs['transition'], 2)
        self.assertFalse(w.review_keep.isEnabled())
        # The preceding pair's unchanged sound keeps its listening decision.
        self.assertEqual(len(w.listening_review.kept), 1)
        self.assertEqual(w.history[-1]['action'], 'Edit 2 → 3 blend')
        w.undo()
        self.assertEqual(w.session.to_dict(), original)
        self.assertTrue(w.reviewing)

    def test_review_pitch_edit_invalidates_both_neighbors_and_source_changes_cannot_be_kept(self):
        w = self.w
        self.prepared_review()
        w.keep_review_transition()
        w.media_ready(QMediaPlayer.MediaStatus.LoadedMedia)
        w.keep_review_transition()
        self.assertEqual(len(w.listening_review.kept), 2)
        middle = w.session.clips[1]
        w.edit(lambda: (setattr(middle, 'transpose', True), setattr(middle, 'semitones', 1)))
        self.assertEqual(len(w.listening_review.kept), 0)
        w.undo()
        self.prepared_review()
        Path(self.track.path).write_bytes(b'new audio source')
        w.keep_review_transition()
        self.assertEqual(w.transition_index(), 1)
        self.assertFalse(w.review_keep.isEnabled())
        self.assertEqual(len(w.listening_review.kept), 0)

    def test_ending_review_while_preparing_does_not_start_late_playback(self):
        w = self.w
        with patch.object(w, 'job') as job:
            w.review_transitions()
        finished = job.call_args.args[1]
        w.dismiss_review()
        with patch.object(w, 'activate_audio') as activate:
            finished(dict(path=str(self.root / 'late.wav'), duration=30, reused_tracks=0, processed_tracks=2,
                          lufs=-18, true_peak_db=-2))
        activate.assert_not_called()
        self.assertFalse(w.reviewing)
        self.assertTrue(w.listening_review.started)

    def test_review_choices_reconcile_order_and_reset_with_project(self):
        w = self.w
        self.prepared_review()
        w.keep_review_transition()
        # Appending preserves the kept pair; it appears in the next remaining pass.
        w.edit(lambda: w.session.clips.append(Clip('a', 0, 240)))
        self.assertEqual(len(w.listening_review.kept), 1)
        # Removing the current pair stops the walk without accepting a different pair.
        w.edit(lambda: w.session.clips.pop(2))
        self.assertFalse(w.reviewing)
        self.assertEqual(len(w.listening_review.kept), 1)
        w.reset_listening()
        self.assertFalse(w.listening_review.started)
        self.assertEqual(w.listening_review.kept, {})

    def test_discarding_review_draft_replays_same_pair_but_manual_navigation_pauses_walk(self):
        w = self.w
        self.prepared_review()
        original = w.session.to_dict()
        w.change_review_transition()
        w.transition_editor.bass.setChecked(False)
        w.transition_editor.reject()
        QApplication.processEvents()
        self.assertTrue(w.reviewing)
        self.assertEqual(w.listen_transition, 1)
        self.assertEqual(w.session.to_dict(), original)
        w.select_transition(2)
        self.assertFalse(w.reviewing)
        self.assertEqual(w.listening_review.kept, {})

    def test_real_qt_load_applies_pending_mix_seek_before_play(self):
        w = self.w
        w.player = self.real_player
        w.audio.setMuted(True)
        record = self.record(duration=6)
        with wave.open(record["path"], "wb") as audio:
            audio.setnchannels(2)
            audio.setsampwidth(2)
            audio.setframerate(48000)
            audio.writeframes(bytes(6 * 48000 * 4))
        w.activate_audio(record, 2, False)
        for _ in range(100):
            if w.pending_playback is None:
                break
            QTest.qWait(20)
        self.assertIsNone(w.pending_playback)
        self.assertEqual(w.player.position(), 2000)
        self.assertEqual(w.mix_cursor, 2)
        self.assertNotEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)

    def test_real_qt_paused_end_seek_stays_at_end_and_play_restarts(self):
        from PySide6.QtCore import Qt
        from studio_render_cache import audio_recipe
        w = self.w; w.player = self.real_player; w.audio.setMuted(True)
        self.track.duration = 6
        w.session.clips = [Clip('a', 0, 6)]
        w.session.tempo_enabled = True
        w.session.tempo_points = [{'beat': 0, 'bpm': 124}, {'beat': 12, 'bpm': 132}]
        w.refresh()
        recipe = audio_recipe(w.session)
        record = {**self.record(duration=recipe['duration']), **recipe}
        with wave.open(record['path'], 'wb') as audio:
            audio.setnchannels(2); audio.setsampwidth(2); audio.setframerate(48000)
            audio.writeframes(bytes(round(recipe['duration'] * 48000) * 4))
        w.activate_audio(record, 2, False)
        for _ in range(100):
            if w.pending_playback is None: break
            QTest.qWait(20)
        self.assertIsNone(w.pending_playback)
        w.show(); w.activateWindow(); w.timeline.setFocus(); QApplication.processEvents()
        with patch.object(w, 'cached_audio', return_value=record):
            QTest.keyClick(w.timeline, Qt.Key.Key_End)
        for _ in range(100):
            if w.pending_playback is None: break
            QTest.qWait(20)
        self.assertIsNone(w.pending_playback)
        self.assertAlmostEqual(w.player.position() / 1000, recipe['duration'], delta=.002)
        self.assertAlmostEqual(w.mix_cursor, 6, delta=.002)
        self.assertNotEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)
        w.toggle_play()
        self.assertLess(w.player.position(), 50)
        self.assertEqual(w.player.playbackState(), QMediaPlayer.PlaybackState.PlayingState)

    def test_export_reuses_master_and_writes_tracklist_without_changing_playback(self):
        w = self.w
        self.track.duration = 4
        for clip in w.session.clips:
            clip.cue_out, clip.blend_bars = 4, 1
        w.refresh()
        original = w.session.to_dict()
        duration = w.timeline.duration()
        master = self.record(duration=duration)
        with wave.open(master["path"], "wb") as audio:
            audio.setnchannels(2)
            audio.setsampwidth(2)
            audio.setframerate(48000)
            tone = (3000 * np.sin(2 * np.pi * 440 * np.arange(round(duration * 48000)) / 48000)).astype('<i2')
            audio.writeframes(np.column_stack([tone, tone]).tobytes())
        destination = self.root / "finished.mp3"
        def synchronous_job(work, finished, **kwargs):
            finished(work(lambda _: None, lambda _: None))
        with patch.object(w, "job", side_effect=synchronous_job), \
             patch("desktop_app.render_session", side_effect=AssertionError("Cached full mix should be reused")):
            w.start_export(destination, "mp3", True)
        self.assertTrue(destination.is_file())
        self.assertTrue(destination.with_suffix(".tracklist.csv").is_file())
        self.assertEqual(w.player.play_count, 0)
        self.assertEqual(w.session.to_dict(), original)
        self.assertIn("finished.mp3", w.notice.message.text())


if __name__ == "__main__": unittest.main()
