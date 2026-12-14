"""二维码解码：多后端自动降级（zxing-cpp -> OpenCV -> pyzbar）。

pip 安装 zxing-cpp 即可覆盖绝大多数 QQ 群图片；OpenCV / pyzbar 为可选加速/兜底。
"""
from __future__ import annotations

import io
from typing import Callable

from PIL import Image, ImageOps


class QrDecodeError(RuntimeError):
    pass


def _zxing(img: Image.Image) -> list[str]:
    import zxingcpp  # type: ignore

    results = zxingcpp.read_barcodes(img)
    return [r.text for r in results if getattr(r, "text", None)]


def _opencv(img: Image.Image) -> list[str]:
    import cv2  # type: ignore
    import numpy as np  # type: ignore

    arr = cv2.cvtColor(np.array(img.convert("RGB")), cv2.COLOR_RGB2BGR)
    detector = cv2.QRCodeDetector()
    text, _pts, _straight = detector.detectAndDecode(arr)
    if text:
        return [text]
    # 多码检测
    try:
        ok, texts, _pts2, _straight2 = detector.detectAndDecodeMulti(arr)
        if ok:
            return [t for t in texts if t]
    except Exception:
        pass
    return []


def _pyzbar(img: Image.Image) -> list[str]:
    from pyzbar import pyzbar  # type: ignore

    return [d.data.decode("utf-8", errors="replace") for d in pyzbar.decode(img) if d.data]


_BACKENDS: list[tuple[str, Callable[[Image.Image], list[str]]]] = [
    ("zxing-cpp", _zxing),
    ("opencv", _opencv),
    ("pyzbar", _pyzbar),
]


def _load_variants(data: bytes) -> list[Image.Image]:
    """原图 + 灰度 + 放大图（小尺寸二维码直接识别率低）。"""
    img = Image.open(io.BytesIO(data))
    try:
        img.seek(0)  # GIF 只取第一帧
    except Exception:
        pass
    img = ImageOps.exif_transpose(img).convert("RGB")
    variants = [img]
    w, h = img.size
    if max(w, h) < 900:
        scale = 3 if max(w, h) < 400 else 2
        variants.append(img.resize((w * scale, h * scale), Image.LANCZOS))
    variants.append(img.convert("L"))
    return variants


def decode_qr_bytes(data: bytes) -> list[str]:
    """解码图片字节流中的所有二维码/条码文本（去重，保持顺序）。"""
    if not data:
        raise QrDecodeError("图片内容为空")
    try:
        variants = _load_variants(data)
    except Exception as e:
        raise QrDecodeError(f"无法解析图片: {e}") from e

    texts: list[str] = []
    tried = 0
    last_errors: list[str] = []
    for name, fn in _BACKENDS:
        try:
            # 先确认后端可用
            fn(variants[-1].crop((0, 0, 1, 1)))
        except ImportError:
            last_errors.append(f"{name}: 未安装")
            continue
        except Exception:
            pass  # 后端可用，只是空白图没识别到
        tried += 1
        for variant in variants:
            try:
                for t in fn(variant):
                    t = (t or "").strip()
                    if t and t not in texts:
                        texts.append(t)
            except Exception as e:  # 单张失败不影响其他
                last_errors.append(f"{name}: {e}")
        if texts:
            break

    if not texts:
        if tried == 0:
            raise QrDecodeError("没有可用的二维码解码库，请执行: pip install zxing-cpp pillow")
        raise QrDecodeError("未能从图片中识别出二维码（可能不是二维码、被压缩模糊或仅含小程序码）")
    return texts


def decode_qr_file(path: str) -> list[str]:
    with open(path, "rb") as f:
        return decode_qr_bytes(f.read())
