# 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
"""从交互终端或 SSH 标准输入接收 AppID 和密钥。验证成功后原子更新配置，返回一次性配对口令。"""
import getpass
import sys
import os
import json
import hashlib
import secrets
import time
import subprocess
import requests

os.umask(0o077)
if sys.stdin.isatty():
    app = input('AppID: ').strip()
    secret = getpass.getpass('AppSecret: ').strip()
else:
    app, secret = sys.stdin.read().strip().split()
if not app.isdigit() or not 12 <= len(secret) <= 256:
    sys.exit('INVALID_INPUT')
response = requests.post('https://api.bot.qq.com/app/getAppAccessToken',
                         json={'appId': app, 'clientSecret': secret}, timeout=12,
                         allow_redirects=False)
if response.status_code != 200 or not response.json().get('access_token'):
    sys.exit('AUTH_FAILED')
# 既有主人记录在独立库，更新凭据不覆盖身份。
code = 'bind-' + secrets.token_hex(10)
path = '/etc/qbridge-qq/config.json'
with open(path + '.new', 'w') as f:
    json.dump(dict(appId=app, appSecret=secret, groups=[], expires=int(time.time()+900)*1000,
                   digest=hashlib.sha256(code.encode()).hexdigest()), f)
os.chown(path + '.new', 0, __import__('grp').getgrnam('qbotagent').gr_gid)
os.chmod(path + '.new', 0o640)
os.replace(path + '.new', path)
subprocess.check_call(['systemctl', 'restart', 'qbridge-qq'])
print(code)
