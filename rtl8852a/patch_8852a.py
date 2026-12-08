# -*- coding: utf-8 -*-
"""
RTL8852AE 上游补丁注入与构建期固件生成脚本（幂等）。
由 scripts/patch-radio-rtl.py 在构建 winawdl_radio 前自动调用，完成两件事：
1. 从 third_party/linux-firmware-rtw8852a/rtw8852a_fw.bin（MFW 容器）解析并校验
   CBV/CCV 两份 NORMAL 固件镜像，在构建期生成 devourer/hal/hal8852a_fw.{c,h}
   （不将任何二进制固件提交进 Git 仓库）。
2. 以严格锚点校验的方式向 devourer 与 winawdl 注入 ChipVariant::C8852A 的
   PCIe DMA、上电序列、固件下载、DLE/HFC、MAC/RF/BB/RFK 桥接及 pcieprobe 支持。
"""
import pathlib
import struct
import sys


NL = "\n"


def _write_if_changed(path: pathlib.Path, content: str) -> bool:
    """仅在文件内容发生变化时落盘，避免破坏 Ninja 增量编译时间戳。"""
    if path.exists():
        old = path.read_text(encoding="utf-8")
        if old == content:
            return False
    path.write_text(content, encoding="utf-8", newline=NL)
    return True


def _apply_edits(path: pathlib.Path, marker: str, edits: list[tuple[str, str, str]]) -> None:
    """对单个文件执行幂等、严格单次命中的多点替换。"""
    text = path.read_text(encoding="utf-8")
    if marker in text:
        print(f"{path.name}: RTL8852AE patch already applied")
        return
    for desc, old, new in edits:
        cnt = text.count(old)
        if cnt != 1:
            sys.exit(
                f"{path}: anchor '{desc}' matched {cnt} times (expected 1); "
                f"update rtl8852a/patch_8852a.py"
            )
        text = text.replace(old, new, 1)
    path.write_text(text, encoding="utf-8", newline=NL)
    print(f"{path.name}: RTL8852AE support patched")


def _verify_v0_fw_image(name: str, img: bytes) -> None:
    """校验 8852A V0 固件镜像的头长度与各段总长度精确匹配。"""
    if len(img) < 32:
        sys.exit(f"rtw8852a_fw.bin ({name}): image too short ({len(img)} B)")
    sec_num = (struct.unpack_from("<I", img, 24)[0] >> 8) & 0xFF
    dyn_hdr_en = (struct.unpack_from("<I", img, 28)[0] >> 16) & 0x1
    base_hdr = 32 + sec_num * 16
    if dyn_hdr_en:
        hdr_len = (struct.unpack_from("<I", img, 12)[0] >> 16) & 0xFF
    else:
        hdr_len = base_hdr
    if hdr_len < base_hdr or hdr_len > len(img):
        sys.exit(f"rtw8852a_fw.bin ({name}): invalid header length {hdr_len}")
    total_sec = 0
    total_mss = 0
    for i in range(sec_num):
        sh_off = 32 + i * 16
        dw1 = struct.unpack_from("<I", img, sh_off + 4)[0]
        sec_len = dw1 & 0xFFFFFF
        if dw1 & (1 << 28):
            sec_len += 8
        sec_type = (dw1 >> 24) & 0xF
        if sec_type == 9:
            mssc = struct.unpack_from("<I", img, sh_off + 8)[0]
            total_mss += mssc * 512
        total_sec += sec_len
    if hdr_len + total_sec + total_mss != len(img):
        sys.exit(
            f"rtw8852a_fw.bin ({name}): length mismatch "
            f"(hdr={hdr_len} + sec={total_sec} + mss={total_mss} != {len(img)})"
        )


def _format_c_array(sym: str, data: bytes) -> str:
    """将字节序列格式化为紧凑的 C 只读数组定义。"""
    lines = [f"const uint8_t {sym}[] = {{"]
    for i in range(0, len(data), 16):
        chunk = data[i : i + 16]
        lines.append("    " + ", ".join(f"0x{b:02x}" for b in chunk) + ",")
    lines.append("};")
    lines.append(f"const uint32_t {sym}_len = {len(data)}u;")
    return NL.join(lines)


def generate_fw_sources(repo_root: pathlib.Path, devourer_dir: pathlib.Path) -> None:
    """解析 linux-firmware 的 rtw8852a_fw.bin（MFW 容器）并生成 hal8852a_fw.{c,h}。"""
    fw_bin = repo_root / "third_party" / "linux-firmware-rtw8852a" / "rtw8852a_fw.bin"
    if not fw_bin.is_file():
        sys.exit(
            f"Missing RTL8852AE firmware {fw_bin}: run scripts\\fetch-deps.ps1 first"
        )
    blob = fw_bin.read_bytes()
    if len(blob) < 16 or blob[0] != 0xFF:
        sys.exit(f"{fw_bin}: invalid MFW v0 signature (first byte 0x{blob[0]:02x}, expected 0xff)")

    # MFW v0 头格式（对应 Linux rtw89/fw.h struct rtw89_mfw_hdr）：
    # [0] sig=0xFF (RTW89_MFW_SIG), [1] fw_nr, [2..15] rsvd (共 16 字节),
    # 随后 fw_nr 个 16 字节条目：{cv, type, mp, rsvd, shift(u32), size(u32), rsvd(u32)}
    fw_nr = blob[1]
    if fw_nr == 0 or len(blob) < 16 + fw_nr * 16:
        sys.exit(f"{fw_bin}: truncated MFW directory (fw_nr={fw_nr})")

    images: dict[int, bytes] = {}
    for idx in range(fw_nr):
        off = 16 + idx * 16
        cv, fw_type, _mp, _r0, img_shift, img_size, _r1 = struct.unpack_from(
            "<BBBBIII", blob, off
        )
        if fw_type != 1:  # 1 = RTW89_FW_NORMAL
            continue
        if img_shift + img_size > len(blob):
            sys.exit(f"{fw_bin}: entry {idx} out of bounds (off={img_shift}, size={img_size})")
        images[cv] = blob[img_shift : img_shift + img_size]

    if 1 not in images or 2 not in images:
        sys.exit(
            f"{fw_bin}: missing expected CBV(cv=1) and CCV(cv=2) NORMAL images "
            f"(found cv={sorted(images)})"
        )

    cbv = images[1]
    ccv = images[2]
    _verify_v0_fw_image("CBV", cbv)
    _verify_v0_fw_image("CCV", ccv)

    hal_dir = devourer_dir / "hal"
    h_content = NL.join([
        "/* 构建期由 rtl8852a/patch_8852a.py 从 rtw8852a_fw.bin 自动生成，切勿手工编辑。 */",
        "#ifndef DEVOURER_HAL8852A_FW_H",
        "#define DEVOURER_HAL8852A_FW_H",
        "",
        "#include <stdint.h>",
        "",
        "#ifdef __cplusplus",
        'extern "C" {',
        "#endif",
        "",
        "extern const uint8_t array_8852a_cbv_nic[];",
        "extern const uint32_t array_8852a_cbv_nic_len;",
        "extern const uint8_t array_8852a_ccv_nic[];",
        "extern const uint32_t array_8852a_ccv_nic_len;",
        "",
        "#ifdef __cplusplus",
        "}",
        "#endif",
        "",
        "#endif /* DEVOURER_HAL8852A_FW_H */",
        "",
    ])
    c_content = NL.join([
        "/* 构建期由 rtl8852a/patch_8852a.py 从 rtw8852a_fw.bin 自动生成，切勿手工编辑。 */",
        '#include "hal8852a_fw.h"',
        "",
        _format_c_array("array_8852a_cbv_nic", cbv),
        "",
        _format_c_array("array_8852a_ccv_nic", ccv),
        "",
    ])
    h_changed = _write_if_changed(hal_dir / "hal8852a_fw.h", h_content)
    c_changed = _write_if_changed(hal_dir / "hal8852a_fw.c", c_content)
    if h_changed or c_changed:
        print(
            f"hal8852a_fw.{{c,h}}: generated firmware arrays "
            f"(CBV={len(cbv)} B, CCV={len(ccv)} B)"
        )
    else:
        print("hal8852a_fw.{c,h}: up to date")


def patch_devourer_cmake(devourer_dir: pathlib.Path) -> None:
    """在 devourer/CMakeLists.txt 中接入 DEVOURER_KESTREL_8852A 构建目标与 /utf-8 标志。"""
    p = devourer_dir / "CMakeLists.txt"
    _apply_edits(
        p,
        "DEVOURER_KESTREL_8852A",
        [
            (
                "Kestrel 选项定义",
                'option(DEVOURER_KESTREL_8852C "RTL8852CU / 8832CU (Kestrel 11ax, G6)"           ON)',
                NL.join([
                    'option(DEVOURER_KESTREL_8852A "RTL8852AE (Kestrel 11ax, G6)"                    OFF)',
                    'option(DEVOURER_KESTREL_8852C "RTL8852CU / 8832CU (Kestrel 11ax, G6)"           ON)',
                    'set(NEKODROP_RTL8852A_DIR "" CACHE PATH "Directory holding nekodrop RTL8852AE PHY/RFK C sources")',
                ]),
            ),
            (
                "DEVOURER_KESTREL 聚合开关",
                "if(DEVOURER_KESTREL_8852B OR DEVOURER_KESTREL_8852C)",
                "if(DEVOURER_KESTREL_8852A OR DEVOURER_KESTREL_8852B OR DEVOURER_KESTREL_8852C)",
            ),
            (
                "8852A 固件与 PHY/RFK 对象库",
                NL.join([
                    "if(DEVOURER_KESTREL_8852C)",
                    "    target_sources(devourer PRIVATE",
                    "        # Generated by tools/extract_8852c_fw.py (two NIC images, cut-selected",
                    "        # at runtime: CAV -> u1, CBV+ -> u2).",
                    "        hal/hal8852c_fw.c hal/hal8852c_fw.h)",
                    "    target_compile_definitions(devourer PUBLIC DEVOURER_HAVE_KESTREL_8852C=1)",
                    "endif()",
                ]),
                NL.join([
                    "if(DEVOURER_KESTREL_8852C)",
                    "    target_sources(devourer PRIVATE",
                    "        # Generated by tools/extract_8852c_fw.py (two NIC images, cut-selected",
                    "        # at runtime: CAV -> u1, CBV+ -> u2).",
                    "        hal/hal8852c_fw.c hal/hal8852c_fw.h)",
                    "    target_compile_definitions(devourer PUBLIC DEVOURER_HAVE_KESTREL_8852C=1)",
                    "endif()",
                    "",
                    "if(DEVOURER_KESTREL_8852A)",
                    '    if(NOT EXISTS "${NEKODROP_RTL8852A_DIR}/rtl8852a_phy.c")',
                    '        message(FATAL_ERROR "DEVOURER_KESTREL_8852A=ON requires NEKODROP_RTL8852A_DIR pointing at rtl8852a_phy.c")',
                    "    endif()",
                    "    add_library(kestrel_rtl8852a OBJECT",
                    "        hal/hal8852a_fw.c",
                    '        "${NEKODROP_RTL8852A_DIR}/rtl8852a_tables.c"',
                    '        "${NEKODROP_RTL8852A_DIR}/rtl8852a_phy.c")',
                    "    set_target_properties(kestrel_rtl8852a PROPERTIES C_STANDARD 11",
                    "        POSITION_INDEPENDENT_CODE ON)",
                    "    target_include_directories(kestrel_rtl8852a PRIVATE",
                    '        hal hal/halbb/g6 "${NEKODROP_RTL8852A_DIR}")',
                    "    if(MSVC)",
                    "        target_compile_options(kestrel_rtl8852a PRIVATE /utf-8 /W3 /WX /Gy)",
                    "        target_compile_options(devourer PUBLIC",
                    "            $<$<C_COMPILER_ID:MSVC>:/utf-8>",
                    "            $<$<CXX_COMPILER_ID:MSVC>:/utf-8>)",
                    "    endif()",
                    "    target_sources(devourer PRIVATE",
                    "        hal/hal8852a_fw.h",
                    '        "${NEKODROP_RTL8852A_DIR}/rtl8852a_tables.h"',
                    '        "${NEKODROP_RTL8852A_DIR}/rtl8852a_phy.h"',
                    "        $<TARGET_OBJECTS:kestrel_rtl8852a>)",
                    '    target_include_directories(devourer PRIVATE "${NEKODROP_RTL8852A_DIR}")',
                    "    target_compile_definitions(devourer PUBLIC DEVOURER_HAVE_KESTREL_8852A=1)",
                    "endif()",
                ]),
            ),
            (
                "MSVC vendor C /utf-8 标志",
                "        set(_kestrel_vendor_cflags /W0 /Gy)",
                "        set(_kestrel_vendor_cflags /W0 /Gy /utf-8)",
            ),
            (
                "kestrel_halbb/halrf 8852A 宏定义",
                NL.join([
                    "        list(APPEND _kestrel_halbb_defs CONFIG_RTL8852C=1 BB_8852C_SUPPORT=1)",
                    "        list(APPEND _kestrel_halrf_defs CONFIG_RTL8852C=1 RF_8852C_SUPPORT=1)",
                    "    endif()",
                ]),
                NL.join([
                    "        list(APPEND _kestrel_halbb_defs CONFIG_RTL8852C=1 BB_8852C_SUPPORT=1)",
                    "        list(APPEND _kestrel_halrf_defs CONFIG_RTL8852C=1 RF_8852C_SUPPORT=1)",
                    "    endif()",
                    "    if(DEVOURER_KESTREL_8852A)",
                    "        list(APPEND _kestrel_halbb_defs DEVOURER_HAVE_KESTREL_8852A=1)",
                    "        list(APPEND _kestrel_halrf_defs DEVOURER_HAVE_KESTREL_8852A=1)",
                    "    endif()",
                ]),
            ),
            (
                "kestrel_halbb 包含 rtl8852a 头文件目录",
                NL.join([
                    "        hal/halbb/g6/vendor/halbb_8852b hal/halbb/g6/vendor/halbb_8852c)",
                    "    # HALBB_DBCC_SUPPORT / HALBB_FW_OFLD_SUPPORT / HALBB_DBG_TRACE_SUPPORT are",
                ]),
                NL.join([
                    "        hal/halbb/g6/vendor/halbb_8852b hal/halbb/g6/vendor/halbb_8852c)",
                    "    if(DEVOURER_KESTREL_8852A)",
                    '        target_include_directories(kestrel_halbb PRIVATE "${NEKODROP_RTL8852A_DIR}")',
                    "    endif()",
                    "    # HALBB_DBCC_SUPPORT / HALBB_FW_OFLD_SUPPORT / HALBB_DBG_TRACE_SUPPORT are",
                ]),
            ),
            (
                "kestrel_halrf 包含 rtl8852a 头文件目录",
                NL.join([
                    "        hal/halbb/g6/vendor/halbb_8852b hal/halbb/g6/vendor/halbb_8852c)",
                    "    target_compile_definitions(kestrel_halrf PRIVATE",
                ]),
                NL.join([
                    "        hal/halbb/g6/vendor/halbb_8852b hal/halbb/g6/vendor/halbb_8852c)",
                    "    if(DEVOURER_KESTREL_8852A)",
                    '        target_include_directories(kestrel_halrf PRIVATE "${NEKODROP_RTL8852A_DIR}")',
                    "    endif()",
                    "    target_compile_definitions(kestrel_halrf PRIVATE",
                ]),
            ),
        ],
    )


def patch_winawdl_cmake(winawdl_dir: pathlib.Path) -> None:
    """在 winawdl/radio/CMakeLists.txt 中开启 DEVOURER_KESTREL_8852A 并注册离线单测目标。"""
    p = winawdl_dir / "radio" / "CMakeLists.txt"
    _apply_edits(
        p,
        "DEVOURER_KESTREL_8852A",
        [
            (
                "启用 DEVOURER_KESTREL_8852A 与源码路径",
                'set(DEVOURER_KESTREL_8852C ON CACHE BOOL "" FORCE)',
                NL.join([
                    'set(DEVOURER_KESTREL_8852A ON CACHE BOOL "" FORCE)',
                    'get_filename_component(NEKODROP_RTL8852A_DIR "${WINAWDL_ROOT}/../../rtl8852a" ABSOLUTE)',
                    'set(NEKODROP_RTL8852A_DIR "${NEKODROP_RTL8852A_DIR}" CACHE PATH "" FORCE)',
                    'set(DEVOURER_KESTREL_8852C ON CACHE BOOL "" FORCE)',
                ]),
            ),
            (
                "添加 rtl8852a_test 离线单元测试目标",
                NL.join([
                    "if(MSVC)",
                    "    target_compile_options(dma_address_test PRIVATE /W4 /WX)",
                    "endif()",
                ]),
                NL.join([
                    "if(MSVC)",
                    "    target_compile_options(dma_address_test PRIVATE /W4 /WX)",
                    "endif()",
                    "",
                    "# RTL8852AE 离线单元测试（无真机依赖，校验表解析、信道切换、RFK 状态机）",
                    "add_executable(rtl8852a_test",
                    '    "${NEKODROP_RTL8852A_DIR}/rtl8852a_test.cpp"',
                    '    "${NEKODROP_RTL8852A_DIR}/rtl8852a_phy.c"',
                    '    "${NEKODROP_RTL8852A_DIR}/rtl8852a_tables.c")',
                    "target_compile_features(rtl8852a_test PRIVATE cxx_std_20 c_std_11)",
                    "target_include_directories(rtl8852a_test PRIVATE",
                    '    "${WINAWDL_ROOT}/upstream/devourer/hal/halbb/g6"',
                    '    "${NEKODROP_RTL8852A_DIR}")',
                    "if(MSVC)",
                    "    target_compile_options(rtl8852a_test PRIVATE /utf-8 /W3 /WX)",
                    "endif()",
                ]),
            ),
        ],
    )


def patch_chip_ids_and_transport(devourer_dir: pathlib.Path) -> None:
    """注入 ChipVariant::C8852A、PCI ID、PcieTransport、PcieDmaAx 与 WiFiDriver 分发。"""
    # 1. ChipVariant.h
    _apply_edits(
        devourer_dir / "src" / "kestrel" / "ChipVariant.h",
        "C8852A",
        [
            (
                "ChipVariant 枚举",
                "enum class ChipVariant { C8852B, C8852C };",
                "enum class ChipVariant { C8852B, C8852C, C8852A };",
            ),
        ],
    )

    # 2. KestrelUsbIds.h
    _apply_edits(
        devourer_dir / "src" / "kestrel" / "KestrelUsbIds.h",
        "ChipVariant::C8852A",
        [
            (
                "kKestrelPciIds 表项",
                "    {0x10ec, 0xb85b, ChipVariant::C8852B}, /* RTL8852BE (0xB85B variant) */",
                NL.join([
                    "    {0x10ec, 0xb85b, ChipVariant::C8852B}, /* RTL8852BE (0xB85B variant) */",
                    "    {0x10ec, 0x8852, ChipVariant::C8852A}, /* RTL8852AE */",
                    "    {0x10ec, 0xa85a, ChipVariant::C8852A}, /* RTL8852AE (0xA85A variant) */",
                ]),
            ),
        ],
    )

    # 3. PcieTransport.cpp
    _apply_edits(
        devourer_dir / "src" / "PcieTransport.cpp",
        "kPciDidRtl8852ae",
        [
            (
                "PCI DID 常量",
                "constexpr uint16_t kPciDidRtl8852beAlt = 0xB85B;",
                NL.join([
                    "constexpr uint16_t kPciDidRtl8852beAlt = 0xB85B;",
                    "constexpr uint16_t kPciDidRtl8852ae = 0x8852;",
                    "constexpr uint16_t kPciDidRtl8852aeAlt = 0xA85A;",
                ]),
            ),
            (
                "select_dma_plane 分支",
                NL.join([
                    "    _logger->error(\"PcieTransport: RTL8852BE ({:04x}:{:04x}) needs \"",
                    "                   \"DEVOURER_KESTREL_8852B=ON\",",
                    "                   _pci_vid, _pci_did);",
                    "    return false;",
                    "#endif",
                ]),
                NL.join([
                    "    _logger->error(\"PcieTransport: RTL8852BE ({:04x}:{:04x}) needs \"",
                    "                   \"DEVOURER_KESTREL_8852B=ON\",",
                    "                   _pci_vid, _pci_did);",
                    "    return false;",
                    "#endif",
                    "  case kPciDidRtl8852ae:",
                    "  case kPciDidRtl8852aeAlt:",
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    "    _dma = std::make_unique<PcieDmaAx>(*this, _logger, _cfg.rx_poll_us,",
                    "                                       _cfg.tx_quick_submit,",
                    "                                       /*is_8852b=*/false, /*is_8852a=*/true);",
                    "    return true;",
                    "#else",
                    "    _logger->error(\"PcieTransport: RTL8852AE ({:04x}:{:04x}) needs \"",
                    "                   \"DEVOURER_KESTREL_8852A=ON\",",
                    "                   _pci_vid, _pci_did);",
                    "    return false;",
                    "#endif",
                ]),
            ),
        ],
    )

    # 4. PcieDmaAx.h
    _apply_edits(
        devourer_dir / "src" / "PcieDmaAx.h",
        "_is_8852a",
        [
            (
                "构造函数与名称",
                NL.join([
                    "  PcieDmaAx(PcieTransport &t, Logger_t logger, int rx_poll_us,",
                    "            bool quick_submit = false, bool is_8852b = false);",
                    "",
                    '  const char *name() const override { return _is_8852b ? "ax-pcie" : "ax-haxi"; }',
                ]),
                NL.join([
                    "  PcieDmaAx(PcieTransport &t, Logger_t logger, int rx_poll_us,",
                    "            bool quick_submit = false, bool is_8852b = false,",
                    "            bool is_8852a = false);",
                    "",
                    '  const char *name() const override {',
                    '    return _is_8852a ? "ax-pcie-52a" : (_is_8852b ? "ax-pcie" : "ax-haxi");',
                    "  }",
                ]),
            ),
            (
                "rx_buf_size 与成员标志",
                NL.join([
                    "  uint32_t rx_buf_size() const { return _is_8852b ? kRxBufSize8852B : kRxBufSize; }",
                    "  uint32_t rx_buf_stride() const {",
                    "    return _is_8852b ? kRxBufStride8852B : kRxBufStride;",
                    "  }",
                    "  bool tx_ch_active(uint32_t ch) const {",
                    "    return !_is_8852b || ch <= 3 || ch == 8 || ch == 9 || ch == 12;",
                    "  }",
                    "",
                    "  PcieTransport &_t;",
                    "  Logger_t _logger;",
                    "  int _rx_poll_us;",
                    "  bool _quick_submit; /* PcieTransport::Config::tx_quick_submit */",
                    "  bool _is_8852b;",
                ]),
                NL.join([
                    "  bool is_v0_pcie() const { return _is_8852b || _is_8852a; }",
                    "  uint32_t rx_buf_size() const {",
                    "    return is_v0_pcie() ? kRxBufSize8852B : kRxBufSize;",
                    "  }",
                    "  uint32_t rx_buf_stride() const {",
                    "    return is_v0_pcie() ? kRxBufStride8852B : kRxBufStride;",
                    "  }",
                    "  bool tx_ch_active(uint32_t ch) const {",
                    "    return !_is_8852b || ch <= 3 || ch == 8 || ch == 9 || ch == 12;",
                    "  }",
                    "",
                    "  PcieTransport &_t;",
                    "  Logger_t _logger;",
                    "  int _rx_poll_us;",
                    "  bool _quick_submit; /* PcieTransport::Config::tx_quick_submit */",
                    "  bool _is_8852b;",
                    "  bool _is_8852a;",
                ]),
            ),
        ],
    )

    # 5. PcieDmaAx.cpp
    _apply_edits(
        devourer_dir / "src" / "PcieDmaAx.cpp",
        "kTxCh8852A",
        [
            (
                "kTxCh8852A 环形寄存器表",
                NL.join([
                    "    {0x1038, 0x1080, 0x1228, 0x1160, 28, 4, 1},  /* CH12 FWCMD */",
                    "};",
                ]),
                NL.join([
                    "    {0x1038, 0x1080, 0x1228, 0x1160, 28, 4, 1},  /* CH12 FWCMD */",
                    "};",
                    "/* ---- 8852A 非 V1 PCIe 环形寄存器与双频 BDRAM 表（rtw89 pci.h） ---- */",
                    "constexpr TxChRegs kTxCh8852A[PcieDmaAx::kTxChannels] = {",
                    "    {0x1024, 0x1058, 0x1200, 0x1110, 0, 5, 2},   /* ACH0 */",
                    "    {0x1026, 0x105C, 0x1204, 0x1118, 5, 5, 2},   /* ACH1 */",
                    "    {0x1028, 0x1060, 0x1208, 0x1120, 10, 5, 2},  /* ACH2 */",
                    "    {0x102A, 0x1064, 0x120C, 0x1128, 15, 5, 2},  /* ACH3 */",
                    "    {0x102C, 0x1068, 0x1210, 0x1130, 20, 5, 2},  /* ACH4 */",
                    "    {0x102E, 0x106C, 0x1214, 0x1138, 25, 5, 2},  /* ACH5 */",
                    "    {0x1030, 0x1070, 0x1218, 0x1140, 30, 5, 2},  /* ACH6 */",
                    "    {0x1032, 0x1074, 0x121C, 0x1148, 35, 5, 2},  /* ACH7 */",
                    "    {0x1034, 0x1078, 0x1220, 0x1150, 40, 5, 1},  /* CH8  B0MG */",
                    "    {0x1036, 0x107C, 0x1224, 0x1158, 45, 5, 1},  /* CH9  B0HI */",
                    "    {0x1338, 0x137C, 0x1320, 0x1358, 50, 5, 1},  /* CH10 B1MG */",
                    "    {0x133A, 0x1380, 0x1324, 0x1360, 55, 5, 1},  /* CH11 B1HI */",
                    "    {0x1038, 0x1080, 0x1228, 0x1160, 60, 4, 1},  /* CH12 FWCMD */",
                    "};",
                ]),
            ),
            (
                "构造函数与地址位宽/静默序列",
                NL.join([
                    "PcieDmaAx::PcieDmaAx(PcieTransport &t, Logger_t logger, int rx_poll_us,",
                    "                     bool quick_submit, bool is_8852b)",
                    "    : _t(t), _logger(std::move(logger)), _rx_poll_us(rx_poll_us),",
                    "      _quick_submit(quick_submit), _is_8852b(is_8852b) {",
                ]),
                NL.join([
                    "PcieDmaAx::PcieDmaAx(PcieTransport &t, Logger_t logger, int rx_poll_us,",
                    "                     bool quick_submit, bool is_8852b, bool is_8852a)",
                    "    : _t(t), _logger(std::move(logger)), _rx_poll_us(rx_poll_us),",
                    "      _quick_submit(quick_submit), _is_8852b(is_8852b),",
                    "      _is_8852a(is_8852a) {",
                ]),
            ),
            (
                "dma_address_bits / low_slab_bytes / quiesce_ops",
                NL.join([
                    "unsigned PcieDmaAx::dma_address_bits() const {",
                    "  return _is_8852b ? pcie_ax::kAddressBitsV0 : pcie_ax::kAddressBits;",
                    "}",
                    "",
                    "/* The frame payloads (and on 8852B without a DAC-compatible root complex, the",
                    " * entire slab) must stay below 4 GiB. */",
                    "size_t PcieDmaAx::low_slab_bytes() const {",
                    "  const Layout l = layout(rx_buf_stride());",
                    "  if (_is_8852b)",
                    "    return l.total;",
                    "  return l.payload + static_cast<size_t>(kPayloadSize) * kWdPages;",
                    "}",
                    "",
                    "std::vector<DmaQuiesceOp> PcieDmaAx::quiesce_ops() const {",
                    "  /* HalKestrel::pcie_ctrl_dma_all(false), then the stop bit of every channel. */",
                    "  namespace r = kestrel::reg;",
                    "  if (_is_8852b) {",
                    "    return {",
                    "        {r::R_AX_PCIE_DMA_STOP1, r::B_AX_STOP_PCIEIO, true},",
                    "        {r::R_AX_PCIE_INIT_CFG1, r::B_AX_TXHCI_EN | r::B_AX_RXHCI_EN, false},",
                    "        {r::R_AX_PCIE_DMA_STOP1,",
                    "         r::PCIE_DMA_STOP1_CHANS_8852B | r::B_AX_STOP_WPDMA, true},",
                    "    };",
                    "  }",
                ]),
                NL.join([
                    "unsigned PcieDmaAx::dma_address_bits() const {",
                    "  return is_v0_pcie() ? pcie_ax::kAddressBitsV0 : pcie_ax::kAddressBits;",
                    "}",
                    "",
                    "/* 8852A/8852B 整块 DMA 缓冲区均需位于 4 GiB 以下物理地址。 */",
                    "size_t PcieDmaAx::low_slab_bytes() const {",
                    "  const Layout l = layout(rx_buf_stride());",
                    "  if (is_v0_pcie())",
                    "    return l.total;",
                    "  return l.payload + static_cast<size_t>(kPayloadSize) * kWdPages;",
                    "}",
                    "",
                    "std::vector<DmaQuiesceOp> PcieDmaAx::quiesce_ops() const {",
                    "  /* HalKestrel::pcie_ctrl_dma_all(false), then the stop bit of every channel. */",
                    "  namespace r = kestrel::reg;",
                    "  if (_is_8852a) {",
                    "    return {",
                    "        {r::R_AX_PCIE_DMA_STOP1, r::B_AX_STOP_PCIEIO, true},",
                    "        {r::R_AX_PCIE_INIT_CFG1, r::B_AX_TXHCI_EN | r::B_AX_RXHCI_EN, false},",
                    "        {r::R_AX_PCIE_DMA_STOP1,",
                    "         r::PCIE_DMA_STOP1_CHANS_8852A | r::B_AX_STOP_WPDMA, true},",
                    "        {r::R_AX_PCIE_DMA_STOP2, r::PCIE_DMA_STOP2_CHANS_8852A, true},",
                    "    };",
                    "  }",
                    "  if (_is_8852b) {",
                    "    return {",
                    "        {r::R_AX_PCIE_DMA_STOP1, r::B_AX_STOP_PCIEIO, true},",
                    "        {r::R_AX_PCIE_INIT_CFG1, r::B_AX_TXHCI_EN | r::B_AX_RXHCI_EN, false},",
                    "        {r::R_AX_PCIE_DMA_STOP1,",
                    "         r::PCIE_DMA_STOP1_CHANS_8852B | r::B_AX_STOP_WPDMA, true},",
                    "    };",
                    "  }",
                ]),
            ),
            (
                "attach 低地址与寄存器映射",
                NL.join([
                    "  if (dma.head_bytes &&",
                    "      ((_is_8852b ? (dma.head_bytes < min_head) : (dma.head_bytes != min_head)) ||",
                    "       dma.head_chunk_bytes % kPayloadSize != 0)) {",
                    '    _logger->error("PcieDmaAx: DMA slab head unusable ({} B in {} B chunks)",',
                    "                   dma.head_bytes, dma.head_chunk_bytes);",
                    "    return false;",
                    "  }",
                    "  const uint64_t addr_limit =",
                    "      _is_8852b ? pcie_ax::kLowAddressLimit : pcie_ax::kAddressLimit;",
                ]),
                NL.join([
                    "  if (dma.head_bytes &&",
                    "      ((is_v0_pcie() ? (dma.head_bytes < min_head) : (dma.head_bytes != min_head)) ||",
                    "       dma.head_chunk_bytes % kPayloadSize != 0)) {",
                    '    _logger->error("PcieDmaAx: DMA slab head unusable ({} B in {} B chunks)",',
                    "                   dma.head_bytes, dma.head_chunk_bytes);",
                    "    return false;",
                    "  }",
                    "  const uint64_t addr_limit =",
                    "      is_v0_pcie() ? pcie_ax::kLowAddressLimit : pcie_ax::kAddressLimit;",
                ]),
            ),
            (
                "attach TX/RX 寄存器表选择",
                NL.join([
                    "  const TxChRegs *ch_tbl = _is_8852b ? kTxCh8852B : kTxCh;",
                ]),
                NL.join([
                    "  const TxChRegs *ch_tbl = _is_8852a ? kTxCh8852A : (_is_8852b ? kTxCh8852B : kTxCh);",
                ]),
            ),
            (
                "attach RXQ/RPQ V0 寄存器",
                NL.join([
                    "  _rxq.reg_num = _is_8852b ? R_RXQ_NUM_V0 : R_RXQ_NUM;",
                    "  _rxq.reg_idx = _is_8852b ? R_RXQ_IDX_V0 : R_RXQ_IDX;",
                    "  _rxq.reg_desa_l = _is_8852b ? R_RXQ_DESA_L_V0 : R_RXQ_DESA_L;",
                    "  _rpq.bd = slab + l.rpq_bd;",
                    "  _rpq.bd_iova = dma.iova(l.rpq_bd);",
                    "  _rpq.bufs = slab + l.rpq_buf;",
                    "  _rpq.bufs_off = l.rpq_buf;",
                    "  _rpq.reg_num = _is_8852b ? R_RPQ_NUM_V0 : R_RPQ_NUM;",
                    "  _rpq.reg_idx = _is_8852b ? R_RPQ_IDX_V0 : R_RPQ_IDX;",
                    "  _rpq.reg_desa_l = _is_8852b ? R_RPQ_DESA_L_V0 : R_RPQ_DESA_L;",
                ]),
                NL.join([
                    "  _rxq.reg_num = is_v0_pcie() ? R_RXQ_NUM_V0 : R_RXQ_NUM;",
                    "  _rxq.reg_idx = is_v0_pcie() ? R_RXQ_IDX_V0 : R_RXQ_IDX;",
                    "  _rxq.reg_desa_l = is_v0_pcie() ? R_RXQ_DESA_L_V0 : R_RXQ_DESA_L;",
                    "  _rpq.bd = slab + l.rpq_bd;",
                    "  _rpq.bd_iova = dma.iova(l.rpq_bd);",
                    "  _rpq.bufs = slab + l.rpq_buf;",
                    "  _rpq.bufs_off = l.rpq_buf;",
                    "  _rpq.reg_num = is_v0_pcie() ? R_RPQ_NUM_V0 : R_RPQ_NUM;",
                    "  _rpq.reg_idx = is_v0_pcie() ? R_RPQ_IDX_V0 : R_RPQ_IDX;",
                    "  _rpq.reg_desa_l = is_v0_pcie() ? R_RPQ_DESA_L_V0 : R_RPQ_DESA_L;",
                ]),
            ),
            (
                "submit_wd WD 长度与 addr_info_v0",
                "  const uint32_t wd_body_len = _is_8852b ? WD_BODY_LEN_8852B : WD_BODY_LEN_V1;",
                "  const uint32_t wd_body_len = is_v0_pcie() ? WD_BODY_LEN_8852B : WD_BODY_LEN_V1;",
            ),
            (
                "submit_wd addr_info_write_v0",
                NL.join([
                    "  if (_is_8852b) {",
                    "    addr_info_write_v0(ai, flen, /*last=*/true, pl_iova);",
                ]),
                NL.join([
                    "  if (is_v0_pcie()) {",
                    "    addr_info_write_v0(ai, flen, /*last=*/true, pl_iova);",
                ]),
            ),
            (
                "reap_rpq_locked drv_info_unit",
                NL.join([
                    "  const uint16_t drv_unit =",
                    "      _is_8852b ? DRV_INFO_UNIT_8852B : DRV_INFO_UNIT_8852C;",
                ]),
                NL.join([
                    "  const uint16_t drv_unit =",
                    "      is_v0_pcie() ? DRV_INFO_UNIT_8852B : DRV_INFO_UNIT_8852C;",
                ]),
            ),
            (
                "irq_mask 非 V1 寄存器",
                NL.join([
                    "void PcieDmaAx::irq_mask() {",
                    "  if (_is_8852b) {",
                ]),
                NL.join([
                    "void PcieDmaAx::irq_mask() {",
                    "  if (is_v0_pcie()) {",
                ]),
            ),
        ],
    )

    # 6. WiFiDriver.cpp
    _apply_edits(
        devourer_dir / "src" / "WiFiDriver.cpp",
        "ChipVariant::C8852A",
        [
            (
                "CreateRadioPcie 8852A 分支",
                NL.join([
                    "    if (*kvariant == kestrel::ChipVariant::C8852C) {",
                ]),
                NL.join([
                    "    if (*kvariant == kestrel::ChipVariant::C8852A) {",
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    '      _logger->info("Creating RtlKestrelDevice C8852A over PCIe ({}; PCI "',
                    '                    "{:04x}:{:04x})",',
                    "                    transport->bdf(), transport->pci_vendor_id(),",
                    "                    transport->pci_device_id());",
                    "      return std::make_unique<RtlKestrelDevice>(",
                    "          RtlAdapter(std::move(transport), _logger, cfg), _logger,",
                    "          kestrel::ChipVariant::C8852A, cfg);",
                    "#else",
                    '      _logger->error("RTL8852AE detected but 8852A support not compiled in "',
                    '                     "(DEVOURER_KESTREL_8852A=OFF)");',
                    "      return nullptr;",
                    "#endif",
                    "    }",
                    "    if (*kvariant == kestrel::ChipVariant::C8852C) {",
                ]),
            ),
        ],
    )


def patch_rtl_kestrel_device(devourer_dir: pathlib.Path) -> None:
    """更新 RtlKestrelDevice 的芯片校验、能力描述与日志分支。"""
    _apply_edits(
        devourer_dir / "src" / "kestrel" / "RtlKestrelDevice.h",
        "ChipVariant::C8852A",
        [
            (
                "ChipInfo::matches",
                NL.join([
                    "  bool matches(ChipVariant v) const {",
                    "    return (v == ChipVariant::C8852B && die_id == 0x51) ||",
                    "           (v == ChipVariant::C8852C && die_id == 0x52);",
                    "  }",
                ]),
                NL.join([
                    "  bool matches(ChipVariant v) const {",
                    "    return (v == ChipVariant::C8852A && die_id == 0x50) ||",
                    "           (v == ChipVariant::C8852B && die_id == 0x51) ||",
                    "           (v == ChipVariant::C8852C && die_id == 0x52);",
                    "  }",
                ]),
            ),
        ],
    )

    _apply_edits(
        devourer_dir / "src" / "kestrel" / "RtlKestrelDevice.cpp",
        "ChipVariant::C8852A",
        [
            (
                "构造函数不匹配告警文案",
                '                  _variant == kestrel::ChipVariant::C8852B ? "8852B" : "8852C",',
                '                  _variant == kestrel::ChipVariant::C8852A ? "8852A" : (_variant == kestrel::ChipVariant::C8852B ? "8852B" : "8852C"),',
            ),
            (
                "SetStationIdentity 提示文案",
                '    _logger->error("Kestrel: SetStationIdentity needs a PCIe RTL8852BE/CE "',
                '    _logger->error("Kestrel: SetStationIdentity needs a PCIe RTL8852AE/BE/CE "',
            ),
            (
                "GetAdapterCaps 芯片标识",
                NL.join([
                    "  if (_variant == kestrel::ChipVariant::C8852C) {",
                    '    c.chip_name = "RTL8852C";',
                    '    c.marketing_names = "RTL8852CU/RTL8832CU";',
                    "    c.chip_id = 0x52; /* R_AX_SYS_CHIPINFO die-id */",
                    '    c.variant = "C8852C";',
                    "  } else {",
                ]),
                NL.join([
                    "  if (_variant == kestrel::ChipVariant::C8852A) {",
                    '    c.chip_name = "RTL8852A";',
                    '    c.marketing_names = "RTL8852AE";',
                    "    c.chip_id = 0x50; /* R_AX_SYS_CHIPINFO die-id */",
                    '    c.variant = "C8852A";',
                    "  } else if (_variant == kestrel::ChipVariant::C8852C) {",
                    '    c.chip_name = "RTL8852C";',
                    '    c.marketing_names = "RTL8852CU/RTL8832CU";',
                    "    c.chip_id = 0x52; /* R_AX_SYS_CHIPINFO die-id */",
                    '    c.variant = "C8852C";',
                    "  } else {",
                ]),
            ),
        ],
    )


def patch_mac_reg_ax(devourer_dir: pathlib.Path) -> None:
    """在 MacRegAx.h 中补充经过 Linux v6.12 核验的 8852A 寄存器与配额常量。"""
    p = devourer_dir / "src" / "kestrel" / "MacRegAx.h"
    extra = NL.join([
        "",
        "/* ---- RTL8852AE 专属寄存器位与配额常量（对照 Linux v6.12 rtw89） ---- */",
        "constexpr uint16_t DLFW_WDE_UNLNK_PAGE_8852A = 4096;",
        "constexpr uint16_t DLFW_WDE_WCPU_MIN_8852A = 0;",
        "constexpr uint32_t WL_EFUSE_PHYS_SIZE_8852A = 1216;",
        "constexpr uint32_t WL_EFUSE_LOG_MAP_SIZE_8852A = 1536;",
        "constexpr uint32_t WL_EFUSE_PHYCAP_ADDR_8852A = 0x580;",
        "constexpr uint32_t WL_EFUSE_PHYCAP_SIZE_8852A = 128;",
        "constexpr uint32_t DMAC_CLK_EN_BITS_8852A =",
        "    (1u << 16) | (1u << 17) | (1u << 18) | (1u << 19) |",
        "    (1u << 20) | (1u << 24) | (1u << 25) | (1u << 27);",
        "constexpr uint32_t B_AX_WLRF1_CTRL_7 = 1u << 15;",
        "constexpr uint32_t B_AX_WLRF1_CTRL_1 = 1u << 9;",
        "constexpr uint32_t B_AX_WLRF_CTRL_7 = 1u << 7;",
        "constexpr uint32_t B_AX_WLRF_CTRL_1 = 1u << 1;",
        "constexpr uint8_t PHYREG_SET_ALL_CYCLE = 0x8;",
        "constexpr uint32_t WMAC_SPEC_SIFS_OFDM_52A = 0x15;",
        "constexpr uint16_t R_AX_AGG_LEN_VHT_0 = 0xC618;",
        "constexpr uint8_t B_AX_AMPDU_MAX_LEN_VHT_SH = 0;",
        "constexpr uint32_t B_AX_AMPDU_MAX_LEN_VHT_MSK = 0xFFFFFu;",
        "constexpr uint32_t AMPDU_MAX_LEN_VHT_8852A = 0x3FF80u;",
        "constexpr uint8_t H2C_BA_CAM_W0_ENTRY_IDX_SH = 2; /* V0: w0[3:2] */",
        "/* 8852A 非 V1 HFC 组 1 通道寄存器 */",
        "constexpr uint16_t R_AX_ACH4_PAGE_CTRL = 0x8A20;",
        "constexpr uint16_t R_AX_ACH5_PAGE_CTRL = 0x8A24;",
        "constexpr uint16_t R_AX_ACH6_PAGE_CTRL = 0x8A28;",
        "constexpr uint16_t R_AX_ACH7_PAGE_CTRL = 0x8A2C;",
        "constexpr uint16_t R_AX_CH10_PAGE_CTRL = 0x8A38;",
        "constexpr uint16_t R_AX_CH11_PAGE_CTRL = 0x8A3C;",
        "/* 8852A 非 V1 PCIe 停止/忙/清索引/模式与 MDIO Gen2 寄存器 */",
        "constexpr uint16_t R_AX_PCIE_DMA_STOP2 = 0x1310;",
        "constexpr uint32_t PCIE_DMA_STOP1_CHANS_8852A = 0x7FF00u;",
        "constexpr uint32_t PCIE_DMA_STOP2_CHANS_8852A = 0x3u;",
        "constexpr uint16_t R_AX_TXBD_RWPTR_CLR2 = 0x1314;",
        "constexpr uint16_t R_AX_PCIE_DMA_BUSY2 = 0x131C;",
        "constexpr uint32_t PCIE_DMA_BUSY1_CHANS_8852A = 0x7FF00u;",
        "constexpr uint32_t PCIE_DMA_BUSY2_CHANS_8852A = 0x3u;",
        "constexpr uint32_t B_AX_DIS_RXDMA_PRE = 1u << 2;",
        "constexpr uint32_t B_AX_RX_TRUNC_MODE = 1u << 4;",
        "constexpr uint32_t B_AX_TX_TRUNC_MODE = 1u << 5;",
        "constexpr uint32_t B_AX_EN_CHKDSC_NO_RX_STUCK = 1u << 20;",
        "constexpr uint32_t B_AX_APP_LTR_IDLE = 1u << 4;",
        "constexpr uint32_t B_AX_APP_LTR_ACT = 1u << 5;",
        "constexpr uint8_t MDIO_PG0_G2 = 2;",
        "constexpr uint8_t MDIO_PG1_G2 = 3;",
        "constexpr uint8_t RAC_ANA26 = 0x26;",
        "constexpr uint16_t B_AX_RXEN = 0xC000u;",
        "/* 8852A PCIe SCC DLE 配额（rtw8852a_dle_mem_pcie[RTW89_QTA_SCC]） */",
        "constexpr uint16_t PCIE_SCC_WDE_LNK_PAGE_8852A = 4095;",
        "constexpr uint16_t PCIE_SCC_WDE_UNLNK_PAGE_8852A = 1;",
        "constexpr uint16_t PCIE_SCC_PLE_LNK_PAGE_8852A = 1520;",
        "constexpr uint16_t PCIE_SCC_WDE_QT_HIF_8852A = 3792;",
        "constexpr uint16_t PCIE_SCC_WDE_QT_WCPU_8852A = 196;",
        "constexpr uint16_t PCIE_SCC_WDE_QT_CPU_IO_8852A = 107;",
        "constexpr uint16_t PCIE_SCC_PLE_MIN_8852A[11] = {264, 0, 16, 20, 26, 13,",
        "                                                 356, 0, 32, 40, 8};",
        "constexpr uint16_t PCIE_SCC_PLE_MAX_8852A[11] = {264, 0, 32, 20, 64, 13,",
        "                                                 1101, 0, 64, 128, 120};",
        "/* 8852A PCIe SCC HFC 配额（rtw8852a_hfc_param_ini_pcie[RTW89_QTA_SCC]） */",
        "constexpr uint16_t HFC_PCIE_CH_MIN_8852A = 128;",
        "constexpr uint16_t HFC_PCIE_MGQ_MIN_8852A = 32;",
        "constexpr uint16_t HFC_PCIE_CH_MAX_8852A = 1896;",
        "constexpr uint16_t HFC_PCIE_PUB_G0_8852A = 1896;",
        "constexpr uint16_t HFC_PCIE_PUB_G1_8852A = 1896;",
        "constexpr uint16_t HFC_PCIE_PUB_MAX_8852A = 3792;",
    ])
    _apply_edits(
        p,
        "PCIE_SCC_WDE_LNK_PAGE_8852A",
        [
            (
                "追加 8852A 常量块",
                "/* SET_CLR_WORD(orig, val, FIELD) — replace FIELD bits with val. */",
                extra + NL + NL + "/* SET_CLR_WORD(orig, val, FIELD) — replace FIELD bits with val. */",
            ),
        ],
    )


def patch_kestrel_fw(devourer_dir: pathlib.Path) -> None:
    """在 KestrelFw.cpp 中适配 8852A 的 DLFW 配额、CPU 复位、V0 固件头解析与 BA CAM V0。"""
    p = devourer_dir / "src" / "kestrel" / "KestrelFw.cpp"
    _apply_edits(
        p,
        "DEVOURER_HAVE_KESTREL_8852A",
        [
            (
                "引入 hal8852a_fw.h",
                NL.join([
                    "#if defined(DEVOURER_HAVE_KESTREL_8852C)",
                    '#include "hal8852c_fw.h"',
                    "#endif",
                ]),
                NL.join([
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    '#include "hal8852a_fw.h"',
                    "#endif",
                    "#if defined(DEVOURER_HAVE_KESTREL_8852C)",
                    '#include "hal8852c_fw.h"',
                    "#endif",
                ]),
            ),
            (
                "dle_init_dlfw 8852A 配额",
                NL.join([
                    "  const bool c = (_variant == ChipVariant::C8852C);",
                    "  const uint16_t wde_unlnk =",
                    "      c ? r::DLFW_WDE_UNLNK_PAGE_8852C : r::DLFW_WDE_UNLNK_PAGE;",
                    "  const uint16_t ple_free =",
                    "      c ? r::DLFW_PLE_FREE_PAGE_8852C : r::DLFW_PLE_FREE_PAGE;",
                    "  const uint16_t wde_wcpu =",
                    "      c ? r::DLFW_WDE_WCPU_MIN_8852C : r::DLFW_WDE_WCPU_MIN;",
                ]),
                NL.join([
                    "  const bool a = (_variant == ChipVariant::C8852A);",
                    "  const bool c = (_variant == ChipVariant::C8852C);",
                    "  const uint16_t wde_unlnk =",
                    "      a ? r::DLFW_WDE_UNLNK_PAGE_8852A",
                    "        : (c ? r::DLFW_WDE_UNLNK_PAGE_8852C : r::DLFW_WDE_UNLNK_PAGE);",
                    "  const uint16_t ple_free =",
                    "      c ? r::DLFW_PLE_FREE_PAGE_8852C : r::DLFW_PLE_FREE_PAGE;",
                    "  const uint16_t wde_wcpu =",
                    "      a ? r::DLFW_WDE_WCPU_MIN_8852A",
                    "        : (c ? r::DLFW_WDE_WCPU_MIN_8852C : r::DLFW_WDE_WCPU_MIN);",
                ]),
            ),
            (
                "disable_cpu 8852A 复位路径",
                NL.join([
                    "  if (_variant != ChipVariant::C8852C) {",
                    "    clr32(r::R_AX_PLATFORM_ENABLE, r::B_AX_APB_WRAP_EN);",
                    "    set32(r::R_AX_PLATFORM_ENABLE, r::B_AX_APB_WRAP_EN);",
                    "  }",
                ]),
                NL.join([
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    /* 8852A 走 PLATFORM_EN 翻转，不触碰 8852B 专属 APB_WRAP_EN */",
                    "    clr32(r::R_AX_PLATFORM_ENABLE, r::B_AX_PLATFORM_EN);",
                    "    set32(r::R_AX_PLATFORM_ENABLE, r::B_AX_PLATFORM_EN);",
                    "  } else if (_variant != ChipVariant::C8852C) {",
                    "    clr32(r::R_AX_PLATFORM_ENABLE, r::B_AX_APB_WRAP_EN);",
                    "    set32(r::R_AX_PLATFORM_ENABLE, r::B_AX_APB_WRAP_EN);",
                    "  }",
                ]),
            ),
            (
                "fw_ba_cam 8852A V0 布局",
                NL.join([
                    "bool KestrelFw::fw_ba_cam(uint8_t macid, uint8_t tid, uint16_t ssn,",
                    "                          uint16_t buffer_size, uint8_t entry_idx, bool valid) {",
                    "  /* A closing command carries the macid and the entry index only. INIT_REQ",
                    "   * has the hardware start its window at `ssn`; STD_EN marks a static entry. */",
                ]),
                NL.join([
                    "bool KestrelFw::fw_ba_cam(uint8_t macid, uint8_t tid, uint16_t ssn,",
                    "                          uint16_t buffer_size, uint8_t entry_idx, bool valid) {",
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    /* 8852A (RTW89_BACAM_V0): entry_idx 位于 w0[3:2]，w1 保持 0 */",
                    "    uint32_t w0 =",
                    "        (static_cast<uint32_t>(macid) << r::H2C_BA_CAM_W0_MACID_SH) |",
                    "        (static_cast<uint32_t>(entry_idx & 0x3u)",
                    "         << r::H2C_BA_CAM_W0_ENTRY_IDX_SH);",
                    "    if (valid) {",
                    "      const uint32_t bmap =",
                    "          buffer_size > 64 ? r::H2C_BA_CAM_BMAP_OVER_64 : 0;",
                    "      w0 |= r::H2C_BA_CAM_W0_VALID | r::H2C_BA_CAM_W0_INIT_REQ |",
                    "            (static_cast<uint32_t>(tid & 0xf) << r::H2C_BA_CAM_W0_TID_SH) |",
                    "            (bmap << r::H2C_BA_CAM_W0_BMAP_SIZE_SH) |",
                    "            (static_cast<uint32_t>(ssn & 0xfff) << r::H2C_BA_CAM_W0_SSN_SH);",
                    "    }",
                    "    uint8_t c[8];",
                    "    put_le32(c + 0, w0);",
                    "    put_le32(c + 4, 0u);",
                    "    const bool ok = send_h2c_cmd(r::FWCMD_H2C_CAT_MAC, r::FWCMD_H2C_CL_BA_CAM,",
                    "                                 r::FWCMD_H2C_FUNC_BA_CAM, c, sizeof(c));",
                    '    _logger->info("Kestrel: ba_cam v0 (macid={} tid={} ssn={} buf={} entry={} "',
                    '                  "valid={}) -> {}",',
                    '                  macid, tid, ssn, buffer_size, entry_idx, valid,',
                    '                  ok ? "sent" : "FAILED");',
                    "    return ok;",
                    "  }",
                    "  /* A closing command carries the macid and the entry index only. INIT_REQ",
                    "   * has the hardware start its window at `ssn`; STD_EN marks a static entry. */",
                ]),
            ),
            (
                "idmem_share_mode_check 8852A 跳过",
                NL.join([
                    "void KestrelFw::idmem_share_mode_check() {",
                    "  /* idmem_share_mode_check (fwdl.c:280), non-secure branch: force the SEC_CTRL",
                ]),
                NL.join([
                    "void KestrelFw::idmem_share_mode_check() {",
                    "  if (_variant == ChipVariant::C8852A)",
                    "    return;",
                    "  /* idmem_share_mode_check (fwdl.c:280), non-secure branch: force the SEC_CTRL",
                ]),
            ),
            (
                "fwdl_patch_fw_delay 8852A 跳过",
                NL.join([
                    "void KestrelFw::fwdl_patch_fw_delay() {",
                    "  /* fwdl_patch_fw_delay (fwdl.c:1176), non-secure branch: the fw's own CPU-clk",
                ]),
                NL.join([
                    "void KestrelFw::fwdl_patch_fw_delay() {",
                    "  if (_variant == ChipVariant::C8852A)",
                    "    return;",
                    "  /* fwdl_patch_fw_delay (fwdl.c:1176), non-secure branch: the fw's own CPU-clk",
                ]),
            ),
            (
                "mac_fwdl V0 头部长度解析",
                NL.join([
                    "  const uint32_t sec_num =",
                    "      (le32(fw + 24) >> r::FWHDR_SEC_NUM_SH) & r::FWHDR_SEC_NUM_MSK; /* dword6 */",
                    "  const uint32_t hdr_len =",
                    "      (le32(fw + 12) >> r::FWHDR_FWHDR_SZ_SH) & r::FWHDR_FWHDR_SZ_MSK; /* dw3 */",
                    "  const uint32_t dyn_hdr_en =",
                    "      (le32(fw + 28) >> r::FWHDR_FW_DYN_HDR_SH) & r::FWHDR_FW_DYN_HDR_MSK; /*dw7*/",
                    "  const uint32_t dynamic_hdr_len =",
                    "      dyn_hdr_en ? (hdr_len - (r::FWHDR_HDR_LEN + sec_num * r::FWHDR_SECTION_LEN))",
                    "                 : 0;",
                ]),
                NL.join([
                    "  const uint32_t sec_num =",
                    "      (le32(fw + 24) >> r::FWHDR_SEC_NUM_SH) & r::FWHDR_SEC_NUM_MSK; /* dword6 */",
                    "  const uint32_t base_hdr_len =",
                    "      r::FWHDR_HDR_LEN + sec_num * r::FWHDR_SECTION_LEN;",
                    "  const uint32_t raw_hdr_sz =",
                    "      (le32(fw + 12) >> r::FWHDR_FWHDR_SZ_SH) & r::FWHDR_FWHDR_SZ_MSK; /* dw3 */",
                    "  const uint32_t dyn_hdr_en =",
                    "      (le32(fw + 28) >> r::FWHDR_FW_DYN_HDR_SH) & r::FWHDR_FW_DYN_HDR_MSK; /*dw7*/",
                    "  const uint32_t hdr_len =",
                    "      (_variant == ChipVariant::C8852A && !dyn_hdr_en) ? base_hdr_len : raw_hdr_sz;",
                    "  const uint32_t dynamic_hdr_len =",
                    "      (dyn_hdr_en && hdr_len > base_hdr_len) ? (hdr_len - base_hdr_len) : 0;",
                ]),
            ),
            (
                "mac_fwdl 8852A 安全段保持真实长度",
                NL.join([
                    "      if (_variant == ChipVariant::C8852C && (mssc & 0xff) == 0xff) {",
                    "        /* 8852C MSS key-pool format: keep the real section length; the trailing",
                    "         * mss size is read from the key-pool header after the loop. */",
                    "        keypool_fmt = true;",
                    "        sec_sec_len = sec_len;",
                    "      } else {",
                    "        /* 8852B: forced 2048 body + mssc appended SIGLEN signatures. */",
                    "        sec_len = 2048;",
                    "        sec_sec_len = 2048;",
                    "        total_mss_bytes += mssc * r::FWDL_SECURITY_SIGLEN;",
                    "      }",
                ]),
                NL.join([
                    "      if (_variant == ChipVariant::C8852C && (mssc & 0xff) == 0xff) {",
                    "        /* 8852C MSS key-pool format: keep the real section length; the trailing",
                    "         * mss size is read from the key-pool header after the loop. */",
                    "        keypool_fmt = true;",
                    "        sec_sec_len = sec_len;",
                    "      } else if (_variant == ChipVariant::C8852A) {",
                    "        /* 8852A V0 安全段保留头中声明的真实长度（例如 960 B） */",
                    "        sec_sec_len = sec_len;",
                    "        total_mss_bytes += mssc * r::FWDL_SECURITY_SIGLEN;",
                    "      } else {",
                    "        /* 8852B: forced 2048 body + mssc appended SIGLEN signatures. */",
                    "        sec_len = 2048;",
                    "        sec_sec_len = 2048;",
                    "        total_mss_bytes += mssc * r::FWDL_SECURITY_SIGLEN;",
                    "      }",
                ]),
            ),
            (
                "mac_fwdl MSS 签名补丁体长度",
                NL.join([
                    "    } else {",
                    "      sig = bin_ptr + mss_idx * r::FWDL_SECURITY_SIGLEN;",
                    "      body_len = 2048;",
                    "    }",
                ]),
                NL.join([
                    "    } else {",
                    "      sig = bin_ptr + mss_idx * r::FWDL_SECURITY_SIGLEN;",
                    "      body_len = (_variant == ChipVariant::C8852A) ? sec_sec_len : 2048;",
                    "    }",
                ]),
            ),
            (
                "download_firmware 8852A 镜像选择",
                NL.join([
                    "#if defined(DEVOURER_HAVE_KESTREL_8852B)",
                    "  if (_variant != ChipVariant::C8852C) {",
                ]),
                NL.join([
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    if (cut >= 2) {",
                    "      fw = array_8852a_ccv_nic;",
                    "      len = array_8852a_ccv_nic_len;",
                    '      img = "8852a_ccv_nic";',
                    "    } else {",
                    "      fw = array_8852a_cbv_nic;",
                    "      len = array_8852a_cbv_nic_len;",
                    '      img = "8852a_cbv_nic";',
                    "    }",
                    "  }",
                    "#endif",
                    "#if defined(DEVOURER_HAVE_KESTREL_8852B)",
                    "  if (_variant == ChipVariant::C8852B) {",
                ]),
            ),
        ],
    )


def patch_hal_kestrel(devourer_dir: pathlib.Path) -> None:
    """在 HalKestrel.{h,cpp} 中注入完整的 RTL8852AE 硬件初始化与运行路径。"""
    # 1. HalKestrel.h
    _apply_edits(
        devourer_dir / "src" / "kestrel" / "HalKestrel.h",
        "power_on_8852a",
        [
            (
                "init_sounding 日志文案",
                '                  _variant == ChipVariant::C8852C ? "8852C" : "8852B");',
                '                  _variant == ChipVariant::C8852A ? "8852A" : (_variant == ChipVariant::C8852C ? "8852C" : "8852B"));',
            ),
            (
                "power_on_8852a 与 MDIO Gen2 声明",
                NL.join([
                    "  bool power_on_8852c();",
                    "",
                    "  bool usb_pre_init();",
                    "  void usb_init(); /* runtime USB init (endpoint NUMP/burst) — usb_init_8852b */",
                    "  /* pcie_pre_init pieces (rtw89 pci.c, 8852B and 8852C branches). */",
                    "  void pcie_disable_eq();",
                    "  bool pcie_mdio_read16(uint8_t addr, uint16_t &val);",
                    "  bool pcie_mdio_write16_mask(uint8_t addr, uint16_t mask, uint16_t data);",
                ]),
                NL.join([
                    "  bool power_on_8852c();",
                    "  bool power_on_8852a();",
                    "",
                    "  bool usb_pre_init();",
                    "  void usb_init(); /* runtime USB init (endpoint NUMP/burst) — usb_init_8852b */",
                    "  /* pcie_pre_init pieces (rtw89 pci.c, 8852A, 8852B and 8852C branches). */",
                    "  void pcie_disable_eq();",
                    "  bool pcie_mdio_read16(uint8_t addr, uint16_t &val, bool gen2 = false);",
                    "  bool pcie_mdio_write16_mask(uint8_t addr, uint16_t mask, uint16_t data,",
                    "                              bool gen2 = false);",
                ]),
            ),
            (
                "8852A phycap 缓存字段",
                NL.join([
                    "  std::array<uint8_t, 2048> _efuse_log_map{}; /* parsed logical efuse shadow */",
                    "  bool _efuse_valid = false;                  /* autoload OK + map populated */",
                ]),
                NL.join([
                    "  std::array<uint8_t, 2048> _efuse_log_map{}; /* parsed logical efuse shadow */",
                    "  bool _efuse_valid = false;                  /* autoload OK + map populated */",
                    "  std::array<uint8_t, 128> _phycap_8852a{};   /* 8852A 物理 EFUSE 0x580..0x5FF */",
                    "  bool _phycap_8852a_valid = false;",
                ]),
            ),
        ],
    )

    # 2. HalKestrel.cpp
    _apply_edits(
        devourer_dir / "src" / "kestrel" / "HalKestrel.cpp",
        "power_on_8852a",
        [
            (
                "包含 rtl8852a_phy.h",
                NL.join([
                    '#include "kestrel_halbb_glue.h" /* vendored halbb-G6 BB bring-up (C) */',
                    '#include "kestrel_halrf_glue.h" /* vendored halrf-G6 RF cals (C) */',
                ]),
                NL.join([
                    '#include "kestrel_halbb_glue.h" /* vendored halbb-G6 BB bring-up (C) */',
                    '#include "kestrel_halrf_glue.h" /* vendored halrf-G6 RF cals (C) */',
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    '#include "rtl8852a_phy.h"',
                    "#endif",
                ]),
            ),
            (
                "pcie_mdio_read16/write16_mask 支持 Gen1/Gen2",
                NL.join([
                    "bool HalKestrel::pcie_mdio_read16(uint8_t addr, uint16_t &val) {",
                    "  _device.rtw_write8(r::R_AX_MDIO_CFG, static_cast<uint8_t>(addr & 0x1Fu));",
                    "  uint16_t cfg = _device.rtw_read16(r::R_AX_MDIO_CFG);",
                    "  const uint16_t page = (addr < 0x20) ? r::MDIO_PG0_G1 : r::MDIO_PG1_G1;",
                    "  cfg = static_cast<uint16_t>((cfg & ~r::B_AX_MDIO_PHY_ADDR_MSK) |",
                    "                              (page << r::B_AX_MDIO_PHY_ADDR_SH));",
                    "  _device.rtw_write16(r::R_AX_MDIO_CFG, cfg);",
                    "  _device.rtw_write16(r::R_AX_MDIO_CFG,",
                    "                      static_cast<uint16_t>(cfg | r::B_AX_MDIO_RFLAG));",
                    "  for (int i = 0; i < 200; ++i) {",
                    "    if (!(_device.rtw_read16(r::R_AX_MDIO_CFG) & r::B_AX_MDIO_RFLAG)) {",
                    "      val = _device.rtw_read16(r::R_AX_MDIO_RDATA);",
                    "      return true;",
                    "    }",
                    "    delay_us(10);",
                    "  }",
                    '  _logger->error("Kestrel PCIe: MDIO R16 0x{:02x} timeout", addr);',
                    "  return false;",
                    "}",
                    "",
                    "bool HalKestrel::pcie_mdio_write16_mask(uint8_t addr, uint16_t mask,",
                    "                                        uint16_t data) {",
                    "  uint16_t cur = 0;",
                    "  if (!pcie_mdio_read16(addr, cur))",
                    "    return false;",
                    "  unsigned shift = 0;",
                    "  uint16_t m = mask;",
                    "  while (m && (m & 1u) == 0) {",
                    "    m >>= 1;",
                    "    ++shift;",
                    "  }",
                    "  const uint16_t next =",
                    "      static_cast<uint16_t>((cur & ~mask) | ((data << shift) & mask));",
                    "  _device.rtw_write16(r::R_AX_MDIO_WDATA, next);",
                    "  _device.rtw_write8(r::R_AX_MDIO_CFG, static_cast<uint8_t>(addr & 0x1Fu));",
                    "  uint16_t cfg = _device.rtw_read16(r::R_AX_MDIO_CFG);",
                    "  const uint16_t page = (addr < 0x20) ? r::MDIO_PG0_G1 : r::MDIO_PG1_G1;",
                ]),
                NL.join([
                    "bool HalKestrel::pcie_mdio_read16(uint8_t addr, uint16_t &val, bool gen2) {",
                    "  _device.rtw_write8(r::R_AX_MDIO_CFG, static_cast<uint8_t>(addr & 0x1Fu));",
                    "  uint16_t cfg = _device.rtw_read16(r::R_AX_MDIO_CFG);",
                    "  const uint16_t page = gen2 ? ((addr < 0x20) ? r::MDIO_PG0_G2 : r::MDIO_PG1_G2)",
                    "                             : ((addr < 0x20) ? r::MDIO_PG0_G1 : r::MDIO_PG1_G1);",
                    "  cfg = static_cast<uint16_t>((cfg & ~r::B_AX_MDIO_PHY_ADDR_MSK) |",
                    "                              (page << r::B_AX_MDIO_PHY_ADDR_SH));",
                    "  _device.rtw_write16(r::R_AX_MDIO_CFG, cfg);",
                    "  _device.rtw_write16(r::R_AX_MDIO_CFG,",
                    "                      static_cast<uint16_t>(cfg | r::B_AX_MDIO_RFLAG));",
                    "  for (int i = 0; i < 200; ++i) {",
                    "    if (!(_device.rtw_read16(r::R_AX_MDIO_CFG) & r::B_AX_MDIO_RFLAG)) {",
                    "      val = _device.rtw_read16(r::R_AX_MDIO_RDATA);",
                    "      return true;",
                    "    }",
                    "    delay_us(10);",
                    "  }",
                    '  _logger->error("Kestrel PCIe: MDIO R16 0x{:02x} (gen{}) timeout", addr,',
                    "                 gen2 ? 2 : 1);",
                    "  return false;",
                    "}",
                    "",
                    "bool HalKestrel::pcie_mdio_write16_mask(uint8_t addr, uint16_t mask,",
                    "                                        uint16_t data, bool gen2) {",
                    "  uint16_t cur = 0;",
                    "  if (!pcie_mdio_read16(addr, cur, gen2))",
                    "    return false;",
                    "  unsigned shift = 0;",
                    "  uint16_t m = mask;",
                    "  while (m && (m & 1u) == 0) {",
                    "    m >>= 1;",
                    "    ++shift;",
                    "  }",
                    "  const uint16_t next =",
                    "      static_cast<uint16_t>((cur & ~mask) | ((data << shift) & mask));",
                    "  _device.rtw_write16(r::R_AX_MDIO_WDATA, next);",
                    "  _device.rtw_write8(r::R_AX_MDIO_CFG, static_cast<uint8_t>(addr & 0x1Fu));",
                    "  uint16_t cfg = _device.rtw_read16(r::R_AX_MDIO_CFG);",
                    "  const uint16_t page = gen2 ? ((addr < 0x20) ? r::MDIO_PG0_G2 : r::MDIO_PG1_G2)",
                    "                             : ((addr < 0x20) ? r::MDIO_PG0_G1 : r::MDIO_PG1_G1);",
                ]),
            ),
            (
                "pcie_poll_dma_idle / pcie_clr_idx_all / pcie_mode_op / pcie_ctrl_txdma_ch",
                NL.join([
                    "  if (_variant != ChipVariant::C8852C) {",
                    "    return idle(r::R_AX_PCIE_DMA_BUSY1, r::PCIE_DMA_BUSY1_CHANS_8852B,",
                    '                "txdma ch") &&',
                    '           idle(r::R_AX_PCIE_DMA_BUSY1, r::PCIE_DMA_BUSY1_RX, "rxdma");',
                    "  }",
                    "  return idle(r::R_AX_HAXI_DMA_BUSY1, r::HAXI_DMA_BUSY1_CHANS, \"txdma ch\") &&",
                    "         idle(r::R_AX_HAXI_DMA_BUSY2, r::HAXI_DMA_BUSY2_CHANS, \"txdma ch10/11\") &&",
                    "         idle(r::R_AX_HAXI_DMA_BUSY3, r::HAXI_DMA_BUSY3_RX, \"rxdma\");",
                    "}",
                    "",
                    "void HalKestrel::pcie_clr_idx_all() {",
                    "  /* rtw89_pci_clr_idx_all_ax. */",
                    "  set32(r::R_AX_TXBD_RWPTR_CLR1, r::TXBD_RWPTR_CLR1_ALL);",
                    "  if (_variant != ChipVariant::C8852C) {",
                    "    set32(r::R_AX_RXBD_RWPTR_CLR, r::RXBD_RWPTR_CLR_ALL);",
                    "    return;",
                    "  }",
                    "  set32(r::R_AX_TXBD_RWPTR_CLR2_V1, r::TXBD_RWPTR_CLR2_ALL);",
                    "  set32(r::R_AX_RXBD_RWPTR_CLR_V1, r::RXBD_RWPTR_CLR_ALL);",
                    "}",
                    "",
                    "void HalKestrel::pcie_mode_op() {",
                    "  /* rtw89_pci_mode_op. */",
                    "  if (_variant != ChipVariant::C8852C) {",
                    "    clr32(r::R_AX_PCIE_INIT_CFG1, r::B_AX_RXBD_MODE);",
                    "    field32(r::R_AX_PCIE_INIT_CFG1, r::MAC_AX_TX_BURST_2048B,",
                    "            r::B_AX_PCIE_MAX_TXDMA_MSK, r::B_AX_PCIE_MAX_TXDMA_SH);",
                    "    field32(r::R_AX_PCIE_INIT_CFG1, r::MAC_AX_RX_BURST_128B,",
                    "            r::B_AX_PCIE_MAX_RXDMA_MSK, r::B_AX_PCIE_MAX_RXDMA_SH);",
                    "    set32(r::R_AX_PCIE_INIT_CFG1, r::B_AX_LATENCY_CONTROL);",
                    "    field32(r::R_AX_PCIE_EXP_CTRL, r::MAC_AX_TAG_NUM_8, r::B_AX_MAX_TAG_NUM_MSK,",
                    "            r::B_AX_MAX_TAG_NUM_SH);",
                    "    field32(r::R_AX_PCIE_INIT_CFG2, r::MAC_AX_WD_DMA_INTVL_256NS,",
                    "            r::B_AX_WD_ITVL_IDLE_MSK, r::B_AX_WD_ITVL_IDLE_SH);",
                    "    field32(r::R_AX_PCIE_INIT_CFG2, r::MAC_AX_WD_DMA_INTVL_256NS,",
                    "            r::B_AX_WD_ITVL_ACT_MSK, r::B_AX_WD_ITVL_ACT_SH);",
                    "    return;",
                    "  }",
                ]),
                NL.join([
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    return idle(r::R_AX_PCIE_DMA_BUSY1, r::PCIE_DMA_BUSY1_CHANS_8852A,",
                    '                "txdma ch") &&',
                    "           idle(r::R_AX_PCIE_DMA_BUSY2, r::PCIE_DMA_BUSY2_CHANS_8852A,",
                    '                "txdma ch10/11") &&',
                    '           idle(r::R_AX_PCIE_DMA_BUSY1, r::PCIE_DMA_BUSY1_RX, "rxdma");',
                    "  }",
                    "  if (_variant != ChipVariant::C8852C) {",
                    "    return idle(r::R_AX_PCIE_DMA_BUSY1, r::PCIE_DMA_BUSY1_CHANS_8852B,",
                    '                "txdma ch") &&',
                    '           idle(r::R_AX_PCIE_DMA_BUSY1, r::PCIE_DMA_BUSY1_RX, "rxdma");',
                    "  }",
                    "  return idle(r::R_AX_HAXI_DMA_BUSY1, r::HAXI_DMA_BUSY1_CHANS, \"txdma ch\") &&",
                    "         idle(r::R_AX_HAXI_DMA_BUSY2, r::HAXI_DMA_BUSY2_CHANS, \"txdma ch10/11\") &&",
                    "         idle(r::R_AX_HAXI_DMA_BUSY3, r::HAXI_DMA_BUSY3_RX, \"rxdma\");",
                    "}",
                    "",
                    "void HalKestrel::pcie_clr_idx_all() {",
                    "  /* rtw89_pci_clr_idx_all_ax. */",
                    "  set32(r::R_AX_TXBD_RWPTR_CLR1, r::TXBD_RWPTR_CLR1_ALL);",
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    set32(r::R_AX_TXBD_RWPTR_CLR2, r::TXBD_RWPTR_CLR2_ALL);",
                    "    set32(r::R_AX_RXBD_RWPTR_CLR, r::RXBD_RWPTR_CLR_ALL);",
                    "    return;",
                    "  }",
                    "  if (_variant != ChipVariant::C8852C) {",
                    "    set32(r::R_AX_RXBD_RWPTR_CLR, r::RXBD_RWPTR_CLR_ALL);",
                    "    return;",
                    "  }",
                    "  set32(r::R_AX_TXBD_RWPTR_CLR2_V1, r::TXBD_RWPTR_CLR2_ALL);",
                    "  set32(r::R_AX_RXBD_RWPTR_CLR_V1, r::RXBD_RWPTR_CLR_ALL);",
                    "}",
                    "",
                    "void HalKestrel::pcie_mode_op() {",
                    "  /* rtw89_pci_mode_op. */",
                    "  if (_variant != ChipVariant::C8852C) {",
                    "    if (_variant == ChipVariant::C8852A && read_cut() == 1)",
                    "      set32(r::R_AX_PCIE_INIT_CFG1,",
                    "            r::B_AX_TX_TRUNC_MODE | r::B_AX_RX_TRUNC_MODE);",
                    "    clr32(r::R_AX_PCIE_INIT_CFG1, r::B_AX_RXBD_MODE);",
                    "    field32(r::R_AX_PCIE_INIT_CFG1, r::MAC_AX_TX_BURST_2048B,",
                    "            r::B_AX_PCIE_MAX_TXDMA_MSK, r::B_AX_PCIE_MAX_TXDMA_SH);",
                    "    field32(r::R_AX_PCIE_INIT_CFG1, r::MAC_AX_RX_BURST_128B,",
                    "            r::B_AX_PCIE_MAX_RXDMA_MSK, r::B_AX_PCIE_MAX_RXDMA_SH);",
                    "    set32(r::R_AX_PCIE_INIT_CFG1, r::B_AX_LATENCY_CONTROL);",
                    "    field32(r::R_AX_PCIE_EXP_CTRL, r::MAC_AX_TAG_NUM_8, r::B_AX_MAX_TAG_NUM_MSK,",
                    "            r::B_AX_MAX_TAG_NUM_SH);",
                    "    field32(r::R_AX_PCIE_INIT_CFG2, r::MAC_AX_WD_DMA_INTVL_256NS,",
                    "            r::B_AX_WD_ITVL_IDLE_MSK, r::B_AX_WD_ITVL_IDLE_SH);",
                    "    field32(r::R_AX_PCIE_INIT_CFG2, r::MAC_AX_WD_DMA_INTVL_256NS,",
                    "            r::B_AX_WD_ITVL_ACT_MSK, r::B_AX_WD_ITVL_ACT_SH);",
                    "    if (_variant == ChipVariant::C8852A) {",
                    "      set32(r::R_AX_TX_ADDRESS_INFO_MODE_SETTING, r::B_AX_HOST_ADDR_INFO_8B_SEL);",
                    "      clr32(r::R_AX_PKTIN_SETTING, r::B_AX_WD_ADDR_INFO_LENGTH);",
                    "    }",
                    "    return;",
                    "  }",
                ]),
            ),
            (
                "pcie_ctrl_txdma_ch 8852A 双停止寄存器",
                NL.join([
                    "void HalKestrel::pcie_ctrl_txdma_ch(bool enable) {",
                    "  /* rtw89_pci_ctrl_txdma_ch_ax. */",
                    "  if (_variant != ChipVariant::C8852C) {",
                ]),
                NL.join([
                    "void HalKestrel::pcie_ctrl_txdma_ch(bool enable) {",
                    "  /* rtw89_pci_ctrl_txdma_ch_ax. */",
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    if (enable) {",
                    "      clr32(r::R_AX_PCIE_DMA_STOP1, r::PCIE_DMA_STOP1_CHANS_8852A);",
                    "      clr32(r::R_AX_PCIE_DMA_STOP2, r::PCIE_DMA_STOP2_CHANS_8852A);",
                    "    } else {",
                    "      set32(r::R_AX_PCIE_DMA_STOP1, r::PCIE_DMA_STOP1_CHANS_8852A);",
                    "      set32(r::R_AX_PCIE_DMA_STOP2, r::PCIE_DMA_STOP2_CHANS_8852A);",
                    "    }",
                    "    return;",
                    "  }",
                    "  if (_variant != ChipVariant::C8852C) {",
                ]),
            ),
            (
                "pcie_pre_init 8852A 分支",
                NL.join([
                    "  if (!_device.ltr_allowed())",
                    "    pcie_ltr_silence();",
                    "  if (_variant != ChipVariant::C8852C) {",
                ]),
                NL.join([
                    "  if (!_device.ltr_allowed())",
                    "    pcie_ltr_silence();",
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    set32(r::R_AX_PCIE_INIT_CFG1, r::B_AX_DIS_RXDMA_PRE);      /* rxdma_prefth */",
                    "    clr32(r::R_AX_PCIE_PS_CTRL, r::B_AX_L1OFF_PWR_OFF_EN);     /* l1off_pwroff */",
                    "    /* deglitch 与 l2_rxen_lat（Gen1 + Gen2 MDIO） */",
                    "    if (!pcie_mdio_write16_mask(r::RAC_ANA24, r::B_AX_DEGLITCH, 0, false) ||",
                    "        !pcie_mdio_write16_mask(r::RAC_ANA24, r::B_AX_DEGLITCH, 0, true) ||",
                    "        !pcie_mdio_write16_mask(r::RAC_ANA26, r::B_AX_RXEN, 0, false) ||",
                    "        !pcie_mdio_write16_mask(r::RAC_ANA26, r::B_AX_RXEN, 0, true))",
                    "      return false;",
                    "    clr32(r::R_AX_SYS_PW_CTRL, r::B_AX_PSUS_OFF_CAPC_EN);      /* aphy_pwrcut */",
                    "    set32(r::R_AX_SYS_SDIO_CTRL, r::B_AX_PCIE_DIS_L2_CTRL_LDO_HCI); /* hci_ldo */",
                    "    clr32(r::R_AX_SYS_SDIO_CTRL, r::B_AX_PCIE_DIS_WLSUS_AFT_PDN);",
                    "    set32(r::R_AX_HCI_OPT_CTRL, r::B_AX_WAKE_CTRL);            /* power_wake */",
                    "    clr32(r::R_AX_PCIE_EXP_CTRL, r::B_AX_SIC_EN_FORCE_CLKREQ); /* set_sic */",
                    "    uint32_t lbc = _device.rtw_read32(r::R_AX_LBC_WATCHDOG);",
                    "    lbc = r::set_clr_word(lbc, r::MAC_AX_LBC_TMR_2MS, r::B_AX_LBC_TIMER_MSK,",
                    "                          r::B_AX_LBC_TIMER_SH);",
                    "    lbc |= r::B_AX_LBC_FLAG | r::B_AX_LBC_EN;",
                    "    _device.rtw_write32(r::R_AX_LBC_WATCHDOG, lbc);",
                    "    set32(r::R_AX_PCIE_DBG_CTRL,",
                    "          r::B_AX_ASFF_FULL_NO_STK | r::B_AX_EN_STUCK_DBG);",
                    "    set32(r::R_AX_PCIE_EXP_CTRL, r::B_AX_EN_CHKDSC_NO_RX_STUCK);",
                    "    set32(r::R_AX_PCIE_INIT_CFG1,",
                    "          r::B_AX_PCIE_TXRST_KEEP_REG | r::B_AX_PCIE_RXRST_KEEP_REG);",
                    "  } else if (_variant != ChipVariant::C8852C) {",
                ]),
            ),
            (
                "pcie_init 与 pcie_deinit 8852A LTR 与 8B addr_info",
                NL.join([
                    "  if (!ok)",
                    '    _logger->warn("Kestrel PCIe: LTR could not be {} — registers unreadable",',
                    '                  allowed ? "enabled" : "silenced");',
                    "  pcie_ctrl_txdma_ch(true);",
                    "  clr32(r::R_AX_HAXI_DMA_STOP1, r::B_AX_STOP_WPDMA | r::B_AX_STOP_PCIEIO);",
                    '  _logger->info("Kestrel PCIe: post-init done (LTR {}, all TX channels open)",',
                    "                ltr);",
                    "}",
                    "",
                    "void HalKestrel::pcie_deinit() {",
                    "  /* rtw89_pci_ops_deinit: LTR off, DMA stopped, indices cleared. The rtw89",
                    "   * off path itself requests an idle LTR, so a host-forbidden function is",
                    "   * silenced instead. */",
                    "  if (_device.ltr_allowed())",
                    "    pcie_ltr_set(false);",
                    "  else",
                    "    pcie_ltr_silence();",
                ]),
                NL.join([
                    "  if (!ok)",
                    '    _logger->warn("Kestrel PCIe: LTR could not be {} — registers unreadable",',
                    '                  allowed ? "enabled" : "silenced");',
                    "  if (allowed && ok && _variant == ChipVariant::C8852A)",
                    "    set32(r::R_AX_LTR_CTRL_0, r::B_AX_APP_LTR_ACT);",
                    "  if (_variant != ChipVariant::C8852C) {",
                    "    set32(r::R_AX_TX_ADDRESS_INFO_MODE_SETTING, r::B_AX_HOST_ADDR_INFO_8B_SEL);",
                    "    clr32(r::R_AX_PKTIN_SETTING, r::B_AX_WD_ADDR_INFO_LENGTH);",
                    "  }",
                    "  pcie_ctrl_txdma_ch(true);",
                    "  clr32(r::R_AX_HAXI_DMA_STOP1, r::B_AX_STOP_WPDMA | r::B_AX_STOP_PCIEIO);",
                    '  _logger->info("Kestrel PCIe: post-init done (LTR {}, all TX channels open)",',
                    "                ltr);",
                    "}",
                    "",
                    "void HalKestrel::pcie_deinit() {",
                    "  /* rtw89_pci_ops_deinit: LTR off, DMA stopped, indices cleared. The rtw89",
                    "   * off path itself requests an idle LTR, so a host-forbidden function is",
                    "   * silenced instead. */",
                    "  if (_device.ltr_allowed()) {",
                    "    if (_variant == ChipVariant::C8852A)",
                    "      set32(r::R_AX_LTR_CTRL_0, r::B_AX_APP_LTR_IDLE);",
                    "    pcie_ltr_set(false);",
                    "  } else {",
                    "    pcie_ltr_silence();",
                    "  }",
                ]),
            ),
            (
                "power_on_8852a 实现与分发",
                NL.join([
                    "  if (_variant == ChipVariant::C8852C)",
                    "    return power_on_8852c();",
                ]),
                NL.join([
                    "  if (_variant == ChipVariant::C8852A)",
                    "    return power_on_8852a();",
                    "  if (_variant == ChipVariant::C8852C)",
                    "    return power_on_8852c();",
                ]),
            ),
            (
                "power_on_8852a 函数体",
                "void HalKestrel::mac_sys_init() {",
                NL.join([
                    "bool HalKestrel::power_on_8852a() {",
                    "  /* 严格对照 Linux v6.12 rtw8852a.c rtw8852a_pwron PCIe 字节序列。 */",
                    "  auto w8m = [&](uint16_t reg, uint8_t msk, uint8_t val) {",
                    "    const uint8_t cur = _device.rtw_read8(reg);",
                    "    _device.rtw_write8(reg, static_cast<uint8_t>((cur & ~msk) | (val & msk)));",
                    "  };",
                    "  auto poll8 = [&](uint16_t reg, uint8_t msk, uint8_t expect) -> bool {",
                    "    for (uint32_t cnt = r::PWR_POLL_CNT; cnt != 0; --cnt) {",
                    "      if ((_device.rtw_read8(reg) & msk) == expect)",
                    "        return true;",
                    "      delay_us(r::PWR_POLL_DLY_US);",
                    "    }",
                    '    _logger->error("Kestrel 8852A: power-on poll timeout 0x{:04x} "',
                    '                   "(msk=0x{:02x} expect=0x{:02x} got=0x{:02x})",',
                    "                   reg, msk, expect, _device.rtw_read8(reg));",
                    "    return false;",
                    "  };",
                    "  const uint8_t cut = read_cut();",
                    "  if (cut == 1) /* CBV */",
                    "    w8m(0x00C6, 1u << 6, 1u << 6);",
                    "  w8m(0x0005, (1u << 4) | (1u << 3), 0);",
                    "  w8m(0x0005, 1u << 7, 0);",
                    "  w8m(0x0005, 1u << 2, 0);",
                    "  if (!poll8(0x0006, 1u << 1, 1u << 1))",
                    "    return false;",
                    "  w8m(0x0006, 1u << 0, 1u << 0);",
                    "  w8m(0x0005, 1u << 0, 1u << 0);",
                    "  if (!poll8(0x0005, 1u << 0, 0))",
                    "    return false;",
                    "  /* 平台复位脉冲 1->0->1->0->1 */",
                    "  w8m(0x0088, 1u << 0, 1u << 0);",
                    "  w8m(0x0088, 1u << 0, 0);",
                    "  w8m(0x0088, 1u << 0, 1u << 0);",
                    "  w8m(0x0088, 1u << 0, 0);",
                    "  w8m(0x0088, 1u << 0, 1u << 0);",
                    "  /* 关闭 CMAC1（仅运行 CMAC0） */",
                    "  w8m(0x0083, 1u << 6, 0);",
                    "  w8m(0x0080, 1u << 5, 1u << 5);",
                    "  w8m(0x0024, 0x1Fu, 0);",
                    "  w8m(0x02A0, 1u << 1, 1u << 1);",
                    "  w8m(0x02A2, (1u << 7) | (1u << 6) | (1u << 5), 0);",
                    "  w8m(0x0071, 1u << 4, 0); /* PCIe */",
                    "  if (cut == 0) { /* CAV */",
                    "    w8m(0x0010, 1u << 2, 1u << 2);",
                    "    w8m(0x02A0, (1u << 7) | (1u << 6), 0);",
                    "  }",
                    "  set32(r::R_AX_DMAC_FUNC_EN, 0x7FFF8000u);",
                    "  set32(r::R_AX_CMAC_FUNC_EN, 0x7000803Fu);",
                    '  _logger->info("Kestrel: MAC powered on (8852A PCIe sequence, cut={})", cut);',
                    "  return true;",
                    "}",
                    "",
                    "void HalKestrel::mac_sys_init() {",
                ]),
            ),
            (
                "mac_sys_init 设置 8852A DMAC_CLK_EN",
                NL.join([
                    "  set32(r::R_AX_DMAC_FUNC_EN, 0xFFFF8000u);",
                    "  /* cmac_func_en(band0, EN) (init.c:219): clock enables on CK_EN first, then",
                ]),
                NL.join([
                    "  set32(r::R_AX_DMAC_FUNC_EN, 0xFFFF8000u);",
                    "  if (_variant == ChipVariant::C8852A)",
                    "    _device.rtw_write32(r::R_AX_DMAC_CLK_EN, r::DMAC_CLK_EN_BITS_8852A);",
                    "  /* cmac_func_en(band0, EN) (init.c:219): clock enables on CK_EN first, then",
                ]),
            ),
            (
                "dle_init_nic 8852A PCIe SCC 配额",
                NL.join([
                    "  const bool pc = c && _pcie;",
                    "  const bool pb = !c && _pcie;",
                    "  const uint16_t wde_lnk = pc   ? r::PCIE_SCC_WDE_LNK_PAGE_8852C",
                    "                           : pb ? r::PCIE_SCC_WDE_LNK_PAGE_8852B",
                    "                           : c  ? r::SCC_WDE_LNK_PAGE_8852C",
                    "                                : r::SCC_WDE_LNK_PAGE;",
                    "  const uint16_t wde_unlnk = pc   ? r::PCIE_SCC_WDE_UNLNK_PAGE_8852C",
                    "                             : pb ? r::PCIE_SCC_WDE_UNLNK_PAGE_8852B",
                    "                             : c  ? r::SCC_WDE_UNLNK_PAGE_8852C",
                    "                                  : r::SCC_WDE_UNLNK_PAGE;",
                    "  const uint16_t ple_lnk = pc   ? r::PCIE_SCC_PLE_LNK_PAGE_8852C",
                    "                           : pb ? r::PCIE_SCC_PLE_LNK_PAGE_8852B",
                    "                           : c  ? r::SCC_PLE_LNK_PAGE_8852C",
                    "                                : r::SCC_PLE_LNK_PAGE;",
                    "  const uint16_t wde_hif = pc   ? r::PCIE_SCC_WDE_QT_HIF_8852C",
                    "                           : pb ? r::PCIE_SCC_WDE_QT_HIF_8852B",
                    "                           : c  ? r::SCC_WDE_QT_HIF_8852C",
                    "                                : r::SCC_WDE_QT_HIF;",
                    "  const uint16_t wde_wcpu = pc   ? r::PCIE_SCC_WDE_QT_WCPU_8852C",
                    "                            : pb ? r::PCIE_SCC_WDE_QT_WCPU_8852B",
                    "                            : c  ? r::SCC_WDE_QT_WCPU_8852C",
                    "                                 : r::SCC_WDE_QT_WCPU;",
                    "  const uint16_t wde_cpuio = pc   ? r::PCIE_SCC_WDE_QT_CPU_IO_8852C",
                    "                             : pb ? r::PCIE_SCC_WDE_QT_CPU_IO_8852B",
                    "                             : c  ? r::SCC_WDE_QT_CPU_IO_8852C",
                    "                                  : r::SCC_WDE_QT_CPU_IO;",
                ]),
                NL.join([
                    "  const bool pa = (_variant == ChipVariant::C8852A);",
                    "  const bool pc = c && _pcie;",
                    "  const bool pb = !c && !pa && _pcie;",
                    "  const uint16_t wde_lnk = pa   ? r::PCIE_SCC_WDE_LNK_PAGE_8852A",
                    "                           : pc ? r::PCIE_SCC_WDE_LNK_PAGE_8852C",
                    "                           : pb ? r::PCIE_SCC_WDE_LNK_PAGE_8852B",
                    "                           : c  ? r::SCC_WDE_LNK_PAGE_8852C",
                    "                                : r::SCC_WDE_LNK_PAGE;",
                    "  const uint16_t wde_unlnk = pa   ? r::PCIE_SCC_WDE_UNLNK_PAGE_8852A",
                    "                             : pc ? r::PCIE_SCC_WDE_UNLNK_PAGE_8852C",
                    "                             : pb ? r::PCIE_SCC_WDE_UNLNK_PAGE_8852B",
                    "                             : c  ? r::SCC_WDE_UNLNK_PAGE_8852C",
                    "                                  : r::SCC_WDE_UNLNK_PAGE;",
                    "  const uint16_t ple_lnk = pa   ? r::PCIE_SCC_PLE_LNK_PAGE_8852A",
                    "                           : pc ? r::PCIE_SCC_PLE_LNK_PAGE_8852C",
                    "                           : pb ? r::PCIE_SCC_PLE_LNK_PAGE_8852B",
                    "                           : c  ? r::SCC_PLE_LNK_PAGE_8852C",
                    "                                : r::SCC_PLE_LNK_PAGE;",
                    "  const uint16_t wde_hif = pa   ? r::PCIE_SCC_WDE_QT_HIF_8852A",
                    "                           : pc ? r::PCIE_SCC_WDE_QT_HIF_8852C",
                    "                           : pb ? r::PCIE_SCC_WDE_QT_HIF_8852B",
                    "                           : c  ? r::SCC_WDE_QT_HIF_8852C",
                    "                                : r::SCC_WDE_QT_HIF;",
                    "  const uint16_t wde_wcpu = pa   ? r::PCIE_SCC_WDE_QT_WCPU_8852A",
                    "                            : pc ? r::PCIE_SCC_WDE_QT_WCPU_8852C",
                    "                            : pb ? r::PCIE_SCC_WDE_QT_WCPU_8852B",
                    "                            : c  ? r::SCC_WDE_QT_WCPU_8852C",
                    "                                 : r::SCC_WDE_QT_WCPU;",
                    "  const uint16_t wde_cpuio = pa   ? r::PCIE_SCC_WDE_QT_CPU_IO_8852A",
                    "                             : pc ? r::PCIE_SCC_WDE_QT_CPU_IO_8852C",
                    "                             : pb ? r::PCIE_SCC_WDE_QT_CPU_IO_8852B",
                    "                             : c  ? r::SCC_WDE_QT_CPU_IO_8852C",
                    "                                  : r::SCC_WDE_QT_CPU_IO;",
                ]),
            ),
            (
                "dle_init_nic PLE 表选择",
                NL.join([
                    "  const uint16_t *ple_min = pb   ? r::PCIE_SCC_PLE_MIN_8852B",
                    "                            : !c ? r::SCC_PLE_MIN",
                    "                            : pc ? r::PCIE_SCC_PLE_MIN_8852C",
                    "                            : usb2 ? r::SCC_PLE_MIN_8852C_USB2",
                    "                                   : r::SCC_PLE_MIN_8852C;",
                    "  const uint16_t *ple_max = pb   ? r::PCIE_SCC_PLE_MAX_8852B",
                    "                            : !c ? r::SCC_PLE_MAX",
                    "                            : pc ? r::PCIE_SCC_PLE_MAX_8852C",
                    "                            : usb2 ? r::SCC_PLE_MAX_8852C_USB2",
                    "                                   : r::SCC_PLE_MAX_8852C;",
                    "  const int ple_qn = c ? 12 : 11; /* 8852C writes through Q11 (tx_rpt) */",
                    "  if (c || pb)",
                    '    _logger->info("Kestrel DLE: {} SCC quota = {} (RX-DMA Q6 max {})",',
                    '                  c ? "8852C" : "8852B",',
                    '                  _pcie ? "PCIe" : usb2 ? "USB2" : "USB3",',
                    "                  pb ? 229 : pc ? 1199 : usb2 ? 1646 : 178);",
                ]),
                NL.join([
                    "  const uint16_t *ple_min = pa   ? r::PCIE_SCC_PLE_MIN_8852A",
                    "                            : pb ? r::PCIE_SCC_PLE_MIN_8852B",
                    "                            : !c ? r::SCC_PLE_MIN",
                    "                            : pc ? r::PCIE_SCC_PLE_MIN_8852C",
                    "                            : usb2 ? r::SCC_PLE_MIN_8852C_USB2",
                    "                                   : r::SCC_PLE_MIN_8852C;",
                    "  const uint16_t *ple_max = pa   ? r::PCIE_SCC_PLE_MAX_8852A",
                    "                            : pb ? r::PCIE_SCC_PLE_MAX_8852B",
                    "                            : !c ? r::SCC_PLE_MAX",
                    "                            : pc ? r::PCIE_SCC_PLE_MAX_8852C",
                    "                            : usb2 ? r::SCC_PLE_MAX_8852C_USB2",
                    "                                   : r::SCC_PLE_MAX_8852C;",
                    "  const int ple_qn = c ? 12 : 11; /* 8852C writes through Q11 (tx_rpt) */",
                    "  if (c || pb || pa)",
                    '    _logger->info("Kestrel DLE: {} SCC quota = {} (RX-DMA Q6 max {})",',
                    '                  pa ? "8852A" : (c ? "8852C" : "8852B"),',
                    '                  _pcie ? "PCIe" : usb2 ? "USB2" : "USB3",',
                    "                  pa ? 1101 : pb ? 229 : pc ? 1199 : usb2 ? 1646 : 178);",
                ]),
            ),
            (
                "hfc_init_nic 8852A 双组配额",
                NL.join([
                    "  const bool pc = c && _pcie;",
                    "  const bool pb = !c && _pcie;",
                    "  const uint16_t ch_min = pc   ? r::HFC_PCIE_CH_MIN_8852C",
                    "                          : pb ? r::HFC_PCIE_CH_MIN_8852B",
                    "                          : c  ? r::HFC_NIC_CH_MIN_8852C",
                    "                               : r::HFC_NIC_CH_MIN;",
                    "  const uint16_t ch_max = pc   ? r::HFC_PCIE_CH_MAX_8852C",
                    "                          : pb ? r::HFC_PCIE_CH_MAX_8852B",
                    "                          : c  ? r::HFC_NIC_CH_MAX_8852C",
                    "                               : r::HFC_NIC_CH_MAX;",
                    "  const uint16_t pub_g0 = pc   ? r::HFC_PCIE_PUB_G0_8852C",
                    "                          : pb ? r::HFC_PCIE_PUB_G0_8852B",
                    "                          : c  ? r::HFC_NIC_PUB_G0_8852C",
                    "                               : r::HFC_NIC_PUB_G0;",
                    "  const uint16_t pub_g1 = pc   ? r::HFC_PCIE_PUB_G1_8852C",
                    "                          : pb ? r::HFC_PCIE_PUB_G1_8852B",
                    "                               : r::HFC_NIC_PUB_G1;",
                    "  const uint16_t pub_max = pc   ? r::HFC_PCIE_PUB_MAX_8852C",
                    "                           : pb ? r::HFC_PCIE_PUB_MAX_8852B",
                    "                           : c  ? r::HFC_NIC_PUB_MAX_8852C",
                    "                                : r::HFC_NIC_PUB_MAX;",
                ]),
                NL.join([
                    "  const bool pa = (_variant == ChipVariant::C8852A);",
                    "  const bool pc = c && _pcie;",
                    "  const bool pb = !c && !pa && _pcie;",
                    "  const uint16_t ch_min = pa   ? r::HFC_PCIE_CH_MIN_8852A",
                    "                          : pc ? r::HFC_PCIE_CH_MIN_8852C",
                    "                          : pb ? r::HFC_PCIE_CH_MIN_8852B",
                    "                          : c  ? r::HFC_NIC_CH_MIN_8852C",
                    "                               : r::HFC_NIC_CH_MIN;",
                    "  const uint16_t ch_max = pa   ? r::HFC_PCIE_CH_MAX_8852A",
                    "                          : pc ? r::HFC_PCIE_CH_MAX_8852C",
                    "                          : pb ? r::HFC_PCIE_CH_MAX_8852B",
                    "                          : c  ? r::HFC_NIC_CH_MAX_8852C",
                    "                               : r::HFC_NIC_CH_MAX;",
                    "  const uint16_t pub_g0 = pa   ? r::HFC_PCIE_PUB_G0_8852A",
                    "                          : pc ? r::HFC_PCIE_PUB_G0_8852C",
                    "                          : pb ? r::HFC_PCIE_PUB_G0_8852B",
                    "                          : c  ? r::HFC_NIC_PUB_G0_8852C",
                    "                               : r::HFC_NIC_PUB_G0;",
                    "  const uint16_t pub_g1 = pa   ? r::HFC_PCIE_PUB_G1_8852A",
                    "                          : pc ? r::HFC_PCIE_PUB_G1_8852C",
                    "                          : pb ? r::HFC_PCIE_PUB_G1_8852B",
                    "                               : r::HFC_NIC_PUB_G1;",
                    "  const uint16_t pub_max = pa   ? r::HFC_PCIE_PUB_MAX_8852A",
                    "                           : pc ? r::HFC_PCIE_PUB_MAX_8852C",
                    "                           : pb ? r::HFC_PCIE_PUB_MAX_8852B",
                    "                           : c  ? r::HFC_NIC_PUB_MAX_8852C",
                    "                                : r::HFC_NIC_PUB_MAX;",
                ]),
            ),
            (
                "hfc_init_nic 8852A MGQ 与组 1 通道",
                NL.join([
                    "  w(ach0, ch01);",
                    "  w(ach1, ch01);",
                    "  w(ach2, ch);",
                    "  w(ach3, ch);",
                    "  w(ch8, ch);",
                    "  w(ch9, ch);",
                    "  if (pc) {",
                    "    const uint32_t ch_g1 = ch | r::B_AX_ACH_GRP;",
                    "    w(r::R_AX_ACH4_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_ACH5_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_ACH6_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_ACH7_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_CH10_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_CH11_PAGE_CTRL_V1, ch_g1);",
                    "  }",
                ]),
                NL.join([
                    "  const uint32_t ch_mgq = pa ? min_max_grp(r::HFC_PCIE_MGQ_MIN_8852A, ch_max) : ch;",
                    "  w(ach0, ch01);",
                    "  w(ach1, ch01);",
                    "  w(ach2, ch);",
                    "  w(ach3, ch);",
                    "  w(ch8, ch_mgq);",
                    "  w(ch9, ch);",
                    "  if (pa) {",
                    "    const uint32_t ch_g1 = ch | r::B_AX_ACH_GRP;",
                    "    const uint32_t ch_mgq_g1 = ch_mgq | r::B_AX_ACH_GRP;",
                    "    w(r::R_AX_ACH4_PAGE_CTRL, ch_g1);",
                    "    w(r::R_AX_ACH5_PAGE_CTRL, ch_g1);",
                    "    w(r::R_AX_ACH6_PAGE_CTRL, ch_g1);",
                    "    w(r::R_AX_ACH7_PAGE_CTRL, ch_g1);",
                    "    w(r::R_AX_CH10_PAGE_CTRL, ch_mgq_g1);",
                    "    w(r::R_AX_CH11_PAGE_CTRL, ch_g1);",
                    "  } else if (pc) {",
                    "    const uint32_t ch_g1 = ch | r::B_AX_ACH_GRP;",
                    "    w(r::R_AX_ACH4_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_ACH5_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_ACH6_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_ACH7_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_CH10_PAGE_CTRL_V1, ch_g1);",
                    "    w(r::R_AX_CH11_PAGE_CTRL_V1, ch_g1);",
                    "  }",
                ]),
            ),
            (
                "rmac_init 8852A CH_EN=1 与 CBV 补丁",
                NL.join([
                    "  if (_variant == ChipVariant::C8852C)",
                    "    _device.rtw_write8(",
                    "        r::R_AX_RCR,",
                    "        static_cast<uint8_t>(r::set_clr_word(_device.rtw_read8(r::R_AX_RCR), 0x1,",
                    "                                             r::B_AX_CH_EN_V1_MSK,",
                    "                                             r::B_AX_CH_EN_V1_SH)));",
                    "  else",
                    "    _device.rtw_write8(",
                    "        r::R_AX_RCR,",
                    "        static_cast<uint8_t>(r::set_clr_word(_device.rtw_read8(r::R_AX_RCR), 0xF,",
                    "                                             r::B_AX_CH_EN_MSK, r::B_AX_CH_EN_SH)));",
                ]),
                NL.join([
                    "  if (_variant == ChipVariant::C8852C)",
                    "    _device.rtw_write8(",
                    "        r::R_AX_RCR,",
                    "        static_cast<uint8_t>(r::set_clr_word(_device.rtw_read8(r::R_AX_RCR), 0x1,",
                    "                                             r::B_AX_CH_EN_V1_MSK,",
                    "                                             r::B_AX_CH_EN_V1_SH)));",
                    "  else if (_variant == ChipVariant::C8852A)",
                    "    _device.rtw_write8(",
                    "        r::R_AX_RCR,",
                    "        static_cast<uint8_t>(r::set_clr_word(_device.rtw_read8(r::R_AX_RCR), 0x1,",
                    "                                             r::B_AX_CH_EN_MSK, r::B_AX_CH_EN_SH)));",
                    "  else",
                    "    _device.rtw_write8(",
                    "        r::R_AX_RCR,",
                    "        static_cast<uint8_t>(r::set_clr_word(_device.rtw_read8(r::R_AX_RCR), 0xF,",
                    "                                             r::B_AX_CH_EN_MSK, r::B_AX_CH_EN_SH)));",
                ]),
            ),
            (
                "rmac_init 8852A CBV 死锁定时器清零与 RCR BIT(12)",
                NL.join([
                    "  /* Not all vendors compute VHT SIG-B's CRC — clear the check (rmac_init tail). */",
                    "  _device.rtw_write8(",
                    "      r::R_AX_PLCP_HDR_FLTR,",
                ]),
                NL.join([
                    "  if (_variant == ChipVariant::C8852A && read_cut() == 1) {",
                    "    uint16_t dlk_cbv = _device.rtw_read16(r::R_AX_DLK_PROTECT_CTL);",
                    "    dlk_cbv = static_cast<uint16_t>(r::set_clr_word(",
                    "        dlk_cbv, 0, r::B_AX_RX_DLK_CCA_TIME_MSK, r::B_AX_RX_DLK_CCA_TIME_SH));",
                    "    _device.rtw_write16(r::R_AX_DLK_PROTECT_CTL, dlk_cbv);",
                    "    _device.rtw_write16(",
                    "        r::R_AX_RCR,",
                    "        static_cast<uint16_t>(_device.rtw_read16(r::R_AX_RCR) | (1u << 12)));",
                    "  }",
                    "  /* Not all vendors compute VHT SIG-B's CRC — clear the check (rmac_init tail). */",
                    "  _device.rtw_write8(",
                    "      r::R_AX_PLCP_HDR_FLTR,",
                ]),
            ),
            (
                "cmac_dma_init 8852A 跳过",
                NL.join([
                    "  if (_variant == ChipVariant::C8852C)",
                    "    return; /* vendor early-returns on 8852C (0xC804 is a _V1 register there) */",
                ]),
                NL.join([
                    "  if (_variant != ChipVariant::C8852B)",
                    "    return; /* Linux rtw89 仅在 8852B 系列写 R_AX_RXDMA_CTRL_0 */",
                ]),
            ),
            (
                "scheduler_init PORT_RST_TSF_ADV 仅 8852B",
                NL.join([
                    "  if (!c)",
                    "    set32(r::R_AX_SCH_EXT_CTRL, r::B_AX_PORT_RST_TSF_ADV);",
                ]),
                NL.join([
                    "  if (_variant == ChipVariant::C8852B)",
                    "    set32(r::R_AX_SCH_EXT_CTRL, r::B_AX_PORT_RST_TSF_ADV);",
                ]),
            ),
            (
                "trxptcl_init SIFS_OFDM_52A",
                NL.join([
                    "  v = r::set_clr_word(v,",
                    "                      _variant == ChipVariant::C8852C",
                    "                          ? r::WMAC_SPEC_SIFS_OFDM_52C",
                    "                          : r::WMAC_SPEC_SIFS_OFDM_52B,",
                ]),
                NL.join([
                    "  v = r::set_clr_word(v,",
                    "                      _variant == ChipVariant::C8852A",
                    "                          ? r::WMAC_SPEC_SIFS_OFDM_52A",
                    "                          : (_variant == ChipVariant::C8852C",
                    "                                 ? r::WMAC_SPEC_SIFS_OFDM_52C",
                    "                                 : r::WMAC_SPEC_SIFS_OFDM_52B),",
                ]),
            ),
            (
                "ptcl_init R_AX_AGG_LEN_VHT_0",
                NL.join([
                    "  _device.rtw_write32(r::R_AX_AMPDU_AGG_LIMIT, a);",
                    "}",
                ]),
                NL.join([
                    "  _device.rtw_write32(r::R_AX_AMPDU_AGG_LIMIT, a);",
                    "  if (_variant == ChipVariant::C8852A)",
                    "    field32(r::R_AX_AGG_LEN_VHT_0, r::AMPDU_MAX_LEN_VHT_8852A,",
                    "            r::B_AX_AMPDU_MAX_LEN_VHT_MSK, r::B_AX_AMPDU_MAX_LEN_VHT_SH);",
                    "}",
                ]),
            ),
            (
                "enable_bb_rf 与 phy_bb_rf_init 8852A 路径（无 XTAL_SI + 应用 phycap）",
                NL.join([
                    "void HalKestrel::enable_bb_rf() {",
                    "  /* set_enable_bb_rf(1) (hw.c set_enable_bb_rf, enable==1 8852B branch) — the",
                ]),
                NL.join([
                    "void HalKestrel::enable_bb_rf() {",
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    /* Linux rtw89_mac_enable_bb_rf: 8852A 无 XTAL_SI 链路，仅写 3 个寄存器 */",
                    "    const uint8_t fen = _device.rtw_read8(r::R_AX_SYS_FUNC_EN);",
                    "    _device.rtw_write8(",
                    "        r::R_AX_SYS_FUNC_EN,",
                    "        static_cast<uint8_t>(fen | r::B_AX_FEN_BBRSTB | r::B_AX_FEN_BB_GLB_RSTN));",
                    "    set32(r::R_AX_WLRF_CTRL,",
                    "          r::B_AX_WLRF1_CTRL_7 | r::B_AX_WLRF1_CTRL_1 |",
                    "              r::B_AX_WLRF_CTRL_7 | r::B_AX_WLRF_CTRL_1);",
                    "    const uint8_t phy = _device.rtw_read8(r::R_AX_PHYREG_SET);",
                    "    _device.rtw_write8(",
                    "        r::R_AX_PHYREG_SET, static_cast<uint8_t>(phy | r::PHYREG_SET_ALL_CYCLE));",
                    '    _logger->info("Kestrel 8852A: enable_bb_rf done");',
                    "    return;",
                    "  }",
                    "  /* set_enable_bb_rf(1) (hw.c set_enable_bb_rf, enable==1 8852B branch) — the",
                ]),
            ),
            (
                "phy_bb_rf_init 8852A 禁用/启用切换",
                NL.join([
                    "bool HalKestrel::phy_bb_rf_init(uint8_t rfe_type, uint8_t cut) {",
                    "  /* set_enable_bb_rf toggle (rtl8852b_halinit.c: enable_bb_rf(0) then (1)) —",
                    "   * the vendor pulses a disable before the enable to reset the RFC/AFE clock",
                    "   * domain. Disable path: clear AFC_AFEDIG, clear BBRSTB|GLB_RSTN, WL_RFC &=",
                    "   * 0xF8 (drop the clock-enable nibble). */",
                    "  clr32(r::R_AX_WLRF_CTRL, r::B_AX_AFC_AFEDIG);",
                ]),
                NL.join([
                    "bool HalKestrel::phy_bb_rf_init(uint8_t rfe_type, uint8_t cut) {",
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    /* Linux rtw89_mac_disable_bb_rf -> enable_bb_rf（无 XTAL_SI 访问） */",
                    "    const uint8_t fen = _device.rtw_read8(r::R_AX_SYS_FUNC_EN);",
                    "    _device.rtw_write8(",
                    "        r::R_AX_SYS_FUNC_EN,",
                    "        static_cast<uint8_t>(fen & ~(r::B_AX_FEN_BBRSTB | r::B_AX_FEN_BB_GLB_RSTN)));",
                    "    clr32(r::R_AX_WLRF_CTRL,",
                    "          r::B_AX_WLRF1_CTRL_7 | r::B_AX_WLRF1_CTRL_1 |",
                    "              r::B_AX_WLRF_CTRL_7 | r::B_AX_WLRF_CTRL_1);",
                    "    const uint8_t phy = _device.rtw_read8(r::R_AX_PHYREG_SET);",
                    "    _device.rtw_write8(",
                    "        r::R_AX_PHYREG_SET, static_cast<uint8_t>(phy & ~r::PHYREG_SET_ALL_CYCLE));",
                    "    enable_bb_rf();",
                    "  } else {",
                    "  /* set_enable_bb_rf toggle (rtl8852b_halinit.c: enable_bb_rf(0) then (1)) —",
                    "   * the vendor pulses a disable before the enable to reset the RFC/AFE clock",
                    "   * domain. Disable path: clear AFC_AFEDIG, clear BBRSTB|GLB_RSTN, WL_RFC &=",
                    "   * 0xF8 (drop the clock-enable nibble). */",
                    "  clr32(r::R_AX_WLRF_CTRL, r::B_AX_AFC_AFEDIG);",
                ]),
            ),
            (
                "phy_bb_rf_init 结束 else 块与 phycap 微调",
                NL.join([
                    '  _logger->info("Kestrel PHY: BB/RF enabled — WL_RFC_S0=0x{:02x} S1=0x{:02x} "',
                    '                "(want C7) WLRF_CTRL=0x{:08x} SYS_FUNC_EN=0x{:08x}",',
                    "                read_xtal_si(r::XTAL_SI_WL_RFC_S0),",
                    "                read_xtal_si(r::XTAL_SI_WL_RFC_S1),",
                    "                _device.rtw_read32(r::R_AX_WLRF_CTRL),",
                    "                _device.rtw_read32(r::R_AX_SYS_FUNC_EN));",
                ]),
                NL.join([
                    '  _logger->info("Kestrel PHY: BB/RF enabled — WL_RFC_S0=0x{:02x} S1=0x{:02x} "',
                    '                "(want C7) WLRF_CTRL=0x{:08x} SYS_FUNC_EN=0x{:08x}",',
                    "                read_xtal_si(r::XTAL_SI_WL_RFC_S0),",
                    "                read_xtal_si(r::XTAL_SI_WL_RFC_S1),",
                    "                _device.rtw_read32(r::R_AX_WLRF_CTRL),",
                    "                _device.rtw_read32(r::R_AX_SYS_FUNC_EN));",
                    "  }",
                ]),
            ),
            (
                "phy_bb_rf_init 应用 8852A phycap 微调",
                NL.join([
                    "  if (!kestrel_halrf_config_radio(_halrf_ctx))",
                    '    _logger->warn("Kestrel PHY: vendored halrf_config_radio reported failure");',
                ]),
                NL.join([
                    "  if (!kestrel_halrf_config_radio(_halrf_ctx))",
                    '    _logger->warn("Kestrel PHY: vendored halrf_config_radio reported failure");',
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    "  if (_variant == ChipVariant::C8852A && _phycap_8852a_valid && _halbb_bridge)",
                    "    rtl8852a_apply_phycap_trim(",
                    "        static_cast<const kestrel_halbb_bridge *>(_halbb_bridge),",
                    "        _phycap_8852a.data());",
                    "#endif",
                ]),
            ),
            (
                "ensure_vnd_ctx 映射 KESTREL_CHIP_8852A",
                NL.join([
                    "  const kestrel_chip chip = _variant == ChipVariant::C8852C",
                    "                                ? KESTREL_CHIP_8852C",
                    "                                : KESTREL_CHIP_8852B;",
                ]),
                NL.join([
                    "  const kestrel_chip chip = _variant == ChipVariant::C8852A",
                    "                                ? KESTREL_CHIP_8852A",
                    "                                : (_variant == ChipVariant::C8852C",
                    "                                       ? KESTREL_CHIP_8852C",
                    "                                       : KESTREL_CHIP_8852B);",
                ]),
            ),
            (
                "vnd_rf_iqk 8852A 信道切后执行 RX-DCK",
                NL.join([
                    "  if (_variant == ChipVariant::C8852C)",
                    "    kestrel_halrf_iqk(_halrf_ctx);",
                    '  _logger->info("Kestrel RF: IQK via vendored halrf (ch{} band{})", center,',
                    "                band);",
                ]),
                NL.join([
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    const uint32_t rf0a = rf_rrf(0, 0x0, r::MASKRF),",
                    "                   rf0b = rf_rrf(1, 0x0, r::MASKRF);",
                    "    const uint32_t rf1a = rf_rrf(0, 0x1, r::MASKRF),",
                    "                   rf1b = rf_rrf(1, 0x1, r::MASKRF);",
                    "    const uint32_t rf5a = rf_rrf(0, 0x5, r::MASKRF),",
                    "                   rf5b = rf_rrf(1, 0x5, r::MASKRF);",
                    "    kestrel_halrf_rx_dck(_halrf_ctx);",
                    "    rf_wrf(0, 0x0, r::MASKRF, rf0a);",
                    "    rf_wrf(1, 0x0, r::MASKRF, rf0b);",
                    "    rf_wrf(0, 0x1, r::MASKRF, rf1a);",
                    "    rf_wrf(1, 0x1, r::MASKRF, rf1b);",
                    "    rf_wrf(0, 0x5, r::MASKRF, rf5a);",
                    "    rf_wrf(1, 0x5, r::MASKRF, rf5b);",
                    '    _logger->info("Kestrel RF (8852A): per-channel RX-DCK (ch{} band{})",',
                    "                  center, band);",
                    "    return;",
                    "  }",
                    "  if (_variant == ChipVariant::C8852C)",
                    "    kestrel_halrf_iqk(_halrf_ctx);",
                    '  _logger->info("Kestrel RF: IQK via vendored halrf (ch{} band{})", center,',
                    "                band);",
                ]),
            ),
            (
                "vnd_bb_ctrl_bw_ch 8852A 跳过 8852B/C EDCCA 报告",
                NL.join([
                    "  kestrel_halbb_ctrl_bw_ch(_halbb_ctx, pri_ch, center, hbw, band_type);",
                    "  /* 6 GHz: with the BB table's EDCCA level the MAC EDCCA gate latches busy",
                ]),
                NL.join([
                    "  kestrel_halbb_ctrl_bw_ch(_halbb_ctx, pri_ch, center, hbw, band_type);",
                    "  if (_variant == ChipVariant::C8852A)",
                    "    return;",
                    "  /* 6 GHz: with the BB table's EDCCA level the MAC EDCCA gate latches busy",
                ]),
            ),
            (
                "rf_read / rf_write / rf_rrf / rf_wrf 8852A 直接 MMIO 0xC000/0xD000",
                NL.join([
                    "uint32_t HalKestrel::rf_read(uint8_t path, uint8_t rf_addr) {",
                    "  const uint32_t base = path == 0 ? 0xe000 : 0xf000;",
                    "  return _device.rtw_read32_wide(base + (rf_addr << 2) + BB_WIN) & 0xfffffu;",
                    "}",
                    "",
                    "void HalKestrel::rf_write(uint8_t path, uint8_t rf_addr, uint32_t val) {",
                    "  const uint32_t base = path == 0 ? 0xe000 : 0xf000;",
                    "  _device.rtw_write32_wide(base + (rf_addr << 2) + BB_WIN, val & 0xfffffu);",
                    "  delay_us(1);",
                    "}",
                ]),
                NL.join([
                    "uint32_t HalKestrel::rf_read(uint8_t path, uint8_t rf_addr) {",
                    "  const uint32_t base = (_variant == ChipVariant::C8852A)",
                    "                            ? (path == 0 ? 0xc000u : 0xd000u)",
                    "                            : (path == 0 ? 0xe000u : 0xf000u);",
                    "  return _device.rtw_read32_wide(base + (rf_addr << 2) + BB_WIN) & 0xfffffu;",
                    "}",
                    "",
                    "void HalKestrel::rf_write(uint8_t path, uint8_t rf_addr, uint32_t val) {",
                    "  const uint32_t base = (_variant == ChipVariant::C8852A)",
                    "                            ? (path == 0 ? 0xc000u : 0xd000u)",
                    "                            : (path == 0 ? 0xe000u : 0xf000u);",
                    "  _device.rtw_write32_wide(base + (rf_addr << 2) + BB_WIN, val & 0xfffffu);",
                    "  delay_us(1);",
                    "}",
                ]),
            ),
            (
                "rf_rrf / rf_wrf 8852A 跳过 DAV 串行窗口",
                NL.join([
                    "uint32_t HalKestrel::rf_rrf(uint8_t path, uint32_t addr, uint32_t mask) {",
                    "  const uint8_t a = static_cast<uint8_t>(addr & 0xff);",
                    "  const uint32_t v = (addr & 0x10000u) ? rf_read(path, a) : rf_read_dav(path, a);",
                    "  return (v & mask) >> ctz32(mask);",
                    "}",
                    "",
                    "void HalKestrel::rf_wrf(uint8_t path, uint32_t addr, uint32_t mask,",
                    "                        uint32_t val) {",
                    "  const uint8_t a = static_cast<uint8_t>(addr & 0xff);",
                    "  const bool ddv = (addr & 0x10000u) != 0; /* DDV=d-die window, else a-die */",
                ]),
                NL.join([
                    "uint32_t HalKestrel::rf_rrf(uint8_t path, uint32_t addr, uint32_t mask) {",
                    "  const uint8_t a = static_cast<uint8_t>(addr & 0xff);",
                    "  const uint32_t v = (_variant == ChipVariant::C8852A || (addr & 0x10000u))",
                    "                         ? rf_read(path, a)",
                    "                         : rf_read_dav(path, a);",
                    "  return (v & mask) >> ctz32(mask);",
                    "}",
                    "",
                    "void HalKestrel::rf_wrf(uint8_t path, uint32_t addr, uint32_t mask,",
                    "                        uint32_t val) {",
                    "  const uint8_t a = static_cast<uint8_t>(addr & 0xff);",
                    "  const bool ddv = (_variant == ChipVariant::C8852A) || ((addr & 0x10000u) != 0);",
                ]),
            ),
            (
                "bb_reset_all 8852A 专用复位",
                NL.join([
                    "void HalKestrel::bb_reset_all() {",
                    "  /* halbb_bb_reset_all_8852b (BB regs over wIndex=1; 0xce40 is MAC/CMAC). */",
                ]),
                NL.join([
                    "void HalKestrel::bb_reset_all() {",
                    "  if (_variant == ChipVariant::C8852A) {",
                    "    uint8_t v = _device.rtw_read8(0xce40);",
                    "    _device.rtw_write8(0xce40, static_cast<uint8_t>(v & ~0x1));",
                    "    delay_us(2);",
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    "    if (_halbb_bridge)",
                    "      rtl8852a_bb_reset_all(",
                    "          static_cast<const kestrel_halbb_bridge *>(_halbb_bridge));",
                    "    else",
                    "#endif",
                    "    {",
                    "      bb_rmw(0x704, 1u << 1, 1);",
                    "      bb_rmw(0x704, 1u << 1, 0);",
                    "      bb_rmw(0x704, 1u << 1, 1);",
                    "    }",
                    "    v = _device.rtw_read8(0xce40);",
                    "    _device.rtw_write8(0xce40, static_cast<uint8_t>(v | 0x1));",
                    "    return;",
                    "  }",
                    "  /* halbb_bb_reset_all_8852b (BB regs over wIndex=1; 0xce40 is MAC/CMAC). */",
                ]),
            ),
            (
                "read_efuse 8852A 物理/逻辑上限与 phycap 提取",
                NL.join([
                    "  const uint32_t phy_size = phys.size();",
                    "  const uint32_t log_size = log.size();",
                ]),
                NL.join([
                    "  const bool is_52a = (_variant == ChipVariant::C8852A);",
                    "  const uint32_t phy_size =",
                    "      is_52a ? r::WL_EFUSE_PHYS_SIZE_8852A : static_cast<uint32_t>(phys.size());",
                    "  const uint32_t log_size =",
                    "      is_52a ? r::WL_EFUSE_LOG_MAP_SIZE_8852A : static_cast<uint32_t>(log.size());",
                    "  if (is_52a) {",
                    "    std::memcpy(_phycap_8852a.data(),",
                    "                &phys[r::WL_EFUSE_PHYCAP_ADDR_8852A],",
                    "                r::WL_EFUSE_PHYCAP_SIZE_8852A);",
                    "    _phycap_8852a_valid = true;",
                    "  }",
                ]),
            ),
            (
                "read_efuse 8852A PCIe VID/DID 清零（避免误报不匹配）",
                NL.join([
                    "    std::memcpy(out.mac.data(), &log[r::EFUSE_PCIE_MAC_ADDR_8852C], 6);",
                    "    out.pci_vid = static_cast<uint16_t>(log[r::EFUSE_PCIE_VID_8852C] |",
                    "                                        (log[r::EFUSE_PCIE_VID_8852C + 1] << 8));",
                    "    out.pci_did = static_cast<uint16_t>(log[r::EFUSE_PCIE_DID_8852C] |",
                    "                                        (log[r::EFUSE_PCIE_DID_8852C + 1] << 8));",
                ]),
                NL.join([
                    "    std::memcpy(out.mac.data(), &log[r::EFUSE_PCIE_MAC_ADDR_8852C], 6);",
                    "    if (is_52a) {",
                    "      out.pci_vid = 0;",
                    "      out.pci_did = 0;",
                    "    } else {",
                    "      out.pci_vid = static_cast<uint16_t>(log[r::EFUSE_PCIE_VID_8852C] |",
                    "                                          (log[r::EFUSE_PCIE_VID_8852C + 1] << 8));",
                    "      out.pci_did = static_cast<uint16_t>(log[r::EFUSE_PCIE_DID_8852C] |",
                    "                                          (log[r::EFUSE_PCIE_DID_8852C + 1] << 8));",
                    "    }",
                ]),
            ),
        ],
    )


def patch_halbb_halrf_glue(devourer_dir: pathlib.Path) -> None:
    """在 halbb_bridge.h、kestrel_halbb_glue.c 与 kestrel_halrf_glue.c 中分发 KESTREL_CHIP_8852A。"""
    # 1. halbb_bridge.h
    _apply_edits(
        devourer_dir / "hal" / "halbb" / "g6" / "shim" / "halbb_bridge.h",
        "KESTREL_CHIP_8852A",
        [
            (
                "enum kestrel_chip",
                NL.join([
                    "enum kestrel_chip {",
                    "  KESTREL_CHIP_8852B = 0,",
                    "  KESTREL_CHIP_8852C = 1,",
                    "};",
                ]),
                NL.join([
                    "enum kestrel_chip {",
                    "  KESTREL_CHIP_8852B = 0,",
                    "  KESTREL_CHIP_8852C = 1,",
                    "  KESTREL_CHIP_8852A = 2,",
                    "};",
                ]),
            ),
        ],
    )

    # 2. kestrel_halbb_glue.c
    _apply_edits(
        devourer_dir / "hal" / "halbb" / "g6" / "kestrel_halbb_glue.c",
        "KESTREL_CHIP_8852A",
        [
            (
                "包含 rtl8852a_phy.h 与 chip 字段",
                NL.join([
                    '#include "vendor/halbb_auto_dbg.h"',
                    "",
                    "struct kestrel_halbb_ctx {",
                    "  struct bb_info bb;",
                ]),
                NL.join([
                    '#include "vendor/halbb_auto_dbg.h"',
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    '#include "rtl8852a_phy.h"',
                    "#endif",
                    "",
                    "struct kestrel_halbb_ctx {",
                    "  enum kestrel_chip chip;",
                    "  struct bb_info bb;",
                ]),
            ),
            (
                "kestrel_halbb_create 8852A 分支",
                NL.join([
                    "  c->hal.drv_priv = br;          /* -> kestrel_halbb_bridge (register plane) */",
                    "  c->hal.cv = cut;",
                    "  c->phl.dev_cap.rfe_type = rfe_type;",
                ]),
                NL.join([
                    "  c->chip = chip;",
                    "  c->hal.drv_priv = br;          /* -> kestrel_halbb_bridge (register plane) */",
                    "  c->hal.cv = cut;",
                    "  c->phl.dev_cap.rfe_type = rfe_type;",
                    "  if (chip == KESTREL_CHIP_8852A)",
                    "    return c;",
                ]),
            ),
            (
                "kestrel_halbb_init_reg 8852A 分发",
                NL.join([
                    "int kestrel_halbb_init_reg(struct kestrel_halbb_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return 0;",
                    "  return halbb_init_reg(&ctx->bb) ? 1 : 0;",
                    "}",
                ]),
                NL.join([
                    "int kestrel_halbb_init_reg(struct kestrel_halbb_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return 0;",
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    "  if (ctx->chip == KESTREL_CHIP_8852A)",
                    "    return rtl8852a_bb_init(",
                    "        (const struct kestrel_halbb_bridge *)ctx->hal.drv_priv,",
                    "        ctx->phl.dev_cap.rfe_type, ctx->hal.cv);",
                    "#endif",
                    "  return halbb_init_reg(&ctx->bb) ? 1 : 0;",
                    "}",
                ]),
            ),
            (
                "kestrel_halbb_rx_bringup 8852A 分发",
                NL.join([
                    "void kestrel_halbb_rx_bringup(struct kestrel_halbb_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return;",
                    "  struct bb_info *bb = &ctx->bb;",
                ]),
                NL.join([
                    "void kestrel_halbb_rx_bringup(struct kestrel_halbb_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return;",
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    "  if (ctx->chip == KESTREL_CHIP_8852A) {",
                    "    rtl8852a_bb_rx_bringup(",
                    "        (const struct kestrel_halbb_bridge *)ctx->hal.drv_priv);",
                    "    return;",
                    "  }",
                    "#endif",
                    "  struct bb_info *bb = &ctx->bb;",
                ]),
            ),
            (
                "kestrel_halbb_set_gain 8852A 空操作",
                NL.join([
                    "void kestrel_halbb_set_gain(struct kestrel_halbb_ctx *ctx, unsigned char central_ch,",
                    "                            unsigned char band_type) {",
                    "  if (!ctx)",
                    "    return;",
                ]),
                NL.join([
                    "void kestrel_halbb_set_gain(struct kestrel_halbb_ctx *ctx, unsigned char central_ch,",
                    "                            unsigned char band_type) {",
                    "  if (!ctx || ctx->chip == KESTREL_CHIP_8852A)",
                    "    return;",
                ]),
            ),
            (
                "kestrel_halbb_ctrl_bw_ch 8852A 分发",
                NL.join([
                    "void kestrel_halbb_ctrl_bw_ch(struct kestrel_halbb_ctx *ctx, unsigned char pri_ch,",
                    "                              unsigned char central_ch, unsigned char bw,",
                    "                              unsigned char band_type) {",
                    "  if (!ctx)",
                    "    return;",
                ]),
                NL.join([
                    "void kestrel_halbb_ctrl_bw_ch(struct kestrel_halbb_ctx *ctx, unsigned char pri_ch,",
                    "                              unsigned char central_ch, unsigned char bw,",
                    "                              unsigned char band_type) {",
                    "  if (!ctx)",
                    "    return;",
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    "  if (ctx->chip == KESTREL_CHIP_8852A) {",
                    "    rtl8852a_set_channel_bb(",
                    "        (const struct kestrel_halbb_bridge *)ctx->hal.drv_priv,",
                    "        pri_ch, central_ch, bw, band_type);",
                    "    return;",
                    "  }",
                    "#endif",
                ]),
            ),
            (
                "kestrel_halbb_edcca_6g 8852A 跳过",
                NL.join([
                    "void kestrel_halbb_edcca_6g(struct kestrel_halbb_ctx *ctx, unsigned char bw) {",
                    "  if (!ctx)",
                    "    return;",
                ]),
                NL.join([
                    "void kestrel_halbb_edcca_6g(struct kestrel_halbb_ctx *ctx, unsigned char bw) {",
                    "  if (!ctx || ctx->chip == KESTREL_CHIP_8852A)",
                    "    return;",
                ]),
            ),
            (
                "kestrel_halbb_edcca_report 8852A 清零返回",
                NL.join([
                    "void kestrel_halbb_edcca_report(struct kestrel_halbb_ctx *ctx, int out[8]) {",
                    "  if (!ctx)",
                    "    return;",
                ]),
                NL.join([
                    "void kestrel_halbb_edcca_report(struct kestrel_halbb_ctx *ctx, int out[8]) {",
                    "  if (!ctx)",
                    "    return;",
                    "  if (ctx->chip == KESTREL_CHIP_8852A) {",
                    "    _os_mem_set(0, out, 0, sizeof(int) * 8);",
                    "    return;",
                    "  }",
                ]),
            ),
            (
                "kestrel_halbb_env_mntr_nhm 8852A 跳过",
                NL.join([
                    "  if (!ctx || !nhm_pwr_dbm)",
                    "    return 0;",
                ]),
                NL.join([
                    "  if (!ctx || !nhm_pwr_dbm || ctx->chip == KESTREL_CHIP_8852A)",
                    "    return 0;",
                ]),
            ),
        ],
    )

    # 3. kestrel_halrf_glue.c
    _apply_edits(
        devourer_dir / "hal" / "halrf" / "g6" / "kestrel_halrf_glue.c",
        "KESTREL_CHIP_8852A",
        [
            (
                "包含 rtl8852a_phy.h 与 chip 字段",
                NL.join([
                    '#include "kestrel_halrf_glue.h"',
                    "",
                    "struct kestrel_halrf_ctx {",
                    "  struct rf_info rf;",
                ]),
                NL.join([
                    '#include "kestrel_halrf_glue.h"',
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    '#include "rtl8852a_phy.h"',
                    "#endif",
                    "",
                    "struct kestrel_halrf_ctx {",
                    "  enum kestrel_chip chip;",
                    "  struct rf_info rf;",
                ]),
            ),
            (
                "kestrel_halrf_create 8852A 分支",
                NL.join([
                    "  c->hal.drv_priv = br;          /* -> kestrel_halbb_bridge (BB + RF planes) */",
                    "  c->hal.cv = cut;",
                ]),
                NL.join([
                    "  c->chip = chip;",
                    "  c->hal.drv_priv = br;          /* -> kestrel_halbb_bridge (BB + RF planes) */",
                    "  c->hal.cv = cut;",
                    "  if (chip == KESTREL_CHIP_8852A) {",
                    "    c->phl.dev_cap.rfe_type = rfe_type;",
                    "    return c;",
                    "  }",
                ]),
            ),
            (
                "kestrel_halrf_rfk_init 8852A 分发",
                NL.join([
                    "void kestrel_halrf_rfk_init(struct kestrel_halrf_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return;",
                    "  struct rf_info *rf = &ctx->rf;",
                ]),
                NL.join([
                    "void kestrel_halrf_rfk_init(struct kestrel_halrf_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return;",
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    "  if (ctx->chip == KESTREL_CHIP_8852A) {",
                    "    rtl8852a_rfk_init(",
                    "        (const struct kestrel_halbb_bridge *)ctx->hal.drv_priv,",
                    "        ctx->phl.dev_cap.rfe_type, ctx->hal.cv);",
                    "    return;",
                    "  }",
                    "#endif",
                    "  struct rf_info *rf = &ctx->rf;",
                ]),
            ),
            (
                "kestrel_halrf_config_radio 8852A 分发",
                NL.join([
                    "int kestrel_halrf_config_radio(struct kestrel_halrf_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return 0;",
                    "  return halrf_config_radio(&ctx->rf, HW_PHY_0) ? 1 : 0;",
                    "}",
                ]),
                NL.join([
                    "int kestrel_halrf_config_radio(struct kestrel_halrf_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return 0;",
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    "  if (ctx->chip == KESTREL_CHIP_8852A)",
                    "    return rtl8852a_config_radio(",
                    "        (const struct kestrel_halbb_bridge *)ctx->hal.drv_priv,",
                    "        ctx->phl.dev_cap.rfe_type, ctx->hal.cv);",
                    "#endif",
                    "  return halrf_config_radio(&ctx->rf, HW_PHY_0) ? 1 : 0;",
                    "}",
                ]),
            ),
            (
                "kestrel_halrf_dac_cal 8852A 分发",
                NL.join([
                    "void kestrel_halrf_dac_cal(struct kestrel_halrf_ctx *ctx, unsigned char force) {",
                    "  if (!ctx)",
                    "    return;",
                ]),
                NL.join([
                    "void kestrel_halrf_dac_cal(struct kestrel_halrf_ctx *ctx, unsigned char force) {",
                    "  if (!ctx)",
                    "    return;",
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    "  if (ctx->chip == KESTREL_CHIP_8852A) {",
                    "    (void)force;",
                    "    rtl8852a_dack((const struct kestrel_halbb_bridge *)ctx->hal.drv_priv);",
                    "    return;",
                    "  }",
                    "#endif",
                ]),
            ),
            (
                "kestrel_halrf_rx_dck 8852A 分发",
                NL.join([
                    "void kestrel_halrf_rx_dck(struct kestrel_halrf_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return;",
                ]),
                NL.join([
                    "void kestrel_halrf_rx_dck(struct kestrel_halrf_ctx *ctx) {",
                    "  if (!ctx)",
                    "    return;",
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    "  if (ctx->chip == KESTREL_CHIP_8852A) {",
                    "    rtl8852a_rx_dck((const struct kestrel_halbb_bridge *)ctx->hal.drv_priv, 1);",
                    "    return;",
                    "  }",
                    "#endif",
                ]),
            ),
            (
                "kestrel_halrf_ctl_band_ch_bw 8852A 分发",
                NL.join([
                    "void kestrel_halrf_ctl_band_ch_bw(struct kestrel_halrf_ctx *ctx,",
                    "                                  unsigned char band, unsigned char central_ch,",
                    "                                  unsigned char bw) {",
                    "  if (!ctx)",
                    "    return;",
                ]),
                NL.join([
                    "void kestrel_halrf_ctl_band_ch_bw(struct kestrel_halrf_ctx *ctx,",
                    "                                  unsigned char band, unsigned char central_ch,",
                    "                                  unsigned char bw) {",
                    "  if (!ctx)",
                    "    return;",
                    "#ifdef DEVOURER_HAVE_KESTREL_8852A",
                    "  if (ctx->chip == KESTREL_CHIP_8852A) {",
                    "    (void)band;",
                    "    rtl8852a_rf_set_ch_bw(",
                    "        (const struct kestrel_halbb_bridge *)ctx->hal.drv_priv,",
                    "        central_ch, bw);",
                    "    return;",
                    "  }",
                    "#endif",
                ]),
            ),
            (
                "kestrel_halrf_read_rf / iqk / efuse_get_info 8852A 分发",
                NL.join([
                    "unsigned int kestrel_halrf_read_rf(struct kestrel_halrf_ctx *ctx,",
                    "                                   unsigned char path, unsigned int addr) {",
                    "  if (!ctx)",
                    "    return 0;",
                    "  return halrf_rrf(&ctx->rf, path, addr, MASKRF);",
                    "}",
                    "",
                    "void kestrel_halrf_iqk(struct kestrel_halrf_ctx *ctx) {",
                    "  if (ctx)",
                    "    halrf_iqk(&ctx->rf, HW_PHY_0, true);",
                    "}",
                    "",
                    "int kestrel_halrf_efuse_get_info(struct kestrel_halrf_ctx *ctx,",
                    "                                 unsigned char *efuse_map, unsigned int id,",
                    "                                 void *value, unsigned int size,",
                    "                                 unsigned char autoload) {",
                    "  if (!ctx || !efuse_map)",
                    "    return 0;",
                ]),
                NL.join([
                    "unsigned int kestrel_halrf_read_rf(struct kestrel_halrf_ctx *ctx,",
                    "                                   unsigned char path, unsigned int addr) {",
                    "  if (!ctx)",
                    "    return 0;",
                    "  if (ctx->chip == KESTREL_CHIP_8852A) {",
                    "    const struct kestrel_halbb_bridge *br =",
                    "        (const struct kestrel_halbb_bridge *)ctx->hal.drv_priv;",
                    "    return (br && br->read_rf) ? br->read_rf(br->dev, path, addr, MASKRF) : 0;",
                    "  }",
                    "  return halrf_rrf(&ctx->rf, path, addr, MASKRF);",
                    "}",
                    "",
                    "void kestrel_halrf_iqk(struct kestrel_halrf_ctx *ctx) {",
                    "  if (!ctx || ctx->chip == KESTREL_CHIP_8852A)",
                    "    return;",
                    "  halrf_iqk(&ctx->rf, HW_PHY_0, true);",
                    "}",
                    "",
                    "int kestrel_halrf_efuse_get_info(struct kestrel_halrf_ctx *ctx,",
                    "                                 unsigned char *efuse_map, unsigned int id,",
                    "                                 void *value, unsigned int size,",
                    "                                 unsigned char autoload) {",
                    "  if (!ctx || !efuse_map || ctx->chip == KESTREL_CHIP_8852A)",
                    "    return 0;",
                ]),
            ),
        ],
    )


def patch_pcieprobe(devourer_dir: pathlib.Path) -> None:
    """在 examples/pcieprobe/main.cpp 中加入 RTL8852AE 的 M0/M1/M2/M3 阶段诊断探针。"""
    p = devourer_dir / "examples" / "pcieprobe" / "main.cpp"
    _apply_edits(
        p,
        "probe_8852a",
        [
            (
                "包含 Kestrel 头文件条件",
                NL.join([
                    "#if defined(DEVOURER_HAVE_KESTREL_8852C)",
                    '#include "kestrel/ChipVariant.h"',
                ]),
                NL.join([
                    "#if defined(DEVOURER_HAVE_KESTREL_8852C) || defined(DEVOURER_HAVE_KESTREL_8852A)",
                    '#include "kestrel/ChipVariant.h"',
                ]),
            ),
            (
                "probe_8852a 诊断函数",
                "int main(int argc, char **argv) {",
                NL.join([
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    "static int probe_8852a(RtlAdapter &adapter, Logger_t logger, int want) {",
                    "  const uint8_t die_id = adapter.rtw_read8(0x00FC);",
                    "  kestrel::HalKestrel hal(adapter, logger, kestrel::ChipVariant::C8852A);",
                    "  const uint8_t cut = hal.read_cut();",
                    "  const bool id_ok = die_id == 0x50;",
                    '  logger->info("M0 (8852A): die-id=0x{:02x} (want 0x50) cut={}", die_id, cut);',
                    '  devourer::Ev(logger->events(), "pcie.id")',
                    '      .f("ok", id_ok)',
                    '      .f("chip", "8852a")',
                    '      .hexf("chip_id", die_id, 2)',
                    '      .f("cut", static_cast<int>(cut));',
                    "  if (!id_ok || want < 1)",
                    "    return id_ok ? 0 : 1;",
                    "",
                    "  bool power_ok = false;",
                    "  kestrel::EfuseInfo ef;",
                    "  try {",
                    "    power_ok = hal.power_on() && hal.read_efuse(ef);",
                    "  } catch (const std::exception &e) {",
                    '    logger->error("M1 (8852A): power-on failed: {}", e.what());',
                    "  }",
                    "  char mac[18];",
                    '  snprintf(mac, sizeof(mac), "%02x:%02x:%02x:%02x:%02x:%02x", ef.mac[0],',
                    "           ef.mac[1], ef.mac[2], ef.mac[3], ef.mac[4], ef.mac[5]);",
                    "  const bool ok = power_ok && ef.autoload_ok;",
                    '  logger->info("M1 (8852A): power_ok={} autoload={} MAC(0x400)={} rfe={} xtal=0x{:02x}",',
                    "               power_ok, ef.autoload_ok, mac, ef.rfe_type, ef.xtal_cap);",
                    '  devourer::Ev(logger->events(), "pcie.power")',
                    '      .f("ok", ok)',
                    '      .f("mac", mac)',
                    '      .f("rfe", static_cast<int>(ef.rfe_type));',
                    "  if (!ok || want < 2)",
                    "    return ok ? 0 : 1;",
                    "",
                    "  struct DeinitGuard {",
                    "    kestrel::HalKestrel &h;",
                    "    ~DeinitGuard() { h.pcie_deinit(); }",
                    "  } deinit_guard{hal};",
                    "  bool fw_ok = false;",
                    "  try {",
                    "    fw_ok = hal.download_firmware(cut);",
                    "  } catch (const std::exception &e) {",
                    '    logger->error("M2 (8852A): FWDL failed: {}", e.what());',
                    "  }",
                    "  const uint32_t wcpu = adapter.rtw_read32(0x01E0);",
                    '  const uint32_t err = hal.fw_err_state("pcieprobe-fw");',
                    '  logger->info("M2 (8852A): fw_ok={} WCPU_FW_CTRL=0x{:08x} ser-err=0x{:08x}",',
                    "               fw_ok, wcpu, err);",
                    '  devourer::Ev(logger->events(), "pcie.fw")',
                    '      .f("ok", fw_ok)',
                    '      .hexf("wcpu_fw_ctrl", wcpu, 8)',
                    '      .hexf("ser_err", err, 8);',
                    "  if (!fw_ok)",
                    "    return 1;",
                    "  if (want >= 3) {",
                    "    hal.enable_bb_rf();",
                    "    hal.mac_sys_init();",
                    "    hal.pcie_init();",
                    "    const uint32_t bb000c = adapter.rtw_read32_wide(0x1000cu);",
                    "    const uint32_t rf0_18 = adapter.rtw_read32_wide(0x1c000u + (0x18u << 2));",
                    "    const uint32_t rf1_18 = adapter.rtw_read32_wide(0x1d000u + (0x18u << 2));",
                    '    logger->info("M3 (8852A): BB[0x000c]=0x{:08x} RF0[0x18]=0x{:05x} RF1[0x18]=0x{:05x}",',
                    "                 bb000c, rf0_18 & 0xfffffu, rf1_18 & 0xfffffu);",
                    '    devourer::Ev(logger->events(), "pcie.bb")',
                    '        .hexf("bb_000c", bb000c, 8)',
                    '        .hexf("rf0_18", rf0_18 & 0xfffffu, 5)',
                    '        .hexf("rf1_18", rf1_18 & 0xfffffu, 5);',
                    "  }",
                    "  return 0;",
                    "}",
                    "#endif",
                    "",
                    "int main(int argc, char **argv) {",
                ]),
            ),
            (
                "main 分发 0x8852 / 0xA85A",
                "  if (pci_did == 0xC852) {",
                NL.join([
                    "  if (pci_did == 0x8852 || pci_did == 0xA85A) {",
                    "#if defined(DEVOURER_HAVE_KESTREL_8852A)",
                    "    return probe_8852a(adapter, logger, want);",
                    "#else",
                    '    logger->error("RTL8852AE found but 8852A support not compiled in");',
                    "    return 1;",
                    "#endif",
                    "  }",
                    "  if (pci_did == 0xC852) {",
                ]),
            ),
        ],
    )


def patch_rtl8852a(winawdl_dir: pathlib.Path, repo_root: pathlib.Path) -> None:
    """主入口：生成固件 C 源文件并向 devourer 与 winawdl 注入全部 8852A 补丁。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(errors="replace")
    devourer_dir = winawdl_dir / "upstream" / "devourer"
    if not (devourer_dir / "CMakeLists.txt").is_file():
        sys.exit(f"devourer source directory not found: {devourer_dir}")
    generate_fw_sources(repo_root, devourer_dir)
    patch_devourer_cmake(devourer_dir)
    patch_winawdl_cmake(winawdl_dir)
    patch_chip_ids_and_transport(devourer_dir)
    patch_rtl_kestrel_device(devourer_dir)
    patch_mac_reg_ax(devourer_dir)
    patch_kestrel_fw(devourer_dir)
    patch_hal_kestrel(devourer_dir)
    patch_halbb_halrf_glue(devourer_dir)
    patch_pcieprobe(devourer_dir)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("Usage: python rtl8852a/patch_8852a.py <winawdl_dir>")
    winawdl = pathlib.Path(sys.argv[1]).resolve()
    repo = pathlib.Path(__file__).resolve().parent.parent
    patch_rtl8852a(winawdl, repo)
