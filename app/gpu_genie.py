"""Continuous window warping on Direct3D 11 and DirectComposition.

A temporary DWM thumbnail is composed into our own off-desktop relay window.
Only that HWND is a Windows Graphics Capture source. Pixels stay on the GPU.
No screen capture, frame readback, DWM hooks or changes to other windows.
"""
from __future__ import annotations

import ctypes as c
from ctypes import wintypes as wt
import time

from . import window_frame as dw
from .d3d import BGRA8, IID_TEX, Capture, ComPtr, Device, F, I, P, U, Z, api, check, guid, ref

# Inverse mapping per physical pixel. The two signed distances are normalized
# by their screen-space gradient, covering diagonal edges with a one-pixel ramp.
_SHADER = b"""
cbuffer Shape : register(b0) {
  float4 base;     // origin, sign, left, width
  float4 axis;     // leading, trailing, remaining, pinch
  float4 mouth;    // center, width, horizontal, opacity
};
Texture2D image : register(t0);
SamplerState linearClamp : register(s0);
float4 vertex(uint i : SV_VertexID) : SV_Position {
  return float4(i == 1 ? 3 : -1, i == 2 ? -3 : 1, 0, 1);
}
float4 pixel(float4 p : SV_Position) : SV_Target {
  float2 q = mouth.z > 0 ? p.xy : p.yx;
  float a = (q.x - base.x) * base.y;
  float z = saturate(a / max(axis.x, .00001));
  float t = axis.w * z * z * (3 - 2 * z);
  float center = lerp(base.z + base.w * .5, mouth.x, t);
  float width = max(1., lerp(base.w, mouth.y, t));
  float d = width * .5 - abs(q.y - center);
  float cover = saturate(.5 + d / max(fwidth(d), 1.));
  cover *= saturate(min(a - axis.y, axis.x - a) + .5);
  float u = (q.y - center) / width + .5;
  float v = axis.z * (a - axis.y) / max(axis.x - axis.y, .0001);
  if (base.y < 0) v = 1 - v;
  float2 uv = mouth.z > 0 ? float2(v,u) : float2(u,v);
  float2 sx = ddx(uv), sy = ddy(uv);
  if (cover <= 0.) return 0;
  return image.SampleGrad(linearClamp, uv, sx, sy) * (mouth.w * cover);
}
"""


def shader(device, vertex):
    compile_shader = api(c.WinDLL("d3dcompiler_47").D3DCompile,
                         P, Z, P, P, P, c.c_char_p, c.c_char_p, U, U, P, P)
    with ComPtr() as code, ComPtr() as errors:
        hr = compile_shader(_SHADER, len(_SHADER), None, None, None,
                            b"vertex" if vertex else b"pixel", b"vs_4_0" if vertex else b"ps_4_0",
                            0, 0, ref(code.ptr), ref(errors.ptr))
        if hr < 0 and errors.ptr:
            raise OSError(c.string_at(errors.call(3, result=P)).decode("ascii", "replace"))
        check(hr)
        return device.get(12 if vertex else 15, (P, Z, P), code.call(3, result=P),
                          code.call(4, result=Z), None)


class Renderer(Device):
    """Shared pipeline state. The swap chains and source views are per animation."""
    def __init__(self):
        super().__init__()
        try:
            self.vs = shader(self.device, True)
            self.ps = shader(self.device, False)
            desc = (U*6)(48, 0, 4, 0, 0, 0)  # D3D11_BIND_CONSTANT_BUFFER
            self.uniforms = self.device.get(3, (P, P), ref(desc), None)
            # Trilinear MIN_MAG_MIP_LINEAR, CLAMP x 3, comparison always.
            sampler = (U*13)(0x15, 3, 3, 3, 0, 1, 8, 0, 0, 0, 0, 0, 0x7F7FFFFF)
            self.sampler = self.device.get(23, (P,), ref(sampler))
            with self.dxgi.get(7) as adapter:
                self.factory = adapter.get(6, (P,), guid("50c83a1c-e072-4c48-87b0-3630fa36a6d0"))
            self.compositor = ComPtr()
            create = api(c.WinDLL("dcomp").DCompositionCreateDevice, P, P, P)
            check(create(self.dxgi.ptr, guid("c37ea93a-e7aa-450d-b16f-9746cb0407f3"), ref(self.compositor.ptr)))
            ctx = self.context
            ctx.call(24, (U,), 4, result=None)  # D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST
            ctx.call(11, (P, P, U), self.vs.ptr, None, 0, result=None)
            ctx.call(9, (P, P, U), self.ps.ptr, None, 0, result=None)
            ctx.call(10, (U, U, P), 0, 1, ref(self.sampler.ptr), result=None)
            ctx.call(16, (U, U, P), 0, 1, ref(self.uniforms.ptr), result=None)
        except Exception:
            self.close()
            raise

    def close(self):
        for name in ("compositor", "factory", "sampler", "uniforms", "ps", "vs"):
            obj = getattr(self, name, None)
            if obj:
                obj.close()
        super().close()


class Target:
    def __init__(self, gpu, hwnd, width, height):
        self.gpu = gpu
        self.image = self.surface = self.target = self.visual = self.view = self.swap = None
        self.visible = False
        self.viewport = (F*6)(0, 0, width, height, 0, 1)
        comp = gpu.compositor
        try:
            # Composition swap chain, premultiplied alpha, flip sequential.
            buffers = 4 if width * height < 7_000_000 else 3
            desc = (U*12)(width, height, BGRA8, 0, 1, 0, 0x20, buffers, 0, 3, 1, 0)
            self.swap = gpu.factory.get(24, (P, P, P), gpu.device.ptr, ref(desc), None)
            with self.swap.get(9, (U, P), 0, guid(IID_TEX)) as back:
                self.view = gpu.device.get(9, (P, P), back.ptr, None)
            self.target = comp.get(6, (P, I), hwnd, True)
            self.visual = comp.get(7)
            self.visual.invoke(15, (P,), self.swap.ptr)
        except Exception:
            self.close()
            raise

    def copy(self, texture, width, height):
        desc = (U*11)(width, height, 0, 1, BGRA8, 1, 0, 0, 8 | 32, 0, 1)
        ctx = self.gpu.context
        with self.gpu.device.get(5, (P, P), ref(desc), None) as image:
            box = (U*6)(0, 0, 0, width, height, 1)
            ctx.call(46, (P, U, U, U, U, P, U, P), image.ptr, 0, 0, 0, 0,
                     texture.ptr, 0, ref(box), result=None)
            self.image = self.gpu.device.get(7, (P, P), image.ptr, None)
            ctx.call(54, (P,), self.image.ptr, result=None)

    def render(self, shape, opacity):
        ctx = self.gpu.context
        params = (F*12)(*shape, opacity)
        ctx.call(48, (P, U, P, P, U, U), self.gpu.uniforms.ptr, 0, None, ref(params), 0, 0, result=None)
        ctx.call(8, (U, U, P), 0, 1, ref(self.image.ptr), result=None)
        ctx.call(33, (U, P, P), 1, ref(self.view.ptr), None, result=None)
        ctx.call(44, (U, P), 1, ref(self.viewport), result=None)
        ctx.call(13, (U, U), 3, 0, result=None)
        ctx.call(8, (U, U, P), 0, 1, ref(P()), result=None)
        ctx.call(33, (U, P, P), 0, None, None, result=None)
        hr = self.swap.call(8, (U, U), 0, 8 if self.visible else 0)
        if (hr & 0xffffffff) == 0x887A000A:  # another frame is still queued
            return False
        check(hr)
        if not self.visible:
            self.target.invoke(3, (P,), self.visual.ptr)
            self.gpu.compositor.invoke(3)
            self.visible = True
        return True

    def close(self):
        if self.visible:
            self.target.call(3, (P,), None)
            self.gpu.compositor.call(3)
            self.visible = False
        for obj in (self.image, self.visual, self.target, self.view, self.swap):
            if obj:
                obj.close()


class Relay:
    """A single, input-transparent application window outside the virtual desktop.

    While idle DWM has no source attached. Do not reuse it until the compositor
    has produced an intervening empty frame. Simultaneous events use live DWM.
    """
    def __init__(self, width, height, left, top):
        self.hwnd = self.capture = self.preview = self.gpu = None
        self.busy_until = self.stamp = 0
        self.bounds = width, height, left, top
        if left - width - 96 <= -32000 or top - height - 96 <= -32000:
            raise OSError("no safe offscreen position")
        try:
            self.gpu = Renderer()
            create = dw._user.CreateWindowExW
            create.argtypes = [U, wt.LPCWSTR, wt.LPCWSTR, U, I, I, I, I, P, P, P, P]
            create.restype = P
            dw._user.DestroyWindow.argtypes = [P]
            pos = left - width - 96, top - height - 96, width, height
            self.hwnd = create(0x08000000 | 0x80 | 0x20, "STATIC", "TaskbarZones.Surface",
                               0x80000000, *pos, None, None, None, None)
            if not self.hwnd or not dw._user.SetWindowPos(self.hwnd, P(1), *pos, 0x10 | 0x40):
                raise OSError("cannot prepare DWM surface")
            self.capture = Capture(self.gpu, self.hwnd)
            self.busy_until = time.perf_counter() + .065
        except Exception:
            self.close()
            raise

    def _discard_blank(self):
        # A one-buffer pool. Drop the frame produced by removal of the prior
        # thumbnail, and any extra compositor frames queued before this event.
        seen = False
        for _ in range(3):
            tex = self.capture.poll()
            if not tex:
                break
            tex.close()
            self.capture.release_frame()
            seen = True
        return seen

    def begin(self, hwnd, pid):
        if not self.hwnd or self.preview or time.perf_counter() < self.busy_until:
            return None
        if not self._discard_blank():
            return None
        self.preview = dw.Thumbnail(self.hwnd, hwnd, pid)
        if not self.preview.handle:
            self.release()
            return None
        w, h = self.preview.size
        scale = min(1., self.capture.size[0] / w, self.capture.size[1] / h)
        self.copy_size = max(1, round(w * scale)), max(1, round(h * scale))
        self.stamp = time.perf_counter()
        if not self.preview.place((0, 0, *self.copy_size)):
            self.release()
            return None
        return self.preview

    def receive(self, ticket, target):
        if not ticket or self.preview is not ticket or not self.capture:
            raise OSError("preview ended")
        tex = self.capture.poll()
        if not tex:
            return False
        try:
            if self.capture.stamp < int(1e7 * self.stamp):
                return False
            if not dw.allowed(ticket.hwnd, ticket.pid):
                raise OSError("preview no longer permitted")
            target.copy(tex, *self.copy_size)
            return True
        finally:
            tex.close()
            self.capture.release_frame()

    def release(self, ticket=None):
        if self.preview and (ticket is None or self.preview is ticket):
            self.preview.close()
            self.preview = None
            self.busy_until = time.perf_counter() + .055

    def close(self):
        self.release()
        if self.capture:
            self.capture.close()
            self.capture = None
        if self.hwnd:
            dw._user.DestroyWindow(self.hwnd)
            self.hwnd = None
        if self.gpu:
            self.gpu.close()
            self.gpu = None
