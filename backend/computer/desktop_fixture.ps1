param(
    [Parameter(Mandatory=$true)][string]$Title,
    [Parameter(Mandatory=$true)][string]$Marker
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
$script:labTitle = $Title
$script:labMarker = $Marker
$form = New-Object System.Windows.Forms.Form
$form.Text = $Title
$form.Size = New-Object System.Drawing.Size(340, 170)
$form.StartPosition = 'CenterScreen'
$button = New-Object System.Windows.Forms.Button
$button.Text = 'JARVIS Test Button'
$button.AccessibleName = 'JARVIS Test Button'
$button.Size = New-Object System.Drawing.Size(260, 45)
$button.Location = New-Object System.Drawing.Point(30, 40)
$button.Add_Click({
    [System.IO.File]::WriteAllText($script:labMarker, $script:labTitle)
    $form.Text = $script:labTitle + ' OK'
    $button.Enabled = $false
})
$form.Controls.Add($button)
[System.Windows.Forms.Application]::Run($form)
