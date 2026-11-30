"""Import flag images into an app-managed, offline image store."""

import base64
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import tempfile
import time
from urllib import error, parse, request


DEFAULT_FLAG_DIRECTORY = Path.home() / 'Library/Application Support/LangSwitcher/Flags'
MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_IMAGE_DIMENSION = 4096
MAX_IMAGE_PIXELS = 16_000_000
DOWNLOAD_TIMEOUT = 10
MAX_DOWNLOAD_SECONDS = 20
_ASSET_ID = re.compile(r'[0-9a-f]{64}\.(?:png|jpg|gif)\Z')
_IMAGE_TYPES = {'public.png': 'png', 'public.jpeg': 'jpg', 'com.compuserve.gif': 'gif'}


@dataclass(frozen=True)
class ImportedFlag:
    asset_id: str
    thumbnail: str


def is_asset_id(value):
    """Only managed filenames are valid settings values; never arbitrary paths."""
    return isinstance(value, str) and _ASSET_ID.fullmatch(value) is not None


def asset_path(asset_id, directory=None):
    """Resolve a managed filename without requiring it to exist."""
    if not is_asset_id(asset_id):
        raise ValueError('The selected flag image is not a valid managed image.')
    return Path(directory if directory is not None else DEFAULT_FLAG_DIRECTORY) / asset_id


def _image_details(data):
    """Validate the actual image format and make a small first-frame PNG."""
    # ImageIO is safe to use on the import worker; no AppKit window is created.
    from Foundation import NSData, NSMutableData
    from Quartz import (
        CGImageDestinationAddImage, CGImageDestinationCreateWithData,
        CGImageDestinationFinalize, CGImageSourceCopyPropertiesAtIndex,
        CGImageSourceCreateThumbnailAtIndex, CGImageSourceCreateWithData,
        CGImageSourceGetType, kCGImagePropertyPixelHeight,
        kCGImagePropertyPixelWidth, kCGImageSourceCreateThumbnailFromImageAlways,
        kCGImageSourceCreateThumbnailWithTransform, kCGImageSourceShouldCache,
        kCGImageSourceThumbnailMaxPixelSize,
    )

    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ValueError('Choose an image smaller than 10 MB.')
    native_data = NSData.dataWithBytes_length_(data, len(data))
    source = CGImageSourceCreateWithData(native_data, {kCGImageSourceShouldCache: False})
    if source is None:
        raise ValueError('The file could not be read as an image. Choose a PNG, JPEG, or GIF.')
    extension = _IMAGE_TYPES.get(str(CGImageSourceGetType(source)))
    if extension is None:
        raise ValueError('Choose a PNG, JPEG, or GIF image.')
    properties = CGImageSourceCopyPropertiesAtIndex(source, 0, None)
    width = int(properties.get(kCGImagePropertyPixelWidth, 0)) if properties else 0
    height = int(properties.get(kCGImagePropertyPixelHeight, 0)) if properties else 0
    if (width <= 0 or height <= 0 or width > MAX_IMAGE_DIMENSION
            or height > MAX_IMAGE_DIMENSION or width * height > MAX_IMAGE_PIXELS):
        raise ValueError('Choose an image no larger than 4096 pixels per side and 16 megapixels.')
    thumbnail = CGImageSourceCreateThumbnailAtIndex(source, 0, {
        kCGImageSourceCreateThumbnailFromImageAlways: True,
        kCGImageSourceCreateThumbnailWithTransform: True,
        kCGImageSourceThumbnailMaxPixelSize: 64,
        kCGImageSourceShouldCache: True,
    })
    if thumbnail is None:
        raise ValueError('The image could not be decoded. Choose another PNG, JPEG, or GIF.')
    output = NSMutableData.data()
    destination = CGImageDestinationCreateWithData(output, 'public.png', 1, None)
    if destination is None:
        raise ValueError('The image preview could not be created.')
    CGImageDestinationAddImage(destination, thumbnail, None)
    if not CGImageDestinationFinalize(destination):
        raise ValueError('The image preview could not be created.')
    preview = 'data:image/png;base64,' + base64.b64encode(bytes(output)).decode('ascii')
    return extension, preview


def _validated_url(url):
    if not isinstance(url, str) or len(url) > 8192:
        raise ValueError('Enter an HTTP or HTTPS image URL.')
    try:
        parts = parse.urlsplit(url.strip())
        if (parts.scheme.lower() not in ('http', 'https') or not parts.hostname
                or parts.username is not None or parts.password is not None):
            raise ValueError
        # Accessing port also rejects malformed port numbers.
        _ = parts.port
    except (ValueError, TypeError):
        raise ValueError('Enter an HTTP or HTTPS image URL without a username or password.') from None
    return parse.urlunsplit((parts.scheme.lower(), parts.netloc, parts.path, parts.query, ''))


class _ImageRedirectHandler(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return super().redirect_request(req, fp, code, msg, headers, _validated_url(newurl))


def _open_url(url):
    opener = request.build_opener(_ImageRedirectHandler())
    return opener.open(request.Request(url, headers={'User-Agent': 'LangSwitcher'}), timeout=DOWNLOAD_TIMEOUT)


class FlagAssetStore:
    """Retain imported originals; URL and local imports share the same path."""

    def __init__(self, directory=None):
        self.directory = Path(directory if directory is not None else DEFAULT_FLAG_DIRECTORY)

    def _store(self, data):
        extension, thumbnail = _image_details(data)
        asset_id = hashlib.sha256(data).hexdigest() + '.' + extension
        temporary = None
        try:
            self.directory.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.directory, prefix='.flag-', delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, asset_path(asset_id, self.directory))
        except OSError:
            raise ValueError('The flag image could not be stored. Check that the Flags folder is writable.') from None
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass
        return ImportedFlag(asset_id, thumbnail)

    def import_file(self, path):
        try:
            with Path(path).expanduser().open('rb') as stream:
                data = stream.read(MAX_IMAGE_BYTES + 1)
        except (OSError, TypeError, ValueError):
            raise ValueError('The selected image could not be read.') from None
        return self._store(data)

    def import_url(self, url):
        url = _validated_url(url)
        started = time.monotonic()
        try:
            with _open_url(url) as response:
                _validated_url(response.geturl())
                content_length = response.headers.get('Content-Length')
                try:
                    advertised_size = int(content_length) if content_length is not None else 0
                except (TypeError, ValueError):
                    advertised_size = 0
                if advertised_size > MAX_IMAGE_BYTES:
                    raise ValueError('Choose an image smaller than 10 MB.')
                data = bytearray()
                while True:
                    if time.monotonic() - started > MAX_DOWNLOAD_SECONDS:
                        raise ValueError('The image download took too long. Try again or choose a local file.')
                    chunk = response.read(min(64 * 1024, MAX_IMAGE_BYTES + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                    if len(data) > MAX_IMAGE_BYTES:
                        raise ValueError('Choose an image smaller than 10 MB.')
        except (error.URLError, OSError, UnicodeError):
            raise ValueError('The image could not be downloaded. Check the URL or choose a local file.') from None
        return self._store(bytes(data))

    def describe(self, asset_id):
        try:
            path = asset_path(asset_id, self.directory)
            with path.open('rb') as stream:
                data = stream.read(MAX_IMAGE_BYTES + 1)
            extension, thumbnail = _image_details(data)
            if asset_id != hashlib.sha256(data).hexdigest() + '.' + extension:
                return None
            return ImportedFlag(asset_id, thumbnail)
        except (OSError, ValueError, TypeError):
            return None
