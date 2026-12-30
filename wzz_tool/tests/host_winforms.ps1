param(
    [string]$Text = "",
    [string]$OutFile = "",
    [int]$WaitSeconds = 14
)
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$form = New-Object System.Windows.Forms.Form
$form.Text = "WzzTool E2E Host"
$form.Width = 780
$form.Height = 220
$form.StartPosition = "CenterScreen"
$form.TopMost = $true
$tb = New-Object System.Windows.Forms.TextBox
$tb.Multiline = $true
$tb.Dock = "Fill"
$tb.Font = New-Object System.Drawing.Font("Microsoft YaHei", 14)
$tb.Text = $Text
$form.Controls.Add($tb)
$script:OutFile = $OutFile
$script:Tb = $tb
$form.Add_Shown({
    $form.Activate()
    $tb.Focus()
    $tb.SelectAll()
})
$form.Add_Activated({
    $tb.Focus()
    $tb.SelectAll()
})
$timer = New-Object System.Windows.Forms.Timer
$timer.Interval = $WaitSeconds * 1000
$timer.Add_Tick({
    $this.Stop()
    $enc = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($script:OutFile, $script:Tb.Text, $enc)
    $form.Close()
})
$form.Add_Shown({ $timer.Start() })
[void]$form.ShowDialog()
