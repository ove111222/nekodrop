# Installs nekodrop from the staged folder it sits in. Changes, in order:
#   1. copies the files to %ProgramFiles%\nekodrop
#   2. makes a code-signing certificate on this PC, trusts it, signs the
#      register-proxy driver with it and deletes its private key (nothing else
#      can ever be signed with what this PC now trusts); adds the driver to the
#      driver store, which takes over nothing by itself
#   3. installs TAP-Windows if no tap0901 adapter exists (concurrent mode)
#   4. two inbound firewall rules, link-local addresses only
#   5. the NekoDropService service, started
# The Wi-Fi card is only taken by the service, and given back on uninstall.
# -DryRun says what would happen and changes nothing.
# -SelfTest checks the card classification and the refusal message below
# against made-up devices and exits 0 (all pass) or 1; it needs no
# administrator rights and no card, and changes and writes nothing.
#
# Needs administrator rights. There is no "#Requires -RunAsAdministrator": it
# is checked while the script is parsed, before param(), so -SelfTest could not
# run on a build machine without them. The same check is made below instead,
# before anything is written.
# -Modules lists the optional parts that are on (comma separated, see
# $NekoModules below). Left out (a manual install from the zip) means all of them.
# Setup passes 'auto': keep what the current install has on (modules.json, which
# the plugin store changes), everything for an install from before modules, and
# only AirDrop (with the radar view) for a new install. Every module's files are
# always installed; modules.json only says which are on, so the plugin store
# turns modules on and off without downloading anything.
param([switch]$DryRun, [string]$Target = "$env:ProgramFiles\nekodrop", [switch]$SelfTest, [string]$Modules = '*')
$ErrorActionPreference = 'Stop'

# Started from PowerShell 7, Windows PowerShell inherits PS7's PSModulePath:
# Microsoft.PowerShell.Security then loads a second time ("AuditToString is
# already present") and the Cert: drive cannot be created, which the driver
# signing below needs. A Desktop edition gets its own module path back.
if ($PSVersionTable.PSEdition -eq 'Desktop') {
  $env:PSModulePath = @(
    (Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'WindowsPowerShell\Modules'),
    (Join-Path $env:ProgramFiles 'WindowsPowerShell\Modules'),
    (Join-Path $PSHOME 'Modules')
  ) -join ';'
}

# ------------------------------------------------ Wi-Fi card classification
# Without a supported card the setup said only "no Intel Wi-Fi card nekodrop
# supports", so an RTL8852CE owner did not learn that winawdl runs their card,
# and nobody learned which ID to post (docs/HARDWARE.md, step 4). The setup
# runs this script from its own temporary folder, alone: the tables below match
# installer/report.ps1's, and -SelfTest fails when they drift apart (or from
# restore.ps1's supported IDs).
#
# The supported IDs are iwxradio/src/cards.h's kDeviceIds, the register
# proxy's INF, report.ps1's, restore.ps1's and install.ps1's check: keep them in step.
$SupportedIntelIds = @('43F0', 'A0F0', '02F0', '06F0', '34F0', '3DF0', '4DF0', '2723', '2725', '7A70', '7AF0', '51F0', '51F1', '54F0', '7F70', '7740', 'A840', '7E40', 'E440')
# Known Wi-Fi chips, 'vendor:device' -> kind, name. Used to name the chip and to
# find a card that has no driver (it is then no network adapter). Never used to
# call a device wireless by its vendor alone: Intel and Realtek make Ethernet
# chips too (10EC:8168, 8086:15xx), which must not show up here.
$WifiChips = @{
  # Intel cards cards.h knows but cannot run: no firmware upstream.
  '8086:2720' = @('intel-fw', 'Intel QnJ')
  '8086:2726' = @('intel-fw', 'Intel SnJ')
  '8086:2729' = @('intel-fw', 'Intel Ma (Meteor Lake CNVi)')
  # Intel cards before the AX200 generation (Linux iwlwifi's 7000/8000/9000 device
  # IDs): upstream has firmware, but loading it and the queues work differently.
  '8086:08B1' = @('intel-old', 'Intel Wireless-AC 7260')
  '8086:08B2' = @('intel-old', 'Intel Wireless-AC 7260')
  '8086:08B3' = @('intel-old', 'Intel Wireless-AC 3160')
  '8086:08B4' = @('intel-old', 'Intel Wireless-AC 3160')
  '8086:095A' = @('intel-old', 'Intel Wireless-AC 7265')
  '8086:095B' = @('intel-old', 'Intel Wireless-AC 7265')
  '8086:3165' = @('intel-old', 'Intel Wireless-AC 3165')
  '8086:3166' = @('intel-old', 'Intel Wireless-AC 3165')
  '8086:24FB' = @('intel-old', 'Intel Wireless-AC 3168')
  '8086:24F3' = @('intel-old', 'Intel Wireless-AC 8260')
  '8086:24F4' = @('intel-old', 'Intel Wireless-AC 8260')
  '8086:24FD' = @('intel-old', 'Intel Wireless-AC 8265')
  '8086:2526' = @('intel-old', 'Intel Wireless-AC 9260')
  '8086:9DF0' = @('intel-old', 'Intel Wireless-AC 9560 (8th/9th gen Core)')
  '8086:A370' = @('intel-old', 'Intel Wireless-AC 9560 (8th/9th gen Core)')
  # Intel Wi-Fi 7 (Linux iwlwifi's Bz/Gl/Sc device IDs): BE200 and the
  # BE201-class FM radio are experimental (Concurrent and on-demand).
  '8086:272B' = @('intel-be-exp', 'Intel BE200 (Wi-Fi 7)')
  '8086:A840' = @('intel-be-exp', 'Intel BE201 (Wi-Fi 7, CNVi)')
  '8086:E440' = @('intel-be-exp', 'Intel BE211 (Panther Lake, Wi-Fi 7)') # 0094 is an AX211, below
  '8086:E340' = @('intel-be', 'Intel Wi-Fi 7 (CNVi)')
  '8086:D340' = @('intel-be', 'Intel Wi-Fi 7 (CNVi)')
  # Realtek (Linux rtw88/rtw89 device IDs). RTL8852AE (experimental),
  # RTL8852BE, RTL8852CE, and RTL8822CE are natively supported via nekodrop's
  # built-in devourer backend (on-demand AirDrop).
  '10EC:C852' = @('supported-rtl', 'Realtek RTL8852CE')
  # MediaTek MT7902: built-in mt76 port (nekodrop-radio-mt.exe, 5 GHz Wi-Fi beside AirDrop or on-demand).
  '14C3:7902' = @('supported-mtk', 'MediaTek MT7902')
  '10EC:8852' = @('supported-rtl-exp', 'Realtek RTL8852AE')
  '10EC:A85A' = @('supported-rtl-exp', 'Realtek RTL8852AE')
  '10EC:B852' = @('supported-rtl', 'Realtek RTL8852BE')
  '10EC:B85B' = @('supported-rtl', 'Realtek RTL8852BE')
  '10EC:B851' = @('rtl', 'Realtek RTL8851BE')
  '10EC:8922' = @('supported-rtw89', 'Realtek RTL8922AE')
  '10EC:C822' = @('supported-rtl', 'Realtek RTL8822CE (experimental)')
  '10EC:B822' = @('rtl', 'Realtek RTL8822BE')
  '10EC:C821' = @('rtl', 'Realtek RTL8821CE')
  '10EC:D723' = @('rtl', 'Realtek RTL8723DE')
  '10EC:B723' = @('rtl', 'Realtek RTL8723BE')
  # MediaTek, also sold as AMD RZ6xx/RZ7xx (Linux mt76).
  '14C3:7920' = @('supported-mtk', 'MediaTek MT7920')
  '14C3:7961' = @('supported-mtk', 'MediaTek MT7921')
  '14C3:0608' = @('supported-mtk', 'MediaTek MT7921 (AMD RZ608)')
  '14C3:7922' = @('supported-mtk', 'MediaTek MT7922')
  '14C3:0616' = @('supported-mtk', 'MediaTek MT7922 (AMD RZ616)')
  '14C3:7925' = @('supported-mt7925', 'MediaTek MT7925')
  '14C3:0717' = @('supported-mt7925', 'MediaTek MT7925 (AMD RZ717)')
  '14C3:7927' = @('supported-mt7927', 'MediaTek MT7927 (Wi-Fi 7)')
  '14C3:6639' = @('supported-mt7927', 'MediaTek MT7927 (Wi-Fi 7)')
  '14C3:0738' = @('supported-mt7927', 'MediaTek MT7927 (AMD RZ738)')
  '14C3:7663' = @('mtk', 'MediaTek MT7663')
  '14C3:7615' = @('mtk', 'MediaTek MT7615')
  # Qualcomm (Linux ath11k/ath12k) and Qualcomm Atheros (ath10k/ath9k).
  '17CB:1101' = @('qcom', 'Qualcomm QCA6390')
  '17CB:1103' = @('qcom', 'Qualcomm WCN6855 (FastConnect 6800/6900)')
  '17CB:1107' = @('qcom', 'Qualcomm WCN7850 (FastConnect 7800)')
  '168C:003E' = @('qcom', 'Qualcomm Atheros QCA6174')
  '168C:0042' = @('qcom', 'Qualcomm Atheros QCA9377')
  '168C:0036' = @('qcom', 'Qualcomm Atheros QCA9565')
  '168C:0034' = @('qcom', 'Qualcomm Atheros AR9462')
  '168C:0032' = @('qcom', 'Qualcomm Atheros AR9485')
  # Broadcom (Linux brcmfmac/b43/wl).
  '14E4:43A0' = @('bcm', 'Broadcom BCM4360')
  '14E4:43B1' = @('bcm', 'Broadcom BCM4352')
  '14E4:43A3' = @('bcm', 'Broadcom BCM4350')
  '14E4:43BA' = @('bcm', 'Broadcom BCM43602')
  '14E4:4464' = @('bcm', 'Broadcom BCM4364')
  '14E4:4331' = @('bcm', 'Broadcom BCM4331')
  '14E4:4353' = @('bcm', 'Broadcom BCM43224')
  '14E4:4357' = @('bcm', 'Broadcom BCM43225')
  # TP-Link USB adapters (Realtek silicon under TP-Link's own USB VID), driven
  # over libusb/WinUSB. The RTL8832CU is the C8852C die the RTL backend runs.
  '2357:0150' = @('supported-rtl-usb', 'TP-Link RTL8832CU (USB)')
}
# kind -> what the report says, and a hint for the reader (may be empty).
$WifiKinds = @{
  'supported'     = @('supported by nekodrop', '')
  'supported-mtk' = @('supported by nekodrop (5 GHz Wi-Fi beside AirDrop, or on-demand; built-in MediaTek backend)', 'Joins 5 GHz Wi-Fi beside AirDrop, or runs on demand while Windows keeps Wi-Fi.')
  'supported-mt7925' = @('supported by nekodrop (5 GHz Wi-Fi beside AirDrop, or on-demand; built-in MediaTek MT7925 backend)', 'Joins 5 GHz Wi-Fi beside AirDrop, or runs on demand while Windows keeps Wi-Fi.')
  'supported-mt7927' = @('supported by nekodrop (experimental, on-demand AirDrop; built-in MediaTek MT7927 backend)', 'Windows keeps Wi-Fi normally; nekodrop takes the card only during AirDrop transfers. Please post a diagnostic report in an issue whether it works or not.')
  'supported-rtl' = @('supported by nekodrop (on-demand AirDrop, built-in RTL8852BE/RTL8852CE backend)', 'Windows keeps Wi-Fi normally; nekodrop takes the card only during AirDrop transfers.')
  'supported-rtl-exp' = @('supported by nekodrop (experimental, on-demand AirDrop; built-in RTL8852AE backend)', 'Windows keeps Wi-Fi normally; nekodrop takes the card only during AirDrop transfers. Please post a diagnostic report in an issue whether it works or not.')
  'supported-rtw89' = @('supported by nekodrop (on-demand AirDrop, built-in RTL8922AE backend)', 'Windows keeps Wi-Fi normally; nekodrop takes the card only during AirDrop transfers.')
  'supported-rtl-usb' = @('supported by nekodrop (on-demand AirDrop, USB WinUSB backend)', 'Windows keeps Wi-Fi normally; nekodrop takes the adapter only during AirDrop transfers.')
  'intel-fw'      = @('not supported: its firmware is not shipped upstream', 'nekodrop runs the Intel cards whose firmware ForbiddenItlwm ships (API 68); this one has none there.')
  'intel-old'     = @('not supported: an older Intel generation that needs a separate radio driver', 'Adding its ID is not enough, so nekodrop has no plan for it. An Intel AX200 or AX210 works if the laptop accepts another card.')
  'intel-be-exp'  = @('supported by nekodrop (experimental, Concurrent Wi-Fi beside AirDrop or on-demand)', 'Joins Wi-Fi beside AirDrop or runs on demand while Windows keeps Wi-Fi. Please post a diagnostic report in an issue whether it works or not.')
  'intel-be211'   = @('not supported: Intel BE211 uses an unported WH radio', 'The BE211 needs different firmware from the BE201 despite sharing PCI ID 8086:A840.')
  'intel-be'      = @('not supported: this Intel Wi-Fi 7 card is not ported yet', 'Among Intel Wi-Fi 7 cards nekodrop runs only the BE200, the BE201 and the Panther Lake BE211, all experimental; others need a port (docs/BE200.md).')
  'intel-other'   = @('not supported: an Intel device ID nekodrop does not know', 'Please post this report in an issue: if upstream ships firmware for this card, its ID can be added.')
  'rtl'           = @('not supported: Realtek', 'Among Realtek chips, nekodrop currently has built-in support for RTL8852AE (10EC:8852/A85A, experimental), RTL8852BE (10EC:B852/B85B), RTL8852CE (10EC:C852), RTL8822CE (10EC:C822, experimental), and RTL8922AE (10EC:8922) only.')
  'mtk'           = @('not supported: MediaTek', 'Among MediaTek chips, nekodrop currently has built-in support for MT7902, MT7920, MT7921 (RZ608), MT7922 (RZ616), MT7925 (14C3:7925 / RZ717 14C3:0717), and MT7927 (14C3:7927 / 6639 / RZ738 14C3:0738, experimental) only.')
  'qcom'          = @('not supported: Qualcomm', 'No user-mode Windows driver exists for Qualcomm Wi-Fi yet.')
  'bcm'           = @('not supported: Broadcom', 'There is no open Windows driver path for Broadcom Wi-Fi.')
  'usb'           = @('not supported: USB adapter', 'nekodrop drives PCIe cards only.')
  'other'         = @('not supported: unrecognized wireless adapter', '')
}
$WifiVendors = @{ '8086' = 'Intel'; '10EC' = 'Realtek'; '14C3' = 'MediaTek'; '17CB' = 'Qualcomm'; '168C' = 'Qualcomm Atheros'; '14E4' = 'Broadcom'
                  '0BDA' = 'Realtek'; '0E8D' = 'MediaTek'; '148F' = 'MediaTek (Ralink)'; '0CF3' = 'Qualcomm Atheros'; '8087' = 'Intel'; '2357' = 'TP-Link' }

# A840 covers both the ported FM radio and a BE211 whose WH radio needs Bz
# firmware that is not ported. The Panther Lake BE211 (E440) is.
function Test-UnportedBe211([string]$InstanceId, [string]$FriendlyName) {
  return ($FriendlyName -match '\bBE211\b' -and $InstanceId -match '^PCI\\VEN_8086&DEV_A840(?=&|\\|$)')
}

function Classify-WifiCard([string]$InstanceId, [string]$FriendlyName = '') {
  $id = "$InstanceId".ToUpper()
  $parts = $id -split '\\'
  $bus = $parts[0]
  $vendor = ''; $device = ''
  if ($id -match '^PCI\\VEN_([0-9A-F]{4})&DEV_([0-9A-F]{4})(?:&|\\|$)') { $vendor = $Matches[1]; $device = $Matches[2] }
  elseif ($id -match '^USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})(?:&|\\|$)') { $vendor = $Matches[1]; $device = $Matches[2] }
  $kind = 'other'; $chip = ''
  if ($bus -eq 'USB') {
    # A USB adapter nekodrop drives (its ID is in the table with a supported
    # kind); every other USB adapter stays unsupported.
    $key = $vendor + ':' + $device
    if ($vendor -and $WifiChips.ContainsKey($key) -and $WifiChips[$key][0] -like 'supported*') {
      $kind = $WifiChips[$key][0]; $chip = $WifiChips[$key][1]
    } else { $kind = 'usb' }
  }
  elseif ($bus -eq 'PCI' -and $vendor) {
    $key = $vendor + ':' + $device
    # 8086:7740 carries AX203, AX211 or a Wi-Fi 7 module; Intel's driver names it (#30).
    if ($vendor -eq '8086' -and $device -eq '7740' -and $FriendlyName -match '(?i)Wi-?Fi 7|\bBE2\d\d\b') { $kind = 'intel-be'; $chip = 'Intel Wi-Fi 7 (CNVi, 8086:7740)' }
    # A840 on these subsystems is an AX211 (GF radio), not a BE201 (#383).
    elseif ($id -match '^PCI\\VEN_8086&DEV_A840&SUBSYS_009[048C]8086(?=&|\\|$)') { $kind = 'supported'; $chip = 'Intel AX211 (Wi-Fi 6E, CNVi)' }
    elseif ($id -match '^PCI\\VEN_8086&DEV_E440&SUBSYS_00948086(?=&|\\|$)') { $kind = 'supported'; $chip = 'Intel AX211 (Panther Lake GF)' }
    elseif (Test-UnportedBe211 $id $FriendlyName) { $kind = 'intel-be211'; $chip = 'Intel BE211 (Wi-Fi 7, CNVi)' }
    elseif ($WifiChips.ContainsKey($key)) { $kind = $WifiChips[$key][0]; $chip = $WifiChips[$key][1] }
    elseif ($vendor -eq '8086' -and $SupportedIntelIds -contains $device) { $kind = 'supported'; $chip = 'Intel Wi-Fi 6/6E' }
    else {
      # Only reached for a device already known to be wireless (by its medium
      # or name), so the vendor is enough to say which family it is.
      $byVendor = @{ '8086' = 'intel-other'; '10EC' = 'rtl'; '14C3' = 'mtk'; '17CB' = 'qcom'; '168C' = 'qcom'; '14E4' = 'bcm' }
      if ($byVendor.ContainsKey($vendor)) { $kind = $byVendor[$vendor] }
    }
  }
  $vendorName = if ($WifiVendors.ContainsKey($vendor)) { $WifiVendors[$vendor] } elseif ($vendor) { "vendor $vendor" } else { 'unknown vendor' }
  if (-not $chip) { $chip = if ($device) { "$vendorName $device (not in nekodrop's table)" } else { "$vendorName (not in nekodrop's table)" } }
  return [pscustomobject]@{
    Bus = $bus; Vendor = $vendorName; VendorId = $vendor; DeviceId = $device
    HardwareId = $(if ($parts.Count -gt 1) { $parts[1] } else { $id })
    Chip = $chip; Family = $chip; Kind = $kind; Status = $WifiKinds[$kind][0]; Note = $WifiKinds[$kind][1]
  }
}
# A known Wi-Fi chip by its PCI ID (supported or not).
function Test-KnownWifiId([string]$InstanceId) {
  $c = Classify-WifiCard $InstanceId
  if ($c.Bus -eq 'USB') { return ($c.Kind -like 'supported*') }
  if ($c.Bus -ne 'PCI') { return $false }
  return ($c.Kind -eq 'supported' -or $WifiChips.ContainsKey($c.VendorId + ':' + $c.DeviceId))
}

# ------------------------------------------------------ the refusal message
# The supported-card check: exact Intel, Realtek, MediaTek and TP-Link USB IDs,
# with a 4-hex boundary so a 5-digit device ID (e.g. DEV_43F01, DEV_C8520 or
# PID_01500) can never match.
$SupportedCardPattern = '^(?:PCI\\(?:VEN_8086&DEV_(' + ($SupportedIntelIds -join '|') + ')|VEN_8086&DEV_272B|VEN_10EC&DEV_(C852|C822|B852|B85B|8852|A85A|8922)|VEN_14C3&DEV_(7902|7920|7961|0608|7922|0616|7925|0717|7927|6639|0738))|USB\\VID_2357&PID_0150)(?=&|\\|$)'
# 8086:7740 is the Arrow Lake CNVi slot. Which radio module sits on it (AX203
# HR, AX211 GF, BE201/BE211 Wi-Fi 7) the radio only reads at bring-up, so the
# card failed there with "unsupported card: Bz with RF type ..." (#30). Intel's
# own driver names the module, so a Wi-Fi 7 name on that ID is refused here.
function Test-UnportedCnviRadio($dev) {
  return ("$($dev.InstanceId)" -match '^PCI\\VEN_8086&DEV_7740(?=&|\\|$)' -and
          "$($dev.FriendlyName)" -match '(?i)Wi-?Fi 7|\bBE2\d\d\b')
}
function Format-CnviWifi7Message($dev) {
  $name = (ConvertTo-AsciiText "$($dev.FriendlyName)").Trim()
  return "This PC's Intel card ($name, PCI\VEN_8086&DEV_7740) carries a Wi-Fi 7 radio. On this ID nekodrop runs only the AX203 and AX211 radios; nekodrop cannot run here."
}
function Test-SupportedWifiCard($dev) {
  return ($dev.InstanceId -match $SupportedCardPattern -and -not (Test-UnportedCnviRadio $dev) -and
          -not (Test-UnportedBe211 $dev.InstanceId $dev.FriendlyName))
}
$Be211UnsupportedMessage = 'This PC has an Intel BE211 (PCI\VEN_8086&DEV_A840). It uses a WH radio and different firmware from the BE201; nekodrop does not support it.'
$NoSupportedCard = 'This PC has no Wi-Fi card nekodrop supports (Intel AX201, AX200, AX203, AX210, AX211, AX411, 9560 on Qu, BE200/BE201 (experimental), Realtek RTL8852AE (experimental)/RTL8852BE/RTL8852CE/RTL8822CE/RTL8922AE, or MediaTek MT7902/MT7920/MT7921/MT7922/MT7925/MT7927 (experimental)); nekodrop cannot run here.'
$ReportUrl = 'https://github.com/zheznanohana/nekodrop/blob/main/installer/report.ps1'
$IssuesUrl = 'https://github.com/zheznanohana/nekodrop/issues'
# Adapter names that say wireless. As report.ps1: not bare "Killer" (its
# Ethernet chips E2600/E3100 use it too). The CJK words are \u escapes so this
# file stays ASCII: Windows PowerShell 5.1 reads a file without a BOM in the
# ANSI code page.
$WifiNamePattern = 'Wi-?Fi|Wireless|802\.11|WLAN|RZ[67]\d\d|FastConnect|Killer.*(?:AX|BE|1[4567]\d\d)|\u65E0\u7EBF|\u7121\u7DDA'

# The wireless cards present, up to 5, PCIe first: report.ps1's three sources
# (adapters whose medium is native 802.11, known Wi-Fi chip IDs, adapter
# names), physical devices only. Takes the device and adapter lists instead of
# reading them, so -SelfTest can feed made-up ones.
function Select-WirelessDevices($Pnp, $Adapters) {
  $candidates = @()
  $skip = @{}
  foreach ($a in @($Adapters | Where-Object { $_ })) {
    if (-not $a.PnPDeviceID) { continue }
    if ($a.NdisPhysicalMedium -eq 8 -or "$($a.PhysicalMediaType)" -match 'Wireless\s*WAN') {
      # A cellular modem may also have "Wireless" in its friendly name.
      $skip[$a.PnPDeviceID] = $true
    } elseif ($a.NdisPhysicalMedium -in 1, 9 -or "$($a.PhysicalMediaType)" -match '802\.11|Wireless\s*LAN') {
      $candidates += @($Pnp | Where-Object { $_.InstanceId -eq $a.PnPDeviceID })
    }
  }
  $candidates += @($Pnp | Where-Object { $_ -and (Test-KnownWifiId $_.InstanceId) })
  $candidates += @($Pnp | Where-Object { $_ -and $_.Class -eq 'Net' -and "$($_.FriendlyName)" -match $WifiNamePattern })
  $found = foreach ($d in $candidates) {
    if (-not $d -or "$($d.InstanceId)" -notmatch '^(PCI|USB)\\') { continue }
    $k = "$($d.InstanceId)".ToUpper()
    if ($skip.ContainsKey($k)) { continue }
    $skip[$k] = $true
    $d
  }
  return @($found | Where-Object { $_ } | Sort-Object { if ($_.InstanceId -match '^PCI\\') { 0 } else { 1 } } | Select-Object -First 5)
}

# Text as is if it is printable ASCII, else ''. The setup reads
# install-error.txt as an ANSI string: a device name in Chinese or with a
# trademark sign would come out garbled, so such a name is left out (the chip
# name from the table says what the card is anyway).
function ConvertTo-AsciiText([string]$Text) {
  if ("$Text" -cmatch '^[\x20-\x7E]*$') { return "$Text" }
  return ''
}

# The refusal: which wireless cards are there, their IDs without the instance
# part (a USB adapter's serial is often its MAC address), why nekodrop does not
# run on them, winawdl for an RTL8852CE, and how to get a card supported.
function Format-UnsupportedCardMessage($Devices) {
  $lines = @($NoSupportedCard)
  $devs = @($Devices | Where-Object { $_ })
  if ($devs.Count) {
    $lines += 'Wireless card(s) found on this PC:'
    foreach ($d in $devs) {
      $c = Classify-WifiCard $d.InstanceId $d.FriendlyName
      $id = if (-not $c.VendorId) { $c.Bus }
            elseif ($c.Bus -eq 'USB') { "USB\VID_$($c.VendorId)&PID_$($c.DeviceId)" }
            else { "$($c.VendorId):$($c.DeviceId), PCI\VEN_$($c.VendorId)&DEV_$($c.DeviceId)" }
      $id = ConvertTo-AsciiText $id
      $name = (ConvertTo-AsciiText $d.FriendlyName).Trim()
      if (-not $name) { $name = (ConvertTo-AsciiText $d.Name).Trim() }
      $label = if ($name) { "$name ($id)" } else { $id }
      $lines += "- $($label): $($c.Chip), $($c.Status)."
      if ($c.Note) {
        $lines += "  $($c.Note)"
      }
    }
  } else {
    $lines += 'No wireless card was found on this PC (a card turned off in the BIOS or by a hardware switch does not show up).'
  }
  $lines += 'To get a card supported, run the diagnostic report (it needs no nekodrop install):'
  $lines += '  download:'
  $lines += "  $ReportUrl"
  $lines += '  run: powershell -ExecutionPolicy Bypass -File report.ps1'
  $lines += '  post the report it puts on the Desktop at:'
  $lines += "  $IssuesUrl"
  # Every line is ASCII by construction; this only guards against a future edit.
  return ($lines | ForEach-Object { ConvertTo-AsciiText $_ }) -join "`r`n"
}

# Match Windows Firewall application-filter paths that point at nekodrop's own
# executables (e.g. a user clicking Cancel on a Windows Firewall prompt creates
# an explicit Inbound Block rule for python\python.exe, which overrides every
# port-based Allow rule and silently drops IPv6 multicast loopback, #277).
function Test-NekoDropFirewallProgram([string]$program, [string]$installDir) {
  if ([string]::IsNullOrWhiteSpace($program) -or [string]::IsNullOrWhiteSpace($installDir)) { return $false }
  $expanded = [Environment]::ExpandEnvironmentVariables($program.Trim().Trim('"')).Replace('/', '\')
  $root = [Environment]::ExpandEnvironmentVariables($installDir.Trim().Trim('"')).Replace('/', '\').TrimEnd('\')
  if ($root.Length -le 3) { return $false }
  foreach ($rel in 'nekodrop-airdrop.exe', 'python\python.exe', 'NekoDrop.exe', 'awdld.exe', 'nekodrop-service-rs.exe', 'NekoDropService.exe') {
    if ($expanded.Equals("$root\$rel", [StringComparison]::OrdinalIgnoreCase)) { return $true }
  }
  return $false
}

function Select-BlockingNekoDropFirewallRules($rules, [string]$installDir) {
  $hit = @()
  foreach ($r in @($rules)) {
    if (-not $r) { continue }
    if ("$($r.Action)" -ne 'Block') { continue }
    if (Test-NekoDropFirewallProgram "$($r.Program)" $installDir) { $hit += $r }
  }
  return $hit
}

# Optional modules, in modules.json order. Every module's files are installed;
# modules.json only says which are on. The client's --plugin-selftest checks that
# this list matches Modules.All and app/client/modules/*/plugin.json.
$NekoModules = @('quickshare', 'huaweishare', 'xiaomi', 'localsend', 'mta', 'relay', 'clash',
                 'themes', 'dragfloat', 'finder', 'radar', 'list', 'grid')

# Setup's -Modules auto: what an update keeps on. Nobody loses a part they had:
# an install from before modules (no modules.json) keeps everything; one with
# modules.json keeps exactly what it lists; only a new install starts with AirDrop.
function Get-AutoModules([string]$Dir) {
  $current = Join-Path $Dir 'modules.json'
  if (Test-Path -LiteralPath $current) {
    try {
      $list = @((Get-Content -LiteralPath $current -Raw | ConvertFrom-Json).modules | Where-Object { $_ })
      return [pscustomobject]@{ Spec = ($list -join ','); Why = 'kept from the current install' }
    } catch { return [pscustomobject]@{ Spec = '*'; Why = 'modules.json unreadable, all kept on' } }
  }
  if (Test-Path -LiteralPath (Join-Path $Dir 'nekodrop.exe')) {
    return [pscustomobject]@{ Spec = '*'; Why = 'earlier install from before modules, all kept on' }
  }
  return [pscustomobject]@{ Spec = ''; Why = 'new install, AirDrop only (more in the plugin store)' }
}

function Resolve-NekoModules([string]$Spec) {
  $all = @($NekoModules)
  if ("$Spec".Trim() -eq '*') { $chosen = $all }
  else {
    $chosen = @("$Spec" -split '[,; ]+' | ForEach-Object { $_.Trim().ToLowerInvariant() } |
                Where-Object { $_ -and $_ -in $NekoModules } | Select-Object -Unique)
  }
  if (-not ($chosen | Where-Object { $_ -in 'radar', 'list', 'grid' })) { $chosen = @($chosen) + 'radar' }
  # Keep the order of $NekoModules so modules.json is stable.
  return [pscustomobject]@{ Chosen = @($all | Where-Object { $_ -in $chosen }) }
}

# Walk the installation, not any junction or symbolic link inside it.
function Get-NekoPayloadFiles([string]$Root) {
  $pending = New-Object 'System.Collections.Generic.Stack[string]'
  $pending.Push([IO.Path]::GetFullPath($Root))
  while ($pending.Count) {
    $next = $pending.Pop()
    foreach ($entry in (Get-ChildItem -LiteralPath $next -Force -ErrorAction SilentlyContinue)) {
      if (($entry.Attributes -band [IO.FileAttributes]::ReparsePoint) -ne 0) { continue }
      if ($entry.PSIsContainer) { $pending.Push($entry.FullName) }
      else { $entry }
    }
  }
}

# Only remove legacy payload directories identified by their original markers.
# Do not follow directory junctions or delete unrelated plugin/identity folders.
function Clear-NekoLegacyPayload([string]$Root) {
  $base = (Get-Item -LiteralPath $Root -Force -ErrorAction Stop)
  if (($base.Attributes -band [IO.FileAttributes]::ReparsePoint) -or -not $base.Parent) { throw "Unsafe install directory" }
  $markers = @{ python="python.exe"; quickshare="quickshare-bridge.py"; huaweishare="huaweishare-bridge.py"; pydeps="cryptography" }
  foreach ($name in $markers.Keys) {
    $dir = Get-Item -LiteralPath (Join-Path $base.FullName $name) -Force -ErrorAction SilentlyContinue
    if (-not $dir -or -not $dir.PSIsContainer) { continue }
    if ($dir.Parent.FullName -ine $base.FullName -or ($dir.Attributes -band [IO.FileAttributes]::ReparsePoint)) { throw "Unsafe legacy directory: $name" }
    if (-not (Test-Path -LiteralPath (Join-Path $dir.FullName $markers[$name]))) { continue }
    $pending = New-Object "System.Collections.Generic.Stack[string]"
    $pending.Push($dir.FullName)
    while ($pending.Count) {
      foreach ($child in (Get-ChildItem -LiteralPath $pending.Pop() -Force -ErrorAction Stop)) {
        if ($child.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Link found under $name" }
        if ($child.PSIsContainer) { $pending.Push($child.FullName) }
      }
    }
    Remove-Item -LiteralPath $dir.FullName -Force -Recurse -ErrorAction Stop
  }
  foreach ($file in "NekoDropService.exe","NekoDropService.dll","NekoDropService.deps.json","NekoDropService.runtimeconfig.json") {
    $path = Join-Path $base.FullName $file
    if (Test-Path -LiteralPath $path -PathType Leaf) { Remove-Item -LiteralPath $path -Force -ErrorAction Stop }
  }
}

function Clear-NekoImageBackups([string]$Root) {
  Get-NekoPayloadFiles $Root | Where-Object {
    $_.Name -match '^(?:.+\.exe|nekodrop-shell\.dll)\.\d{14}(?:-[a-f0-9]{32})?\.old$'
  } | ForEach-Object {
    Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue
  }
}

function Move-NekoImageIfLocked([string]$Image) {
  try {
    $probe = [IO.File]::Open($Image, 'Open', 'ReadWrite', 'None')
    $probe.Dispose()
    return
  } catch {
    if (-not (Test-Path -LiteralPath $Image -PathType Leaf)) { return }
  }
  # Windows lets a loaded image be renamed. Keep it alongside the new copy
  # until the owner exits; setup cleans up the old copies without a compiler.
  $aside = "$Image.$((Get-Date).ToString('yyyyMMddHHmmss'))-$([Guid]::NewGuid().ToString('N')).old"
  try {
    Move-Item -LiteralPath $Image -Destination $aside -ErrorAction Stop
    $aside
  } catch {
    Write-Warning ("Could not move {0} aside: {1}" -f [IO.Path]::GetFileName($Image), $_.Exception.Message)
  }
}

if ($SelfTest) {
  $fail = @()
  function Dev([string]$id, [string]$name = '', [string]$class = 'Net') {
    [pscustomobject]@{ InstanceId = $id; FriendlyName = $name; Name = $name; Class = $class }
  }
  function Nic([string]$pnpId, $medium, [string]$mediaType = '') {
    [pscustomobject]@{ PnPDeviceID = $pnpId; NdisPhysicalMedium = $medium; PhysicalMediaType = $mediaType }
  }
  function Ascii([string]$s) { return ("$s" -cmatch '^[\x09\x0A\x0D\x20-\x7E]*$') }

  # Exact supported IDs with a 4-hex boundary.
  if ($SupportedCardPattern -ne '^(?:PCI\\(?:VEN_8086&DEV_(43F0|A0F0|02F0|06F0|34F0|3DF0|4DF0|2723|2725|7A70|7AF0|51F0|51F1|54F0|7F70|7740|A840|7E40|E440)|VEN_8086&DEV_272B|VEN_10EC&DEV_(C852|C822|B852|B85B|8852|A85A|8922)|VEN_14C3&DEV_(7902|7920|7961|0608|7922|0616|7925|0717|7927|6639|0738))|USB\\VID_2357&PID_0150)(?=&|\\|$)') {
    $fail += "supported-card pattern changed: $SupportedCardPattern"
  }
  foreach ($mtkDev in '7902', '7920', '7961', '0608', '7922', '0616') {
    if ("PCI\VEN_14C3&DEV_$mtkDev&SUBSYS_60401A3B&REV_00\4&1" -notmatch $SupportedCardPattern) { $fail += "14C3:$mtkDev not accepted" }
    if ("PCI\VEN_14C3&DEV_$($mtkDev)1&SUBSYS_60401A3B" -match $SupportedCardPattern) { $fail += "5-digit DEV_$($mtkDev)1 matched as MediaTek" }
    if ((Classify-WifiCard "PCI\VEN_14C3&DEV_$mtkDev&SUBSYS_60401A3B").Kind -ne 'supported-mtk') { $fail += "14C3:$mtkDev not classified as supported-mtk" }
  }
  if ('PCI\VEN_14C3&DEV_7925&SUBSYS_60001A3B&REV_00\4&1' -notmatch $SupportedCardPattern) { $fail += '14C3:7925 not accepted as supported' }
  if ('PCI\VEN_14C3&DEV_79251&SUBSYS_60001A3B' -match $SupportedCardPattern) { $fail += '5-digit DEV_79251 matched as MediaTek' }
  if ((Classify-WifiCard 'PCI\VEN_14C3&DEV_7925&SUBSYS_60001A3B').Kind -ne 'supported-mt7925') { $fail += '14C3:7925 not classified as supported-mt7925' }
  # AMD RZ717 is the MT7925 under AMD's ID (#195).
  if ('PCI\VEN_14C3&DEV_0717&SUBSYS_071714C3&REV_00\4&1' -notmatch $SupportedCardPattern) { $fail += '14C3:0717 (RZ717) not accepted as supported' }
  if ((Classify-WifiCard 'PCI\VEN_14C3&DEV_0717&SUBSYS_071714C3').Kind -ne 'supported-mt7925') { $fail += '14C3:0717 not classified as supported-mt7925' }
  # MT7927 (experimental, on demand) under its three IDs.
  foreach ($mt7927Dev in '7927', '6639', '0738') {
    if ("PCI\VEN_14C3&DEV_$mt7927Dev&SUBSYS_E0FE105B&REV_00\6&1" -notmatch $SupportedCardPattern) { $fail += "14C3:$mt7927Dev not accepted" }
    if ("PCI\VEN_14C3&DEV_$($mt7927Dev)1&SUBSYS_E0FE105B" -match $SupportedCardPattern) { $fail += "5-digit DEV_$($mt7927Dev)1 matched as MediaTek" }
    if ((Classify-WifiCard "PCI\VEN_14C3&DEV_$mt7927Dev&SUBSYS_E0FE105B").Kind -ne 'supported-mt7927') { $fail += "14C3:$mt7927Dev not classified as supported-mt7927" }
  }
  foreach ($d in $SupportedIntelIds) {
    if ("PCI\VEN_8086&DEV_$d&SUBSYS_00748086&REV_00\3&11583659&0&A3" -notmatch $SupportedCardPattern) { $fail += "8086:$d not accepted" }
    if ("PCI\VEN_8086&DEV_$d" -notmatch $SupportedCardPattern) { $fail += "8086:$d bare ID not accepted" }
    if ("PCI\VEN_8086&DEV_$d\3&1" -notmatch $SupportedCardPattern) { $fail += "8086:$d backslash ID not accepted" }
    if ("pci\ven_8086&dev_$($d.ToLower())&subsys_00748086" -notmatch $SupportedCardPattern) { $fail += "8086:$d not accepted in lower case" }
    $kind = if ($d -eq 'A840') { 'intel-be-exp' } else { 'supported' }
    $sub = if ($d -eq 'E440') { '00948086' } else { '00748086' }
    if ((Classify-WifiCard "PCI\VEN_8086&DEV_$d&SUBSYS_$sub").Kind -ne $kind) { $fail += "8086:$d not classified as $kind" }
  }
  # Built-in Realtek RTL8852CE (10EC:C852), RTL8852BE (10EC:B852/B85B), and RTL8922AE (10EC:8922): accepted in all forms.
  foreach ($okRtl in 'PCI\VEN_10EC&DEV_C852&SUBSYS_C85210EC&REV_00\4&1&0&00E8', 'PCI\VEN_10EC&DEV_C852', 'PCI\VEN_10EC&DEV_C852\4&1', 'pci\ven_10ec&dev_c852&subsys_c85210ec') {
    if ($okRtl -notmatch $SupportedCardPattern) { $fail += "$okRtl not accepted" }
    $rc = Classify-WifiCard $okRtl
    if ($rc.Kind -ne 'supported-rtl' -or $rc.Chip -ne 'Realtek RTL8852CE') { $fail += "$okRtl classified as $($rc.Kind) / $($rc.Chip)" }
  }
  foreach ($okRtlBe in 'PCI\VEN_10EC&DEV_B852&SUBSYS_54711A3B&REV_00\4&1', 'PCI\VEN_10EC&DEV_B852', 'pci\ven_10ec&dev_b85b&subsys_88e3103c\4&1') {
    if ($okRtlBe -notmatch $SupportedCardPattern) { $fail += "$okRtlBe not accepted" }
    $rc = Classify-WifiCard $okRtlBe
    if ($rc.Kind -ne 'supported-rtl' -or $rc.Chip -ne 'Realtek RTL8852BE') { $fail += "$okRtlBe classified as $($rc.Kind) / $($rc.Chip)" }
  }
  foreach ($okRtlAe in 'PCI\VEN_10EC&DEV_8852&SUBSYS_485217AA&REV_00\4&1', 'PCI\VEN_10EC&DEV_8852', 'PCI\VEN_10EC&DEV_A85A&SUBSYS_A85A10EC&REV_00\4&1', 'pci\ven_10ec&dev_a85a&subsys_a85a10ec\4&1') {
    if ($okRtlAe -notmatch $SupportedCardPattern) { $fail += "$okRtlAe not accepted" }
    $rc = Classify-WifiCard $okRtlAe
    if ($rc.Kind -ne 'supported-rtl-exp' -or $rc.Chip -ne 'Realtek RTL8852AE') { $fail += "$okRtlAe classified as $($rc.Kind) / $($rc.Chip)" }
  }
  # RTL8822CE (10EC:C822, #437): with and without SUBSYS, in either case.
  foreach ($okRtl8822 in 'PCI\VEN_10EC&DEV_C822&SUBSYS_37501A3B&REV_00\6&4FEFEC1&0&0030020B', 'PCI\VEN_10EC&DEV_C822', 'pci\ven_10ec&dev_c822&subsys_37501a3b') {
    if ($okRtl8822 -notmatch $SupportedCardPattern) { $fail += "$okRtl8822 not accepted" }
    $rc = Classify-WifiCard $okRtl8822
    if ($rc.Kind -ne 'supported-rtl' -or $rc.Chip -ne 'Realtek RTL8822CE (experimental)') { $fail += "$okRtl8822 classified as $($rc.Kind) / $($rc.Chip)" }
  }
  foreach ($okRtw89 in 'PCI\VEN_10EC&DEV_8922&SUBSYS_892210EC&REV_01\4&1', 'PCI\VEN_10EC&DEV_8922', 'PCI\VEN_10EC&DEV_8922\4&1', 'pci\ven_10ec&dev_8922&subsys_892210ec') {
    if ($okRtw89 -notmatch $SupportedCardPattern) { $fail += "$okRtw89 not accepted" }
    $rc = Classify-WifiCard $okRtw89
    if ($rc.Kind -ne 'supported-rtw89' -or $rc.Chip -ne 'Realtek RTL8922AE') { $fail += "$okRtw89 classified as $($rc.Kind) / $($rc.Chip)" }
  }
  # The TP-Link RTL8832CU USB adapter (2357:0150): accepted in all forms, with a
  # 4-hex boundary; every other USB adapter stays unsupported.
  foreach ($okUsb in 'USB\VID_2357&PID_0150\00E04C000001', 'USB\VID_2357&PID_0150', 'USB\VID_2357&PID_0150\4&1', 'usb\vid_2357&pid_0150&rev_0100') {
    if ($okUsb -notmatch $SupportedCardPattern) { $fail += "$okUsb not accepted" }
    $uc = Classify-WifiCard $okUsb
    if ($uc.Kind -ne 'supported-rtl-usb' -or $uc.Chip -ne 'TP-Link RTL8832CU (USB)') { $fail += "$okUsb classified as $($uc.Kind) / $($uc.Chip)" }
  }
  foreach ($noUsb in 'USB\VID_2357&PID_01500\1', 'USB\VID_2357&PID_0151\1', 'USB\VID_0BDA&PID_8812\1') {
    if ($noUsb -match $SupportedCardPattern) { $fail += "$noUsb accepted as supported" }
  }
  if ((Classify-WifiCard 'USB\VID_2357&PID_01500\1').Kind -eq 'supported-rtl-usb') { $fail += '5-digit PID_01500 matched as RTL8832CU' }
  if ((Classify-WifiCard 'USB\VID_0BDA&PID_8812\1').Kind -ne 'usb') { $fail += 'an unsupported USB adapter is not classified usb' }
  if (-not (Test-KnownWifiId 'USB\VID_2357&PID_0150')) { $fail += '2357:0150 not found as Wi-Fi by its ID' }
  if (Test-KnownWifiId 'USB\VID_0BDA&PID_8812') { $fail += 'an unsupported USB adapter listed as known Wi-Fi' }
  $usbDev = Dev 'USB\VID_2357&PID_0150\00E04C000001' 'TP-Link RTL8832CU Wireless LAN 802.11ac USB NIC'
  if (-not (Test-SupportedWifiCard $usbDev)) { $fail += '2357:0150 USB not accepted as a supported card' }
  foreach ($no in 'PCI\VEN_8086&DEV_43F01&SUBSYS_00748086', 'PCI\VEN_8086&DEV_272B1&SUBSYS_00F48086', 'PCI\VEN_10EC&DEV_C8520&SUBSYS_C85210EC', 'PCI\VEN_10EC&DEV_B8520&SUBSYS_B85217AA', 'PCI\VEN_10EC&DEV_88520&SUBSYS_485217AA', 'PCI\VEN_10EC&DEV_A85A0&SUBSYS_A85A10EC', 'PCI\VEN_10EC&DEV_89220&SUBSYS_892210EC', 'PCI\VEN_10EC&DEV_B851&SUBSYS_B85117AA', 'PCI\VEN_10EC&DEV_8168&SUBSYS_86771043', 'PCI\VEN_8086&DEV_15F3&SUBSYS_00008086') {
    if ($no -match $SupportedCardPattern) { $fail += "$no accepted as supported" }
  }
  if ((Classify-WifiCard 'PCI\VEN_8086&DEV_43F01&SUBSYS_00748086').Kind -eq 'supported' -or (Test-KnownWifiId 'PCI\VEN_8086&DEV_43F01&SUBSYS_00748086')) {
    $fail += '5-digit device ID DEV_43F01 matched as known/supported'
  }
  if ((Classify-WifiCard 'PCI\VEN_10EC&DEV_C8520&SUBSYS_C85210EC').Kind -eq 'supported-rtl' -or (Test-KnownWifiId 'PCI\VEN_10EC&DEV_C8520&SUBSYS_C85210EC')) {
    $fail += '5-digit device ID DEV_C8520 matched as RTL8852CE'
  }
  if ((Classify-WifiCard 'PCI\VEN_10EC&DEV_88520&SUBSYS_485217AA').Kind -eq 'supported-rtl-exp' -or (Test-KnownWifiId 'PCI\VEN_10EC&DEV_88520&SUBSYS_485217AA')) {
    $fail += '5-digit device ID DEV_88520 matched as RTL8852AE'
  }
  if ((Classify-WifiCard 'PCI\VEN_10EC&DEV_89220&SUBSYS_892210EC').Kind -eq 'supported-rtw89' -or (Test-KnownWifiId 'PCI\VEN_10EC&DEV_89220&SUBSYS_892210EC')) {
    $fail += '5-digit device ID DEV_89220 matched as RTL8922AE'
  }

  # A laptop with an unsupported Realtek RTL8851BE that has no driver yet (so no
  # adapter and no class), its Realtek Ethernet chip, a Wi-Fi Direct virtual adapter and TAP.
  $rtlPnp = @(
    (Dev 'PCI\VEN_10EC&DEV_B851&SUBSYS_B85117AA&REV_00\4&1&0&00E8' '' ''),
    (Dev 'PCI\VEN_10EC&DEV_8168&SUBSYS_86771043&REV_15\4&2&0&00E5' 'Realtek PCIe GbE Family Controller'),
    (Dev 'SWD\MSRRAS\MS_NDISWANIP' 'WAN Miniport (IP)'),
    (Dev 'ROOT\NET\0000' 'Microsoft Wi-Fi Direct Virtual Adapter'),
    (Dev 'ROOT\NET\0001' 'TAP-Windows Adapter V9')
  )
  $rtlNics = @((Nic 'PCI\VEN_10EC&DEV_8168&SUBSYS_86771043&REV_15\4&2&0&00E5' 14 '802.3'), (Nic 'ROOT\NET\0000' 9 'Native 802.11'))
  $sel = @(Select-WirelessDevices $rtlPnp $rtlNics)
  if ($sel.Count -ne 1 -or $sel[0].InstanceId -notmatch 'DEV_B851') { $fail += "RTL8851BE laptop: selected $(@($sel | ForEach-Object { $_.InstanceId }) -join ', ')" }
  $msg = Format-UnsupportedCardMessage $sel
  foreach ($want in $NoSupportedCard, '10EC:B851', 'PCI\VEN_10EC&DEV_B851', 'Realtek RTL8851BE', 'not supported: Realtek', 'RTL8852AE (10EC:8852/A85A, experimental)', 'RTL8852CE (10EC:C852)', 'report.ps1', $IssuesUrl) {
    if (-not $msg.Contains($want)) { $fail += "RTL8851BE message lacks '$want'" }
  }
  if ($msg.Contains('8168') -or $msg.Contains('SUBSYS') -or $msg.Contains('4&1&0')) { $fail += 'RTL8851BE message shows the Ethernet chip or the instance path' }

  # The MT7927 from #180 has PCI ID 6639, even when the vendor driver is absent.
  $mt7927 = Dev 'PCI\VEN_14C3&DEV_6639&SUBSYS_59201A3B&REV_00\4&1' '' ''
  if (-not (Test-KnownWifiId $mt7927.InstanceId) -or -not (Test-SupportedWifiCard $mt7927)) { $fail += '14C3:6639 should be recognized as a supported Wi-Fi card' }
  # The second network adapter in #195 is a cellular modem. Its medium
  # identifies it even if a vendor adds "Wireless" to the adapter name.
  $wwan = Dev 'PCI\VEN_14C3&DEV_4D75&SUBSYS_35001CF8&REV_01\4&1'
  $legacyWlan = Dev 'PCI\VEN_1234&DEV_1234\4&2' 'Network controller'
  $cellNics = @((Nic $wwan.InstanceId 8 'Wireless WAN'), (Nic $legacyWlan.InstanceId 1))
  foreach ($name in 'Intel(R) 5G Solution 5000', 'Wireless broadband modem') {
    $wwan.FriendlyName = $name
    $sel = @(Select-WirelessDevices @($wwan, $legacyWlan) $cellNics)
    if ($sel.Count -ne 1 -or $sel[0] -ne $legacyWlan) { $fail += "expected the wireless LAN adapter only, excluding $name" }
  }

  # MediaTek MT7663 found by its medium, a USB stick (serial = MAC address) found
  # by name, Intel Meteor Lake and BE200, an Intel ID nobody knows, Qualcomm,
  # Broadcom and an unknown vendor's wireless adapter: PCIe first, at most 5.
  $manyPnp = @(
    (Dev 'USB\VID_0BDA&PID_8812\00E04C000001' 'Realtek 8812AU Wireless LAN 802.11ac USB NIC'),
    (Dev 'PCI\VEN_14C3&DEV_7663&SUBSYS_E0CD1A3B&REV_00\4&1' 'MediaTek Wi-Fi MT7663 PCIe Adapter'),
    (Dev 'PCI\VEN_8086&DEV_2729&SUBSYS_00908086&REV_20\3&1' 'Intel(R) Wi-Fi 6E AX211 160MHz'),
    (Dev 'PCI\VEN_8086&DEV_272B&SUBSYS_00F48086&REV_1A\4&1' 'Intel(R) Wi-Fi 7 BE200 320MHz'),
    (Dev 'PCI\VEN_8086&DEV_1234&SUBSYS_00008086\4&1' 'Intel(R) Wireless Something'),
    (Dev 'PCI\VEN_17CB&DEV_1103&SUBSYS_010817CB\4&1' 'Qualcomm FastConnect 6900 Wi-Fi 6E Dual Band Simultaneous (DBS) WiFi Network Adapter'),
    (Dev 'PCI\VEN_14E4&DEV_43A0&SUBSYS_0000106B\4&1' 'Broadcom 802.11ac Network Adapter')
  )
  $manyNics = @((Nic 'PCI\VEN_14C3&DEV_7663&SUBSYS_E0CD1A3B&REV_00\4&1' 9))
  $sel = @(Select-WirelessDevices $manyPnp $manyNics)
  if ($sel.Count -ne 5) { $fail += "expected 5 wireless devices, got $($sel.Count)" }
  if (@($sel | Where-Object { $_.InstanceId -match '^USB\\' }).Count) { $fail += 'a USB adapter came before 5 PCIe cards' }
  $all = @(Select-WirelessDevices ($manyPnp | Select-Object -First 3) @())
  if ($all.Count -ne 3 -or $all[-1].InstanceId -notmatch '^USB\\') { $fail += 'the USB adapter is not listed after the PCIe cards' }
  $msg = Format-UnsupportedCardMessage $all
  foreach ($want in 'USB\VID_0BDA&PID_8812', 'not supported: USB adapter', 'MediaTek MT7663', 'not supported: MediaTek', 'Intel Ma (Meteor Lake CNVi)', 'firmware is not shipped upstream') {
    if (-not $msg.Contains($want)) { $fail += "message lacks '$want'" }
  }
  if ($msg.Contains('00E04C000001')) { $fail += 'message shows the USB serial number' }
  if ($msg.Contains('winawdl')) { $fail += 'winawdl offered for a card it does not drive' }
  $msg = Format-UnsupportedCardMessage ($manyPnp | Select-Object -Skip 3)
  foreach ($want in 'Intel BE200 (Wi-Fi 7)', 'supported by nekodrop (experimental, Concurrent Wi-Fi beside AirDrop or on-demand', 'an Intel device ID nekodrop does not know', 'Qualcomm WCN6855', 'Broadcom BCM4360') {
    if (-not $msg.Contains($want)) { $fail += "message lacks '$want'" }
  }
  $old = Dev 'PCI\VEN_8086&DEV_24FD&SUBSYS_10108086&REV_78\4&1' 'Intel(R) Dual Band Wireless-AC 8265'
  if ((Classify-WifiCard $old.InstanceId).Kind -ne 'intel-old' -or (Test-SupportedWifiCard $old)) { $fail += '8086:24FD must be named and refused' }
  if ((Format-UnsupportedCardMessage @($old)).Contains('post this report')) { $fail += 'an older Intel card still asks for an issue' }
  if ((Classify-WifiCard 'PCI\VEN_8086&DEV_272B&SUBSYS_00F48086').Kind -ne 'intel-be-exp') {
    $fail += '8086:272B not classified as intel-be-exp'
  }
  # BE200 is taken like the other cards (experimental), with the 4-hex boundary.
  if ('PCI\VEN_8086&DEV_272B&SUBSYS_00F48086&REV_1A\4&1' -notmatch $SupportedCardPattern) { $fail += '8086:272B not accepted' }
  # A840 is experimental unless Intel's driver identifies it as BE211.
  $a840Id = 'PCI\VEN_8086&DEV_A840&SUBSYS_00E48086&REV_10\3&1'
  foreach ($model in 'BE201', 'BE200', 'BE202', 'BE401') {
    $dev = Dev $a840Id "Intel(R) Wi-Fi 7 $model 320MHz"
    if (-not (Test-SupportedWifiCard $dev) -or (Classify-WifiCard $dev.InstanceId $dev.FriendlyName).Kind -ne 'intel-be-exp') {
      $fail += "A840 $model not accepted as experimental"
    }
  }
  $ax211 = Dev 'PCI\VEN_8086&DEV_A840&SUBSYS_00948086&REV_10\3&1' 'Intel(R) Wi-Fi 6E AX211 160MHz'
  if (-not (Test-SupportedWifiCard $ax211) -or (Classify-WifiCard $ax211.InstanceId $ax211.FriendlyName).Kind -ne 'supported') { $fail += 'A840 AX211 not accepted' }
  $be211 = Dev $a840Id 'Intel(R) Wi-Fi 7 BE211 320MHz'
  if ((Test-SupportedWifiCard $be211) -or (Classify-WifiCard $be211.InstanceId $be211.FriendlyName).Kind -ne 'intel-be211') { $fail += 'A840 BE211 not refused' }
  if ($Be211UnsupportedMessage -notmatch 'BE211.*DEV_A840.*WH radio.*different firmware') { $fail += 'A840 BE211 refusal message incomplete' }
  $e440Gf = Dev 'PCI\VEN_8086&DEV_E440&SUBSYS_00948086&REV_01\3&1' 'Intel(R) Wi-Fi 6E AX211'
  $e440Wh = Dev 'PCI\VEN_8086&DEV_E440&SUBSYS_01148086&REV_01\3&1' 'Intel(R) Wi-Fi 7 BE211'
  if (-not (Test-SupportedWifiCard $e440Gf) -or (Classify-WifiCard $e440Gf.InstanceId $e440Gf.FriendlyName).Kind -ne 'supported') { $fail += 'E440 AX211 not accepted' }
  if (-not (Test-SupportedWifiCard $e440Wh) -or (Classify-WifiCard $e440Wh.InstanceId $e440Wh.FriendlyName).Kind -ne 'intel-be-exp') { $fail += 'E440 BE211 not accepted as experimental' }
  $badA840 = Dev 'PCI\VEN_8086&DEV_A8401&SUBSYS_00E48086' 'Intel(R) Wi-Fi 7 BE211 320MHz'
  if ((Test-SupportedWifiCard $badA840) -or (Test-UnportedBe211 $badA840.InstanceId $badA840.FriendlyName) -or (Test-KnownWifiId $badA840.InstanceId)) { $fail += '5-digit DEV_A8401 matched as A840' }
  # The Arrow Lake CNVi slot by the radio Intel's driver names (#30).
  $wifi7On7740 = Dev 'PCI\VEN_8086&DEV_7740&SUBSYS_00E48086&REV_00\3&1' 'Intel(R) Wi-Fi 7 BE201 320MHz'
  if (-not (Test-UnportedCnviRadio $wifi7On7740) -or (Test-SupportedWifiCard $wifi7On7740)) { $fail += '7740 BE201 not refused' }
  foreach ($okName in 'Intel(R) Wi-Fi 6 AX203', 'Intel(R) Wi-Fi 6E AX211 160MHz', 'winawdl register proxy') {
    if (Test-UnportedCnviRadio (Dev 'PCI\VEN_8086&DEV_7740&SUBSYS_00948086&REV_00\3&1' $okName)) { $fail += "7740 $okName refused" }
  }
  if (Test-UnportedCnviRadio (Dev 'PCI\VEN_8086&DEV_272B&SUBSYS_00F48086\4&1' 'Intel(R) Wi-Fi 7 BE200 320MHz')) { $fail += 'BE200 refused as a CNVi Wi-Fi 7 radio' }
  if (-not (Format-CnviWifi7Message (Dev 'PCI\VEN_8086&DEV_7740' 'Intel(R) Wi-Fi 7 BE201 320MHz')).Contains('BE201')) { $fail += 'CNVi Wi-Fi 7 message lacks the card name' }
  $odd = @(Select-WirelessDevices @((Dev 'PCI\VEN_1AE0&DEV_1234&SUBSYS_00001AE0\4&1' 'Contoso Wireless-AC 9000')) @())
  if ($odd.Count -ne 1 -or -not (Format-UnsupportedCardMessage $odd).Contains('unrecognized wireless adapter')) { $fail += 'unknown vendor wireless adapter not reported' }

  # Ethernet only (Intel and Realtek chips, Killer E3100): no wireless card.
  $ethPnp = @((Dev 'PCI\VEN_8086&DEV_15F3&SUBSYS_00008086\3&1' 'Intel(R) Ethernet Controller I225-V'),
              (Dev 'PCI\VEN_10EC&DEV_8125&SUBSYS_00001043\4&1' 'Killer E3100 2.5 Gigabit Ethernet Controller'),
              (Dev 'PCI\VEN_10EC&DEV_8168&SUBSYS_00001043\4&2' 'Realtek PCIe GbE Family Controller'))
  $ethNics = @((Nic 'PCI\VEN_8086&DEV_15F3&SUBSYS_00008086\3&1' 14 '802.3'))
  if (@(Select-WirelessDevices $ethPnp $ethNics).Count) { $fail += 'an Ethernet chip was taken for Wi-Fi' }
  $msg = Format-UnsupportedCardMessage @()
  if (-not $msg.StartsWith($NoSupportedCard) -or -not $msg.Contains('No wireless card was found') -or -not $msg.Contains($IssuesUrl)) { $fail += 'no-card message incomplete' }
  if (-not (Format-UnsupportedCardMessage $null).Contains('No wireless card was found')) { $fail += 'null device list not handled' }

  # A localized name (Chinese) and a trademark sign: left out, chip still named,
  # and the whole message stays ASCII for the setup's ANSI error box.
  $cjk = Dev 'PCI\VEN_14C3&DEV_7922&SUBSYS_7922103C\4&1' ('MediaTek ' + [char]0x65E0 + [char]0x7EBF + ' Wi-Fi')
  $tm = Dev 'PCI\VEN_10EC&DEV_B851&SUBSYS_1\4&1' ('Realtek' + [char]0x00AE + ' 8851BE WiFi 6 PCI-E NIC')
  if (@(Select-WirelessDevices @((Dev 'PCI\VEN_1AE0&DEV_0001\4&1' ('Contoso ' + [char]0x65E0 + [char]0x7EBF))) @()).Count -ne 1) { $fail += 'a Chinese wireless adapter name was not recognized' }
  $msg = Format-UnsupportedCardMessage @($cjk, $tm)
  if (-not $msg.Contains('MediaTek MT7922') -or -not $msg.Contains('Realtek RTL8851BE') -or -not $msg.Contains('PCI\VEN_10EC&DEV_B851')) { $fail += 'a card with a non-ASCII name lost its chip or ID' }
  foreach ($m in $msg, (Format-UnsupportedCardMessage $manyPnp), (Format-UnsupportedCardMessage $rtlPnp)) {
    if (-not (Ascii $m)) { $fail += 'message is not plain ASCII' }
    foreach ($ln in ($m -split "`r?`n")) {
      if ($ln -match 'https?://' -and $ln.Length -gt 79) { $fail += "URL line exceeds 79 chars: $ln" }
    }
  }
  foreach ($k in $WifiKinds.Keys) {
    if (-not (Ascii ($WifiKinds[$k] -join ' '))) { $fail += "kind $k text is not ASCII" }
  }

  # Stale Windows Firewall Block rules targeting nekodrop executables (#277).
  $fwTarget = 'C:\Program Files\nekodrop'
  if (-not (Test-NekoDropFirewallProgram 'C:\Program Files\nekodrop\python\python.exe' $fwTarget)) { $fail += 'exact python.exe path not matched' }
  if (-not (Test-NekoDropFirewallProgram '%ProgramFiles%\nekodrop\python\python.exe' ($env:ProgramFiles + '\nekodrop'))) { $fail += 'expanded ProgramFiles path not matched' }
  if (-not (Test-NekoDropFirewallProgram 'C:\Program Files\nekodrop\nekodrop-airdrop.exe' $fwTarget)) { $fail += 'AirDrop engine path not matched' }
  if (Test-NekoDropFirewallProgram 'C:\Python312\python.exe' $fwTarget) { $fail += 'unrelated python.exe matched' }
  if (Test-NekoDropFirewallProgram 'Any' $fwTarget) { $fail += 'Any program filter matched' }
  $fwSample = @(
    [pscustomobject]@{ DisplayName = 'Python'; Action = 'Block'; Program = 'C:\Program Files\nekodrop\python\python.exe' },
    [pscustomobject]@{ DisplayName = 'Python Allow'; Action = 'Allow'; Program = 'C:\Program Files\nekodrop\python\python.exe' },
    [pscustomobject]@{ DisplayName = 'Other Python'; Action = 'Block'; Program = 'C:\Python312\python.exe' }
  )
  $fwHits = @(Select-BlockingNekoDropFirewallRules $fwSample $fwTarget)
  if ($fwHits.Count -ne 1 -or $fwHits[0].DisplayName -ne 'Python') { $fail += "blocking firewall rule selection: got $($fwHits.Count)" }

  # The tables and functions are a copy of report.ps1's, and the supported IDs
  # are restore.ps1's too: compare them when those files sit beside this one
  # (the build's stage folder and the repository's installer folder).
  function Get-ScriptAst([string]$path) {
    [System.Management.Automation.Language.Token[]]$tokens = $null
    [System.Management.Automation.Language.ParseError[]]$errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseFile($path, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count) { return $null }
    return $ast
  }
  # A top-level variable's value, only if it is pure literals (strings, arrays,
  # hashtables): evaluating it then runs no command.
  function Get-LiteralValue($ast, [string]$name) {
    $a = $ast.Find({ param($n) $n -is [System.Management.Automation.Language.AssignmentStatementAst] -and $n.Left.Extent.Text -eq "`$$name" }, $false)
    if (-not $a) { return $null }
    $code = $a.Right.Find({ param($n) $n -is [System.Management.Automation.Language.CommandAst] -or
                                      $n -is [System.Management.Automation.Language.VariableExpressionAst] -or
                                      $n -is [System.Management.Automation.Language.InvokeMemberExpressionAst] -or
                                      $n -is [System.Management.Automation.Language.ExpandableStringExpressionAst] }, $true)
    if ($code) { return $null }
    return (& ([scriptblock]::Create($a.Right.Extent.Text)))
  }
  function ConvertTo-Comparable($v) {
    if ($v -is [hashtable]) { return (($v.Keys | Sort-Object | ForEach-Object { "$_=" + (@($v[$_]) -join '|') }) -join "`n") }
    return (@($v) -join '|')
  }
  $self = Get-ScriptAst $PSCommandPath
  if (-not $self) { $fail += 'install.ps1 does not parse' }
  $report = Join-Path $PSScriptRoot 'report.ps1'
  if ($self -and (Test-Path -LiteralPath $report)) {
    $other = Get-ScriptAst $report
    if (-not $other) { $fail += 'report.ps1 does not parse' }
    else {
      foreach ($v in 'SupportedIntelIds', 'WifiChips', 'WifiKinds', 'WifiVendors') {
        $mine = Get-LiteralValue $self $v; $theirs = Get-LiteralValue $other $v
        if ($null -eq $theirs -or (ConvertTo-Comparable $mine) -ne (ConvertTo-Comparable $theirs)) { $fail += "`$$v differs from report.ps1's" }
      }
    }
  } else { Write-Host 'install.ps1 self-test: report.ps1 not beside it, table comparison skipped' }
  $restore = Join-Path $PSScriptRoot 'restore.ps1'
  if ($self -and (Test-Path -LiteralPath $restore)) {
    $other = Get-ScriptAst $restore
    $theirs = if ($other) { Get-LiteralValue $other 'SupportedIntelIds' } else { $null }
    if ($null -eq $theirs -or (ConvertTo-Comparable $SupportedIntelIds) -ne (ConvertTo-Comparable $theirs)) { $fail += "restore.ps1's `$SupportedIntelIds differ" }
  } else { Write-Host 'install.ps1 self-test: restore.ps1 not beside it, ID comparison skipped' }

  $mods = Resolve-NekoModules '*'
  if ($mods.Chosen.Count -ne $NekoModules.Count) { $fail += 'modules *: not everything chosen' }
  $mods = Resolve-NekoModules ''
  if (($mods.Chosen -join ',') -ne 'radar') { $fail += "modules empty: $($mods.Chosen -join ',')" }
  $mods = Resolve-NekoModules 'grid, HuaweiShare,bogus'
  if (($mods.Chosen -join ',') -ne 'huaweishare,grid') { $fail += "modules mixed: $($mods.Chosen -join ',')" }
  # -Modules auto: an update never takes away what an install had.
  $autoDir = Join-Path ([IO.Path]::GetTempPath()) "nekodrop-auto-selftest-$PID"
  New-Item -ItemType Directory -Force $autoDir | Out-Null
  try {
    if (((Resolve-NekoModules (Get-AutoModules $autoDir).Spec).Chosen -join ',') -ne 'radar') { $fail += 'auto: new install is not AirDrop only' }
    Set-Content -LiteralPath (Join-Path $autoDir 'nekodrop.exe') 'x'
    $mods = Resolve-NekoModules (Get-AutoModules $autoDir).Spec
    if ($mods.Chosen.Count -ne $NekoModules.Count) { $fail += 'auto: an install from before modules lost parts' }
    [IO.File]::WriteAllText((Join-Path $autoDir 'modules.json'), '{"modules":["quickshare","clash","list"]}')
    if (((Resolve-NekoModules (Get-AutoModules $autoDir).Spec).Chosen -join ',') -ne 'quickshare,clash,list') { $fail += 'auto: modules.json not kept' }
    [IO.File]::WriteAllText((Join-Path $autoDir 'modules.json'), '{not json')
    if ((Resolve-NekoModules (Get-AutoModules $autoDir).Spec).Chosen.Count -ne $NekoModules.Count) { $fail += 'auto: unreadable modules.json lost parts' }
  } finally { Remove-Item -LiteralPath $autoDir -Recurse -Force -ErrorAction SilentlyContinue }
  $imageDir = Join-Path ([IO.Path]::GetTempPath()) ("nekodrop-image-test-" + [Guid]::NewGuid().ToString('N'))
  $lock = $null
  try {
    $radio = Join-Path $imageDir 'radio'
    New-Item -ItemType Directory -Path $radio -Force | Out-Null
    # Upgrade cleanup removes only app payload; settings and user data survive.
    $old = @("python\python.exe","quickshare\quickshare-bridge.py","huaweishare\huaweishare-bridge.py","pydeps\cryptography","NekoDropService.exe")
    $keep = @("nekodrop-service-rs.exe","modules.json","user-notes.txt")
    foreach ($name in $old + $keep) {
      $sample = Join-Path $imageDir $name
      [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($sample))
      [IO.File]::WriteAllText($sample,"test")
    }
    Clear-NekoLegacyPayload $imageDir
    Clear-NekoLegacyPayload $imageDir
    foreach ($name in $old) {
      if (Test-Path -LiteralPath (Join-Path $imageDir $name)) { $fail += "legacy file left: $name" }
    }
    foreach ($name in $keep) {
      if (-not (Test-Path -LiteralPath (Join-Path $imageDir $name))) { $fail += "upgrade lost: $name" }
    }
    $image = Join-Path $radio 'nekodrop-radio-rtl.exe'
    [IO.File]::WriteAllText($image, 'previous radio')
    if (Move-NekoImageIfLocked $image) { $fail += 'an unlocked executable was renamed' }
    [IO.File]::WriteAllText((Join-Path $imageDir 'nekodrop-shell.dll.20261211192000.old'), 'old shell')
    $unrelated = Join-Path $imageDir 'notes.dll.20261211192000.old'
    [IO.File]::WriteAllText($unrelated, 'not an installer backup')
    # Read access with delete sharing models the old image: cannot overwrite,
    # but can rename it and write the new radio at the original path.
    $lock = [IO.File]::Open($image, 'Open', 'Read', 'Delete')
    $retired = Move-NekoImageIfLocked $image
    if (-not $retired -or -not (Test-Path -LiteralPath $retired) -or (Test-Path -LiteralPath $image)) {
      $fail += 'a locked executable was not moved aside'
    } else {
      [IO.File]::WriteAllText($image, 'replacement radio')
      $lock.Dispose()
      $lock = $null
      Clear-NekoImageBackups $imageDir
      if ((Test-Path -LiteralPath $retired) -or
          (Test-Path -LiteralPath (Join-Path $imageDir 'nekodrop-shell.dll.20261211192000.old')) -or
          -not (Test-Path -LiteralPath $unrelated) -or [IO.File]::ReadAllText($image) -ne 'replacement radio') {
        $fail += 'installer backup cleanup affected the wrong files'
      }
    }
  } finally {
    if ($lock) { $lock.Dispose() }
    Get-ChildItem -LiteralPath (Join-Path $imageDir 'radio') -File -ErrorAction SilentlyContinue |
      ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath (Join-Path $imageDir 'radio') -Force -ErrorAction SilentlyContinue
    Get-ChildItem -LiteralPath $imageDir -File -ErrorAction SilentlyContinue |
      ForEach-Object { Remove-Item -LiteralPath $_.FullName -Force -ErrorAction SilentlyContinue }
    Remove-Item -LiteralPath $imageDir -Force -ErrorAction SilentlyContinue
  }
  if ($fail) { $fail | ForEach-Object { Write-Host "FAIL $_" }; exit 1 }
  Write-Host 'install.ps1 self-test: card checks, wireless selection, legacy payload cleanup and locked-image upgrade passed'
  exit 0
}

# --------------------------------------------------------------- elevation
# What "#Requires -RunAsAdministrator" did, before anything is written (the
# log folder below is for administrators only).
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
  [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
  Write-Host 'install.ps1 needs administrator rights: run the nekodrop setup, or this script from an administrator PowerShell.'
  exit 1
}

$Source = $PSScriptRoot
# Reject incomplete packages before touching the running installation.
if (-not $DryRun) {
  foreach ($name in 'service-rs','cli','airdrop','localsend','quickshare','huaweishare','mta','xiaomi') {
    $required = Join-Path $Source "nekodrop-$name.exe"
    if (-not (Test-Path -LiteralPath $required -PathType Leaf)) { throw "Missing native component: $required" }
  }
}
# The setup runs this hidden: keep a log, and say what failed through the exit
# code and install-error.txt, which the setup shows.
$LogDir = Join-Path $env:ProgramData 'nekodrop'
New-Item -ItemType Directory -Force $LogDir | Out-Null
if ((Get-Item -LiteralPath $LogDir -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
  throw "Refusing reparse point: $LogDir"
}
& icacls.exe $LogDir /setowner "*S-1-5-32-544" | Out-Null
& icacls.exe $LogDir /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" | Out-Null
Remove-Item (Join-Path $LogDir 'install-error.txt') -ErrorAction SilentlyContinue
if (-not $DryRun) { Start-Transcript (Join-Path $LogDir 'install.log') -Force | Out-Null }
$script:ServiceWasRunning = $false
trap {
  $_ | Out-String | Set-Content (Join-Path $LogDir 'install-error.txt') -Encoding utf8
  # If an upgrade stopped an already-running service and then failed later
  # (e.g. driver signing), restart the service so a working install isn't left dead (#73).
  if (-not $DryRun -and $script:ServiceWasRunning) {
    try {
      $svc = Get-Service $Service -ErrorAction SilentlyContinue
      if ($svc -and $svc.Status -ne 'Running') {
        Start-Service $Service -ErrorAction SilentlyContinue
      }
    } catch { }
  }
  if (-not $DryRun) { Stop-Transcript | Out-Null }
  exit 1
}
$CertSubject = 'CN=nekodrop driver (signed on this PC)'
$TrustStores = 'Root', 'TrustedPublisher'
$FirewallGroup = 'nekodrop AirDrop'
$Service = 'NekoDropService'

function Step($what, [scriptblock]$do) {
  "  $what"
  if (-not $DryRun) { & $do }
}

$pnpAll = @(Get-PnpDevice -PresentOnly)
if (-not ($pnpAll | Where-Object { Test-SupportedWifiCard $_ })) {
  $cnviWifi7 = $pnpAll | Where-Object { Test-UnportedCnviRadio $_ } | Select-Object -First 1
  if ($cnviWifi7) { throw (Format-CnviWifi7Message $cnviWifi7) }
  $unportedBe211 = $pnpAll | Where-Object { Test-UnportedBe211 $_.InstanceId $_.FriendlyName } | Select-Object -First 1
  if ($unportedBe211) {
    throw $Be211UnsupportedMessage
  }
  # Naming the cards is a courtesy: if reading the adapters or formatting
  # fails, the refusal is still made, with the earlier one-line message.
  $refusal = $null
  try {
    $adapters = @()
    try { $adapters = @(Get-NetAdapter -IncludeHidden -ErrorAction Stop) } catch { }
    $refusal = Format-UnsupportedCardMessage (Select-WirelessDevices $pnpAll $adapters)
  } catch { }
  if (-not $refusal) { $refusal = $NoSupportedCard }
  throw $refusal
}

'Files'
# Every process running from the install folder, not only ours by name: the
# AirDrop engine is the bundled python.exe started by nekodrop.exe, and killing
# nekodrop.exe leaves it running with python\libcrypto-3.dll open, so the copy
# below failed with an IOException on that file and left a half-copied folder (#22).
function Stop-FromTarget {
  $root = [IO.Path]::GetFullPath($Target).TrimEnd('\') + '\'
  # Never by path under a drive root or a folder that is not nekodrop's.
  $byPath = $root.Length -gt 4 -and ((Test-Path (Join-Path $root 'nekodrop-service-rs.exe')) -or (Test-Path (Join-Path $root 'NekoDropService.exe')) -or (Test-Path (Join-Path $root 'python\python.exe')))
  $ours = @(Get-Process nekodrop, nekodrop-airdrop, nekodrop-radio, nekodrop-radio-rtl, nekodrop-radio-rtw89, nekodrop-radio-mt, nekodrop-radio-mtk, awdld, nekodrop-service-rs, NekoDropService -ErrorAction SilentlyContinue) +
          @(Get-Process -ErrorAction SilentlyContinue | Where-Object {
              try { $byPath -and $_.Path -and $_.Path.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) } catch { $false } })
  # Processes started from elsewhere that name the folder on their command
  # line: airdrop-beacon.ps1's powershell.exe held airdrop\ open (#22).
  $ours += @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
      $byPath -and $_.ProcessId -ne $PID -and $_.CommandLine -and
      $_.CommandLine.IndexOf($root.TrimEnd(''), [StringComparison]::OrdinalIgnoreCase) -ge 0 } |
    ForEach-Object { Get-Process -Id $_.ProcessId -ErrorAction SilentlyContinue })
  $ours = @($ours | Sort-Object Id -Unique)
  $ours | Stop-Process -Force -ErrorAction SilentlyContinue
  $ours | ForEach-Object { try { $_.WaitForExit(10000) | Out-Null } catch { } }
  $ours
}
Step 'stop an earlier service' {
  $existingSvc = Get-Service $Service -ErrorAction SilentlyContinue
  if ($existingSvc) {
    if ($existingSvc.Status -eq 'Running') { $script:ServiceWasRunning = $true }
    Stop-Service $Service -Force -ErrorAction SilentlyContinue
    # Stop-Service returns before the process is gone; wait for it.
    $deadline = (Get-Date).AddSeconds(20)
    while ((Get-Service $Service).Status -ne 'Stopped' -and (Get-Date) -lt $deadline) { Start-Sleep -Milliseconds 300 }
  }
  Stop-FromTarget | Out-Null
}
if ("$Modules".Trim() -eq 'auto') {
  $auto = Get-AutoModules $Target
  $Modules = $auto.Spec
  "  modules: $($auto.Why)"
}
$moduleSet = Resolve-NekoModules $Modules
"  modules: $(if ($moduleSet.Chosen) { $moduleSet.Chosen -join ', ' } else { '(none)' })"
Step "copy to $Target" {
  New-Item -ItemType Directory -Force $Target | Out-Null
  if ((Get-Item -LiteralPath $Target -Force).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw "Refusing reparse point: $Target"
  }
  # Match Program Files permissions even for custom install paths (e.g. C:\nekodrop)
  # so non-admin users cannot replace binaries executed by NekoDropService (SYSTEM),
  # while keeping Users and AppContainer/Explorer read+execute access intact.
  & icacls.exe $Target /setowner "*S-1-5-32-544" | Out-Null
  & icacls.exe $Target /inheritance:r /grant:r "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F" "*S-1-5-32-545:(OI)(CI)RX" "*S-1-15-2-1:(OI)(CI)RX" "*S-1-15-2-2:(OI)(CI)RX" | Out-Null
  # Explorer and a radio with outstanding I/O can still hold the old image.
  # Rename it before copying; clean up the retired image when it is no longer held.
  Clear-NekoImageBackups $Target
  $shellDll = Join-Path $Target 'nekodrop-shell.dll'
  Get-NekoPayloadFiles $Target | Where-Object { $_.Extension -ieq '.exe' -or $_.FullName -ieq $shellDll } |
    ForEach-Object {
      if (Move-NekoImageIfLocked $_.FullName) { "    $($_.Name) was in use; moved the old file aside" }
    }
  # A file can stay locked a moment after its process exits (or a process may
  # have been started again meanwhile): retry, and say who holds it.
  for ($try = 1; ; $try++) {
    try {
      Copy-Item "$Source\*" $Target -Recurse -Force -Exclude @('install.ps1', 'tap-windows.exe', 'shell')
      break
    } catch {
      $held = Stop-FromTarget
      if ($try -ge 5) {
        $who = ($held | ForEach-Object { "$($_.ProcessName) ($($_.Id))" }) -join ', '
        throw "could not copy to $Target after $try tries: $($_.Exception.Message)" +
              $(if ($who) { " Still running from there: $who." } else { '' }) +
              ' Close nekodrop (tray icon -> Quit) and run the setup again.'
      }
      Start-Sleep -Seconds 2
    }
  }
  # Record which modules are on for the client (Modules.cs) and the plugin store.
  $modulesJson = [ordered]@{ modules = @($moduleSet.Chosen) } | ConvertTo-Json -Compress
  [IO.File]::WriteAllText((Join-Path $Target 'modules.json'), $modulesJson, (New-Object Text.UTF8Encoding $false))
  # shell\ in the stage holds signtool.exe and its side-by-side SDK DLLs (~5.6 MB)
  # used only while installing below; the client only needs nekodrop-shell.msix.
  $srcMsix = Join-Path $Source 'shell\nekodrop-shell.msix'
  $dstShell = Join-Path $Target 'shell'
  $sameRoot = [IO.Path]::GetFullPath($Source).TrimEnd('\') -ieq [IO.Path]::GetFullPath($Target).TrimEnd('\')
  if (Test-Path -LiteralPath $srcMsix) {
    New-Item -ItemType Directory -Force $dstShell | Out-Null
    if (-not $sameRoot) { Copy-Item -LiteralPath $srcMsix -Destination $dstShell -Force }
  }
  if (-not $sameRoot -and (Test-Path -LiteralPath $dstShell)) {
    # Upgrades from earlier versions: remove signtool.exe and its SDK DLLs left in $Target\shell\.
    Get-ChildItem -LiteralPath $dstShell -Force -ErrorAction SilentlyContinue |
      Where-Object { $_.Name -ine 'nekodrop-shell.msix' } |
      Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
  }
  # Upgrades from earlier versions: the kernel-driver route is gone and the package
  # no longer ships kdriver\; drop the copy an older install left behind.
  if (-not $sameRoot) {
    $kd = Join-Path $Target 'kdriver'
    if (Test-Path -LiteralPath $kd) {
      Remove-Item -LiteralPath $kd -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
  if (-not $sameRoot) { Clear-NekoLegacyPayload $Target }
  # Upgrades from the Python AirDrop engine (before nekodrop-airdrop.exe): its
  # scripts and the Bluetooth beacon script it started are left over.
  if ((Test-Path -LiteralPath (Join-Path $Source 'nekodrop-airdrop.exe')) -and
      -not (Test-Path -LiteralPath (Join-Path $Source 'airdrop'))) {
    $oldEngine = Join-Path $Target 'airdrop'
    if (Test-Path -LiteralPath $oldEngine) { Remove-Item -LiteralPath $oldEngine -Recurse -Force -ErrorAction SilentlyContinue }
    $oldScripts = Join-Path $Target 'scripts'
    Remove-Item -LiteralPath (Join-Path $oldScripts 'airdrop-beacon.ps1') -Force -ErrorAction SilentlyContinue
    if ((Test-Path -LiteralPath $oldScripts) -and -not (Get-ChildItem -LiteralPath $oldScripts -Force -ErrorAction SilentlyContinue)) {
      Remove-Item -LiteralPath $oldScripts -Force -ErrorAction SilentlyContinue
    }
  }
  # Upgrades from single-file builds: remove stale .NET self-extract caches left by earlier versions.
  foreach ($cache in 'C:\Windows\System32\config\systemprofile\AppData\Local\Temp\.net\NekoDropService',
                     'C:\Windows\Temp\.net\NekoDropService',
                     (Join-Path $env:TEMP '.net\nekodrop')) {
    if (Test-Path -LiteralPath $cache) {
      Remove-Item -LiteralPath $cache -Recurse -Force -ErrorAction SilentlyContinue
    }
  }
}

'Driver'
$driver = Join-Path $Target 'driver'
# The WinUSB package for the USB adapters. Optional in the stage: a PCI-only
# installer carries just the register proxy.
$winusbInf = Join-Path $driver 'nekodrop_winusb.inf'
$hasWinusb = Test-Path -LiteralPath $winusbInf
# A PC whose only supported card is the USB adapter cannot run without it.
if (-not $hasWinusb) {
  $usbPresent = [bool]@($pnpAll | Where-Object { "$($_.InstanceId)" -match '^USB\\VID_2357&PID_0150(?=&|\\|$)' }).Count
  $pciPresent = [bool]@($pnpAll | Where-Object { (Test-SupportedWifiCard $_) -and "$($_.InstanceId)" -match '^PCI\\' }).Count
  if ($usbPresent -and -not $pciPresent) {
    throw 'The TP-Link RTL8832CU USB adapter needs the WinUSB driver package (driver\nekodrop_winusb.inf), which this installer does not carry. Rebuild the installer with scripts\build-installer.ps1.'
  }
}
# signtool.exe with its output captured. Under $ErrorActionPreference = 'Stop',
# Windows PowerShell 5.1 turns a native program's stderr line into a terminating
# error when it is redirected (2>&1), so a verify that merely fails would abort
# the install (#73); here a failure is an exit code to look at.
function Invoke-SignTool([string]$Tool, [string[]]$Arguments) {
  $ErrorActionPreference = 'Continue'
  $output = @(& $Tool @Arguments 2>&1 | ForEach-Object { "$_" })
  [pscustomobject]@{ Exit = $LASTEXITCODE; Output = ($output -join ' ').Trim() }
}
Step 'sign the driver packages (register proxy, WinUSB) with a certificate made and trusted on this PC' {
  foreach ($store in $TrustStores) {
    Get-ChildItem "Cert:\LocalMachine\$store" | Where-Object { $_.Subject -eq $CertSubject } | Remove-Item
  }
  $cert = New-SelfSignedCertificate -Type CodeSigningCert -Subject $CertSubject `
            -CertStoreLocation Cert:\CurrentUser\My -KeyExportPolicy NonExportable `
            -HashAlgorithm SHA256 -NotAfter (Get-Date).AddYears(10)
  try {
    $public = Join-Path $driver 'nekodrop-signing.cer'
    Export-Certificate -Cert $cert -FilePath $public | Out-Null
    foreach ($store in $TrustStores) { Import-Certificate -FilePath $public -CertStoreLocation "Cert:\LocalMachine\$store" | Out-Null }
    # Run signtool from the stage folder so its SDK DLLs do not stay in $Target.
    $signtool = Join-Path $Source 'shell\signtool.exe'
    $driverFiles = @('winawdl_regproxy.cat', 'winawdl_regproxy.dll')
    # WinUSB ships no custom DLL, so only its catalog is signed.
    if ($hasWinusb) { $driverFiles += 'nekodrop_winusb.cat' }
    foreach ($file in $driverFiles) {
      $full = Join-Path $driver $file
      # Windows 11 25H2 (build 26200.9974+) makes Set-AuthenticodeSignature fail in
      # two ways although signtool.exe signs the same files cleanly (#73): it returns
      # UnknownError 0xC0000225 for the .cat, and for the .dll it throws ("hash
      # algorithm not supported") instead of returning. Both go to signtool.
      $primary = $null
      try {
        $r = Set-AuthenticodeSignature -FilePath $full -Certificate $cert -HashAlgorithm SHA256 -ErrorAction Stop
        if ($r.Status -ne 'Valid' -or $r.SignerCertificate.Thumbprint -ne $cert.Thumbprint) {
          $primary = "$($r.Status): $($r.StatusMessage)"
        }
      } catch {
        $primary = $_.Exception.Message
      }
      if ($null -eq $primary) { continue }
      if (-not (Test-Path -LiteralPath $signtool)) { throw "$file could not be signed: $primary" }
      "    Set-AuthenticodeSignature failed on $file ($primary); retrying with signtool.exe"
      # The failed cmdlet may have left the file half-written: sign the shipped copy.
      $original = Join-Path $Source "driver\$file"
      if ((Test-Path -LiteralPath $original) -and (Resolve-Path -LiteralPath $original).Path -ne (Resolve-Path -LiteralPath $full).Path) {
        Copy-Item -LiteralPath $original -Destination $full -Force
      }
      $st = Invoke-SignTool $signtool @('sign', '/fd', 'SHA256', '/s', 'My', '/sha1', $cert.Thumbprint, $full)
      $stExit = $st.Exit
      $v = Get-AuthenticodeSignature -FilePath $full
      $stVerified = $false
      if ($stExit -eq 0 -and $v.SignerCertificate.Thumbprint -eq $cert.Thumbprint) {
        if ($v.Status -eq 'Valid') {
          $stVerified = $true
        } else {
          if ((Invoke-SignTool $signtool @('verify', '/pa', '/q', $full)).Exit -eq 0) { $stVerified = $true }
        }
      }
      if ($stVerified) { "    $file signed with signtool.exe and verified"; continue }
      throw "$file could not be signed: Set-AuthenticodeSignature=$primary; signtool (exit $stExit, verify=$($v.Status)): $($st.Output)"
    }
    # For the log: the DLL and INF match the signed catalog (pnputil checks it too).
    if (Test-Path -LiteralPath $signtool) {
      $cat = Join-Path $driver 'winawdl_regproxy.cat'
      foreach ($file in 'winawdl_regproxy.dll', 'winawdl_regproxy.inf') {
        $check = Invoke-SignTool $signtool @('verify', '/pa', '/q', '/c', $cat, (Join-Path $driver $file))
        if ($check.Exit -ne 0) { "    note: signtool could not match $file to the catalog (exit $($check.Exit))" }
      }
      if ($hasWinusb) {
        $wcat = Join-Path $driver 'nekodrop_winusb.cat'
        $check = Invoke-SignTool $signtool @('verify', '/pa', '/q', '/c', $wcat, $winusbInf)
        if ($check.Exit -ne 0) { "    note: signtool could not match nekodrop_winusb.inf to the catalog (exit $($check.Exit))" }
      }
    }
    # The Explorer menu's sparse package (Windows 11 first level), same certificate.
    # Not fatal: the classic menu under "Show more options" works without it.
    $msix = Join-Path $Target 'shell\nekodrop-shell.msix'
    # An earlier registration was signed by the certificate just replaced: drop it,
    # each user's client registers the new one at its next start.
    Get-AppxPackage -AllUsers -Name nekodrop.shell -ErrorAction SilentlyContinue | Remove-AppxPackage -AllUsers -ErrorAction SilentlyContinue
    if ((Test-Path $msix) -and (Test-Path $signtool)) {
      & $signtool sign /q /fd SHA256 /s My /sha1 $cert.Thumbprint $msix
      if ($LASTEXITCODE -ne 0) { "    the Explorer menu package could not be signed ($LASTEXITCODE)" }
    }
  } finally {
    Remove-Item "Cert:\CurrentUser\My\$($cert.Thumbprint)" -DeleteKey
  }
}
Step 'add the driver packages to the store (binds nothing)' {
  $pnputil = if (-not [Environment]::Is64BitProcess -and (Test-Path "$env:WINDIR\sysnative\pnputil.exe")) {
    "$env:WINDIR\sysnative\pnputil.exe"
  } elseif (Test-Path "$env:WINDIR\System32\pnputil.exe") {
    "$env:WINDIR\System32\pnputil.exe"
  } else {
    'pnputil.exe'
  }
  & $pnputil /add-driver (Join-Path $driver 'winawdl_regproxy.inf') | Out-Null
  if ($LASTEXITCODE -ne 0) { throw "pnputil could not add the driver ($LASTEXITCODE)" }
  if ($hasWinusb) {
    & $pnputil /add-driver $winusbInf | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "pnputil could not add the WinUSB driver ($LASTEXITCODE)" }
  }
}

'Network'
Step "nekodrop's own TAP adapter (DHCP) for Wi-Fi beside AirDrop" {
  try { & "$Source\setup-tap.ps1" -TapSetup "$Source\tap-windows.exe" | Out-Host }
  catch { "    TAP adapter not ready ($($_.Exception.Message)); concurrent mode will fall back to on-demand" }
}
Step 'firewall: AirDrop (link-local), OPPO Share, LocalSend, Quick Share, Huawei and Xiaomi Share (local subnet)' {
  Get-NetFirewallRule -Group $FirewallGroup -ErrorAction SilentlyContinue | Remove-NetFirewallRule
  # Remove explicit Block rules for nekodrop's executables (commonly left behind
  # when a user clicks Cancel on a Windows Firewall prompt for python.exe; Block
  # always overrides Allow and breaks IPv6 mDNS loopback discovery, #277).
  try {
    $blocked = @(Get-NetFirewallApplicationFilter -ErrorAction SilentlyContinue |
      Where-Object { Test-NekoDropFirewallProgram $_.Program $Target } |
      ForEach-Object { $_ | Get-NetFirewallRule -ErrorAction SilentlyContinue } |
      Where-Object { "$($_.Action)" -eq 'Block' })
    if ($blocked.Count) {
      $blocked | Remove-NetFirewallRule -ErrorAction SilentlyContinue
      "    removed $($blocked.Count) conflicting Windows Firewall block rule(s) for nekodrop"
    }
  } catch { }
  $common = @{ Group = $FirewallGroup; Direction = 'Inbound'; Action = 'Allow'; Profile = 'Any'; RemoteAddress = 'fe80::/64' }
  # Three separated ranges so a 100-port Hyper-V/WinNAT excluded block (#30) cannot cover all of them.
  New-NetFirewallRule @common -DisplayName 'nekodrop AirDrop receiver' -Protocol TCP -LocalPort '8771-8779', '18771-18779', '28771-28779' | Out-Null
  New-NetFirewallRule @common -DisplayName 'nekodrop AirDrop discovery' -Protocol UDP -LocalPort 5353 | Out-Null
  foreach ($engineExe in (Join-Path $Target 'nekodrop-airdrop.exe')) {
    if (Test-Path -LiteralPath $engineExe) {
      New-NetFirewallRule -Group $FirewallGroup -DisplayName 'nekodrop AirDrop engine' -Direction Inbound -Action Allow -Profile Any -Program $engineExe -RemoteAddress 'fe80::/64', 'LocalSubnet' | Out-Null
    }
  }
  $lan = @{ Group = $FirewallGroup; Direction = 'Inbound'; Action = 'Allow'; Profile = 'Any'; RemoteAddress = 'LocalSubnet' }
  New-NetFirewallRule @lan -DisplayName 'nekodrop Android Share' -Protocol TCP -LocalPort '38771-38779' | Out-Null
  New-NetFirewallRule @lan -DisplayName 'nekodrop Android Share probe' -Protocol UDP -LocalPort '38772-38780' | Out-Null
  # LocalSend (protocol v2): HTTPS server and multicast discovery on 53317.
  New-NetFirewallRule @lan -DisplayName 'nekodrop LocalSend' -Protocol TCP -LocalPort 53317 | Out-Null
  New-NetFirewallRule @lan -DisplayName 'nekodrop LocalSend discovery' -Protocol UDP -LocalPort 53317 | Out-Null
  # Quick Share stays opt-in in the UI; the worker binds only a local IPv4 interface.
  New-NetFirewallRule @lan -DisplayName 'nekodrop Quick Share' -Protocol TCP -LocalPort 53318 | Out-Null
  New-NetFirewallRule @lan -DisplayName 'nekodrop Quick Share discovery' -Protocol UDP -LocalPort 5353 | Out-Null
  # Huawei Share (experimental, opt-in): CoAP discovery and the worker's receive ports.
  New-NetFirewallRule @lan -DisplayName 'nekodrop Huawei Share' -Protocol TCP -LocalPort '38790-38819' | Out-Null
  New-NetFirewallRule @lan -DisplayName 'nekodrop Huawei Share discovery' -Protocol UDP -LocalPort 5684 | Out-Null
  # Xiaomi Share / ShareMe (experimental, opt-in): QR-paired TCP control and file host.
  New-NetFirewallRule @lan -DisplayName 'nekodrop Xiaomi Share' -Protocol TCP -LocalPort '38181-38200' | Out-Null
  # HyperOS phones connect back to a UDP and a TCP port that the worker picks for each transfer (#487).
  $xiaomiExe = Join-Path $Target 'nekodrop-xiaomi.exe'
  if (Test-Path -LiteralPath $xiaomiExe) {
    New-NetFirewallRule @lan -DisplayName 'nekodrop Xiaomi HyperOS receiver' -Program $xiaomiExe | Out-Null
  }
}

'Service'
Step 'install NekoDropService (LocalSystem) and start it if enabled' {
  $exe = Join-Path $Target 'nekodrop-service-rs.exe'
  if (-not (Test-Path -LiteralPath $exe -PathType Leaf)) { throw "Rust service missing: $exe" }
  if (-not (Get-Service $Service -ErrorAction SilentlyContinue)) {
    New-Service -Name $Service -BinaryPathName "`"$exe`"" -DisplayName 'nekodrop AirDrop' `
      -Description 'AirDrop on the built-in Wi-Fi card: owns the card while AirDrop is on.' -StartupType Automatic | Out-Null
    sc.exe failure $Service reset= 86400 actions= restart/5000/restart/30000/""/0 | Out-Null
  } else {
    # Start-Service does not update the BinaryPathName of an existing service:
    # reinstalling into another folder would keep starting the old copy.
    # Pass one Windows command line so PowerShell 5.1 preserves the literal
    # quotes that SCM needs around an executable path containing spaces.
    $arguments = 'config {0} binPath= "\"{1}\""' -f $Service, $exe
    $config = Start-Process -FilePath "$env:SystemRoot\System32\sc.exe" -ArgumentList $arguments -WindowStyle Hidden -Wait -PassThru
    if ($config.ExitCode -ne 0) { throw "sc.exe config $Service binPath exited $($config.ExitCode)" }
  }
  # The Wi-Fi recovery script disables this service to keep Windows in control.
  $serviceDisabled = (Get-Service -Name $Service -ErrorAction Stop).StartType -eq 'Disabled'
  if (-not $serviceDisabled) {
    try { Start-Service $Service -ErrorAction Stop }
    catch {
      # It may have been disabled after Get-Service. Suppress only ERROR_SERVICE_DISABLED.
      $cause = $_.Exception
      while ($cause -and $cause -isnot [System.ComponentModel.Win32Exception]) {
        $cause = $cause.InnerException
      }
      if (-not $cause -or $cause.NativeErrorCode -ne 1058) { throw }
      $serviceDisabled = $true
    }
  }
  if ($serviceDisabled) {
    Write-Warning 'NekoDropService is disabled. To use AirDrop again, set nekodrop AirDrop to Automatic and start it in Windows Services.'
  }
}
if ($DryRun) { 'Dry run: nothing was changed.' } else { 'nekodrop is installed.'; Stop-Transcript | Out-Null }
exit 0
