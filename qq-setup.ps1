# 2026/12/23 17:11:00  Maintainers  公开配置示例，运行时身份与凭据由部署者提供。
# 本地窗口只通过 SSH 标准输入发送凭据，密钥不写入磁盘或命令参数。
param([ValidatePattern('^[a-zA-Z0-9][a-zA-Z0-9._-]*$')][string]$SshHost='qq-server')
Add-Type -AssemblyName System.Windows.Forms
$form = New-Object Windows.Forms.Form
$form.Text = 'QBRIDGE - QQBot'
$form.ClientSize = '460,250'
$form.StartPosition = 'CenterScreen'
$form.TopMost = $true
$idBox = New-Object Windows.Forms.TextBox
$keyBox = New-Object Windows.Forms.TextBox
$keyBox.UseSystemPasswordChar = $true
$idBox.SetBounds(110,20,325,28)
$keyBox.SetBounds(110,60,325,28)
foreach ($item in @($idBox,$keyBox)) {
    $label = New-Object Windows.Forms.Label
    $label.Text = if ($item -eq $idBox) {'AppID'} else {'AppSecret'}
    $label.SetBounds(15,$item.Top,95,25)
    $form.Controls.Add($label)
    $form.Controls.Add($item)
}
$button = New-Object Windows.Forms.Button
$button.Text = '验证并连接 QQ'
$button.SetBounds(110,100,200,35)
$result = New-Object Windows.Forms.TextBox
$result.Multiline = $true
$result.ReadOnly = $true
$result.SetBounds(15,150,425,85)
$result.Text = '请粘贴 QQ 开放平台的机器人凭据，不是 QQ 密码。'
$form.Controls.AddRange(@($button,$result))
# 验证格式后上传，成功时仅显示限时绑定码，便于复制到 QQ 私聊。
$button.Add_Click({
    if ($idBox.Text.Trim() -notmatch '^\d+$' -or $keyBox.Text.Trim() -notmatch '^\S{12,256}$') {
        $result.Text='请检查 AppID 与 AppSecret。'
        return
    }
    $button.Enabled=$false
    $result.Text='正在验证…'
    $form.Refresh()
    $code = ($idBox.Text.Trim()+' '+$keyBox.Text.Trim()) | ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=8 $SshHost python3 /opt/qbridge/qq/qq-config.py
    $keyBox.Clear()
    if ($LASTEXITCODE -eq 0 -and $code -match '^bind-[a-f0-9]{20}$') {
        $result.Text="请在 15 分钟内将下一行单独私聊发给机器人，不要发到群里。`r`n$code"
    } else {
        $result.Text='连接失败，请检查机器人凭据、网络和平台 IP 白名单。'
        $button.Enabled=$true
    }
})
[void]$form.ShowDialog()
