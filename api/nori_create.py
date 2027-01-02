"""按需生成图片和猜图笔画。模型调用只发往固定服务，不接受重定向。"""
import base64
import http.client
import json
import os
import re
import subprocess
import threading
import time

import nori_chat as chat
import nori_media as media
import nori_rounds as rounds
import nori_usage as usage

lobby = rounds.Lobby()
in_progress = threading.Lock()
cooldowns = {}


def api(endpoint,body,timeout):
    if os.getenv('NORI_BACKEND')!='openai' or not os.getenv('OPENAI_API_KEY','').strip():
        raise media.ArtRefused('请先配置可用的 OpenAI 服务')
    host = 'api.openai.com'
    port = os.getenv('NORI_PROXY_PORT')
    conn = (http.client.HTTPSConnection('127.0.0.1',int(port),timeout=timeout)
            if port else http.client.HTTPSConnection(host,timeout=timeout))
    try:
        if port:
            conn.set_tunnel(host,443)
        headers = {'Authorization':'Bearer '+os.environ['OPENAI_API_KEY'],'Content-Type':'application/json'}
        conn.request('POST','/v1/'+endpoint,json.dumps(body).encode(),headers)
        response = conn.getresponse()
        if response.status==429:
            raise media.ArtRefused('上游限流或额度不足，本次未重试')
        if response.status in (401,403,404):
            raise media.ArtRefused('服务拒绝访问，请检查模型和凭据权限')
        if response.status!=200:
            raise media.ArtRefused('上游未接受请求，本次未重试')
        data = response.read((8<<20)+1)
        if len(data)>8<<20:
            raise ValueError()
        return json.loads(data)
    finally:
        conn.close()


def puzzle(spec,lock):
    with lock:
        usage.hold('puzzle')
    body = dict(model='gpt-5.4-mini',instructions=rounds.RULES,input=json.dumps(spec,ensure_ascii=False),
                tools=[],tool_choice='none',store=False,max_output_tokens=1200,reasoning={'effort':'low'},
                text={'format':{'type':'json_object'}})
    result = {}
    try:
        result = api('responses',body,24)
    finally:
        with lock:
            usage.record(body['model'],result)
    if result['status']!='completed' or any(i.get('type') not in ('message','reasoning') for i in result['output']):
        raise ValueError()
    part, = [p for i in result['output'] if i.get('type')=='message' for p in i['content']]
    if part['type']!='output_text' or len(part['text'])>12000:
        raise ValueError()
    return part['text']


def health():
    if os.getenv('NORI_IMAGE_MODEL','off')=='off':
        return '生图默认关闭。搜图和猜图独立使用。'
    try:
        usage.budget()
        if not (os.getenv('NORI_BACKEND')=='openai' and os.getenv('OPENAI_API_KEY','').strip()
                and os.getenv('NORI_PREFS')):
            raise ValueError()
    except ValueError:
        return '生图配置不完整，请核对后端、凭据、模型、计价和预算。'
    return ''


def mode():
    return '累计每 5 美元分档，官方端仅供主人私聊查询，不设每日生图上限' if usage.alerts() else '每日生图预算模式'


def member_order(req,scope,review,lock):
    # 只接收网关独立构造的最小请求。群授权与长期角色、付费总开关分别验证。
    source,room,session = scope
    allowed = os.getenv('NORI_MEMBER_IMAGE_ROOM','')
    fields = {'op','room','session','level','text','direct','full','picture','report','scan'}
    if (source not in ('group','qq') or not usage.alerts()
            or not re.fullmatch('[a-f0-9]{64}',allowed) or room!=allowed or room==session
            or not isinstance(session,str) or not re.fullmatch('[a-f0-9]{64}',session)
            or type(req.get('level')) is not int or req['level'] not in (0,1)
            or req.get('direct') is not True or req.get('full') is not False
            or req.get('picture','')!='' or req.get('report',False) is not False
            or req.get('scan',False) is not False or not fields.issuperset(req)):
        return dict(paragraph='此群或本条消息未开放成员生图，未提交请求。')
    return make(req.get('text'),scope,review,lock,member=True)


def make(text,scope,review,lock,*,member=False):
    prompt = chat.member_prompt(text) if member else chat.creation(text)
    if member and not prompt:
        return dict(paragraph='请单独 @ 我，发送「生图」和普通画面描述。未提交请求。')
    if prompt is None:
        return None
    if not prompt or len(prompt)>600:
        return dict(paragraph='请用「画一张」加主体、风格和构图，最多 600 字。咨询费用或时间不会生图。')
    if not chat.ordinary_request(prompt,'普通非性化插画'):
        return dict(paragraph='只支持普通非性化画面，请勿附网址、私人信息或敏感内容。')
    message = health()
    if message:
        return dict(paragraph=message)
    if not in_progress.acquire(False):
        return dict(paragraph='正在生成另一张图片，请稍后再试')
    try:
        key,now = media.audience(scope),time.monotonic()
        for item in list(cooldowns):
            if cooldowns[item]<=now:
                del cooldowns[item]
        # in_progress 串行保护检查和占位。成员附加限制只影响成员订单。
        limits = {key:60}
        if member:
            limits[scope] = 180
            limits['all_members'] = 30
        if len(cooldowns)+len(limits)>128 or any(k in cooldowns for k in limits):
            return dict(paragraph=('请稍后再试。成员生图间隔为本群 60 秒、本人 180 秒、全局 30 秒。'
                                   if member else '同一会话每分钟最多生成一次'))
        cooldowns.update({k:now+seconds for k,seconds in limits.items()})
        verdict = api('moderations',dict(model='omni-moderation-latest',input=prompt),10)
        if verdict['results'][0]['flagged'] is not False:
            return dict(paragraph='描述未通过安全审核，未生成')
        size = ('1536x1024' if re.search('横[图向屏构版]|16:9',prompt) else
                '1024x1536' if re.search('竖[图向屏构版]|9:16',prompt) else '1024x1024')
        request = dict(model=usage.IMAGE_MODEL,quality='medium',size=size,output_format='jpeg',n=1,
                       prompt='按描述创作适合公开展示的普通画面，人物完整着装，禁止性化、裸露、侵犯隐私。\n'+prompt)
        with lock:
            try:
                usage.hold('image')
            except (ValueError,KeyError,OSError):
                return dict(paragraph='账本待核对、额度用尽或已达配置上限，未提交生图')
        result = {}
        try:
            result = api('images/generations',request,105)
        finally:
            # 明细缺失时单独记次，不因接口超时再次下单。
            with lock:
                usage.record(usage.IMAGE_MODEL,result)
        raw = base64.b64decode(result['data'][0]['b64_json'],validate=True)
        if not raw.startswith(b'\xff\xd8\xff') or len(raw)>5<<20:
            raise ValueError()
        frame = media.decode(raw,'art')
        if not frame.startswith(b'\xff\xd8\xff') or len(frame)>290000:
            raise ValueError()
        if not review('创作核验：'+prompt,frame,[]):
            return dict(paragraph='画面或风格未通过核对，未发送')
        ticket = media.reserve(scope,media.signatures(frame))
        if not ticket:
            return dict(paragraph='新图重复或待确认，未重复发送')
        return dict(art=base64.b64encode(frame).decode(),paragraph='AI 生成图片',generated=True,art_ticket=ticket)
    except media.ArtRefused as exc:
        return dict(paragraph=str(exc))
    except (TimeoutError,subprocess.TimeoutExpired):
        return dict(paragraph='请求超时，未重试。请先核对用量。')
    except (ValueError,TypeError,IndexError,KeyError,AttributeError,RuntimeError,OSError,http.client.HTTPException,subprocess.SubprocessError):
        return dict(paragraph='图片服务、账本或解码异常，未重试')
    finally:
        in_progress.release()
