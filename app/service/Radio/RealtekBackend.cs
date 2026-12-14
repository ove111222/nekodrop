// SPDX-License-Identifier: GPL-2.0-only
namespace NekoDrop.Service;

/// <summary>
/// Realtek: monitor and inject only (no station, so CardCatalog runs these
/// cards on demand). Grammar: channel, width, --usb for the USB adapter, and
/// --country for chips that take it.
/// </summary>
public sealed class RealtekBackend : IVendorBackend
{
    public RadioVendor Vendor => RadioVendor.Realtek;
    public string VendorId => "10EC";
    /// <summary>TP-Link sells the RTL8832CU (C8852C die) under its own USB VID.</summary>
    public IReadOnlyList<string> UsbVendorIds { get; } = ["2357"];
    public IReadOnlyList<IChipModule> Chips { get; } = [new Rtl8852Chip(), new Rtl8852UsbChip(), new Rtw89Chip()];

    public IReadOnlyList<string> BuildArgs(IChipModule chip, RadioStart s)
    {
        var args = new List<string> { s.Channel.ToString(), "--width", s.Width.ToString() };
        args.AddRange(chip.ChipArgs(s));
        return args;
    }
}

/// <summary>RTL8852CE / RTL8822CE / RTL8852BE / RTL8852AE: winawdl 的 devourer 无线电后端（nekodrop-radio-rtl.exe）。</summary>
public sealed class Rtl8852Chip : IChipModule
{
    public ChipKind Kind => ChipKind.Rtl8852;
    public RadioVendor Vendor => RadioVendor.Realtek;
    public string ExeName => "nekodrop-radio-rtl.exe";
    // winawdl_radio exits once awdld drops the pipe, after StopRxLoop() and HAXI DMA quiesce.
    public ChipTraits Traits { get; } = new() { Stop = RadioStop.ExitsOnPipeClose };
    /// <summary>Only awdld's side of the high-throughput mode reaches this card.</summary>
    public RadioOptions Supported(AdapterProfile profile) => RadioOptions.HighThroughput;
}

/// <summary>RTL8832CU (USB, C8852C die): the same devourer radio, opening the adapter over WinUSB.</summary>
public sealed class Rtl8852UsbChip : IChipModule
{
    public ChipKind Kind => ChipKind.Rtl8852Usb;
    public RadioVendor Vendor => RadioVendor.Realtek;
    public string ExeName => "nekodrop-radio-rtl.exe";
    // winawdl_radio exits once awdld drops the pipe, after StopRxLoop() and the TX URB quiesce.
    public ChipTraits Traits { get; } = new() { Stop = RadioStop.ExitsOnPipeClose };
    /// <summary>Only awdld's side of the high-throughput mode reaches this card.</summary>
    public RadioOptions Supported(AdapterProfile profile) => RadioOptions.HighThroughput;
    /// <summary>USB has no register BAR: the radio finds the adapter by its ID, in lower-case hex.</summary>
    public IEnumerable<string> ChipArgs(RadioStart s) =>
        ["--usb", $"{s.Profile.VendorId}:{s.Profile.DeviceId}".ToLowerInvariant()];
}

/// <summary>RTL8922AE (rtw89radio/): takes --country when known.</summary>
public sealed class Rtw89Chip : IChipModule
{
    public ChipKind Kind => ChipKind.Rtw89;
    public RadioVendor Vendor => RadioVendor.Realtek;
    public string ExeName => "nekodrop-radio-rtw89.exe";
    // Orderly HAXI/DMA and firmware power-down before the Windows driver gets the card.
    public ChipTraits Traits { get; } = new() { Stop = RadioStop.QuitCheckExit };
    public RadioOptions Supported(AdapterProfile profile) => RadioOptions.HighThroughput;
    public IEnumerable<string> ChipArgs(RadioStart s) => s.FirmwareCountry is { } c ? ["--country", c] : [];
}
