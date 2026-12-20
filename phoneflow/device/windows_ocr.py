"""Local Windows OCR on a bounded image region. No image or text cache."""

import asyncio
from contextlib import closing

from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import (
    BitmapAlphaMode, BitmapBounds, BitmapDecoder, BitmapPixelFormat, BitmapTransform,
    ColorManagementMode, ExifOrientationMode,
)
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream


async def _recognize(png, region):
    engine = OcrEngine.try_create_from_language(Language("zh-Hans-CN"))
    if engine is None:
        return []
    with closing(InMemoryRandomAccessStream()) as stream:
        with closing(DataWriter(stream)) as writer:
            writer.write_bytes(png)
            await writer.store_async()
            writer.detach_stream()
        stream.seek(0)
        decoder = await BitmapDecoder.create_async(stream)
        x, y, w, h = region
        width, height = decoder.pixel_width, decoder.pixel_height
        crop = BitmapTransform()
        crop.bounds = BitmapBounds(int(x * width), int(y * height), int(w * width), int(h * height))
        bitmap = await decoder.get_software_bitmap_async(
            BitmapPixelFormat.BGRA8, BitmapAlphaMode.IGNORE, crop,
            ExifOrientationMode.IGNORE_EXIF_ORIENTATION, ColorManagementMode.DO_NOT_COLOR_MANAGE)
        with closing(bitmap):
            result = await engine.recognize_async(bitmap)
            return ["".join(word.text for word in line.words) for line in result.lines]


def recognize(png, region, timeout):
    async def run():
        return await asyncio.wait_for(_recognize(png, region), timeout)
    return asyncio.run(run())
