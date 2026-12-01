"""Read-only key help stays aligned with the actual correction detector."""

import unittest
from unittest.mock import Mock, patch

from detectors.frustration import FrustrationDetector
from ui.eligible_keys import eligible_key_pairs


class EligibleKeyTests(unittest.TestCase):
    def test_pairs_cover_exactly_the_eligible_keys_and_both_shift_states(self):
        native = Mock()
        native.translate_key.side_effect = lambda layout, vk, flags: f'{layout}:{vk}:{flags}'
        layouts = {'en': ('us-layout', 'US'), 'fr': ('fr-layout', 'FR')}
        with patch('ui.eligible_keys.NativeInputSources') as backend:
            backend.return_value.__enter__.return_value = native
            groups = eligible_key_pairs(layouts)
            backend.assert_called_once_with(('us-layout', 'fr-layout'))
        for flags, pairs in zip((0, 1 << 17), groups):
            self.assertEqual(pairs, tuple((f'us-layout:{vk}:{flags}', f'fr-layout:{vk}:{flags}')
                                         for vk in FrustrationDetector.FRUSTRATION_ELIGIBLE_KEYS))
        native.select.assert_not_called()
        backend.return_value.__exit__.assert_called_once()

    def test_unavailable_translations_are_not_shown_as_invented_mappings(self):
        native = Mock()
        native.translate_key.return_value = None
        with patch('ui.eligible_keys.NativeInputSources') as backend:
            backend.return_value.__enter__.return_value = native
            self.assertEqual(eligible_key_pairs({'en': ('us', ''), 'fr': ('fr', '')}), ((), ()))
        native.select.assert_not_called()
