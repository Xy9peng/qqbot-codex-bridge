// 2026/12/28 11:14:08  Maintainers  官方 QQ 网关。仅转发已授权的会话，不接触模型密钥和系统任务。
import {QQBot} from '@tencent-connect/qqbot-nodejs';
import {DatabaseSync} from 'node:sqlite';
import {readFileSync} from 'node:fs';
import {createConnection} from 'node:net';
import {createHash} from 'node:crypto';
import {artQuery,deliverArt} from './art.mjs';
import {access,memberId} from './qq-access.mjs';

const config = JSON.parse(readFileSync('/etc/nori-api-bot/config.json','utf8'));
const db = new DatabaseSync('qq.db');
const {appId,appSecret,ownerOpenId} = config;
if (!appId || !appSecret || typeof ownerOpenId!=='string') throw Error('check config.json');
const bot = new QQBot({appId,appSecret});
db.exec('CREATE TABLE IF NOT EXISTS owners(app TEXT PRIMARY KEY, uid TEXT); CREATE TABLE IF NOT EXISTS seen(id TEXT PRIMARY KEY, stamp INTEGER)');
const registered=db.prepare('SELECT uid FROM owners WHERE app=?').get(appId);
if (registered && registered.uid!==ownerOpenId) throw Error('owner mismatch');
if (!registered && ownerOpenId) db.prepare('INSERT INTO owners VALUES (?,?)').run(appId,ownerOpenId);
const acl = access(db, config.appId, memberPage);
const active = new Set();
// 2026/12/28 11:21:53  Maintainers  QQ 文字和附件可分开发送，仅保留主人私聊下一条的处理期限。
const awaitingCSV = new Map();
const dedupe = db.prepare('INSERT OR IGNORE INTO seen VALUES (?,?)');

/** 按 room 和 cursor 向腾讯申请成员页，返回当前页。仅输出业务状态码。 */
async function memberPage(room, cursor) {
    try {
        const token = await bot.tokenManager.getAccessToken(config.appId, config.appSecret);
        const path = '/v2/groups/'+encodeURIComponent(room)+'/members?cursor='+encodeURIComponent(cursor);
        const page = await bot.apiClient.request(token, 'GET', path, undefined, {timeoutMs:8000});
        console.log('qq: members', Number(page.code || page.err_code || 0), page.members?.length || 0);
        return page;
    } catch (error) {
        console.log('qq: members failed', Number(error.bizCode) || 0);
        throw error;
    }
}

/** 用已验证的 actor 生成会话摘要，不把 OpenID 传给模型，返回十六进制键。 */
function sessionId(actor) {
    return createHash('sha256').update(JSON.stringify([config.appId,actor.room,actor.uid])).digest('hex');
}

// 2026/12/30 11:52:40  Maintainers  区分文件报告与人格聊天，保留完整报告。
/** 将 actor、op、text、真实提及 direct 和报告标记 report 发至本机，返回响应，不重试。 */
async function request(actor, op, text, direct=false, report=false, picture='', receipt=null) {
    const socket = createConnection('/run/nori-api-model/chat.sock');
    try {
        socket.setTimeout(op==='round'?35000:receipt ? 6000 : 215000, () => socket.destroy(new Error('timeout')));
        socket.setEncoding('utf8');
        const room = actor.room ? sessionId({...actor,uid:''}) : '';
        socket.write(JSON.stringify({session:sessionId(actor),room,level:actor.level,direct,report,picture,full:op!=='member_draw' && actor.level>0,op,text,...receipt})+'\n');
        let data = '';
        for await (const chunk of socket) {
            data += chunk;
            if (data.length > 1600000) throw new Error('response too large');
        }
        return JSON.parse(data);
    } finally {
        socket.destroy();
    }
}

/** 将本次生成的 body 作为指定 name 文件回复原事件 target，成功不再发文字，失败返回提示。 */
async function sendDocument(target, name, body) {
    try {
        const result = await bot.sendFile(target, {buffer:Buffer.from(body)}, {fileName:name});
        const accepted = Boolean(result?.message?.id);
        console.log('qq: file', target.scope, 'accepted', accepted);
        return accepted ? '' : 'QQ 未返回文件回执，请先检查是否收到。';
    } catch (error) {
        const code = Number(error.bizCode) || 0;
        console.log('qq: file failed', target.scope, code);
        return 'QQ 未确认文件送达'+(code?'（'+code+'）':'')+'，请先用文字查询。';
    }
}

/** 只处理 QQ 事件携带的单份 UTF-8 CSV，固定 HTTPS 文件域名、禁止跳转并限制接收大小。 */
async function readCSV(files) {
    if (files?.length !== 1 || !/\.csv$/i.test(files[0].filename || '')) throw new Error('csv required');
    const url = new URL(files[0].url);
    // 2026/12/28 11:25:30  Maintainers  补充 QQ 私聊文件和多媒体地址。仅允许完整域名匹配。
    const hosts = ['grouptalk.c2c.qq.com','multimedia.nt.qq.com.cn','multimedia.nt.qq.com',
        'gchat.qpic.cn','c2cpicdw.qpic.cn','file.bot.qq.com'];
    if (url.protocol !== 'https:' || url.port || url.username || url.password || !hosts.includes(url.hostname)) {
        throw new Error('unsupported source');
    }
    const response = await fetch(url,{redirect:'error',signal:AbortSignal.timeout(10000)});
    if (!response.ok || Number(response.headers.get('content-length')) > 65536) {
        console.log('qq: csv response rejected',response.status);
        await response.body?.cancel();
        throw new Error('download failed');
    }
    const chunks = [];
    let bytes = 0;
    for await (const chunk of response.body) {
        bytes += chunk.length;
        if (bytes > 65536) throw new Error('too large');
        chunks.push(chunk);
    }
    const text = new TextDecoder('utf-8',{fatal:true}).decode(Buffer.concat(chunks));
    if (!text.trim() || /^\s*<(?:!doctype|html|head|body)\b/i.test(text)) throw new Error('download failed');
    console.log('qq: csv decoded',hosts.indexOf(url.hostname));
    return text;
}

// 群成员生图不进入图库续搜或管理路由。仅网关本轮校验后才能附加此标志。
const memberOrder=Symbol('memberOrder');
const usageHandled=Symbol('usageHandled');
function addressedMember(actor,msg) {
    if (!actor?.room || ![0,1].includes(actor.level) || actor.gameOnly || !plain(msg) ||
        msg.messageReference || msg.raw?.message_reference || msg.raw?.ref_msg_idx ||
        msg.raw?.attachments?.length || msg.raw?.msg_elements?.length ||
        !actor.uid.trim() || actor.uid!==msg.senderId || !ownerOpenId.trim()) return false;
    const tags=actor.mentions;
    for (const list of [tags,msg.raw?.mentions??[]]) {
        if (!Array.isArray(list) || list.length>1 || list.some(tag=>tag?.is_you!==true)) return false;
    }
    return msg.rawEventType==='GROUP_AT_MESSAGE_CREATE' ||
        (msg.rawEventType==='GROUP_MESSAGE_CREATE' && tags.length===1);
}

/** 按 actor 和 msg 处理授权、诊断与对话，敏感名单只发已绑定私聊，文件仅回复本次发起方。 */
async function route(actor, msg) {
    const {text,level,peer,room} = actor;
    const target = msg.replyTarget;
    const key = sessionId(actor);
    if (!room && /^我的openid$/i.test(text)) return actor.uid;
    if (!ownerOpenId) return '等待部署者配置主人身份';
    const waiting = !room && level===3 && awaitingCSV.get(key)>Date.now();
    // 只把紧随其后的空文字附件视作本次输入，其他消息、超时或取消均结束等待。
    awaitingCSV.delete(key);
    if (waiting && text==='取消') return '已取消表格处理。';
    // 2026/12/30 12:10:25  Maintainers  沿用官方入口的主人权限，图文不执行管理命令，不参与跨群收藏。
    const photo = msg.attachments?.[0];
    if (photo && (/^image\//i.test(photo.contentType || '') || /\.(jpe?g|png|gif)$/i.test(photo.filename || ''))) {
        if (level!==3) return '此入口仅主人可看图。';
        if (!photo.url || msg.attachments.length!==1) return '请单发一张图片。';
        const reply = await request(actor,'chat',text || '看图接话',false,false,photo.url);
        if (reply==='') return [];
        if (typeof reply?.paragraph==='string') return reply;
        return typeof reply==='string' ? reply.split('\n').slice(0,3) : reply;
    }
    if (room && [0,1].includes(level) &&
        /^(?:麻烦|请)?(?:给我|为我|帮我)? *(?:AI生图|生图|(?:画|绘制|生成)一[幅张])/iu.test(text.normalize('NFKC'))) {
        if (!addressedMember(actor,msg)) return '请在已开放的群里单独 @ 我并输入「生图」和画面描述。';
        const result=await progress(request(actor,'member_draw',text,true),target,'正在核验本次生图请求。');
        if (result?.art && result.generated===true && !result.search) {
            return {[memberOrder]:true,art:result.art,art_ticket:result.art_ticket,paragraph:'AI 生成图片'};
        }
        return !result?.art && typeof result?.paragraph==='string'
            ? result.paragraph.slice(0,450) : '没有收到合格的生成结果，未自动重试。';
    }
    const handled = await acl.manage(actor,text);
    if (handled?.privatePages && level===3 && peer && room) {
        try {
            for (const page of handled.privatePages) await bot.sendText({scope:'c2c',targetId:peer},page);
            return '名单已提交给主人私聊。';
        } catch (error) {
            console.log('qq: private result failed',Number(error.bizCode)||0);
            return '私信未能全部送达，群内不显示名单。';
        }
    }
    if (typeof handled==='string') return handled;
    if (/额度|余额|用量|费用|消耗|剩|多少钱|api.*多少/i.test(text.normalize('NFKC'))) {
        const verified=plain(msg)?acl.billing(actor):0;
        if (verified===3 && (actor.uid!==ownerOpenId || !ownerOpenId.trim())) return [];
        const answer=await request({...actor,level:verified},'quota',text,verified>0);
        if (answer!==null) {
            if (verified && acl.billing(acl.identify(msg))<verified) return '授权已失效。';
            if (verified===3) {
                console.log('qq: usage reply',await replyUsage(target,answer));
                return usageHandled;
            }
            return answer;
        }
    }
    // 2026/12/28 12:30:14  Maintainers  限定群内真实 @，不接受引用、其他提及或附件触发设置。
    if (room && /模型|强度|力度|gpt|astra|sol|[56]\./i.test(text)) {
        const direct = (msg.rawEventType==='GROUP_AT_MESSAGE_CREATE' || actor.mentions.some(m=>m.is_you===true))
            && !msg.refMsgIdx && !msg.msgElements?.length && !msg.attachments?.length
            && !actor.mentions.some(m=>!m.is_you);
        const answer = await request(actor,'setting',text,direct);
        if (answer!==null) return answer;
    }
    const art = await artQuery(actor,msg,key,(who,op,...rest)=>
        progress(request(who,op,...rest),target,'图片请求仍在处理中，核验通过后再发送。'));
    if (art) return art;
    if (text==='时间') return '北京时间 '+new Date(Date.now()+28800000).toISOString().slice(0,19).replace('T',' ');
    // 2026/12/30 14:41:00  Maintainers  官号共用后端私聊表格和语义解析，未命中时按原角色分流。
    if (level>=2 && !room && !msg.refMsgIdx && !msg.attachments?.length && !actor.mentions.length &&
        /人设|人格|性格|占比|权重|比例|[%％]|参数|配置|设置|指令|命令|帮助|规则|温柔|回怼|怼人|可爱|萌|毒舌|嘴臭|菜单|功能|攻击性|三角洲平台|三角洲来源|联网排版|图|视频|插画|裸|动画/iu.test(text)) {
        const configReply = await request(actor,'preferences',text,true);
        if (configReply) return configReply;
    }
    if (text==='帮助' || (!text && !msg.attachments?.length)) {
        return 'Nori 在线。时间、我的权限、绑定群身份。主人和管理员可在群里 @ 我发送「模型列表」「模型 5.4 mini 低」「推理强度 高」。主人和管理员可直接「搜图 角色名」「再来一张」。主人或有效管理员可私聊「API余额」。群内发「你画我猜 动物 简单」开始抢答。主人可用「接入测试」「文件测试」「提及测试 @成员」「唤醒检测」「群名单」「收集成文件 主题」「清空对话」，私聊发「整理CSV」后再传表格。';
    }
    if (text==='接入测试') {
        const result = await request(actor,'health','');
        return result+'，官方 QQ 直连。'+(level===3?'已识别主人。':'当前为'+(level===2?'管理员':level===1?'授权用户':'普通用户')+'。');
    }
    if (level !== 3) {
        return '当前只开放基础指令，请发送「帮助」。';
    }
    if (/^提及测试/.test(text)) {
        const hits = actor.mentions.filter(memberId);
        console.log('qq: structured mentions',hits.length,'entries',actor.mentions.length,
            'member_field',hits.filter(m=>m.member_openid).length);
        return '收到 '+hits.length+' 个目标成员标识，本次不改变权限。';
    }
    const csvCommand = /^(?:整理CSV|CSV去重)$/i.test(text);
    if (csvCommand && !msg.attachments?.length) {
        if (room) return '请在私聊发送「整理CSV」后再上传文件，处理结果只回到私聊。';
        awaitingCSV.set(key,Date.now()+120000);
        return '请在两分钟内直接发一份 UTF-8 CSV（最大 64 KiB），我会按整行去重。发「取消」或其他文字可结束等待。';
    }
    if (text==='文件测试' || msg.attachments?.length) {
        let source = '物料,数量\n纸张,2\n纸张,2\n标签,3\n';
        if (text!=='文件测试') {
            if (!csvCommand && !(waiting && !text)) return '已收到附件，未打开。如需去重，请先私聊发送「整理CSV」，再上传表格。';
            try { source = await readCSV(msg.attachments); }
            catch (error) {
                const reasons = ['csv required','unsupported source','download failed','too large'];
                console.log('qq: csv failed',reasons.includes(error.message)?error.message:'transfer or decoding');
                return '未能读取附件。请检查是否为单份 UTF-8 CSV（最大 64 KiB）。仅支持 QQ 提供的受信下载地址。';
            }
        }
        const result = await request(actor,'csv',source);
        if (!result.csv) return result.error || '表格处理未完成。';
        return sendDocument(target,'Nori.csv',result.csv);
    }
    if (!text || text.length>4000) return '请发 1 到 4000 字的文字。';
    const report = /^收集成文件\s+([\s\S]+)/.exec(text);
    if (report && report[1].length>3800) return '请缩短检索主题。';
    const prompt = report?'请联网检索公开资料，整理为简短报告，列出来源和完整网址。主题：'+report[1]:text;
    // 2026/12/30 14:16:30  Maintainers  已核实的私聊管理员仅可设置人设，其余规则由模型服务校验主人身份。
    const direct = !room && level===3 && actor.uid===actor.master && !msg.refMsgIdx &&
        !msg.attachments?.length && !actor.mentions.length && !report;
    if (dialogEnabled(actor) && !report && plain(msg) && ordinary(prompt) && eligible(actor,msg) &&
        (msg.rawEventType==='GROUP_AT_MESSAGE_CREATE' || actor.mentions.some(m=>m.is_you===true)) &&
        actor.mentions.length<=1 && !(msg.raw?.mentions?.length>1)) {
        if (!eligible(acl.identify(msg),msg)) return [];
        const body=await dialogAnswer(actor,'direct',prompt,actor.previous,actor.previous);
        if (!body) return [];
        actor.chatPrompt=prompt;
        return [body];
    }
    const result = await request(actor,'chat',prompt,direct,Boolean(report));
    if (!report && typeof result?.paragraph==='string') return result;
    if (!report && result?.sticker) return result;
    if (typeof result!=='string') return '服务未完成。';
    if (report && !result.startsWith('聊天暂时不可用')) {
        const failed = await sendDocument(target,'Nori.txt',result);
        return failed?failed+'\n'+result.slice(0,850):'';
    }
    const lines=result.slice(0,1200).split('\n').filter(Boolean).slice(0,3);
    if (room && !dialogEnabled(actor) && !report && plain(msg) && ordinary(prompt) && eligible(actor,msg,80000)) actor.chatPrompt=prompt;
    return lines;
}

/** 仅处理腾讯真实投递的 msg，严格绑定目标、去重和限流，不记录正文或标识。 */
// 同一群、同一成员的短消息可拼接。只用被平台实际投递的消息，普通群消息不能触发管理操作。
const windows = new Map();
const games = new Map();
const hosts = new Map();
const drawing = new Map();
const history = new Map();
const title = /你画我猜|你画大家猜|画图猜词/;
const status = /^(?:怎么|为什么|快点|请|你)?还?(?:没出题|没图|没画好|没开始|没发图|图呢|题呢|画好|画完|出题|画得怎么样|猜图进度)(?:了|吗|没有|了吗|啊|呀|呢)?[？?！!。]*$/;
const adjust = /主题|难度|简单|普通|困难|不限/;

async function progress(work,target,body) {
    const timer=setTimeout(()=>bot.sendText(target,body).catch(()=>{}),3000);
    try { return await work; }
    finally { clearTimeout(timer); }
}

// 回看只保留本群内主动发给机器人的普通问题。游戏只记录类别，不能重放原命令。
function remember(actor,key,start,save) {
    const {room,text}=actor;
    const rows=(history.get(room)||[]).filter(x=>start-x.time<600000);
    const match=save && !actor.gameOnly && /回看|查看|回顾|回复我|回答我|总结|说过|说了/.test(text) &&
        /(?:最近|前面|上面|刚才|之前|近)\s*(\d{1,3}|十|几)?\s*条?(?:消息|发言|对话|聊天|记录|我)/.exec(text);
    if (match) {
        const n=Math.max(1,Math.min(20,Number(match[1])||10));
        return rows.slice(-n).filter(x=>x.key===key && x.body).slice(-4).map(x=>x.body);
    }
    if (save && text==='清空对话') {
        mark(history,room,rows.filter(x=>x.key!==key));
        return;
    }
    const body=!save || text.length>300?'':title.test(text) || gameCmd.test(text) ||
        (hosts.get(room)?.until>start && (status.test(text) || adjust.test(text)))?'猜图':
        actor.level===3 && !command.test(text) && !/验证码|密码|密钥|账号|https?:\/\/|\d{7}/.test(text)?text:'';
    mark(history,room,[...rows.slice(-19),{key,time:start,body}]);
}

// 仅发送本次主人私聊的用量答复。SDK 1.1.0 的文本回执直接返回 id。
// 被动查询不领取、确认或放弃任何费用票据，未知结果也不重发。
async function replyUsage(target,text) {
    if (target.scope!=='c2c' || target.targetId!==ownerOpenId || !ownerOpenId.trim() ||
        typeof target.msgId!=='string' || !target.msgId.trim() || typeof text!=='string' ||
        db.prepare('SELECT uid FROM owners WHERE app=?').get(appId)?.uid!==ownerOpenId) return 'blocked';
    try {
        const reply=await bot.sendText(target,text);
        const id=reply?.id;
        return !reply?.degraded && typeof id==='string' && id.trim() && id.trim()!=='0'
            ? 'accepted' : 'unknown';
    } catch (error) {
        return Number.isInteger(error?.bizCode) && error.bizCode>0 ? 'rejected' : 'unknown';
    }
}

const themes = new Map();
const gameCmd = /^(?:(?:开始|玩|来一局)?(?:你画我猜|画图猜词|你画大家猜).*|下一题|再来一局|再来一题|结束猜图|结束你画我猜|猜图积分|我的猜图积分|你画我猜积分)[。！!]?$/u;
const attempt = /^(?:(?:我猜是?|答案是?|抢答|是不是|猜一下)[:： ]*)?[\u4e00-\u9fff]{1,8}[？?！!。]*$/u;
const command = /^(?:[\/@]|Nori|记梗|查梗|模型|清空|取消|查看|配置|设置|帮助|校准|我的|时间|授权|撤销|群名单|计算|绑定|提及|文件|整理|收集|测试|抢答|API)|余额|额度|用量|消耗|费用|发图|照片|图|画|生成|创作|绘制|换一张|再来一张|接入测试|指令|权限|管理员|强度|GPT|CSV/i;
const aside = /^(?:他|她|那位|你们俩|同意|确实|就是|附议|没错|对啊|我也是|我也觉得|说得对|收到|好的|嗯|哈哈)/;
function plain(msg) {
    return !msg.refMsgIdx && !msg.attachments?.length && !msg.msgElements?.length;
}
function mark(map,key,value) {
    if (map.size>=128 && !map.has(key)) map.delete(map.keys().next().value);
    map.set(key,value);
}

async function play(actor,msg,key,live) {
    const {text,room,gameOnly} = actor;
    if (!room || !plain(msg) || actor.mentions.some(m=>!m.is_you)) return false;
    const target=msg.replyTarget;
    const tag=text.match(/动物|植物|水果|美食|日用品|交通|自然|建筑|乐器|运动/)?.[0];
    if (!gameOnly && tag && !gameCmd.test(text)) mark(themes,room,{tag,until:Date.now()+120000});
    const host=drawing.get(room) || hosts.get(room);
    const follow=host?.until>Date.now() && (status.test(text) || (host.key===key && adjust.test(text)));
    const opening=!gameOnly && (title.test(text) || gameCmd.test(text));
    if (!opening && !follow &&
        !(live && attempt.test(text) && (!command.test(text) || /^(抢答|我猜|答案)/.test(text)))) return false;
    const context=themes.get(room);
    const category=context?.until>Date.now()?context.tag:'';
    const starting=opening && !live && !drawing.has(room) && !/结束|积分|进度/.test(text);
    if (starting) mark(drawing,room,{key,until:Date.now()+35000});
    const work=request(actor,'round',text,!gameOnly,false,'',{category})
        .finally(()=>{ if (starting) drawing.delete(room); });
    const result=await (opening?progress(work,target,'正在等待出题结果，题图受理后开始计时。'):work);
    if (!result) return gameOnly;
    if (result.closed) games.delete(room);
    if (result.closed && text.startsWith('结束')) hosts.delete(room);
    if (result.note) await bot.sendText(target,result.note);
    if (!result.sketch) return true;
    if (typeof result.ticket!=='string' || !/^[\da-f]{32}$/.test(result.ticket)) return true;
    let accepted=false;
    try {
        if (/^iVBORw0KGgo[\w+/=]{20,230000}$/.test(result.sketch)) {
            const reply=await bot.sendImage(target,{buffer:Buffer.from(result.sketch,'base64')});
            const image=reply?.message;
            accepted=!reply?.degraded && validReceipt(image);
        }
    } catch { /* 没有成功回执时不重发。 */ }
    const ready=await request(actor,'round_ack','',false,false,'',{ticket:result.ticket,accepted}).catch(()=>false);
    if (accepted && ready===true) {
        mark(games,room,Date.now()+90000);
        mark(hosts,room,{key,until:Date.now()+120000});
    }
    await bot.sendText(target,accepted && ready===true?'本群 90 秒抢答，直接说答案或发「抢答 答案」':'本轮未确认开启，请稍后再试。');
    return true;
}

// 开关只能选择一个群，不能指定替代主人。身份仅来自原有唯一绑定。
let ownerTurn;
const topicChange=/^(?:群主|大家|各位|老师|楼上|兄弟|谢谢|好吧|赞同|我也|你说得对|行吧|对的)|[@＠/]|[他她]|[0-9]{5,}|[a-z]+:|机器人|验证码|密钥|密码|帐号|账号|余额|账单|费用|管理|清空|撤销|联网|视频|照片|设置|指令|命令/i;
function eligible(actor,msg,maxAge=15000) {
    if (typeof config.ownerFollowRoom!=='string' || !config.ownerFollowRoom.trim() ||
        actor?.room!==config.ownerFollowRoom || actor.level!==3 || !ownerOpenId.trim() ||
        actor.master!==ownerOpenId || actor.peer!==ownerOpenId) return false;
    const age=Date.now()-Date.parse(msg.timestamp);
    return typeof msg.timestamp==='string' && age>=-1000 && age<=maxAge && typeof msg.messageId==='string' &&
        msg.messageId===msg.replyTarget.msgId && !msg.senderIsBot &&
        (!msg.raw?.author?.member_openid || msg.raw.author.member_openid===actor.uid) &&
        (!msg.raw?.group_openid || msg.raw.group_openid===actor.room) &&
        !msg.attachments?.length && !msg.raw?.message_reference &&
        !actor.mentions.some(m=>m.is_you!==true) && !msg.raw?.mentions?.some(m=>m.is_you!==true);
}
function ordinary(s) {
    return s.length>0 && s.length<=600 && !command.test(s) && !aside.test(s) &&
        !gameCmd.test(s) && !title.test(s) && !topicChange.test(s);
}
function validReceipt(reply) {
    return !reply?.degraded && typeof reply?.id==='string' && !!reply.id.trim() && reply.id.trim()!=='0';
}
function dialogEnabled(actor) {
    return actor.room && process.env.NORI_DIALOG_ROOM===sessionId({...actor,uid:''});
}

let recentDialog;
async function dialogAnswer(actor,mode,q,current,selected) {
    const now=Date.now(), direct=mode==='direct';
    if (!direct && (!current?.left || now>=current.hard || !selected || now-selected.stamp>=75000)) return;
    const rows=current?[current,...current.older]:[];
    const branch=selected?rows.slice(rows.indexOf(selected)).filter(r=>now-r.stamp<75000 && now<r.hard).slice(0,3):[];
    if (!direct && !branch.length) return;
    const key=sessionId(actor);
    const digest=createHash('sha256').update(q).digest('hex');
    if (recentDialog?.key===key && recentDialog.mode===mode && recentDialog.digest===digest && now-recentDialog.at<5000) {
        if (direct && !ownerTurn) ownerTurn=current;
        return;
    }
    recentDialog={key,mode,digest,at:now};
    const turns=branch.map(r=>r.lines.slice(1)).reverse();
    const hard=direct?now+150000:current.hard;
    const value=await request(actor,'follow',{mode,prompt:q,turns});
    if (Date.now()>=hard) return;
    if (!value || Object.keys(value).length!==1 || typeof value.reply!=='string' ||
        !value.reply.trim() || value.reply.length>1100)
        return mode==='implicit'?undefined:'对话服务暂时不可用，请稍后再试。';
    actor.dialog={hard,left:direct?3:current.left-1,older:branch.map(({older,...r})=>r)};
    return value.reply;
}

function saveTurn(key,room,origin,q,body,receipts,plan) {
    if (!receipts.length || !receipts.every(validReceipt) || !body.trim() || body.length>1200 ||
        /暂时不可用|服务未完成|正在处理中|验证码|密钥|密码|[0-9]{5,}/.test(body)) return;
    const refs=receipts.map(x=>x.ext_info?.ref_idx).filter(x=>typeof x==='string' && x.trim() && x!=='0');
    const stamp=Date.now();
    const {older=[],...last}=ownerTurn??{};
    const history=last.key===key ? [last,...older].filter(row=>stamp-row.stamp<75000).slice(0,3) : [];
    ownerTurn={key,room,lines:[origin,q,body],refs,stamp,interrupted:false,older:history,...plan};
}
function matches(row,q,msg) {
    if (!row || Date.now()-row.stamp>=75000 || Date.parse(msg.timestamp)<row.stamp-999 ||
        !ordinary(q) || /^(?:我猜|答案是)/.test(q) || msg.mentions?.length>1 || msg.raw?.mentions?.length>1) return false;
    if (msg.refMsgIdx) {
        const elements=msg.msgElements??[];
        return row.refs.includes(msg.refMsgIdx) && Array.isArray(elements) &&
            (!elements.length || (msg.msgType===103 && elements.length===1 &&
             elements[0]?.msg_idx===msg.refMsgIdx));
    }
    if (!plain(msg) || msg.mentions?.length || msg.raw?.mentions?.length || row.paused) return false;
    if (row.hard) return !row.interrupted && Date.now()-row.stamp<=25000 && q.length<=200 &&
        !/^(?:取消|停止|别回了|联网|好[的吧呀]?|行|收到|谢谢|赞同|附议|对啊|嗯+|哈哈+)[！!。 ]*$/.test(q);
    if (/^(?:不至于|不可能|开玩笑|当真|真的|真的假的|怎么会|[骗逗唬哄蒙][我人])(?:的|了)?(?:[吗吧嘛啊呀][?？!！。]?|[?？])$/.test(q))
        return !row.interrupted && Date.now()-row.stamp<=15000;
    if (/^(?:你刚才说|接着讲|继续说|换个例子|(?:请|能不能|可以)?再(?:举|展开|详细|具体|讲|说|解释))/.test(q)) return true;
    if (!/[?？吗呢]|为什么|怎么|如何|多少|哪里|什么/.test(q)) return false;
    if (/^(?:那|然后)?(?:为什么|怎么回事|具体呢|然后呢|还有呢)[?？。]?$/.test(q)) return !row.interrupted;
    return [...q.matchAll(/(?=([\u4e00-\u9fff]{2}))/g)].some(([,pair])=>
        !/^(怎么|什么|为什|如何|么呢|这个|那个|可以|一个|觉得)$/.test(pair) &&
        row.lines.some(line=>line.includes(pair)));
}

async function receive(msg) {
    const start = Date.now();
    const live=(games.get(msg.groupOpenid)||0)>start;
    const actor=acl.identify(msg,true,Boolean(msg.refMsgIdx));
    if (!actor) return;
    const target = msg.replyTarget;
    if ((!actor.room && target.targetId!==actor.uid) || msg.senderId!==actor.uid) return;
    const key = sessionId(actor);
    const eventKey = createHash('sha256').update(key+target.msgId).digest('hex');
    db.prepare('DELETE FROM seen WHERE stamp<?').run(start-86400000);
    if (!dedupe.run(eventKey,start).changes) return;
    if (!ownerOpenId && actor.gameOnly) return;
    const allowed=eligible(actor,msg);
    if (ownerTurn && (start-ownerTurn.stamp>=75000 || start>=ownerTurn.hard)) ownerTurn=undefined;
    if (ownerTurn?.key===key && actor.peer!==ownerOpenId) ownerTurn=undefined;
    if (actor.gameOnly && /^(?:抢答|我猜|答案是)/.test(actor.text) && !live) return;
    const previous=ownerTurn?.key===key ? ownerTurn : undefined;
    const linked=previous && msg.refMsgIdx ?
        [previous,...previous.older].find(row=>row.refs.includes(msg.refMsgIdx)) : previous;
    const follow=allowed && (actor.gameOnly || msg.refMsgIdx) && matches(linked,actor.text,msg);
    if (actor.room && msg.refMsgIdx && !allowed) return;
    const solo=plain(msg) && !actor.mentions.some(m=>!m.is_you);
    if (actor.room && !solo) {
        remember(actor,key,start,false);
        for (const window of windows.values()) if (window.room===actor.room) window.until=0;
    }
    if (actor.room && msg.refMsgIdx && !follow) {
        if (previous && allowed) console.log('qq: follow ref_miss');
        return;
    }
    if (actor.room && msg.rawEventType==='GROUP_MESSAGE_CREATE' && !actor.gameOnly &&
        !actor.mentions.some(m=>m.is_you===true) && /^(?:说的|说得|刚才说|好像在|又在|是个|的|(?:刚刚|最近|已经)?(?:更新了|升级了|被人|在群里))/.test(actor.text)) return;
    if (actor.room && actor.mentions.some(m=>!m.is_you) &&
        !/^(?:提及测试|授权|撤销|设置|管理员|成员|群名单|绑定|屏蔽|解除|移除|取消)/.test(actor.text)) return;
    if (actor.room) {
        for (const [session,other] of windows)
            if (other.room===actor.room && session!==key) other.until=0;
    }
    if (ownerOpenId && actor.room && (live || drawing.has(actor.room) || hosts.get(actor.room)?.until>start || title.test(actor.text) || gameCmd.test(actor.text) || /动物|植物|水果|美食|日用品|交通|自然|建筑|乐器|运动/.test(actor.text))) {
        try {
            if (await play(actor,msg,key,live)) {
                if (!actor.gameOnly && solo && (title.test(actor.text) || gameCmd.test(actor.text)))
                    remember(actor,key,start,true);
                return;
            }
        }
        catch { if (!actor.gameOnly) await bot.sendText(target,'猜图服务未确认，未重试。'); return; }
    }
    if (ownerTurn && ownerTurn.room===actor.room && ownerTurn.key!==key) ownerTurn.interrupted=true;
    if (previous && !actor.gameOnly && !msg.refMsgIdx && !active.has(key)) {
        if (allowed && dialogEnabled(actor)) actor.previous=previous;
        ownerTurn=undefined;
    }
    const batch=windows.get(key);
    const addressed=!actor.gameOnly || (batch && batch.until>start && !aside.test(actor.text) && !command.test(actor.text));
    const rows=ownerOpenId && actor.room && solo && !follow && remember(actor,key,start,Boolean(addressed));
    if (rows) {
        let answer='没有找到你在本群直接问我的问题，请重发。';
        if (rows.at(-1)==='猜图') {
            const state=await request(actor,'round','猜图进度',true);
            answer='你之前提到了猜图。'+(state?.note||'暂时无法核实进度。');
        } else if (actor.level===3 && rows.length) {
            if (active.has(key) || active.size>=4) return;
            active.add(key);
            try {
                const result=await request(actor,'recall',rows.filter(x=>x!=='猜图'));
                answer=typeof result==='string'?result.slice(0,1100):'暂时无法回看。';
            } finally { active.delete(key); }
        }
        await bot.sendText(target,answer);
        return;
    }
    const merge=actor.room && actor.level===3 && plain(msg) && !actor.mentions.some(m=>!m.is_you) &&
        !command.test(actor.text) && !gameCmd.test(actor.text) && !title.test(actor.text) && !aside.test(actor.text) &&
        !live && actor.text.length>0 && actor.text.length<=600;
    if (batch && batch.strict && (!allowed || !ordinary(actor.text) || !actor.gameOnly ||
        batch.lines.join('\n').length+1+actor.text.length>600)) batch.until=0;
    if (batch && merge && batch.lines.length<6 && batch.until>start) {
        batch.lines.push(actor.text);
        return;
    }
    if (follow) {
        if (active.has(key) || active.size>=4) return;
        previous.paused=true;
        console.log(msg.refMsgIdx?'qq: follow quoted':'qq: follow implicit');
        active.add(key);
        try {
            let q=actor.text;
            if (!msg.refMsgIdx && merge) {
                const group={room:actor.room,strict:true,lines:[q],until:start+600};
                windows.set(key,group);
                try { await new Promise(done=>setTimeout(done,600)); }
                finally { windows.delete(key); }
                q=group.lines.join('\n');
            }
            if (!eligible(acl.identify(msg,true,true),msg)) return;
            const answer=dialogEnabled(actor)?
                await dialogAnswer(actor,msg.refMsgIdx?'quote':'implicit',q,previous,linked):
                await request(actor,'follow',[...linked.lines,q]);
            if (typeof answer!=='string' || !answer.trim() || answer.length>1100 ||
                !eligible(acl.identify(msg,true,true),msg,80000)) return;
            const receipt=await bot.sendText(target,answer);
            saveTurn(key,actor.room,linked.lines[0],q,answer,[receipt],actor.dialog);
        } finally { active.delete(key); }
        return;
    }
    if (actor.gameOnly) {
        if (allowed && previous) {
            previous.paused=true;
            console.log('qq: follow paused');
        }
        return;
    }
    console.log('qq: received',msg.rawEventType,'owner',actor.level===3,'attachments',msg.attachments?.length||0);
    if (active.has(key) || active.size>=4) {
        await bot.sendText(target,'上一条还在处理，请稍后再试。');
        return;
    }
    active.add(key);
    try {
        if (merge) {
            const group={room:actor.room,strict:allowed,lines:[actor.text],until:start+600};
            windows.set(key,group);
            try { await new Promise(done=>setTimeout(done,600)); }
            finally { windows.delete(key); }
            if (group.lines.length>1) actor.text=group.lines.join('\n');
        }
        let answer;
        try { answer = await route(actor,msg); }
        catch { console.log('qq: route failed'); answer='服务暂不可用，请稍后再试。'; }
        if (answer===usageHandled) return;
        const processed = Date.now();
        if (Array.isArray(answer?.pages) && !actor.room && actor.level>=2) {
            for (const page of answer.pages) {
                if (typeof page==='string' && page.length<=1200) await bot.sendText(target,page);
            }
        } else if (answer?.art) {
            const current=acl.identify(msg);
            const allowed=answer[memberOrder]===true
                ? addressedMember(current,msg) && current.level===actor.level
                : current?.level>=2 && actor.level>=2;
            if (!allowed || sessionId(current)!==key || target.targetId!==(current.room || current.uid)) {
                if (typeof answer.art_ticket==='string' && /^[a-f0-9]{32}$/.test(answer.art_ticket))
                    await request(actor,'art_receipt','',false,false,'',{ticket:answer.art_ticket,accepted:false});
                return;
            }
            await deliverArt(bot,target,answer,(ticket,accepted)=>
                request(actor,'art_receipt','',false,false,'',{ticket,accepted}));
        } else if (typeof answer?.paragraph==='string') {
            if (/^(?:iVBORw0KGgo|\/9j\/)[A-Za-z0-9+/=]{16,1500000}$/.test(answer.guide)) {
                if (answer.guide.startsWith('/9j/')) await bot.sendText(target,answer.paragraph.split('\n')[0].slice(0,180));
                try { await bot.sendImage(target,{buffer:Buffer.from(answer.guide,'base64')}); }
                catch { await bot.sendText(target,answer.paragraph.slice(0,1200)); }
            } else await bot.sendText(target,answer.paragraph.slice(0,1200));
        } else if (answer?.sticker && /^iVBORw0KGgo[A-Za-z0-9+/=]{16,270000}$/.test(answer.sticker)) {
            for (const line of answer.text.split('\n').filter(Boolean).slice(0,2)) {
                await bot.sendText(target,line);
            }
            await bot.sendImage(target,{buffer:Buffer.from(answer.sticker,'base64')});
        } else if (Array.isArray(answer)) {
            if (actor.chatPrompt && !eligible(acl.identify(msg),msg,80000)) return;
            const receipts=[];
            for (const [i,line] of answer.entries()) {
                if (i) await new Promise(resolve=>setTimeout(resolve,450));
                receipts.push(await bot.sendText(target,line));
            }
            if (actor.chatPrompt) saveTurn(key,actor.room,actor.chatPrompt,actor.chatPrompt,answer.join(' '),receipts,actor.dialog);
        } else if (answer) await bot.sendText(target,answer);
        console.log('qq: submitted',target.scope,'processing_ms',processed-start,'delivery_ms',Date.now()-processed);
    } finally {
        active.delete(key);
    }
}

bot.on('ready',()=>console.log('qq: ready'));
bot.on('error',error=>console.log('qq: gateway error',Number(error?.bizCode)||0));
bot.on('message',(_,msg)=>receive(msg).catch(error=>console.log('qq: delivery failed',Number(error.bizCode)||0)));
try { await bot.start(); }
catch { console.log('qq: start failed'); process.exitCode=1; }
