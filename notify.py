# 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
"""仅独立通知服务读取发信凭据，失败不重新运行原任务。"""
from email.message import EmailMessage
import os
import smtplib
import ssl


def send_mail(subject, body):
    """用独立服务的 Gmail 凭据将 subject 和 body 发送到已配置的本人邮箱。失败抛出异常。"""
    address = os.environ['GMAIL']
    msg = EmailMessage()
    msg['From'] = msg['To'] = address
    msg['Subject'] = subject
    msg.set_content(body)
    with smtplib.SMTP_SSL('smtp.gmail.com', 465, timeout=20, context=ssl.create_default_context()) as client:
        client.login(address, os.environ['APP_PASSWORD'])
        client.send_message(msg)


def deliver_pending():
    """无参数。最多投递一份任务结果并更新重试状态，导入发信函数时不接触任务库。"""
    from runner import db, dt, fmt, now
    row = db.execute("SELECT * FROM runs WHERE status!='running' AND mail='pending' "
                     "AND retry<=? ORDER BY id LIMIT 1", (now().strftime(fmt),)).fetchone()
    if not row:
        return
    tries = row['tries'] + 1
    try:
        send_mail('[QBRIDGE] #{} {}'.format(row['task'], row['status']),
                  row['started'] + ' UTC+8\n' + row['result'][:30000])
        status = 'sent'
    except OSError as error:
        print(type(error).__name__)
        status = 'pending' if tries < 5 else 'failed'
    # 退避重试，避免网络异常时每分钟反复登录。
    retry = now() + dt.timedelta(minutes=2 ** tries)
    with db:
        db.execute("UPDATE runs SET mail=?,tries=?,retry=? WHERE id=?",
                   (status, tries, retry.strftime(fmt), row['id']))


if __name__ == '__main__':
    deliver_pending()
