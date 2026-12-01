"""Preview ownership/lifecycle without opening a native Settings window."""

import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ui.settings import PrefsWindow, NSAlertFirstButtonReturn, NSModalResponseOK
from flag_assets import ImportedFlag


class SettingsPreviewTests(unittest.TestCase):
    def setUp(self):
        self.window = PrefsWindow.alloc().init()
        self.window.config = SimpleNamespace(flag_overlay=SimpleNamespace(enabled=False))
        self.window.on_save = Mock()
        self.window.on_flag_preview = Mock()
        self.window._flag_preview_active = False
        self.window._flag_preview_language = None
        self.window._preview_session = 0
        self.window._window_open = True
        self.window._saving = False
        self.window._webview_loaded = True
        self.window._asset_session = 0
        self.window._asset_generation = {'en': 0, 'fr': 0}
        self.window._asset_busy = set()
        self.window._asset_executor = None
        self.window._eligible_keys_popover = None
        self.window._flag_assets = {'en': '', 'fr': ''}
        self.window._asset_thumbnails = {'en': '', 'fr': ''}
        self.window._save_button = Mock()
        self.window.webview = Mock()
        self.window.win = Mock()
        self.values = {
            'flag_overlay.enabled': True,
            'flag_overlay.size_percent': '180',
            'flag_overlay.position': 'bottom_right',
            'flag_overlay.opacity_percent': '70',
            'flag_overlay.duration_seconds': 0.5,
            'flag_overlay.en_image': '',
            'flag_overlay.fr_image': '',
        }

    def message(self, action='flag_preview_toggle', **extra):
        return dict(action=action, session=self.window._preview_session,
                    values=self.values, **extra)

    def test_preview_uses_draft_feature_choice_without_saving_it(self):
        observed_active = []
        self.window.on_flag_preview.side_effect = lambda _: observed_active.append(
            self.window.is_flag_preview_active())
        self.window.handle_save(self.message(active=True))
        self.window.on_flag_preview.assert_called_once_with(self.values)
        self.assertEqual(observed_active, [True])
        self.assertFalse(self.window.config.flag_overlay.enabled)
        self.window.on_save.assert_not_called()

    def test_test_links_select_one_language_and_stop_rejects_late_updates(self):
        self.window.handle_save(self.message(active=True, language='fr'))
        expected = dict(self.values, preview_language='fr')
        self.window.on_flag_preview.assert_called_once_with(expected)
        old_update = self.message('flag_preview_update', language='fr')
        self.window.handle_save(self.message(active=True, language='en'))
        self.window.on_flag_preview.assert_called_with(dict(self.values, preview_language='en'))
        self.window.handle_save(self.message(active=False))
        self.window.on_flag_preview.assert_called_with(None)
        self.window.on_flag_preview.reset_mock()
        self.window.handle_save(old_update)
        self.window.on_flag_preview.assert_not_called()
        self.assertIsNone(self.window._flag_preview_language)

    def test_live_updates_require_active_preview_and_stale_messages_cannot_restart_it(self):
        self.window.handle_save(self.message('flag_preview_update'))
        self.window.on_flag_preview.assert_not_called()
        self.window.handle_save(self.message(active=True))
        self.values['flag_overlay.size_percent'] = '200'
        self.window.handle_save(self.message('flag_preview_update'))
        self.window.on_flag_preview.assert_called_with(self.values)
        old_toggle = self.message(active=True)
        self.window.stop_flag_preview()
        self.window.on_flag_preview.assert_called_with(None)
        self.window.on_flag_preview.reset_mock()
        self.window.handle_save(old_toggle)
        self.window.handle_save(self.message('flag_preview_update'))
        self.window.on_flag_preview.assert_not_called()
        self.assertFalse(self.window.is_flag_preview_active())

    def test_disabling_draft_feature_stops_preview_and_rejects_old_updates(self):
        self.window.handle_save(self.message(active=True))
        old_update = self.message('flag_preview_update')
        old_update['values'] = dict(self.values)
        self.values['flag_overlay.enabled'] = False
        self.window.handle_save(self.message('flag_preview_update'))
        self.window.on_flag_preview.assert_called_with(None)
        self.assertFalse(self.window.is_flag_preview_active())
        self.window.on_flag_preview.reset_mock()
        self.window.handle_save(self.message(active=True))
        self.window.on_flag_preview.assert_not_called()
        self.values['flag_overlay.enabled'] = True
        self.window.handle_save(self.message(active=True))
        self.window.on_flag_preview.reset_mock()
        self.window.handle_save(old_update)
        self.window.on_flag_preview.assert_not_called()
        self.assertTrue(self.window.is_flag_preview_active())

    def test_menu_disabling_flags_stops_preview_and_updates_dependent_controls(self):
        self.window.handle_save(self.message(active=True))
        self.window.on_flag_preview.reset_mock()
        self.window.set_flag_enabled(False)
        self.window.on_flag_preview.assert_called_once_with(None)
        script = self.window.webview.evaluateJavaScript_completionHandler_.call_args.args[0]
        self.assertIn('checked = false', script)
        self.assertIn('updateFlagControls(false)', script)
        self.assertFalse(self.window.is_flag_preview_active())

    def test_save_stops_before_async_form_read_and_failed_save_allows_new_preview(self):
        self.window.handle_save(self.message(active=True))
        order = []
        self.window.on_flag_preview.side_effect = lambda value: order.append(('preview', value))
        self.window.webview.evaluateJavaScript_completionHandler_.side_effect = (
            lambda script, callback: order.append(('script', script)))
        self.window.save_(None)
        self.assertEqual(order[0], ('preview', None))
        self.assertEqual(order[-1], ('script', 'JSON.stringify(getFormValues())'))
        self.assertTrue(self.window._saving)
        self.window.on_flag_preview.reset_mock()
        self.window.handle_save(self.message(active=True))
        self.window.on_flag_preview.assert_not_called()
        with patch('ui.settings.NSAlert'):
            self.window.process_save(None, 'form error')
        self.assertFalse(self.window._saving)
        self.assertFalse(self.window.is_flag_preview_active())
        self.window.handle_save(self.message(active=True))
        self.window.on_flag_preview.assert_called_once_with(self.values)

    def test_cancel_and_native_close_stop_and_reject_late_preview_or_save(self):
        for close in (self.window.cancel_, self.window.windowWillClose_):
            with self.subTest(close=close):
                self.window._window_open = True
                self.window.handle_save(self.message(active=True))
                self.window.on_flag_preview.reset_mock()
                close(None)
                self.window.on_flag_preview.assert_called_once_with(None)
                self.window.on_flag_preview.reset_mock()
                self.window.handle_save(self.message(active=True))
                self.window.process_save('{}', None)
                self.window.on_flag_preview.assert_not_called()
                self.window.on_save.assert_not_called()
                self.assertFalse(self.window.is_flag_preview_active())

    def test_open_debug_log_preserves_unsaved_preview_and_does_not_save(self):
        self.window.on_open_log = Mock()
        self.window.handle_save(self.message(active=True))
        self.window.on_flag_preview.reset_mock()
        self.window.handle_save(self.message('open_debug_log'))
        self.window.on_open_log.assert_called_once_with()
        self.window.on_flag_preview.assert_not_called()
        self.window.on_save.assert_not_called()
        self.assertTrue(self.window.is_flag_preview_active())

    def test_show_always_returns_to_general_without_saving(self):
        self.window._selected_pane = 'advanced'
        with patch('ui.settings.NSRunningApplication'):
            self.window.show()
        self.assertEqual(self.window._selected_pane, 'general')
        self.window.webview.evaluateJavaScript_completionHandler_.assert_called_with(
            "showPane('general', false)", None)
        self.window.on_save.assert_not_called()

    def test_key_help_message_preserves_unsaved_settings_and_flag_preview(self):
        self.window.handle_save(self.message(active=True))
        self.window.on_flag_preview.reset_mock()
        anchor = {'x': 30, 'y': 80, 'width': 160, 'height': 18}
        with patch.object(PrefsWindow, '_show_eligible_keys') as show:
            self.window.handle_save(self.message('show_eligible_keys', anchor=anchor))
        show.assert_called_once_with(anchor)
        self.window.on_save.assert_not_called()
        self.window.on_flag_preview.assert_not_called()
        self.assertTrue(self.window.is_flag_preview_active())

    def test_closing_settings_dismisses_the_key_popover(self):
        for close in (self.window.cancel_, self.window.windowWillClose_):
            with self.subTest(close=close):
                popover = Mock()
                self.window._eligible_keys_popover = popover
                close(None)
                popover.performClose_.assert_called_once_with(None)
                self.assertIsNone(self.window._eligible_keys_popover)

    def test_key_popover_anchor_respects_the_webviews_coordinate_direction(self):
        self.window.config.language = SimpleNamespace(layouts={'en': ('us', ''), 'fr': ('fr', '')})
        self.window.webview.bounds.return_value.size.height = 600
        for flipped, expected_y in ((True, 80), (False, 502)):
            with self.subTest(flipped=flipped), \
                    patch('ui.settings.eligible_key_pairs', return_value=((), ())), \
                    patch('ui.settings.make_key_popover') as make:
                self.window._eligible_keys_popover = None
                self.window.webview.isFlipped.return_value = flipped
                self.window._show_eligible_keys({'x': 30, 'y': 80, 'width': 160, 'height': 18})
                rect, view, edge = make.return_value.showRelativeToRect_ofView_preferredEdge_.call_args.args
                self.assertEqual(rect.origin.y, expected_y)
                self.assertEqual(rect.origin.x, 30)
                self.assertIs(view, self.window.webview)

    def test_import_changes_draft_only_and_late_results_after_close_are_ignored(self):
        future = Future()
        identifier = 'a' * 64 + '.png'
        future.set_result(ImportedFlag(identifier, 'data:image/png;base64,preview'))
        self.window._asset_generation['en'] = 1
        self.window._finish_flag_import('en', 0, 0, future)
        self.assertEqual(self.window._flag_assets['en'], '')
        self.window._finish_flag_import('en', 1, 0, future)
        self.assertEqual(self.window._flag_assets['en'], identifier)
        self.window.on_save.assert_not_called()
        self.assertFalse(hasattr(self.window.config.flag_overlay, 'en_image'))
        self.window.cancel_(None)
        self.window.webview.reset_mock()
        self.window._finish_flag_import('en', 1, 0, future)
        self.window.webview.evaluateJavaScript_completionHandler_.assert_not_called()

    def test_failed_import_preserves_previous_draft_choice(self):
        old = 'b' * 64 + '.png'
        self.window._flag_assets['en'] = old
        future = Future()
        future.set_exception(ValueError('Choose a PNG, JPEG, or GIF image.'))
        with patch.object(PrefsWindow, '_flag_import_error') as show_error:
            self.window._finish_flag_import('en', 0, 0, future)
        show_error.assert_called_once()
        self.assertEqual(self.window._flag_assets['en'], old)
        self.window.on_save.assert_not_called()

    def test_native_url_and_file_confirmation_use_their_own_response_codes(self):
        with patch.object(PrefsWindow, '_start_flag_import') as start, \
                patch('ui.settings.NSAlert') as alert, patch('ui.settings.NSTextField') as field:
            alert.alloc.return_value.init.return_value.runModal.return_value = NSAlertFirstButtonReturn
            field.alloc.return_value.initWithFrame_.return_value.stringValue.return_value = 'https://example.test/flag.png'
            self.window._choose_flag_url('fr')
            start.assert_called_once_with('fr', 'import_url', 'https://example.test/flag.png')
        with patch.object(PrefsWindow, '_start_flag_import') as start, \
                patch('ui.settings.NSOpenPanel') as panel:
            picker = panel.openPanel.return_value
            picker.URL.return_value.path.return_value = '/private/tmp/flag.png'
            self.window._choose_flag_file('en')
            complete = picker.beginSheetModalForWindow_completionHandler_.call_args.args[1]
            complete(NSModalResponseOK)
            start.assert_called_once_with('en', 'import_file', '/private/tmp/flag.png')


if __name__ == '__main__':
    unittest.main()
