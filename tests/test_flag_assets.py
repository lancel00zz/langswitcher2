"""Managed flag imports, using real ImageIO and no external network."""

import base64
import io
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from flag_assets import FlagAssetStore, MAX_IMAGE_BYTES, asset_path, is_asset_id


def png(width=2, height=1):
    def chunk(kind, payload):
        return struct.pack('>I', len(payload)) + kind + payload + struct.pack('>I', zlib.crc32(kind + payload))
    # Red opaque pixels followed by one fully transparent blue pixel per row.
    row = b'\x00' + b'\xff\x00\x00\xff' * (width - 1) + b'\x00\x00\xff\x00'
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', width, height, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(row * height)) + chunk(b'IEND', b''))


class Response(io.BytesIO):
    def __init__(self, data, url='https://example.test/flag', length=None):
        super().__init__(data)
        self.url = url
        self.headers = {'Content-Length': str(len(data) if length is None else length)}

    def geturl(self):
        return self.url


class FlagAssetTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.directory = self.root / 'managed'
        self.store = FlagAssetStore(self.directory)
        self.source = self.root / 'misleading.jpg'
        self.source.write_bytes(png())

    def test_transparent_image_is_copied_with_real_type_and_static_thumbnail(self):
        self.assertFalse(self.directory.exists())
        imported = self.store.import_file(self.source)
        self.assertTrue(is_asset_id(imported.asset_id))
        self.assertTrue(imported.asset_id.endswith('.png'))
        self.assertEqual(asset_path(imported.asset_id, self.directory).read_bytes(), self.source.read_bytes())
        self.assertTrue(imported.thumbnail.startswith('data:image/png;base64,'))
        from Foundation import NSData
        from Quartz import CGImageSourceCreateWithData, CGImageSourceCopyPropertiesAtIndex, kCGImagePropertyHasAlpha
        thumbnail = base64.b64decode(imported.thumbnail.split(',', 1)[1])
        image = CGImageSourceCreateWithData(NSData.dataWithBytes_length_(thumbnail, len(thumbnail)), None)
        self.assertTrue(CGImageSourceCopyPropertiesAtIndex(image, 0, None)[kCGImagePropertyHasAlpha])
        self.source.unlink()
        self.assertEqual(self.store.describe(imported.asset_id), imported)

    def test_url_and_file_imports_share_one_immutable_managed_copy(self):
        imported = self.store.import_file(self.source)
        with patch('flag_assets._open_url', return_value=Response(self.source.read_bytes())) as opener:
            downloaded = self.store.import_url('https://example.test/flag.jpg')
        opener.assert_called_once_with('https://example.test/flag.jpg')
        self.assertEqual(downloaded, imported)
        self.assertEqual([path.name for path in self.directory.iterdir()], [imported.asset_id])

    def test_invalid_oversized_and_unsupported_images_preserve_existing_flag(self):
        imported = self.store.import_file(self.source)
        previous = asset_path(imported.asset_id, self.directory).read_bytes()
        # Valid BMP header/pixel data: decoding support must not expand allowed formats.
        bmp = (b'BM' + struct.pack('<IHHI', 58, 0, 0, 54)
               + struct.pack('<IiiHHIIiiII', 40, 1, 1, 1, 24, 0, 4, 0, 0, 0, 0) + b'\x00\x00\xff\x00')
        for data in (b'not an image', bmp, png(width=4097)):
            with self.subTest(data_length=len(data)):
                self.source.write_bytes(data)
                with self.assertRaises(ValueError):
                    self.store.import_file(self.source)
        self.source.write_bytes(b'0' * 101)
        with patch('flag_assets.MAX_IMAGE_BYTES', 100), self.assertRaises(ValueError):
            self.store.import_file(self.source)
        self.assertEqual(asset_path(imported.asset_id, self.directory).read_bytes(), previous)
        self.assertEqual(len(list(self.directory.iterdir())), 1)
        self.assertIsNone(self.store.describe('missing.png'))
        self.assertIsNone(self.store.describe('a' * 64 + '.png'))

    def test_url_limits_and_invalid_destinations_do_not_create_assets(self):
        for url in ('file:///etc/hosts', 'ftp://example.test/flag', 'https://name:secret@example.test/flag'):
            with self.subTest(url=url), patch('flag_assets._open_url') as opener, self.assertRaises(ValueError):
                self.store.import_url(url)
            opener.assert_not_called()
        with patch('flag_assets._open_url', return_value=Response(png(), length=MAX_IMAGE_BYTES + 1)), \
                self.assertRaises(ValueError):
            self.store.import_url('https://example.test/flag')
        with patch('flag_assets._open_url', return_value=Response(png(), url='ftp://example.test/flag')), \
                self.assertRaises(ValueError):
            self.store.import_url('https://example.test/flag')
        self.assertFalse(self.directory.exists())
        for value in ('../secret.png', '/tmp/flag.png', 'a' * 64 + '.svg', ''):
            self.assertFalse(is_asset_id(value))
            with self.assertRaises(ValueError):
                asset_path(value, self.directory)


if __name__ == '__main__':
    unittest.main()
