# SPDX-FileCopyrightText: 2026 Melkyzedec
# SPDX-License-Identifier: AGPL-3.0-only

import os
import stat
from contextlib import ExitStack, contextmanager


if os.name == 'nt':
    import ctypes as ct
    import msvcrt
    from ctypes import wintypes as wt

    class _FileAttributeTagInfo(ct.Structure):
        _fields_ = [('attributes', wt.DWORD), ('reparse_tag', wt.DWORD)]

    class _UnicodeString(ct.Structure):
        _fields_ = [('length', wt.USHORT), ('maximum_length', wt.USHORT), ('buffer', ct.c_void_p)]

    class _ObjectAttributes(ct.Structure):
        _fields_ = [
            ('length', wt.ULONG), ('root', wt.HANDLE), ('name', ct.POINTER(_UnicodeString)),
            ('attributes', wt.ULONG), ('security_descriptor', ct.c_void_p),
            ('security_quality_of_service', ct.c_void_p),
        ]

    class _IoStatusBlock(ct.Structure):
        _fields_ = [('status', ct.c_void_p), ('information', ct.c_size_t)]

    _kernel = ct.WinDLL('kernel32', use_last_error=True)
    _ntdll = ct.WinDLL('ntdll')

    _open_directory = _kernel.CreateFileW
    _open_directory.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ct.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
    _open_directory.restype = wt.HANDLE
    _close_handle = _kernel.CloseHandle
    _close_handle.argtypes = [wt.HANDLE]
    _close_handle.restype = wt.BOOL
    _get_information = _kernel.GetFileInformationByHandleEx
    _get_information.argtypes = [wt.HANDLE, ct.c_int, ct.c_void_p, wt.DWORD]
    _get_information.restype = wt.BOOL
    _set_information = _kernel.SetFileInformationByHandle
    _set_information.argtypes = _get_information.argtypes
    _set_information.restype = wt.BOOL

    _create_relative = _ntdll.NtCreateFile
    _create_relative.argtypes = [
        ct.POINTER(wt.HANDLE), wt.DWORD, ct.POINTER(_ObjectAttributes), ct.POINTER(_IoStatusBlock),
        ct.c_void_p, wt.ULONG, wt.ULONG, wt.ULONG, wt.ULONG, ct.c_void_p, wt.ULONG,
    ]
    _create_relative.restype = wt.LONG
    _status_to_error = _ntdll.RtlNtStatusToDosError
    _status_to_error.argtypes = [wt.LONG]
    _status_to_error.restype = wt.ULONG

    _DIRECTORY_ACCESS = 0x0080 | 0x0020  # FILE_READ_ATTRIBUTES | FILE_TRAVERSE
    _DIRECTORY_FLAGS = 0x02000000 | 0x00200000  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
    _OUTPUT_ACCESS = 0x40000000 | 0x00010000 | 0x00100000  # GENERIC_WRITE | DELETE | SYNCHRONIZE
    _OUTPUT_FLAGS = 0x40 | 0x20 | 0x00200000  # NON_DIRECTORY_FILE | SYNCHRONOUS_IO_NONALERT | OPEN_REPARSE_POINT
    _INVALID_HANDLE = ct.c_void_p(-1).value

    def _pin_windows_directory(path, parent, stack):
        # Share reads only: hold every ancestor against renames and reparse
        # edits throughout conversion and publication.
        if parent is None:
            handle = _open_directory(str(path), _DIRECTORY_ACCESS, 1, None, 3, _DIRECTORY_FLAGS, None)
            if handle == _INVALID_HANDLE:
                raise ct.WinError(ct.get_last_error())
        else:
            # FILE_OPEN, DIRECTORY_FILE and OPEN_REPARSE_POINT.
            handle = _open_relative(parent, path.name, _DIRECTORY_ACCESS, 1, 1, 0x00200001)
        stack.callback(_close_handle, handle)
        info = _FileAttributeTagInfo()
        if not _get_information(handle, 9, ct.byref(info), ct.sizeof(info)):  # FileAttributeTagInfo
            raise ct.WinError(ct.get_last_error())
        if info.attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or not info.attributes & stat.FILE_ATTRIBUTE_DIRECTORY:
            raise NotADirectoryError("Le dossier de destination contient un lien. Choisissez le dossier réel.")
        return handle

    def _open_relative(directory, name, access, share, disposition, options):
        if not name or ':' in name or '\\' in name or '/' in name:
            raise ValueError("Nom de sortie Windows invalide.")
        encoded = name.encode('utf-16-le', errors='surrogatepass')
        buffer = ct.create_string_buffer(encoded)
        filename = _UnicodeString(len(encoded), len(encoded), ct.addressof(buffer))
        attributes = _ObjectAttributes(ct.sizeof(_ObjectAttributes), directory, ct.pointer(filename), 0x40)
        handle = wt.HANDLE()
        io_status = _IoStatusBlock()
        status = _create_relative(
            ct.byref(handle), access, ct.byref(attributes), ct.byref(io_status),
            None, 0x80, share, disposition, options, None, 0,
        )
        if status < 0:
            raise ct.WinError(_status_to_error(status))
        return handle.value

    def _create_windows_output(directory, name):
        # FILE_CREATE is exclusive, even when the private staging file is on
        # a different volume from the destination.
        handle = _open_relative(directory, name, _OUTPUT_ACCESS, 0, 2, _OUTPUT_FLAGS)
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_BINARY)
        except OSError:
            try:
                _discard_windows_output(handle)
            finally:
                _close_handle(handle)
            raise
        return os.fdopen(fd, 'wb')

    def _discard_windows_output(handle):
        delete = ct.c_ubyte(1)
        if not _set_information(handle, 4, ct.byref(delete), ct.sizeof(delete)):  # FileDispositionInfo
            raise ct.WinError(ct.get_last_error())


@contextmanager
def pin_output_directory(destination):
    with ExitStack() as stack:
        ancestors = (*reversed(destination.parents), destination)
        handle = None
        for path in ancestors:
            try:
                if os.name == 'nt':
                    handle = _pin_windows_directory(path, handle, stack)
                else:
                    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                    handle = os.open(path.name if handle is not None else path, flags, dir_fd=handle)
                    stack.callback(os.close, handle)
            except FileNotFoundError as error:
                raise FileNotFoundError("Le dossier de destination n'existe plus. Choisissez-en un autre.") from error
        yield handle


def create_output(directory, name):
    if os.name == 'nt':
        return _create_windows_output(directory, name)
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o666, dir_fd=directory)
    return os.fdopen(fd, 'wb')


def discard_output(directory, name, stream):
    if os.name == 'nt':
        _discard_windows_output(msvcrt.get_osfhandle(stream.fileno()))
    else:
        info = os.stat(name, dir_fd=directory, follow_symlinks=False)
        if os.path.samestat(info, os.fstat(stream.fileno())):
            os.unlink(name, dir_fd=directory)
