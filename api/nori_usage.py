"""2026/12/28 12:51:46  Maintainers  依据 Responses 估算赠送额度，只持久化日期、金额、计数和提醒状态。"""
import datetime as dt
import fcntl
from functools import wraps
import json
import os
import secrets
import time
import re
import unicodedata
from decimal import Decimal
from pathlib import Path

BEIJING = dt.timezone(dt.timedelta(hours=8))
USD = 1_000_000_000
# OpenAI Standard 每 token 纳美元，依次为普通输入、缓存命中、输出。
RATES = {
    'gpt-6.3-astra': (8000,400,40000), 'gpt-6.2-astra': (8000,400,40000),
    'gpt-6.2-sol': (2000,100,10000), 'gpt-6.1-sol': (2000,100,10000),
    'gpt-6-astra': (10000,1000,50000), 'gpt-6-sol': (2000,200,10000),
    'gpt-5.6-sol': (5000,500,30000), 'gpt-5.5': (5000,500,30000),
    'gpt-5.4': (2500,250,15000), 'gpt-5.4-mini': (750,75,4500),
    'gpt-5.4-nano': (200,20,1250)
}
TIP = '主人可私聊官方 Nori 发送「校准额度 剩余美元 YYYY-MM-DD」，日期填到期日。'
QUERY = re.compile(
    r'(?:请你?|麻烦你?)?(?:帮我)?(?:查询|查一下|查看|查查|查|看看|看一下|显示|获取)?'
    r'(?:现在|目前|当前|今天|今日)?(?:我的|我们的)?(?:openai)?(?:api)?(?:的)?'
    r'(?:现在|目前|当前|今天|今日)?(?:赠送|赠金|可用)?'
    r'(?:(?:剩余)?(?:余额|额度|用量|费用|消耗|剩余)(?:还)?(?:剩余|剩下|剩|有|用了|是)?(?:多少|多少美元|多少钱)?'
    r'|还?(?:剩下?|有)多少(?:钱|美元|额度|余额|可用额度|剩余额度)|用了多少钱)(?:了|呢|啊)?')


def command(text):
    """规范化 text，返回查询、校准原文或空串，不更改数据。"""
    raw = unicodedata.normalize('NFKC',text).strip().lower().lstrip('/')
    if re.match(r'校准\s*(?:api\s*)?(?:余额|额度)',raw):
        return raw
    s = re.sub(r'\s+','',raw).rstrip('?!。')
    return 'query' if QUERY.fullmatch(s) or re.fullmatch(r'(?:openai)?api还?(?:剩下?|有)多少了?',s) else ''


IMAGE_MODEL = 'gpt-image-2.5-flare'


def alerts():
    return (os.getenv('NORI_IMAGE_NOTICE_USD')=='5'
            and os.getenv('NORI_IMAGE_PRICE')=='flare-standard-5-8-30'
            and os.getenv('NORI_IMAGE_MODEL')==IMAGE_MODEL)


def serialized(operation):
    """固定锁文件覆盖整个读改写过程。替换 usage.json 不会替换锁的 inode。"""
    @wraps(operation)
    def run(*args,**kwargs):
        root = os.getenv('NORI_PREFS')
        if not root:
            return operation(*args,**kwargs)
        fd = os.open(str(Path(root)/'usage.lock'),os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX)
            return operation(*args,**kwargs)
        finally:
            os.close(fd)
    return run


# 最新一档待核对时保留非票据标记，旧版读到后也不会重投该档。
UNCONFIRMED = 'unconfirmed'
CLAIM_SECONDS = 300


def next_notice(book):
    pending = book.get('alert_unknown_usd',[])
    return max(book.get('notified_usd',0),pending[-1] if pending else 0)+5


def archive_notice(book,amount):
    book.setdefault('alert_unknown_usd',[]).append(amount)
    book['alert_id'] = UNCONFIRMED
    book.pop('alert_until',None)


@serialized
def threshold(action,token):
    """每次只领一档。锁内落盘，锁外发送。只有匹配的票据能确认或拒绝。"""
    if not alerts() or not os.getenv('NORI_PREFS'):
        return None
    try:
        budget()
    except ValueError:
        return None
    path,book = load(dt.datetime.now(BEIJING).date().isoformat())
    due = next_notice(book)
    active = book.get('alert_id')
    now = time.time()
    if action=='take':
        if active and active!=UNCONFIRMED:
            # 崩溃遗留的票据（含没有期限的旧版票据）投递结果未知，永不自动重发。
            if now<book.get('alert_until',0):
                return None
            archive_notice(book,due)
            due += 5
            if book.get('image_total',0)<due*USD:
                save(path,book)
                return None
        if book.get('image_total',0)<due*USD or book.get('retry_at',0)>now:
            return None
        book.pop('retry_at',None)
        book['alert_id'] = secrets.token_hex(16)
        book['alert_until'] = now+CLAIM_SECONDS
        save(path,book)
        return dict(amount=due,token=book['alert_id'])
    if (not token or token!=active or active==UNCONFIRMED
            or action not in ('sent','rejected','unknown')):
        return False
    del book['alert_id']
    book.pop('alert_until',None)
    if action=='sent':
        book['notified_usd'] = due
    elif action=='rejected':
        book['retry_at'] = now+300
        if due>book.get('notified_usd',0)+5:
            book['alert_id'] = UNCONFIRMED
    else:
        archive_notice(book,due)
    save(path,book)
    return True


def budget():
    if os.getenv('NORI_IMAGE_MODEL')!=IMAGE_MODEL or os.getenv('NORI_IMAGE_PRICE')!='flare-standard-5-8-30':
        raise ValueError()
    limit = os.getenv('NORI_IMAGE_DAILY_LIMIT','')
    amounts = [os.getenv('NORI_IMAGE_'+k+'_USD','') for k in ('DAILY','RESERVE')]
    if os.getenv('NORI_IMAGE_NOTICE_USD'):
        if not alerts() or limit or any(amounts):
            raise ValueError()
        return None
    if not re.fullmatch('(?:[1-9]|1[0-9]|20)',limit) or not all(re.fullmatch(r'\d{1,3}(?:\.\d{1,4})?',a) for a in amounts):
        raise ValueError()
    cap,hold = (int(Decimal(a)*USD) for a in amounts)
    if not 0<hold<=cap:
        raise ValueError()
    return int(limit),cap,hold


@serialized
def hold(kind):
    """在共享账本锁内写入尝试次数和生图待确认标志。进程异常退出后不自动补单。"""
    today = dt.datetime.now(BEIJING).date().isoformat()
    path,b = load(today)
    if kind=='puzzle':
        if b.get('puzzle',0)>=60:
            raise ValueError()
    elif kind=='image':
        limits = budget()
        if b.get('image_pending') or b.get('exhausted'):
            raise ValueError()
        if limits is not None:
            count,cap,amount = limits
            if (b.get('image',0)>=count or b.get('image_cost',0)+amount>cap
                    or b['missing'] or b.get('expires','')<=today or b.get('balance',0)-b['cost']<amount):
                raise ValueError()
        b['image_pending'] = True
    else:
        raise ValueError()
    b[kind] = b.get(kind,0)+1
    save(path,b)


def image_cost(result):
    u = result['usage']
    breakdown = u['input_tokens_details']
    x,y,z = breakdown['text_tokens'],breakdown['image_tokens'],u['output_tokens']
    parts = u.get('output_tokens_details',{'image_tokens':z})
    if (any(type(k)!=int or k<0 for k in (x,y,z,u['input_tokens'],u['total_tokens']))
            or x+y!=u['input_tokens'] or z==0 or x+y+z!=u['total_tokens']
            or breakdown.get('cached_tokens') or parts.get('text_tokens',0)!=0 or parts.get('image_tokens')!=z
            or result.get('service_tier') not in (None,'standard','default')):
        raise ValueError()
    return 5000*x+8000*y+30000*z,x+y+z,0


def estimate(model, result):
    """按 model 与 result 返回纳美元、总 token 和搜索次数，未知价格或无效用量拒绝计价。"""
    if model==IMAGE_MODEL:
        return image_cost(result)
    inp, hit, out = RATES[model]
    usage = result['usage']
    details = usage.get('input_tokens_details') or {}
    count, generated = usage['input_tokens'], usage['output_tokens']
    cached, written = details.get('cached_tokens',0), details.get('cache_write_tokens',0)
    long_write = (details.get('cache_write_tokens_details') or {}).get('ttl_12h_tokens',0)
    if (any(type(n)!=int or n<0 for n in (count,generated,cached,written,long_write))
            or cached+written>count or long_write>written
            or result.get('service_tier') not in (None,'default','auto','standard')):
        raise ValueError()
    if count>272000 and model not in ('gpt-5.4-mini','gpt-5.4-nano'):
        inp,hit,out = 2*inp,2*hit,3*out//2
    # 普通输入排除缓存读取和写入，输出中已含推理 token。
    cost = (count-cached-written)*inp + cached*hit + generated*out
    cost += (written+long_write)*inp*5//4
    searches = sum(item['type']=='web_search_call' for item in result['output'])
    return cost + searches*10_000_000, count+generated, searches


def load(day):
    """读取模型服务的私有账本，按北京时间 day 切日，返回路径和内存数据。"""
    path = Path(os.environ['NORI_PREFS'])/'usage.json'
    book = json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(cost=0,missing=0)
    if book.get('day')!=day:
        book.update(day=day,puzzle=0,image=0,image_cost=0,today=0,calls=0,tokens=0,searches=0,unknown=0)
    return path,book


def save(path, book):
    """调用方持有稳定的文件锁。先同步内容，再替换文件并同步父目录。"""
    temp = path.with_suffix('.tmp')
    with temp.open('w',encoding='utf-8') as stream:
        json.dump(book,stream)
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(path)
    directory = os.open(str(path.parent),os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


@serialized
def record(model, result):
    """累计 model 的一次 result，None 仅记官方用尽提示，不存正文和标识。"""
    if 'NORI_PREFS' not in os.environ:
        return
    path,b = load(dt.datetime.now(BEIJING).date().isoformat())
    if result is None:
        b['exhausted'] = dt.datetime.now(BEIJING).strftime('%Y-%m-%d %H:%M')
        save(path,b)
        return
    if model==IMAGE_MODEL:
        b['image_pending'] = False
    b['calls'] += 1
    try:
        cost,tokens,searches = estimate(model,result)
    except (KeyError,TypeError,ValueError,AttributeError):
        b['missing'] += 1
        b['unknown'] += 1
        if model==IMAGE_MODEL:
            b['image_unknown'] = b.get('image_unknown',0)+1
    else:
        if model==IMAGE_MODEL:
            b['image_total'] = b.get('image_total',0)+cost
            b['image_cost'] = b.get('image_cost',0)+cost
        b['today'] += cost
        b['cost'] += cost
        b['tokens'] += tokens
        b['searches'] += searches
    save(path,b)


@serialized
def reply(request, private, *, calibrate=False):
    """核对 request 角色及 private 来源，返回额度说明。只有已验证的校准入口可以修改金额。"""
    cmd = command(request['text'])
    if not cmd:
        return None
    if not private or request.get('level') not in (2,3):
        return '仅主人或有效管理员可在私聊查询额度，群内不显示金额。'
    if cmd!='query' and (request['level']!=3 or not calibrate):
        return '仅主人在官方私聊中可校准额度。'
    now = dt.datetime.now(BEIJING)
    today = now.date().isoformat()
    path,b = load(today)
    if cmd!='query':
        match = re.fullmatch(r'校准\s*(?:api\s*)?(?:余额|额度)\s+(?:us)?\$?([0-9]{1,7}(?:\.[0-9]{1,4})?)\s+([0-9]{4}-[0-9]{2}-[0-9]{2})',cmd)
        try:
            if not match or dt.date.fromisoformat(match[2])<=now.date():
                raise ValueError()
        except ValueError:
            return '未修改，请填写非负金额和未来的有效日期。'+TIP
        b.update(balance=int(Decimal(match[1])*USD),expires=match[2],stamp=now.strftime('%Y-%m-%d %H:%M'),
                 cost=0,missing=0,exhausted=None,image_pending=False)
        save(path,b)
    lines = []
    if request.get('level')==3 and alerts():
        due = next_notice(b)
        lines.append('生图累计估算 {:.5f} 美元，下一档 {} 美元。'.format(
            b.get('image_total',0)/USD,due))
        lines.append('最近确认受理 {} 美元档。'.format(b['notified_usd']) if b.get('notified_usd')
                     else '暂无确认受理的费用提醒。')
        if b.get('image_unknown'):
            lines.append('另有 {} 次生图缺少明细，未计入累计。'.format(b['image_unknown']))
        pending = b.get('alert_unknown_usd',[])
        if pending:
            lines.append('回执待核对共 {} 档，最近为 {} 美元，不自动重发。'.format(
                len(pending),'、'.join(map(str,pending[-5:]))))
        if b.get('alert_id') and b['alert_id']!=UNCONFIRMED:
            lines.append('{} 美元档回执待核对，未重复发送。'.format(due))
        elif b.get('retry_at'):
            lines.append('{} 美元档曾被明确拒绝，等待重试。'.format(due))

        lines.append('官方端只供查询，主动提醒仅由已授权的 OneBot 处理。')
    if b.get('image_pending'):
        lines.append('生图结果待核对，暂停余额估算。')
    elif b.get('exhausted'):
        lines.append(b['exhausted']+' OpenAI 返回额度用尽，请核对官网并重新校准。')
    elif 'balance' not in b:
        lines.append('API 赠送额度尚未校准。')
    elif today>=b['expires']:
        lines.append('已到标注的到期日 '+b['expires']+'，请核对官网并重新校准。')
    elif b['missing']:
        lines.append('有 {} 次请求缺少计费明细，暂停估算余额，请重新校准。'.format(b['missing']))
    else:
        remaining = max(0,b['balance']-b['cost'])
        lines.append('API 赠送额度预计剩余 {:.4f} 美元，到期日 {}'.format(remaining/USD,b['expires']))
        if private:
            lines.append('{} 校准 {:.2f} 美元，之后 Nori 估算使用 {:.4f} 美元'.format(b['stamp'],b['balance']/USD,b['cost']/USD))
    lines.append('今日已记录 {} 次，{} tokens，搜索 {} 次，估算 {:.4f} 美元{}'.format(
        b['calls'],b['tokens'],b['searches'],b['today']/USD,'（部分明细缺失）' if b['unknown'] else ''))
    lines.append('仅计 Nori，实际余额以 OpenAI 官网为准。')
    if request.get('level')==3 and calibrate:
        lines.extend([TIP,'https://platform.openai.com/settings/organization/billing/credit-grants'])
    return '\n'.join(lines)
