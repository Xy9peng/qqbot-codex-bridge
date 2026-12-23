// 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
import { QQBot } from '@tencent-connect/qqbot-nodejs';
import { DatabaseSync } from 'node:sqlite';
import { readFileSync } from 'node:fs';
import { execFileSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { createConnection } from 'node:net';
import { access } from './qq-access.mjs';
import { guestChat } from './qq-guest.mjs';

const config = JSON.parse(readFileSync('/etc/qbridge-qq/config.json','utf8'));
const bot = new QQBot({appId:config.appId, appSecret:config.appSecret});
const db = new DatabaseSync('qq.db');
db.exec('CREATE TABLE IF NOT EXISTS owners(app TEXT PRIMARY KEY, uid TEXT); CREATE TABLE IF NOT EXISTS seen(id TEXT PRIMARY KEY, stamp INTEGER)');
/** 通过当前机器人凭据读取 room 的一页官方成员数据；cursor 为空时从首页开始，不记录响应。 */
async function memberPage(room,cursor) {
  const token=await bot.tokenManager.getAccessToken(config.appId,config.appSecret);
  const path='/v2/groups/'+encodeURIComponent(room)+'/members?cursor='+encodeURIComponent(cursor);
  return bot.apiClient.request(token,'GET',path,undefined,{timeoutMs:8000});
}
const permissions=access(db,config.appId,memberPage);
db.exec('CREATE TABLE IF NOT EXISTS preferences(app TEXT PRIMARY KEY, model TEXT, effort TEXT)');
let settings = db.prepare('SELECT model,effort FROM preferences WHERE app=?').get(config.appId)
  ?? {model:'default',effort:'low'};
let history = [];
/** actor 为已验证的群身份，pages 为私密结果。仅投递绑定私聊，返回不含正文的群提示。 */
async function deliver(actor,pages) {
  if (!actor.peer || actor.level<2) return '没有可验证的私聊地址，未公开结果。';
  let sent=0;
  try {
    for (const content of pages) {
      await bot.sendText({scope:'c2c',targetId:actor.peer},content);
      sent++;
    }
    return '已提交私信 '+sent+' 条。';
  } catch (e) {
    console.log('QQ_PRIVATE_FAILED',Number(e.code)||0);
    return 'QQ 未能完成私信投递（已提交 '+sent+'/'+pages.length+'），没有在群里公开内容。';
  }
}
let busy = false;

/** 解析主人调整模型的 text，持久化已支持的组合；返回确认或纠错提示。 */
function changeModel(text) {
  const match = /^模型\s+(default|[a-zA-Z0-9][a-zA-Z0-9._-]{0,95})(?:\s+(low|medium|high))?$/.exec(text);
  if (!match) return '格式为「模型 模型名 low」，强度可选 low、medium 或 high。默认模型用 default。';
  const model=match[1], effort=match[2] ?? settings.effort;
  db.prepare('INSERT OR REPLACE INTO preferences VALUES (?,?,?)').run(config.appId,model,effort);
  settings={model,effort};
  return 'QQ 私聊已设置：'+model+' / '+effort+'。定时任务不变。';
}

/** 将主人 text 与最近四轮发给本地服务；用原消息 msg 复核授权，返回答复并更新内存。 */
async function chat(text,msg) {
  if (busy) return '正在回答上一条消息，请稍后再发。';
  busy=true;
  const group=msg.replyTarget.scope==='group';
  const messages=[...(group?[]:history),{role:'user',content:text}];
  const socket=createConnection('/run/qbridge-chat.sock');
  try {
    socket.setTimeout(118000,()=>socket.destroy(new Error('timeout')));
    socket.write(JSON.stringify({...settings,messages})+'\n');
    let data='';
    socket.setEncoding('utf8');
    for await (const block of socket) data+=block;
    const result=JSON.parse(data);
    if (result.error) return result.error;
    if (!result.text) return '未收到正文，请稍后再试。';
    // 模型只能选择固定的只读查询，不解析模型生成的授权、确认或任务写入指令。
    const tool=/^QBRIDGE:(状态|任务|结果|模型|待审批|授权列表)$/.exec(result.text);
    if (tool) {
      const actor=permissions.identify(msg);
      if (actor?.level!==3) return '无权限。';
      if (group && ['待审批','授权列表'].includes(tool[1])) return '请私聊查询授权信息。';
      const result=permissions.manage(actor,tool[1]) ?? command(tool[1],msg);
      if (!group) return result;
      return deliver(actor,[result]);
    }
    const answer=result.text.length>900?result.text.slice(0,880)+'…（可要求分段回答）':result.text;
    if (!group) history=[...messages,{role:'assistant',content:answer}].slice(-8);
    return answer;
  } finally {
    socket.destroy();
    busy=false;
  }
}

/** 处理所有群的明确 @ 消息 text，返回基础命令结果，不访问私人数据或模型。 */
async function groupReply(text,actor) {
  const question=text.replace(/^<@!?\d+>\s*/,'').trim();
  if (/^(你好|在吗|状态|ping)[？?！!]?$/i.test(question)) return '我在线。@我 发送「帮助」查看群命令。';
  if (question==='时间') return '北京时间 '+new Date(Date.now()+28800000).toISOString().slice(0,19).replace('T',' ');
  const calc=/^计算\s*(-?\d{1,7})\s*([+*/×÷-])\s*(-?\d{1,7})$/.exec(question);
  if (calc) {
    const a=Number(calc[1]), b=Number(calc[3]);
    if (!b && '/÷'.includes(calc[2])) return '除数不能为零。';
    return '结果：'+({'+':a+b,'-':a-b,'*':a*b,'×':a*b,'/':a/b,'÷':a/b})[calc[2]];
  }
  if (text!=='帮助' && !/^(授权|提权|管理员|撤销|拒绝|确认|待审批|群名单|取回|查看|取消|任务|结果|模型|绑定|关联)/.test(text)) {
    const answer=await guestChat(actor,text);
    if (answer) return answer;
  }
  return '基础命令：帮助、状态、时间、计算 17×23、我的权限。访客 AI 尚未启用。';
}

/** 处理已校验的 text 和原消息 msg，返回回复；固定参数调用队列，可能创建或取消任务。 */
function command(text,msg) {
  const actor=permissions.identify(msg);
  if (!actor?.peer || actor.level<2) return '无权限。';
  const admin=actor.level===2;
  if (text === '帮助') return 'Nori：状态 / 模型 / 任务 / 结果 / 查看 运行号 / 取消 任务号\n单次、每天或每周 YYYY-MM-DD HH:mm 内容（北京时间）\n'+
    (admin?'仅支持自己的 @health 或 备忘 内容，不调用主人模型。':'群内：提权 @成员 / 撤销 @成员 / 获取所有用户的ID（自动私信）\n私聊：绑定群身份 / 授权列表 / 管理员 完整OpenID');
  if (/^(模型|当前模型|查看模型|聊天模型)$/.test(text)) return settings.model+' / '+settings.effort;
  if (text==='清空对话' && !actor.room && !admin) {
    if (busy) return '请等当前回复结束再清空。';
    history=[];
    return '已清空临时对话。';
  }
  if (/^模型\s+/.test(text)) return admin?'仅主人可以修改模型。':changeModel(text);
  if (text === '状态') {
    const mem = readFileSync('/proc/meminfo','utf8').match(/MemAvailable:\s+(\d+)/);
    return '在线，可用内存 '+Math.floor(Number(mem[1])/1024)+' MiB';
  }
  const args = ['/opt/qbridge/runner.py'];
  let input = '';
  const query = /^(查看|取消)\s+(\d{1,10})$/.exec(text);
  const job = /^(单次|每天|每周)\s+(\d{4}-\d\d-\d\d \d\d:\d\d)\s+([\s\S]+)$/.exec(text);
  if (admin && ((job && !/^(@health$|备忘\s+\S)/.test(job[3])) || /^提问/.test(text)))
    return '仅支持 @health 或 备忘 内容。管理员未配置独立模型。';
  if (query) args.push(query[1]==='查看'?'read':'cancel',query[2]);
  else if (text==='任务'||text==='结果') args.push(text==='任务'?'list':'results');
  else if (job || /^提问\s+\S/.test(text)) {
    // 即时问答也交给现有单任务调度器，避免多个模型进程占满内存。
    const at = new Date(Date.now()+8*3600000).toISOString().slice(0,16).replace('T',' ');
    input = JSON.stringify(job ? {at:job[2],days:{单次:0,每天:1,每周:7}[job[1]],prompt:job[3]} :
      {at,prompt:text.slice(2).trim()});
    args.push('add');
  } else return admin?groupReply(text,actor):chat(text,msg);
  const out = execFileSync('/usr/bin/python3',['-B',...args],{input,encoding:'utf8',timeout:5000,
    stdio:['pipe','pipe','pipe'],env:{LANG:'C.UTF-8',PYTHONIOENCODING:'utf-8',
      QBRIDGE_APP:config.appId,QBRIDGE_PEER:admin?actor.peer:''}}).trim();
  if (args[1]==='add') return '已登记：编号、时间、间隔天数：'+out;
  if (args[1]==='cancel') return out==='1'?'已取消':'未找到等待中的任务';
  if (args[1]==='read') return out.slice(0,800)||'尚无正文';
  return out.split('\n').filter(Boolean).slice(0,6).map(line=>{
    const r=JSON.parse(line);
    return r.task ? '运行 '+r.id+' 任务 '+r.task+' '+r.status+' 邮件 '+r.mail :
      '任务 '+r.id+' '+r.due+' '+r.state;
  }).join('\n')||'暂无记录';
}

/** msg 为 SDK 原消息；按平台身份鉴权去重，返回答复或 Promise。 */
async function dispatch(msg) {
  const actor=permissions.identify(msg);
  if (!actor) return '';
  const target=msg.replyTarget;
  const text=actor.text;
  if (text.length>4000 || (!actor.room && !text)) return '';
  if (!actor.master) {
    if (actor.room) return '';
    if (Date.now()>config.expires || createHash('sha256').update(text).digest('hex')!==config.digest) return '';
    db.prepare('INSERT INTO owners VALUES (?,?)').run(config.appId,target.targetId);
    return '主人绑定完成。发送「帮助」查看指令。';
  }
  db.prepare('DELETE FROM seen WHERE stamp<?').run(Date.now()-86400000);
  const key=createHash('sha256').update(JSON.stringify([config.appId,actor.room,actor.uid,target.msgId])).digest('hex');
  if (!db.prepare('INSERT OR IGNORE INTO seen VALUES (?,?)').run(key,Date.now()).changes) return '';
  const response=await permissions.manage(actor,text);
  if (response?.privatePages && actor.room && actor.level===3) return deliver(actor,response.privatePages);
  if (response!==undefined) return response;
  if (actor.room && /^(测试|你好|现在几点了?|时间)[?？!！。]?$/.test(text))
    return text.includes('几点')||text.startsWith('时间')?groupReply('时间',actor):'Nori 在。';
  if (actor.level>=2 && actor.peer) {
    if (actor.room && !text) return 'Nori 在。';
    // 私密查询与任务回执绝不发到群里；只在同一私聊身份下领取。
    if (actor.room && /^(状态|任务|结果|查看\s+\d+|取消\s+\d+|单次\s|每天\s|每周\s|提问\s)/.test(text)) {
      const result=command(text,msg);
      if (typeof result!=='string') return result;
      return deliver(actor,[result]);
    }
    return command(text,msg);
  }
  if (actor.level>=1 && text==='模型') return settings.model+' / '+settings.effort;
  return groupReply(text,actor);
}

bot.on('ready',()=>console.log('QQ_READY'));
bot.on('error',()=>console.error('QQ_GATEWAY_ERROR'));
// 仅回复事件原目标，日志不包含消息、用户标识或凭据。
bot.on('message',async (_,msg)=>{
  let reply;
  try { reply=await dispatch(msg); }
  catch { console.log('QQ_COMMAND_ERROR'); reply='处理失败，请检查指令或稍后重试。'; }
  if (reply) {
    try { await bot.sendText(msg.replyTarget,reply); }
    catch { console.log('QQ_REPLY_ERROR'); }
  }
});
try { await bot.start(); } catch { console.error('QQ_START_ERROR'); process.exitCode=1; }
