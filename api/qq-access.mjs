import { randomBytes } from 'node:crypto';

const names=['普通用户','授权用户','管理员'];
const wake=/^[\s\u200b\ufeff]*nori(?![a-z0-9_])[\s，,。:：！!、\u200b]*/i;

// 2026/12/28 11:23:03  Maintainers  识别测试与权限处理使用相同的目标筛选条件。
/** 从腾讯的单人提及 m 取平台标识，不信任昵称、正文及全体成员标记。无写入。 */
export function memberId(m) {
  if (!m || m.bot || m.is_you || (m.scope && m.scope!=='single')) return '';
  const id=m.member_openid ?? m.id ?? m.user_openid;
  return typeof id==='string' && /^[a-zA-Z0-9_-]{12,128}$/.test(id) ? id : '';
}

/** db 为机器人数据库，app 为 AppID，memberPage 为腾讯分页查询函数；建表并返回鉴权和审批入口。 */
export function access(db,app,memberPage) {
  db.exec(`CREATE TABLE IF NOT EXISTS grants(
    id INTEGER PRIMARY KEY AUTOINCREMENT, app TEXT NOT NULL, room TEXT NOT NULL,
    uid TEXT NOT NULL, level INTEGER DEFAULT 0, until_ms INTEGER DEFAULT 0,
    pending INTEGER DEFAULT 1, UNIQUE(app,room,uid))`);
  const find=db.prepare('SELECT * FROM grants WHERE app=? AND room=? AND uid=?');
  db.exec(`CREATE TABLE IF NOT EXISTS links(
    app TEXT, room TEXT, member TEXT, peer TEXT,
    PRIMARY KEY(app,room,member), UNIQUE(app,room,peer))`);
  const link=db.prepare('SELECT peer FROM links WHERE app=? AND room=? AND member=?');
  const codes=new Map();
  // 只保留主人主动启动的两分钟探测，不存普通消息正文。
  const probes=new Map();
  let proposal;

  /** 从 SDK 消息 msg 取身份，拒绝来源不符事件；返回场景、级别和申请记录，无写入。 */
  function identify(msg,allowPassive=false,allowQuoted=false) {
    let gameOnly=false;
    const target=msg.replyTarget, uid=msg.author?.id;
    if (!target?.msgId || !target.targetId || typeof uid!=='string' || !uid || msg.author.isBot) return;
    const group=target.scope==='group';
    if (group) {
      if (msg.groupOpenid!==target.targetId) return;
      const probe=probes.get(target.targetId);
      if (probe?.uid===uid && probe.until>Date.now() && msg.rawEventType==='GROUP_MESSAGE_CREATE' &&
          !msg.mentions?.some(m=>m.is_you)) {
        probe.received++;
        if (wake.test(msg.content||'')) probe.matched++;
      }
      // 非 @ 事件只有明确以名字开头才唤醒，不把普通讨论转给模型。
      if (msg.rawEventType!=='GROUP_AT_MESSAGE_CREATE' &&
          !(msg.rawEventType==='GROUP_MESSAGE_CREATE' &&
            (wake.test((msg.content||'').trim()) || msg.mentions?.some(m=>m.is_you===true)))) {
        if (!allowPassive || msg.rawEventType!=='GROUP_MESSAGE_CREATE' ||
            (msg.mentions??msg.raw?.mentions)?.length || (msg.refMsgIdx && !allowQuoted) || msg.attachments?.length) return;
        gameOnly=true;
      }
    } else if (target.scope!=='c2c' || msg.rawEventType!=='C2C_MESSAGE_CREATE' || target.targetId!==uid) return;
    const room=group?target.targetId:'';
    const peer=group?link.get(app,room,uid)?.peer:uid;
    const row=find.get(app,room,uid);
    const master=db.prepare('SELECT uid FROM owners WHERE app=?').get(app)?.uid;
    const grant=room && row?.level && (!row.until_ms || row.until_ms>Date.now()) ? row : peer?find.get(app,'',peer):row;
    const level=peer && master===peer ? 3 : grant && (!grant.until_ms || grant.until_ms>Date.now()) ? grant.level : 0;
    const text=(msg.content||'').trim();
    return {uid,room,level,gameOnly,row:grant,master,peer,nickname:msg.author.name,mentions:msg.mentions??msg.raw?.mentions??[],
      text:room?text.replace(/^<@!?\d+>\s*/,'').replace(wake,'').trim():text};
  }

  const remember=db.prepare('INSERT OR IGNORE INTO grants(app,room,uid,pending) VALUES (?,?,?,0)');
  db.exec('CREATE TABLE IF NOT EXISTS labels(app TEXT,room TEXT,uid TEXT,label TEXT,PRIMARY KEY(app,room,uid))');
  const label=db.prepare('INSERT OR REPLACE INTO labels VALUES (?,?,?,?)');
  const valid=/^[a-zA-Z0-9_-]{12,128}$/;

  /** actor 为事件发送者，text 为命令；两端核对后关联，返回提示，不覆盖现有绑定。 */
  function pairing(actor,text) {
    const {uid,room}=actor;
    for (const [key,value] of codes) if (value.expires<=Date.now()) codes.delete(key);
    if (!room && text==='绑定群身份') {
      const code=randomBytes(10).toString('hex');
      codes.set(uid,{code,expires:Date.now()+300000});
      return '5分钟内在目标群 @我 发送：关联 '+code+'。仅确认你本人发起的操作。';
    }
    if (room && text.startsWith('关联 ')) {
      if (actor.peer) return '该群身份已绑定。';
      for (const value of codes.values()) {
        if (value.code!==text.slice(3).trim() || value.room) continue;
        Object.assign(value,{room,uid,check:randomBytes(4).toString('hex')});
        return '请用发起绑定的私聊发送：确认关联 '+value.check;
      }
      return '口令无效或已过期。';
    }
    if (!room && text.startsWith('确认关联 ')) {
      const value=codes.get(uid);
      if (!value?.check || value.check!==text.slice(5).trim()) return '关联码错误或已过期。';
      codes.delete(uid);
      const ok=db.prepare('INSERT OR IGNORE INTO links VALUES (?,?,?,?)').run(app,value.room,value.uid,uid);
      return ok.changes?'已关联本群。设置和权限沿用私聊身份。':'绑定冲突，未更改原关联。';
    }
  }

  /** actor 为已校验的主人，text 为授权命令；只接受平台提及的唯一成员或已见完整 ID。 */
  function grant(actor,text) {
    const op=/^(授权|管理员|提权|撤销|拒绝)(?:(?:\s+|(?=@|<@))(.+?))?(?:\s+(\d{1,3})天)?$/.exec(text);
    if (!op) return;
    let token=(op[2]||'').replace(/^openid(?:[:：]\s*|\s+)/i,'');
    const targets=actor.mentions.filter(m=>!m.is_you);
    if (targets.length) {
      const m=targets[0];
      if (targets.length!==1 || (token && !/^(@[^@]+|<@!?[\w-]+>)$/.test(token)))
        return '请只实际 @ 一名成员，不要混用文字 ID。';
      token=memberId(m);
      if (!token) return '未授权：QQ 没有提供有效的成员标识，不能按昵称猜测。';
      if (actor.room && valid.test(token)) remember.run(app,actor.room,token);
    }
    if (!token || /^@|^<@/.test(token))
      return '未授权：QQ 未提供目标成员的 @ 标识。可在本群使用「'+op[1]+' 完整群OpenID」。';
    if (!valid.test(token)) return '必须提供完整 OpenID 或真实 @ 一人，不接受申请编号、昵称。';
    const rows=actor.room?[find.get(app,actor.room,token)].filter(Boolean):
      db.prepare('SELECT * FROM grants WHERE app=? AND uid=?').all(app,token);
    if (rows.length!==1) return '未找到唯一身份，请让对方先互动，或在对应群真实 @ 对方。';
    const target=rows[0];
    const peer=target.room?link.get(app,target.room,target.uid)?.peer:target.uid;
    if (peer===actor.master) return '不能修改主人身份。';
    const days=Number(op[3]||0);
    if (op[3] && (!days || days>365)) return '有效期为 1 到 365 天。';
    const role=['管理员','提权'].includes(op[1])?2:op[1]==='授权'?1:0;
    return {target,peer,days,role,action:op[1]};
  }

  /** room 为目标群，master 为主人私聊标识，localOnly 仅查已识别记录。完整查询成功才登记标识并生成私信表。 */
  async function directory(room,master,localOnly) {
    const current=new Map();
    if (!localOnly) {
      // 腾讯未授权、响应异常或后续页失败时，不把本地历史或部分结果当作全群名单。
      const cursors=new Set();
      let cursor='';
      try {
        do {
          if (cursors.has(cursor) || cursors.size>=128) throw Error();
          cursors.add(cursor);
          const page=await memberPage(room,cursor);
          if (page.code || page.err_code) throw {bizCode:page.code||page.err_code};
          if (!Array.isArray(page.members)) throw Error();
          for (const member of page.members) {
            if (member.bot) continue;
            if (!valid.test(member.member_openid||'')) throw Error();
            current.set(member.member_openid,member);
          }
          cursor=page.next_cursor??'';
          if (typeof cursor!=='string' || (page.has_more && !cursor)) throw Error();
        } while (cursor);
      } catch (error) {
        if (Number(error.bizCode)===11253) return '腾讯未给本机器人开通群成员列表接口（11253），无法获取全群 ID，未发送残缺名单。';
        return '腾讯群成员列表未能完整获取，未发送残缺名单。';
      }
      if (!current.size) return '腾讯未返回非机器人成员。';
      for (const [id,m] of current) record(room,id,m.username||m.nickname);
    }
    const rows=db.prepare(`SELECT g.uid,l.label,k.peer,g.level,g.until_ms,p.level AS pl,p.until_ms AS pu
      FROM grants g LEFT JOIN labels l USING(app,room,uid)
      LEFT JOIN links k ON k.app=g.app AND k.room=g.room AND k.member=g.uid
      LEFT JOIN grants p ON p.app=g.app AND p.room='' AND p.uid=k.peer
      WHERE g.app=? AND g.room=? ORDER BY g.id`).all(app,room).filter(r=>localOnly||current.has(r.uid));
    const pages=[];
    for (let i=0;i<rows.length;i+=5) {
      const lines=rows.slice(i,i+5).map((r,n)=>{
        const active=r.level && (!r.until_ms || r.until_ms>Date.now());
        const role=active?r.level:r.pl && (!r.pu || r.pu>Date.now())?r.pl:0;
        return [i+n+1,r.label||'未知',r.peer===master?'主人':names[role],r.uid].join(' | ');
      });
      pages.push((localOnly?'历史已识别（非全群） ':'腾讯群成员列表 ')+rows.length+' 人 · '+(i/5+1)+'/'+Math.ceil(rows.length/5)+
        '\n序号 | 昵称 | 权限 | 群 OpenID\n'+lines.join('\n'));
    }
    return {privatePages:pages};
  }

  /** 按 room 和群标识 id 登记成员；nick 只用于表格展示，不修改权限。无返回值。 */
  function record(room,id,nick) {
    remember.run(app,room,id);
    const safe=String(nick||'').replace(/[|\p{C}]/gu,'').slice(0,20);
    if (safe) label.run(app,room,id,safe);
  }

  /** actor 是 SDK 鉴权结果，text 为原命令；登记已互动身份，处理申请和主人授权。 */
  function manage(actor,text) {
    const {uid,room,level,peer,master}=actor;
    if (room) {
      record(room,uid,actor.nickname);
      // 名单可识别多个真实提及，授权仍须唯一目标。忽略没有群成员标识的提及。
      if (level===3) for (const m of actor.mentions) {
        if (m.member_openid && memberId(m)) record(room,m.member_openid,m.nickname||m.username);
      }
    } else remember.run(app,room,uid);
    const paired=pairing(actor,text);
    if (paired!==undefined) return paired;
    if (text==='我的权限') return level===3?'唯一主人'+(room?'（群已关联）':'（私聊）'):names[level];
    if (/^我的openid$/i.test(text) && !room) return uid;
    if (text==='申请授权'||text==='申请使用') {
      if (level) return '当前已授权。';
      if (!peer) return '请先私聊「绑定群身份」，关联后再申请。';
      db.prepare('UPDATE grants SET pending=1 WHERE app=? AND room=? AND uid=?').run(app,'',peer);
      return '已申请，请联系主人核对你的私聊 OpenID。';
    }
    if (level!==3) return;
    if (room && text==='唤醒检测') {
      probes.set(room,{uid,until:Date.now()+120000,received:0,matched:0});
      return '两分钟内请直接发送「nori 测试」，不要 @。然后 @我 发送「检测结果」。';
    }
    if (room && text==='检测结果') {
      const probe=probes.get(room);
      if (!probe || probe.uid!==uid || probe.until<=Date.now()) return '请先 @我 发送「唤醒检测」。';
      return '收到你未 @ 的群消息 '+probe.received+' 条，匹配名字 '+probe.matched+' 条。'+
        (probe.received?'':'若已发测试消息，当前机器人没有收到普通群消息，请继续用 @。');
    }
    if (room && /^(?:群名单|(?:查看|获取|列出)?(?:本群|群内)?(?:所有|全部)?(?:人|用户|成员|群成员)?的?(?:open)?id(?:列表)?)(?:[@<].*)?$/i.test(text.replace(/\s/g,'')))
      return directory(room,master,false);
    if (room && /^已识别名单(?:\s*[@<].*)?$/.test(text)) return directory(room,master,true);
    if (!room && text==='待确认') {
      if (!proposal || proposal.expires<=Date.now()) return '没有待确认操作。';
      return proposal.prompt;
    }
    const list=/^(?:查看)?(待审批(?:用户)?|授权列表|授权用户|群名单|所有openid|openid列表)(?:\s+(\d{1,5}))?$/i.exec(text);
    if (!room && list) {
      const args=[app];
      let where='1=1';
      if (list[1]==='群名单') where="room!=''";
      else if (list[1].startsWith('待')) where='pending=1';
      else if (list[1].startsWith('授权')) {
        where='level>0 AND (until_ms=0 OR until_ms>?)'; args.push(Date.now());
      }
      const rows=db.prepare('SELECT * FROM grants WHERE app=? AND '+where+' ORDER BY id DESC LIMIT 6 OFFSET ?')
        .all(...args,Math.max(0,Number(list[2]||1)-1)*5);
      return rows.slice(0,5).map(r=>(r.room?'群…'+r.room.slice(-6):'私聊')+' '+r.uid+
        (r.pending?' 待审批':r.room?'':r.uid===master?' 主人':' '+names[r.until_ms && r.until_ms<=Date.now()?0:r.level])).join('\n')+
        (rows.length>5?'\n有下一页，指令后加页码':'')||'暂无记录。';
    }
    const confirm=/^确认授权\s+([a-f0-9]{8})$/.exec(text);
    if (room && /^(待确认|确认授权|待审批|群名单|授权列表)/.test(text)) return '请用主人私聊操作。';
    if (!room && confirm) {
      if (!proposal || proposal.code!==confirm[1] || Date.now()>=proposal.expires) return '确认码错误或已过期。';
      const {target,peer:dest,action,role,days}=proposal;
      proposal=undefined;
      const key=dest?find.get(app,'',dest):target;
      if (!key || dest===master) return '目标不可用。';
      if (action==='拒绝' && !key.pending) return '没有待审批申请。';
      db.prepare('UPDATE grants SET level=?,until_ms=?,pending=0 WHERE app=? AND id=?')
        .run(role,role && days?Date.now()+days*86400000:0,app,key.id);
      return '已设为'+names[role]+'：'+key.uid;
    }
    const op=grant(actor,text);
    if (!op || typeof op==='string') return op;
    if (room) {
      // 群内授权只写当前群，不把一次 @ 扩展为所有群和私聊授权。
      proposal=undefined;
      if (op.action==='拒绝' && !op.target.pending) return '该成员没有待审批申请。';
      db.prepare('UPDATE grants SET level=?,until_ms=?,pending=0 WHERE app=? AND room=? AND uid=?')
        .run(op.role,op.role && op.days?Date.now()+op.days*86400000:0,app,room,op.target.uid);
      return '本群已设置：'+names[op.role]+(op.days?' '+op.days+'天':'');
    }
    const code=randomBytes(4).toString('hex');
    const prompt=op.action+' '+op.target.uid+(op.target.room && op.peer?'\n关联私聊 '+op.peer:'')+
      (op.role?(op.days?' '+op.days+'天':' 长期'):'')+'。核对后5分钟内回复：确认授权 '+code;
    proposal={...op,code,prompt,expires:Date.now()+300000};
    return prompt;
  }
  function billing(actor) {
    if (!actor || actor.room || actor.mentions.length) return 0;
    if (actor.master===actor.uid) return 3;
    const current=db.prepare('SELECT 1 FROM grants WHERE app=? AND room=? AND uid=? AND level=2 AND pending=0 AND (until_ms=0 OR until_ms>?)');
    if (current.get(app,'',actor.uid,Date.now())) return 2;
    const linked=db.prepare('SELECT 1 FROM links l JOIN grants g ON l.app=g.app AND l.room=g.room AND l.member=g.uid '+
      'WHERE l.app=? AND l.peer=? AND g.level=2 AND g.pending=0 AND (g.until_ms=0 OR g.until_ms>?) LIMIT 1');
    return linked.get(app,actor.uid,Date.now())?2:0;
  }
  return {identify,manage,billing};
}
