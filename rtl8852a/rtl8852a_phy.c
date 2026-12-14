/* SPDX-License-Identifier: GPL-2.0 OR BSD-3-Clause */
/*
 * RTL8852AE 基带（BB）、射频（RF）与校准（RFK）实现。
 * 逻辑严格对照 Linux v6.12 drivers/net/wireless/realtek/rtw89/：
 *   - rtw8852a.c（信道/带宽切换、BB 初始化、复位、phycap 微调）
 *   - rtw8852a_rfk.c（RCK、ADDCK、DACK、RX-DCK）
 *   - phy.c（PHY 条件表解析器、RF H2C 分页上报、NCTL 预初始化、RFK 表执行器）
 * Copyright(c) 2019-2020 Realtek Corporation
 */
#include "rtl8852a_phy.h"
#include "rtl8852a_tables.h"

#include <stddef.h>
#include <string.h>

/* ---- PHY 条件表头解析宏（源自 Linux rtw89/phy.h） ---- */
#define PHY_HEADLINE_VALID  0xFu
#define PHY_COND_BRANCH_IF  0x8u
#define PHY_COND_BRANCH_ELIF 0x9u
#define PHY_COND_BRANCH_ELSE 0xAu
#define PHY_COND_BRANCH_END 0xBu
#define PHY_COND_CHECK      0x4u
#define PHY_COND_DONT_CARE  0xFFu
#define BYPASS_CR_DATA      0xBABECAFEu

#define RFREG_MASK          0x000FFFFFu
#define INV_RF_DATA         0xFFFFFFFFu

/* OUTSRC Radio H2C 分页参数（源自 Linux rtw89/fw.h） */
#define H2C_RF_PAGE_SIZE    500u
#define H2C_RF_PAGE_NUM     3u
#define OUTSRC_CL_RADIO_A   8u
#define OUTSRC_CL_RADIO_B   9u

/* 芯片切版枚举（与 R_AX_SYS_CFG1[15:12] 对齐） */
#define CHIP_CCV            2u

/* ---- 基带与 MAC 功率寄存器地址/掩码（源自 Linux v6.12 rtw89/reg.h） ---- */
#define R_UPD_P0                0x0000u
#define B_UPD_P0_EN             (1u << 31)
#define R_RSTB_WATCH_DOG        0x000Cu
#define B_P0_RSTB_WATCH_DOG     (1u << 0)
#define R_ANAPAR_PW15           0x030Cu
#define B_ANAPAR_PW15_H         0x0F000000u
#define R_ANAPAR                0x032Cu
#define B_ANAPAR_ADCCLK         (1u << 30)
#define B_ANAPAR_FLTRST         (1u << 22)
#define B_ANAPAR_CRXBB          0x00070000u
#define R_RSTB_ASYNC            0x0704u
#define B_RSTB_ASYNC_ALL        (1u << 1)
#define R_MAC_PIN_SEL           0x0734u
#define B_CH_IDX_SEG0           0x00FF0000u
#define R_PLCP_HISTOGRAM        0x0738u
#define B_STS_PARSING_TIME      0x000F0000u
#define R_PMAC_GNT              0x0980u
#define B_PMAC_GNT_P1           0x001E0000u
#define B_PMAC_GNT_P2           0x3C000000u
#define R_MAC_SEL               0x09A4u
#define B_MAC_SEL_MOD           0x0000001Cu
#define B_MAC_SEL_PWR_EN        (1u << 16)
#define R_IOQ_IQK_DPK           0x0C60u
#define R_GNT_BT_WGT_EN         0x0C6Cu
#define R_P0_EN_SOUND_WO_NDP    0x0D7Cu
#define B_P0_EN_SOUND_WO_NDP    (1u << 1)
#define R_SPOOF_ASYNC_RST       0x0D84u
#define B_SPOOF_ASYNC_RST       (1u << 15)
#define R_NDP_BRK0              0x0DA0u
#define R_NDP_BRK1              0x0DA4u
#define B_NDP_RU_BRK            (1u << 0)
#define R_BRK_ASYNC_RST_EN_1    0x0DC0u
#define R_BRK_ASYNC_RST_EN_2    0x0DC4u
#define R_BRK_ASYNC_RST_EN_3    0x0DC8u
#define R_P0_RXCK               0x12A0u
#define B_P0_RXCK_ON            (1u << 19)
#define B_P0_RXCK_VAL           0x00070000u
#define R_P0_NRBW               0x12B8u
#define B_P0_NRBW_DBG           (1u << 30)
#define R_S0_RXDC               0x12D4u
#define B_S0_RXDC_I             0x03FF0000u
#define B_S0_RXDC_Q             0xFC000000u
#define R_S0_RXDC2              0x12D8u
#define B_S0_RXDC2_Q2           0x0000000Fu
#define B_S0_RXDC2_MEN          0x00000030u
#define B_S0_RXDC2_AVG          0x000000C0u
#define B_S0_RXDC2_SEL          0x00000300u
#define R_DBG32_D               0x1730u
#define R_S0_ADDCK              0x1E00u
#define B_S0_ADDCK_I            0x000003FFu
#define B_S0_ADDCK_Q            0x000FFC00u
#define R_ADC_FIFO              0x20FCu
#define B_ADC_FIFO_RST          0xFF000000u
#define R_TXFIR0                0x2300u
#define R_TXFIR2                0x2304u
#define R_TXFIR4                0x2308u
#define R_TXFIR6                0x230Cu
#define R_TXFIR8                0x2310u
#define R_TXFIRA                0x2314u
#define R_TXFIRC                0x2318u
#define R_TXFIRE                0x231Cu
#define B_TXFIR_MASK            0x00FFFFFFu
#define R_RXCCA                 0x2344u
#define B_RXCCA_DIS             (1u << 31)
#define R_RXSC                  0x237Cu
#define B_RXSC_EN               (1u << 0)
#define R_RXSCOBC               0x23B0u
#define B_RXSCOBC_TH            0x0007FFFFu
#define R_RXSCOCCK              0x23B4u
#define B_RXSCOCCK_TH           0x0007FFFFu
#define R_P1_EN_SOUND_WO_NDP    0x2D7Cu
#define B_P1_EN_SOUND_WO_NDP    (1u << 1)
#define R_P1_DBGMOD             0x32B8u
#define B_P1_DBGMOD_ON          (1u << 30)
#define R_S1_RXDC               0x32D4u
#define B_S1_RXDC_I             0x03FF0000u
#define B_S1_RXDC_Q             0xFC000000u
#define R_S1_RXDC2              0x32D8u
#define B_S1_RXDC2_Q2           0x0000000Fu
#define B_S1_RXDC2_EN           0x00000030u
#define B_S1_RXDC2_SEL          0x00000300u
#define R_S1_ADDCK              0x3E00u
#define B_S1_ADDCK_I            0x000003FFu
#define B_S1_ADDCK_Q            0x000FFC00u
#define R_SEG0CSI               0x42ACu
#define B_SEG0CSI_IDX           0x000007FFu
#define R_SEG0CSI_EN            0x42C4u
#define B_SEG0CSI_EN            (1u << 23)
#define R_CFO_TRK0              0x4404u
#define R_CFO_TRK1              0x440Cu
#define B_CFO_TRK_MSK           0x00007C00u
#define R_BANDEDGE              0x4498u
#define B_BANDEDGE_EN           (1u << 30)
#define R_PATH0_TIA_ERR_G1      0x4644u
#define B_PATH0_TIA_ERR_G1_SEL  0xC0000000u
#define R_PATH0_BTG             0x466Cu
#define B_PATH0_BTG_SHEN        0x00060000u
#define R_P0_NBIIDX             0x469Cu
#define B_P0_NBIIDX_VAL         0x00000FFFu
#define B_P0_NBIIDX_NOTCH_EN    (1u << 12)
#define R_P1_MODE               0x4718u
#define B_P1_MODE_SEL           0xC0000000u
#define R_PATH1_BTG             0x4740u
#define B_PATH1_BTG_SHEN        0x00060000u
#define R_P1_NBIIDX             0x4770u
#define B_P1_NBIIDX_VAL         0x00000FFFu
#define B_P1_NBIIDX_NOTCH_EN    (1u << 12)
#define R_FC0_BW                0x4974u
#define B_FC0_BW_INV            0x0000007Fu
#define B_FC0_BW_SET            0xC0000000u
#define R_CHBW_MOD              0x4978u
#define B_CHBW_MOD_PRICH        0x00000F00u
#define B_CHBW_MOD_SBW          0x00003000u
#define R_P0_TSSI_TRK           0x5818u
#define B_P0_TSSI_TRK_EN        (1u << 30)
#define R_P0_PATH_RST           0x58ACu
#define R_P0_TXPW_RSTB          0x58DCu
#define B_P0_TXPW_RSTB_MANON    (1u << 30)
#define R_S0_DACKI              0x5E00u
#define B_S0_DACKI_EN           (1u << 3)
#define B_S0_DACKI_AR           0xF0000000u
#define R_S0_DACKI2             0x5E30u
#define B_S0_DACKI2_K           0x003FF000u
#define R_S0_DACKI7             0x5E44u
#define B_S0_DACKI7_K           0x0000FF00u
#define R_S0_DACKI8             0x5E48u
#define B_S0_DACKI8_K           0x0000FF00u
#define R_S0_DACKQ              0x5E50u
#define B_S0_DACKQ_EN           (1u << 3)
#define B_S0_DACKQ_AR           0xF0000000u
#define R_S0_DACKQ2             0x5E80u
#define B_S0_DACKQ2_K           0x003FF000u
#define R_S0_DACKQ7             0x5E94u
#define B_S0_DACKQ7_K           0x0000FF00u
#define R_S0_DACKQ8             0x5E98u
#define B_S0_DACKQ8_K           0x0000FF00u
#define R_P1_TSSI_TRK           0x7818u
#define B_P1_TSSI_TRK_EN        (1u << 30)
#define R_P1_PATH_RST           0x78ACu
#define R_P1_TXPW_RSTB          0x78DCu
#define B_P1_TXPW_RSTB_MANON    (1u << 30)
#define R_S1_DACKI              0x7E00u
#define B_S1_DACKI_EN           (1u << 3)
#define B_S1_DACKI_AR           0xF0000000u
#define R_S1_DACKI2             0x7E30u
#define B_S1_DACKI2_K           0x003FF000u
#define R_S1_DACKI7             0x7E44u
#define B_S1_DACKI7_K           0x0000FF00u
#define R_S1_DACKI8             0x7E48u
#define B_S1_DACKI8_K           0x0000FF00u
#define R_S1_DACKQ              0x7E50u
#define B_S1_DACKQ_EN           (1u << 3)
#define B_S1_DACKQ_AR           0xF0000000u
#define R_S1_DACKQ2             0x7E80u
#define B_S1_DACKQ2_K           0x003FF000u
#define R_S1_DACKQ7             0x7E94u
#define B_S1_DACKQ7_K           0x0000FF00u
#define R_S1_DACKQ8             0x7E98u
#define B_S1_DACKQ8_K           0x0000FF00u
#define R_NCTL_CFG              0x8000u

/* MAC 空间寄存器（通过 br->read_pwr / br->write_pwr 访问） */
#define R_AX_PPDU_STAT              0xCE40u
#define B_AX_PPDU_STAT_RPT_EN       (1u << 0)
#define R_AX_PWR_RATE_CTRL          0xD200u
#define R_AX_PWR_COEXT_CTRL         0xD220u
#define R_AX_PWR_UL_CTRL0           0xD240u
#define R_AX_PWR_UL_CTRL2           0xD248u
#define R_AX_PWR_MACID_LMT_TABLE0   0xD36Cu
#define R_AX_PWR_MACID_LMT_TABLE127 0xD568u

/* RF 寄存器编号与掩码（直接 MMIO 访问，无需 DAV/SWSI） */
#define RR_MOD          0x00u
#define RR_MOD_MASK     0x000F0000u
#define RR_MOD_V_RX     0x3u
#define RR_MODOPT       0x01u
#define RR_WLSEL        0x02u
#define RR_RSV1         0x05u
#define RR_RSV1_RST     (1u << 0)
#define RR_CFGCH        0x18u
#define RR_RCKC         0x1Bu
#define RR_RCKC_CA      0x00007C00u
#define RR_RCKS         0x1Cu
#define RR_RCKO         0x1Du
#define RR_RCKO_OFF     0x00003E00u
#define RR_TM2          0x43u
#define RR_TM2_OFF      0x000F0000u
#define RR_BIASA        0x60u
#define RR_BIASA_TXG    0x0000F000u
#define RR_BIASA_TXA    0x000F0000u
#define RR_DCK          0x92u
#define RR_DCK_FINE     (1u << 1)
#define RR_DCK_LV       (1u << 0)
#define RR_DCK1         0x93u
#define RR_DCK1_SEL     (1u << 3)
#define RR_DCK2         0x94u
#define RR_DCK2_CYCLE   0x000000FCu
#define RR_RFC          0xF0u
#define RR_RFC_CKEN     (1u << 1)

/* ---- 底层位操作与桥接辅助函数 ---- */
static uint32_t ctz32_u(uint32_t m) {
    uint32_t s = 0;
    if (!m)
        return 0;
    while ((m & 1u) == 0u) {
        m >>= 1;
        s++;
    }
    return s;
}

static uint32_t bb_r32(const struct kestrel_halbb_bridge *br, uint32_t addr) {
    return br->read32(br->dev, addr);
}

static void bb_w32(const struct kestrel_halbb_bridge *br, uint32_t addr,
                   uint32_t val) {
    br->write32(br->dev, addr, val);
}

static uint32_t bb_r32_mask(const struct kestrel_halbb_bridge *br,
                            uint32_t addr, uint32_t mask) {
    uint32_t v = bb_r32(br, addr);
    return (v & mask) >> ctz32_u(mask);
}

static void bb_w32_mask(const struct kestrel_halbb_bridge *br, uint32_t addr,
                        uint32_t mask, uint32_t val) {
    uint32_t sh = ctz32_u(mask);
    uint32_t cur = bb_r32(br, addr);
    cur = (cur & ~mask) | ((val << sh) & mask);
    bb_w32(br, addr, cur);
}

static void bb_w32_set(const struct kestrel_halbb_bridge *br, uint32_t addr,
                       uint32_t bits) {
    bb_w32(br, addr, bb_r32(br, addr) | bits);
}

static void bb_w32_clr(const struct kestrel_halbb_bridge *br, uint32_t addr,
                       uint32_t bits) {
    bb_w32(br, addr, bb_r32(br, addr) & ~bits);
}

static void pwr_w32(const struct kestrel_halbb_bridge *br, uint32_t addr,
                    uint32_t val) {
    if (br->write_pwr)
        br->write_pwr(br->dev, addr, val);
}

static void pwr_w32_mask(const struct kestrel_halbb_bridge *br, uint32_t addr,
                         uint32_t mask, uint32_t val) {
    if (!br->read_pwr || !br->write_pwr)
        return;
    uint32_t sh = ctz32_u(mask);
    uint32_t cur = br->read_pwr(br->dev, addr);
    cur = (cur & ~mask) | ((val << sh) & mask);
    br->write_pwr(br->dev, addr, cur);
}

static uint32_t rf_r(const struct kestrel_halbb_bridge *br, uint8_t path,
                     uint32_t addr, uint32_t mask) {
    return br->read_rf(br->dev, path, addr, mask);
}

static void rf_w(const struct kestrel_halbb_bridge *br, uint8_t path,
                 uint32_t addr, uint32_t mask, uint32_t val) {
    br->write_rf(br->dev, path, addr, mask, val);
}

static void delay_us_br(const struct kestrel_halbb_bridge *br, uint32_t us) {
    if (br->delay_us && us > 0u)
        br->delay_us(br->dev, us);
}

static int poll_bb_bit(const struct kestrel_halbb_bridge *br, uint32_t addr,
                       uint32_t mask, uint32_t step_us, uint32_t timeout_us) {
    uint32_t elapsed = 0;
    for (;;) {
        if (bb_r32_mask(br, addr, mask) != 0u)
            return 1;
        if (elapsed >= timeout_us)
            return 0;
        delay_us_br(br, step_us);
        elapsed += step_us;
    }
}

/* ---- PHY 参数表条件匹配与执行引擎（与 Linux rtw89/phy.c 一致） ---- */
static uint32_t phy_headline(uint32_t addr) { return (addr >> 28) & 0xFu; }
static uint32_t phy_target(uint32_t addr) { return addr & 0x0FFFFFFFu; }
static uint8_t phy_cond(uint32_t addr) { return (uint8_t)((addr >> 28) & 0xFu); }
static uint8_t phy_cond_rfe(uint32_t addr) { return (uint8_t)((addr >> 16) & 0xFFu); }
static uint8_t phy_cond_cv(uint32_t addr) { return (uint8_t)(addr & 0xFFu); }
static uint32_t phy_compare(uint8_t rfe, uint8_t cv) {
    return ((uint32_t)rfe << 16) | (uint32_t)cv;
}

int rtl8852a_sel_headline(const struct rtl8852a_phy_table *table,
                          uint32_t *headline_size, uint32_t *headline_idx,
                          uint8_t rfe, uint8_t cv) {
    uint32_t i;
    uint32_t compare;
    uint8_t cv_max = 0;
    int matched = 0;

    if (!table || !headline_size || !headline_idx)
        return -1;

    for (i = 0; i < table->n_regs; i++) {
        if (phy_headline(table->regs[i].addr) != PHY_HEADLINE_VALID)
            break;
    }
    *headline_size = i;
    if (*headline_size == 0u) {
        *headline_idx = 0u;
        return 0;
    }

    /* 优先级 1：RFE 与 CV 均精确匹配 */
    compare = phy_compare(rfe, cv);
    for (i = 0; i < *headline_size; i++) {
        if (phy_target(table->regs[i].addr) == compare) {
            *headline_idx = i;
            return 0;
        }
    }

    /* 优先级 2：RFE 精确匹配、CV 通配（0xFF） */
    compare = phy_compare(rfe, PHY_COND_DONT_CARE);
    for (i = 0; i < *headline_size; i++) {
        if (phy_target(table->regs[i].addr) == compare) {
            *headline_idx = i;
            return 0;
        }
    }

    /* 优先级 3：RFE 匹配且取表中最大 CV */
    for (i = 0; i < *headline_size; i++) {
        uint8_t rfe_p = phy_cond_rfe(table->regs[i].addr);
        uint8_t cv_p = phy_cond_cv(table->regs[i].addr);
        if (rfe_p == rfe && cv_p >= cv_max) {
            cv_max = cv_p;
            *headline_idx = i;
            matched = 1;
        }
    }
    if (matched)
        return 0;

    /* 优先级 4：RFE 通配（0xFF）且取表中最大 CV */
    cv_max = 0;
    for (i = 0; i < *headline_size; i++) {
        uint8_t rfe_p = phy_cond_rfe(table->regs[i].addr);
        uint8_t cv_p = phy_cond_cv(table->regs[i].addr);
        if (rfe_p == PHY_COND_DONT_CARE && cv_p >= cv_max) {
            cv_max = cv_p;
            *headline_idx = i;
            matched = 1;
        }
    }
    return matched ? 0 : -1;
}

typedef void (*reg2_apply_fn)(const struct kestrel_halbb_bridge *br,
                              const struct rtl8852a_reg2_def *reg,
                              uint8_t rf_path, void *extra);

static int apply_phy_table(const struct kestrel_halbb_bridge *br,
                           const struct rtl8852a_phy_table *table,
                           uint8_t rfe, uint8_t cv,
                           reg2_apply_fn apply, void *extra) {
    uint32_t headline_size = 0;
    uint32_t headline_idx = 0;
    uint32_t cfg_target = 0;
    uint32_t target = 0;
    int is_matched = 1;
    int target_found = 0;
    uint32_t i;

    if (rtl8852a_sel_headline(table, &headline_size, &headline_idx, rfe, cv) != 0)
        return 0;

    if (headline_size > 0u)
        cfg_target = phy_target(table->regs[headline_idx].addr);

    for (i = headline_size; i < table->n_regs; i++) {
        const struct rtl8852a_reg2_def *reg = &table->regs[i];
        uint8_t cond = phy_cond(reg->addr);
        switch (cond) {
        case PHY_COND_BRANCH_IF:
        case PHY_COND_BRANCH_ELIF:
            target = phy_target(reg->addr);
            break;
        case PHY_COND_BRANCH_ELSE:
            is_matched = 0;
            if (!target_found)
                return 0;
            break;
        case PHY_COND_BRANCH_END:
            is_matched = 1;
            target_found = 0;
            break;
        case PHY_COND_CHECK:
            if (target_found) {
                is_matched = 0;
                break;
            }
            if (target == cfg_target) {
                is_matched = 1;
                target_found = 1;
            } else {
                is_matched = 0;
                target_found = 0;
            }
            break;
        default:
            if (is_matched)
                apply(br, reg, table->rf_path, extra);
            break;
        }
    }
    return 1;
}

static void apply_delay_or_bb(const struct kestrel_halbb_bridge *br,
                              const struct rtl8852a_reg2_def *reg,
                              uint8_t rf_path, void *extra) {
    (void)rf_path;
    (void)extra;
    switch (reg->addr) {
    case 0xFEu: delay_us_br(br, 50000u); return;
    case 0xFDu: delay_us_br(br, 5000u); return;
    case 0xFCu: delay_us_br(br, 1000u); return;
    case 0xFBu: delay_us_br(br, 50u); return;
    case 0xFAu: delay_us_br(br, 5u); return;
    case 0xF9u: delay_us_br(br, 1u); return;
    default: break;
    }
    if (reg->data == BYPASS_CR_DATA)
        return;
    bb_w32(br, reg->addr, reg->data);
}

struct radio_h2c_accum {
    uint32_t pages[H2C_RF_PAGE_NUM][H2C_RF_PAGE_SIZE];
    uint32_t count;
};

static void apply_delay_or_rf(const struct kestrel_halbb_bridge *br,
                              const struct rtl8852a_reg2_def *reg,
                              uint8_t rf_path, void *extra) {
    struct radio_h2c_accum *acc = (struct radio_h2c_accum *)extra;
    switch (reg->addr) {
    case 0xFEu: delay_us_br(br, 50000u); return;
    case 0xFDu: delay_us_br(br, 5000u); return;
    case 0xFCu: delay_us_br(br, 1000u); return;
    case 0xFBu: delay_us_br(br, 50u); return;
    case 0xFAu: delay_us_br(br, 5u); return;
    case 0xF9u: delay_us_br(br, 1u); return;
    default: break;
    }
    rf_w(br, rf_path, reg->addr, RFREG_MASK, reg->data);
    if (acc) {
        uint32_t page = acc->count / H2C_RF_PAGE_SIZE;
        uint32_t idx = acc->count % H2C_RF_PAGE_SIZE;
        if (page < H2C_RF_PAGE_NUM) {
            acc->pages[page][idx] = ((reg->addr & 0xFFFu) << 20) | (reg->data & RFREG_MASK);
            acc->count++;
        }
    }
}

static int flush_radio_h2c(const struct kestrel_halbb_bridge *br,
                           uint8_t rf_path, const struct radio_h2c_accum *acc) {
    uint32_t remain;
    uint8_t page;
    uint8_t cls = (rf_path == 0u) ? OUTSRC_CL_RADIO_A : OUTSRC_CL_RADIO_B;

    if (!br->send_h2c || !acc || acc->count == 0u)
        return 1;

    remain = acc->count;
    for (page = 0u; page < H2C_RF_PAGE_NUM && remain > 0u; page++) {
        uint32_t chunk = (remain > H2C_RF_PAGE_SIZE) ? H2C_RF_PAGE_SIZE : remain;
        if (br->send_h2c(br->dev, cls, page, acc->pages[page],
                         (unsigned short)(chunk * 4u)) != 0)
            return 0;
        remain -= chunk;
    }
    return 1;
}

/* ---- RFK 5-字段动作表执行器（与 Linux rtw89_rfk_parser 一致） ---- */
static void run_rfk_tbl(const struct kestrel_halbb_bridge *br,
                        const struct rtl8852a_rfk_tbl *tbl) {
    uint32_t i;
    for (i = 0; i < tbl->size; i++) {
        const struct rtl8852a_reg5_def *d = &tbl->defs[i];
        switch (d->op) {
        case RTL8852A_RFK_WRF:
            rf_w(br, d->path, d->addr, d->mask, d->data);
            break;
        case RTL8852A_RFK_WM:
            bb_w32_mask(br, d->addr, d->mask, d->data);
            break;
        case RTL8852A_RFK_WS:
            bb_w32_set(br, d->addr, d->mask);
            break;
        case RTL8852A_RFK_WC:
            bb_w32_clr(br, d->addr, d->mask);
            break;
        case RTL8852A_RFK_DELAY:
            delay_us_br(br, d->data);
            break;
        default:
            break;
        }
    }
}

/* ---- 基带初始化、复位与功率参考配置 ---- */
static uint32_t calc_txpwr_ref(int16_t ref) {
    const uint8_t base_cw_0db = 0x27u;
    const uint16_t tssi_16dbm_cw = 0x12Cu;
    int16_t pwr_s10_3 = (int16_t)((ref << 1) + ((int16_t)base_cw_0db << 3));
    uint16_t bb_pwr_cw = (uint16_t)(pwr_s10_3 & 0x7);
    int16_t rf_pwr_cw = (int16_t)((pwr_s10_3 >> 3) & 0x3F);
    uint32_t pwr_cw;
    uint32_t tssi_ofst_cw;

    if (rf_pwr_cw < 15)
        rf_pwr_cw = 15;
    else if (rf_pwr_cw > 63)
        rf_pwr_cw = 63;

    pwr_cw = ((uint32_t)rf_pwr_cw << 3) | bb_pwr_cw;
    tssi_ofst_cw = (uint32_t)((int16_t)tssi_16dbm_cw + (ref << 1) - (16 << 3));
    return (tssi_ofst_cw << 18) | (pwr_cw << 9) | ((uint32_t)ref & 0x1FFu);
}

void rtl8852a_bb_reset_all(const struct kestrel_halbb_bridge *br) {
    if (!br)
        return;
    bb_w32_mask(br, R_RSTB_ASYNC, B_RSTB_ASYNC_ALL, 1u);
    bb_w32_mask(br, R_RSTB_ASYNC, B_RSTB_ASYNC_ALL, 0u);
    bb_w32_mask(br, R_RSTB_ASYNC, B_RSTB_ASYNC_ALL, 1u);
}

void rtl8852a_bb_reset(const struct kestrel_halbb_bridge *br) {
    if (!br)
        return;
    bb_w32_set(br, R_P0_TXPW_RSTB, B_P0_TXPW_RSTB_MANON);
    bb_w32_set(br, R_P0_TSSI_TRK, B_P0_TSSI_TRK_EN);
    bb_w32_set(br, R_P1_TXPW_RSTB, B_P1_TXPW_RSTB_MANON);
    bb_w32_set(br, R_P1_TSSI_TRK, B_P1_TSSI_TRK_EN);
    rtl8852a_bb_reset_all(br);
    bb_w32_clr(br, R_P0_TXPW_RSTB, B_P0_TXPW_RSTB_MANON);
    bb_w32_clr(br, R_P0_TSSI_TRK, B_P0_TSSI_TRK_EN);
    bb_w32_clr(br, R_P1_TXPW_RSTB, B_P1_TXPW_RSTB_MANON);
    bb_w32_clr(br, R_P1_TSSI_TRK, B_P1_TSSI_TRK_EN);
}

static void bb_sethw(const struct kestrel_halbb_bridge *br, uint8_t cut) {
    uint32_t addr;

    bb_w32_clr(br, R_P0_EN_SOUND_WO_NDP, B_P0_EN_SOUND_WO_NDP);
    bb_w32_clr(br, R_P1_EN_SOUND_WO_NDP, B_P1_EN_SOUND_WO_NDP);

    if (cut <= CHIP_CCV) {
        bb_w32_set(br, R_RSTB_WATCH_DOG, B_P0_RSTB_WATCH_DOG);
        bb_w32(br, R_BRK_ASYNC_RST_EN_1, 0x864FA000u);
        bb_w32(br, R_BRK_ASYNC_RST_EN_2, 0x43Fu);
        bb_w32(br, R_BRK_ASYNC_RST_EN_3, 0x7FFFu);
        bb_w32_set(br, R_SPOOF_ASYNC_RST, B_SPOOF_ASYNC_RST);
        bb_w32_set(br, R_P0_TXPW_RSTB, B_P0_TXPW_RSTB_MANON);
        bb_w32_set(br, R_P1_TXPW_RSTB, B_P1_TXPW_RSTB_MANON);
        bb_w32_set(br, R_PLCP_HISTOGRAM, B_STS_PARSING_TIME);
    }

    bb_w32_mask(br, R_CFO_TRK0, B_CFO_TRK_MSK, 0x1Fu);
    bb_w32_mask(br, R_CFO_TRK1, B_CFO_TRK_MSK, 0x0Cu);
    bb_w32_mask(br, R_MAC_SEL, B_MAC_SEL_MOD, 0x0u);
    /* PHY 1 的 R_MAC_SEL 位于 +0x2000 偏移（0x29A4） */
    bb_w32_mask(br, R_MAC_SEL + 0x2000u, B_MAC_SEL_MOD, 0x0u);
    bb_w32_clr(br, R_NDP_BRK0, B_NDP_RU_BRK);
    bb_w32_set(br, R_NDP_BRK1, B_NDP_RU_BRK);

    /* 清空 MACID 功率限制表（R_AX_PWR_MACID_LMT_TABLE0..127） */
    for (addr = R_AX_PWR_MACID_LMT_TABLE0; addr <= R_AX_PWR_MACID_LMT_TABLE127;
         addr += 4u) {
        pwr_w32(br, addr, 0u);
    }
}

int rtl8852a_bb_init(const struct kestrel_halbb_bridge *br, uint8_t rfe_type,
                     uint8_t cut) {
    static const uint32_t txpwr_base[2] = {0x5800u, 0x7800u};
    uint32_t ref_val;
    int i;

    if (!br || !br->read32 || !br->write32)
        return 0;

    if (!apply_phy_table(br, &rtl8852a_phy_bb_table, rfe_type, cut,
                         apply_delay_or_bb, NULL))
        return 0;

    /* rtw8852a_init_txpwr_unit */
    pwr_w32(br, R_AX_PWR_UL_CTRL2, 0x07763333u);
    pwr_w32(br, R_AX_PWR_COEXT_CTRL, 0x01EBF004u);
    pwr_w32(br, R_AX_PWR_UL_CTRL0, 0x0002F8FFu);

    /* rtw8852a_bb_sethw */
    bb_sethw(br, cut);

    /* rtw8852a_set_txpwr_ref（OFDM 与 CCK 基线） */
    pwr_w32_mask(br, R_AX_PWR_RATE_CTRL, 0x0FFFFC00u, 0x0u);
    ref_val = calc_txpwr_ref(0);
    for (i = 0; i < 2; i++) {
        bb_w32_mask(br, txpwr_base[i] + 0x4u, 0x07FFFFFFu, ref_val);
        bb_w32_mask(br, txpwr_base[i] + 0x8u, 0x07FFFFFFu, ref_val);
    }

    rtl8852a_bb_reset(br);
    return 1;
}

void rtl8852a_bb_rx_bringup(const struct kestrel_halbb_bridge *br) {
    if (!br || !br->read32 || !br->write32)
        return;
    /*
     * 关闭 BTG 对 RX 路径的旁路/限幅，将 PMAC 授权指向正常 Wi-Fi 接收。
     * 对应 Linux rtw8852a_ctrl_btg_bt_rx(rtwdev, false, RTW89_PHY_0)。
     */
    bb_w32_mask(br, R_PATH0_BTG, B_PATH0_BTG_SHEN, 0x0u);
    bb_w32_mask(br, R_PATH1_BTG, B_PATH1_BTG_SHEN, 0x0u);
    bb_w32_mask(br, R_PMAC_GNT, B_PMAC_GNT_P1, 0xFu);
    bb_w32_mask(br, R_PMAC_GNT, B_PMAC_GNT_P2, 0x4u);
    /* 关闭射频层 GNT 调试覆盖（对应 rtw8852a_btc_init_cfg） */
    if (br->write_rf) {
        rf_w(br, 0u, RR_WLSEL, RFREG_MASK, 0x0u);
        rf_w(br, 1u, RR_WLSEL, RFREG_MASK, 0x0u);
    }
}

int rtl8852a_config_radio(const struct kestrel_halbb_bridge *br,
                          uint8_t rfe_type, uint8_t cut) {
    struct radio_h2c_accum acc;

    if (!br || !br->write_rf)
        return 0;

    /* Path A（若板卡 EFUSE RFE 不在 10 个显式射频表头内，安全回退到标准 M.2 iFEM RFE 50） */
    memset(&acc, 0, sizeof(acc));
    if (!apply_phy_table(br, &rtl8852a_phy_radioa_table, rfe_type, cut,
                         apply_delay_or_rf, &acc)) {
        memset(&acc, 0, sizeof(acc));
        if (!apply_phy_table(br, &rtl8852a_phy_radioa_table, 50u, cut,
                             apply_delay_or_rf, &acc))
            return 0;
        rfe_type = 50u;
    }
    if (!flush_radio_h2c(br, 0u, &acc))
        return 0;

    /* Path B */
    memset(&acc, 0, sizeof(acc));
    if (!apply_phy_table(br, &rtl8852a_phy_radiob_table, rfe_type, cut,
                         apply_delay_or_rf, &acc))
        return 0;
    if (!flush_radio_h2c(br, 1u, &acc))
        return 0;

    return 1;
}

/* ---- NCTL 与 RCK 校准 ---- */
static void preinit_rf_nctl(const struct kestrel_halbb_bridge *br) {
    uint32_t elapsed = 0;

    bb_w32_set(br, R_IOQ_IQK_DPK, 0x3u);
    bb_w32_set(br, R_GNT_BT_WGT_EN, 0x1u);
    bb_w32_set(br, R_P0_PATH_RST, 0x08000000u);
    bb_w32_set(br, R_P1_PATH_RST, 0x08000000u);
    bb_w32(br, R_NCTL_CFG, 0x8u);

    for (;;) {
        uint32_t val;
        bb_w32(br, 0x8080u, 0x4u);
        delay_us_br(br, 1u);
        val = bb_r32(br, 0x8080u);
        if (val == 0x4u || elapsed >= 1000u)
            break;
        delay_us_br(br, 10u);
        elapsed += 10u;
    }
}

static void rck_path(const struct kestrel_halbb_bridge *br, uint8_t path) {
    uint32_t rf_reg5;
    uint32_t rck_val;
    uint32_t elapsed = 0;

    rf_reg5 = rf_r(br, path, RR_RSV1, RFREG_MASK);
    rf_w(br, path, RR_RSV1, RR_RSV1_RST, 0x0u);
    rf_w(br, path, RR_MOD, RR_MOD_MASK, RR_MOD_V_RX);

    /* 触发 RCK */
    rf_w(br, path, RR_RCKC, RFREG_MASK, 0x00240u);
    for (;;) {
        if (rf_r(br, path, RR_RCKS, (1u << 3)) != 0u || elapsed >= 20u)
            break;
        delay_us_br(br, 2u);
        elapsed += 2u;
    }

    rck_val = rf_r(br, path, RR_RCKC, RR_RCKC_CA);
    rf_w(br, path, RR_RCKC, RFREG_MASK, rck_val);

    /* RCK_ADC_OFFSET */
    rf_w(br, path, RR_RCKO, RR_RCKO_OFF, 0x4u);
    rf_w(br, path, RR_RFC, RR_RFC_CKEN, 0x1u);
    rf_w(br, path, RR_RFC, RR_RFC_CKEN, 0x0u);
    rf_w(br, path, RR_RSV1, RFREG_MASK, rf_reg5);
}

void rtl8852a_rfk_init(const struct kestrel_halbb_bridge *br, uint8_t rfe_type,
                       uint8_t cut) {
    if (!br || !br->read32 || !br->write32 || !br->read_rf || !br->write_rf)
        return;

    preinit_rf_nctl(br);
    apply_phy_table(br, &rtl8852a_phy_nctl_table, rfe_type, cut,
                    apply_delay_or_bb, NULL);
    rck_path(br, 0u);
    rck_path(br, 1u);
}

/* ---- DACK / ADDCK 校准（与 Linux rtw8852a_rfk.c 保持逐寄存器一致） ---- */
struct rtl8852a_dack_state {
    uint8_t msbk_d[2][2][16];
    uint8_t dadck_d[2][2];
    uint16_t addck_d[2][2];
    uint16_t biask_d[2][2];
};

static void check_addc_path(const struct kestrel_halbb_bridge *br,
                            uint8_t path) {
    uint32_t i;
    run_rfk_tbl(br, path == 0u ? &rtl8852a_rfk_check_addc_defs_a_tbl
                               : &rtl8852a_rfk_check_addc_defs_b_tbl);
    /* 采样稳定读数，与 Linux _check_addc 相同次数 */
    for (i = 0; i < 100u; i++)
        (void)bb_r32(br, R_DBG32_D);
}

static void check_dadc_path(const struct kestrel_halbb_bridge *br,
                            uint8_t path) {
    run_rfk_tbl(br, path == 0u ? &rtl8852a_rfk_check_dadc_defs_f_a_tbl
                               : &rtl8852a_rfk_check_dadc_defs_f_b_tbl);
    check_addc_path(br, path);
    run_rfk_tbl(br, path == 0u ? &rtl8852a_rfk_check_dadc_defs_r_a_tbl
                               : &rtl8852a_rfk_check_dadc_defs_r_b_tbl);
}

static void addck_run(const struct kestrel_halbb_bridge *br) {
    /* S0 */
    run_rfk_tbl(br, &rtl8852a_rfk_addck_reset_defs_a_tbl);
    check_addc_path(br, 0u);
    run_rfk_tbl(br, &rtl8852a_rfk_addck_trigger_defs_a_tbl);
    (void)poll_bb_bit(br, 0x1E00u, (1u << 0), 1u, 10000u);
    check_addc_path(br, 0u);
    run_rfk_tbl(br, &rtl8852a_rfk_addck_restore_defs_a_tbl);

    /* S1 */
    run_rfk_tbl(br, &rtl8852a_rfk_addck_reset_defs_b_tbl);
    check_addc_path(br, 1u);
    run_rfk_tbl(br, &rtl8852a_rfk_addck_trigger_defs_b_tbl);
    (void)poll_bb_bit(br, 0x3E00u, (1u << 0), 1u, 10000u);
    check_addc_path(br, 1u);
    run_rfk_tbl(br, &rtl8852a_rfk_addck_restore_defs_b_tbl);
}

static void addck_backup_and_reload(const struct kestrel_halbb_bridge *br,
                                    struct rtl8852a_dack_state *st) {
    bb_w32_clr(br, R_S0_RXDC2, B_S0_RXDC2_SEL);
    st->addck_d[0][0] = (uint16_t)bb_r32_mask(br, R_S0_ADDCK, B_S0_ADDCK_Q);
    st->addck_d[0][1] = (uint16_t)bb_r32_mask(br, R_S0_ADDCK, B_S0_ADDCK_I);

    bb_w32_clr(br, R_S1_RXDC2, B_S1_RXDC2_SEL);
    st->addck_d[1][0] = (uint16_t)bb_r32_mask(br, R_S1_ADDCK, B_S1_ADDCK_Q);
    st->addck_d[1][1] = (uint16_t)bb_r32_mask(br, R_S1_ADDCK, B_S1_ADDCK_I);

    /* 重载到 RXDC 补偿寄存器 */
    bb_w32_mask(br, R_S0_RXDC, B_S0_RXDC_I, st->addck_d[0][0]);
    bb_w32_mask(br, R_S0_RXDC2, B_S0_RXDC2_Q2, st->addck_d[0][1] >> 6);
    bb_w32_mask(br, R_S0_RXDC, B_S0_RXDC_Q, st->addck_d[0][1] & 0x3Fu);
    bb_w32_set(br, R_S0_RXDC2, B_S0_RXDC2_MEN);

    bb_w32_mask(br, R_S1_RXDC, B_S1_RXDC_I, st->addck_d[1][0]);
    bb_w32_mask(br, R_S1_RXDC2, B_S1_RXDC2_Q2, st->addck_d[1][1] >> 6);
    bb_w32_mask(br, R_S1_RXDC, B_S1_RXDC_Q, st->addck_d[1][1] & 0x3Fu);
    bb_w32_set(br, R_S1_RXDC2, B_S1_RXDC2_EN);
}

static void dack_reload_path(const struct kestrel_halbb_bridge *br,
                             const struct rtl8852a_dack_state *st,
                             uint8_t path) {
    uint8_t idx;
    uint32_t path_off = (path == 0u) ? 0u : 0x2000u;

    for (idx = 0u; idx < 2u; idx++) {
        uint32_t tmp_off = path_off + ((idx == 0u) ? 0u : 0x50u);
        uint32_t tmp;
        uint32_t i;

        tmp = 0u;
        for (i = 0u; i < 4u; i++)
            tmp |= ((uint32_t)st->msbk_d[path][idx][i + 12u]) << (i * 8u);
        bb_w32(br, 0x5E14u + tmp_off, tmp);

        tmp = 0u;
        for (i = 0u; i < 4u; i++)
            tmp |= ((uint32_t)st->msbk_d[path][idx][i + 8u]) << (i * 8u);
        bb_w32(br, 0x5E18u + tmp_off, tmp);

        tmp = 0u;
        for (i = 0u; i < 4u; i++)
            tmp |= ((uint32_t)st->msbk_d[path][idx][i + 4u]) << (i * 8u);
        bb_w32(br, 0x5E1Cu + tmp_off, tmp);

        tmp = 0u;
        for (i = 0u; i < 4u; i++)
            tmp |= ((uint32_t)st->msbk_d[path][idx][i]) << (i * 8u);
        bb_w32(br, 0x5E20u + tmp_off, tmp);

        tmp = (((uint32_t)st->biask_d[path][idx]) << 22) |
              (((uint32_t)st->dadck_d[path][idx]) << 14);
        bb_w32(br, 0x5E24u + tmp_off, tmp);
    }

    run_rfk_tbl(br, path == 0u ? &rtl8852a_rfk_dack_reload_defs_a_tbl
                               : &rtl8852a_rfk_dack_reload_defs_b_tbl);
}

static void dack_s0(const struct kestrel_halbb_bridge *br,
                    struct rtl8852a_dack_state *st) {
    uint8_t i;

    run_rfk_tbl(br, &rtl8852a_rfk_dack_defs_f_a_tbl);
    (void)poll_bb_bit(br, 0x5E28u, (1u << 15), 1u, 10000u);
    (void)poll_bb_bit(br, 0x5E78u, (1u << 15), 1u, 10000u);

    run_rfk_tbl(br, &rtl8852a_rfk_dack_defs_m_a_tbl);
    (void)poll_bb_bit(br, 0x5E48u, (1u << 17), 1u, 10000u);
    (void)poll_bb_bit(br, 0x5E98u, (1u << 17), 1u, 10000u);

    run_rfk_tbl(br, &rtl8852a_rfk_dack_defs_r_a_tbl);
    check_dadc_path(br, 0u);

    /* 备份 S0 校准值 */
    bb_w32_set(br, R_S0_DACKI, B_S0_DACKI_EN);
    bb_w32_set(br, R_S0_DACKQ, B_S0_DACKQ_EN);
    bb_w32_set(br, R_P0_NRBW, B_P0_NRBW_DBG);
    for (i = 0u; i < 16u; i++) {
        bb_w32_mask(br, R_S0_DACKI, B_S0_DACKI_AR, i);
        st->msbk_d[0][0][i] = (uint8_t)bb_r32_mask(br, R_S0_DACKI7, B_S0_DACKI7_K);
        bb_w32_mask(br, R_S0_DACKQ, B_S0_DACKQ_AR, i);
        st->msbk_d[0][1][i] = (uint8_t)bb_r32_mask(br, R_S0_DACKQ7, B_S0_DACKQ7_K);
    }
    st->biask_d[0][0] = (uint16_t)bb_r32_mask(br, R_S0_DACKI2, B_S0_DACKI2_K);
    st->biask_d[0][1] = (uint16_t)bb_r32_mask(br, R_S0_DACKQ2, B_S0_DACKQ2_K);
    st->dadck_d[0][0] = (uint8_t)(bb_r32_mask(br, R_S0_DACKI8, B_S0_DACKI8_K) - 8u);
    st->dadck_d[0][1] = (uint8_t)(bb_r32_mask(br, R_S0_DACKQ8, B_S0_DACKQ8_K) - 8u);

    dack_reload_path(br, st, 0u);
    bb_w32_clr(br, R_P0_NRBW, B_P0_NRBW_DBG);
}

static void dack_s1(const struct kestrel_halbb_bridge *br,
                    struct rtl8852a_dack_state *st) {
    uint8_t i;

    run_rfk_tbl(br, &rtl8852a_rfk_dack_defs_f_b_tbl);
    (void)poll_bb_bit(br, 0x7E28u, (1u << 15), 1u, 10000u);
    (void)poll_bb_bit(br, 0x7E78u, (1u << 15), 1u, 10000u);

    run_rfk_tbl(br, &rtl8852a_rfk_dack_defs_m_b_tbl);
    (void)poll_bb_bit(br, 0x7E48u, (1u << 17), 1u, 10000u);
    (void)poll_bb_bit(br, 0x7E98u, (1u << 17), 1u, 10000u);

    run_rfk_tbl(br, &rtl8852a_rfk_dack_defs_r_b_tbl);
    check_dadc_path(br, 1u);

    /* 备份 S1 校准值 */
    bb_w32_set(br, R_S1_DACKI, B_S1_DACKI_EN);
    bb_w32_set(br, R_S1_DACKQ, B_S1_DACKQ_EN);
    bb_w32_set(br, R_P1_DBGMOD, B_P1_DBGMOD_ON);
    for (i = 0u; i < 16u; i++) {
        bb_w32_mask(br, R_S1_DACKI, B_S1_DACKI_AR, i);
        st->msbk_d[1][0][i] = (uint8_t)bb_r32_mask(br, R_S1_DACKI7, B_S1_DACKI7_K);
        bb_w32_mask(br, R_S1_DACKQ, B_S1_DACKQ_AR, i);
        st->msbk_d[1][1][i] = (uint8_t)bb_r32_mask(br, R_S1_DACKQ7, B_S1_DACKQ7_K);
    }
    st->biask_d[1][0] = (uint16_t)bb_r32_mask(br, R_S1_DACKI2, B_S1_DACKI2_K);
    st->biask_d[1][1] = (uint16_t)bb_r32_mask(br, R_S1_DACKQ2, B_S1_DACKQ2_K);
    st->dadck_d[1][0] = (uint8_t)(bb_r32_mask(br, R_S1_DACKI8, B_S1_DACKI8_K) - 8u);
    st->dadck_d[1][1] = (uint8_t)(bb_r32_mask(br, R_S1_DACKQ8, B_S1_DACKQ8_K) - 8u);

    dack_reload_path(br, st, 1u);
    bb_w32_clr(br, R_P1_DBGMOD, B_P1_DBGMOD_ON);
}

void rtl8852a_dack(const struct kestrel_halbb_bridge *br) {
    struct rtl8852a_dack_state st;
    uint32_t rf0_0, rf1_0;

    if (!br || !br->read32 || !br->write32 || !br->read_rf || !br->write_rf)
        return;

    memset(&st, 0, sizeof(st));
    rf0_0 = rf_r(br, 0u, RR_MOD, RFREG_MASK);
    rf1_0 = rf_r(br, 1u, RR_MOD, RFREG_MASK);

    run_rfk_tbl(br, &rtl8852a_rfk_afe_init_defs_tbl);
    rf_w(br, 0u, RR_RSV1, RR_RSV1_RST, 0x0u);
    rf_w(br, 1u, RR_RSV1, RR_RSV1_RST, 0x0u);
    rf_w(br, 0u, RR_MOD, RFREG_MASK, 0x30001u);
    rf_w(br, 1u, RR_MOD, RFREG_MASK, 0x30001u);

    addck_run(br);
    addck_backup_and_reload(br, &st);

    rf_w(br, 0u, RR_MOD, RFREG_MASK, 0x40001u);
    rf_w(br, 1u, RR_MOD, RFREG_MASK, 0x40001u);
    rf_w(br, 0u, RR_MODOPT, RFREG_MASK, 0x0u);
    rf_w(br, 1u, RR_MODOPT, RFREG_MASK, 0x0u);

    dack_s0(br, &st);
    dack_s1(br, &st);

    rf_w(br, 0u, RR_MOD, RFREG_MASK, rf0_0);
    rf_w(br, 1u, RR_MOD, RFREG_MASK, rf1_0);
    rf_w(br, 0u, RR_RSV1, RR_RSV1_RST, 0x1u);
    rf_w(br, 1u, RR_RSV1, RR_RSV1_RST, 0x1u);
}

/* ---- RX-DCK 校准 ---- */
static void set_rx_dck_path(const struct kestrel_halbb_bridge *br,
                            uint8_t path, int is_afe) {
    uint32_t off = ((uint32_t)path) << 13;
    uint32_t ori_val = bb_r32(br, R_P0_RXCK + off);

    if (is_afe) {
        bb_w32_set(br, R_P0_NRBW + off, B_P0_NRBW_DBG);
        bb_w32_set(br, R_P0_RXCK + off, B_P0_RXCK_ON);
        bb_w32_mask(br, R_P0_RXCK + off, B_P0_RXCK_VAL, 0x3u);
        bb_w32_set(br, R_S0_RXDC2 + off, B_S0_RXDC2_MEN);
        bb_w32_mask(br, R_S0_RXDC2 + off, B_S0_RXDC2_AVG, 0x3u);
        bb_w32_mask(br, R_ANAPAR_PW15, B_ANAPAR_PW15_H, 0x3u);
        bb_w32_clr(br, R_ANAPAR, B_ANAPAR_ADCCLK);
        bb_w32_clr(br, R_ANAPAR, B_ANAPAR_FLTRST);
        bb_w32_set(br, R_ANAPAR, B_ANAPAR_FLTRST);
        bb_w32_mask(br, R_ANAPAR, B_ANAPAR_CRXBB, 0x1u);
    }

    rf_w(br, path, RR_DCK2, RR_DCK2_CYCLE, 0x3Fu);
    rf_w(br, path, RR_DCK1, RR_DCK1_SEL, is_afe ? 1u : 0u);
    rf_w(br, path, RR_DCK, RR_DCK_LV, 0x0u);
    rf_w(br, path, RR_DCK, RR_DCK_LV, 0x1u);
    delay_us_br(br, 600u);
    rf_w(br, path, RR_DCK, RR_DCK_LV, 0x0u);

    if (is_afe) {
        bb_w32_clr(br, R_P0_NRBW + off, B_P0_NRBW_DBG);
        bb_w32(br, R_P0_RXCK + off, ori_val);
    }
}

void rtl8852a_rx_dck(const struct kestrel_halbb_bridge *br, int is_afe) {
    uint8_t path;

    if (!br || !br->read32 || !br->write32 || !br->read_rf || !br->write_rf)
        return;

    for (path = 0u; path < 2u; path++) {
        uint32_t rf_reg5 = rf_r(br, path, RR_RSV1, RFREG_MASK);
        uint32_t dck_tune = rf_r(br, path, RR_DCK, RR_DCK_FINE);

        rf_w(br, path, RR_RSV1, RR_RSV1_RST, 0x0u);
        rf_w(br, path, RR_DCK, RR_DCK_FINE, 0x0u);
        rf_w(br, path, RR_MOD, RR_MOD_MASK, RR_MOD_V_RX);
        set_rx_dck_path(br, path, is_afe);
        rf_w(br, path, RR_DCK, RR_DCK_FINE, dck_tune);
        rf_w(br, path, RR_RSV1, RFREG_MASK, rf_reg5);
    }
}

/* ---- 信道与带宽配置（与 Linux rtw8852a.c 一致） ---- */
uint8_t rtl8852a_calc_pri_ch_idx(uint8_t pri_ch, uint8_t central_ch,
                                 uint8_t halbb_bw) {
    if (halbb_bw == RTL8852A_BW_40) {
        if (pri_ch > central_ch)
            return RTL8852A_SC_20_UPPER;
        if (pri_ch < central_ch)
            return RTL8852A_SC_20_LOWER;
        return RTL8852A_SC_DONT_CARE;
    }
    if (halbb_bw == RTL8852A_BW_80) {
        if (pri_ch > central_ch)
            return (uint8_t)((pri_ch - central_ch) >> 1);
        if (pri_ch < central_ch)
            return (uint8_t)(((central_ch - pri_ch) >> 1) + 1u);
        return RTL8852A_SC_DONT_CARE;
    }
    return RTL8852A_SC_DONT_CARE;
}

static const uint32_t kScoBarkerThreshold[14] = {
    0x1CFEAu, 0x1D0E1u, 0x1D1D7u, 0x1D2CDu, 0x1D3C3u, 0x1D4B9u, 0x1D5B0u,
    0x1D6A6u, 0x1D79Cu, 0x1D892u, 0x1D988u, 0x1DA7Fu, 0x1DB75u, 0x1DDC4u,
};

static const uint32_t kScoCckThreshold[14] = {
    0x27DE3u, 0x27F35u, 0x28088u, 0x281DAu, 0x2832Du, 0x2847Fu, 0x285D2u,
    0x28724u, 0x28877u, 0x289C9u, 0x28B1Cu, 0x28C6Eu, 0x28DC1u, 0x290EDu,
};

static void ctrl_sco_cck(const struct kestrel_halbb_bridge *br, uint8_t pri_ch,
                         uint8_t central_ch, uint8_t halbb_bw) {
    uint8_t ch_elem;
    if (halbb_bw == RTL8852A_BW_20 || halbb_bw == RTL8852A_BW_5 ||
        halbb_bw == RTL8852A_BW_10) {
        if (central_ch < 1u || central_ch > 14u)
            return;
        ch_elem = (uint8_t)(central_ch - 1u);
    } else if (halbb_bw == RTL8852A_BW_40) {
        if (pri_ch < 1u || pri_ch > 14u)
            return;
        ch_elem = (uint8_t)(pri_ch - 1u);
    } else {
        return;
    }
    bb_w32_mask(br, R_RXSCOBC, B_RXSCOBC_TH, kScoBarkerThreshold[ch_elem]);
    bb_w32_mask(br, R_RXSCOCCK, B_RXSCOCCK_TH, kScoCckThreshold[ch_elem]);
}

static uint8_t sco_mapping(uint8_t central_ch) {
    if (central_ch == 1u)
        return 109u;
    if (central_ch >= 2u && central_ch <= 6u)
        return 108u;
    if (central_ch >= 7u && central_ch <= 10u)
        return 107u;
    if (central_ch >= 11u && central_ch <= 14u)
        return 106u;
    if (central_ch == 36u || central_ch == 38u)
        return 51u;
    if (central_ch >= 40u && central_ch <= 58u)
        return 50u;
    if (central_ch >= 60u && central_ch <= 64u)
        return 49u;
    if (central_ch == 100u || central_ch == 102u)
        return 48u;
    if (central_ch >= 104u && central_ch <= 126u)
        return 47u;
    if (central_ch >= 128u && central_ch <= 151u)
        return 46u;
    if (central_ch >= 153u && central_ch <= 177u)
        return 45u;
    return 0u;
}

static void ch_setting_path(const struct kestrel_halbb_bridge *br,
                            uint8_t central_ch, uint8_t path) {
    uint32_t val = rf_r(br, path, RR_CFGCH, RFREG_MASK);
    if (val == INV_RF_DATA)
        return;
    val &= ~0x303FFu;
    val |= (uint32_t)central_ch;
    if (central_ch > 14u)
        val |= (1u << 16) | (1u << 8);
    rf_w(br, path, RR_CFGCH, RFREG_MASK, val);
}

static void bw_setting_path(const struct kestrel_halbb_bridge *br,
                            uint8_t halbb_bw, uint8_t path) {
    static const uint32_t adc_sel[2] = {0x12D0u, 0x32D0u};
    static const uint32_t wbadc_sel[2] = {0x12ECu, 0x32ECu};
    uint32_t val = rf_r(br, path, RR_CFGCH, RFREG_MASK);

    if (val == INV_RF_DATA)
        return;

    val &= ~((1u << 11) | (1u << 10));
    switch (halbb_bw) {
    case RTL8852A_BW_5:
        bb_w32_mask(br, adc_sel[path], 0x6000u, 0x1u);
        bb_w32_mask(br, wbadc_sel[path], 0x30u, 0x0u);
        val |= (1u << 11) | (1u << 10);
        break;
    case RTL8852A_BW_10:
        bb_w32_mask(br, adc_sel[path], 0x6000u, 0x2u);
        bb_w32_mask(br, wbadc_sel[path], 0x30u, 0x1u);
        val |= (1u << 11) | (1u << 10);
        break;
    case RTL8852A_BW_20:
        bb_w32_mask(br, adc_sel[path], 0x6000u, 0x0u);
        bb_w32_mask(br, wbadc_sel[path], 0x30u, 0x2u);
        val |= (1u << 11) | (1u << 10);
        break;
    case RTL8852A_BW_40:
        bb_w32_mask(br, adc_sel[path], 0x6000u, 0x0u);
        bb_w32_mask(br, wbadc_sel[path], 0x30u, 0x2u);
        val |= (1u << 11);
        break;
    case RTL8852A_BW_80:
        bb_w32_mask(br, adc_sel[path], 0x6000u, 0x0u);
        bb_w32_mask(br, wbadc_sel[path], 0x30u, 0x2u);
        val |= (1u << 10);
        break;
    default:
        return;
    }
    rf_w(br, path, RR_CFGCH, RFREG_MASK, val);
}

void rtl8852a_rf_set_ch_bw(const struct kestrel_halbb_bridge *br,
                           uint8_t central_ch, uint8_t halbb_bw) {
    if (!br || !br->read_rf || !br->write_rf || !br->read32 || !br->write32)
        return;
    ch_setting_path(br, central_ch, 0u);
    ch_setting_path(br, central_ch, 1u);
    bw_setting_path(br, halbb_bw, 0u);
    bw_setting_path(br, halbb_bw, 1u);
}

static void ctrl_ch(const struct kestrel_halbb_bridge *br, uint8_t central_ch) {
    int is_2g = (central_ch <= 14u);
    uint8_t sco_comp = sco_mapping(central_ch);

    ch_setting_path(br, central_ch, 0u);
    bb_w32_mask(br, R_PATH0_TIA_ERR_G1, B_PATH0_TIA_ERR_G1_SEL, is_2g ? 1u : 0u);

    ch_setting_path(br, central_ch, 1u);
    bb_w32_mask(br, R_P1_MODE, B_P1_MODE_SEL, is_2g ? 1u : 0u);

    bb_w32_mask(br, R_FC0_BW, B_FC0_BW_INV, sco_comp);
    bb_w32_mask(br, R_BANDEDGE, B_BANDEDGE_EN, is_2g ? 1u : 0u);

    /* CCK 发送滤波器系数（14 信道与 1..13 信道区分） */
    if (central_ch == 14u) {
        bb_w32_mask(br, R_TXFIR0, B_TXFIR_MASK, 0x3B13FFu);
        bb_w32_mask(br, R_TXFIR2, B_TXFIR_MASK, 0x1C42DEu);
        bb_w32_mask(br, R_TXFIR4, B_TXFIR_MASK, 0xFDB0ADu);
        bb_w32_mask(br, R_TXFIR6, B_TXFIR_MASK, 0xF60F6Eu);
        bb_w32_mask(br, R_TXFIR8, B_TXFIR_MASK, 0xFD8F92u);
        bb_w32_mask(br, R_TXFIRA, B_TXFIR_MASK, 0x02D011u);
        bb_w32_mask(br, R_TXFIRC, B_TXFIR_MASK, 0x01C02Cu);
        bb_w32_mask(br, R_TXFIRE, B_TXFIR_MASK, 0xFFF00Au);
    } else {
        bb_w32_mask(br, R_TXFIR0, B_TXFIR_MASK, 0x3D23FFu);
        bb_w32_mask(br, R_TXFIR2, B_TXFIR_MASK, 0x29B354u);
        bb_w32_mask(br, R_TXFIR4, B_TXFIR_MASK, 0x0FC1C8u);
        bb_w32_mask(br, R_TXFIR6, B_TXFIR_MASK, 0xFDB053u);
        bb_w32_mask(br, R_TXFIR8, B_TXFIR_MASK, 0xF86F9Au);
        bb_w32_mask(br, R_TXFIRA, B_TXFIR_MASK, 0xFAEF92u);
        bb_w32_mask(br, R_TXFIRC, B_TXFIR_MASK, 0xFE5FCCu);
        bb_w32_mask(br, R_TXFIRE, B_TXFIR_MASK, 0xFFDFF5u);
    }
}

static void ctrl_bw(const struct kestrel_halbb_bridge *br, uint8_t pri_ch_idx,
                    uint8_t halbb_bw) {
    switch (halbb_bw) {
    case RTL8852A_BW_5:
        bb_w32_mask(br, R_FC0_BW, B_FC0_BW_SET, 0x0u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_SBW, 0x1u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_PRICH, 0x0u);
        break;
    case RTL8852A_BW_10:
        bb_w32_mask(br, R_FC0_BW, B_FC0_BW_SET, 0x0u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_SBW, 0x2u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_PRICH, 0x0u);
        break;
    case RTL8852A_BW_20:
        bb_w32_mask(br, R_FC0_BW, B_FC0_BW_SET, 0x0u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_SBW, 0x0u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_PRICH, 0x0u);
        break;
    case RTL8852A_BW_40:
        bb_w32_mask(br, R_FC0_BW, B_FC0_BW_SET, 0x1u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_SBW, 0x0u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_PRICH, pri_ch_idx);
        bb_w32_mask(br, R_RXSC, B_RXSC_EN,
                    (pri_ch_idx == RTL8852A_SC_20_UPPER) ? 1u : 0u);
        break;
    case RTL8852A_BW_80:
        bb_w32_mask(br, R_FC0_BW, B_FC0_BW_SET, 0x2u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_SBW, 0x0u);
        bb_w32_mask(br, R_CHBW_MOD, B_CHBW_MOD_PRICH, pri_ch_idx);
        break;
    default:
        break;
    }

    bw_setting_path(br, halbb_bw, 0u);
    bw_setting_path(br, halbb_bw, 1u);
}

static void spur_elimination(const struct kestrel_halbb_bridge *br,
                             uint8_t central_ch) {
    if (central_ch == 153u) {
        bb_w32_mask(br, R_P0_NBIIDX, B_P0_NBIIDX_VAL, 0x210u);
        bb_w32_mask(br, R_P1_NBIIDX, B_P1_NBIIDX_VAL, 0x210u);
        bb_w32_mask(br, R_SEG0CSI, B_SEG0CSI_IDX, 0x7C0u);
        bb_w32_mask(br, R_P0_NBIIDX, B_P0_NBIIDX_NOTCH_EN, 0x1u);
        bb_w32_mask(br, R_P1_NBIIDX, B_P1_NBIIDX_NOTCH_EN, 0x1u);
        bb_w32_mask(br, R_SEG0CSI_EN, B_SEG0CSI_EN, 0x1u);
    } else if (central_ch == 151u) {
        bb_w32_mask(br, R_P0_NBIIDX, B_P0_NBIIDX_VAL, 0x210u);
        bb_w32_mask(br, R_P1_NBIIDX, B_P1_NBIIDX_VAL, 0x210u);
        bb_w32_mask(br, R_SEG0CSI, B_SEG0CSI_IDX, 0x40u);
        bb_w32_mask(br, R_P0_NBIIDX, B_P0_NBIIDX_NOTCH_EN, 0x1u);
        bb_w32_mask(br, R_P1_NBIIDX, B_P1_NBIIDX_NOTCH_EN, 0x1u);
        bb_w32_mask(br, R_SEG0CSI_EN, B_SEG0CSI_EN, 0x1u);
    } else if (central_ch == 155u) {
        /* 5 GHz 149/80 MHz 中心信道 155 必须开启杂散陷波 */
        bb_w32_mask(br, R_P0_NBIIDX, B_P0_NBIIDX_VAL, 0x2D0u);
        bb_w32_mask(br, R_P1_NBIIDX, B_P1_NBIIDX_VAL, 0x2D0u);
        bb_w32_mask(br, R_SEG0CSI, B_SEG0CSI_IDX, 0x740u);
        bb_w32_mask(br, R_P0_NBIIDX, B_P0_NBIIDX_NOTCH_EN, 0x1u);
        bb_w32_mask(br, R_P1_NBIIDX, B_P1_NBIIDX_NOTCH_EN, 0x1u);
        bb_w32_mask(br, R_SEG0CSI_EN, B_SEG0CSI_EN, 0x1u);
    } else {
        bb_w32_mask(br, R_P0_NBIIDX, B_P0_NBIIDX_NOTCH_EN, 0x0u);
        bb_w32_mask(br, R_P1_NBIIDX, B_P1_NBIIDX_NOTCH_EN, 0x0u);
        bb_w32_mask(br, R_SEG0CSI_EN, B_SEG0CSI_EN, 0x0u);
    }
}

static void bbrst_for_rfk(const struct kestrel_halbb_bridge *br) {
    bb_w32_set(br, R_P0_TSSI_TRK, B_P0_TSSI_TRK_EN);
    bb_w32_set(br, R_P1_TSSI_TRK, B_P1_TSSI_TRK_EN);
    rtl8852a_bb_reset_all(br);
    bb_w32_clr(br, R_P0_TSSI_TRK, B_P0_TSSI_TRK_EN);
    bb_w32_clr(br, R_P1_TSSI_TRK, B_P1_TSSI_TRK_EN);
    delay_us_br(br, 1u);
}

static void set_channel_help(const struct kestrel_halbb_bridge *br, int enter) {
    if (enter) {
        pwr_w32_mask(br, R_AX_PPDU_STAT, B_AX_PPDU_STAT_RPT_EN, 0u);
        bb_w32_mask(br, R_UPD_P0, B_UPD_P0_EN, 0u);
        bb_w32_mask(br, R_P0_TXPW_RSTB, B_P0_TXPW_RSTB_MANON, 1u);
        bb_w32_mask(br, R_P0_TSSI_TRK, B_P0_TSSI_TRK_EN, 1u);
        bb_w32_mask(br, R_P1_TXPW_RSTB, B_P1_TXPW_RSTB_MANON, 1u);
        bb_w32_mask(br, R_P1_TSSI_TRK, B_P1_TSSI_TRK_EN, 1u);
        bb_w32_mask(br, R_ADC_FIFO, B_ADC_FIFO_RST, 0xFu);
        delay_us_br(br, 40u);
        bb_w32_mask(br, R_RSTB_ASYNC, B_RSTB_ASYNC_ALL, 0u);
    } else {
        pwr_w32_mask(br, R_AX_PPDU_STAT, B_AX_PPDU_STAT_RPT_EN, 1u);
        bb_w32_mask(br, R_ADC_FIFO, B_ADC_FIFO_RST, 0x0u);
        bb_w32_mask(br, R_UPD_P0, B_UPD_P0_EN, 1u);
        bb_w32_mask(br, R_P0_TXPW_RSTB, B_P0_TXPW_RSTB_MANON, 0u);
        bb_w32_mask(br, R_P0_TSSI_TRK, B_P0_TSSI_TRK_EN, 0u);
        bb_w32_mask(br, R_P1_TXPW_RSTB, B_P1_TXPW_RSTB_MANON, 0u);
        bb_w32_mask(br, R_P1_TSSI_TRK, B_P1_TSSI_TRK_EN, 0u);
        bb_w32_mask(br, R_RSTB_ASYNC, B_RSTB_ASYNC_ALL, 1u);
    }
}

void rtl8852a_set_channel_bb(const struct kestrel_halbb_bridge *br,
                             uint8_t pri_ch, uint8_t central_ch,
                             uint8_t halbb_bw, uint8_t band_type) {
    int cck_en = (band_type == 0u && central_ch <= 14u);
    uint8_t pri_ch_idx;

    if (!br || !br->read32 || !br->write32 || !br->read_rf || !br->write_rf)
        return;

    pri_ch_idx = rtl8852a_calc_pri_ch_idx(pri_ch, central_ch, halbb_bw);
    set_channel_help(br, 1);

    if (cck_en)
        ctrl_sco_cck(br, pri_ch, central_ch, halbb_bw);

    ctrl_ch(br, central_ch);
    ctrl_bw(br, pri_ch_idx, halbb_bw);

    if (cck_en) {
        bb_w32_mask(br, R_RXCCA, B_RXCCA_DIS, 0u);
    } else {
        bb_w32_mask(br, R_RXCCA, B_RXCCA_DIS, 1u);
        bbrst_for_rfk(br);
    }

    spur_elimination(br, central_ch);
    bb_w32_mask(br, R_MAC_PIN_SEL, B_CH_IDX_SEG0, pri_ch);
    rtl8852a_bb_reset_all(br);

    set_channel_help(br, 0);
}

/* ---- Phycap EFUSE 温度传感与 PA 偏置微调（物理地址 0x580..0x5FF） ---- */
void rtl8852a_apply_phycap_trim(const struct kestrel_halbb_bridge *br,
                                const uint8_t phycap[128]) {
    static const uint32_t kPhycapBase = 0x580u;
    static const uint32_t kThmAddr[2] = {0x5DFu, 0x5DCu};
    static const uint32_t kPaBiasAddr[2] = {0x5DEu, 0x5DBu};
    uint8_t thm[2];
    uint8_t pabias[2];
    int pg_thm = 0;
    int pg_pa = 0;
    uint8_t i;

    if (!br || !br->write_rf || !phycap)
        return;

    for (i = 0u; i < 2u; i++) {
        thm[i] = phycap[kThmAddr[i] - kPhycapBase];
        if (thm[i] != 0xFFu)
            pg_thm = 1;
        pabias[i] = phycap[kPaBiasAddr[i] - kPhycapBase];
        if (pabias[i] != 0xFFu)
            pg_pa = 1;
    }

    if (pg_thm) {
        for (i = 0u; i < 2u; i++) {
            uint8_t raw = thm[i];
            uint8_t val = (uint8_t)(((raw & 0x01u) << 3) | ((raw & 0x1Fu) >> 1));
            rf_w(br, i, RR_TM2, RR_TM2_OFF, val);
        }
    }

    if (pg_pa) {
        for (i = 0u; i < 2u; i++) {
            uint8_t g2 = (uint8_t)(pabias[i] & 0x0Fu);
            uint8_t g5 = (uint8_t)((pabias[i] >> 4) & 0x0Fu);
            rf_w(br, i, RR_BIASA, RR_BIASA_TXG, g2);
            rf_w(br, i, RR_BIASA, RR_BIASA_TXA, g5);
        }
    }
}
