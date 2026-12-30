"""2026/12/28 12:51:46  Maintainers  依据 Responses 估算赠送额度，只持久化日期、金额和计数。"""
import datetime as dt
import json
import os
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


def estimate(model, result):
    """按 model 与 result 返回纳美元、总 token 和搜索次数，未知价格或无效用量拒绝计价。"""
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
        book.update(day=day,today=0,calls=0,tokens=0,searches=0,unknown=0)
    return path,book


def save(path, book):
    """在串行服务中原子更新 path 的汇总 book，无返回值。"""
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(book),encoding='utf-8')
    temp.replace(path)


def record(model, result):
    """累计 model 的一次 result，None 仅记官方用尽提示，不存正文和标识。"""
    if 'NORI_PREFS' not in os.environ:
        return
    path,b = load(dt.datetime.now(BEIJING).date().isoformat())
    if result is None:
        b['exhausted'] = dt.datetime.now(BEIJING).strftime('%Y-%m-%d %H:%M')
        save(path,b)
        return
    b['calls'] += 1
    try:
        cost,tokens,searches = estimate(model,result)
    except (KeyError,TypeError,ValueError,AttributeError):
        b['missing'] += 1
        b['unknown'] += 1
    else:
        b['today'] += cost
        b['cost'] += cost
        b['tokens'] += tokens
        b['searches'] += searches
    save(path,b)


def reply(request, private):
    """核对 request 角色及 private 来源，返回额度说明。只有主人私聊校准可写入余额。"""
    cmd = command(request['text'])
    if not cmd:
        return None
    if request.get('level')!=3:
        return '仅主人可以查询 API 额度。'
    now = dt.datetime.now(BEIJING)
    today = now.date().isoformat()
    path,b = load(today)
    if cmd!='query':
        if not private:
            return '群聊不能校准。'+TIP
        match = re.fullmatch(r'校准\s*(?:api\s*)?(?:余额|额度)\s+(?:us)?\$?([0-9]{1,7}(?:\.[0-9]{1,4})?)\s+([0-9]{4}-[0-9]{2}-[0-9]{2})',cmd)
        try:
            if not match or dt.date.fromisoformat(match[2])<=now.date():
                raise ValueError()
        except ValueError:
            return '未修改，请填写非负金额和未来的有效日期。'+TIP
        b.update(balance=int(Decimal(match[1])*USD),expires=match[2],stamp=now.strftime('%Y-%m-%d %H:%M'),
                 cost=0,missing=0,exhausted=None)
        save(path,b)
    lines = []
    if b.get('exhausted'):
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
    if private:
        lines.extend([TIP,'https://platform.openai.com/settings/organization/billing/credit-grants'])
    return '\n'.join(lines)
