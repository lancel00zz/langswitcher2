"""Permission instructions and Settings links, without opening native windows."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ui import permissions_window as permissions


def report(ready=False, accessibility=False, input_monitoring=False):
    return SimpleNamespace(
        keyboard_access=ready,
        accessibility=accessibility,
        input_monitoring=input_monitoring,
        reason="Partial keyboard access",
        details="requested_mask=7168 actual_mask=4096",
    )


class PermissionWindowCopyTests(unittest.TestCase):
    def test_ready_rows_have_no_explanations(self):
        rows = permissions.permission_rows(report(True, True, True), "/Applications/LangSwitcher.app")
        self.assertEqual(rows, (("✓ Allowed", "allowed", ""),) * 2)

    def test_only_the_missing_permission_has_a_repair_hint(self):
        for accessibility, monitoring, failed_row in ((True, False, 0), (False, True, 1)):
            with self.subTest(failed_row=failed_row):
                rows = permissions.permission_rows(report(False, accessibility, monitoring), "/Applications/LangSwitcher.app")
                self.assertEqual(rows[failed_row][:2], ("× To be fixed", "denied"))
                self.assertIn("(−)", rows[failed_row][2])
                self.assertIn("(+)", rows[failed_row][2])
                self.assertLess(len(rows[failed_row][2]), 90)
                self.assertEqual(rows[1 - failed_row], ("✓ Allowed", "allowed", ""))

    def test_enabled_permissions_with_filtered_events_need_reconnecting(self):
        current = report(False, True, True)
        current.reason = "keyboard_events_filtered"
        rows = permissions.permission_rows(current, "/Applications/LangSwitcher.app")
        self.assertTrue(all(tone == "denied" and instruction for _, tone, instruction in rows))

    def test_incomplete_checks_do_not_recommend_removing_permissions(self):
        for reason in ("verification_unavailable", "check_failed"):
            current = report(False, True, True)
            current.reason = reason
            for label, tone, instruction in permissions.permission_rows(current, "/Applications/LangSwitcher.app"):
                self.assertEqual(tone, "unknown")
                self.assertIn("Check Again", instruction)
                self.assertNotIn("−", instruction)

    def test_effective_access_does_not_require_a_separate_monitoring_grant(self):
        rows = permissions.permission_rows(report(True, True, False), "/Applications/LangSwitcher.app")
        self.assertEqual(rows[0], ("— Not needed", "unknown", ""))
        self.assertEqual(rows[1], ("✓ Allowed", "allowed", ""))

    def test_unknown_preflights_are_not_presented_as_permission_denials(self):
        rows = permissions.permission_rows(report(False, None, None), "/Applications/LangSwitcher.app")
        self.assertTrue(all(tone == "unknown" for _, tone, _ in rows))
        self.assertTrue(all("−" not in instruction for _, _, instruction in rows))

    def test_source_mode_directs_the_user_to_the_built_app(self):
        rows = permissions.permission_rows(report(), None)
        self.assertTrue(all("built LangSwitcher.app" in instruction for _, _, instruction in rows))

    def test_os_27_uses_current_control_permission_name(self):
        self.assertEqual(permissions.control_permission_label(27), "Device Control and Data Access")
        self.assertEqual(permissions.control_permission_label(28), "Device Control and Data Access")
        self.assertEqual(permissions.control_permission_label(26), "Accessibility")

    def test_os_version_is_read_from_native_process_info_when_unspecified(self):
        with patch.object(permissions, "NSProcessInfo") as process_info:
            process_info.processInfo.return_value.operatingSystemVersion.return_value.majorVersion = 27
            self.assertEqual(permissions.control_permission_label(), "Device Control and Data Access")

    def test_os_version_can_be_a_plain_pyobjc_tuple(self):
        with patch.object(permissions, "NSProcessInfo") as process_info:
            version = process_info.processInfo.return_value.operatingSystemVersion
            version.return_value = (27, 2, 1)
            self.assertEqual(permissions.control_permission_label(), "Device Control and Data Access")
            version.return_value = (26, 4, 0)
            self.assertEqual(permissions.control_permission_label(), "Accessibility")

    def test_running_app_path_uses_main_bundle_only_when_frozen(self):
        with patch.object(permissions.sys, "frozen", "macosx_app", create=True), \
                patch.object(permissions, "NSBundle") as bundle:
            bundle.mainBundle.return_value.bundlePath.return_value = "/Applications/LangSwitcher.app"
            self.assertEqual(permissions.running_application_path(), "/Applications/LangSwitcher.app")

    def test_source_mode_does_not_claim_python_bundle_is_langswitcher(self):
        with patch.object(permissions.sys, "frozen", False, create=True), \
                patch.object(permissions, "NSBundle") as bundle:
            bundle.mainBundle.return_value.bundlePath.return_value = "/Python.framework/Resources/Python.app"
            self.assertIsNone(permissions.running_application_path())
            bundle.mainBundle.assert_not_called()

    def test_unexpected_bundle_path_does_not_invent_an_app_location(self):
        with patch.object(permissions.sys, "frozen", True, create=True), \
                patch.object(permissions, "NSBundle") as bundle:
            bundle.mainBundle.return_value.bundlePath.return_value = "/usr/local/bin"
            self.assertIsNone(permissions.running_application_path())


class PermissionSettingsLinkTests(unittest.TestCase):
    def test_both_buttons_open_exact_permission_panes(self):
        expected = {
            "input_monitoring": "x-apple.systempreferences:com.apple.preference.security?Privacy_ListenEvent",
            "accessibility": "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility",
        }
        for pane, link in expected.items():
            with self.subTest(pane=pane), patch.object(permissions, "NSWorkspace") as workspace, \
                    patch.object(permissions, "NSURL") as url:
                native_url = object()
                url.URLWithString_.return_value = native_url
                workspace.sharedWorkspace.return_value.openURL_.return_value = True
                self.assertTrue(permissions.open_permission_settings(pane))
                url.URLWithString_.assert_called_once_with(link)
                workspace.sharedWorkspace.return_value.openURL_.assert_called_once_with(native_url)

    def test_settings_open_failure_is_reported_to_caller(self):
        with patch.object(permissions, "NSWorkspace") as workspace:
            workspace.sharedWorkspace.return_value.openURL_.return_value = False
            self.assertFalse(permissions.open_permission_settings("input_monitoring"))

    def test_unknown_pane_never_opens_a_url(self):
        with patch.object(permissions, "NSWorkspace") as workspace:
            with self.assertRaises(KeyError):
                permissions.open_permission_settings("reset_permissions")
            workspace.sharedWorkspace.assert_not_called()

    def test_settings_callback_exception_has_friendly_recovery_message(self):
        window = SimpleNamespace(_show_error=Mock())
        with patch.object(permissions, "open_permission_settings", side_effect=RuntimeError("native error")), \
                self.assertLogs(permissions.logger, level="ERROR"):
            permissions.KeyboardAccessWindow._open_settings(window, "input_monitoring")
        message = window._show_error.call_args.args[0]
        self.assertIn("Open Privacy & Security", message)
        self.assertNotIn("native error", message)
        self.assertFalse(window._recheck_on_return)

    def test_settings_return_rechecks_once_only_while_the_guide_is_visible(self):
        window = SimpleNamespace(_recheck_on_return=False, win=Mock(), retry_=Mock())
        window.win.isVisible.return_value = True
        def finish_retry(_):
            window._recheck_on_return = False
        window.retry_.side_effect = finish_retry
        with patch.object(permissions, "open_permission_settings", return_value=True):
            permissions.KeyboardAccessWindow._open_settings(window, "input_monitoring")
        self.assertTrue(window._recheck_on_return)
        permissions.KeyboardAccessWindow.applicationBecameActive_(window, None)
        permissions.KeyboardAccessWindow.applicationBecameActive_(window, None)
        window.retry_.assert_called_once_with(None)
        window.win.isVisible.return_value = False
        window._recheck_on_return = True
        permissions.KeyboardAccessWindow.applicationBecameActive_(window, None)
        window.retry_.assert_called_once()

    def test_retry_error_remains_visible_and_reenables_check_button(self):
        window = SimpleNamespace(_retry_button=Mock(), _show_error=Mock(),
                                 on_retry=Mock(side_effect=RuntimeError("native error")))
        with self.assertLogs(permissions.logger, level="ERROR"):
            permissions.KeyboardAccessWindow.retry_(window, None)
        self.assertEqual(window._retry_button.setEnabled_.call_args_list[0].args, (False,))
        window._retry_button.setEnabled_.assert_called_with(True)
        self.assertIn("Quit and reopen LangSwitcher", window._show_error.call_args.args[0])
