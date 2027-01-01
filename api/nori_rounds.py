"""群猜图。只接受模型生成的有限几何指令，不执行文本、脚本或 SVG。"""
import base64
import json
import math
import re
import secrets
import struct
import threading
import time
import zlib
from collections import deque

CATEGORIES = '动物 植物 水果 美食 日用品 交通 自然 建筑 乐器 运动'.split()
CONTROL = re.compile(r'(?:开始|玩|来一局)?(?:你画我猜|画图猜词|你画大家猜)(.*)|下一题|再来一局|再来一题')
WORD = re.compile(r'[\u4e00-\u9fff]{1,8}')
GUESS = re.compile(r'(?:抢答|我猜是?|答案是?|是不是|猜一下)[:： ]*([\u4e00-\u9fff]{1,8})[吗吧？?！!]*')
RULES = ('为群聊实时设计一个全年龄看图猜词谜题，画常见具体事物。不可涉及真人、私密内容、'
         '性化、暴力或文字图案。仅输出 JSON 对象，字段 answer 为1到8个汉字，aliases 为至多3个中文同义词，'
         'strokes 为3到32个数组。坐标整数0到99。每组为折线 ["line",x,y,x,y,...] 最多20点，'
         '或椭圆 ["oval",左,上,右,下]。主体清晰，使用大部分画布。避免近期答案和相似构图。')


def draw(raw):
    doc = json.loads(raw)
    if not isinstance(doc,dict) or set(doc)!={'answer','aliases','strokes'}:
        raise ValueError()
    aliases,strokes = doc['aliases'],doc['strokes']
    if not (type(aliases) is list and len(aliases)<=3 and type(strokes) is list and 3<=len(strokes)<=32):
        raise ValueError()
    words = [doc['answer'],*aliases]
    for word in words:
        if not isinstance(word,str) or not WORD.fullmatch(word) or re.search(
                '裸|性|成人|私密|尸|血|毒品|恐怖|暴力|色情|枪|仇恨|内衣|儿童|人体|器官|偷拍',word):
            raise ValueError()
    pixels = bytearray([255])*160000
    cells = set()

    def dot(x,y):
        x,y = round(4*x)+2,round(4*y)+2
        cells.add((x//16,y//16))
        for row in range(y-1,y+2):
            index = row*400+x
            pixels[index-1:index+2] = b'\x00'*3

    for path in strokes:
        if not isinstance(path,list) or not 5<=len(path)<=41 or len(path)%2==0:
            raise ValueError()
        mode,*v = path
        if any(type(n)!=int or not 0<=n<=99 for n in v):
            raise ValueError()
        if mode=='oval' and len(v)==4:
            x,y,a,b = v
            if x>=a or y>=b:
                raise ValueError()
            for i in range(1280):
                angle = math.tau*i/1280
                dot((x+a+(a-x)*math.cos(angle))/2,(y+b+(b-y)*math.sin(angle))/2)
        elif mode=='line':
            for j in range(0,len(v)-2,2):
                x,y,a,b = v[j:j+4]
                steps = max(abs(x-a),abs(y-b))*4
                if not steps:
                    raise ValueError()
                for k in range(steps+1):
                    dot(x+(a-x)*k/steps,y+(b-y)*k/steps)
        else:
            raise ValueError()
    if len(cells)<18 or len(cells)>460:
        raise ValueError()

    def chunk(name,data):
        return struct.pack('>I',len(data))+name+data+struct.pack('>I',zlib.crc32(name+data))

    scan = b''.join(b'\0'+pixels[n:n+400] for n in range(0,len(pixels),400))
    png = (b'\x89PNG\r\n\x1a\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',400,400,8,0,0,0,0))+
           chunk(b'IDAT',zlib.compress(scan))+chunk(b'IEND',b''))
    return set(words),cells,base64.b64encode(png).decode('ascii')


class Lobby:
    def __init__(self):
        self.rooms = {}
        self.lock = threading.RLock()
        self.workers = threading.BoundedSemaphore(2)

    def dispatch(self,room,player,req,create):
        if not room:
            return None
        text = req.get('text','').strip().strip('。！!')
        now = time.monotonic()
        direct = req.get('direct') is True
        with self.lock:
            for key in list(self.rooms):
                if self.rooms[key]['idle']<=now:
                    del self.rooms[key]
            r = self.rooms.get(room)
            if req['op']=='round_ack':
                if not r or not r.get('pending') or r['pending']!=req.get('ticket') or r['owner']!=player:
                    return False
                r['pending'] = None
                accepted = req.get('accepted') is True and now<r['deadline'] and bool(r.get('words'))
                r['deadline'] = now+90 if accepted else 0
                if accepted:
                    r['recent'].append((r['words'],r['cells']))
                return accepted
            active = r and now<r['deadline']
            if direct and text in ('猜图积分','我的猜图积分','你画我猜积分'):
                score = r['scores'].get(player,0) if r else 0
                return {'note':f'你在本群累计 {score} 分'}
            if direct and text in ('结束猜图','结束你画我猜'):
                if not active:
                    return {'note':'当前没有猜图回合'}
                if r['owner']!=player and req.get('level',0)<2:
                    return {'note':'仅发起人或管理员能结束本轮'}
                r.update(deadline=0,pending=None)
                return {'note':'猜图已结束','closed':True}
            command = CONTROL.fullmatch(text) if direct else None
            if not command:
                if not active or r.get('pending'):
                    return None
                explicit = GUESS.fullmatch(text)
                answer = explicit[1] if explicit else text
                if answer not in r['words']:
                    if not explicit:
                        return None
                    if r['hint'].get(player,0)>now or len(r['hint'])>=128:
                        return {}
                    r['hint'][player] = now+5
                    return {'note':'还没猜中'}
                r.update(deadline=0,idle=now+3600)
                scores = r['scores']
                if player not in scores and len(scores)>=256:
                    scores.pop(next(iter(scores)))
                scores[player] = scores.get(player,0)+1
                return {'note':f'抢答正确！你在本群累计 {scores[player]} 分','closed':True}
            if active:
                return {'note':'本群已有回合正在进行'}
            if not r and command[1] is None:
                return None
            if r and now<r['next']:
                return {'note':'请间隔 20 秒再开下一题'}
            if not r and len(self.rooms)>=128:
                return {'note':'房间暂满'}
            options = (command[1] or '').strip()
            category = next((x for x in CATEGORIES if x in options),None)
            difficulty = next((x for x in ('简单','普通','困难') if x in options),None)
            if options.replace(category or '','').replace(difficulty or '','').strip(' ，,不限'):
                return {'note':'例如「你画我猜 动物 简单」，主题可选'+'、'.join(CATEGORIES)}
            r = r or dict(scores={},recent=deque(maxlen=16))
            topic = req.get('category')
            if command[1] is None:
                category,difficulty = r['category'],r['difficulty']
            category = category or (topic if topic in CATEGORIES else '不限')
            ticket = secrets.token_hex(16)
            if not self.workers.acquire(False):
                return {'note':'出题服务繁忙'}
            self.rooms[room] = r
            r.update(owner=player,pending=ticket,deadline=now+60,idle=now+3600,hint={},words=None,
                     category=category,difficulty=difficulty or '普通',next=now+20)
            spec = dict(theme=category,difficulty=r['difficulty'],nonce=secrets.token_hex(6),
                        avoid=[sorted(w) for w,_ in r['recent']])
        try:
            words,cells,png = draw(create(spec))
            with self.lock:
                if r['pending']!=ticket or time.monotonic()>=r['deadline']:
                    return {'note':'旧回合已过期'}
                if any(words & old or len(cells & seen)>=0.82*len(cells | seen) for old,seen in r['recent']):
                    raise ValueError()
                r.update(words=words,cells=cells)
                return {'sketch':png,'ticket':ticket}
        except Exception:
            with self.lock:
                if r['pending']==ticket:
                    r.update(deadline=0,pending=None)
            return {'note':'未取得合格的新题，请检查额度或稍后再试。没有自动重试'}
        finally:
            self.workers.release()
