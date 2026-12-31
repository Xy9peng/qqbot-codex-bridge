// 2026/12/30 17:55:00  Maintainers  独立 API 接入示例，运行时配置由部署者提供。
import assert from 'node:assert/strict';
import {artQuery,deliverArt} from './art.mjs';
import {DatabaseSync} from 'node:sqlite';
import {access} from './qq-access.mjs';

const actor={level:2,room:'room',text:'搜图 蒂法',mentions:[]};
const msg={rawEventType:'GROUP_AT_MESSAGE_CREATE'};
const data={art_ticket:'a'.repeat(32),art:'/9j/'+ 'A'.repeat(24),paragraph:'来源'};
const requests=[];
const request=async (...args)=>{requests.push(args);return data;};
for (const other of [{level:1},{level:0},{mentions:[{is_you:false}]}])
    assert.equal(await artQuery({...actor,...other},msg,'a',request),null);
for (const wrong of [{refMsgIdx:1},{attachments:[{}]},{rawEventType:'GROUP_MESSAGE_CREATE'}])
    assert.equal(await artQuery(actor,{...msg,...wrong},'a',request),null);
assert.equal(requests.length,0);
assert.equal(await artQuery(actor,msg,'a',request),data);
assert.deepEqual(requests[0],[actor,'art',actor.text,true]);
const repeat={...actor,text:'再来一张'};
assert.equal(await artQuery(repeat,msg,'a',request),data);
assert.equal(requests[1][2],actor.text);
assert.match(await artQuery(repeat,msg,'b',request),/过期/);
assert.equal(await artQuery({...actor,level:3,room:''},{},'c',request),data);
const sent=[],receipts=[];
const confirm=async (...args)=>{receipts.push(args);return true;};
const client={
    async sendImage(t,x) { sent.push([t,x.buffer]); return {message:{id:'message-ok'}}; },
    async sendText(t,s) { sent.push([t,s]); }
};
await deliverArt(client,'dest',data,confirm);
assert.deepEqual(sent,[['dest',Buffer.from(data.art,'base64')],['dest',data.paragraph]]);
assert.deepEqual(receipts.pop(),[data.art_ticket,true]);
await deliverArt(client,'dest',{...data,art:'https://invalid.example'},confirm);
assert.match(sent.at(-1)[1],/格式/);
assert.deepEqual(receipts.pop(),[data.art_ticket,false]);
for (const response of [undefined,{upload:{}},{message:{id:''}},{message:{id:'0'}},new Error()]) {
    let attempts=0;
    await deliverArt({...client,async sendImage(){
        attempts++;
        if (response instanceof Error) throw response;
        return response;
    }},'dest',data,confirm);
    assert.equal(attempts,1);
    assert.match(sent.at(-1)[1],/失败|无法确认/);
    assert.deepEqual(receipts.pop(),[data.art_ticket,false]);
}
await deliverArt(client,'dest',{...data,art_ticket:'bad'},confirm);
assert.match(sent.at(-1)[1],/回执信息无效/);
assert.equal(receipts.length,0);
assert.ok(!JSON.stringify(sent).includes(data.art_ticket));
const db=new DatabaseSync(':memory:');
db.exec("CREATE TABLE owners(app TEXT PRIMARY KEY, uid TEXT); INSERT INTO owners VALUES ('app','user')");
const acl=access(db,'app',async()=>[]);
const dm={replyTarget:{targetId:'user',msgId:'id',scope:'c2c'},rawEventType:'C2C_MESSAGE_CREATE',author:{id:'user'},content:actor.text};
assert.equal(acl.identify(dm).level,3);
assert.equal(acl.identify({...dm,author:{id:'other'}}),undefined);
db.close();

// 走真实事件回调与本机请求编解码，模块替身不读取配置、不落库、不建立连接。
const {registerHooks}=await import('node:module');
const events=[],wire=[],order=[];
let receive;
globalThis.noriTest={
    bot:class {
        on(event,callback) { if (event==='message') receive=callback; }
        async start() {}
        async sendImage(target) {
            events.push('image');
            order.push('image');
            if (target.msgId==='image-fails') throw Error('rejected');
            return target.msgId==='second'?{upload:{}}:{message:{id:'ok'}};
        }
        async sendText(target,text) {
            events.push(text);
            order.push('text');
            if (target.msgId==='caption-fails') throw Error('caption unavailable');
            return {id:'text-ok'};
        }
    },
    database:class extends DatabaseSync { constructor(){ super(':memory:'); } },
    socket(){
        let body;
        return {
            setTimeout(){}, setEncoding(){}, destroy(){},
            write(raw){
                body=JSON.parse(raw);
                wire.push(body);
                if (body.op==='art_receipt') order.push(body.accepted);
            },
            async *[Symbol.asyncIterator](){ yield JSON.stringify(body.op==='art'?data:true); }
        };
    }
};
const stubs=new Map([
    ['@tencent-connect/qqbot-nodejs','export const QQBot=globalThis.noriTest.bot'],
    ['node:sqlite','export const DatabaseSync=globalThis.noriTest.database'],
    ['node:net','export const createConnection=globalThis.noriTest.socket'],
    ['node:fs','export const readFileSync=()=>JSON.stringify({appId:"test",appSecret:"placeholder",ownerOpenId:"user"})']
]);
const hooks=registerHooks({resolve(name,context,next){
    if (context.parentURL?.endsWith('/nori-api-bot.mjs') && stubs.has(name))
        return {shortCircuit:true,url:'data:text/javascript,'+encodeURIComponent(stubs.get(name))};
    return next(name,context);
}});
try {
    await import('./nori-api-bot.mjs');
    for (const [msgId,content] of [['first',actor.text],['second','再来一张']]) {
        await receive(null,{...dm,senderId:'user',content,replyTarget:{...dm.replyTarget,msgId}});
    }
    assert.deepEqual(wire.map(x=>x.op),['art','art_receipt','art','art_receipt']);
    assert.equal(wire[2].text,actor.text);
    assert.deepEqual([wire[1].accepted,wire[3].accepted],[true,false]);
    assert.ok(wire.every(x=>x.session===wire[0].session && x.room===''));
    assert.equal(wire[1].ticket,data.art_ticket);
    assert.deepEqual(events.slice(0,3),['image',data.paragraph,'image']);
    assert.match(events[3],/无法确认/);
    // 来源文字失败不能撤销图片回执。错误提示文字成功也不能代替图片回执。
    for (const [msgId,accepted] of [['caption-fails',true],['image-fails',false]]) {
        const start=wire.length, before=events.length;
        order.length=0;
        const event={...dm,senderId:'user',content:'换一张',replyTarget:{...dm.replyTarget,msgId}};
        await receive(null,event);
        await receive(null,event); // 重复事件不得引起第二次查找或投递
        assert.deepEqual(order,['image',accepted,'text']);
        assert.deepEqual(wire.slice(start).map(x=>x.op),['art','art_receipt']);
        assert.equal(wire[start].text,actor.text);
        assert.equal(wire[start+1].accepted,accepted);
        assert.equal(wire[start+1].ticket,data.art_ticket);
        assert.equal(events.length,before+2);
        if (accepted) assert.equal(events.at(-1),data.paragraph);
        else assert.match(events.at(-1),/失败/);
    }
    // 明确再次请求才重查。失败不抹掉搜索意图。
    await receive(null,{...dm,senderId:'user',content:'再来一张',replyTarget:{...dm.replyTarget,msgId:'again'}});
    assert.equal(wire.at(-2).text,actor.text);
    assert.equal(wire.at(-1).accepted,true);
} finally {
    hooks.deregister();
    delete globalThis.noriTest;
}
console.log('official art gateway checks passed');
