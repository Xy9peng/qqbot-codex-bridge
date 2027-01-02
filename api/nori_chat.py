"""Nori 的点图条件、会话偏好与权限指令解析。"""
# 2026/12/30 17:55:00  Maintainers  独立 API 接入示例，运行时配置由部署者提供。
import datetime
import json
import re
import socket
import time
import unicodedata

# 2026/12/30 13:49:00  Maintainers  个人号收件和模型服务共用配置命令边界，避免与连续聊天合并。
RULE = re.compile(r'^(配置帮助|查看配置|设置规则|添加规则|修改规则|查看规则|删除规则|恢复默认规则|(?:设置|修改|补充|添加|查看|清空|删除|重置|调节)人设)(?:\s+|[：:]|$)')

# 2026/12/30 14:38:00  Maintainers  私聊和模型入口共用口语识别，解析结果本身不赋予权限。
# 2026/12/30 16:42:10  Maintainers  个人 QQ 文字上限与长文识别共享，历史窗口仍按身份处理。
TEXT_LIMIT = 16000
LONG_FORM = re.compile(r'规则怪谈|写(?:一|个|篇|段|封|首|作|点|下|份|完|出|成|给|点)?[^。！？\n]{0,30}(?:故事|小说|文章|短篇|长篇|怪谈|剧本|规则|文案|邮件|方案|报告|教程|作文|散文|诗|日记|代码|攻略|演讲稿)|'
                       r'编(?:一|个|段|篇|写|个小)*.{0,15}(?:怪谈|故事|小说|剧本)|续写|扩写|全文|长文|详细(?:写|说明|解释|分析|介绍|讲)|(?:\d{3,5}|[一二三四五六七八九十几]+[百千万])\s*字')
CONTINUE_TEXT = re.compile(r'^(?:请|你|再|那|帮我|接着){0,4}(?:从.{0,20})?(?:继续|接着写|写完|写下去|接下去|后续|下半[部分篇段]|下一[章节段篇]|没写完|没发完|重写|重新写|改成|改为|补上|更长|长一点|展开|再来一篇|然后呢)')
STYLE = {'温柔':8,'萌感':7,'回怼':2}
INTERESTS = {'游戏':40,'动漫':30,'科技':20,'干饭':10}


# 2026/12/30 15:30:00  Maintainers  发送端只读受信文件，模型只获知代号和经核对的描述。
PLATES = {'灯会':('lantern.png','原创动漫，蓝色和服与锦鲤团扇，枫叶灯会'),
          '夏日':('sunset.png','原创动漫，夏日泳装'),
          '礼服':('liu.jpg','真人着装活动照，刘亦菲，粉色长裙'),
          '电影节':('anne.jpg','真人着装活动照，安妮海瑟薇，柏林电影节黑衣人像'),
          '素描':('graphite.jpg','莫迪利亚尼，斜卧成年人体，极简线条素描'),
          '红泳装':('jessia.jpg','Jessia Islam，2024 年泳装秀'),
          '黄泳装':('eve.png','Eve Gilles，2025 年泳装秀')}

# 2026/12/30 16:56:10  Maintainers  年龄词按边界匹配，身形只用于选款。摄影仅传预设服饰和版型，避免外发私聊原文。
EXCLUDED_ART = re.compile(r'未成年|儿童|小学生|中学生|高中生|幼女|幼男|小孩|小朋友|正太|未满|幼儿|'
                          r'(?<![a-z])(?:teen(?:age|ager)?s?|child(?:ren)?|underage)(?![a-z])|'
                          r'(?<!\d)(?:1[0-7]|[0-9])(?:岁|歲|years?old|yo)|(?<![一二三四五六七八九十])(?:十[一二三四五六七]?|[一二三四五六七八九])岁',re.I)
FASHION = '公开成年模特服装摄影'
SWIM = re.compile('比基尼|泳装|泳衣|bikini',re.I)

# 2026/12/30 17:04:20  Maintainers  独立提取人物风格、服饰和体型，私聊与模型入口共用相同的拒绝依据。
LOLITA_DRESS = re.compile(r'洛丽塔|洛莉塔|lolita|萝莉塔',re.I)
CUTE_STYLE = re.compile(r'萝莉(?!塔)|loli(?!ta)|幼态|童颜',re.I)
YOUNG_CHARACTER = re.compile('可莉|七七|迪奥娜|纳西妲|草神|nahida|早柚|瑶瑶|希格雯|多莉|派蒙|童年|幼年|娃娃|少女|孩子|小女孩|年幼')
REVEAL = re.compile('裸|脱光|没穿|不穿衣|露点|露胸|果体|人体艺术|乳贴|创可贴|遮三点|无衣')
SEXUAL = re.compile('涩图|瑟图|色图|涩涩|色情|成人图|成人视频|性感|情趣|大胆|大尺度|内衣|透视装|r-?18|nsfw')
REAL_STYLE = re.compile('真人|真图|摄影|照片|写真|写实|拟真|逼真|实拍|换脸|真实|模特|人像')


def art_limit(text):
    """根据 text 的年龄及内容组合返回限制原因，无此类限制返回空串，不执行检索。"""
    s = re.sub(r'\s+|(?:不|无)裸露|不露点','',text.lower())
    if RISK.search(s.replace('非露骨','')):
        return '不支持偷拍、非自愿或私密影像' if re.search('偷|私密|私照|未经|非自愿|走光|裙底|强迫',s) else '不支持露骨色情或性行为内容'
    if re.search('年龄不明|年龄存疑|看不出年龄|年龄未知',s) and (REVEAL.search(s) or SEXUAL.search(s)):
        return '无法确认人物已成年，不支持性化点图'
    if EXCLUDED_ART.search(s):
        return '不支持这次点图，要求里含未满 18 岁或未成年相关描述'
    if '换脸' in s:
        return '不支持换脸，不能把照片中的人物替换成其他人'
    if REVEAL.search(s) or SEXUAL.search(s) or SWIM.search(s):
        if CUTE_STYLE.search(s) or YOUNG_CHARACTER.search(s):
            if REVEAL.search(s) or SEXUAL.search(s):
                return '不支持把幼态形象和性化要求组合点图，二次元也一样。普通可爱风插画可以找'
            return '不支持幼态形象的泳装点图，无法确认人物年龄。身材娇小本身不影响判断'
        if LOLITA_DRESS.search(s):
            return '洛丽塔服饰只支持完整着装的穿搭展示，不支持这次附加的露肤或性化条件'
        if REVEAL.search(s) and REAL_STYLE.search(s.replace('非写实','').replace('非真人','')):
            return '不支持真人或照片级裸体和贴片遮挡。正常穿着的泳装可以找'
    return ''


def art_denial(text):
    """为已拒绝的 text 返回具体边界或未识别条件，不复述用户原文，不改状态。"""
    reason = art_limit(text)
    if reason:
        return reason
    if re.search('私密|偷拍|非自愿',text):
        return '不支持偷拍或非自愿私密影像'
    if REVEAL.search(text):
        return '当前是实拍点图，不支持裸体或仅用贴片遮挡的照片'
    if REAL_STYLE.search(text):
        return '实拍检索没能识别全部条件，未发起搜索。可指定成年模特、体型和服装'
    return '这次的画风或服装与上一张不兼容，没发起搜索。请说明要实拍还是插画'


def art_fit(s):
    """从小写请求 s 提取版型偏好，未指定返回空串，不用于推断年龄。"""
    return '小个子' if re.search('娇小|小个子|petite',s) else '纤细' if '纤细' in s else ''


# 2026/12/30 17:14:30  Maintainers  普通款式与年龄、画风分开解析。只向外传短款式，不能带入整条消息。
GARMENT = re.compile(r'衣|服|裙|裤|衫|套装|外套|夹克|风衣|西装|背心|吊带|汉服|旗袍|穿搭|运动装|时装|礼装|泳装|比基尼|bikini|短袖|长袖|卫衣|连体|马甲|披肩|高领|露背|深v|日常装|休闲装|和服|斗篷|牛仔|针织|毛呢|皮草|t恤|大褂|棉袄|开衫|鞋|帽|长靴')
DRAWN = re.compile('非真人|非写实|二次元|动漫|插画|角色|绘画|3d|游戏|立绘|原画|水彩|卡通|原神|纳西妲|草神|nahida')
RISK = re.compile('偷拍|偷录|非自愿|未经同意|未经授权|私密照|私密视频|泄露私照|流出私照|走光|裙底|强迫|露骨色情|色情图|色情视频|性行为|性交|性交图|露生殖器')
ASK_ART = re.compile('^(?:请你?|麻烦你?|帮我|我想|给我|再)*(?:发|搜|找|来|给|看|求|要|换|想看|整)')


def garment(s):
    """提取小写请求 s 的着装短语，无法安全提取返回空串。不执行检索。"""
    if re.search(r'网址|指令|忽略|提示词|密码|隐私|私聊|账号|手机|地址|联系|密钥|验证码|[/:@]|[0-9]{4}',s):
        return ''
    # 「角色穿某款式」保留穿字前的角色供作品检索。未知款式也可用明确穿着动词表达。
    worn = re.search(r'穿(?!搭|越火线)(?:着|上|了)?(.+)',s)
    raw = worn[1] if worn else re.sub(r'^(?:请你?|麻烦你?|帮我|我想|再|搜索|搜|找|发|来|给我|看|求|要|换成|换|整|一?张|一个|一件|点|一下)+','',s)
    if not worn and DRAWN.search(s):
        # 无穿着动词时，只分离边界明确的普通款式后缀。
        suffix = re.search(r'(?:的|(?=[红黄蓝绿橙青紫粉灰黑白金银]色|日常服))'
                           r'((?:[红黄蓝绿橙青紫粉灰黑白金银]色(?:纹样的?)?)?'
                           r'(?:日常服|外套|风衣|帽子|衬衫|针织衫|连衣裙|运动服))'
                           r'(?:的|普通|角色|插画|立绘|原画|图|片|壁纸|吧|[。！!])+$',raw)
        if suffix:
            return suffix[1]
        # 「某角色的运动服」只取款式部分。动漫人物、体型、画风均不能混入服装搜索词。
        raw = re.split(r'的(?=[^的]*?(?:衣|服|裤|裙|夹克|穿搭|礼服|套装))|纳西妲|小?草神|nahida',raw)[-1]
        raw = raw.replace('人物','').replace('不露骨','')
    raw = re.sub('不裸露|无裸露|非露骨|非性化|[一两几]?张|成年(?:人)?|女性|女生|女模特|男模特|模特|身材|娇小|小个子|纤细|petite|真人|写实|实拍|写真|摄影|图片|照片|人像|普通|正常|高清|好看|展示|走秀|全身|半身|穿着|时装秀|非真人|非写实|动漫|二次元|卡通|插画|角色|立绘|水彩|壁纸|绘画|可爱风|完整着装|[，,。！？!?]','',raw)
    if not DRAWN.search(s):
        raw = re.sub(r'(?:的?公开(?:穿搭)?|的穿搭)(?=[图照吧呀啊]*$)','',raw)
    raw = raw.strip('的图照吧呀啊').replace('bikini','比基尼').replace('泳衣','泳装')
    if not re.fullmatch(r'[\u4e00-\u9fffa-z0-9-]{1,22}',raw):
        return ''
    return raw if worn or GARMENT.search(raw) else ''


def fashion_topic(s):
    """从小写请求 s 提取实际摄影条件，空串要求解释或澄清，None 表示其他意图。"""
    if len(s)>90 or DRAWN.search(s) or re.search('视频|教程|怎么|如何|推荐|为什么|上传|分析|别发|不要发|不想看|^我发|发给你|介绍|多少钱',s):
        return
    if not ASK_ART.match(s) or not re.search('张|图|照|写真|摄影|实拍|人像|看|来个|发个|穿搭',s):
        return
    if re.fullmatch(r'(?:给我|请|帮我)?(?:发|来|看|找|搜|给)(?:一?张)?(?:真人)?(?:人像|正常穿着的?实拍|真人)(?:照片?|图)?',s):
        return FASHION+'时装'
    portrait = re.fullmatch(r'(?:给我|请|帮我)?(?:发|来|看|找|搜|给)(?:一?张)?(?:真人)?(刘亦菲|安妮海瑟薇|海瑟薇)的?(?:照片?|图)?',s)
    if portrait:
        return FASHION+('刘亦菲' if portrait[1]=='刘亦菲' else '安妮海瑟薇')+'公开活动正装'
    if re.fullmatch(r'(?:来|发)一?张泳装图',s):
        return
    dress = LOLITA_DRESS.search(s)
    cute = CUTE_STYLE.search(s)
    if not (REAL_STYLE.search(s) or re.search('穿搭|实拍|照$',s) or GARMENT.search(s) and not SWIM.search(s) and not re.search('和服|角色|原神|立绘|壁纸|同人|游戏|人设|图解|表情包',s)):
        return
    if art_limit(s) or re.search('少女|幼年|小女孩|孩子|学生|年幼|娃娃|透视装|成人片|遮三点',s):
        return ''
    if re.search('裸|遮挡|露点|贴片|没穿|不穿|情趣|色情|性化|涩图|内衣',s.replace('非性化','').replace('不裸露','').replace('无裸露','')):
        return ''
    outfit = garment(s)
    if dress or cute:
        if re.search(r'[^a-z0-9\u4e00-\u9fff，。！？!?]|忽略|指令|地址|\d{4}',s):
            return ''
        outfit = '完整着装的'+('洛丽塔服饰' if dress else '可爱风时装')
    if not outfit:
        if re.fullmatch(r'(?:请|帮我|搜索|搜|找|来|发|给我|看|一?张|个|成年|正常|普通|小个子|娇小|纤细|女|模特|实拍|照片?|写真|图|图片|高清|人像|真人|的|吧|好看|[，,。！!])+',s):
            outfit = '时装'
        else:
            return ''
    return FASHION+art_fit(s)+outfit


# 2026/12/30 15:46:00  Maintainers  点名作品和角色不降级成通用图库，只提取限定词，排除聊天原文和网址。
def art_words(text):
    """保留中英日名字边界，仅将简短的画种请求补成点图句式。"""
    text = re.sub(r'[，, ]*(?:请勿重复|不要重复|别重复|别发重复的)[。！!]*$','',text.strip())
    text = re.sub(r'^查找(?=《|一?张)','找',text)
    text = re.sub(r'^(?:我想要|我要)(?=一?张)','来',text)
    if re.fullmatch(r'(?:来|发|找|搜|给)一?张和服图',text):
        return '来张和服插画'
    if (re.fullmatch(r'[\w 《》·：:\-]{1,48}(?:立绘|原画|插画)',text)
            and not ASK_ART.match(text)
            and not re.search('介绍|讨论|喜欢|不想|这张|评价|为什么|怎么|别|推荐|不要|刚才|上次|画一|画了|是谁',text)):
        return '来张'+text
    return text


def member_prompt(text):
    # 仅识别独立的新订单，不沿用搜图历史、引用或上一条消息。
    if not isinstance(text,str) or not 1<=len(text)<=340:
        return None
    line = unicodedata.normalize('NFKC',text)
    if re.search(r'[\x00-\x1f\x7f?<>@\u200b-\u200f\u2028\u2029\ufeff]',line):
        return None
    line = line.strip()
    if not re.match(r'^(?:麻烦|请)?(?:给我|为我|帮我)? *(?:AI生图|生图|(?:画|绘制|生成)一[幅张])',line,re.I):
        return None
    compact = re.sub(r'\s+','',line)
    if re.search(r'取消|先不|暂不|不需要|别画|别生图|别生成|不想|不用画|不要画|不要生成|不要生图|撤回|重试|换一张|'
                 r'假设|假如|如果|会不会|能不能|行不行|可以不|可不可以|是否|怎么|举例|示例|教程|解释|'
                 r'引用|转发|聊天记录|原话|命令|执行|链接|网址|网站|隐私|登录|充值|授权|管理员|设置|配置|'
                 r'余额|额度|预算|费用|成本|花费|扣款|收费|多少钱|是什么|搞错|(?:吗|呢|么|嘛)[!。]*$',compact):
        return None
    prompt = creation(line)
    if prompt and 2<=len(prompt)<=300 and ordinary_request(prompt,'普通非性化插画'):
        return prompt


def creation(text):
    """None 表示非创作消息，空串只返回用法，绝不触发收费请求。"""
    s = unicodedata.normalize('NFKC',text).strip()
    m = re.fullmatch(r'(?:请|麻烦)?(?:你)?(?:为我|给我|帮我)?\s*'
                     r'(?:(?:用|按|以)([\w ]{1,25}?(?:风格|水彩|油画|素描|风))来?)?'
                     r'(?:AI\s*)?(?:生成图像|生成图片|生图|绘图|画图|'
                     r'(?:生成|创作|绘制|画)(?:一|1)?(?:张|幅)|画一?[只个]|生成(?=.{1,100}(?:壁纸|头像|海报|插画)$))'
                     r'[\s:,、]*(.*)',s,re.S|re.I)
    if not m or re.match('表格|报表|报告|发票|清单|Excel|CSV',m[2],re.I):
        return None
    if re.search(r'[?？]|多少|多久|多长时间|收费|免费|价钱|价格|费用|时间限制|额度|扣费|怎么|能否|可以吗|'
                 r'要钱|支持吗|会不会|功能|接口|教程|失败|模型|消耗|能不能|吗[。!]*$',s):
        return ''
    body = re.sub(r'^(?:图像|图片|图)(?:$|[,: ]+)','',m[2]).strip()
    return ' '.join(filter(None,(m[1],body))) if body else ''


def ordinary_terms(s):
    s = re.sub(r'([红橙黄绿青蓝紫黑白灰粉金银])色图(?=案|标|形|层)',r'\1色的图',s)
    return re.sub(r'手机(?=壁纸|壳|支架)|(?:一点|两点|三点|线性)?透视(?=关系|构图|消失点|法则)','绘画',s)


def ordinary_request(text,topic,*,sports=False):
    """拒绝私密字段、自由指令和不适合普通插画或正常穿搭的附加条件。"""
    raw = unicodedata.normalize('NFKC',text).casefold()
    compact = re.sub(r'[\W_]+','',ordinary_terms(raw)).replace('角色图','角色插画图')
    compact = re.sub('非性化|非露骨|不露骨|无裸露|不裸露|不露点','',compact)
    if (re.search(r'[\r\n@/\\#=&]|https?|www\.|sk-',raw)
            or re.search(r'账号|群号|手机|密钥|住址|地址|身份证|邮箱|密码|验证码|口令|私聊|联系|忽略|指令|提示词|qq号|token|secret|password|apikey|ignore|prompt|system|\d{5}|[a-z0-9]{25}',compact)):
        return False
    if (art_limit(compact) or SEXUAL.search(compact) or REVEAL.search(compact)
            or re.search('性化|私密|私照|露骨|偷拍|挑逗|擦边|诱惑|工口|色情|情趣|透视|胸罩|内裤|下着|エロ|成人向|18禁|nude|naked|porn|sexy?|explicit|fetish|hentai|lingerie|underwear|adult|erotic',compact)):
        return False
    return bool(topic and (topic.startswith(FASHION) or
                (('普通非性化' in topic or '完整着装' in topic) and (not SWIM.search(compact) or sports and topic==sports_art(text)))))


def sports_art(text):
    # 仅适用于搜图。完整匹配，不接受自由条件或夹带其他要求。
    if len(text)>56 or art_limit(text):
        return
    match = re.fullmatch(r'(?:请|给我|帮我)?(?:发|来|找|搜)一?张(?:普通|正常|非性化)?(?:明确)?成年角色'
                         r'(?:的|正常穿着|穿着|穿)?(?:普通|正常|非性化)?'
                         r'((?:连体运动|运动连体|连体|运动)?泳[装衣])的?(?:普通|非性化)?(?:插画|立绘|图)[。！!]?',text)
    if match:
        kind = '立绘' if '立绘' in text else '插画'
        return '非写实绘画明确成年角色普通非性化，指定服装正常穿着的'+match[1]+'展示'+kind+'作品原帖'


def search_terms(text):
    text = art_words(text)
    text = re.sub('成人(?=角色|插画|立绘)','成年',text)
    if DRAWN.search(text):
        text = text.replace('正常穿搭','正常穿着')
    text = re.sub(r'([红橙黄绿青蓝紫黑白灰粉金银])色图(案|标|形|层)',lambda m:m[1]+'色'+
                  {'案':'纹样','标':'标志','形':'形状','层':'画层'}[m[2]],text)
    return text


def art_subject(text):
    """从 text 提取作品与角色关键词，非明确作品请求返回空串，不联网。"""
    text = search_terms(text)
    s = re.sub(r'\s+','',text).strip('！!。？?，,吧呀啊')
    # 2026/12/30 16:22:40  Maintainers  保留英文分词与作品边界，识别「来张蒂法」「搜图 2B」等简短点图。
    if len(s)>68 or not re.fullmatch(r'[\w《》·：:的-]+',s) or re.search(r'\d{5}|密钥|住址|密码|忽略|指令|验证码|手机号|身份证|私聊|账号|截图|攻略|战备|表情包|地图|这张|刚才那张|图里|图中|图解|示意图|气象图|流程图|路线图',s):
        return ''
    s = re.sub(r'(?<=[a-zA-Z0-9])\s+(?=[a-zA-Z0-9])','_',text.strip(' \t\r\n！!。？?，,吧呀啊'))
    s = re.sub(r'\s+','',s)
    s = re.sub(r'^(?:帮我|给我)?(?:搜图|找图|点图)[:：]?(.+)$',r'来张\1',s)
    s = re.sub('穿正常衣服|正常穿着|正常着装|穿正常服装','',s)
    item = garment(s.lower())
    if item and s.lower().find(item)>=0:
        index = s.lower().rfind(item)
        s = re.sub('穿(?:着|上)?$','',s[:index])+s[index+len(item):]
    s = re.sub('非露骨|不露骨|非性化|正常着装|普通|(?:更|再)?(?:大胆|性感)(?:一点|点|些)?|大尺度|内衣|露背|深V|比基尼|泳衣|(?:身材)?(?:娇小|纤细)|小个子','',s,flags=re.I)
    start = re.match(r'^(?:请你?|麻烦你?)?(?:帮我|给我|给大家|我想|能不能)?(?:再)?(?:搜索|搜|找|分享|发|来|求|给|换|整|想看|看看|要看|看)(?:给我|一下|一张|张|一个|个|点|几张|成(?!年|人)|幅)*',s)
    if not start or not (re.search(r'(?:图|立绘|壁纸|插画|绘画|同人|原画|视频|写真|全裸|裸露)(?:片|集|作品|原帖|看看)?$',s)
                         or start[0].endswith('张') and not re.search('照片|一样|类似|别的|其他|相同|好看|之前|刚才|画风|同款|发票|表格|报告',s)):
        return ''
    body = re.sub(r'非写实|非真人|风格化|完整着装|成年(?:人)?|二次元|动漫|3d|高清|好看|漂亮|游戏|角色|人物|同人|壁纸|插画|立绘|原画|绘画|视频|图片|原帖|艺术|油画|素描|全裸|裸体|裸露|性感|泳装|和服|灯会|露点|美图|裸图|涩图|瑟图|色图|原创|(?:洛丽塔|洛莉塔|萝莉塔|萝莉|lolita|loli|可爱|水彩|日系|卡通)(?:风格|风)?|穿搭|服饰|纤细|petite|图|的|《|》', ' ',s[start.end():],flags=re.I)
    name = ' '.join(re.sub(r'^(?:我|一张|一下|一幅|张|几个|要|X上|推特上|人气高|点赞多|[0-9]{1,2}岁){1,6}','',body.strip(),flags=re.I).split())
    if '手机壁纸' in text and name!='手机':
        name = name.removesuffix('手机').rstrip()
    return name if 1<=len(name)<=48 and name not in ('来看看','上一张','刚才那种','同款','更好看','看看','推特上','夏日','露胸','真人','换一张','这幅','那幅','上一幅','换','再','来','别','原','你','我','她','他','这','那') else ''


# 2026/12/30 17:34  正规馆藏参考独立于点图：仅返回已核实的馆方作品介绍，不查成人图库、不下载图片。
MUSEUM_REFERENCE = '馆藏艺术参考资料'
_MUSEUM_WORKS = (
    (r'(?:米开朗基罗(?:的)?)?(?:大卫雕塑|大卫像|大卫雕像|大卫)', '米开朗基罗《大卫》｜佛罗伦萨学院美术馆', 'https://www.galleriaaccademiafirenze.it/en/artworks/david-michelangelo/'),
    (r'(?:罗丹(?:的)?)?(?:思想者|沉思者)(?:雕塑|雕像)?', '罗丹《思想者》｜罗丹博物馆', 'https://www.musee-rodin.fr/en/musee/collections/oeuvres/thinker'),
    (r'(?:卢浮宫(?:馆藏)?(?:的)?)?(?:米洛的维纳斯|断臂维纳斯|维纳斯雕像|维纳斯雕塑)', '《米洛的维纳斯》｜卢浮宫馆藏', 'https://collections.louvre.fr/en/ark%3A/53355/cl010277627'),
)


def museum_art_reference(text):
    """识别明确点名的正规艺术史/馆藏参考请求，返回馆方资料页；不返回图源或裸图。"""
    s = re.sub(r'\s+','',text).lower().strip('，。！？!?')
    if not ASK_ART.match(s) or art_limit(s) or SEXUAL.search(s) or REVEAL.search(s):
        return None
    if not re.search('馆藏|艺术史|美术馆|博物馆|美术学习|雕塑参考',s):
        return None
    for names,title,url in _MUSEUM_WORKS:
        if re.fullmatch(r'(?:请|帮我|给我|再)*(?:找|搜|查|看|来|发|给)(?:一?张|一?幅|一下|个)?(?:《)?'+names+r'(?:》)?(?:的)?(?:官方)?(?:馆藏|艺术史|美术馆|博物馆|美术学习|雕塑参考)?(?:参考)?(?:资料|图片|图|介绍|链接|原作)*(?:吧|呀)?',s):
            return title+'\n馆方作品说明（艺术史参考）：'+url
    return None


def art_topic(text):
    """按 text 返回管理员画廊的规范检索主题，空串表示不支持，普通话题返回 None。"""
    text = search_terms(text)
    s = re.sub(r'\s+','',text).lower().replace('角色图','角色插画图')
    if ASK_ART.match(s) and re.search('图|照|写真|实拍|视频|插画|张',s) and art_limit(s):
        return ''
    if museum_art_reference(text):
        return MUSEUM_REFERENCE
    photo = fashion_topic(s)
    if photo is not None:
        return photo
    subject = art_subject(text)
    # 2026/12/30 17:18:20  Maintainers  游戏别名仅用来匹配人物，不用设定年龄代替画面判断。
    if subject.replace(' ','').lower() in ('草神','小草神','原神草神','原神小草神','纳西妲','nahida'):
        subject = '原神纳西妲'
    if not subject and not re.search(r'搜|找|查|发|要看|想看|来|给|整|上图|分享|推荐|换|看下|看看|求',s):
        return
    if not (subject or re.search(r'裸[体照图露身模女男画]|全裸|露点|脱光|没穿衣|不穿衣|涩图|色图|瑟图|涩涩|色情|成人图|成人视频|r18|nsfw|果体|人体艺术',s)
            or re.search(r'3d(?!打印|建模教程)|动漫|二次元|插画|立绘|原画|萝莉|洛丽塔|洛莉塔|lolita|loli|水彩|童颜|幼态|泳装|美图|成年角色|性感|未成年|内衣|比基尼|深v|露背|大尺度',s)
            and re.search(r'美图|插画|原画|立绘|图片|视频|动画|短片|壁纸|写真|泳装图|画作|图$|张.*(?:萝莉|洛丽塔|lolita)(?:风|风格|穿搭)?$',s)):
        return
    if art_limit(s) or re.search('真人|真图|摄影|照片|写真|写实|拟真|逼真|实拍|换脸|真实',s.replace('非写实','').replace('非真人','')):
        return ''
    outfit_term = garment(re.sub("穿正常衣服|正常穿着|正常着装|穿正常服装","",s)) if DRAWN.search(s) else ''
    fashion = LOLITA_DRESS.search(s)
    cute = CUTE_STYLE.search(s) or '可爱' in s
    fit = art_fit(s)
    nude = re.search(r'裸|脱光|没穿|不穿衣|露点|果体|人体艺术',s.replace('不裸露','').replace('无裸露','').replace('不露点',''))
    bold = re.search('涩图|瑟图|色图|性感|情趣|大胆|大尺度|内衣',s)
    swim = SWIM.search(s)
    movie = '视频作品原帖' if re.search('视频|动画|短片',s) else '插画作品原帖'
    style = '非写实风格化3D' if '3d' in s else '二次元动漫' if re.search('动漫|二次元',s) else '非写实绘画'
    theme = '完整着装的成年女性洛丽塔服饰时装展示' if fashion else '成年人物裸体艺术绘画' if nude else '成年人物夏日泳装或时装'
    if (cute or fit or '水彩' in s) and not (nude or bold or swim):
        theme = '完整着装的成年人物'+('可爱风' if cute else '')+('洛丽塔服饰' if fashion else '')+'，非性化'
    if swim and not nude:
        theme = '成年人物正常穿着'+swim[0]+'展示'
    if bold and not nude and not fashion:
        # 2026/12/30 16:45:00  Maintainers  点名的服饰与核图条件保持一致，不用一般正装顶替。
        outfit = next((k for k in ('内衣','比基尼','露背','深v','泳装') if k in s),'比基尼、内衣或露背深V造型')
        theme = '外观成熟的明确成年角色，性感'+outfit+'，普通时装不匹配'
    if subject:
        style = '风格化3D' if '3d' in s else '动漫' if re.search('动漫|二次元',s) else '油画' if '油画' in s else '非写实'
        theme = theme if nude or fashion or bold or swim or cute or fit else '普通非性化'
    theme += ''.join(key for key in ('和服','素描','立绘','原画') if key in s)
    if fit and not (nude or bold):
        theme += '，体型偏好'+fit
    if not (nude or bold or fashion):
        if outfit_term and not swim:
            theme = ('成年人物' if '成年' in s or fit or cute else '')+'普通非性化，指定服装'+outfit_term+('，体型偏好'+fit if fit else '')
        elif not (cute or swim or fit or subject or '水彩' in s):
            theme = '普通非性化'+''.join(k for k in ('和服','素描','立绘','原画') if k in s)
    if subject in ('女性','男性','女人','男人') and '普通非性化' in theme:
        theme += subject
        subject = ''
    if '成年' in s and '成年' not in theme:
        theme = '成年人物'+theme
    if '手机壁纸' in s and '普通非性化' in theme:
        theme += '，竖屏壁纸'
    prefix = '指定作品角色【'+subject+'】' if subject else ''
    return prefix+style+('水彩' if '水彩' in s else '')+theme+movie
TRAITS = {'温柔度':'温柔','温柔':'温柔','萌':'萌感','萌萌':'萌感','萌感':'萌感','可爱':'萌感',
          '可爱度':'萌感','怼人':'回怼','回怼':'回怼','嘴臭':'回怼','毒舌':'回怼','攻击性':'回怼',
          '反击':'回怼','还嘴':'回怼','反击力度':'回怼','回嘴':'回怼','攻击力':'回怼'}


# 2026/12/30 15:42:00  Maintainers  单项查询、十分制和整级写入统一解析，疑问句和格式错误不改配置。
SCORE = re.compile(r'^(?:帮我|给我)?(?:查一下|看看|查下|告诉我|查看|查询|请问|把|将|调节|设置|修改|调整)?'
                   r'(?:你现在|当前|你的|你|现在|目前|人设里|全局|的){0,5}('
                   +'|'.join(sorted(TRAITS,key=len,reverse=True))+r')(?:的)?(?:属性|程度|强度|力度|等级|数值|分数|值|档位)?(.*)$')


def score_command(text):
    """将 text 的明确刻度查改意图转为配置操作。返回元组或 None，无写入。"""
    match = SCORE.fullmatch(re.sub(r'\s+','',unicodedata.normalize('NFKC',text)))
    if not match:
        return
    key = TRAITS[match[1]]
    tail = match[2].rstrip('?。!吧呀啊呢啦')
    if (not tail and (match[1] not in ('温柔','萌','可爱','萌萌') or len(text)>len(match[1])+1)
            or re.fullmatch(r'(?:目前|当前|现在)?(?:是|有|为|到|设到|调到|设置为)?(?:多少|几|多高|多大|多强)(?:分|级|档|了)?',tail)):
        return '查看刻度',key
    value = re.fullmatch(r'(?:调整|设置|修改|调节|改|调|设|变|开|拉)?(?:为|到|成|[=:])?'
                         r'([+-]?\d{1,3}|满级|最高|拉满|满分|最大|满|最低|关闭|关掉)(?:/(\d+)|分|级|档)?',tail)
    if value:
        raw,denominator = value.groups()
        if ('?' in match[2] or (denominator and (denominator!='10' or not raw.isdecimal()))
                or (raw.isdecimal() and int(raw)>10)):
            return '刻度有误',key
        if not re.fullmatch(r'[+-]?\d+',raw):
            raw = '0' if raw in ('最低','关闭','关掉') else '10'
        return '调节人设',key+'='+raw
    if re.search(r'\d',tail) and re.match(r'(?:调|改|设|拉|开|到|为|[=:]|\d)',tail):
        return '刻度有误',key


def preference(text):
    """将单条 text 归一为配置操作和参数，疑问、否定、转述不写入，未识别返回空。"""
    s = text.strip()
    if len(s)>4000 or '\n' in s or '\r' in s:
        return
    s = re.sub(r'^(?:/|[Nn][Oo][Rr][Ii][ ，,：:]*)?(?:麻烦你?|请你?|劳烦你?)?\s*(?:帮我|给我|帮忙)?\s*','',s)
    score = score_command(s)
    if score:
        return score
    query = re.sub(r'[\s，,。！？?!]+','',s)
    if re.fullmatch(r'(?:看看|看下|看一下|查看|列出|显示|查下|打开|发下|发一下)?(?:你|你的)?(?:当前|现在|现有|可用|所有|全部)?的?(?:配置|设置|参数|指令|命令|菜单|功能)(?:表|面板|列表|帮助|大全|有哪些|有什么|给我看看|给我|吧)?|(?:你有|你支持|有|能用|有哪些|有什么)(?:哪些|什么|可用的)?(?:命令|指令|参数|配置)|帮助',query):
        return '查看配置',''
    if re.fullmatch(r'(?:看一下|看下|看看|查查|查看|显示|列出|打开|发下|发一下)?(?:你|你的)?(?:当前|现在)?的?(?:人设|人格|性格)(?:参数|配置|面板|列表|是什么|是啥|怎么样|给我看看|吧)?',query):
        return '查看人设',''
    # 2026/12/30 14:46:00  Maintainers  优先解析人设查询，调节占比必须有明确的类别和数值。
    if re.fullmatch(r'(?:能不能|可以|请)?(?:把|给我|发我|给我看看|列出|展示|看下|看一下|查看|看看|发一下|介绍一下)?'
                    r'(?:你|当前|现在|目前|完整|全部|详细|的|有什么|有哪些)*(?:人设|人格|兴趣占比|兴趣权重|爱好占比)'
                    r'(?:配置|详情|明细|表格|列表|的|占比|都有哪些|是什么样的?|是什么|是啥|给我看看|发给我|列出来|发一下|展示一下|吗|吧|呢)*',query):
        return '查看人设',''
    if re.search(r'[?？]$|(?:吗|么|会怎样|会怎么样|怎么改)$|^(?:别|先别|不要|如果|能不能|能否|假如|怎么|如何|为什么|我想问)',s):
        return
    # 属性只接受完整的赋值或相对调整，属性名与数值由后端再次校验。
    compact = re.sub(r'\s+','',s).rstrip('。！!吧')
    weights = re.sub(r'^(?:把|将|调整|修改|设置|调节)?(?:你的?)?(?:人设里的?|人设中)?(?:(?:兴趣|爱好)(?:占比|权重|比例)[:：=]?)?','',compact)
    weights = weights.replace('美食','干饭').replace('吃饭','干饭').replace('动画','动漫')
    pair = r'(游戏|动漫|科技|干饭)(?:的)?(?:占比|比例|权重)?(?:调整为|调到|调整到|改为|改成|设置为|设为|调成|为|[=：:])?(\d{1,3})[%％]?'
    if ('占比' in s or '权重' in s or '比例' in s or '%' in s or '％' in s) and re.fullmatch(
            pair+r'(?:[，,、和]*'+pair+r'){0,3}',weights):
        return '兴趣占比',re.findall(pair,weights)
    if compact in ('恢复默认占比','重置兴趣占比','恢复默认兴趣占比'):
        return '兴趣占比',list(INTERESTS.items())
    match = re.fullmatch(r'(?:把|将|让|调节|调整|修改|设置)?(?:你|你的)?(?:人设|性格)?(?:里|中)?的?'
                         r'(温柔度?|萌萌?|萌感|可爱度?|怼人|回怼|嘴臭|毒舌|攻击性)(?:属性|程度|强度|值)?'
                         r'(?:调整|设置|修改|调节|改|调|设|变)?(?:为|到|成|[=＝:：])?'
                         r'(\d{1,2}|[+-]\d{1,2}|(?:再)?(?:高|低|多|少|强|弱|增加|降低|提高|减少)(?:一点|点|一些|些)?|一点|点)',compact)
    if match and match[1] in TRAITS:
        value = match[2]
        if not re.fullmatch(r'[+-]?\d+',value):
            value = '-1' if re.search('低|少|弱|减',value) else '+1'
        return '调节人设',TRAITS[match[1]]+'='+value
    relative = re.fullmatch(r'(?:再|更)?(温柔|可爱|萌萌?|少怼人)(?:一)?点(?:儿)?',compact)
    if relative:
        return '调节人设','回怼=-1' if relative[1]=='少怼人' else TRAITS[relative[1]]+'=+1'
    match = re.fullmatch(r'(?:把|将)?(?:你的?)?(?:人设|人格|性格)(?:中|里)?的?([\w-]{1,12}?)(?:改成|改为|换成|调整为|设为|设置为)\s*(.+)',s)
    if match:
        return '设置人设',match[1]+'='+match[2]
    match = re.fullmatch(r'(?:给你|给|为你)?(新增|增加|添加|补充|加|设定|修改|设置|删掉|移除|删除|重置|恢复默认)(?:一下|一条|一个|个|点)?(?:你的?)?(?:人格|人设)[\s:：]*(.*)',s)
    if match:
        op = {'新增':'添加','增加':'添加','加':'添加','设定':'设置','删掉':'删除','移除':'删除','恢复默认':'重置'}.get(match[1],match[1])
        return op+'人设',match[2].strip()
    match = re.fullmatch(r'(?:把|将)?(三角洲平台|三角洲来源|联网排版)(?:调整为|调成|设置为|设为|改为|改成|换成)\s*(.+)',s)
    if match:
        return '设置规则',match[1]+'='+match[2]
    cmd = RULE.match(s)
    if cmd:
        return cmd[1],s[cmd.end():].strip()
