"""对实际像素着色器做离屏测量。输入仅为创建于内存中的纯白方块，不调用窗口捕获。"""
from __future__ import annotations

from contextlib import ExitStack
import ctypes as c
from pathlib import Path
import statistics
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PySide6.QtCore import QRect
from app.d3d import U, F, P, BGRA8, ref
from app.genie import Funnel
from app.gpu_genie import Renderer, Target


class Sink:
    """离屏目标无需 Present。"""
    @staticmethod
    def call(*args):
        return 0


def sample_pixels(stack, renderer, width, height, shape):
    # 只读测试脚本自己创建的固定颜色纹理。
    gpu, ctx = renderer.device, renderer.context

    def create(w, h, staging=False):
        options = [3, 0, 0x20000, 0] if staging else [0, 32, 0, 0]
        desc = (U*11)(w, h, 1, 1, BGRA8, 1, 0, *options)
        return stack.enter_context(gpu.get(5, (P, P), ref(desc), None))

    texture = create(32, 32)
    with gpu.get(9, (P, P), texture.ptr, None) as view:
        ctx.call(50, (P, P), view.ptr, ref((F*4)(1, 1, 1, 1)), result=None)
    dest = create(width, height)
    preview = Target.__new__(Target)
    preview.gpu, preview.swap, preview.visible = renderer, Sink(), True
    preview.viewport = (F*6)(0, 0, width, height, 0, 1)
    preview.view = stack.enter_context(gpu.get(9, (P, P), dest.ptr, None))
    preview.copy(texture, 32, 32)
    stack.callback(preview.image.close)
    assert preview.render(shape, 1.)
    probe = create(width, height, True)
    ctx.call(47, (P, P), probe.ptr, dest.ptr, result=None)
    mapped = (P*2)()
    ctx.invoke(14, (P, U, U, U, P), probe.ptr, 0, 1, 0, ref(mapped))
    try:
        pitch = mapped[1] & 0xffffffff
        raw = c.string_at(mapped[0], pitch*height)
        return [raw[y*pitch+3:y*pitch+4*width:4] for y in range(height)]
    finally:
        ctx.call(15, (P, U), probe.ptr, 0, result=None)


def evaluate(image, shape):
    origin, sign, left, width, lead, trail, remain, pinch, mouth, tip, horizontal = shape
    errors, partial = [], 0
    start_error, last = [], None
    for i in range(len(image[0]) if horizontal else len(image)):
        a = ((i+.5) - origin)*sign
        if not trail + 2 < a < lead - 2:
            continue
        z = a/lead
        f = z*z*(3-2*z)*pinch
        center = (left + width / 2)*(1-f) + mouth*f
        half = .5*(width*(1-f) + tip*f)
        row = bytes(r[i] for r in image) if horizontal else image[i]
        for k, edge in enumerate((center - half, center + half)):
            if not 3 < edge < len(row)-3:
                continue
            # 一侧从外向内提取 50% 覆盖位置，对比解析曲线。
            index = int(edge)
            region = row[index-3:index+4]
            partial += int(any(0 < v < 255 for v in region))
            crossings = []
            for x in range(index-3, index+3):
                v, w = row[x:x+2]
                if min(v, w) <= 127.5 <= max(v, w):
                    crossings.append(x+.5+(127.5-v)/(w-v))
            assert len(crossings) == 1, (i, region, edge, k)
            actual = crossings[0]
            errors.append(abs(actual-edge))
            if k == 0:
                if last is not None:
                    start_error.append(abs(last-actual))
                last = actual
    assert len(errors) > 40
    assert max(errors) < .22 and partial / len(errors) > .98
    return len(errors), partial, max(errors), statistics.mean(errors), max(start_error)


def main():
    with ExitStack() as stack:
        gpu = Renderer()
        stack.callback(gpu.close)
        width, height = 2560, 1440
        case = Funnel(QRect(0, 0, width, 1392), QRect(1267, 1394, 26, 26), "bottom")
        cases = [(case, .46), (case, .67), (Funnel(QRect(302, 120, 1680, 1000),
                                                         QRect(49, 1300, 28, 28), "left"), .53),
                 (Funnel(QRect(300, 280, 1760, 1100), QRect(1460, 25, 24, 24), "top"), .37),
                 (Funnel(QRect(300, 280, 1680, 1020), QRect(2490, 550, 24, 24), "right"), .51)]
        for curve, t in cases:
            with ExitStack() as frame:
                shape = curve.shape(t)
                alpha = sample_pixels(frame, gpu, width, height, shape)
                count, partial, worst, average, step = evaluate(alpha, shape)
                print(f"t={t} horizontal={curve.horizontal} sign={curve.sign} edges={count} "
                      f"AA={partial} max_error={worst:.4f}px mean={average:.4f}px max_step={step:.4f}px")
        print("PASS. GPU alpha coverage of synthetic data only.")


if __name__ == "__main__":
    main()
