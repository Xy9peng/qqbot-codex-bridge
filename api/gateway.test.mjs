// 执行真实入口、权限表及消息去重。所有外部接口在导入时替换。
import {registerHooks} from 'node:module';
import {DatabaseSync} from 'node:sqlite';
import {test} from 'node:test';
import {createHash} from 'node:crypto';
import assert from 'node:assert/strict';

const operations=[],out=[];
const owner='sample-owner';
const ticket='d'.repeat(32);
let handler,db,sequence=0,confirmed=true,ready,receipt,slow=false;
const destinations=[];
class Store extends DatabaseSync {
    constructor() { super(':memory:'); db=this; }
}
class LocalBot {
    on(event,start) { if (event==='message') handler=start; if (event==='ready') ready=start; }
    async start() {}
    async sendText(target,text) {
        out.push(text);
        destinations.push(target);
        if (receipt instanceof Error) throw receipt;
        return receipt;
    }
    async sendImage(target,media) {
        out.push(media.buffer[0]===137?'sketch':'jpeg');
        return confirmed?{message:{id:'msg'}}:{message:{id:'0'}};
    }
}

function answer(req) {
    operations.push(req);
    switch(req.op) {
    case 'member_draw':
        if (req.text.endsWith('变更')) db.exec("INSERT INTO grants(app,room,uid,level,pending) VALUES('demo','test-room','changed',1,0)");
        return {art:'/9j/'+'A'.repeat(28),art_ticket:ticket,generated:true,search:req.text.endsWith('混入')};
    case 'quota': return req.level>=2 && !req.room?'账本':'请私聊';
    case 'recall': return '回看回答';
    case 'follow':
        if (req.text.mode) return req.text.prompt==='要出门了'?{silent:true}:{reply:'天气变化'};
        return '续答';
    case 'chat': return '回复';
    case 'round_ack':
    case 'art_receipt': return req.accepted;
    case 'round':
        if (req.text==='猜图进度' || req.text==='图呢？') return {note:'题图已受理'};
        if (req.text==='不限，简单') return {note:'下一题按不限、简单'};
        if (req.text.includes('你画我猜')) return {sketch:'iVBORw0KGgo'+'A'.repeat(29),ticket};
        if (req.text==='圆盘') return {closed:true,note:'命中'};
        return null;
    case 'art': return {art:'/9j/'+'A'.repeat(28),art_ticket:ticket,generated:true,paragraph:'生成说明'};
    default: return null;
    }
}
function connect() {
    let result;
    return {setTimeout(){},setEncoding(){},destroy(){},write(s){result=answer(JSON.parse(s));},
            async *[Symbol.asyncIterator](){
                if (slow && result?.art) await new Promise(done=>setTimeout(done,3200));
                yield JSON.stringify(result);
            }};
}
globalThis.fixture={LocalBot,Store,connect,config:{appId:'demo',appSecret:'test',ownerOpenId:owner,
    ownerFollowRoom:'dialog'}};
const mocks=new Map([
    ['node:fs','export function readFileSync(){return JSON.stringify(globalThis.fixture.config)}'],
    ['node:net','export const createConnection=globalThis.fixture.connect'],
    ['node:sqlite','export const DatabaseSync=globalThis.fixture.Store'],
    ['@tencent-connect/qqbot-nodejs','export const QQBot=globalThis.fixture.LocalBot']
]);
const hook=registerHooks({resolve(id,ctx,next){
    if (!ctx.parentURL?.endsWith('/nori-api-bot.mjs') || !mocks.has(id)) return next(id,ctx);
    return {shortCircuit:true,url:'data:text/javascript,'+encodeURIComponent(mocks.get(id))};
}});
try { await import('./nori-api-bot.mjs'); }
finally { hook.deregister(); delete globalThis.fixture; }

function emit(content,author=owner,room='',at=true,extra={}) {
    return handler(null,{content,senderId:author,author:{id:author},groupOpenid:room,
        rawEventType:!room?'C2C_MESSAGE_CREATE':at?'GROUP_AT_MESSAGE_CREATE':'GROUP_MESSAGE_CREATE',
        replyTarget:{scope:room?'group':'c2c',targetId:room||author,msgId:'sample-'+(++sequence)},...extra});
}
function reset() { operations.length=out.length=0; }
test('生图有独立回执，续图不复用付费描述',async()=>{
    reset();
    await emit('帮我画一张横版水彩山景');
    await emit('换一张');
    assert.deepEqual(operations.map(x=>x.op),['art','art_receipt']);
    assert.equal(operations[1].accepted,true);
    assert.deepEqual(out.slice(0,2),['jpeg','生成说明']);
});
test('同一事件只处理一次，编号零不算成功',async()=>{
    reset();
    confirmed=false;
    const options={replyTarget:{scope:'c2c',targetId:owner,msgId:'repeat'}};
    await emit('生图 山景',owner,'',true,options);
    await emit('生图 山景',owner,'',true,options);
    assert.equal(operations.length,2);
    assert.equal(operations[1].accepted,false);
    confirmed=true;
});
test('群内抢答跨成员，其他群或明确发给他人的消息忽略',async()=>{
    reset();
    await emit('你画我猜','starter','room');
    assert.deepEqual(out.slice(0,1),['sketch']);
    assert.equal(operations[1].op,'round_ack');
    await emit('圆盘','player','elsewhere',false);
    await emit('圆盘','player','room',false,{mentions:[{is_you:false}]});
    await emit('圆盘','player','room',false,{refMsgIdx:'other'});
    assert.equal(operations.length,2);
    await emit('圆盘','player','room',false);
    assert.equal(out.at(-1),'命中');
    assert.notEqual(operations[0].session,operations[2].session);
    assert.equal(operations[0].room,operations[2].room);
});
test('关联管理员仅可私聊查询，撤权后立即失效',async()=>{
    db.exec("INSERT INTO links VALUES('demo','r','member','peer');"+
            "INSERT INTO grants(app,room,uid,level,pending) VALUES('demo','r','member',2,0)");
    reset();
    await emit('API余额','peer');
    await emit('API余额','member','r');
    db.exec("UPDATE grants SET level=0 WHERE uid='member'");
    await emit('API余额','peer');
    assert.deepEqual(out,['账本','请私聊','请私聊']);
});
test('短句按同一发言人合并，提及、引用和第三人称不续接',async()=>{
    db.exec("INSERT INTO links VALUES('demo','g','speaker','sample-owner')");
    reset();
    const first=emit('请评价这个提议','speaker','g');
    await new Promise(resolve=>setTimeout(resolve,15));
    await emit('需要考虑时间','speaker','g',false);
    await emit('我也这么想','second','g',false);
    await emit('你觉得呢','second','g',false,{mentions:[{is_you:false}]});
    await emit('同意','speaker','g',false,{refMsgIdx:'other'});
    await first;
    assert.deepEqual(operations.map(x=>[x.op,x.text]),[['chat','请评价这个提议\n需要考虑时间']]);
});

test('自然开局、发起人选题和群成员查询进度',async()=>{
    reset();
    await emit('一起玩你画我猜吧，你来画','host','r2');
    await emit('不限，简单','guest','r2',false);
    assert.equal(operations.length,2);
    await emit('不限，简单','host','r2',false);
    assert.match(out.at(-1),/下一题按/);
    await emit('图呢？','guest','r2',false);
    assert.match(out.at(-1),/受理/);
    await emit('回看最近十条消息','host','r2');
    assert.match(out.at(-1),/猜图.*受理/);
});
test('回看只处理当前群、当前发言者的文字，不重放指令',async()=>{
    reset();
    db.exec("INSERT INTO links VALUES('demo','r3','writer','sample-owner')");
    await emit('新手选什么铅笔','writer','r3');
    await emit('回看最近十条消息','reader','r3');
    assert.match(out.at(-1),/没有找到/);
    await emit('回看最近十条消息','writer','r4');
    assert.match(out.at(-1),/没有找到/);
    await emit('请帮我回答','reader','r3',false,{mentions:[{is_you:false}]});
    await emit('查看最近10条消息','writer','r3');
    assert.equal(out.at(-1),'回看回答');
    assert.deepEqual(operations.at(-1).text,['新手选什么铅笔']);
    await emit('清空对话','writer','r3');
    await emit('回看最近十条消息','writer','r3');
    assert.match(out.at(-1),/没有找到/);
});
test('官方端不轮询费用，主人被动查询只回复原消息一次，不修改票据',async()=>{
    reset();
    const original=globalThis.setInterval;
    try {
        globalThis.setInterval=()=>assert.fail('unexpected poll');
        ready();
    } finally { globalThis.setInterval=original; }
    const log=console.log,states=[];
    try {
        console.log=(label,state)=>{if (label==='qq: usage reply') states.push(state);};
        for (const [result,expected] of [[undefined,'unknown'],[{id:'0'},'unknown'],
            [{message:{id:'nested'}},'unknown'],[{id:'text',degraded:['text']},'unknown'],
            [new Error('timeout'),'unknown'],[Object.assign(new Error(),{bizCode:1}),'rejected'],
            [{id:'text',timestamp:1},'accepted']]) {
            reset();
            receipt=result;
            await emit('今日用量');
            assert.deepEqual(operations.map(x=>x.op),['quota']);
            assert.equal(operations[0].level,3);
            assert.deepEqual(destinations.at(-1),{scope:'c2c',targetId:owner,msgId:'sample-'+sequence});
            assert.deepEqual(out,['账本']);
            assert.equal(states.at(-1),expected);
        }
        assert.equal(states.length,7);
        reset();
        await emit('今日用量',owner,'',true,{replyTarget:{scope:'c2c',targetId:owner}});
        await emit('今日用量',owner,'',true,{senderId:'other'});
        assert.deepEqual(operations,[]);
        assert.deepEqual(out,[]);
    } finally { console.log=log; receipt=undefined; }
});
test('慢图片先提示一次，原请求只提交一次',async()=>{
    reset();
    slow=true;
    try { await emit('帮我画一张横版水彩山景'); }
    finally { slow=false; }
    assert.equal(out.length,3);
    assert.match(out[0],/处理中/);
    assert.equal(out[1],'jpeg');
    assert.deepEqual(operations.map(x=>x.op),['art','art_receipt']);
});

test('群成员只凭平台明确提及生图，不继承搜图和管理权限',async()=>{
    reset();
    const who='visitor',room='test-room',body='生图 水彩花园';
    for (const opts of [{senderId:'other'},{attachments:[{filename:'note.txt'}]},{refMsgIdx:'ref'},
                        {messageReference:{}},{raw:{message_reference:{}}},{mentions:[{is_you:false}]},
                        {mentions:[{is_you:true},{is_you:true}]},{raw:{mentions:[{is_you:false}]}},
                        {msgElements:[{}]},{author:{id:who,isBot:true}}]) {
        await emit(body,who,room,true,opts);
    }
    await emit(body,who,'');
    await emit('Nori '+body,who,room,false);
    await emit('搜图 水彩画',who,room);
    await emit('换一张',who,room);
    assert.ok(!operations.some(x=>['art','member_draw'].includes(x.op)));
    assert.ok(!out.includes('jpeg'));
    reset();
    const grants=db.prepare('SELECT room,level,pending FROM grants WHERE uid=? ORDER BY room');
    const before=grants.all(who);
    const event={replyTarget:{scope:'group',targetId:room,msgId:'same-event'}};
    await emit(body,who,room,true,event);
    await emit(body,who,room,true,event);
    assert.deepEqual(operations.map(x=>x.op),['member_draw','art_receipt']);
    const [order,ack]=operations;
    assert.ok(order.direct && !order.full && order.level===0 && ack.accepted);
    assert.equal(order.session,ack.session);
    assert.equal(order.room,ack.room);
    assert.notEqual(order.session,order.room);
    assert.ok(!JSON.stringify(order).includes(who) && !JSON.stringify(order).includes(room));
    assert.deepEqual(out,['jpeg','AI 生成图片']);
    assert.ok(before.every(row=>row.level===0));
    assert.deepEqual(grants.all(who),before);
});
test('授权非管理员仍走独立成员入口，拒绝错来源和处理途中身份变化',async()=>{
    db.exec("INSERT INTO grants(app,room,uid,level,pending) VALUES('demo','test-room','limited',1,0)");
    reset();
    await emit('画一张水彩花园','limited','test-room',false,{mentions:[{is_you:true}]});
    assert.equal(operations[0].level,1);
    assert.equal(operations[0].full,false);
    assert.equal(operations[0].op,'member_draw');
    assert.equal(operations[1].accepted,true);
    reset();
    await emit('生图 风景混入','limited','test-room');
    assert.ok(!out.includes('jpeg'));
    reset();
    await emit('生图 风景变更','changed','test-room');
    assert.ok(!out.includes('jpeg'));
    assert.equal(operations.at(-1).accepted,false);
});

function groupEvent(text,who='author-a',at=false,extra={},room='dialog') {
    const messageId='dialog-'+(++sequence);
    return emit(text,who,room,at,{messageId,timestamp:new Date().toISOString(),
        replyTarget:{scope:'group',targetId:room,msgId:messageId},...extra});
}
test('仅已绑定主人在指定群续聊，引用索引须来自本人最近的成功回复',async()=>{
    reset();
    db.exec("INSERT OR IGNORE INTO links VALUES('demo','dialog','author-a','sample-owner')");
    receipt={id:'answer',ext_info:{ref_idx:'idx-a'}};
    try {
        const task=groupEvent('为什么会有风','author-a',true);
        await groupEvent('举个日常例子');
        await task;
        await groupEvent('我也是','visitor');
        await groupEvent('为什么？');
        await groupEvent('再讲一个例子','visitor',false,{refMsgIdx:'idx-a'});
        await groupEvent('再讲一个例子','author-a',false,{refMsgIdx:'other'});
        await groupEvent('再讲一个例子','author-a',false,{mentions:[{is_you:false}]});
        await groupEvent('再讲一个例子','author-a',false,{timestamp:'invalid'});
        await groupEvent('再讲一个例子','author-a',false,{senderId:'visitor'});
        await groupEvent('再讲一个例子','author-a',false,{},'elsewhere');
        await groupEvent('再讲一个例子','author-a',false,{refMsgIdx:'idx-a',msgType:103,msgElements:[{msg_idx:'other'}]});
        assert.deepEqual(operations.map(x=>x.op),['chat']);
        assert.equal(operations[0].text,'为什么会有风\n举个日常例子');
        receipt={id:'answer2',ext_info:{ref_idx:'idx-b'}};
        await groupEvent('换一种说法','author-a',false,{refMsgIdx:'idx-a'});
        await groupEvent('再说一遍','author-a',false,{refMsgIdx:'missing'});
        const follow=groupEvent('再举个例子');
        await groupEvent('用简单的说法');
        await follow;
        await groupEvent('继续说');
        assert.deepEqual(operations.map(x=>x.op),['chat','follow','follow','follow']);
        assert.deepEqual(operations.at(-1).text,[operations[0].text,'再举个例子\n用简单的说法','续答','继续说']);
        assert.ok(operations.every(x=>x.session===operations[0].session && x.room===operations[0].room));
        assert.deepEqual(out,['回复','续答','续答','续答']);
    } finally {receipt=undefined;}
});
test('主人自然对话仅使用已受理的同一引用分支，静默后不再隐式请求',async()=>{
    reset();
    db.exec("INSERT OR IGNORE INTO links VALUES('demo','dialog','author-a','sample-owner')");
    process.env.NORI_DIALOG_ROOM=createHash('sha256').update(JSON.stringify(['demo','dialog',''])).digest('hex');
    receipt={id:'m1',ext_info:{ref_idx:'start'}};
    try {
        await groupEvent('聊聊秋天','author-a',true);
        receipt={id:'m2',ext_info:{ref_idx:'next'}};
        await groupEvent('换到南方呢');
        await groupEvent('要出门了');
        await groupEvent('再举例');
        await groupEvent('旁人的话','visitor',false,{refMsgIdx:'start'});
        await groupEvent('别的回复','author-a',true,{refMsgIdx:'other'});
        await groupEvent('只谈北方','author-a',true,{refMsgIdx:'start'});
        await groupEvent('我也觉得','visitor');
        await groupEvent('再举例');
        assert.deepEqual(operations.map(x=>x.text.mode),['direct','implicit','implicit','quote']);
        assert.deepEqual(operations.at(-1).text.turns,[['聊聊秋天','天气变化']]);
        assert.ok(operations.every(x=>x.op==='follow' && x.level===3));
        assert.equal(out.length,3);
    } finally { delete process.env.NORI_DIALOG_ROOM; receipt=undefined; }
});
test('短反问后暂停隐式接话，引用首答并提及机器人可恢复',async()=>{
    reset();
    db.exec("INSERT OR IGNORE INTO links VALUES('demo','dialog','author-a','sample-owner')");
    receipt={id:'first',ext_info:{ref_idx:'first-ref'}};
    try {
        await groupEvent('为什么有雾','author-a',true);
        receipt={id:'next',ext_info:{ref_idx:'next-ref'}};
        await groupEvent('逗我吧？');
        await groupEvent('路过');
        await groupEvent('再举例');
        const ref={refMsgIdx:'first-ref',mentions:[{is_you:true}]};
        await groupEvent('换个说法','author-a',true,{...ref,refMsgIdx:'unknown'});
        await groupEvent('换个说法','author-a',true,{...ref,mentions:[{is_you:false}]});
        await groupEvent('授权管理','author-a',true,ref);
        await groupEvent('我猜是圆盘','author-a',true,ref);
        await groupEvent('我有疑问','author-a',true,ref);
        assert.deepEqual(operations.map(x=>x.text),['为什么有雾',
            ['为什么有雾','为什么有雾','回复','逗我吧？'],
            ['为什么有雾','为什么有雾','回复','我有疑问']]);
    } finally {receipt=undefined;}
});
test('文字回执降级不续接，图片回执失败不开放计分',async()=>{
    reset();
    db.exec("INSERT OR IGNORE INTO links VALUES('demo','dialog','author-a','sample-owner')");
    receipt={id:'bad-result',degraded:true};
    confirmed=false;
    try {
        await groupEvent('为什么下雨','author-a',true);
        await groupEvent('再举个例子','author-a',false);
        await groupEvent('你画我猜','author-a',true);
        await groupEvent('圆盘','visitor',false);
        assert.deepEqual(operations.map(x=>x.op),['chat','round','round_ack']);
        assert.equal(operations.at(-1).accepted,false);
    } finally {confirmed=true;receipt=undefined;}
});
test('未配置的群、群管理员和其他成员都不能续用主人会话',async()=>{
    reset();
    db.exec("INSERT OR IGNORE INTO links VALUES('demo','dialog','author-a','sample-owner')");
    db.exec("INSERT INTO links VALUES('demo','unselected','author-a','sample-owner')");
    db.exec("INSERT INTO grants(app,room,uid,level,pending) VALUES('demo','dialog','moderator',2,0)");
    receipt={id:'accepted',ext_info:{ref_idx:'ref-a'}};
    try {
        await groupEvent('为什么有风','author-a',true,{},'unselected');
        await groupEvent('再举一个例子','author-a',false,{},'unselected');
        await groupEvent('为什么有风','author-a',true);
        for (const uid of ['visitor','moderator']) {
            await groupEvent('再详细一点',uid);
            await groupEvent('再详细一点',uid,false,{refMsgIdx:'ref-a'});
        }
        db.exec("DELETE FROM links WHERE app='demo' AND room='dialog' AND member='author-a'");
        await groupEvent('再详细一点');
        assert.deepEqual(operations.map(x=>x.op),['chat','chat']);
    } finally {
        receipt=undefined;
        db.exec("INSERT OR IGNORE INTO links VALUES('demo','dialog','author-a','sample-owner')");
    }
});
test('群员抢答与同群主人的对话分流，重放不进聊天',async()=>{
    reset();
    db.exec("INSERT OR IGNORE INTO links VALUES('demo','dialog','author-a','sample-owner')");
    const chat=groupEvent('为什么有海风','author-a',true);
    await groupEvent('你画我猜','visitor',true);
    const replyTarget={scope:'group',targetId:'dialog',msgId:'single-guess'};
    for (let i=0;i<2;i++) await groupEvent('圆盘','visitor',false,{replyTarget,messageId:'single-guess'});
    await chat;
    assert.equal(operations.filter(x=>x.text==='圆盘').length,1);
    assert.deepEqual(operations.filter(x=>x.op==='chat').map(x=>x.text),['为什么有海风']);
    assert.equal(out.filter(x=>x==='命中').length,1);
});
