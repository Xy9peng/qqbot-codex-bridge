// 2026/12/30 17:55:00  Maintainers  独立 API 接入示例，运行时配置由部署者提供。
import assert from 'node:assert/strict';
import {artQuery,deliverArt} from './art.mjs';
import {DatabaseSync} from 'node:sqlite';
import {access} from './qq-access.mjs';

const actor={level:2,room:'room',text:'搜图 蒂法',mentions:[]};
const msg={rawEventType:'GROUP_AT_MESSAGE_CREATE'};
const data={art:'/9j/'+ 'A'.repeat(24),paragraph:'来源'};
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
const sent=[];
const client={sendImage:async (t,x)=>sent.push([t,x.buffer]),sendText:async (t,s)=>sent.push([t,s])};
await deliverArt(client,'dest',data);
assert.deepEqual(sent,[['dest',Buffer.from(data.art,'base64')],['dest',data.paragraph]]);
await deliverArt(client,'dest',{art:'https://invalid.example'});
assert.match(sent[2][1],/格式/);
await deliverArt({...client,sendImage:async ()=>{throw Error();}},'dest',data);
assert.match(sent[3][1],/发送失败/);
const db=new DatabaseSync(':memory:');
db.exec("CREATE TABLE owners(app TEXT PRIMARY KEY, uid TEXT); INSERT INTO owners VALUES ('app','user')");
const acl=access(db,'app',async()=>[]);
const dm={replyTarget:{targetId:'user',msgId:'id',scope:'c2c'},rawEventType:'C2C_MESSAGE_CREATE',author:{id:'user'},content:actor.text};
assert.equal(acl.identify(dm).level,3);
assert.equal(acl.identify({...dm,author:{id:'other'}}),undefined);
db.close();
console.log('official art gateway checks passed');
