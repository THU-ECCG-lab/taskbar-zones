"""Typed, narrow Windows ABI for window-only previews and GPU composition.

COM slots follow the Windows SDK headers d3d11.h, dxgi1_2.h, dcomp.h and
windows.graphics.capture.h. Only the owning thread touches the immediate context.
"""
from __future__ import annotations

import ctypes as c
import functools
import os
from ctypes import wintypes as wt
import uuid

P, U, I, F, Z = c.c_void_p, c.c_uint, c.c_int, c.c_float, c.c_size_t
ref = c.byref
d3d = c.WinDLL("d3d11")
com = c.WinDLL("combase")
IID_TEX = "6f15aaf2-d208-4e89-9ab4-489535d34f9c"
IID_DXGI = "54ec77fa-1377-44e6-8c32-88fd5f44c84c"
BGRA8 = 87


def guid(text):
    return c.create_string_buffer(uuid.UUID(text).bytes_le, 16)


def check(hr):
    if hr < 0:
        raise OSError(f"HRESULT 0x{hr & 0xffffffff:08X}")


def api(fn, *types):
    fn.argtypes = types
    fn.restype = I
    return fn


@functools.lru_cache(maxsize=160)
def _bound(addr, result, signature):
    return c.WINFUNCTYPE(result, P, *signature)(addr)


class ComPtr:
    """Own a single interface reference. Context managers release in reverse order."""
    def __init__(self, value=None):
        self.ptr = P(value)

    def call(self, slot, signature=(), *args, result=I):
        if not self.ptr:
            raise RuntimeError("COM object unavailable")
        vtable = c.cast(self.ptr, c.POINTER(c.POINTER(P)))[0]
        return _bound(vtable[slot], result, signature)(self.ptr, *args)

    def invoke(self, slot, signature=(), *args):
        check(self.call(slot, signature, *args))

    def get(self, slot, signature=(), *args):
        obj = ComPtr()
        self.invoke(slot, (*signature, P), *args, ref(obj.ptr))
        if not obj.ptr:
            raise OSError("Interface unavailable")
        return obj

    def query(self, iid):
        return self.get(0, (P,), guid(iid))

    def close_object(self):
        if self.ptr:
            try:
                with self.query("30d5a829-7fa4-4026-83bb-d75bae4ea99e") as closable:
                    closable.call(6)  # IClosable::Close
            except OSError:
                pass
            self.close()

    def close(self):
        if self.ptr:
            self.call(2, result=U)
            self.ptr = P()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    def __del__(self):
        self.close()


def factory(name, iid):
    name = "Windows.Graphics.Capture." + name
    string = P()
    check(api(com.WindowsCreateString, c.c_wchar_p, U, P)(name, len(name), ref(string)))
    try:
        obj = ComPtr()
        check(api(com.RoGetActivationFactory, P, P, P)(string, guid(iid), ref(obj.ptr)))
        return obj
    finally:
        api(com.WindowsDeleteString, P)(string)


class Device:
    def __init__(self):
        hr = api(com.RoInitialize, U)(0)  # Qt GUI threads normally use STA
        self.runtime = hr >= 0
        if hr < 0 and (hr & 0xffffffff) != 0x80010106:  # already initialized MTA
            check(hr)
        self.device = ComPtr()
        self.context = ComPtr()
        self.dxgi = self.wrt = None
        try:
            info = U()
            create = api(d3d.D3D11CreateDevice, P, U, P, U, P, U, U, P, P, P)
            check(create(None, 1, None, 0x20, None, 0, 7, ref(self.device.ptr),
                         ref(info), ref(self.context.ptr)))
            self.dxgi = self.device.query(IID_DXGI)
            self.wrt = ComPtr()
            check(api(d3d.CreateDirect3D11DeviceFromDXGIDevice, P, P)(
                self.dxgi.ptr, ref(self.wrt.ptr)))
        except Exception:
            self.close()
            raise

    def close(self):
        for obj in (self.wrt, self.dxgi, self.context, self.device):
            if obj:
                obj.close()
        if self.runtime:
            com.RoUninitialize()
            self.runtime = False


class Capture:
    """One frame from an application-owned preview HWND, no monitor capture."""
    def __init__(self, device, hwnd):
        owner = wt.DWORD()
        api(c.WinDLL("user32").GetWindowThreadProcessId, P, P)(hwnd, ref(owner))
        if not hwnd or owner.value != os.getpid():
            raise ValueError("The preview HWND must belong to this process")
        self.current = self.pool = self.session = None
        self.stamp = 0
        try:
            with factory("GraphicsCaptureItem", "3628e81b-3cac-4c60-b7f4-23ce0e0c3356") as interop:
                with interop.get(3, (P, P), hwnd, guid("79c3f95b-31f7-4ec2-a464-632ef5d30760")) as item:
                    size = (I*2)()
                    item.invoke(7, (P,), ref(size))
                    self.size = tuple(size)
                    if not 1 <= min(size) <= max(size) <= 16384:
                        raise ValueError("invalid preview size")
                    with factory("Direct3D11CaptureFramePool", "589b103f-6bbc-5df5-a991-02e28b3b66d5") as fmt:
                        self.pool = fmt.get(6, (P, I, I, c.c_uint64), device.wrt.ptr, BGRA8, 1,
                                            size[0] | size[1] << 32)
                    self.session = self.pool.get(10, (P,), item.ptr)
                    try:
                        with self.session.query("2c39ae40-7d2e-5044-804e-8b6799d4cf9e") as ext:
                            ext.invoke(7, (c.c_ubyte,), 0)
                    except OSError:
                        pass
                    # IGraphicsCaptureSession5 (newer Windows 11). A default 16 ms
                    # throttle can postpone the first texture on high-refresh displays.
                    # This is a lower bound on changed frames, not a polling timer.
                    try:
                        with self.session.query("67c0ea62-1f85-5061-925a-239be0ac09cb") as cadence:
                            cadence.invoke(7, (c.c_int64,), 10_000)  # 1 ms in 100 ns units
                    except OSError:
                        pass
                    self.session.invoke(6)
        except Exception:
            self.close()
            raise

    def release_frame(self):
        if self.current:
            self.current.close_object()
            self.current = None

    def poll(self):
        self.release_frame()
        frame = ComPtr()
        self.pool.invoke(7, (P,), ref(frame.ptr))
        if not frame.ptr:
            return None
        self.current = frame
        try:
            stamp, size = c.c_int64(), (I*2)()
            frame.invoke(7, (P,), ref(stamp))
            frame.invoke(8, (P,), ref(size))
            self.stamp = stamp.value
            if tuple(size) != self.size:
                raise OSError("Preview size changed during capture")
            with frame.get(6) as surface:
                with surface.query("a9b3d012-3df2-4ee3-b8d1-8695f457d3c1") as access:
                    return access.get(3, (P,), guid(IID_TEX))
        except Exception:
            self.release_frame()
            raise

    def close(self):
        self.release_frame()
        if self.session:
            self.session.close_object()
        if self.pool:
            self.pool.close_object()
