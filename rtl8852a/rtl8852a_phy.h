/* SPDX-License-Identifier: GPL-2.0 OR BSD-3-Clause */
/*
 * RTL8852AE 基带（BB）、射频（RF）与校准（RFK）驱动接口。
 * 算法与寄存器序列源自 Linux v6.12 drivers/net/wireless/realtek/rtw89/
 * （rtw8852a.c、rtw8852a_rfk.c、phy.c），通过 devourer 的 kestrel_halbb_bridge
 * 回调访问硬件，不依赖 Realtek 8852B/8852C 专有 halbb/halrf C 源码。
 */
#ifndef NEKODROP_RTL8852A_PHY_H
#define NEKODROP_RTL8852A_PHY_H

#include <stdint.h>

#include "shim/halbb_bridge.h"

#ifdef __cplusplus
extern "C" {
#endif

/* 带宽编码与 devourer halbb 桥接层保持一致（5/10 MHz 为 6/7） */
enum rtl8852a_halbb_bw {
    RTL8852A_BW_20 = 0,
    RTL8852A_BW_40 = 1,
    RTL8852A_BW_80 = 2,
    RTL8852A_BW_5 = 6,
    RTL8852A_BW_10 = 7,
};

/* 与 Linux rtw89 一致的 20 MHz 主信道子带索引编码 */
enum rtl8852a_sc_idx {
    RTL8852A_SC_DONT_CARE = 0,
    RTL8852A_SC_20_UPPER = 1,
    RTL8852A_SC_20_LOWER = 2,
    RTL8852A_SC_20_UPMOST = 3,
    RTL8852A_SC_20_LOWEST = 4,
};

/*
 * 根据主 20 MHz 信道、中心信道与 halbb 带宽编码计算主子带索引。
 * 返回值符合 Linux rtw89 RTW89_SC_20_* 编码规则。
 */
uint8_t rtl8852a_calc_pri_ch_idx(uint8_t pri_ch, uint8_t central_ch,
                                 uint8_t halbb_bw);

/*
 * 从带 headline 条件头的 PHY 参数表中为指定 (rfe, cv) 匹配最佳条目索引。
 * 返回 0 表示成功，负值表示表头无效或无匹配项。
 */
struct rtl8852a_phy_table;
int rtl8852a_sel_headline(const struct rtl8852a_phy_table *table,
                          uint32_t *headline_size, uint32_t *headline_idx,
                          uint8_t rfe, uint8_t cv);

/*
 * 加载 RTL8852A 基带参数表，初始化 TX 功率单元、硬件工作区（bb_sethw）、
 * TX 功率参考基线并复位 BB。返回 1 表示成功，0 表示失败。
 */
int rtl8852a_bb_init(const struct kestrel_halbb_bridge *br, uint8_t rfe_type,
                     uint8_t cut);

/*
 * 基带接收通路就绪配置（关闭 BTG 抢占使 Wi-Fi 接收直通、配置前端状态）。
 */
void rtl8852a_bb_rx_bringup(const struct kestrel_halbb_bridge *br);

/*
 * 加载 Radio A 与 Radio B 射频寄存器表，并通过 OUTSRC H2C（类 8/9）
 * 同步上传给固件。返回 1 表示成功，0 表示失败。
 */
int rtl8852a_config_radio(const struct kestrel_halbb_bridge *br,
                          uint8_t rfe_type, uint8_t cut);

/*
 * RFK 初始化前导：预初始化并加载 NCTL 微码表，随后执行双通路 RCK 校准。
 */
void rtl8852a_rfk_init(const struct kestrel_halbb_bridge *br, uint8_t rfe_type,
                       uint8_t cut);

/*
 * 执行 DAC/ADC 直流偏置校准（AFE 初始化 + ADDCK + DACK 双通路备份与重载）。
 */
void rtl8852a_dack(const struct kestrel_halbb_bridge *br);

/*
 * 执行接收通道直流偏置校准（RX-DCK，is_afe 非零表示走 AFE 模式）。
 */
void rtl8852a_rx_dck(const struct kestrel_halbb_bridge *br, int is_afe);

/*
 * 独立配置 RF 0x18（中心信道、2.4G/5G 频段与带宽位）以及 ADC 采样时钟选择。
 */
void rtl8852a_rf_set_ch_bw(const struct kestrel_halbb_bridge *br,
                           uint8_t central_ch, uint8_t halbb_bw);

/*
 * 完整切换基带与射频信道/带宽（含 SCO CCK、通道与带宽配置、杂散抑制、
 * channel_help 前后保护与 BB 复位）。
 */
void rtl8852a_set_channel_bb(const struct kestrel_halbb_bridge *br,
                             uint8_t pri_ch, uint8_t central_ch,
                             uint8_t halbb_bw, uint8_t band_type);

/*
 * 触发 RTL8852A BB 异步复位脉冲（R_RSTB_ASYNC 0x0704 bit 1: 1->0->1）。
 */
void rtl8852a_bb_reset_all(const struct kestrel_halbb_bridge *br);

/*
 * 触发带 TSSI 保护的 BB 复位（与 Linux rtw8852a_bb_reset 一致）。
 */
void rtl8852a_bb_reset(const struct kestrel_halbb_bridge *br);

/*
 * 从 128 字节 phycap 物理 EFUSE 区域（物理地址 0x580..0x5FF）解析并应用
 * 温度传感微调（thermal trim）与 PA 偏置微调（PA bias trim）。
 */
void rtl8852a_apply_phycap_trim(const struct kestrel_halbb_bridge *br,
                                const uint8_t phycap[128]);

#ifdef __cplusplus
}
#endif

#endif /* NEKODROP_RTL8852A_PHY_H */
