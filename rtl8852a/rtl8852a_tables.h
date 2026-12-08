/* SPDX-License-Identifier: GPL-2.0 OR BSD-3-Clause */
/*
 * RTL8852AE 芯片初始化表（BB / Radio A / Radio B / NCTL / DACK-ADDCK RFK）。
 * 源自 Linux v6.12 drivers/net/wireless/realtek/rtw89/{rtw8852a_table.c,rtw8852a_rfk_table.c}
 * Copyright(c) 2019-2020 Realtek Corporation
 */
#ifndef NEKODROP_RTL8852A_TABLES_H
#define NEKODROP_RTL8852A_TABLES_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

struct rtl8852a_reg2_def {
    uint32_t addr;
    uint32_t data;
};

struct rtl8852a_phy_table {
    const struct rtl8852a_reg2_def *regs;
    uint32_t n_regs;
    uint8_t rf_path;
};

enum rtl8852a_rfk_op {
    RTL8852A_RFK_WRF = 0,
    RTL8852A_RFK_WM = 1,
    RTL8852A_RFK_WS = 2,
    RTL8852A_RFK_WC = 3,
    RTL8852A_RFK_DELAY = 4,
};

struct rtl8852a_reg5_def {
    uint8_t op;
    uint8_t path;
    uint32_t addr;
    uint32_t mask;
    uint32_t data;
};

struct rtl8852a_rfk_tbl {
    const struct rtl8852a_reg5_def *defs;
    uint32_t size;
};

extern const struct rtl8852a_phy_table rtl8852a_phy_bb_table;
extern const struct rtl8852a_phy_table rtl8852a_phy_radioa_table;
extern const struct rtl8852a_phy_table rtl8852a_phy_radiob_table;
extern const struct rtl8852a_phy_table rtl8852a_phy_nctl_table;

extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_afe_init_defs_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_dack_reload_defs_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_dack_reload_defs_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_check_addc_defs_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_check_addc_defs_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_addck_reset_defs_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_addck_trigger_defs_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_addck_restore_defs_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_addck_reset_defs_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_addck_trigger_defs_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_addck_restore_defs_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_check_dadc_defs_f_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_check_dadc_defs_f_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_check_dadc_defs_r_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_check_dadc_defs_r_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_dack_defs_f_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_dack_defs_m_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_dack_defs_r_a_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_dack_defs_f_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_dack_defs_m_b_tbl;
extern const struct rtl8852a_rfk_tbl rtl8852a_rfk_dack_defs_r_b_tbl;

#ifdef __cplusplus
}
#endif
#endif /* NEKODROP_RTL8852A_TABLES_H */
