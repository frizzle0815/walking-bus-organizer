import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from py_vapid import Vapid

from app import generate_vapid_keys, get_or_generate_vapid_keys


class PushKeyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'vapid_keys.json'
        env = patch.dict(os.environ, VAPID_KEY_STORAGE=str(self.path))
        env.start()
        self.addCleanup(env.stop)

    def test_existing_keys_survive_restart_in_both_supported_formats(self):
        keys = get_or_generate_vapid_keys()
        raw = Vapid.from_string(keys['private_key']).private_key.private_numbers().private_value
        for private in (keys['private_key'], base64.urlsafe_b64encode(raw.to_bytes(32, 'big')).decode().rstrip('=')):
            stored = dict(keys, private_key=private)
            content = json.dumps(stored, indent=2)
            self.path.write_text(content)
            with patch('app.generate_vapid_keys', side_effect=AssertionError('Unerwarteter Schlüsselwechsel')):
                self.assertEqual(get_or_generate_vapid_keys(), stored)
            self.assertEqual(self.path.read_text(), content)

    def test_mismatched_keys_are_never_overwritten(self):
        keys = generate_vapid_keys()
        keys['public_key'] = generate_vapid_keys()['public_key']
        content = json.dumps(keys)
        self.path.write_text(content)
        with self.assertRaisesRegex(ValueError, 'VAPID'):
            get_or_generate_vapid_keys()
        self.assertEqual(self.path.read_text(), content)
