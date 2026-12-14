<p align="center">
  <img src="../../app/assets/nekodrop.png" width="128" alt="nekodrop">
</p>

<h1 align="center">nekodrop</h1>

<p align="center">
  <b>Native AirDrop on Windows using your built-in Wi-Fi card while staying online —<br>plus OPPO Share, Xiaomi Share, Google Quick Share, Huawei Share, LocalSend, and rule-based cross-ecosystem relay.</b><br>
  No USB dongle, no disabling Secure Boot, no Linux VM, and no Mac required.
</p>

<p align="center">
  <a href="../../README.md">简体中文</a> · <a href="README.zh-Hant.md">繁體中文</a> · <b>English</b> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <a href="README.fr.md">Français</a> · <a href="README.es.md">Español</a> · <a href="README.ru.md">Русский</a> · <a href="README.uk.md">Українська</a>
</p>

<p align="center">
  <a href="https://nekodrop.studiozhe.com/en/">Website</a> · <a href="../../../../releases/latest">Download</a> · <a href="../ARCHITECTURE.md">Architecture</a> · <a href="../COMPATIBILITY.md">Card compatibility</a> · <a href="#adapt-your-wi-fi-card">Adapt your Wi-Fi card</a> · <a href="../SPONSOR.md">Hardware Subsidy</a> · <a href="../../CHANGELOG.md">Changelog</a>
</p>

<p align="center">
  <a href="#community"><img alt="QQ Group 1137780084" src="https://img.shields.io/badge/QQ%20Group-1137780084-12b7f5?logo=qq&logoColor=white"></a>
  <img alt="platform" src="https://img.shields.io/badge/platform-Windows%2010%20%7C%2011%20x64-0078d4">
  <img alt="speed" src="../badges/speed.svg">
  <img alt="protocols" src="../badges/protocols.svg">
  <img alt="card" src="../badges/card.svg">
  <img alt="license" src="https://img.shields.io/badge/license-GPL--2.0-blue">
  <a href="#sponsor"><img alt="Sponsor" src="https://img.shields.io/badge/Sponsor-Buy%20Me%20a%20Coffee%20%7C%20Afdian-946ce6"></a>
</p>

<p align="center">
  <a href="https://trendshift.io/repositories/374013?utm_source=trendshift-badge&amp;utm_medium=badge&amp;utm_campaign=badge-trendshift-374013" target="_blank" rel="noopener noreferrer">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://trendshift.io/api/badge/trendshift/repositories/374013/weekly?language=C%23&amp;theme=dark"/>
      <img src="https://trendshift.io/api/badge/trendshift/repositories/374013/weekly?language=C%23" alt="zheznanohana%2Fnekodrop | Trendshift Weekly" width="250" height="55"/>
    </picture>
  </a>
</p>

<p align="center">
  <a href="https://trendshift.io/repositories/374013?utm_source=trendshift-badge&amp;utm_medium=badge&amp;utm_campaign=badge-trendshift-374013" target="_blank" rel="noopener noreferrer">
    <picture>
      <source media="(prefers-color-scheme: dark)" srcset="https://trendshift.io/api/badge/trendshift/repositories/374013/daily?language=C%23&amp;theme=dark"/>
      <img src="https://trendshift.io/api/badge/trendshift/repositories/374013/daily?language=C%23" alt="zheznanohana%2Fnekodrop | Trendshift" width="250" height="55"/>
    </picture>
  </a>
</p>

> [!CAUTION]
> **Malware / Trojan Warning**: The **ONLY** official download sources for NekoDrop are this repository's [GitHub Releases](https://github.com/zheznanohana/nekodrop/releases) and the official website **[nekodrop.studiozhe.com](https://nekodrop.studiozhe.com/en/)** — there are **NO other official websites or third-party mirrors**. **`neko-drop.com` is a malicious fake site distributing malware/trojans** (its 67 MB `NekoDrop.v0.1.1.zip` is a tampered payload that tricks users into bypassing SmartScreen and granting Administrator privileges) — **DO NOT download or run anything from it!**

<p align="center">
  <img src="../demo.gif" width="760" alt="Real hardware demo: iPhone and Windows 11 exchanging native AirDrop over the built-in Intel AX201 while Wi-Fi stays online">
  <br>
  <sub>Real hardware: stock iPhone (no app installed) ↔ Windows 11 with a built-in Intel AX201, Wi-Fi online throughout.</sub>
</p>

## One App, Six Sharing Protocols

| Ecosystem / Protocol | Peer Devices | Zero-App on Peer? | Notes |
|---|---|---|---|
| **Apple AirDrop** (native AWDL) | iPhone · iPad · Mac | ✅ Native | Appears directly in Apple's AirDrop sheet; up to **74.6 MB/s**; supports **Contacts Only** (Apple ID sign-in or Mac cert import) and iOS / iPadOS 26.x |
| **OPPO Share** (experimental) | OPPO · OnePlus · realme | ✅ Native | BLE radar discovery & fast bidirectional LAN transfers on the same Wi-Fi, plus a privacy-redacted BLE diagnostic scanner (opt-in) |
| **Xiaomi Share** (HyperOS / MIUI, experimental) | Xiaomi, Redmi, HyperOS / MIUI | ✅ Built in | Sign in to a Xiaomi account in NekoDrop once by QR. NekoDrop then uses native Lyra / mDNS for both PC → phone and phone → PC on the same LAN, with no per-transfer QR, ADB or Xiaomi PC Manager. Tested on hardware: PC → phone with Xiaomi 12S Ultra and 17 Pro Max; phone → PC with Xiaomi 12S Ultra and 17 Pro Max. QR receive remains as a fallback for legacy devices |
| **Google Quick Share** (experimental) | Pixel · Samsung · other Android phones with built-in Quick Share | ✅ Native | Bidirectional on the same LAN; verify the code on both devices before accepting. Set the phone's visibility to Everyone; no Wi-Fi Direct or contacts mode yet (opt-in; report your phone in [#128](../../../../issues/128)) |
| **Huawei Share** (experimental) | Huawei · HarmonyOS phones and tablets | ✅ Native | Bidirectional on the same LAN; set the phone to Everyone for the first transfer. Built on [anDrop](https://github.com/TakeruF/androp)'s Huawei Share implementation (GPL-3.0); not yet tested with a Huawei device on Windows (opt-in) |
| **LocalSend** (v2, experimental) | Android · iOS · macOS · Windows · Linux | LocalSend app on peer | Universal LAN fallback with mutual TLS client certificates, sharing the same radar and send UI as AirDrop (opt-in) |
| **Rule-Based Cross-Ecosystem Relay** (with flow diagram) | Any pair of AirDrop ⇄ OPPO Share ⇄ LocalSend | — | Turn your Windows PC into a local zero-config bridge: define one-way or two-way per-device rules; only matching sources are auto-accepted and relayed (Quick Share and Huawei Share are not part of relay rules yet) |

## Highlights

- **Up to 74.6 MB/s:** the native Rust AirDrop engine in v3 moved the same 846 MB file at 74.6 MB/s, about 30% faster than the old engine; on an Intel AX201, 53 MB/s both ways and 846 MB transferred in ~16 s with 0 drops on an Intel AX201, reliable back-to-back sends, and no idle BLE interference knocking unlocked iPhones off Wi-Fi ([benchmarks](#speed)).
- **Stay online while using AirDrop:** Intel and MediaTek (MT7902 / MT7925 / MT7922) run **Concurrent mode** (Wi-Fi + AirDrop on one card); keeps your original Windows Wi-Fi MAC address by default (preserving DHCP leases and MAC filters) and gracefully returns the card to Windows on unsupported router encryption (such as WPA/TKIP mixed mode).
- **Pure user-mode, zero kernel drivers:** Powered by a UMDF register-proxy driver and 5 user-mode radio backends (Intel / MediaTek / Realtek). **No disabling Secure Boot, no Windows Test Signing mode**, and one-click rollback to stock Windows Wi-Fi.
- **Native Windows UX:** AirDrop-style radar view, Windows 11 first-level Explorer right-click (**Send with nekodrop**), a drop window at the screen edge for sending dragged files, links or web images to one or several devices, Ctrl+V to paste files / screenshots / text to send, default send devices, Windows Share sheet integration, rich toast preview with one-click clipboard copy, clear unsupported file/folder warning cards ([supported file types](../FILE-TYPES.md)), and one-click clear staged files.
- **Experimental high-throughput switches (opt-in):** Intel Concurrent mode offers optional **Wi-Fi 6 (HE)** station connectivity and **Data-plane acceleration** (64-slot host STA RX Block Ack reordering + dual async TAP writers, measured 156–200 Mbps multi-connection).
- **Install and forget:** Single installer, built-in auto-updater (Stable / Preview channels, with optional GitHub mirrors and SHA-256 checks), automatic service recovery, and all experimental features kept strictly opt-in.

## Current architecture

[![nekodrop current architecture: a C# client, six Rust protocol engines, a Rust system service, and five user-mode radio backends](../architecture.svg)](../ARCHITECTURE.md)

[Architecture overview](../ARCHITECTURE.md) · [How it works](../HOW-IT-WORKS.md)

## Speed

**v3 native AirDrop engine** (`v3.0.0+`): the same 846 MB file to the same iPhone went from 57.3 MB/s on the old engine to **74.6 MB/s**, about 30% faster (another run: 68.8 MB/s).

Measured on Intel AX201, Windows 11, `v2.2.9+` with High-throughput mode (HE80 + MTU 1500):

| Direction | Speed | Test |
|---|---|---|
| PC → iPhone | **53.00 MB/s** (50.55 MiB/s) | 846 MB in 15.97 s, 99.85% Block Ack, 0 drops |
| iPhone → PC | **53.28 MB/s** net (50.81 MiB/s) · 49.66 MB/s end-to-end | 846 MB in 15.84 s net / 17.00 s total, 0 drops |

Intel AX211 (`v2.4.1+`, after the AX210-family A-MPDU fix): PC → iPhone **about 20–58 MB/s** in community tests (previously 0.3–4 MB/s; see [#133](../../../../pull/133)).

Other verified numbers: Realtek RTL8852CE ~**24.5 MB/s** (on demand); MediaTek MT7902 ~**15 MB/s** RX with bidirectional A-MPDU; Intel Concurrent Wi-Fi multi-connection download **156–200 Mbps** with Data-plane acceleration enabled. How we measure: [docs/TESTING.md](../TESTING.md).

## Supported Wi-Fi Cards

Uses your laptop or desktop's built-in PCIe / CNVi Wi-Fi card — no external USB adapter needed. Cards are ranked into five support tiers based on real-hardware verification and measured throughput:

| Tier | Criteria |
|---|---|
| <img src="../badges/tier-diamond.png" alt="Diamond" height="24"> | Concurrent Wi-Fi + stable two-way AirDrop with measured throughput **≥ 20 MB/s in both directions** (with benchmark records) |
| <img src="../badges/tier-platinum.png" alt="Platinum" height="24"> | Concurrent Wi-Fi + stable two-way AirDrop and clean Wi-Fi hand-back to Windows |
| <img src="../badges/tier-gold.png" alt="Gold" height="24"> | Stable two-way AirDrop in On-demand mode and clean Wi-Fi hand-back to Windows |
| <img src="../badges/tier-silver.png" alt="Silver" height="24"> | Two-way AirDrop verified on real hardware, but with notable known caveats or single-machine initial testing only |
| <img src="../badges/tier-bronze.png" alt="Bronze" height="24"> | Built-in driver compiles, or firmware / DMA bring-up verified, but end-to-end AirDrop with Apple devices is not yet tested |
| <img src="../badges/tier-unsupported.png" alt="Unsupported" height="24"> | No upstream firmware or open user-mode driver path |

| Vendor | Backend | Cards | Modes | Tier |
|---|---|---|---|---|
| **Intel** | `iwxradio` | AX201 (standard Qu/QuZ CNVi, e.g. `43F0`) · AX211 (standard) | Concurrent Wi-Fi / On demand | <img src="../badges/tier-diamond.png" alt="Diamond" height="24"> |
| **Intel** | `iwxradio` | AX200 · AX210 · AX203 (Arrow Lake) · AX411 / Killer AX1690 · 9560 · 9462 | Concurrent Wi-Fi / On demand | <img src="../badges/tier-platinum.png" alt="Platinum" height="24"> |
| **Intel** | `iwxradio` | Rare AX201 SoF/HR2 variant ([notes](../AX201-SOF.md), `7AF0` + `SUBSYS_00748086`) | Concurrent Wi-Fi / On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Uses 20 MHz on ch 149 automatically</sub> |
| **Intel** | `iwxradio` | AX211 (Meteor Lake CNVi, `8086:7E40`, Ma) | Concurrent Wi-Fi / On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Single-card test, slow off ch 149</sub> |
| **Intel** | `iwxradio` | BE201 (Wi-Fi 7, CNVi, `8086:A840`) | Concurrent (experimental) / On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Concurrent RX stalls, FW reboot on rejoin</sub> |
| **Intel** | `iwxradio` | BE200 (Wi-Fi 7, MLD, `8086:272B`) | Concurrent (experimental) / On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Cross-channel Concurrent receive peaks at 25.8 MB/s with Wi-Fi up; sending ~2.5 MB/s</sub> |
| **Intel** | `iwxradio` | AX211 (Panther Lake, Sc CNVi, `8086:E440` subsystem `0094`, GF radio) | Concurrent / On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Both ways on one machine; no speed record yet</sub> |
| **Intel** | `iwxradio` | BE211 (Wi-Fi 7, Panther Lake, Sc CNVi, `8086:E440`, WH radio) | Concurrent (experimental) / On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Sending peaks at 24.6 MB/s, 18+ MB/s sustained; receiving 23.8 MB/s</sub> |
| **MediaTek / AMD** | `mtradio` | MT7925 / AMD RZ717 | 5 GHz Concurrent Wi-Fi / On demand | <img src="../badges/tier-diamond.png" alt="Diamond" height="24"> |
| **MediaTek / AMD** | `mtradio` | MT7902 | 5 GHz Concurrent Wi-Fi / On demand | <img src="../badges/tier-platinum.png" alt="Platinum" height="24"> |
| **MediaTek / AMD** | `mtradio` | MT7927 / AMD RZ738 (`14C3:7927` / `6639` / `0738`, Wi-Fi 7) | On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Experimental, single-card test</sub> |
| **MediaTek / AMD** | `mtkradio` | MT7922 / AMD RZ616 | 5 GHz Concurrent Wi-Fi / On demand | <img src="../badges/tier-diamond.png" alt="Diamond" height="24"> |
| **MediaTek / AMD** | `mtkradio` | MT7921 / AMD RZ608 | On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Works both ways; sends at ~0.5 MB/s</sub> |
| **MediaTek** | `mtkradio` | MT7920 (`14C3:7920`) | On-Demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Experimental; two-way on one PC</sub> |
| **Realtek** | `devourer` | RTL8852CE | On demand | <img src="../badges/tier-gold.png" alt="Gold" height="24"> |
| **Realtek** | `rtw89radio` | [RTL8922AE (`10EC:8922`, Wi-Fi 7)](../RTL8922AE.md) | On demand only | <img src="../badges/tier-gold.png" alt="Gold" height="24"><br><sub>Measured 22–33 MB/s</sub> |
| **Realtek** | `devourer` | RTL8852BE (`10EC:B852` / `B85B`) | On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>One PC tested, 32–40 MB/s both ways</sub> |
| **Realtek** | `devourer` | RTL8852AE (`10EC:8852` / `A85A`) | On demand only | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>Experimental, single-PC verified: 35.8 MB/s send, 24.1 MB/s peak recv</sub> |
| **Realtek** | `devourer` | RTL8822CE (`10EC:C822`) | On demand | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>One PC tested both ways; no frame aggregation yet</sub> |
| **Realtek** | `devourer` | RTL8832CU (USB, `2357:0150`, C8852C die) | On demand only (WinUSB takeover, offline while active) | <img src="../badges/tier-silver.png" alt="Silver" height="24"><br><sub>🧪 Experimental, two-way tested</sub> |
| Other | — | Qualcomm, Broadcom, Intel BE211 on Lunar Lake (`8086:A840`), legacy Intel 9260 / 9560 (8th–9th gen), other USB adapters | — | <img src="../badges/tier-unsupported.png" alt="Unsupported" height="24"> |

> **USB adapters (experimental):** the Realtek RTL8832CU (USB, `2357:0150`) is driven by `nekodrop-radio-rtl.exe --usb 2357:0150` after a WinUSB binding. On-demand only: binding and takeover need administrator rights, the card is offline while AirDrop has it, and it is handed back to the Realtek / TP-Link driver afterwards. Two-way AirDrop is tested with an iPhone (PC→iPhone ~2.5 MB/s, iPhone→PC ~11 MB/s), so the tier is a provisional Silver; it becomes Gold once TX is stable and Wi-Fi hand-back works. Other USB adapters still need a port.

> **Promotion & demotion:** Any card advances tiers (Bronze → Silver → Gold → Platinum → Diamond) once verified with real-hardware diagnostic reports and throughput measurements meeting that tier's criteria; cards with serious unmaintained regressions may be demoted.
> Unlisted cards are not supported for AWDL. Full PCI IDs, firmware, and porting guide: **[Card compatibility](../COMPATIBILITY.md)** · **[Card status & porting a new card](../CARDS.md)**.

## Adapt your Wi-Fi card

If your adapter is missing from the compatibility list, use the repository's [**`add-wifi-card` skill**](../../.agents/skills/add-wifi-card/SKILL.md), or hand the job to the open-source [**`wifi-card-adapter` agent**](../../.claude/agents/wifi-card-adapter.md).

- The **skill** is the method: identify the chip and board revision, decide whether an existing backend can drive it or what must be ported, then build and test both directions of AirDrop and Windows Wi-Fi recovery. It works in stages: bring-up (On-Demand) → throughput (Block Ack / A-MPDU, and [how to tell an air-limited link from a supply-limited one](../../.agents/skills/add-wifi-card/references/throughput.md)) → Concurrent mode → sleep, scan, stop and hand-back reliability. It includes [a workflow for testing remotely with the card's owner](../../.agents/skills/add-wifi-card/references/field-testing.md).
- The **agent** runs that skill end to end: it reads the hardware ID or issue, assesses before editing, runs the offline checks, and ends with a summary of the change and a test script for the card's owner. It never installs drivers or starts a radio on your PC unless you ask and confirm that it is the test machine.

1. Clone the source and open the `nekodrop` repository root in your coding assistant. The skill comes with the checkout and needs no separate installation.

   ```powershell
   git clone https://github.com/zheznanohana/nekodrop.git
   cd nekodrop
   ```

2. Copy the first full hardware ID from **Device Manager → Network adapters → card properties → Details → Hardware Ids** and note your Windows version. You can also collect this information with the [diagnostic report](../SUPPORT.md#reporting-a-problem-the-diagnostic-report).
3. In Claude Code, say "use wifi-card-adapter to adapt my card" to hand it to the agent, or run `/add-wifi-card` to go step by step; in Codex, run `$add-wifi-card`. For other assistants, point them to [`.agents/skills/add-wifi-card/SKILL.md`](../../.agents/skills/add-wifi-card/SKILL.md). You can also follow the guide manually.
4. Rather not do it yourself? Open a [**New Wi-Fi card** issue](../../../../issues/new?template=new_card.yml) with the hardware ID and a diagnostic report, and say whether you can test builds.

> Use `add-wifi-card` to assess and adapt my Wi-Fi card. Its hardware ID is `<full hardware ID>` and my Windows version and build are `<version and build>`. First check whether an existing backend applies, with two-way AirDrop in On-Demand mode as the initial goal.

Support depends on testing the target card on Windows. A different chip, bus or firmware interface may need a separate port. If you plan to purchase an adapter to port and test it for the community, see the **[Hardware Subsidy Program & Transparency Log](../SPONSOR.md)** to apply for a hardware subsidy.

## Install & Restore

> [!WARNING]
> **Disclaimer:** Installing or using nekodrop replaces or takes over your Wi-Fi card driver and system networking components, which carries a risk of Wi-Fi issues, driver conflicts, or other system problems. **It is strongly recommended to create a Windows System Restore Point before installing or upgrading** (Start menu → "Create a restore point" → enable protection for your system drive → "Create") and back up important data. This software is provided "as is", without warranty of any kind; you use it at your own risk.

1. Requirements: **Windows 10 2004+ / Windows 11 x64**, a supported Wi-Fi card, Bluetooth enabled.
2. Download `nekodrop-<version>-setup.exe` from **[Releases](../../../../releases/latest)** or the official website **[nekodrop.studiozhe.com](https://nekodrop.studiozhe.com/en/)** and run it. *(Release installers are currently unsigned; if Windows SmartScreen prompts, click **More info → Run anyway**. See the [privacy notice](../PRIVACY.md) for full network transparency.)*
3. Click the purple cat in the tray and turn on **Allow receiving**. On your iPhone, set AirDrop to **Everyone for 10 Minutes** (or sign in with Apple ID for **Contacts Only**).
4. To enable **OPPO Share**, **Xiaomi Share**, **Quick Share**, **Huawei Share**, **LocalSend**, or **Relay rules**, open **Settings → Sharing & relay**. (From preview 2.7.4 a new install has only AirDrop: turn the module on in **Settings → Plugins** first; updates keep everything you had.)

**Something broke?** Start menu → **nekodrop - restore Windows Wi-Fi** returns your Wi-Fi card to Windows immediately. More: [Troubleshooting](../SUPPORT.md).

## Screenshots

<table>
  <tr>
    <td align="center"><img src="../screenshots/main-radar.png" width="260" alt="Main window: radar"><br><sub>Nearby devices on a radar</sub></td>
    <td align="center"><img src="../screenshots/send.png" width="230" alt="Send window"><br><sub>Right-click → Send with nekodrop</sub></td>
    <td align="center"><img src="../screenshots/wifi.png" width="240" alt="Wi-Fi window"><br><sub>nekodrop's own Wi-Fi</sub></td>
  </tr>
</table>

More screenshots and every feature: [Using nekodrop](../USAGE.md).

## Documentation

| Document | Contents |
|---|---|
| [Using nekodrop](../USAGE.md) | Features, install details, modes, Wi-Fi security, Contacts Only, OPPO Share / LocalSend / Relay, updates, uninstall |
| [Troubleshooting](../SUPPORT.md) | Common issues, one-click restore, generating a redacted diagnostic report |
| [Card compatibility](../COMPATIBILITY.md) · [Card status](../CARDS.md) | Full PCI IDs, firmware, per-card notes, and how to port a new card |
| [Supported file types](../FILE-TYPES.md) | File/folder send rules and limitations |
| [Architecture overview](../ARCHITECTURE.md) · [How it works](../HOW-IT-WORKS.md) | Rust architecture, internals, project status, building from source |
| [Credits](../CREDITS.md) | Contributors, upstream code sources, licenses |
| [Hardware Subsidy Program & Transparency Log](../SPONSOR.md) | Wi-Fi card subsidy rules, application workflow, and public income/payout log |
| [Module guide](../MODULE-GUIDE.md) · [Module reference](../PLUGINS.md) | Writing a module, permissions and settings, getting into the plugin store |
| [Privacy](../PRIVACY.md) | Where nekodrop connects and what it sends |
| [Changelog](../../CHANGELOG.md) | Full Stable & Preview release history |

## Community

Join the nekodrop QQ group to chat and share hardware test logs: **1137780084**

<p>
  <img src="../community/qq-group.jpg" width="240" alt="nekodrop QQ group QR code, group number 1137780084">
</p>

Community link: [LINUX DO](https://linux.do/).

## Contributors

[@ZyphrZero](https://github.com/ZyphrZero) tested AirDrop in both directions, channel widths, and Wi-Fi modes on the [AX201 SoF/HR2 variant](../AX201-SOF.md).

Thanks to [@BaiBaiAi](https://github.com/BaiBaiAi), [@XXD051030](https://github.com/XXD051030), [@GGBond-cer](https://github.com/GGBond-cer), [@DaiJiequn](https://github.com/DaiJiequn), [@sh17632](https://github.com/sh17632), [@YiHoooong](https://github.com/YiHoooong), [@Yanlyn](https://github.com/Yanlyn), [@lincoo2019](https://github.com/lincoo2019), [@CarzyBilly](https://github.com/CarzyBilly), [@Aobing-code](https://github.com/Aobing-code), [@Futaoj](https://github.com/Futaoj), [@Benson5650](https://github.com/Benson5650), [@FaithAluten](https://github.com/FaithAluten), [@CaoLiang114](https://github.com/CaoLiang114), [@LiGonghao3](https://github.com/LiGonghao3), [@Zhanyuanium](https://github.com/Zhanyuanium), [@fysdm](https://github.com/fysdm), [@xiaohei2333](https://github.com/xiaohei2333), [@dddd-zdf](https://github.com/dddd-zdf), [@xiaoyueRX](https://github.com/xiaoyueRX), [@GUOLTAI](https://github.com/GUOLTAI), [@leod86](https://github.com/leod86), [@jebhi](https://github.com/jebhi), and everyone who sent logs and hardware feedback. See [Credits](../CREDITS.md#contributors).

UI translations (Traditional Chinese, Japanese, Korean, French, Spanish, Russian, Ukrainian) live on [Crowdin](https://crowdin.com/project/nekodrop). New strings are first filled in by AI and left unapproved; native speakers are welcome to review and improve them right in the browser.

Bug reports with a [diagnostic report](../SUPPORT.md#reporting-a-problem-the-diagnostic-report) are welcome in [Issues](../../../../issues).

## Sponsor

Donations are dedicated primarily to subsidizing Wi-Fi card purchases for community contributors adapting and testing new adapters on real hardware. Rules and all income/payout records are published in the **[Hardware Subsidy Program & Transparency Log](../SPONSOR.md)**.

<a href="https://buymeacoffee.com/nanohana"><img alt="Buy Me a Coffee" src="https://img.shields.io/badge/Buy%20Me%20a%20Coffee-nanohana-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=black"></a>
<a href="https://afdian.com/a/nanohana"><img alt="Afdian" src="https://img.shields.io/badge/Afdian-nanohana-946ce6?style=for-the-badge"></a>

## License

**GPL-2.0** ([LICENSE](../../LICENSE)); bundled third-party components keep their own licenses ([details](../CREDITS.md#license)).

### Disclaimer

- **Independent Project & Trademarks**: nekodrop is an independent open-source project and is not affiliated with, sponsored by, or endorsed by Apple, Microsoft, Google, Huawei, Xiaomi, OPPO, vivo, Honor, Intel, MediaTek, Realtek, or any other device or chipset vendor. AirDrop, iPhone, iPad, and Mac are trademarks of Apple Inc.; Windows is a trademark of Microsoft Corporation; Intel is a trademark of Intel Corporation; Quick Share, Huawei Share, Xiaomi Share, LocalSend, and all other names belong to their respective owners and are used strictly for descriptive compatibility purposes.
- **Interoperability & Compliance**: This project is built solely from publicly available open-source drivers, public protocol documentation, and interoperability research, and contains no confidential or NDA-restricted vendor source code or internal documentation. Users are responsible for complying with all applicable local radio-frequency, cybersecurity, and legal regulations.
- **Optional Accounts, Plugins & Distribution**: Optional sign-in features (such as Contacts Only) are strictly opt-in and communicate directly from your local machine to the respective official services; this project does not collect, store, or relay user credentials or transferred files. Third-party plugins, themes, and any binaries distributed outside this repository's official [GitHub Releases](https://github.com/zheznanohana/nekodrop/releases) or official website [nekodrop.studiozhe.com](https://nekodrop.studiozhe.com/en/) are solely the responsibility of their respective publishers and are unaffiliated with this project.
- **No Warranty**: nekodrop temporarily takes over your Wi-Fi adapter via a user-mode proxy while running. It is experimental software provided "AS IS" under GPL-2.0 without warranty of any kind, express or implied. You assume all risks of network disruption, system instability, data loss, or compatibility issues arising from its use.

## Star History

<a href="https://star-history.com/#zheznanohana/nekodrop&Date">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/svg?repos=zheznanohana/nekodrop&type=Date&theme=dark" />
    <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/svg?repos=zheznanohana/nekodrop&type=Date" />
    <img alt="Star History Chart" src="https://api.star-history.com/svg?repos=zheznanohana/nekodrop&type=Date" />
  </picture>
</a>
