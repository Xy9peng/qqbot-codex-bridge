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
        socket.setTimeout(receipt ? 6000 : 215000, () => socket.destroy(new Error('timeout')));
        socket.setEncoding('utf8');
        const room = actor.room ? sessionId({...actor,uid:''}) : '';
        socket.write(JSON.stringify({session:sessionId(actor),room,level:actor.level,direct,report,picture,full:actor.level>0,op,text,...receipt})+'\n');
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
    // 2026/12/28 12:51:46  Maintainers  仅主人本人查询。用已关联私聊身份核实群内查询，金额回复原会话。
    if (/额度|余额|用量|费用|消耗|剩|多少钱|api.*多少/i.test(text.normalize('NFKC'))) {
        const owner = level===3 && peer && peer===actor.master;
        const direct = !msg.refMsgIdx && !msg.attachments?.length &&
            (!room || msg.rawEventType==='GROUP_AT_MESSAGE_CREATE' || actor.mentions.some(m=>m.is_you===true));
        const answer = await request(owner && direct ? actor : {...actor,level:0},'quota',text);
        if (answer!==null) return answer;
    }
    // 2026/12/28 12:30:14  Maintainers  限定群内真实 @，不接受引用、其他提及或附件触发设置。
    if (room && /模型|强度|力度|gpt|astra|sol|[56]\./i.test(text)) {
        const direct = (msg.rawEventType==='GROUP_AT_MESSAGE_CREATE' || actor.mentions.some(m=>m.is_you===true))
            && !msg.refMsgIdx && !msg.msgElements?.length && !msg.attachments?.length
            && !actor.mentions.some(m=>!m.is_you);
        const answer = await request(actor,'setting',text,direct);
        if (answer!==null) return answer;
    }
    const art = await artQuery(actor,msg,key,request);
    if (art) return art;
    if (text==='时间') return '北京时间 '+new Date(Date.now()+28800000).toISOString().slice(0,19).replace('T',' ');
    // 2026/12/30 14:41:00  Maintainers  官号共用后端私聊表格和语义解析，未命中时按原角色分流。
    if (level>=2 && !room && !msg.refMsgIdx && !msg.attachments?.length && !actor.mentions.length &&
        /人设|人格|性格|占比|权重|比例|[%％]|参数|配置|设置|指令|命令|帮助|规则|温柔|回怼|怼人|可爱|萌|毒舌|嘴臭|菜单|功能|攻击性|三角洲平台|三角洲来源|联网排版|图|视频|插画|裸|动画/iu.test(text)) {
        const configReply = await request(actor,'preferences',text,true);
        if (configReply) return configReply;
    }
    if (text==='帮助' || (!text && !msg.attachments?.length)) {
        return 'Nori 在线。时间、我的权限、绑定群身份。主人和管理员可在群里 @ 我发送「模型列表」「模型 5.4 mini 低」「推理强度 高」。主人和管理员可直接「搜图 角色名」「再来一张」。主人可用「API余额」（群内查询公开金额）「接入测试」「文件测试」「提及测试 @成员」「唤醒检测」「群名单」「收集成文件 主题」「清空对话」，私聊发「整理CSV」后再传表格。';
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
    const result = await request(actor,'chat',prompt,direct,Boolean(report));
    if (!report && typeof result?.paragraph==='string') return result;
    if (!report && result?.sticker) return result;
    if (typeof result!=='string') return '服务未完成。';
    if (report && !result.startsWith('聊天暂时不可用')) {
        const failed = await sendDocument(target,'Nori.txt',result);
        return failed?failed+'\n'+result.slice(0,850):'';
    }
    return result.slice(0,1200).split('\n').filter(Boolean).slice(0,3);
}

/** 仅处理腾讯真实投递的 msg，严格绑定目标、去重和限流，不记录正文或标识。 */
async function receive(msg) {
    const start = Date.now();
    const actor = acl.identify(msg);
    if (!actor) return;
    const target = msg.replyTarget;
    if ((!actor.room && target.targetId!==actor.uid) || msg.senderId!==actor.uid) return;
    const key = sessionId(actor);
    const eventKey = createHash('sha256').update(key+target.msgId).digest('hex');
    db.prepare('DELETE FROM seen WHERE stamp<?').run(start-86400000);
    if (!dedupe.run(eventKey,start).changes) return;
    console.log('qq: received',msg.rawEventType,'owner',actor.level===3,'attachments',msg.attachments?.length||0);
    if (active.has(key) || active.size>=4) {
        await bot.sendText(target,'上一条还在处理，请稍后再试。');
        return;
    }
    active.add(key);
    try {
        let answer;
        try { answer = await route(actor,msg); }
        catch { console.log('qq: route failed'); answer='服务暂不可用，请稍后再试。'; }
        const processed = Date.now();
        if (Array.isArray(answer?.pages) && !actor.room && actor.level>=2) {
            for (const page of answer.pages) {
                if (typeof page==='string' && page.length<=1200) await bot.sendText(target,page);
            }
        } else if (answer?.art) {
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
            for (const [i,line] of answer.entries()) {
                if (i) await new Promise(resolve=>setTimeout(resolve,450));
                await bot.sendText(target,line);
            }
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
