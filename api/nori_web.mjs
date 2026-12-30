// 2026/12/30 14:14:00  Maintainers  仅接收固定档位，使用独立浏览器会话截取鼠鼠卡战备公开页面。
import {Socket} from 'node:net';
import {once} from 'node:events';
import {setTimeout as pause} from 'node:timers/promises';

const client=new Socket({fd:0,readable:true,writable:true});
const [packet]=await once(client,'data');
const index=packet[0]-48;
const areas=['大坝、长弓—机密','航天、巴克什—机密','巴克什—绝密','航天基地—绝密','潮汐监狱—绝密'];
if(packet.length!==1 || !areas[index]) process.exit(1);

import {spawn} from 'node:child_process';
const proc=spawn('/usr/bin/chromium', ['--remote-debugging-pipe','--disable-gpu','--disable-background-networking','--disable-dev-shm-usage','--no-first-run','--user-data-dir=/tmp/chrome-profile','--lang=zh-CN','--window-size=2250,1380'],{stdio:['ignore','ignore','ignore','pipe','pipe']});
let seq=0,sessionId,raw='';
const pending=new Map();
/** 经匿名管道发送 method 和 params，按请求号返回浏览器结果，不监听 TCP。 */
function call(method,params={}) {
    return new Promise((resolve,reject)=>{
        const id=++seq;
        pending.set(id,{resolve,reject});
        proc.stdio[3].write(JSON.stringify({id,method,params,sessionId})+'\0');
    });
}
proc.stdio[4].setEncoding('utf8');
proc.stdio[4].on('data',chunk=>{
    const messages=(raw+chunk).split('\0');
    raw=messages.pop();
    for(const data of messages) {
        const {id,result,error,method,params}=JSON.parse(data);
        if (id && pending.has(id)) {
            const p=pending.get(id);
            pending.delete(id);
            if(error) p.reject(new Error(error.message)); else p.resolve(result);
        }
        if(method==='Fetch.requestPaused') permit(params);
    }
});
/** 执行程序内固定的 expression，返回页面数值，不接收用户脚本。 */
async function evaluate(expression) {
    const answer=await call('Runtime.evaluate',{expression,returnByValue:true,awaitPromise:true});
    return answer.result.value;
}

/** 只放行页面、同站前端资源和指定装备图床，拒绝其余请求和重定向。 */
function permit({request,requestId,resourceType,redirectedRequestId}){
    const u=new URL(request.url);
    const page=u.hostname==='shushu.fan' && (u.pathname==='/kzb' || u.pathname.startsWith('/_next/'));
    const icon=resourceType==='Image' && ['game.gtimg.cn','playerhub.df.qq.com','eo.oss.hengj.cn'].includes(u.hostname);
    const ok=!redirectedRequestId && request.method==='GET' && u.protocol==='https:' && !u.port && (page || icon);
    call(ok?'Fetch.continueRequest':'Fetch.failRequest',ok?{requestId}:{requestId,errorReason:'BlockedByClient'});
}
try {
    const {targetId}=await call('Target.createTarget',{url:'about:blank'});
    ({sessionId}=await call('Target.attachToTarget',{targetId,flatten:true}));
    await call('Fetch.enable',{patterns:[{urlPattern:'*'}]});
    await call('Emulation.setEmulatedMedia',{features:[{name:'prefers-color-scheme',value:'dark'}]});
    await call('Emulation.setDeviceMetricsOverride',{width:2260,height:3300,deviceScaleFactor:1,mobile:false});
    await call('Page.navigate',{url:'https://shushu.fan/kzb'});

    // 页面载入后按文字定位目标档，检查按钮选中、套装完整、装备图标加载，再截取整个组件。
    const area=JSON.stringify(areas[index]);
    let clip;
    for(let i=0;i<48;i++){
        await pause(300);
        clip=await evaluate(`(()=>{
            const buttons=[...document.querySelectorAll('button[aria-pressed]')];
            const button=buttons.find(el=>el.innerText.includes(${area}));
            if(!button) return;
            if(button.getAttribute('aria-pressed')!=='true'){button.click();return;}
            const box=button.parentElement.parentElement;
            const text=box.innerText;
            if(!['数据更新时间','最低花费','均衡套装','枪械优先','胸挂优先'].every(v=>text.includes(v)))return;
            const icons=[...box.querySelectorAll('img')].filter(im=>!im.src.includes('gold_icon'));
            if(icons.length<8 || icons.some(im=>!im.complete || !im.naturalWidth))return;
            const b=box.getBoundingClientRect();
            if(b.width<1500 || b.width>2260 || b.height<520 || b.height>2900)return;
            return {x:b.x+scrollX,y:b.y+scrollY,width:b.width,height:b.height,scale:1};
        })()`);
        if(clip)break;
    }
    if(!clip)throw new Error('layout unavailable');
    const {data}=await call('Page.captureScreenshot',{format:'jpeg',quality:88,captureBeyondViewport:true,clip});
    if(data.length>1500000)throw new Error('image too large');
    client.end(Buffer.from(data,'base64'));
} finally {
    proc.kill();
}
