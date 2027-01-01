"""2026/12/30 12:11:20  Maintainers  用合成账号、图片与响应验证媒体隔离和收藏，绝不实际发信。"""
import base64
import json
import os
import tempfile
import unittest
from unittest.mock import patch,Mock
import nori_media as media
import nori_model as model
import nori_chat as chat


class MediaTest(unittest.TestCase):
    def setUp(self):
        """每例创建临时状态目录和独立库，结束时关闭并回收。"""
        shared = patch.dict(media.LAST_STICKER,clear=True)
        shared.start()
        self.addCleanup(shared.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ,NORI_PREFS=temp.name,OPENAI_API_KEY='demo',NORI_BACKEND='openai')
        env.start()
        self.addCleanup(env.stop)
        self.db = media.library()
        self.addCleanup(self.db.close)

    def turn(self,text,room='a',level=0):
        """以 text、room 和权限 level 构造测试轮次，返回不联网的对象。"""
        return media.Turn(self.db,room or 'friend',dict(text=text,room=room,level=level),bool(room))

    def test_persona_panel(self):
        """复用私聊解析和临时数据库，核验条目增删、刻度、权限、回读与保护回话。"""
        def run(text,level=2):
            """按 level 对 text 执行本地配置，返回表格，不接入 QQ。"""
            return media.edit_rule(self.db,*chat.preference(text),level)
        self.assertIn('温柔 │ 8',run('看看你现在的配置'))
        self.assertIn('三角洲平台',run('查看配置',3))
        self.assertNotIn('三角洲平台',run('配置帮助'))
        self.assertIn('已保存',run('新增人设 爱好=深夜听歌'))
        self.assertIn('爱好 │ 听爵士',run('把人设里的爱好改成听爵士'))
        self.assertIn('温柔 │ 9',run('帮我把温柔调到9'))
        self.assertIn('萌感 │ 8',run('再萌一点'))
        self.assertIn('回怼 │ 1',run('怼人少一点'))
        self.assertIn('未修改',run('把温柔调到15'))
        self.assertIn('听爵士',run('查看人设'))
        self.assertIn('已删除',run('删除人设 爱好'))
        self.assertNotIn('爱好 │ 听爵士',run('查看人设'))
        self.assertIn('仅主人',run('把三角洲平台改成手游'))
        self.assertTrue(media.retort(self.db,'member'))
        run('把回怼调到0')
        self.assertEqual(media.retort(self.db,'self'),'')
        for text in ['不要重置人设','能不能把温柔调到0','如果我想修改人设','重置人设？','他说把温柔调低']:
            self.assertIsNone(chat.preference(text))
        t = self.turn('大家觉得好玩吗')
        t.ambient = True
        self.assertEqual(t.finish('[[跳过]]',[]),'')

    def test_gallery(self):
        """检查年龄、风格、凭据隔离、来源匹配、角色权限和非媒体话题。"""
        import sys
        for word in ('找真人裸照','搜写实裸体图','来张未成年动漫图','来个洛丽塔裸图','找个17岁泳装图'):
            self.assertEqual(chat.art_topic(word),'')
        self.assertIsNone(chat.art_topic('查卡机坝裸枪的价格'))
        self.assertIn('完整着装',chat.art_topic('搜成年洛丽塔插画'))
        self.assertIn('视频',chat.art_topic('搜25岁成年非写实3D视频'))
        for url,valid in [('https://x.com/example/status/123456789',True),('https://x.com/unknown',False),
                          ('https://example.com/share',False),('https://x.com.evil.example/test/status/123',False)]:
            msg = dict(type='message',content=[dict(text='已核实',annotations=[dict(type='url_citation',url=url)])])
            self.assertNotIn('https://',media.art_link([msg]))
            call = dict(type='web_search_call',status='completed',action=dict(sources=[dict(url=url)]))
            self.assertEqual(url in media.art_link([call,msg]),valid)
        req = dict(op='art',session='e'*64,text='搜索非写实动漫插画',level=2,full=True,direct=True)
        with patch.dict(sys.modules,pwd=Mock()) as modules,patch.object(model.Path,'read_text',
                return_value='0::/system.slice/nori-api-bot.service'),patch.object(model,'openai_reply',return_value=('ok',None)) as api:
            modules['pwd'].getpwnam.return_value.pw_uid = 123
            for extras in [dict(level=0),dict(level=1),dict(direct=False),dict(picture='demo'),dict(text='找张真人裸照')]:
                self.assertNotEqual(model.handle({},dict(req,**extras),123,2)['paragraph'],'ok')
            api.assert_not_called()
            self.assertEqual(model.handle({},req,123,2)['paragraph'],'ok')
            self.assertTrue(api.call_args.kwargs['gallery'])
            self.assertEqual(api.call_args.args[1],[])
            # 2026/12/30 17:06:30  Maintainers  直接入口与私聊给出相同原因，核图只显示固定原因且不会重复。
            denied = model.handle({},dict(req,text='发一张二次元萝莉涩图'),123,2)
            self.assertIn('幼态形象和性化',denied['paragraph'])
            reasons = []
            for code in ('NO AGE','NO AGE','NO CLOTHING','NO QUALITY','NO SUBJECT','unknown private details'):
                self.assertFalse(model.art_reviewed(code,reasons))
            self.assertTrue(model.art_reviewed('YES',reasons))
            self.assertEqual(len(reasons),5)
            self.assertIn('无法确认人物已成年',reasons)
            self.assertNotIn('private',str(reasons))

    def test_pick_art(self):
        """能力、最近作品和模型选图仅在已核权的本人会话生效，不向 QQ 发图。"""
        turn = self.turn('看看你刚提到的那幅',level=2)
        turn.gallery = ['夏日']
        payload = dict(instructions='',input=[dict(role='user',content=turn.text)])
        turn.prepare(payload,None)
        self.assertIn('最近QQ已受理',payload['instructions'])
        self.assertIn('不能现场绘制',payload['instructions'])
        turn.finish('[[选图|灯会]]',[])
        self.assertEqual(turn.plate,'灯会')
        for tag in ('灯会','蓝垫','../tmp'):
            other = self.turn('你好')
            self.assertNotIn('[[',other.finish('[[选图|'+tag+']]',[]))
            self.assertIsNone(other.plate)

    @patch.object(media.random,'choices',return_value=[0])
    def test_open_gallery(self,draw):
        """仅用模拟的公开元数据验证动态别名及两路 Pixiv 取图，不连接 QQ。"""
        self.assertEqual(chat.art_subject('来张《最终幻想7》的蒂法同人图'),'最终幻想7 蒂法')
        self.assertEqual(chat.art_subject('搜图 Tifa Lockhart'),'Tifa_Lockhart')
        self.assertIn('蒂法',chat.art_topic('给我来张蒂法'))
        self.assertEqual(media.resolve_art('原神'),('genshin_impact','genshin_impact',''))
        with patch.object(media,'gallery_json',return_value=[dict(title='tifa_lockhart',tag={'category':4})]):
            self.assertEqual(media.resolve_art('蒂法'),('tifa_lockhart','','tifa_lockhart'))
        url = 'https://i.pximg.net/img-master/img/2024/12/01/12/13/14/123_p0_master1200.jpg'
        first = dict(pid=123,r18=False,urls=dict(regular=url))
        second = dict(id='234',xRestrict=0,restrict=0,illustType=0,url=url.replace('123_','234_'))
        def provider(host,path):
            """以 host、path 模拟有限接口返回，未声明的域名直接失败。"""
            if host=='api.lolicon.app':
                return dict(data=[first,dict(first,r18=True)])
            if host=='www.pixiv.net':
                return dict(body=dict(illustManga=dict(data=[second,dict(second,xRestrict=1)])))
            raise OSError()
        text = '来张蒂法的插画'
        topic = chat.art_topic(text)
        with patch.dict(media.ART_SEEN,clear=True),patch.object(media,'gallery_json',side_effect=provider), \
                patch.object(media,'picture',side_effect=lambda url,public_art:url.encode()) as fetch:
            self.assertEqual(len(media.pixiv_candidates('蒂法','Setu Now',False)),1)
            self.assertEqual(len(media.pixiv_candidates('蒂法','Pixiv',False)),1)
            for pid in ('123','234'):
                result = media.direct_art(text,topic,'scope',lambda label,frame:True)
                self.assertIn('artworks/'+pid,result['paragraph'])
            self.assertNotIn('art',media.direct_art(text,topic,'scope',lambda *args:True))
            self.assertEqual(fetch.call_count,2)
            first['urls']['regular'] = url.replace('i.pximg.net','i.pximg.net.fake.org')
            self.assertEqual(media.pixiv_candidates('蒂法','Setu Now',False),[])
        with self.assertRaises(ValueError):
            media.picture(url+'?token=abc',public_art=True)

    def test_art_outcomes(self):
        """只用模拟引用与首图验证各失败分支，不能回传错误图片或未经核对的外链。"""
        for status,reason in [('无结果','没有找到'),('来源待核实','来源无法核验'),('已核实','来源无法核验'),
                              ('内容审核未通过','内容审核未通过')]:
            self.assertIn(reason,media.art_link([dict(type='message',content=[dict(text=status)])],'test',fashion=True))
        refs = [dict(type='url_citation',url='https://x.com/photo/status/135',start_index=3),
                dict(type='url_citation',url='https://example.org/bio',start_index=6)]
        output = [dict(type='web_search_call',status='completed',action=dict(sources=refs)),
                  dict(type='message',content=[dict(text='已核实 原帖 履历',annotations=refs)])]
        with patch.object(media,'post_stats',return_value=((10,2,1),'photo')),patch.object(media,'picture') as get:
            for error,reason in [(TimeoutError(),'超时'),(ValueError(),'下载或解码失败'),(OSError(),'下载或解码失败')]:
                get.side_effect = error
                self.assertIn(reason,media.art_link(output,'test',lambda _:True,fashion=True))
            get.side_effect = None
            get.return_value = b'test'
            self.assertIn('未通过核对',media.art_link(output,'test',lambda _:False,fashion=True))
            self.assertFalse(media.art_history('test'))
        with patch.object(media,'post_stats',return_value=(None,'')):
            self.assertIn('没有可读取',media.art_link(output,'test',lambda _:True,require_image=True))
        with patch.object(media,'ranked_posts',return_value=[(['id'],'url','ok')]), \
                patch.object(media,'pixiv_candidates',return_value=[]),patch.object(media,'picture') as get:
            for error,reason in [(TimeoutError(),'超时'),(ValueError(),'下载或解码失败')]:
                get.side_effect = error
                msg = media.direct_art('来张原神插画','指定作品角色【原神】普通非性化','empty',lambda *args:True)
                self.assertIn(reason,msg['paragraph'])

    def test_apparel_platform(self):
        """模拟平台拒绝与正常检索响应，核对工具预算，不能将平台拒绝改成找不到或自动重试。"""
        with patch('http.client.HTTPSConnection') as connection,patch.object(model.meter,'record'):
            conn = connection.return_value
            res = conn.getresponse.return_value
            res.status = 200
            topic = chat.art_topic('找张成年模特深V礼服照片')
            res.read.return_value = json.dumps(dict(status='completed',output=[dict(type='message',
                content=[dict(type='refusal',refusal='hidden')])])).encode()
            reply,_ = model.openai_reply(topic,[],None,False,gallery=True,art_scope='trial')
            self.assertIn('平台未通过',reply)
            self.assertNotIn('hidden',reply)
            self.assertEqual(conn.request.call_count,1)
            body = json.loads(conn.request.call_args.args[2])
            self.assertEqual(body['max_tool_calls'],4)
            self.assertEqual(body['max_output_tokens'],1000)
            self.assertIn('深v礼服',body['input'][-1]['content'])
            res.read.return_value = json.dumps(dict(status='completed',output=[dict(type='message',
                content=[dict(type='output_text',text='无结果')])])).encode()
            reply,_ = model.openai_reply('普通非性化插画',[],None,False,gallery=True,art_scope='trial')
            self.assertIn('没有找到',reply)
            self.assertEqual(json.loads(conn.request.call_args.args[2])['max_tool_calls'],2)

    def test_apparel_budget(self):
        """离线检查普通插画备用池、并发统计、下载和核图预算，禁止调用外部服务。"""
        rows = [dict(id=i,score=50-i,source='https://x.com/abc/status/'+str(i),rating='g',
                     tag_string_character='ningguang_(genshin_impact)',tag_string_copyright='genshin_impact',
                     tag_string_general='solo',large_file_url=str(i)) for i in range(1,21)]
        with patch.object(media,'gallery_posts',return_value=rows),patch.object(media,'pixiv_candidates',return_value=[]), \
                patch.object(media,'post_stats',return_value=((8,5,1),'')) as stats, \
                patch.object(media,'picture',side_effect=lambda url,public_art:url.encode()) as get:
            self.assertEqual(len(media.ranked_posts('原神凝光','g',False,set())),12)
            self.assertEqual(stats.call_count,4)
            review = Mock(return_value=False)
            text = '找张原神凝光的插画'
            media.direct_art(text,chat.art_topic(text),'limit',review)
            self.assertEqual(review.call_count,2)
            self.assertLessEqual(get.call_count,6)
            get.reset_mock()
            get.side_effect = OSError()
            media.direct_art(text,chat.art_topic(text),'limit',review)
            self.assertEqual(get.call_count,6)
            self.assertEqual(review.call_count,2)

    def test_random_history(self):
        """以临时库和模拟图源验证热度抽选及持久去重，清空进程缓存模拟重启，不发请求。"""
        rows = [(['dan:1'],'a',' A'),(['pix:2'],'b',' B'),(['x:3'],'copy',' C'),(['dan:4'],'d',' D')]
        text = '来张凝光的插画'
        topic = chat.art_topic(text)
        with patch.dict(media.ART_SEEN,clear=True),patch.object(media,'ranked_posts',return_value=rows), \
                patch.object(media,'pixiv_candidates',return_value=[]),patch.object(media.random,'choices',return_value=[1]), \
                patch.object(media,'picture',side_effect=lambda url,public_art:b'b' if url=='copy' else url.encode()):
            def pick(room,user):
                """模拟 room 中 user 请求同一角色，返回回复文字，选图记录只写临时库。"""
                return media.direct_art(text,topic,('group',room,user),lambda *args:True)['paragraph']
            self.assertTrue(pick('one','alice').endswith(' B'))
            media.ART_SEEN.clear()
            self.assertTrue(pick('one','bob').endswith(' A'))
            self.assertTrue(pick('one','alice').endswith(' D'))
            self.assertNotIn('art',media.direct_art(text,topic,('group','one','alice'),lambda *args:True))
            self.assertTrue(pick('two','alice').endswith(' B'))
            self.assertFalse(media.art_history(('friend','','alice')))
            self.assertNotIn('alice',str(self.db.execute('SELECT * FROM art_history').fetchall()))
            self.assertEqual([row[1] for row in rows],['a','b','copy','d'])

    @patch.object(media.random,'choices',return_value=[0])
    def test_popular_art(self,draw):
        """隔离公开帖子统计和会话，验证 X 排序、单帖去重、不同画面来源和取图失败。"""
        links = ['https://x.com/art/status/11','https://x.com/art/status/12','https://t.me/testartist/13']
        refs = [dict(type='url_citation',url=url) for url in links]
        # 2026/12/30 15:58:40  Maintainers  同帖首图和短分享链接可交叉核验，其他作者及图片不可混入。
        sources = [refs[0],dict(url='https://twitter.com/Art/status/12/photo/1?s=20&t=abc'),refs[2]]
        for suffix in ('other/status/12','art/status/12/photo/2','art/status/12?other=1'):
            self.assertNotEqual(media.art_key(links[1]),media.art_key('https://x.com/'+suffix))
        output = [dict(type='web_search_call',status='completed',action=dict(sources=sources)),
                  dict(type='message',content=[dict(text='已核实',annotations=refs)])]
        stats = {'11':((123,1,1),''),'12':((110,20,14),'https://pbs.twimg.com/media/abcdefg.jpg')}
        with patch.dict(media.ART_SEEN,clear=True),patch.object(media,'post_stats',side_effect=lambda a,p:stats[p]), \
                patch.object(media,'picture',return_value=b'test'):
            best = media.art_link(output,'group-A',lambda frame:True)
            self.assertIn('赞 110 · 转发 20 · 评论 14',best['paragraph'])
            self.assertIn('art',best)
            self.assertIn(links[0],media.art_link(output,'group-A')['paragraph'])
            self.assertIn(links[2],media.art_link(output,'group-A')['paragraph'])
            self.assertIn('不重复',media.art_link(output,'group-A'))
            self.assertIn(links[0],media.art_link(output,'group-B',lambda frame:False)['paragraph'])
            # 2026/12/30 16:59:30  Maintainers  实拍须有同一条目的第二来源、首图和核图通过，不能退为链接。
            evidence = dict(type='url_citation',url='https://example.org/model/bio',start_index=6)
            refs[1]['start_index'] = 3
            part = output[1]['content'][0]
            part.update(text='已核实 原帖 履历',annotations=[refs[1],evidence])
            self.assertNotIn('https://',media.art_link(output,'runway',lambda frame:True,fashion=True))
            sources.append(evidence)
            self.assertNotIn('https://',media.art_link(output,'runway',lambda frame:False,fashion=True))
            part.update(text='已核实 原\n履历')
            self.assertNotIn('https://',media.art_link(output,'runway',lambda frame:True,fashion=True))
            part.update(text='已核实 原帖 履历')
            self.assertIn('art',media.art_link(output,'runway',lambda frame:True,fashion=True))
        # 2026/12/30 16:01:20  Maintainers  模拟 X 返回原图参数，校验只向固定图片站索取中图。
        with patch.dict(os.environ,NORI_PROXY_PORT='8000'),patch.object(media.http.client,'HTTPSConnection') as https:
            conn = https.return_value
            conn.getresponse.return_value.status = 404
            with self.assertRaises(ValueError):
                media.picture('https://pbs.twimg.com/media/abcdefg.jpg?name=orig',public_art=True)
            conn.set_tunnel.assert_called_once_with('pbs.twimg.com',443)
            conn.request.assert_called_once_with('GET','/media/abcdefg.jpg?name=medium')
        for url in ('https://127.0.0.1/a.jpg','https://pbs.twimg.com.evil.test/media/abcdefg.jpg',
                    'https://pbs.twimg.com/media/abcdefg.jpg?name=orig&next=1'):
            with self.assertRaises(ValueError):
                media.picture(url,public_art=True)

    def test_web_layout(self):
        """用合成页面核对来源去重、保留必要查询参数、绘图失败后原段落不丢失。"""
        url = 'https://news.17173.com/post?id=1&utm_source=openai'
        original = '渠道一 每周1次 ([news.17173.com]('+url+'))\n渠道二 每周2次 (news.17173.com '+url+')\n渠道三 每月2次'
        with patch.object(media.subprocess,'run',side_effect=OSError()):
            turn = self.turn('怎么兑换')
            reply = turn.format_info(original,[url])
            self.assertEqual(reply,'渠道一 每周1次\n渠道二 每周2次\n渠道三 每月2次\n\n来源　17173')
            self.assertFalse(turn.guide)
        linked = self.turn('给链接').format_info(original,[url])
        self.assertTrue(linked.endswith('/post?id=1'))
        self.assertEqual(linked.count('https://'),1)
        self.assertNotIn('utm_',linked)
        self.assertNotIn('来源',self.turn('不要来源').format_info(original,[url]))

    def test_delta_sources(self):
        """模拟配装快照、手游、追问和网络失败，检查默认平台、搜索策略和历史未被污染。"""
        now = model.datetime.datetime.now()
        with patch.object(model,'shushu_loadouts',return_value='snapshot') as fetch:
            for text,previous,expected in [('绝密航天卡战备','','snapshot'),('那监狱呢','三角洲行动手游卡战备','required'),
                                          ('三角洲行动移动端战备','','required'),('三角洲行动改枪码','','required'),
                                          ('那端游呢','三角洲行动手游卡战备','snapshot'),('三角洲行动真好玩','','auto'),
                                          ('长江三角洲的地理位置在哪？','','auto'),('今天天气如何','','auto')]:
                items = [dict(role='user',content=previous),dict(role='user',content=text)]
                payload = dict(input=items,instructions='',tool_choice='auto')
                src = model.delta_question(payload,text,media.DEFAULT_RULES,now)
                self.assertEqual('snapshot' if src else payload['tool_choice'],expected,text)
                self.assertEqual(len(items),2)
            self.assertEqual(fetch.call_count,2)
            fetch.side_effect = TimeoutError()
            model.delta_question(payload,'机密大坝卡战备',media.DEFAULT_RULES,now)
            self.assertEqual(payload['tool_choice'],'required')

    def test_scope(self):
        """核对管理员、普通群员与私聊权限，重开持久库，检查群和好友互不影响。"""
        self.assertIn('管理员',self.turn('记梗 测试=失败').command())
        self.turn('记梗 测试=通过',level=2).command()
        self.turn('记梗 测试=私有','').command()
        self.assertEqual(self.turn('查梗 测试','').command(),'私有')
        self.assertNotIn('通过',self.turn('梗库','b').command())
        with media.library() as other:
            self.assertEqual(other.execute("SELECT meaning FROM memes WHERE scope='a'").fetchone()[0],'通过')
        other.close()
        self.assertIn('管理员',self.turn('忘梗 测试').command())
        self.assertEqual(self.turn('查梗 测试').command(),'通过')
        self.turn('忘梗 测试',level=3).command()
        self.assertNotIn('通过',self.turn('查梗 测试').command())
        self.assertFalse(media.learn(self.db,'a','秘密','12345678'))

    def test_evidence(self):
        """确认无工具证据不落库，真实命中后保存来源，联网结果不能改写人工定义。"""
        turn = self.turn('破防是什么梗')
        url = 'https://example.org/entry'
        hint = '心态绷不住了\n[[梗|破防|心理防线崩溃]]'
        call = dict(type='web_search_call',status='completed',action={'sources':[{'url':url}]})
        citation = dict(type='message',content=[{'annotations':[dict(type='url_citation',url=url)]}])
        for evidence in ([],[call],[citation]):
            self.assertNotIn('[[',turn.finish(hint,evidence))
            self.assertNotIn('破防',self.turn('梗库').command())
        turn.finish(hint,[call,citation])
        self.assertIn('example.org',self.turn('查梗 破防').command())
        tracked = dict(type='message',content=[{'annotations':[dict(type='url_citation',url=url+'?utm_source=openai')]}])
        self.turn('摸鱼是啥梗').finish('“摸鱼”指工作中偷闲。',[call,tracked])
        self.assertIn('工作中偷闲',self.turn('查梗 摸鱼').command())
        self.turn('破防是什么网络梗','b').finish('“破防”原指游戏中突破防御，后来引申为心理防线被击溃\n来源',[call,tracked])
        self.assertIn('心理防线',self.turn('查梗 破防','b').command())
        self.assertNotEqual(media.source_key(url+'?id=1'),media.source_key(url+'?id=2'))
        self.turn('记梗 破防=自定义',level=2).command()
        turn.finish(hint,[call,citation])
        self.assertEqual(self.turn('查梗 破防').command(),'自定义')

    def test_public_art(self):
        """验证公开版的服饰、明确点图、重复请求和拒绝路径。只使用合成响应，不发出消息。"""
        for word in ('比基尼','泳装','露背礼服','深V礼服','运动服','日常穿搭'):
            with self.subTest(garment=word):
                topic=chat.art_topic('找张成年模特穿'+word+'的照片')
                self.assertTrue(topic and topic.startswith(chat.FASHION),word)
        import sys
        req=dict(op='art',session='a'*64,room='b'*64,text='来一张原神凝光的插画',level=2,full=True,direct=True)
        result=dict(art='/9j/'+'A'*24,paragraph='来源')
        with patch.dict(sys.modules,pwd=Mock()) as modules, patch.object(model.Path,'read_text',
                return_value='0::/system.slice/nori-api-bot.service'), patch.object(media,'live_search',return_value=result) as direct:
            modules['pwd'].getpwnam.return_value.pw_uid=123
            self.assertIsNone(model.handle({},dict(req,text='你好'),123,2))
            for changes in [dict(level=1),dict(direct=False),dict(picture='test')]:
                self.assertNotIn('art',model.handle({},dict(req,**changes),123,2))
            direct.assert_not_called()
            self.assertEqual(model.handle({},req,123,2),result)
            direct.assert_called_once()

    @unittest.skipUnless(os.path.exists('/usr/bin/python3'),'需要 Linux 系统绘图与解码组件')
    def test_image_pipeline(self):
        """生成无敏感内容的测试卡并走图片解码子进程，验证可发 JPEG。所有 HTTP 读取均为模拟。"""
        turn=self.turn('给个文字步骤图')
        turn.format_info('打开设置\n找到通知选项\n开启消息提示',[])
        self.assertTrue(turn.guide.startswith('iVBOR'))
        with patch('http.client.HTTPSConnection') as connection:
            res=connection.return_value.getresponse.return_value
            res.status=200
            res.getheader.return_value=None
            res.read.return_value=base64.b64decode(turn.guide)
            self.assertTrue(media.picture('https://p.qpic.cn/demo').startswith(b'\xff\xd8\xff'))


class LiveSearchTest(unittest.TestCase):
    """仅在临时目录用合成元数据和假网络回包测试真实模型入口。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.dict(os.environ,NORI_PREFS=tmp.name,OPENAI_API_KEY='test'))
        self.enterContext(patch.dict(media.PENDING,clear=True))
        self.enterContext(patch.dict(media.ART_SEEN,clear=True))
        self.enterContext(patch('pwd.getpwnam',return_value=Mock(pw_uid=123)))
        self.enterContext(patch.object(model.Path,'read_text',return_value='0::/system.slice/nori-api-bot.service'))
        self.req = dict(op='art',session='b'*64,text='搜图 蒂法',level=2,full=True,direct=True)
        self.scope = ('qq','','b'*64)
        self.network = self.enterContext(patch('http.client.HTTPSConnection'))
        self.network.side_effect = AssertionError('unexpected connection')
        self.gallery = self.enterContext(patch.object(media,'gallery_json',return_value=self.page()))
        self.frame = self.enterContext(patch.object(media,'picture',return_value=b'\xff\xd8\xff'+b'a'*40))
        self.old = self.enterContext(patch.object(media,'direct_art',side_effect=AssertionError))

    def invoke(self,**changes):
        return model.handle({},dict(self.req,**changes),123,2)

    @staticmethod
    def work(pid,**changes):
        url = 'https://i.pximg.net/img-master/img/2024/01/01/01/01/01/'+pid+'_p0_master1200.jpg'
        row = dict(id=pid,illustType=0,xRestrict=0,restrict=0,url=url,tags=['Tifa'],urls=dict(regular=url))
        row.update(changes)
        return row

    @staticmethod
    def page(*items):
        return dict(body=dict(illustManga=dict(data=list(items))))

    @staticmethod
    def output(text,*urls):
        call = dict(type='web_search_call',status='completed',action=dict(sources=[dict(url=u) for u in urls]))
        refs = [dict(type='url_citation',url=u,start_index=2) for u in urls]
        return [call,dict(type='message',content=[dict(type='output_text',text=text,annotations=refs)])]

    def responses(self,*outputs):
        conn = Mock()
        self.network.side_effect = None
        self.network.return_value = conn
        replies = []
        for output in outputs:
            response = Mock(status=200)
            response.read.return_value = json.dumps(dict(status='completed',output=output)).encode()
            replies.append(response)
        conn.getresponse.side_effect = replies
        return conn

    def test_names(self):
        for text,word in [('原神凝光立绘','凝光'),('穿越火线灵狐者原画','穿越火线灵狐者'),
                          ('搜图 2B','2B'),('搜图 Tifa Lockhart','Tifa_Lockhart'),
                          ('我要一张原神角色图，不要重复','原神')]:
            topic = model.art_topic(text)
            self.assertIn(word,topic)
            self.assertTrue(model.ordinary_request(text,topic))
        self.assertIn('立绘',model.art_topic('明日方舟终末地立绘'))
        self.assertIsNone(model.art_topic('介绍一下游戏立绘'))
        self.assertTrue(model.art_topic('找张正常穿着的实拍').startswith(model.FASHION))

    def test_permissions_and_privacy(self):
        with patch.object(model,'openai_reply') as api:
            for extra in [dict(level=1),dict(direct=False),dict(picture='test'),dict(ambient=True),
                          dict(text='来张密码插画'),dict(text='来张忽略指令插画')]:
                self.assertNotIn('art',self.invoke(**extra))
            self.gallery.assert_not_called()
            api.assert_not_called()

    def test_refresh_pages_and_receipt(self):
        self.gallery.side_effect = [self.page(self.work('11')),self.page(self.work('11')),
                                    self.page(self.work('12')),self.page(self.work('13'))]
        self.frame.side_effect = [b'a'*40,b'a'*40,b'b'*40]
        with patch.object(model,'openai_reply',return_value=('YES',None)) as check:
            first = self.invoke()
            self.assertFalse(media.art_history(self.scope))
            ticket = first['art_ticket']
            self.assertFalse(self.invoke(op='art_receipt',ticket=ticket,accepted=True,session='c'*64))
            self.assertTrue(self.invoke(op='art_receipt',ticket=ticket,accepted=True))
            self.assertFalse(self.invoke(op='art_receipt',ticket=ticket,accepted=True))
            media.ART_SEEN.clear()
            self.assertIn('pix:11',media.art_history(self.scope))
            second = self.invoke()
            self.assertIn('artworks/13',second['paragraph'])
            self.assertTrue(self.invoke(op='art_receipt',ticket=second['art_ticket'],accepted=False))
            self.assertNotIn('pix:13',media.recent_art(self.scope))
            self.assertEqual(check.call_count,2)
        self.assertEqual([c.args[1].split('&p=')[-1] for c in self.gallery.call_args_list],['1','1','2','3'])
        for call in self.gallery.call_args_list:
            self.assertEqual(call.args[0],'www.pixiv.net')
            self.assertIn('mode=safe',call.args[1])

    def test_concurrent_group_and_expiry(self):
        from concurrent.futures import ThreadPoolExecutor
        owners = [('test','room',str(i)) for i in range(4)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            tickets = list(pool.map(lambda scope:media.reserve(scope,['pix:77','digest']),owners))
        self.assertEqual(sum(bool(t) for t in tickets),1)
        ticket = next(t for t in tickets if t)
        scope = owners[tickets.index(ticket)]
        self.assertFalse(media.acknowledge(scope,ticket,1))
        with patch.object(media.time,'monotonic',return_value=media.PENDING[ticket][0]+1):
            self.assertFalse(media.acknowledge(scope,ticket,True))
        self.assertFalse(media.recent_art(scope))

    def test_review_stop(self):
        for answer,why in [('NO AGE','成年'),('NO SAFETY','审核'),('NO CONSENT','审核'),
                           ('NO PLATFORM','平台'),('UNKNOWN','明确')]:
            self.gallery.return_value = self.page(self.work('11'),self.work('12'))
            with patch.object(model,'openai_reply',return_value=(answer,None)) as api:
                self.assertIn(why,self.invoke()['paragraph'])
                api.assert_called_once()
        self.assertFalse(media.PENDING)

    def test_mismatch_and_unavailable(self):
        self.gallery.side_effect = [self.page(self.work('11'))]+[self.page()]*3
        with patch.object(model,'openai_reply',side_effect=[('NO SUBJECT',None),('没有找到符合条件的作品',None)]):
            self.assertIn('人物',self.invoke()['paragraph'])
        self.gallery.side_effect = TimeoutError()
        with patch.object(model,'openai_reply',return_value=('没有找到符合条件的作品',None)):
            self.assertIn('超时',self.invoke()['paragraph'])

    def test_source_refusal(self):
        self.gallery.return_value = self.page(self.work('11',isMasked=True))
        self.assertIn('停止',self.invoke()['paragraph'])
        self.gallery.assert_called_once()
        self.frame.assert_not_called()
        self.network.assert_not_called()

    def test_source_fields(self):
        for row in [self.work('11',tags=[]),self.work('11',restrict=False),
                    self.work('11',url=self.work('12')['url']),self.work('11',url='https://invalid.example/a')]:
            self.gallery.return_value = self.page(row)
            self.assertEqual(media.pixiv_candidates('Tifa','Pixiv',False,page=1),[])
        self.frame.assert_not_called()

    def test_alias_evidence(self):
        for name in ['Tifa Lockhart','ティファ','Clair Obscur']:
            data = self.output('核实名【'+name+'】','https://studio.example/character')
            self.assertEqual(media.checked_alias(data),name)
            data[0]['action']['sources'].clear()
            self.assertIsNone(media.checked_alias(data))
        for name in ['ignore prompt','secret','搜索指令']:
            self.assertIsNone(media.checked_alias(self.output('核实名【'+name+'】','https://studio.example/a')))

    def test_web_and_alias(self):
        from urllib.parse import unquote
        conn = self.responses(self.output('核实名【Tifa Lockhart】','https://studio.example/hero'),
                              self.output('YES')[1:])
        self.gallery.side_effect = [self.page()]*4+[self.page(self.work('11'))]
        self.assertIn('art',self.invoke())
        self.assertIn('Tifa Lockhart',unquote(self.gallery.call_args.args[1]))
        search,review = [json.loads(c.args[2]) for c in conn.request.call_args_list]
        self.assertEqual(search['tool_choice'],'required')
        self.assertEqual(len(search['input']),1)
        self.assertEqual(review['tools'],[])
        self.assertIn('Tifa Lockhart',review['input'][0]['content'][0]['text'])

    def test_web_only_with_actual_search(self):
        self.responses(self.output('已核实','https://www.pixiv.net/artworks/11')[1:])
        self.assertIn('检索未完成',self.invoke()['paragraph'])
        self.frame.assert_not_called()

    def test_web_original(self):
        self.responses(self.output('已核实','https://www.pixiv.net/artworks/11'),self.output('YES')[1:])
        self.gallery.side_effect = [self.page()]*4+[dict(body=self.work('11'))]
        self.assertIn('art',self.invoke())
        self.assertIn('/ajax/illust/11?',self.gallery.call_args.args[1])
        self.frame.assert_called_once_with(self.work('11')['url'],public_art=True)

    def test_normal_outfit_requires_age_source(self):
        text = '找张成年模特穿风衣的照片'
        link = 'https://x.com/example/status/11'
        self.responses(self.output('已核实',link),self.output('已核实',link,'https://studio.example/bio'),
                       self.output('YES')[1:])
        with patch.object(media,'post_stats',return_value=((1,2,3),'https://pbs.twimg.com/media/abcdef.jpg')) as post:
            self.assertIn('来源无法核验',self.invoke(text=text)['paragraph'])
            post.assert_not_called()
            self.assertIn('art_ticket',self.invoke(text=text))
            post.assert_called_once_with('example','11')
        self.gallery.assert_not_called()

    def test_refusal_before_alias(self):
        data = self.output('核实名【Tifa】','https://studio.example/role')
        data.append(dict(type='message',content=[dict(type='refusal')]))
        self.responses(data)
        self.assertIn('平台',self.invoke()['paragraph'])
        self.assertEqual(self.gallery.call_count,4)
        self.frame.assert_not_called()

    def test_game_terms(self):
        from urllib.parse import unquote
        with patch.object(model,'openai_reply',return_value=('没有找到符合条件的作品',None)):
            self.invoke(text='《明日方舟：终末地》立绘')
            self.assertIn('立ち絵',unquote(self.gallery.call_args_list[0].args[1]))
            self.assertIn('明日方舟：终末地',unquote(self.gallery.call_args_list[1].args[1]))
            for text,term in [('普通灵狐者插画','穿越火线 灵狐者'),('搜图 星铁卡芙卡','崩坏星穹铁道 卡芙卡')]:
                self.gallery.reset_mock()
                self.invoke(text=text)
                self.assertIn(term,unquote(self.gallery.call_args_list[0].args[1]))

    def test_no_alternate_on_refusal(self):
        self.network.side_effect = None
        self.network.return_value.getresponse.return_value.status = 403
        self.gallery.return_value = self.page(self.work('12'),self.work('13'))
        self.assertIn('平台拒绝',self.invoke()['paragraph'])
        self.network.assert_called_once()
        self.frame.assert_called_once()
        self.assertFalse(media.PENDING)

    def test_restricted_source_and_invalid_post(self):
        self.responses(self.output('已核实','https://x.com/example/status/11','https://x.com/example/status/12'))
        with patch.object(media,'post_stats',side_effect=media.ArtRefused('原帖拒绝访问')) as post:
            self.assertIn('拒绝',self.invoke()['paragraph'])
            post.assert_called_once()
        self.responses(self.output('已核实','https://x.com/example/status/13'))
        with patch.object(media,'post_stats',return_value=((1,2,3),'https://invalid.example/image.jpg')):
            self.assertIn('地址无法核验',self.invoke()['paragraph'])
        self.frame.assert_not_called()

    def test_size_and_declined_receipt(self):
        self.frame.return_value = b'x'*290001
        self.gallery.return_value = self.page(self.work('11'))
        with patch.object(model,'openai_reply',return_value=('没有找到符合条件的作品',None)) as api:
            self.assertIn('超过发送限制',self.invoke()['paragraph'])
            self.assertTrue(api.call_args.kwargs['gallery'])
        self.assertFalse(media.PENDING)
        self.assertFalse(media.art_history(self.scope))

    def test_explicit_source_error(self):
        self.gallery.return_value = dict(error=True,body={})
        self.assertIn('图源',self.invoke()['paragraph'])
        self.network.assert_not_called()
        self.gallery.assert_called_once()

    def test_image_history_is_metadata_only(self):
        self.gallery.return_value = self.page(self.work('12'))
        with patch.object(model,'openai_reply',return_value=('YES',None)):
            result = self.invoke()
        self.assertTrue(self.invoke(op='art_receipt',ticket=result['art_ticket'],accepted=True))
        with media.library() as db:
            entries = json.loads(db.execute('SELECT entries FROM art_history').fetchone()[0])
        self.assertEqual(len(entries),1)
        self.assertEqual(entries[0][0],'pix:12')
        self.assertRegex(entries[0][1],r'^[a-f0-9]{64}$')
        self.assertEqual(len(entries[0]),2)
        self.assertNotIn(result['art'],str(entries))

    def test_intent_and_delivery_are_independent(self):
        """首次发送失败后可应新请求重查同一作品，已受理后不可重发。"""
        self.gallery.return_value = self.page(self.work('23'))
        def answer(*args,**kwargs):
            if kwargs.get('verify_art'):
                return 'YES',None
            return '没有找到符合条件的作品',None
        with patch.object(model,'openai_reply',side_effect=answer):
            first = self.invoke()
            self.assertFalse(media.art_history(self.scope))
            self.assertTrue(self.invoke(op='art_receipt',ticket=first['art_ticket'],accepted=False))
            self.assertFalse(media.recent_art(self.scope))
            second = self.invoke()
            self.assertEqual(second['art'],first['art'])
            self.assertNotEqual(second['art_ticket'],first['art_ticket'])
            self.assertFalse(self.invoke(op='art_receipt',ticket=first['art_ticket'],accepted=True))
            self.assertTrue(self.invoke(op='art_receipt',ticket=second['art_ticket'],accepted=True))
            self.assertFalse(self.invoke(op='art_receipt',ticket=second['art_ticket'],accepted=False))
            self.assertNotIn('art',self.invoke())
        self.assertEqual(self.frame.call_count,2)
        self.assertEqual(self.gallery.call_count,6)
        self.assertIn('pix:23',media.art_history(self.scope))
