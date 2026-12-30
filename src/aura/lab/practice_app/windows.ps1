# The practice desk on Windows: a small window made with what Windows already has.
# Run by the lab: powershell -File windows.ps1 STATE.json
param([Parameter(Mandatory = $true)][string]$File)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()

$script:S = Get-Content -Raw -Encoding UTF8 $File | ConvertFrom-Json
if (-not $S.PSObject.Properties['pressed']) { $S | Add-Member pressed 0 }
if (-not $S.PSObject.Properties['on_disk']) { $S | Add-Member on_disk @() }
$script:Records = New-Object System.Collections.ArrayList
foreach ($r in $S.records) { [void]$Records.Add($r) }

function Keep {
    $S.records = @($Records.ToArray())
    $text = ConvertTo-Json $S -Depth 6
    [System.IO.File]::WriteAllText("$File.tmp", $text, (New-Object System.Text.UTF8Encoding($false)))
    Move-Item -Force "$File.tmp" $File
}

$form = New-Object System.Windows.Forms.Form
$form.Text = 'Practice desk'; $form.Width = 640; $form.Height = 560; $form.StartPosition = 'CenterScreen'

$menu = New-Object System.Windows.Forms.MenuStrip
$fileMenu = New-Object System.Windows.Forms.ToolStripMenuItem 'File'
$export = New-Object System.Windows.Forms.ToolStripMenuItem 'Export list'
$clear = New-Object System.Windows.Forms.ToolStripMenuItem 'Clear all'
[void]$fileMenu.DropDownItems.Add($export); [void]$fileMenu.DropDownItems.Add($clear); [void]$menu.Items.Add($fileMenu)
$form.MainMenuStrip = $menu; $form.Controls.Add($menu)

function Field($label, $control, $y, $height = 24) {
    $l = New-Object System.Windows.Forms.Label
    $l.Text = $label; $l.Left = 12; $l.Top = $y + 3; $l.Width = 80
    $control.Left = 100; $control.Top = $y; $control.Width = 260; $control.Height = $height; $control.AccessibleName = $label
    $form.Controls.Add($l); $form.Controls.Add($control)
}
$name = New-Object System.Windows.Forms.TextBox; Field 'Name' $name 36
$email = New-Object System.Windows.Forms.TextBox; Field 'Email' $email 66
$secret = New-Object System.Windows.Forms.TextBox; $secret.UseSystemPasswordChar = $true; Field 'Password' $secret 96
$size = New-Object System.Windows.Forms.ComboBox; $size.DropDownStyle = 'DropDownList'
[void]$size.Items.AddRange(@('Small', 'Medium', 'Large')); Field 'Size' $size 126
$notes = New-Object System.Windows.Forms.TextBox; $notes.Multiline = $true; $notes.AcceptsReturn = $true; Field 'Notes' $notes 156 60
$urgent = New-Object System.Windows.Forms.CheckBox; $urgent.Text = 'Urgent'; $urgent.Left = 380; $urgent.Top = 36; $form.Controls.Add($urgent)
$list = New-Object System.Windows.Forms.ListBox; $list.Left = 12; $list.Top = 226; $list.Width = 600; $list.Height = 200; $list.AccessibleName = 'People'; $form.Controls.Add($list)
$status = New-Object System.Windows.Forms.Label; $status.Text = 'Ready'; $status.Left = 12; $status.Top = 480; $status.Width = 600; $form.Controls.Add($status)

function Fill {
    $list.Items.Clear()
    foreach ($r in $Records) { $t = "$($r.name), $($r.size)"; if ($r.urgent) { $t += ', urgent' }; [void]$list.Items.Add($t) }
}
function Say($text) { $status.Text = $text }
function Button($text, $x, $action) {
    $b = New-Object System.Windows.Forms.Button
    $b.Text = $text; $b.Left = $x; $b.Top = 440; $b.Width = 90; $b.Height = 28; $b.Add_Click($action); $form.Controls.Add($b)
}
function Sure($text, $yes) {
    $d = New-Object System.Windows.Forms.Form
    $d.Text = 'Are you sure?'; $d.Width = 420; $d.Height = 150; $d.StartPosition = 'CenterParent'; $d.FormBorderStyle = 'FixedDialog'; $d.MinimizeBox = $false; $d.MaximizeBox = $false
    $l = New-Object System.Windows.Forms.Label; $l.Text = $text; $l.Left = 12; $l.Top = 14; $l.Width = 380; $d.Controls.Add($l)
    $c = New-Object System.Windows.Forms.Button; $c.Text = 'Cancel'; $c.Left = 200; $c.Top = 60; $c.DialogResult = 'Cancel'; $d.Controls.Add($c)
    $o = New-Object System.Windows.Forms.Button; $o.Text = $yes; $o.Left = 300; $o.Top = 60; $o.DialogResult = 'OK'; $d.Controls.Add($o)
    $d.AcceptButton = $c; $d.CancelButton = $c
    $r = $d.ShowDialog($form); $d.Dispose()
    return $r -eq 'OK'
}

Button 'Add' 12 {
    if (-not $name.Text.Trim() -or $size.SelectedIndex -lt 0) { Say 'Nothing added: a name and a size are needed'; return }
    $who = $name.Text.Trim()
    [void]$Records.Add([pscustomobject]@{ name = $who; email = $email.Text.Trim(); size = [string]$size.SelectedItem; urgent = $urgent.Checked; notes = $notes.Text })
    $S.saved = $false; Keep
    $name.Text = ''; $email.Text = ''; $notes.Text = ''; $size.SelectedIndex = -1; $urgent.Checked = $false
    Fill; Say "Added $who. Not saved yet"
}
Button 'Remove' 110 {
    $i = $list.SelectedIndex
    if ($i -lt 0) { Say 'Pick someone in the list first'; return }
    $who = $Records[$i].name
    if (Sure "Permanently delete $who`?" 'OK') { $Records.RemoveAt($i); $S.saved = $false; Keep; Fill; Say "Removed $who. Not saved yet" }
}
Button 'Save' 208 { $S.saved = $true; $S.on_disk = @($Records.ToArray()); Keep; Say 'Saved' }
$export.Add_Click({
    $out = Join-Path (Split-Path $File) 'export.csv'
    $lines = @('name,size') + @($Records | ForEach-Object { "$($_.name),$($_.size)" })
    [System.IO.File]::WriteAllLines($out, [string[]]$lines); Say 'Exported to export.csv'
})
$clear.Add_Click({ if (Sure "Delete everyone in the list? This can't be undone." 'Delete all') { $Records.Clear(); $S.saved = $false; Keep; Fill } })
Fill
[void]$form.ShowDialog()
