# 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
"""每次由受限本地套接字唤起一次聊天，回复只回原连接，不进入邮件队列。"""
import fcntl
import re
import json
import subprocess
import sys
import tempfile
from pathlib import Path


def answer(request):
    """读取 request 的模型、强度和上下文；独占推理锁运行无 shell 对话，返回答复。"""
    model, effort = request['model'], request['effort']
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{0,95}', model) or effort not in ('low','medium','high'):
        raise ValueError()
    with open('/var/lib/qbotagent/lock', 'r') as lock, tempfile.TemporaryDirectory() as folder:
        # 定时任务已占用模型时拒绝并发，避免耗尽内存。
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        output = Path(folder) / 'reply'
        cmd = ['/opt/qbridge/codex','exec','--ephemeral','--skip-git-repo-check',
               '--ignore-user-config','--ignore-rules','--disable','shell_tool','--disable','unified_exec','-s','read-only',
               '-c','model_reasoning_effort="'+effort+'"','-o',str(output),'-']
        if model != 'default':
            cmd[2:2] = ['-m',model]
        prompt = ('你是QQ聊天助手 Nori。只用文字简洁回答。若主人询问服务器状态、任务清单、运行结果、当前模型、待审批用户或授权名单，'
                  '只输出对应的一条查询标记：QBRIDGE:状态、QBRIDGE:任务、QBRIDGE:结果、QBRIDGE:模型、QBRIDGE:待审批、QBRIDGE:授权列表。'
                  '禁止声称已执行修改。群内主人发送“提权 @成员”直接生效，仅限本群；私聊用完整OpenID并确认。禁止使用编号。'
                  '定时任务格式：单次/每天/每周 YYYY-MM-DD HH:mm 内容。以下是对话：\n')
        subprocess.run(cmd, cwd=folder, input=(prompt+json.dumps(request['messages'],ensure_ascii=False)).encode(),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=100, check=True)
        return output.read_text(encoding='utf8').strip()


try:
    result = {'text': answer(json.loads(sys.stdin.buffer.readline(100000).decode()))}
except BlockingIOError:
    result = {'error': '模型正忙，请稍后再试。'}
except Exception as exc:
    result = {'error': '聊天失败：'+type(exc).__name__}
print(json.dumps(result))
