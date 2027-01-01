// 2026/12/30 17:55:00  Maintainers  独立 API 接入示例，运行时配置由部署者提供。
const last = new Map();

/** 用 actor、msg 和会话摘要 key 核验直接点图。通过 request 查询，返回作品或空值，短时缓存成功的检索条件。 */
export async function artQuery(actor,msg,key,request) {
    if (![2,3].includes(actor.level) || msg.refMsgIdx || msg.attachments?.length ||
        actor.mentions.some(m=>!m.is_you) ||
        (actor.room && msg.rawEventType!=='GROUP_AT_MESSAGE_CREATE' && !actor.mentions.some(m=>m.is_you))) return null;
    const now=Date.now();
    for (const [id,row] of last) if (row.until<=now) last.delete(id);
    const text=actor.text.trim();
    const repeat=/^(同角色)?(再来|换|再发|再找|下)(一?张|一?幅|一个|个|图)(同角色的|角色的|图)?(吧|呀)?[。！!？?]?$/.test(text);
    if (!repeat && !/生成|绘制|画|创作|图|立绘|插画|原画|壁纸|写真|照片|实拍|人像|馆藏|穿搭|泳装|比基尼|(?:发|要|来|找|给|看|求|换|搜|整)一?[张幅]/iu.test(text)) return null;
    const query=repeat ? last.get(key)?.text : text;
    if (!query) return '上次的点图条件已过期，请补充作品或角色';
    const reply=await request(actor,'art',query,true);
    if (reply?.art && !reply.generated && query.length<=100) {
        if (last.size>=128) last.delete(last.keys().next().value);
        last.set(key,{text:query,until:now+600000});
    } else if (!repeat && reply) last.delete(key);
    return reply;
}

/** 把 answer 内的 JPEG 及来源经 bot 发往本次 target。图片被拒时仅返回失败说明，不重发。 */
export async function deliverArt(bot,target,answer,confirm) {
    const ticket=answer.art_ticket;
    if (typeof ticket!=='string' || !/^[a-f0-9]{32}$/.test(ticket) || typeof confirm!=='function')
        return bot.sendText(target,'图片回执信息无效，未发送');
    let accepted=false;
    let reason='作品图片格式或大小不符合发送要求';
    try {
        if (typeof answer.art==='string' && /^\/9j\/[A-Za-z0-9+/=]{16,390000}$/.test(answer.art)) {
            const result=await bot.sendImage(target,{buffer:Buffer.from(answer.art,'base64')});
            const id=result?.message?.id;
            accepted=typeof id==='string' && id.trim().length>0 && id.trim()!=='0';
            reason='QQ 未返回图片消息编号，无法确认是否送达';
        }
    } catch {
        reason='QQ 图片发送失败或超时，未重试';
    }
    try {
        if (await confirm(ticket,accepted)!==true) console.log('qq: image history unavailable');
    } catch {
        console.log('qq: image history unavailable');
    }
    if (!accepted) return bot.sendText(target,reason);
    if (answer.paragraph) await bot.sendText(target,answer.paragraph.slice(0,1000));
}
