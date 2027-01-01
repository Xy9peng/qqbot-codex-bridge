"""2026/12/30 12:06:24  Maintainers  用系统图片库在独立限额进程解码 QQ 图片，输出去掉元数据的静态图。"""
# 2026/12/30 12:26:39  Maintainers  群表情保留 GIF 动画，所有画面合成一张独立的审核预览。
import math
import resource
import sys

resource.setrlimit(resource.RLIMIT_CPU, (3, 3))
resource.setrlimit(resource.RLIMIT_AS, (288 << 20, 288 << 20))
import gi
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf, GLib

limit = 420 if sys.argv[1:] == ['sticker'] else 1280
raw = sys.stdin.buffer.read(5242881)
kind = next(t for sig,t in [(b'\xff\xd8\xff','jpeg'),(b'\x89PNG\r\n\x1a\n','png'),(b'GIF8','gif')]
            if raw.startswith(sig))
if len(raw)>5242880:
    sys.exit(1)


def resize(loader, width, height):
    """按原图 width、height 设置 loader 的缩放目标，像素数异常立即终止本进程，不返回数据。"""
    if min(width,height)<1 or max(width,height)>16000 or width*height>16000000:
        import os
        os._exit(1)
    ratio = min(1, limit/max(width,height))
    loader.set_size(max(1,round(width*ratio)),max(1,round(height*ratio)))


def clean_gif(data):
    """按 GIF 块边界检查 data，返回保留画面、透明度、时序及循环的字节和帧数，异常时拒绝收藏。"""
    if data[:6] not in (b'GIF87a',b'GIF89a'):
        raise ValueError()
    width = int.from_bytes(data[6:8],'little')
    height = int.from_bytes(data[8:10],'little')
    if not min(width,height) or max(width,height)>16000 or width*height>16000000:
        raise ValueError()
    # 跳过全局调色板。只按长度跨过压缩子块，不在压缩数据中搜索分隔符。
    pos = 13 + ((6 << (data[10]&7)) if data[10]&128 else 0)
    kept = bytearray(data[:pos])
    frames = 0
    while pos<len(data):
        start = pos
        marker = data[pos]
        if marker==0x3b and frames:
            return bytes(kept)+b';',frames
        if marker==0x2c:
            frames += 1
            if frames>196 or frames*width*height>44000000:
                raise ValueError()
            x,y,w,h = [int.from_bytes(data[pos+i:pos+i+2],'little') for i in (1,3,5,7)]
            if not min(w,h) or x+w>width or y+h>height:
                raise ValueError()
            flags = data[pos+9]
            pos += 11 + ((6 << (flags&7)) if flags&128 else 0)
        elif marker==0x21 and data[pos+1] in (0xf9,0xff,0xfe):
            pos += 2
        else:
            raise ValueError()
        while data[pos]:
            pos += data[pos]+1
        pos += 1
        block = data[start:pos]
        if marker==0x2c or (block.startswith(b'\x21\xf9\x04') and len(block)==8):
            kept.extend(block)
        elif len(block)==19 and block.startswith((b'\x21\xff\x0bNETSCAPE2.0\x03\x01',b'\x21\xff\x0bANIMEXTS1.0\x03\x01')):
            kept.extend(block)
        elif block.startswith(b'\x21\xf9'):
            raise ValueError()
    raise ValueError()


def preview(animation, count):
    """按 animation 的实际延时依次绘制 count 帧，返回 JPEG 审核图；任何帧无法显示时终止。"""
    cols = math.ceil(math.sqrt(count))
    rows = math.ceil(count/cols)
    side = min(360,1792//cols)
    sheet = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB,False,8,cols*side,rows*side)
    sheet.fill(0xffffffff)
    clock = GLib.TimeVal()
    clock.tv_sec = 1
    iterator = animation.get_iter(clock)
    elapsed = 0
    for i in range(count):
        if i:
            clock.tv_sec = 1+elapsed//1000
            clock.tv_usec = (elapsed%1000)*1000
            if not iterator.advance(clock):
                raise ValueError()
        frame = iterator.get_pixbuf()
        ratio = side/max(frame.get_width(),frame.get_height())
        w,h = max(1,int(frame.get_width()*ratio)),max(1,int(frame.get_height()*ratio))
        x,y = (i%cols)*side+(side-w)//2,(i//cols)*side+(side-h)//2
        frame.composite(sheet,x,y,w,h,x,y,ratio,ratio,GdkPixbuf.InterpType.BILINEAR,255)
        elapsed += iterator.get_delay_time()
    ok, encoded = sheet.save_to_bufferv('jpeg',['quality'],['88'])
    if not ok:
        raise ValueError()
    return encoded


frames = 0
if kind=='gif' and sys.argv[1:]==['sticker']:
    raw,frames = clean_gif(raw)
decoder = GdkPixbuf.PixbufLoader.new_with_type(kind)
decoder.connect('size-prepared',resize)
decoder.write(raw)
decoder.close()
if frames>1:
    # 仅经隔离进程的二进制管道交给模型服务，原 GIF 不进入提示词和对话历史。
    review = preview(decoder.get_animation(),frames)
    sys.stdout.buffer.write(len(raw).to_bytes(4,'big')+raw+review)
    sys.exit(0)
picture = decoder.get_pixbuf().apply_embedded_orientation()
if max(picture.get_width(),picture.get_height())>limit:
    ratio = limit/max(picture.get_width(),picture.get_height())
    picture = picture.scale_simple(max(1,int(picture.get_width()*ratio)),
                                   max(1,int(picture.get_height()*ratio)),GdkPixbuf.InterpType.BILINEAR)
# 只复制像素，舍弃原图的 EXIF、注释和隐藏帧。透明背景合成白色。
canvas = GdkPixbuf.Pixbuf.new(GdkPixbuf.Colorspace.RGB,False,8,picture.get_width(),picture.get_height())
canvas.fill(0xffffffff)
picture.composite(canvas,0,0,canvas.get_width(),canvas.get_height(),0,0,1,1,GdkPixbuf.InterpType.NEAREST,255)
if sys.argv[1:]==['gradient']:
    tile = canvas.scale_simple(9,8,GdkPixbuf.InterpType.BILINEAR)
    buf = tile.get_pixels()
    diffs = []
    for y in range(8):
        offset = tile.get_rowstride()*y
        row = [sum(buf[i:i+3]) for i in range(offset,offset+27,3)]
        diffs.extend(b-a for a,b in zip(row,row[1:]))
    code = sum(1<<k for k,d in enumerate(diffs) if d>0)
    if sum(abs(d)>24 for d in diffs)>=16 and 8<=bin(code).count('1')<=56:
        sys.stdout.write(format(code,'016x'))
    sys.exit()
ok, encoded = canvas.save_to_bufferv('jpeg',['quality'],['88'])
# 2026/12/30 16:03:00  Maintainers  仅对超出 QQ 点图预算的公开作品缩放，每次从原画布取样。
if sys.argv[1:] == ['art']:
    for target in (1024, 800, 600, 440):
        if not ok or len(encoded)<=290000:
            break
        ratio = target/max(canvas.get_width(),canvas.get_height())
        if ratio>=1:
            continue
        preview_art = canvas.scale_simple(max(1,round(canvas.get_width()*ratio)),
                                          max(1,round(canvas.get_height()*ratio)),GdkPixbuf.InterpType.BILINEAR)
        ok, encoded = preview_art.save_to_bufferv('jpeg',['quality'],['85'])
if ok:
    sys.stdout.buffer.write(encoded)
