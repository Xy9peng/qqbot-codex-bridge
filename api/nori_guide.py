"""2026/12/30 13:53:00  Maintainers  按需用系统 Cairo 绘制 QQ 查询引导图，仅从标准输入读取纯文字。"""
import json
import math
import resource
import sys

resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
# Cairo 及中文字体映射需要约 250 MiB 虚拟地址，实际驻留内存仍受模型服务限额约束。
resource.setrlimit(resource.RLIMIT_AS, (384 << 20, 384 << 20))
import cairo


def label(ctx, text, size, x, y, width, color, bold=False, measure=False):
    """在 ctx 的 x、y 处按 size、width、color、bold 换行绘制 text，measure 时只测量，返回占用高度。"""
    ctx.select_font_face('WenQuanYi Micro Hei',cairo.FONT_SLANT_NORMAL,
                         cairo.FONT_WEIGHT_BOLD if bold else cairo.FONT_WEIGHT_NORMAL)
    ctx.set_font_size(size)
    ctx.set_source_rgb(*color)
    lines = ['']
    for char in text:
        if ctx.text_extents(lines[-1]+char)[4]>width and char not in '，。！？、：）】':
            lines.append('')
        lines[-1] += char
    step = round(size*1.45)
    if not measure:
        for i,line in enumerate(lines):
            ctx.move_to(x,y+i*step+size)
            ctx.show_text(line.strip())
    return step*len(lines)


def draw(lines, source):
    """将 lines 的首行和步骤、短来源 source 排成一张卡，写 PNG 到标准输出，无文件和网络操作。"""
    if not 2<=len(lines)<=8 or len(''.join(lines))>340 or len(source)>90:
        raise ValueError()
    navy, teal, white = (0.075,0.14,0.22),(0.00,0.44,0.40),(1,1,1)
    mint = (0.44,0.94,0.80)
    # 先测量标题和正文，长设备名或兑换条件不会与下一行重叠。
    ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_RGB24,1,1))
    top = 103+label(ctx,lines[0],40,48,72,806,white,True,True)
    heights = [42+label(ctx,t,32,127,0,728,navy,measure=True) for t in lines[1:]]
    bottom = top+sum(heights)
    if bottom>1670:
        raise ValueError()
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24,912,bottom+(78 if source else 12))
    ctx = cairo.Context(surface)
    ctx.set_source_rgb(*white)
    ctx.paint()
    ctx.set_source_rgb(*navy)
    ctx.rectangle(0,0,912,top)
    ctx.fill()
    label(ctx,'NORI    /    速查',22,48,23,500,mint,True)
    label(ctx,lines[0],40,48,72,806,white,True)
    # 序号和每一项首行对齐，图中不用聊天头像或群标识。
    y = top
    for i,(text,height) in enumerate(zip(lines[1:],heights)):
        ctx.set_source_rgb(0.89,0.97,0.95)
        ctx.arc(70,y+41,26,0,math.tau)
        ctx.fill()
        label(ctx,str(i+1),26,62,y+24,42,teal,True)
        label(ctx,text,32,127,y+17,728,navy)
        y += height
        ctx.set_source_rgb(0.88,0.91,0.93)
        ctx.rectangle(46,y-1,820,1)
        ctx.fill()
    if source:
        if label(ctx,'来源   '+source,22,48,y+21,815,teal)>50:
            raise ValueError()
    surface.write_to_png(sys.stdout.buffer)


if __name__=='__main__':
    draw(*json.loads(sys.stdin.buffer.read(8192)))
