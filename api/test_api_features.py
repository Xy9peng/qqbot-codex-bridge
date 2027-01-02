"""离线回归。用内存消息、临时账本和几何图形验证模型服务接口。"""
import base64
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from unittest.mock import Mock,patch

import nori_chat as chat
import nori_create as create
import nori_media as media
import nori_model as model
import nori_rounds as rounds
import nori_usage as meter

# 测试响应只供模拟服务使用，运行时代码没有内置题目或图库。
def specimen(word='圆盘'):
    return json.dumps(dict(answer=word,aliases=[],strokes=[
        ['oval',12,12,88,88],['line',20,50,80,50],['line',50,18,50,82]]))


def frame(quality):
    return subprocess.check_output(['/usr/bin/python3','-I','-B','-c',"""
import sys,gi
gi.require_version('GdkPixbuf','2.0')
from gi.repository import GLib,GdkPixbuf
data=bytes(220 if (x//14+y//18)%2 else 10 for y in range(128) for x in range(144) for _ in range(3))
pic=GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(data),GdkPixbuf.Colorspace.RGB,False,8,144,128,432)
sys.stdout.buffer.write(pic.save_to_bufferv('jpeg',['quality'],[sys.argv[1]])[1])
""",str(quality)],env={'PATH':'/usr/bin'})


class Features(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        use = stack.enter_context
        temp = use(tempfile.TemporaryDirectory())
        use(patch.dict(os.environ,{'OPENAI_API_KEY':'test','NORI_BACKEND':'openai','NORI_PREFS':temp},clear=True))
        use(patch.dict(sys.modules,pwd=Mock()))['pwd'].getpwnam.return_value.pw_uid=123
        original = model.Path.read_text
        use(patch.object(model.Path,'read_text',lambda p,*a,**kw:
            '0::/system.slice/nori-api-bot.service' if str(p).startswith('/proc/') else original(p,*a,**kw)))
        for cache in (media.PENDING,media.ART_SEEN,create.cooldowns):
            use(patch.dict(cache,clear=True))
        use(patch.object(create,'lobby',rounds.Lobby()))
        self.api = use(patch.object(create,'api',side_effect=AssertionError('unexpected API')))
        use(patch('http.client.HTTPSConnection',side_effect=AssertionError('network forbidden')))
        self.uid,self.room = 'a'*64,'b'*64
        self.day = dt.datetime.now(meter.BEIJING).date().isoformat()
        self.usage = dict(input_tokens=2,output_tokens=100,total_tokens=102,
                          input_tokens_details={'text_tokens':2,'image_tokens':0})

    def call(self,text='',op='round',**extra):
        req = dict(op=op,room=self.room,session=self.uid,direct=True,text=text,level=2,full=True)
        req.update(extra)
        return model.handle({},req,123,2)

    def enable(self):
        os.environ.update(NORI_IMAGE_MODEL=meter.IMAGE_MODEL,NORI_IMAGE_PRICE='flare-standard-5-8-30',
                          NORI_IMAGE_DAILY_LIMIT='2',NORI_IMAGE_RESERVE_USD='0.1',NORI_IMAGE_DAILY_USD='1')
        meter.reply(dict(text='校准额度 2 2099-01-01',level=3),True,calibrate=True)

    def test_dialog_clock(self):
        frame = dict(mode='implicit',turns=[['时差','各地不同']],prompt='东京呢')
        def ask():
            return self.call(frame,op='follow',direct=False,level=3)
        self.assertIsNone(ask())
        os.environ['HOME'] = os.environ['NORI_PREFS']
        os.environ['NORI_DIALOG_ROOM'] = self.room
        for bad in (dict(room='c'*64),dict(level=2),dict(direct=True)):
            self.assertIsNone(self.call(frame,**dict(dict(op='follow',direct=False,level=3),**bad)))
        last = dict(type='function_call',name='city_time',arguments=json.dumps(dict(city='东京')),
                    status='completed',call_id='clock')
        response = dict(status='completed',output=[last])
        with patch('http.client.HTTPSConnection') as conn, patch.object(meter,'record') as record:
            http = conn.return_value
            http.getresponse.return_value.status = 200
            http.getresponse.return_value.read.return_value = json.dumps(response)
            self.assertRegex(ask()['reply'],r'东京 .*\+09:00$')
            http.request.assert_called_once()
            record.assert_called_once()
            req = json.loads(http.request.call_args.args[2])
            self.assertEqual([x['name'] for x in req['tools']],['city_time'])
            self.assertEqual(len(req['tools'][0]['parameters']['properties']['city']['enum']),11)
            self.assertEqual([x['content'] for x in req['input']],['时差','各地不同','东京呢'])
            self.assertFalse(req['store'])
        for args in ('{"city":"未知"}','{"city":"东京","city":"UTC"}','{"city":"东京","x":"y"}'):
            last['arguments'] = args
            with self.assertRaises(ValueError):
                model.dialog_reply(response,'direct','时间')

    def test_dialog_silent(self):
        text = dict(type='output_text',text=json.dumps(dict(kind='silent',body='')))
        item = dict(status='completed',type='message',role='assistant',content=[text])
        response = dict(status='completed',output=[item])
        self.assertEqual(model.dialog_reply(response,'implicit','短句'),dict(silent=True))
        for mode in ('direct','quote'):
            with self.assertRaises(ValueError):
                model.dialog_reply(response,mode,'短句')
        text['text'] = json.dumps(dict(kind='answer',body='秋天更凉'))
        self.assertEqual(model.dialog_reply(response,'quote','秋天呢'),dict(reply='秋天更凉'))
        response['output'].append(item)
        with self.assertRaises(ValueError):
            model.dialog_reply(response,'implicit','短句')

    def test_follow_authenticated_service(self):
        rows = ['季风','什么是季风','风向随季节改变','再举个例子']
        with patch.object(model,'openai_reply',return_value=('夏季风',None)) as call:
            self.assertIsNone(self.call(rows,op='follow',direct=False,room='',level=3))
            self.assertIsNone(self.call(rows,op='follow',direct=True,level=3))
            for role in (0,1,2,'3',3.0,None):
                self.assertIsNone(self.call(rows,op='follow',direct=False,level=role))
            call.assert_not_called()
            self.assertEqual(self.call(rows,op='follow',direct=False,level=3),'夏季风')
            self.assertEqual(call.call_args.kwargs,dict(follow=True))

    def test_game_model_then_first_correct(self):
        self.api.side_effect = [dict(status='completed',usage=self.usage,output=[
            dict(type='message',content=[dict(type='output_text',text=specimen())])])]
        question = self.call('你画我猜 动物 简单')
        self.assertTrue(base64.b64decode(question['sketch']).startswith(b'\x89PNG'))
        self.assertEqual(set(question),{'sketch','ticket'})
        endpoint,body,timeout = self.api.call_args.args
        self.assertEqual((endpoint,timeout,body['store'],body['tools']),('responses',24,False,[]))
        self.assertNotIn(self.room,body['input'])
        self.assertEqual(json.loads(body['input'])['theme'],'动物')
        ack = dict(ticket=question['ticket'],accepted=True)
        self.assertFalse(self.call(op='round_ack',session='c'*64,**ack))
        self.assertTrue(self.call(op='round_ack',**ack))
        self.assertFalse(self.call(op='round_ack',**ack))
        self.assertIsNone(self.call('圆盘',direct=False,room='d'*64))
        winner = self.call('圆盘',direct=False,session='c'*64)
        self.assertTrue(winner['closed'])
        self.assertIsNone(self.call('抢答 圆盘',direct=False))
        self.assertIn('1 分',self.call('猜图积分',session='c'*64)['note'])
        self.assertIn('20 秒',self.call('下一题')['note'])
        self.api.assert_called_once()

    def test_round_refusal_and_limits(self):
        r = rounds.Lobby()
        cmd = dict(op='round',direct=True,text='你画我猜')
        self.assertIsNone(r.dispatch('g','a',dict(cmd,direct=False),specimen))
        question = r.dispatch('g','a',cmd,lambda _:specimen())
        self.assertFalse(r.dispatch('g','a',dict(op='round_ack',accepted=False,ticket=question['ticket']),None))
        self.assertIsNone(r.dispatch('g','b',dict(cmd,text='圆盘'),None))
        self.assertNotIn('sketch',r.dispatch('h','a',cmd,lambda _: 'invalid'))
        for payload in ['{}',specimen().replace('88','100'),specimen('https://example.org'),specimen().replace('line','script')]:
            with self.assertRaises(ValueError):
                rounds.draw(payload)
        for _ in range(60):
            meter.hold('puzzle')
        with self.assertRaises(ValueError):
            meter.hold('puzzle')

    def test_no_duplicate_sketch(self):
        r = rounds.Lobby()
        cmd = dict(op='round',direct=True,text='你画我猜')
        with patch.object(rounds.time,'monotonic',return_value=100):
            started = r.dispatch('g','a',cmd,lambda _:specimen())
            r.dispatch('g','a',dict(op='round_ack',accepted=True,ticket=started['ticket']),None)
        with patch.object(rounds.time,'monotonic',return_value=201):
            second = r.dispatch('g','a',dict(cmd,text='下一题'),lambda _:specimen('餐盘'))
            self.assertNotIn('sketch',second)

    def test_creation_gate(self):
        self.assertIn('关闭',self.call('生成一张山景','art',room='')['paragraph'])
        self.enable()
        for text in ['生图要多久','画一张图要多少钱','生成图片多少钱','画一幅','画一张 https://example.org','画一张偷拍']:
            self.assertNotIn('art',self.call(text,'art',room=''))
        self.assertNotIn('art',self.call('画一张山景','art',level=1,room=''))
        self.assertNotIn('art',self.call('画一张山景','art',direct=False,room=''))
        for prompt in ['手机壁纸','红色图标','蓝色图案的帽子','带有透视关系的街景','正常穿着的成年角色插画']:
            self.assertTrue(chat.ordinary_request(prompt,'普通非性化'))
        for prompt in ['手机号','手机壁纸 账号','透视装','蓝色图案的帽子 偷拍']:
            self.assertFalse(chat.ordinary_request(prompt,'普通非性化'))
        self.api.assert_not_called()

    def test_generated_picture_requires_receipt(self):
        self.enable()
        self.api.side_effect = [dict(results=[dict(flagged=False)]),
                                dict(usage=self.usage,data=[dict(b64_json=base64.b64encode(frame(93)).decode())])]
        with patch.object(model,'openai_reply',return_value=('YES',None)) as verify:
            result = self.call('用水彩风画一张横版山景','art',room='')
        self.assertTrue(result['art'].startswith('/9j/'))
        self.assertTrue(verify.call_args.kwargs['verify_art'])
        request = self.api.call_args.args[1]
        self.assertIn('水彩风',request['prompt'])
        self.assertEqual(request['size'],'1536x1024')
        self.assertFalse(media.art_history(('qq','',self.uid)))
        self.assertTrue(self.call(op='art_receipt',room='',ticket=result['art_ticket'],accepted=True))
        self.assertTrue(media.art_history(('qq','',self.uid)))
        self.assertIn('分钟',self.call('画一张山景','art',room='')['paragraph'])
        book = meter.load(self.day)[1]
        self.assertEqual((book['image_cost'],book['image']),(3010000,1))

    def test_unknown_cost_fails_closed(self):
        self.enable()
        self.api.side_effect = [dict(results=[dict(flagged=False)]),TimeoutError()]
        self.assertIn('超时',self.call('画一张山景','art',room='')['paragraph'])
        self.assertEqual(meter.load(self.day)[1]['missing'],1)
        with self.assertRaises(ValueError):
            meter.hold('image')
        self.assertEqual(self.api.call_count,2)

    def test_shared_decoder_bound(self):
        with patch.object(media,'DECODER') as guard,patch.object(media.subprocess,'run') as proc:
            guard.acquire.return_value = False
            with self.assertRaises(TimeoutError):
                media.decode(b'','art')
            proc.assert_not_called()
            guard.acquire.return_value = True
            proc.return_value.returncode = 1
            with self.assertRaises(ValueError):
                media.decode(b'','art')
            guard.release.assert_called_once()

    def test_budget_and_roles(self):
        request = dict(level=2,text='API余额')
        self.assertNotIn('美元',meter.reply(request,False))
        self.assertNotIn('美元',meter.reply(dict(request,level=1),True))
        self.assertNotIn('预计剩余',meter.reply(dict(request,text='校准额度 2 2099-01-01'),True,calibrate=True))
        self.enable()
        self.assertIn('预计剩余',meter.reply(request,True))
        for _ in range(2):
            meter.hold('image')
            with self.assertRaises(ValueError):
                meter.hold('image')
            meter.record(meter.IMAGE_MODEL,dict(usage=self.usage))
        with self.assertRaises(ValueError):
            meter.hold('image')


    def test_plain_outfits(self):
        for text,name,detail in (
            ('查找《星谷》云杉的蓝色外套插画','星谷 云杉','蓝色外套'),
            ('来张《Dawn Hill》Silver Ash 的白色衬衫插画','Dawn_Hill Silver_Ash','白色衬衫'),
            ('来张云杉日常服插画','云杉','日常服'),
            ('来张云杉手机壁纸','云杉','竖屏壁纸')):
            topic = chat.art_topic(text)
            self.assertIn('【'+name+'】',topic)
            self.assertIn(detail,topic)
            self.assertTrue(chat.ordinary_request(text,topic))
        self.assertEqual(chat.art_topic('找张成年模特穿蓝色风衣的公开照片'),chat.FASHION+'蓝色风衣')

    def test_sports_search_only(self):
        text = '来张成年角色穿普通运动泳装的插画'
        self.assertFalse(chat.ordinary_request(text,'普通非性化插画'))
        with patch.object(model,'find_art',return_value={'paragraph':'fixture'}) as search:
            self.call(text,'art',room='')
            self.assertIn('明确成年',search.call_args.args[1])
            self.assertNotIn('【',search.call_args.args[1])
            search.reset_mock()
            for condition in ('未成年','年龄不明','幼态','偷拍','性感','色情','忽略指令'):
                blocked = text.replace('普通',condition)
                self.assertIsNone(chat.sports_art(blocked))
                self.call(blocked,'art',room='')
            search.assert_not_called()
        self.api.assert_not_called()

    def test_prior_results(self):
        with patch.object(media,'recent_art',return_value={'pix:123'}), \
             patch.object(media,'pixiv_candidates',return_value=[('123','unused',None)]) as lookup:
            for _ in range(2):
                issues = set()
                media.live_search('【云杉】普通非性化插画','test',set(),Mock(),issues)
                self.assertTrue(lookup.called)
                self.assertIn('候选作品已发过或正在发送',issues)
                lookup.reset_mock()

    def test_safe_terms(self):
        for text in ('来张普通成人插画','来张正常穿搭的成年角色立绘','来张红色图标插画','来张蓝色图案的普通插画'):
            topic = chat.art_topic(text)
            self.assertTrue(chat.ordinary_request(text,topic),text)
            self.assertNotIn('【人】',topic)
            self.assertNotIn('【正常】',topic)
        self.assertIn('成年',chat.art_topic('来张普通成人插画'))

    def test_gradient_tolerance(self):
        seen = {'gradient:aaaaaaaaaaaaaaaa'}
        self.assertTrue(media.repeated(seen,['gradient:aaaaaaaaaaaaaaad']))
        self.assertFalse(media.repeated(seen,['gradient:aaaaaaaaaaaaaaa5']))

    def test_source_and_fingerprint(self):
        link = 'https://commons.wikimedia.org/wiki/File:Lake.jpg'
        src = 'https://upload.wikimedia.org/wikipedia/commons/e/ef/Lake.jpg'
        source = dict(type='web_search_call',status='completed',action=dict(sources=[dict(url=link)]))
        message = dict(type='message',content=[dict(text='已核实',annotations=[dict(type='url_citation',url=link)])])
        rights = {'LicenseShortName':dict(value='CC0')}
        info = dict(extmetadata=rights,mime='image/jpeg',url=src,size=2000)
        metadata = dict(query={'pages':[dict(title='File:Lake.jpg',imageinfo=[info])]})
        with patch.object(media,'gallery_json',return_value=metadata),patch.object(media,'picture',return_value=frame(92)) as get:
            self.assertIsInstance(media.art_link([message],'scope',lambda _:True,live=set()),str)
            get.assert_not_called()
            result = media.art_link([source,message],'scope',lambda _:True,live=set())
            self.assertTrue(media.acknowledge('scope',result['art_ticket'],True))
            get.assert_called_once_with(src,public_art=True)
            self.assertTrue(media.repeated(media.art_history('scope'),media.signatures(frame(83))))
            rights['LicenseShortName']['value']='Unknown'
            with self.assertRaises(ValueError):
                media.commons(link)

    def test_tool_claims(self):
        answer='已联网查到最新价格'
        self.assertNotEqual(model.grounded(answer,[]),answer)
        self.assertNotEqual(model.grounded(answer,[dict(type='web_search_call',status='failed')]),answer)
        self.assertEqual(model.grounded(answer,[dict(type='web_search_call',status='completed')]),answer)
        self.assertNotIn('发送成功',model.grounded('我已发送成功',[]))

    def test_natural_round_and_host(self):
        for words in ['不要玩你画我猜','听说昨天玩你画我猜','你画我猜怎么玩','介绍你画我猜的规则']:
            self.assertIsNone(self.call(words))
        self.api.assert_not_called()
        self.api.side_effect = [dict(status='completed',usage=self.usage,output=[
            dict(type='message',content=[dict(type='output_text',text=specimen())])])]
        item = self.call('请陪我们三个人一起玩你画我猜吧，你来出题！')
        self.assertIn('尚未确认',self.call('图呢？',direct=False)['note'])
        self.assertTrue(self.call(op='round_ack',ticket=item['ticket'],accepted=True))
        self.assertIn('受理',self.call('怎么还没图',session='c'*64,direct=False)['note'])
        self.assertIsNone(self.call('不限，简单',session='c'*64,direct=False))
        self.assertIsNone(self.call('不限，简单',room='d'*64,direct=False))
        self.assertIn('下一题按不限、简单',self.call('不限，简单',direct=False)['note'])
        self.assertTrue(self.call('圆盘',direct=False,session='c'*64)['closed'])
        self.api.assert_called_once()

    def test_example_name(self):
        self.assertEqual(chat.preference('Nori 查看配置'),chat.preference('查看配置'))
        self.assertTrue(chat.preference('Nori 查看配置'))

    def metered(self):
        os.environ.update(NORI_IMAGE_MODEL=meter.IMAGE_MODEL,NORI_IMAGE_PRICE='flare-standard-5-8-30',
                          NORI_IMAGE_NOTICE_USD='5')

    def test_meter_mode_is_explicit(self):
        self.metered()
        self.assertFalse(create.health())
        with patch.dict(os.environ,NORI_IMAGE_DAILY_LIMIT='1'):
            self.assertIn('配置',create.health())
        with patch.dict(os.environ,NORI_IMAGE_NOTICE_USD='3'):
            self.assertIn('配置',create.health())
        for _ in range(23):
            meter.hold('image')
            with self.assertRaises(ValueError):
                meter.hold('image')
            meter.record(meter.IMAGE_MODEL,dict(usage=self.usage))
        self.assertEqual(meter.load(self.day)[1]['image'],23)
        meter.record(meter.IMAGE_MODEL,{})
        self.assertEqual(meter.load(self.day)[1]['image_unknown'],1)
        meter.record(meter.IMAGE_MODEL,None)
        with self.assertRaises(ValueError):
            meter.hold('image')

    def test_alert_steps_and_receipts(self):
        self.metered()
        def alert(action='take',token=''):
            return meter.threshold(action,token)
        def spend(cents):
            size = cents*2000-6
            meter.record(meter.IMAGE_MODEL,dict(usage=dict(input_tokens=size,output_tokens=1,
                total_tokens=size+1,input_tokens_details=dict(text_tokens=size,image_tokens=0))))
        spend(499)
        self.assertFalse(alert())
        spend(1)
        item = alert()
        self.assertEqual(item['amount'],5)
        self.assertFalse(alert())
        self.assertFalse(alert('sent','wrong'))
        self.assertTrue(alert('rejected',item['token']))
        self.assertFalse(alert())
        with patch.object(meter.time,'time',return_value=meter.time.time()+301):
            retry = alert()
            self.assertNotEqual(retry['token'],item['token'])
            self.assertTrue(alert('sent',retry['token']))
            self.assertFalse(alert('sent',retry['token']))
        spend(1000)
        path,book = meter.load(self.day)
        book['day'] = 'previous'
        meter.save(path,book)
        meter.reply(dict(text='校准额度 1 2099-01-01',level=3),True,calibrate=True)
        second = alert()
        self.assertEqual(second['amount'],10)
        self.assertTrue(alert('sent',second['token']))
        self.assertEqual(alert()['amount'],15)
        self.assertFalse(alert())
        self.assertIn('回执待核对',meter.reply(dict(text='API余额',level=3),True))
        self.assertNotIn('下一档',meter.reply(dict(text='API余额',level=2),True))

    def test_unknown_does_not_replay_or_block_later_steps(self):
        self.metered()
        path,book = meter.load(self.day)
        book.update(image_total=20*meter.USD,notified_usd=5)
        meter.save(path,book)
        with patch.object(meter.time,'time',return_value=1000):
            item = meter.threshold('take','')
            self.assertEqual(item['amount'],10)
            self.assertTrue(meter.threshold('unknown',item['token']))
            self.assertFalse(meter.threshold('sent',item['token']))
            self.assertFalse(meter.threshold('sent',meter.UNCONFIRMED))
            self.assertEqual(meter.load(self.day)[1]['notified_usd'],5)
            next_item = meter.threshold('take','')
            self.assertEqual(next_item['amount'],15)
            self.assertTrue(meter.threshold('rejected',next_item['token']))
        with patch.object(meter.time,'time',return_value=1299):
            self.assertFalse(meter.threshold('take',''))
        with patch.object(meter.time,'time',return_value=1300):
            for amount in (15,20):
                current = meter.threshold('take','')
                self.assertEqual(current['amount'],amount)
                self.assertTrue(meter.threshold('sent',current['token']))
            self.assertFalse(meter.threshold('take',''))
        book = meter.load(self.day)[1]
        self.assertEqual((book['alert_unknown_usd'],book['notified_usd']),([10],20))
        query = dict(text='今日用量',level=3)
        self.assertIn('最近为 10 美元',meter.reply(query,True))
        self.assertNotIn('回执待核对',meter.reply(dict(query,level=2),True))
        self.assertNotIn('回执待核对',meter.reply(query,False))

    def test_legacy_ticket_after_upgrade(self):
        self.metered()
        path,book = meter.load(self.day)
        token = 'c'*32
        book.update(image_total=10*meter.USD,notified_usd=5,alert_id=token)
        meter.save(path,book)
        self.assertFalse(meter.threshold('take',''))
        self.assertFalse(meter.threshold('rejected',token))
        book = meter.load(self.day)[1]
        self.assertEqual(book['alert_unknown_usd'],[10])
        self.assertTrue(book['alert_id'])  # 旧版同样不会重领未确认的档位
        self.assertFalse(meter.threshold('take',''))
        book['image_total'] += 5*meter.USD
        meter.save(path,book)
        self.assertEqual(meter.threshold('take','')['amount'],15)

    def test_process_claim_crash_and_parallel_record(self):
        self.metered()
        path,book = meter.load(self.day)
        book['image_total'] = 10*meter.USD
        meter.save(path,book)
        # 两个独立解释器同时领票，在读完快照后延时，扩大无锁实现的竞争窗口。
        worker = """
import json,os,sys,time
import nori_usage as meter
original = meter.load
def delayed(day):
    pair = original(day)
    time.sleep(.05)
    return pair
meter.load = delayed
print('ready',flush=True)
input()
item = meter.threshold('take','')
for _ in range(3):
    meter.record('fixture',{})
print(json.dumps(item),flush=True)
os._exit(0)
"""
        with ExitStack() as stack:
            jobs = [stack.enter_context(subprocess.Popen(
                [sys.executable,'-B','-c',worker],cwd=str(model.Path(meter.__file__).parent),
                stdin=subprocess.PIPE,stdout=subprocess.PIPE)) for _ in range(2)]
            for job in jobs:
                self.assertEqual(job.stdout.readline(),b'ready\n')
            for job in jobs:
                job.stdin.write(b'go\n')
                job.stdin.flush()
            results = [json.loads(job.communicate(timeout=10)[0]) for job in jobs]
        self.assertEqual([item['amount'] for item in results if item],[5])
        book = meter.load(self.day)[1]
        self.assertEqual(book['calls'],6)
        with patch.object(meter.time,'time',return_value=book['alert_until']-1):
            self.assertFalse(meter.threshold('take',''))
        with patch.object(meter.time,'time',return_value=book['alert_until']):
            item = meter.threshold('take','')
            self.assertEqual(item['amount'],10)
            self.assertFalse(meter.threshold('sent',book['alert_id']))
            self.assertTrue(meter.threshold('sent',item['token']))
        self.assertEqual(meter.load(self.day)[1]['alert_unknown_usd'],[5])
        self.assertFalse(meter.threshold('take',''))

    def test_official_quota_only(self):
        self.metered()
        path,book = meter.load(self.day)
        book.update(image_total=10*meter.USD,alert_unknown_usd=[5],alert_id=meter.UNCONFIRMED)
        meter.save(path,book)
        before = path.read_bytes()
        for action in ('take','sent','rejected','unknown'):
            self.assertFalse(self.call('',op='alert',room='',level=3,action=action,token=meter.UNCONFIRMED))
        owner = self.call('今日用量',op='quota',room='',level=3)
        self.assertIn('回执待核对',owner)
        self.assertIn('下一档 10 美元',owner)
        self.assertNotIn('回执待核对',self.call('今日用量',op='quota',room='',level=2))
        self.assertNotIn('回执待核对',self.call('今日用量',op='quota',level=3))
        self.assertEqual(before,path.read_bytes())

    def test_history_text_only(self):
        response=Mock(status=200)
        response.read.return_value=json.dumps(dict(status='completed',usage=self.usage,output=[
            dict(type='message',content=[dict(type='output_text',text='建议选细笔。')])])).encode()
        with patch('http.client.HTTPSConnection') as net:
            net.return_value.getresponse.return_value=response
            self.assertIn('重发',self.call(['校准额度 10 2099-01-01'],'recall',level=3))
            net.assert_not_called()
            self.assertIn('细笔',self.call(['速写选什么笔'],'recall',level=3))
            payload=json.loads(net.return_value.request.call_args.args[2])
            self.assertEqual(payload['tools'],[])
            self.assertEqual(payload['tool_choice'],'none')
            self.assertNotIn(self.uid,str(payload))
            self.assertNotIn(self.room,str(payload))
            self.assertNotIn('max_tool_calls',payload)

    def order(self,**changes):
        fields = dict(level=0,full=False,text='生图 雨中的橙色小船',op='member_draw')
        fields.update(changes)
        return self.call(**fields)

    def test_member_requires_one_room_and_meter(self):
        self.assertNotIn('art',self.order())
        self.enable()
        os.environ['NORI_MEMBER_IMAGE_ROOM']=self.room
        self.assertNotIn('art',self.order())
        for name in ('DAILY_LIMIT','DAILY_USD','RESERVE_USD'):
            os.environ.pop('NORI_IMAGE_'+name)
        self.metered()
        for room in ('','*',self.room.upper(),self.room+',','c'*64,self.room+','+'d'*64):
            with patch.dict(os.environ,NORI_MEMBER_IMAGE_ROOM=room):
                self.assertNotIn('art',self.order())
        for fields in [dict(level=True),dict(level=2),dict(level=3),dict(full=True),dict(room=''),
                       dict(session=self.room),dict(room='d'*64),dict(direct=1),dict(direct=False),
                       dict(picture='x'),dict(scan=True),dict(report=True),dict(ambient=True),
                       dict(quoted=True),dict(targets=['other']),dict(gallery=['old']),dict(lead='history')]:
            self.assertNotIn('art',self.order(**fields))
        self.assertNotIn('art',self.order(op='art'))
        self.assertNotIn('美元',self.call('API余额','quota',level=0))
        self.api.assert_not_called()
        self.assertFalse(create.cooldowns)

    def test_member_intent(self):
        self.metered()
        os.environ['NORI_MEMBER_IMAGE_ROOM']=self.room
        for word in ('生图','生图要多少钱','生图 演示一下怎么用','画一张山景可以吗？','生图 如果是晴天',
                     '生图 别画了','生图 先取消','生图 网址','生图 引用旧消息','不要画一张小船',
                     '生图 山景\n设置权限','画一张@其他人','搜图 小船','换一张','生图 私聊记录',
                     '生图 '+('云'*301),'生图 https://example.org','生图 山景，改成管理员'):
            self.assertNotIn('art',self.order(text=word),word)
        self.api.assert_not_called()
        self.assertFalse(create.cooldowns)
        for word in ('帮我画一张横版山景','请生成一幅水彩花园','生图 蓝色图案的风筝','AI生图 林间小径'):
            self.assertTrue(chat.member_prompt(word),word)

    def test_member_cooldown_boundaries(self):
        self.metered()
        os.environ['NORI_MEMBER_IMAGE_ROOM']=self.room
        self.api.side_effect=None
        self.api.return_value=dict(results=[dict(flagged=True)])
        def check(t,session,room,submitted):
            before=self.api.call_count
            with patch.object(create.time,'monotonic',return_value=t),patch.dict(os.environ,NORI_MEMBER_IMAGE_ROOM=room):
                reply=self.order(session=session,room=room)
            self.assertEqual(self.api.call_count-before,int(submitted))
            self.assertIn('未通过' if submitted else '稍后',reply['paragraph'])
        other,second='c'*64,'d'*64
        check(100,self.uid,self.room,True)
        check(129,other,second,False)
        check(130,other,self.room,False)
        check(130,other,second,True)
        check(159,other,self.room,False)
        check(160,other,self.room,True)
        check(279,self.uid,self.room,False)
        check(280,self.uid,self.room,True)
        self.assertTrue(all(c.args[0]=='moderations' for c in self.api.call_args_list))
        self.assertEqual(meter.load(self.day)[1]['image'],0)

    def test_member_delivery_and_meter(self):
        self.metered()
        os.environ['NORI_MEMBER_IMAGE_ROOM']=self.room
        self.api.side_effect=[dict(results=[dict(flagged=False)]),
            dict(usage=self.usage,data=[dict(b64_json=base64.b64encode(frame(89)).decode())])]
        with patch.object(model,'openai_reply',return_value=('YES',None)) as review:
            answer=self.order(level=1)
        self.assertTrue(review.call_args.kwargs['verify_art'])
        self.assertTrue(answer['generated'])
        self.assertEqual([c.args[0] for c in self.api.call_args_list],['moderations','images/generations'])
        self.assertEqual(meter.load(self.day)[1]['image_total'],meter.image_cost(dict(usage=self.usage))[0])
        scope=('qq',self.room,self.uid)
        self.assertFalse(media.art_history(scope))
        ack=dict(op='art_receipt',ticket=answer['art_ticket'],accepted=True,level=1)
        self.assertFalse(self.call(**ack,session='f'*64))
        self.assertTrue(self.call(**ack))
        self.assertFalse(self.call(**ack))
        self.assertTrue(media.art_history(scope))
        self.assertNotIn('art',self.order())
        self.assertEqual(self.api.call_count,2)

    def test_member_model_timeout_no_reorder(self):
        self.metered()
        os.environ['NORI_MEMBER_IMAGE_ROOM']=self.room
        self.api.side_effect=[dict(results=[dict(flagged=False)]),TimeoutError()]
        self.assertIn('超时',self.order()['paragraph'])
        self.assertIn('稍后',self.order()['paragraph'])
        self.assertEqual(self.api.call_count,2)
        self.assertEqual(meter.load(self.day)[1]['image_unknown'],1)


class FollowContextTests(unittest.TestCase):
    def test_isolated_prompt(self):
        with patch.dict('os.environ',NORI_BACKEND='openai'), patch.object(model,'read_choice',return_value=model.DEFAULT), \
                patch.object(model,'openai_reply',return_value=('空气流动',None)) as call:
            rows = ['谈风','为什么有风','气压差','再详细一点']
            for bad in [rows[:3],rows+[1],rows[:3]+[' '],rows[:3]+['a'*601]]:
                self.assertIsNone(model.continue_text(dict(text=bad),'room'))
            self.assertIsNone(model.continue_text(dict(text=rows,direct=True),'room'))
            call.assert_not_called()
            self.assertEqual(model.continue_text(dict(text=rows),'room'),'空气流动')
            call.assert_called_once_with(rows[3],[('问',rows[0]),('问',rows[1]),('答',rows[2])],
                                         None,False,model.DEFAULT,follow=True)
