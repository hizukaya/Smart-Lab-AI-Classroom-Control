"""Windows screen capture using pure ctypes (GDI + Gdiplus) with zero external dependencies.

Supports high-efficiency proportional scaling, GDI cursor overlay, and leak-free memory management.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading

_capture_lock = threading.Lock()
_gdiplus_token = ctypes.c_void_p()
_gdiplus_initialized = False

# Constants
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
SM_CXSCREEN = 0
SM_CYSCREEN = 1
PIXEL_FORMAT_24BPP_RGB = 0x00021808
INTERPOLATION_MODE_BILINEAR = 3
ENCODER_PARAMETER_VALUE_TYPE_LONG = 4
CURSOR_SHOWING = 0x00000001
DI_NORMAL = 0x0003


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_bytes_le(cls, raw: tuple[int, int, int, tuple[int, ...]]) -> "GUID":
        d1, d2, d3, d4 = raw
        arr = (ctypes.c_ubyte * 8)(*d4)
        return cls(d1, d2, d3, arr)


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", wintypes.UINT),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", wintypes.BOOL),
        ("SuppressExternalCodecs", wintypes.BOOL),
    ]


class EncoderParameter(ctypes.Structure):
    _fields_ = [
        ("Guid", GUID),
        ("NumberOfValues", wintypes.ULONG),
        ("Type", wintypes.ULONG),
        ("Value", ctypes.c_void_p),
    ]


class EncoderParameters(ctypes.Structure):
    _fields_ = [
        ("Count", wintypes.UINT),
        ("Parameter", EncoderParameter * 1),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class CURSORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hCursor", wintypes.HANDLE),
        ("ptScreenPos", POINT),
    ]


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


# BMP Encoder CLSID: {557CF400-1A04-11D3-9A73-0000F81EF32E}
CLSID_BMP = GUID.from_bytes_le(
    (0x557CF400, 0x1A04, 0x11D3, (0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))
)
# JPEG Encoder CLSID: {557CF401-1A04-11D3-9A73-0000F81EF32E}
CLSID_JPEG = GUID.from_bytes_le(
    (0x557CF401, 0x1A04, 0x11D3, (0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))
)
# PNG Encoder CLSID: {557CF406-1A04-11D3-9A73-0000F81EF32E}
CLSID_PNG = GUID.from_bytes_le(
    (0x557CF406, 0x1A04, 0x11D3, (0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))
)
# EncoderQuality GUID: {1D5BE4B5-FA4A-452D-9CDD-5DB35105E7EB}
ENCODER_QUALITY = GUID.from_bytes_le(
    (0x1D5BE4B5, 0xFA4A, 0x452D, (0x9C, 0xDD, 0x5D, 0xB3, 0x51, 0x05, 0xE7, 0xEB))
)

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
ole32 = ctypes.windll.ole32
kernel32 = ctypes.windll.kernel32
gdiplus = ctypes.windll.gdiplus

# Configure argtypes/restypes for 64-bit pointer safety
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int

gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL

user32.GetCursorInfo.argtypes = [ctypes.POINTER(CURSORINFO)]
user32.GetCursorInfo.restype = wintypes.BOOL
user32.GetIconInfo.argtypes = [wintypes.HICON, ctypes.POINTER(ICONINFO)]
user32.GetIconInfo.restype = wintypes.BOOL
user32.DrawIconEx.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.HICON,
    ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.HBRUSH, wintypes.UINT,
]
user32.DrawIconEx.restype = wintypes.BOOL

ole32.CreateStreamOnHGlobal.argtypes = [wintypes.HGLOBAL, wintypes.BOOL, ctypes.POINTER(ctypes.c_void_p)]
ole32.CreateStreamOnHGlobal.restype = ctypes.c_long
ole32.GetHGlobalFromStream.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.HGLOBAL)]
ole32.GetHGlobalFromStream.restype = ctypes.c_long

kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalLock.restype = ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalUnlock.restype = wintypes.BOOL
kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
kernel32.GlobalFree.restype = wintypes.HGLOBAL

gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(GdiplusStartupInput), ctypes.c_void_p]
gdiplus.GdiplusStartup.restype = ctypes.c_int
gdiplus.GdipCreateBitmapFromHBITMAP.argtypes = [wintypes.HBITMAP, wintypes.HPALETTE, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipCreateBitmapFromHBITMAP.restype = ctypes.c_int
gdiplus.GdipCreateBitmapFromScan0.argtypes = [
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)
]
gdiplus.GdipCreateBitmapFromScan0.restype = ctypes.c_int
gdiplus.GdipGetImageGraphicsContext.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipGetImageGraphicsContext.restype = ctypes.c_int
gdiplus.GdipSetInterpolationMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipSetInterpolationMode.restype = ctypes.c_int
gdiplus.GdipDrawImageRectI.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int
]
gdiplus.GdipDrawImageRectI.restype = ctypes.c_int
gdiplus.GdipSaveImageToStream.argtypes = [
    ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(EncoderParameters)
]
gdiplus.GdipSaveImageToStream.restype = ctypes.c_int
gdiplus.GdipDisposeImage.argtypes = [ctypes.c_void_p]
gdiplus.GdipDisposeImage.restype = ctypes.c_int
gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
gdiplus.GdipDeleteGraphics.restype = ctypes.c_int
gdiplus.GdipCreateBitmapFromStream.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipCreateBitmapFromStream.restype = ctypes.c_int
gdiplus.GdipGetImageWidth.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.UINT)]
gdiplus.GdipGetImageWidth.restype = ctypes.c_int
gdiplus.GdipGetImageHeight.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.UINT)]
gdiplus.GdipGetImageHeight.restype = ctypes.c_int


def ensure_dpi_aware() -> None:
    """Enable per-monitor DPI awareness so screen dimensions match physical pixels."""
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


def _ensure_gdiplus() -> None:
    global _gdiplus_initialized
    if _gdiplus_initialized:
        return
    ensure_dpi_aware()
    startup = GdiplusStartupInput(1, None, False, False)
    status = gdiplus.GdiplusStartup(ctypes.byref(_gdiplus_token), ctypes.byref(startup), None)
    if status != 0:
        raise RuntimeError(f"GdiplusStartup failed with status {status}")
    _gdiplus_initialized = True


def _release_com_stream(stream_ptr: ctypes.c_void_p) -> None:
    """Call IUnknown::Release() on an IStream COM pointer."""
    if not stream_ptr or not stream_ptr.value:
        return
    try:
        vtable = ctypes.cast(stream_ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        release_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
        release_fn(stream_ptr)
    except Exception:
        pass


def _draw_cursor_on_dc(hdc: wintypes.HDC) -> None:
    """Draw the current mouse cursor onto the target device context."""
    try:
        ci = CURSORINFO()
        ci.cbSize = ctypes.sizeof(CURSORINFO)
        if user32.GetCursorInfo(ctypes.byref(ci)):
            if (ci.flags & CURSOR_SHOWING) and ci.hCursor:
                x = ci.ptScreenPos.x
                y = ci.ptScreenPos.y
                ii = ICONINFO()
                if user32.GetIconInfo(ci.hCursor, ctypes.byref(ii)):
                    x -= ii.xHotspot
                    y -= ii.yHotspot
                    if ii.hbmMask:
                        gdi32.DeleteObject(ii.hbmMask)
                    if ii.hbmColor:
                        gdi32.DeleteObject(ii.hbmColor)
                user32.DrawIconEx(hdc, x, y, ci.hCursor, 0, 0, 0, None, DI_NORMAL)
    except Exception:
        pass


def get_screen_size() -> tuple[int, int]:
    """Return primary screen width and height in physical pixels."""
    ensure_dpi_aware()
    return int(user32.GetSystemMetrics(SM_CXSCREEN)), int(user32.GetSystemMetrics(SM_CYSCREEN))


def capture_screen_jpeg(max_width: int = 640, quality: int = 65, draw_cursor: bool = True) -> tuple[bytes, int, int]:
    """Capture the primary screen, optionally overlay mouse cursor, scale proportionally, and encode as JPEG bytes.

    Guarantees 100% leak-free cleanup of all GDI and Gdiplus resources.
    Returns (jpeg_bytes, src_width, src_height).
    """
    with _capture_lock:
        _ensure_gdiplus()
        src_w = int(user32.GetSystemMetrics(SM_CXSCREEN))
        src_h = int(user32.GetSystemMetrics(SM_CYSCREEN))
        if src_w <= 0 or src_h <= 0:
            raise RuntimeError("Invalid screen dimensions")

        if max_width and src_w > max_width:
            dst_w = int(max_width)
            dst_h = max(1, int(round(src_h * (dst_w / src_w))))
        else:
            dst_w, dst_h = src_w, src_h

        hwnd_dc = user32.GetDC(None)
        if not hwnd_dc:
            raise RuntimeError("GetDC failed")

        mem_dc = None
        hbitmap = None
        old_obj = None
        gp_src = ctypes.c_void_p()
        gp_dst = ctypes.c_void_p()
        gp_gfx = ctypes.c_void_p()
        stream = ctypes.c_void_p()

        try:
            mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
            hbitmap = gdi32.CreateCompatibleBitmap(hwnd_dc, src_w, src_h)
            old_obj = gdi32.SelectObject(mem_dc, hbitmap)
            gdi32.BitBlt(mem_dc, 0, 0, src_w, src_h, hwnd_dc, 0, 0, SRCCOPY | CAPTUREBLT)

            if draw_cursor:
                _draw_cursor_on_dc(mem_dc)

            status = gdiplus.GdipCreateBitmapFromHBITMAP(hbitmap, None, ctypes.byref(gp_src))
            if status != 0:
                raise RuntimeError(f"GdipCreateBitmapFromHBITMAP failed: {status}")

            target_bmp = gp_src
            if dst_w != src_w or dst_h != src_h:
                status = gdiplus.GdipCreateBitmapFromScan0(
                    dst_w, dst_h, 0, PIXEL_FORMAT_24BPP_RGB, None, ctypes.byref(gp_dst)
                )
                if status != 0:
                    raise RuntimeError(f"GdipCreateBitmapFromScan0 failed: {status}")
                status = gdiplus.GdipGetImageGraphicsContext(gp_dst, ctypes.byref(gp_gfx))
                if status != 0:
                    raise RuntimeError(f"GdipGetImageGraphicsContext failed: {status}")
                gdiplus.GdipSetInterpolationMode(gp_gfx, INTERPOLATION_MODE_BILINEAR)
                gdiplus.GdipDrawImageRectI(gp_gfx, gp_src, 0, 0, dst_w, dst_h)
                target_bmp = gp_dst

            hr = ole32.CreateStreamOnHGlobal(None, True, ctypes.byref(stream))
            if hr != 0:
                raise RuntimeError(f"CreateStreamOnHGlobal failed: {hr}")

            qual_val = wintypes.ULONG(max(10, min(100, int(quality))))
            enc_params = EncoderParameters()
            enc_params.Count = 1
            enc_params.Parameter[0].Guid = ENCODER_QUALITY
            enc_params.Parameter[0].NumberOfValues = 1
            enc_params.Parameter[0].Type = ENCODER_PARAMETER_VALUE_TYPE_LONG
            enc_params.Parameter[0].Value = ctypes.addressof(qual_val)

            status = gdiplus.GdipSaveImageToStream(
                target_bmp, stream, ctypes.byref(CLSID_JPEG), ctypes.byref(enc_params)
            )
            if status != 0:
                raise RuntimeError(f"GdipSaveImageToStream failed: {status}")

            hglobal = wintypes.HGLOBAL()
            hr = ole32.GetHGlobalFromStream(stream, ctypes.byref(hglobal))
            if hr != 0:
                raise RuntimeError(f"GetHGlobalFromStream failed: {hr}")

            size = kernel32.GlobalSize(hglobal)
            ptr = kernel32.GlobalLock(hglobal)
            if not ptr:
                raise RuntimeError("GlobalLock failed")
            try:
                jpeg_bytes = ctypes.string_at(ptr, size)
            finally:
                kernel32.GlobalUnlock(hglobal)

            return jpeg_bytes, src_w, src_h
        finally:
            _release_com_stream(stream)
            if gp_gfx.value:
                gdiplus.GdipDeleteGraphics(gp_gfx)
            if gp_dst.value:
                gdiplus.GdipDisposeImage(gp_dst)
            if gp_src.value:
                gdiplus.GdipDisposeImage(gp_src)
            if old_obj and mem_dc:
                gdi32.SelectObject(mem_dc, old_obj)
            if hbitmap:
                gdi32.DeleteObject(hbitmap)
            if mem_dc:
                gdi32.DeleteDC(mem_dc)
            if hwnd_dc:
                user32.ReleaseDC(None, hwnd_dc)


def image_bytes_to_tk_png(image_bytes: bytes, target_w: int = 0, target_h: int = 0) -> bytes:
    """Decode JPEG/PNG bytes via Gdiplus, optionally resize to fit target_w x target_h, and encode as PNG for Tk PhotoImage."""
    with _capture_lock:
        _ensure_gdiplus()
        h_in = kernel32.GlobalAlloc(0x0002, len(image_bytes))
        if not h_in:
            raise RuntimeError("GlobalAlloc failed")
        ptr_in = kernel32.GlobalLock(h_in)
        ctypes.memmove(ptr_in, image_bytes, len(image_bytes))
        kernel32.GlobalUnlock(h_in)

        in_stream = ctypes.c_void_p()
        out_stream = ctypes.c_void_p()
        gp_src = ctypes.c_void_p()
        gp_dst = ctypes.c_void_p()
        gp_gfx = ctypes.c_void_p()

        try:
            hr = ole32.CreateStreamOnHGlobal(h_in, True, ctypes.byref(in_stream))
            if hr != 0:
                kernel32.GlobalFree(h_in)
                raise RuntimeError(f"CreateStreamOnHGlobal(in) failed: {hr}")

            status = gdiplus.GdipCreateBitmapFromStream(in_stream, ctypes.byref(gp_src))
            if status != 0:
                raise RuntimeError(f"GdipCreateBitmapFromStream failed: {status}")

            src_w, src_h = wintypes.UINT(), wintypes.UINT()
            gdiplus.GdipGetImageWidth(gp_src, ctypes.byref(src_w))
            gdiplus.GdipGetImageHeight(gp_src, ctypes.byref(src_h))

            target_bmp = gp_src
            if target_w > 0 and target_h > 0 and (src_w.value != target_w or src_h.value != target_h):
                scale = min(target_w / max(1, src_w.value), target_h / max(1, src_h.value))
                dst_w = max(1, int(round(src_w.value * scale)))
                dst_h = max(1, int(round(src_h.value * scale)))
                gdiplus.GdipCreateBitmapFromScan0(
                    dst_w, dst_h, 0, PIXEL_FORMAT_24BPP_RGB, None, ctypes.byref(gp_dst)
                )
                gdiplus.GdipGetImageGraphicsContext(gp_dst, ctypes.byref(gp_gfx))
                gdiplus.GdipSetInterpolationMode(gp_gfx, INTERPOLATION_MODE_BILINEAR)
                gdiplus.GdipDrawImageRectI(gp_gfx, gp_src, 0, 0, dst_w, dst_h)
                target_bmp = gp_dst

            hr = ole32.CreateStreamOnHGlobal(None, True, ctypes.byref(out_stream))
            if hr != 0:
                raise RuntimeError(f"CreateStreamOnHGlobal(out) failed: {hr}")

            status = gdiplus.GdipSaveImageToStream(target_bmp, out_stream, ctypes.byref(CLSID_PNG), None)
            if status != 0:
                raise RuntimeError(f"GdipSaveImageToStream(PNG) failed: {status}")

            hglobal = wintypes.HGLOBAL()
            ole32.GetHGlobalFromStream(out_stream, ctypes.byref(hglobal))
            size = kernel32.GlobalSize(hglobal)
            ptr = kernel32.GlobalLock(hglobal)
            if not ptr:
                raise RuntimeError("GlobalLock(out) failed")
            try:
                return ctypes.string_at(ptr, size)
            finally:
                kernel32.GlobalUnlock(hglobal)
        finally:
            _release_com_stream(out_stream)
            _release_com_stream(in_stream)
            if gp_gfx.value:
                gdiplus.GdipDeleteGraphics(gp_gfx)
            if gp_dst.value:
                gdiplus.GdipDisposeImage(gp_dst)
            if gp_src.value:
                gdiplus.GdipDisposeImage(gp_src)


def extract_frame_signature(jpeg_bytes: bytes) -> dict[str, float | bytes]:
    """Downsample JPEG to a tiny 24x14 RGB grid via Gdiplus BMP for fast AI motion/color analysis."""
    with _capture_lock:
        _ensure_gdiplus()
        h_in = kernel32.GlobalAlloc(0x0002, len(jpeg_bytes))
        if not h_in:
            return {"pixels": b"", "brightness": 0.0, "saturation": 0.0}
        ptr_in = kernel32.GlobalLock(h_in)
        ctypes.memmove(ptr_in, jpeg_bytes, len(jpeg_bytes))
        kernel32.GlobalUnlock(h_in)

        in_stream = ctypes.c_void_p()
        out_stream = ctypes.c_void_p()
        gp_src = ctypes.c_void_p()
        gp_dst = ctypes.c_void_p()
        gp_gfx = ctypes.c_void_p()

        try:
            if ole32.CreateStreamOnHGlobal(h_in, True, ctypes.byref(in_stream)) != 0:
                kernel32.GlobalFree(h_in)
                return {"pixels": b"", "brightness": 0.0, "saturation": 0.0}
            if gdiplus.GdipCreateBitmapFromStream(in_stream, ctypes.byref(gp_src)) != 0:
                return {"pixels": b"", "brightness": 0.0, "saturation": 0.0}

            w, h = 24, 14
            gdiplus.GdipCreateBitmapFromScan0(w, h, 0, PIXEL_FORMAT_24BPP_RGB, None, ctypes.byref(gp_dst))
            gdiplus.GdipGetImageGraphicsContext(gp_dst, ctypes.byref(gp_gfx))
            gdiplus.GdipSetInterpolationMode(gp_gfx, INTERPOLATION_MODE_BILINEAR)
            gdiplus.GdipDrawImageRectI(gp_gfx, gp_src, 0, 0, w, h)

            ole32.CreateStreamOnHGlobal(None, True, ctypes.byref(out_stream))
            if gdiplus.GdipSaveImageToStream(gp_dst, out_stream, ctypes.byref(CLSID_BMP), None) != 0:
                return {"pixels": b"", "brightness": 0.0, "saturation": 0.0}

            hglobal = wintypes.HGLOBAL()
            ole32.GetHGlobalFromStream(out_stream, ctypes.byref(hglobal))
            size = kernel32.GlobalSize(hglobal)
            ptr = kernel32.GlobalLock(hglobal)
            if not ptr:
                return {"pixels": b"", "brightness": 0.0, "saturation": 0.0}
            try:
                bmp = ctypes.string_at(ptr, size)
            finally:
                kernel32.GlobalUnlock(hglobal)

            # Standard BMP pixel offset is at bytes 10..14
            offset = int.from_bytes(bmp[10:14], "little") if len(bmp) >= 14 else 54
            pixels = bmp[offset:]
            n_px = len(pixels) // 3
            if n_px <= 0:
                return {"pixels": b"", "brightness": 0.0, "saturation": 0.0}

            total_luma = 0.0
            total_sat = 0.0
            for i in range(0, n_px * 3, 3):
                b, g, r = pixels[i], pixels[i + 1], pixels[i + 2]
                mx = max(r, g, b)
                mn = min(r, g, b)
                total_luma += (0.299 * r + 0.587 * g + 0.114 * b) / 255.0
                total_sat += ((mx - mn) / mx) if mx > 0 else 0.0

            return {
                "pixels": pixels,
                "brightness": round(total_luma / n_px, 3),
                "saturation": round(total_sat / n_px, 3),
            }
        finally:
            _release_com_stream(out_stream)
            _release_com_stream(in_stream)
            if gp_gfx.value:
                gdiplus.GdipDeleteGraphics(gp_gfx)
            if gp_dst.value:
                gdiplus.GdipDisposeImage(gp_dst)
            if gp_src.value:
                gdiplus.GdipDisposeImage(gp_src)
