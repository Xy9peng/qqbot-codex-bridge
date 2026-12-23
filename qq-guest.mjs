// 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
// 独立访客模型，不读取主人会话、工具或任务。未提供配置时不联网。
import { existsSync, readFileSync } from 'node:fs';
const path='/etc/qbridge-qq/guest.json';
const cfg=existsSync(path)?JSON.parse(readFileSync(path,'utf8')):null;
const histories=new Map();
const running=new Set();

/** messages 为已完成的问答，返回最多 1024 个 Unicode 字符的最近历史，不改原列表。 */
export function recent(messages) {
  const kept=[];
  let left=1024;
  for (let i=messages.length-1;i>=0 && left;i--) {
    const chars=Array.from(messages[i].content).slice(-left);
    if (chars.length) kept.unshift({role:messages[i].role,content:chars.join('')});
    left-=chars.length;
  }
  return kept;
}

/** actor 是已校验发送者，text 是本次问题；只向独立 API 发送本会话内容并更新内存，未启用返回空值。 */
export async function guestChat(actor,text) {
  if (!cfg?.enabled || !text) return;
  const key=JSON.stringify([actor.room,actor.uid]);
  if (running.has(key) || running.size>=3) return '聊天繁忙，请稍后再试。';
  if (text==='清空对话') {
    histories.delete(key);
    return '本会话记忆已清空。';
  }
  running.add(key);
  try {
    if (new URL(cfg.endpoint).protocol!=='https:' || !cfg.key || !cfg.model) throw Error();
    const messages=[...(histories.get(key)||[]),{role:'user',content:text}];
    const res=await fetch(cfg.endpoint,{method:'POST',redirect:'error',signal:AbortSignal.timeout(45000),
      headers:{Authorization:'Bearer '+cfg.key,'Content-Type':'application/json'},
      body:JSON.stringify({model:cfg.model,max_tokens:480,messages:[
        {role:'system',content:'你是 Nori，只提供简洁文字聊天，没有权限访问服务器、授权或执行任务。'},...messages]})});
    if (!res.ok) throw Error();
    const reply=(await res.json()).choices[0].message.content.trim().slice(0,900);
    if (!reply) throw Error();
    histories.delete(key);
    if (histories.size>=128) histories.delete(histories.keys().next().value);
    histories.set(key,recent([...messages,{role:'assistant',content:reply}]));
    return reply;
  } catch { return '访客模型暂不可用。'; }
  finally { running.delete(key); }
}
