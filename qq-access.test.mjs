// 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
import assert from 'node:assert/strict';
import { DatabaseSync } from 'node:sqlite';
import { recent } from './qq-guest.mjs';
import { access } from './qq-access.mjs';

// 全程只操作内存库，不接触真实用户、密钥及任务。
const db=new DatabaseSync(':memory:');
db.exec("CREATE TABLE owners(app TEXT,uid TEXT); INSERT INTO owners VALUES('demo','boss')");
const acl=access(db,'demo');
/** 生成 uid 和可选群 room 的模拟 SDK 消息，不产生外部副作用。 */
function message(uid,room='') {
  return {author:{id:uid},groupOpenid:room,rawEventType:room?'GROUP_AT_MESSAGE_CREATE':'C2C_MESSAGE_CREATE',
    replyTarget:{targetId:room||uid,scope:room?'group':'c2c',msgId:'1'}};
}
const boss=acl.identify(message('boss'));
const guest=message('guest');
assert.equal(boss.level,3);
assert.equal(acl.identify(message('boss','group')).level,0);
assert.equal(acl.identify({...guest,author:{id:'boss'}}),undefined);
assert.equal(acl.identify({...message('guest','group'),groupOpenid:'other'}),undefined);
assert.equal(acl.identify({...message('guest','group'),rawEventType:'GROUP_MESSAGE_CREATE'}),undefined);
assert.equal(acl.identify({...guest,author:{}}),undefined);
const id='OPENID_TEST_USER_123';
const member='GROUP_MEMBER_TEST_765';
const pm=acl.identify(message(id));
const group=message(member,'group');
const named={...group,rawEventType:'GROUP_MESSAGE_CREATE',content:'nOrI，时间'};
assert.equal(acl.identify(named).text,'时间');
assert.equal(acl.identify({...named,content:'noribot'}),undefined);
assert.equal(acl.identify({...named,content:'我说 nori'}),undefined);

/** 为 peer 模拟私聊发起、群内关联、私聊确认；返回更新后的群身份。 */
function pair(peer,msg) {
  const code=acl.manage(peer,'绑定群身份').match(/关联 [a-f0-9]+/)[0];
  const check=acl.manage(acl.identify(msg),code).split('发送：')[1];
  assert.equal(acl.identify(msg).level,0);
  assert.match(acl.manage(peer,check),/已关联/);
  return acl.identify(msg);
}
const groupBoss=pair(boss,message('BOSS_GROUP_ID','group'));
assert.equal(groupBoss.level,3);
pair(pm,group);
acl.manage(pm,'申请授权');
assert.match(acl.manage(boss,'待审批'),/OPENID_TEST_USER/);
assert.match(acl.manage(boss,'管理员 1'),/完整/);
assert.match(acl.manage(boss,'管理员 昵称'),/完整/);
const mention={...groupBoss,mentions:[{is_you:true},{member_openid:member}]};
assert.match(acl.manage(groupBoss,'管理员@SampleUser'),/未授权/);
assert.match(acl.manage(groupBoss,'管理员'),/未授权/);
assert.match(acl.manage(groupBoss,'唤醒检测'),/两分钟/);
assert.match(acl.manage(groupBoss,'检测结果'),/匹配名字 0/);
const plain={...message('BOSS_GROUP_ID','group'),rawEventType:'GROUP_MESSAGE_CREATE'};
assert.equal(acl.identify({...plain,content:'nori，现在几点了'}).text,'现在几点了');
assert.equal(acl.identify({...plain,content:'NORI 你好'}).text,'你好');
assert.match(acl.manage(groupBoss,'检测结果'),/匹配名字 2/);
for (const field of ['member_openid','id','user_openid']) {
  const who={...groupBoss,mentions:[{is_you:true},{[field]:member}]};
  assert.match(acl.manage(who,'管理员@SampleUser'),/本群已设置/);
  assert.equal(acl.identify(group).level,2);
}
assert.match(acl.manage({...mention,mentions:[...mention.mentions,{member_openid:'PAST_MEMBER_999'}]},'管理员'),/只实际/);
assert.equal(acl.identify(message(id)).level,0);
assert.equal(acl.identify(message(member,'other')).level,0);
assert.equal(acl.manage(acl.identify(group),'授权 '+id),undefined);
const stranger='UNSEEN_USER_001';
const actual={...groupBoss,mentions:[{is_you:true},{member_openid:stranger,nickname:'New'}]};
assert.match(acl.manage(actual,'提权 @New'),/本群已设置/);
assert.equal(acl.identify(message(stranger,'group')).level,2);
assert.equal(acl.identify(message(stranger,'other')).level,0);
// 模拟三人群分两页：不能混入历史成员、机器人或私聊 ID。
let calls=0;
const live=access(db,'demo',async (room,cursor)=>{
  calls++;
  assert.equal(room,'group');
  return cursor===''?{members:[{member_openid:groupBoss.uid},{member_openid:member}],next_cursor:'next'}:
    {members:[{member_openid:member},{member_openid:stranger,username:'New'},{bot:true,member_openid:'BOT_MEMBER_123'}]};
});
assert.equal(live.manage(acl.identify(group),'获取所有人的id'),undefined);
assert.equal(calls,0);
const pages=(await live.manage(groupBoss,'获取所有人的id')).privatePages.join('');
assert.equal(calls,2);
assert.match(pages,/腾讯群成员列表 3 人/);
assert.ok(!pages.includes('BOT_MEMBER_123')&&!pages.includes('PAST_MEMBER_999'));
assert.ok(pages.includes(stranger)&&pages.includes('New')&&!pages.includes(id));
const denied=access(db,'demo',async ()=>{throw {bizCode:11253};});
assert.match(await denied.manage(groupBoss,'群名单'),/11253/);
const incomplete=access(db,'demo',async ()=>({members:[{member_openid:member}],next_cursor:'repeat'}));
assert.match(await incomplete.manage(groupBoss,'群名单'),/未能完整/);
const local=(await denied.manage({...groupBoss,mentions:[{member_openid:'ACCOUNT_000001'},{member_openid:'ACCOUNT_000002'}]},'已识别名单')).privatePages.join('');
assert.ok(local.includes('非全群')&&local.includes('ACCOUNT_000001')&&local.includes('ACCOUNT_000002'));
assert.equal(acl.manage(acl.identify(group),'群名单'),undefined);
assert.match(acl.manage(actual,'撤销 @New'),/普通用户/);
assert.equal(acl.identify(message(stranger,'group')).level,0);
acl.manage(mention,'撤销 @用户');
const confirm=acl.manage(boss,'管理员 '+id+' 7天').split('回复：')[1];
assert.equal(acl.manage(pm,confirm),undefined);
assert.match(acl.manage(groupBoss,confirm),/私聊/);
acl.manage(boss,confirm);
assert.equal(acl.identify(message(id)).level,2);
assert.match(acl.manage(boss,confirm),/过期/);
db.exec('UPDATE grants SET until_ms=1');
assert.equal(acl.identify(group).level,0);
const history=recent([{role:'user',content:'汉'.repeat(2000)},{role:'assistant',content:'😀'.repeat(300)}]);
assert.equal(history[0].content.length,724);
assert.equal(Array.from(history[1].content).length,300);
console.log('QQ access checks passed');
