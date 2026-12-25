"""Windows Data Protection API, called through ctypes.

DPAPI encrypts data with a key that belongs to the current Windows user account. Another
user, or somebody who only copies the file, cannot decrypt it.
"""

import sys

AVAILABLE = sys.platform == "win32"

if AVAILABLE:
    import ctypes
    from ctypes import wintypes

    _CRYPTPROTECT_UI_FORBIDDEN = 0x01

    class _Blob(ctypes.Structure):
        _fields_ = (("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_char)))

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
    _kernel32.LocalFree.restype = ctypes.c_void_p
    for _function in (_crypt32.CryptProtectData, _crypt32.CryptUnprotectData):
        _function.argtypes = (
            ctypes.POINTER(_Blob),
            ctypes.c_void_p,
            ctypes.POINTER(_Blob),
            ctypes.c_void_p,
            ctypes.c_void_p,
            wintypes.DWORD,
            ctypes.POINTER(_Blob),
        )
        _function.restype = wintypes.BOOL

    def _blob(data: bytes) -> _Blob:
        buffer = ctypes.create_string_buffer(data, len(data))
        return _Blob(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_char)))

    def _call(function, data: bytes, entropy: bytes) -> bytes:
        output = _Blob()
        succeeded = function(
            ctypes.byref(_blob(data)),
            None,
            ctypes.byref(_blob(entropy)),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(output),
        )
        if not succeeded:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            return ctypes.string_at(output.data, output.size)
        finally:
            _kernel32.LocalFree(output.data)

    def protect(data: bytes, entropy: bytes) -> bytes:
        """Encrypt ``data`` for the current Windows user."""
        return _call(_crypt32.CryptProtectData, data, entropy)

    def unprotect(data: bytes, entropy: bytes) -> bytes:
        """Decrypt data from :func:`protect`. Raises ``OSError`` if that is not possible."""
        return _call(_crypt32.CryptUnprotectData, data, entropy)

else:

    def protect(data: bytes, entropy: bytes) -> bytes:
        raise OSError("DPAPI is only available on Windows")

    def unprotect(data: bytes, entropy: bytes) -> bytes:
        raise OSError("DPAPI is only available on Windows")
