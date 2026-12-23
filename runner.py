# 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
"""北京时间队列；只接受结构化任务，不拼接 shell 命令。"""
import datetime as dt
import fcntl
import json
import os
import shutil
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

os.umask(0o077)
home = Path('/var/lib/qbotagent')
db = sqlite3.connect(str(home / 'tasks.db'), timeout=10)
db.row_factory = sqlite3.Row
db.executescript("""
CREATE TABLE IF NOT EXISTS tasks(
 id INTEGER PRIMARY KEY, due TEXT, prompt TEXT, days INTEGER, state TEXT);
CREATE TABLE IF NOT EXISTS qqjobs(task INTEGER PRIMARY KEY, app TEXT, peer TEXT);
CREATE TABLE IF NOT EXISTS runs(
 id INTEGER PRIMARY KEY, task INTEGER, started TEXT, status TEXT, result TEXT,
 mail TEXT DEFAULT 'pending', tries INTEGER DEFAULT 0, retry TEXT DEFAULT '');
""")
fmt = '%Y-%m-%d %H:%M'


def now():
    """无参数，读取系统时间并返回北京时间，精确到分钟，无写入。"""
    return (dt.datetime.utcnow() + dt.timedelta(hours=8)).replace(second=0, microsecond=0)


def execute(prompt):
    """prompt 为任务正文；启动只读子进程，临时保存答复，返回状态和结果。"""
    if prompt == '@health':
        free = shutil.disk_usage('/').free // 1048576
        mem = next(line for line in Path('/proc/meminfo').read_text().splitlines()
                   if line.startswith('MemAvailable:'))
        return 'ok', '{} UTC+8 | load {} | {} | disk free {} MiB'.format(
            now().strftime(fmt), os.getloadavg(), mem, free)
    if not (home / '.codex/auth.json').is_file():
        return 'failed', '请先配置独立 Codex 凭据'
    with tempfile.TemporaryDirectory() as folder:
        output = Path(folder) / 'answer'
        cmd = ['/opt/qbridge/codex', 'exec', '--ephemeral', '--skip-git-repo-check',
               '--ignore-user-config','--ignore-rules','--disable','shell_tool','--disable','unified_exec','-s', 'read-only', '-o', str(output), '-']
        # 超时后由 systemd 清理同组子进程，不记录含凭据的调试输出。
        try:
            proc = subprocess.run(cmd, cwd=folder, input=prompt.encode(),
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                  timeout=1800)
            if proc.returncode == 0 and output.exists():
                answer = output.read_text().strip()
                if answer:
                    return 'ok', answer
            return 'failed', 'Codex exit {}'.format(proc.returncode)
        except subprocess.TimeoutExpired:
            return 'timeout', '超过 30 分钟'
        except OSError as err:
            return 'failed', type(err).__name__


def tick():
    """无参数、无返回值；串行领取一个到期任务，落库后执行，保留中断记录。"""
    with (home / 'lock').open('a') as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            # QQ 正在推理，保留任务给下一分钟领取。
            return
        with db:
            # 持有独占锁时上次 running 必为异常中断，不自动重放。
            db.execute("UPDATE runs SET status='interrupted' WHERE status='running'")
            db.execute("UPDATE tasks SET state='interrupted' WHERE state='running'")
            stamp = now().strftime(fmt)
            job = db.execute("SELECT * FROM tasks WHERE state='waiting' AND due<=? "
                             "ORDER BY due,id LIMIT 1", (stamp,)).fetchone()
            if not job:
                return
            # 管理员任务每次重新验证权限；过期或撤权后不再触发。
            account = db.execute("SELECT app,peer FROM qqjobs WHERE task=?", (job['id'],)).fetchone()
            if account:
                acl = sqlite3.connect('file:' + str(home / 'qq.db') + '?mode=ro', uri=True)
                allowed = acl.execute("SELECT 1 FROM grants WHERE app=? AND room='' AND uid=? "
                                      "AND level=2 AND (until_ms=0 OR until_ms>?)",
                                      (*account, int(dt.datetime.now().timestamp()*1000))).fetchone()
                acl.close()
                if not allowed:
                    db.execute("UPDATE tasks SET state='cancelled' WHERE id=?", (job['id'],))
                    return
            db.execute("UPDATE tasks SET state='running' WHERE id=?", (job['id'],))
            rid = db.execute("INSERT INTO runs(task,started,status,result,mail) VALUES(?,?,'running','',?)",
                             (job['id'], stamp, 'private' if account else 'pending')).lastrowid
        if account and job['prompt'] != '@health':
            status, result = 'ok', job['prompt']
        else:
            status, result = execute(job['prompt'])
        due = dt.datetime.strptime(job['due'], fmt)
        state = status
        if job['days']:
            # 宕机漏掉多期只补最近一次，不连续追赶。
            while due <= now():
                due += dt.timedelta(days=job['days'])
            state = 'waiting'
        with db:
            db.execute("UPDATE runs SET status=?,result=? WHERE id=?", (status, result, rid))
            db.execute("UPDATE tasks SET due=?,state=? WHERE id=?",
                       (due.strftime(fmt), state, job['id']))


if __name__ == '__main__':
    action = sys.argv[1]
    # 普通命令仅操作无归属的主人任务；管理员的身份由 QQ 网关注入，正文不可指定。
    principal = (os.getenv('QBRIDGE_APP',''), os.getenv('QBRIDGE_PEER',''))
    scope = " IN (SELECT task FROM qqjobs WHERE app=? AND peer=?)" if principal[1] else " NOT IN (SELECT task FROM qqjobs)"
    params = principal if principal[1] else ()
    if action == 'tick':
        tick()
    elif action == 'add':
        # 从标准输入读取，避免把提示词放进进程参数。
        job = json.load(sys.stdin)
        due = dt.datetime.strptime(job['at'], fmt)
        days = job.get('days', 0)
        prompt = job['prompt'].strip()
        if prompt != '@health' and not (home / '.codex/auth.json').is_file():
            sys.exit('无 Codex 凭据，暂只支持 @health')
        if days not in (0, 1, 7) or not prompt or len(prompt) > 16000 or due < now():
            sys.exit('检查时间、周期和任务内容')
        with db:
            tid = db.execute("INSERT INTO tasks(due,prompt,days,state) VALUES(?,?,?,'waiting')",
                             (due.strftime(fmt), prompt, days)).lastrowid
            if params:
                db.execute("INSERT INTO qqjobs VALUES(?,?,?)", (tid,*params))
        print(tid, due.strftime(fmt), days)
    elif action == 'cancel':
        with db:
            print(db.execute("UPDATE tasks SET state='cancelled' WHERE id=? AND state='waiting' AND id"+scope,
                             (int(sys.argv[2]),*params)).rowcount)
    elif action in ('list', 'results'):
        sql = ("SELECT id,due,days,state FROM tasks WHERE id" if action == 'list'
               else "SELECT id,task,started,status,mail FROM runs WHERE task")
        for row in db.execute(sql+scope+" ORDER BY id DESC LIMIT 50", params):
            print(json.dumps(dict(row)))
    elif action == 'read':
        row = db.execute("SELECT result FROM runs WHERE id=? AND task"+scope, (int(sys.argv[2]),*params)).fetchone()
        print(row[0] if row else '没有可查看的记录')
    else:
        sys.exit('add | cancel ID | list | results | read RUN_ID | tick')
