"""Local Windows OCR on a bounded image region. No image or text cache."""

import asyncio
from contextlib import closing

# WinRT is optional. Import only at native execution, so offline adapters can
# load and replace this interface without installing Windows-only packages.
# A native call without WinRT still raises ImportError; never synthesize text,
# pixels or receipts on unsupported hosts.


async def _recognize(png, region, language):
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import (
        BitmapAlphaMode, BitmapBounds, BitmapDecoder, BitmapPixelFormat, BitmapTransform,
        ColorManagementMode, ExifOrientationMode,
    )
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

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
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapDecoder, BitmapPixelFormat
        from winrt.windows.storage.streams import Buffer,DataWriter,InMemoryRandomAccessStream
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
        from winrt.windows.graphics.imaging import BitmapAlphaMode,BitmapDecoder,BitmapEncoder,BitmapPixelFormat,BitmapTransform,ExifOrientationMode,ColorManagementMode
        from winrt.windows.storage.streams import DataReader,DataWriter,InMemoryRandomAccessStream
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


def region_jpeg(w,h,data,rect,timeout,cap=60000,*,detailed=False,compact=False):
    """Encode only a selected rectangle of in-memory BGRA pixels, not the screen."""
    left,top,right,bottom=rect
    if not (0<=left<right<=w<=3600 and 0<=top<bottom<=h<=3600 and len(data)==w*h*4):
        raise ValueError("Invalid preview rectangle")
    async def encode():
        from winrt.windows.graphics.imaging import BitmapAlphaMode,BitmapEncoder,BitmapPixelFormat
        from winrt.windows.storage.streams import DataReader,InMemoryRandomAccessStream
        rw,rh=right-left,bottom-top
        dimensions=((1080,2200),(960,1800),(800,1500),(640,1200),(640,900),(480,900),(360,900)) if detailed else ((640,900),(480,900),(360,900))
        if compact:
            from winrt.windows.graphics.imaging import BitmapPropertySet,BitmapTypedValue
            from winrt.windows.foundation import PropertyType,PropertyValue
            options=BitmapPropertySet()
            options.insert("ImageQuality",BitmapTypedValue(PropertyValue.create_single(.65),PropertyType.SINGLE))
            dimensions=((448,920),(368,800),(304,680),(256,560),(208,480),(160,360))
        for bound,height in dimensions:
            scale=min(1,bound/rw,height/rh)
            dx,dy=max(1,int(rw*scale)),max(1,int(rh*scale))
            xs=[left+i*rw//dx for i in range(dx)]
            result=bytearray(dx*dy*4)
            for y in range(dy):
                row=(top+y*rh//dy)*w*4
                at=y*dx*4
                for x in xs:
                    result[at:at+4]=data[row+x*4:row+x*4+4];at+=4
            with closing(InMemoryRandomAccessStream()) as out:
                encoder=await BitmapEncoder.create_async(BitmapEncoder.jpeg_encoder_id,out,*([options] if compact else []))
                encoder.set_pixel_data(BitmapPixelFormat.BGRA8,BitmapAlphaMode.IGNORE,dx,dy,96,96,result)
                await encoder.flush_async()
                if out.size<=cap:
                    with closing(DataReader(out.get_input_stream_at(0))) as reader:
                        count=await reader.load_async(out.size);buffer=bytearray(count);reader.read_bytes(buffer)
                    return bytes(buffer)
        raise ValueError("Preview image exceeds budget")
    async def run():return await asyncio.wait_for(encode(),timeout)
    return asyncio.run(run())
