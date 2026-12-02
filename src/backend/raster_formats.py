# SPDX-FileCopyrightText: 2026 Melkyzedec
# SPDX-License-Identifier: AGPL-3.0-only

import base64
import binascii
from urllib.parse import unquote_to_bytes


PIL_RASTER_FORMATS = ('PNG', 'JPEG', 'WEBP', 'ICO', 'GIF', 'BMP', 'DIB', 'TIFF', 'HEIF', 'JXL')

SVG_RASTER_MIMES = frozenset({'image/png', 'image/jpeg', 'image/gif', 'image/webp'})


def matches_raster_mime(mime: str, data: bytes) -> bool:
    """Compare the declared type to the bytes before passing them to a renderer."""
    if mime == 'image/png':
        return data.startswith(b'\x89PNG\r\n\x1a\n')
    if mime == 'image/jpeg':
        return data.startswith(b'\xff\xd8\xff')
    if mime == 'image/gif':
        return data.startswith((b'GIF87a', b'GIF89a'))
    if mime == 'image/webp':
        return data.startswith(b'RIFF') and data[8:12] == b'WEBP'
    if mime in ('image/bmp', 'image/x-ms-bmp'):
        return data.startswith(b'BM')
    if mime == 'image/tiff':
        return data.startswith((b'II*\x00', b'MM\x00*'))
    if mime in ('image/x-icon', 'image/vnd.microsoft.icon'):
        return data.startswith(b'\x00\x00\x01\x00')
    if mime == 'image/jxl':
        return data.startswith((b'\xff\x0a', b'\x00\x00\x00\x0cJXL \r\n\x87\n'))
    if mime in ('image/heic', 'image/heif'):
        return data[4:8] == b'ftyp' and data[8:12] in (
            b'heic', b'heix', b'hevc', b'hevx', b'mif1', b'msf1', b'heim', b'heis',
        )
    return False


def is_svg_raster_data_uri(value: str) -> bool:
    header, separator, payload = value.partition(',')
    if not separator or not header.startswith('data:'):
        return False
    mime, *parameters = header[5:].lower().split(';')
    if mime not in SVG_RASTER_MIMES:
        return False
    try:
        data = unquote_to_bytes(payload)
        if parameters and parameters[-1] == 'base64':
            data = base64.b64decode(b''.join(data.split()), validate=True)
    except binascii.Error:
        return False
    return matches_raster_mime(mime, data)
