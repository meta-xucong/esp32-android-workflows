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


async def _recognize(png, region, language):
    engine = OcrEngine.try_create_from_language(Language(language))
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
            lines = []
            for line in result.lines:
                rects = [word.bounding_rect for word in line.words]
                if not rects:
                    continue
                left, top = min(r.x for r in rects), min(r.y for r in rects)
                right = max(r.x + r.width for r in rects)
                bottom = max(r.y + r.height for r in rects)
                point = (int(x * width) + int((left + right) / 2),
                         int(y * height) + int((top + bottom) / 2))
                text = line.text if language == "en-US" else "".join(w.text for w in line.words)
                lines.append((text.strip(), point))
            return lines


def locations(png, region, timeout, language="zh-Hans-CN"):
    async def run():
        return await asyncio.wait_for(_recognize(png, region, language), timeout)
    return asyncio.run(run())


def recognize(png, region, timeout):
    return [text for text, _ in locations(png, region, timeout)]


def pixels(png, timeout):
    """Decode BGRA bytes for bounded visual recognition, never on disk."""
    async def decode():
        from winrt.windows.storage.streams import Buffer
        with closing(InMemoryRandomAccessStream()) as stream:
            with closing(DataWriter(stream)) as writer:
                writer.write_bytes(png)
                await writer.store_async()
                writer.detach_stream()
            stream.seek(0)
            decoder = await BitmapDecoder.create_async(stream)
            w,h=decoder.pixel_width,decoder.pixel_height
            if not (0<w<=3600 and 0<h<=3600):
                raise ValueError("Invalid mobile screenshot size")
            bitmap=await decoder.get_software_bitmap_async(BitmapPixelFormat.BGRA8,BitmapAlphaMode.IGNORE)
            with closing(bitmap):
                data=Buffer(w*h*4)
                data.length=w*h*4
                bitmap.copy_to_buffer(data)
                return w,h,bytes(memoryview(data))
    async def run():
        return await asyncio.wait_for(decode(),timeout)
    return asyncio.run(run())


def recovery_jpeg(png,timeout,cap=80000):
    """Resize a foreground capture in memory for one bounded vision request."""
    async def encode():
        from winrt.windows.graphics.imaging import BitmapEncoder
        from winrt.windows.storage.streams import DataReader
        with closing(InMemoryRandomAccessStream()) as source:
            with closing(DataWriter(source)) as writer:
                writer.write_bytes(png)
                await writer.store_async()
                writer.detach_stream()
            source.seek(0)
            decoder=await BitmapDecoder.create_async(source)
            w,h=decoder.pixel_width,decoder.pixel_height
            if not (0<w<=3600 and 0<h<=3600):raise ValueError("Invalid screenshot size")
            for width in (640,480,360):
                scale=min(1,width/w,1500/h)
                transform=BitmapTransform()
                transform.scaled_width=max(1,int(w*scale))
                transform.scaled_height=max(1,int(h*scale))
                bitmap=await decoder.get_software_bitmap_async(
                    BitmapPixelFormat.BGRA8,BitmapAlphaMode.IGNORE,transform,
                    ExifOrientationMode.IGNORE_EXIF_ORIENTATION,ColorManagementMode.DO_NOT_COLOR_MANAGE)
                with closing(bitmap),closing(InMemoryRandomAccessStream()) as out:
                    encoder=await BitmapEncoder.create_async(BitmapEncoder.jpeg_encoder_id,out)
                    encoder.set_software_bitmap(bitmap)
                    await encoder.flush_async()
                    if out.size<=cap:
                        with closing(DataReader(out.get_input_stream_at(0))) as reader:
                            count=await reader.load_async(out.size)
                            data=bytearray(count)
                            reader.read_bytes(data)
                        return bytes(data)
        raise ValueError("Screenshot exceeds vision request budget")
    async def run():
        return await asyncio.wait_for(encode(),timeout)
    return asyncio.run(run())
