/* SPDX-License-Identifier: GPL-2.0 OR BSD-3-Clause */
/*
 * RTL8852AE 离线单元测试：在无真机硬件环境下验证参数表条件选择、
 * 基带/射频初始化序列、OUTSRC Radio H2C 分页上报、2.4G/5G 信道与 80 MHz
 * 带宽切换、155 中心信道杂散抑制、RCK/DACK/RX-DCK 校准状态机以及
 * phycap 微调映射。
 */
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unordered_map>
#include <vector>

#include "rtl8852a_phy.h"
#include "rtl8852a_tables.h"

namespace {

struct H2cPacket {
  uint8_t cls;
  uint8_t func;
  std::vector<uint32_t> words;
};

struct MockRadio {
  std::unordered_map<uint32_t, uint32_t> bb;
  std::unordered_map<uint32_t, uint32_t> pwr;
  std::unordered_map<uint32_t, uint32_t> rf[2];
  std::vector<H2cPacket> h2c;
  uint64_t total_delay_us = 0;

  static uint32_t ctz(uint32_t m) {
    uint32_t s = 0;
    while (m && !(m & 1u)) {
      m >>= 1;
      ++s;
    }
    return s;
  }

  static unsigned int read32(void *dev, unsigned int addr) {
    auto *m = static_cast<MockRadio *>(dev);
    /* 模拟硬件校准完成就绪位，确保轮询分支与正常路径均可被验证 */
    if (addr == 0x8080u)
      return 0x4u;
    if (addr == 0x1E00u || addr == 0x3E00u)
      return 0x1u | (0x123u << 10) | 0x45u;
    if (addr == 0x5E28u || addr == 0x5E78u || addr == 0x7E28u || addr == 0x7E78u)
      return 1u << 15;
    if (addr == 0x5E48u || addr == 0x5E98u || addr == 0x7E48u || addr == 0x7E98u)
      return (1u << 17) | (0x20u << 8);
    auto it = m->bb.find(addr);
    return it == m->bb.end() ? 0u : it->second;
  }

  static void write32(void *dev, unsigned int addr, unsigned int val) {
    auto *m = static_cast<MockRadio *>(dev);
    m->bb[addr] = val;
  }

  static unsigned int read_pwr(void *dev, unsigned int addr) {
    auto *m = static_cast<MockRadio *>(dev);
    auto it = m->pwr.find(addr);
    return it == m->pwr.end() ? 0u : it->second;
  }

  static void write_pwr(void *dev, unsigned int addr, unsigned int val) {
    auto *m = static_cast<MockRadio *>(dev);
    m->pwr[addr] = val;
  }

  static unsigned int read_rf(void *dev, unsigned int path, unsigned int addr,
                              unsigned int mask) {
    auto *m = static_cast<MockRadio *>(dev);
    if (path > 1u)
      return 0xFFFFFFFFu;
    uint32_t v = 0u;
    if (addr == 0x1Cu) {
      v = (1u << 3); /* RCK 完成标志 */
    } else {
      auto it = m->rf[path].find(addr);
      if (it != m->rf[path].end())
        v = it->second;
    }
    return (v & mask) >> ctz(mask);
  }

  static void write_rf(void *dev, unsigned int path, unsigned int addr,
                       unsigned int mask, unsigned int val) {
    auto *m = static_cast<MockRadio *>(dev);
    if (path > 1u)
      return;
    uint32_t cur = 0u;
    auto it = m->rf[path].find(addr);
    if (it != m->rf[path].end())
      cur = it->second;
    const uint32_t sh = ctz(mask);
    m->rf[path][addr] = ((cur & ~mask) | ((val << sh) & mask)) & 0xFFFFFu;
  }

  static void delay_us(void *dev, unsigned int us) {
    static_cast<MockRadio *>(dev)->total_delay_us += us;
  }

  static int send_h2c(void *dev, unsigned char cls, unsigned char func,
                      const unsigned int *data, unsigned short len_bytes) {
    auto *m = static_cast<MockRadio *>(dev);
    H2cPacket p{};
    p.cls = cls;
    p.func = func;
    p.words.assign(data, data + (len_bytes / 4u));
    m->h2c.push_back(std::move(p));
    return 0;
  }

  kestrel_halbb_bridge bridge() {
    kestrel_halbb_bridge br{};
    br.dev = this;
    br.read32 = &read32;
    br.write32 = &write32;
    br.read_pwr = &read_pwr;
    br.write_pwr = &write_pwr;
    br.read_rf = &read_rf;
    br.write_rf = &write_rf;
    br.delay_us = &delay_us;
    br.send_h2c = &send_h2c;
    return br;
  }
};

#define CHECK(cond)                                                            \
  do {                                                                         \
    if (!(cond)) {                                                             \
      std::fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond);     \
      std::exit(1);                                                            \
    }                                                                          \
  } while (0)

void test_headline_selection() {
  uint32_t hl_sz = 0, hl_idx = 0;
  /* Linux rtw8852a_table.c 中全部 10 个显式 RFE 类型在 CBV(1)/CCV(2)/更高切版(3) 均应命中 */
  const uint8_t valid_rfes[] = {1, 2, 3, 37, 38, 50, 51, 52, 53, 54};
  for (uint8_t rfe : valid_rfes) {
    for (uint8_t cv : {uint8_t{1}, uint8_t{2}, uint8_t{3}}) {
      CHECK(rtl8852a_sel_headline(&rtl8852a_phy_bb_table, &hl_sz, &hl_idx, rfe, cv) == 0);
      CHECK(hl_sz > 0u && hl_idx < hl_sz);
      CHECK(rtl8852a_sel_headline(&rtl8852a_phy_radioa_table, &hl_sz, &hl_idx, rfe, cv) == 0);
      CHECK(hl_sz > 0u && hl_idx < hl_sz);
      CHECK(rtl8852a_sel_headline(&rtl8852a_phy_radiob_table, &hl_sz, &hl_idx, rfe, cv) == 0);
      CHECK(hl_sz > 0u && hl_idx < hl_sz);
    }
  }
  /* BB 表含 RFE=0xFF 通配头，Radio A/B 表无 0xFF 通配头（与 Linux rtw89_phy_sel_headline 一致） */
  CHECK(rtl8852a_sel_headline(&rtl8852a_phy_bb_table, &hl_sz, &hl_idx, 0xFF, 2) == 0);
  CHECK(hl_sz > 0u && hl_idx < hl_sz);
  CHECK(rtl8852a_sel_headline(&rtl8852a_phy_radioa_table, &hl_sz, &hl_idx, 0xFF, 2) != 0);
  CHECK(rtl8852a_sel_headline(&rtl8852a_phy_radiob_table, &hl_sz, &hl_idx, 0xFF, 2) != 0);
  /* NCTL 表无条件头，headline_size 必须为 0 */
  CHECK(rtl8852a_sel_headline(&rtl8852a_phy_nctl_table, &hl_sz, &hl_idx, 1, 2) == 0);
  CHECK(hl_sz == 0u);
}

void test_pri_ch_idx() {
  /* 20 MHz 始终返回 0 */
  CHECK(rtl8852a_calc_pri_ch_idx(6, 6, RTL8852A_BW_20) == RTL8852A_SC_DONT_CARE);
  /* 40 MHz：上主信道=1，下主信道=2 */
  CHECK(rtl8852a_calc_pri_ch_idx(40, 38, RTL8852A_BW_40) == RTL8852A_SC_20_UPPER);
  CHECK(rtl8852a_calc_pri_ch_idx(36, 38, RTL8852A_BW_40) == RTL8852A_SC_20_LOWER);
  /* 80 MHz：AWDL 常用 44(中心 42)->UPPER(1)，149(中心 155)->LOWEST(4) */
  CHECK(rtl8852a_calc_pri_ch_idx(36, 42, RTL8852A_BW_80) == RTL8852A_SC_20_LOWEST);
  CHECK(rtl8852a_calc_pri_ch_idx(40, 42, RTL8852A_BW_80) == RTL8852A_SC_20_LOWER);
  CHECK(rtl8852a_calc_pri_ch_idx(44, 42, RTL8852A_BW_80) == RTL8852A_SC_20_UPPER);
  CHECK(rtl8852a_calc_pri_ch_idx(48, 42, RTL8852A_BW_80) == RTL8852A_SC_20_UPMOST);
  CHECK(rtl8852a_calc_pri_ch_idx(149, 155, RTL8852A_BW_80) == RTL8852A_SC_20_LOWEST);
}

void test_bb_rf_and_channel_flow() {
  MockRadio mock;
  auto br = mock.bridge();

  CHECK(rtl8852a_bb_init(&br, /*rfe=*/1, /*cut=*/2) == 1);
  CHECK(mock.pwr[0xD248u] == 0x07763333u);
  CHECK(mock.pwr[0xD220u] == 0x01EBF004u);
  CHECK(mock.pwr[0xD240u] == 0x0002F8FFu);
  CHECK(mock.bb[0x0DC0u] == 0x864FA000u);
  CHECK(mock.pwr.count(0xD36Cu) == 1u && mock.pwr[0xD36Cu] == 0u);
  CHECK(mock.pwr.count(0xD568u) == 1u && mock.pwr[0xD568u] == 0u);
  CHECK((mock.bb[0x0704u] & (1u << 1)) != 0u);

  rtl8852a_bb_rx_bringup(&br);
  CHECK(mock.rf[0][0x02u] == 0u);
  CHECK(mock.rf[1][0x02u] == 0u);

  CHECK(rtl8852a_config_radio(&br, /*rfe=*/1, /*cut=*/2) == 1);
  CHECK(!mock.h2c.empty());
  bool saw_a = false, saw_b = false;
  for (const auto &p : mock.h2c) {
    CHECK(p.words.size() > 0u && p.words.size() <= 500u);
    if (p.cls == 8u)
      saw_a = true;
    if (p.cls == 9u)
      saw_b = true;
  }
  CHECK(saw_a && saw_b);

  /* 验证 RFK 初始化、DACK、RX-DCK 与 phycap 微调 */
  rtl8852a_rfk_init(&br, 1, 2);
  rtl8852a_dack(&br);
  rtl8852a_rx_dck(&br, 1);

  uint8_t phycap[128];
  std::memset(phycap, 0xFF, sizeof(phycap));
  phycap[0x5DFu - 0x580u] = 0x05u; /* path A thermal */
  phycap[0x5DCu - 0x580u] = 0x04u; /* path B thermal */
  phycap[0x5DEu - 0x580u] = 0x63u; /* path A PA bias (5G=6, 2G=3) */
  phycap[0x5DBu - 0x580u] = 0x72u; /* path B PA bias (5G=7, 2G=2) */
  rtl8852a_apply_phycap_trim(&br, phycap);
  CHECK(((mock.rf[0][0x60u] >> 12) & 0xFu) == 0x3u);
  CHECK(((mock.rf[0][0x60u] >> 16) & 0xFu) == 0x6u);
  CHECK(((mock.rf[1][0x60u] >> 12) & 0xFu) == 0x2u);
  CHECK(((mock.rf[1][0x60u] >> 16) & 0xFu) == 0x7u);

  /* 验证 2.4 GHz ch6 / 20 MHz 信道切换 */
  rtl8852a_set_channel_bb(&br, 6, 6, RTL8852A_BW_20, 0);
  CHECK((mock.rf[0][0x18u] & 0xFFu) == 6u);
  CHECK((mock.rf[1][0x18u] & 0xFFu) == 6u);
  CHECK((mock.rf[0][0x18u] & (1u << 16)) == 0u);
  CHECK((mock.bb[0x2344u] & (1u << 31)) == 0u); /* 2.4G CCK CCA 使能 */
  CHECK((mock.bb[0x469Cu] & (1u << 12)) == 0u); /* 非杂散信道关闭陷波 */
  CHECK((mock.pwr[0xCE40u] & 1u) == 1u);        /* PPDU_STAT 恢复开启 */

  /* 验证 5 GHz AWDL ch149 (center 155) / 80 MHz 信道切换与杂散陷波 */
  rtl8852a_set_channel_bb(&br, 149, 155, RTL8852A_BW_80, 1);
  CHECK((mock.rf[0][0x18u] & 0xFFu) == 155u);
  CHECK((mock.rf[0][0x18u] & (1u << 16)) != 0u);
  CHECK((mock.rf[0][0x18u] & (1u << 8)) != 0u);
  CHECK((mock.rf[0][0x18u] & (1u << 10)) != 0u);
  CHECK((mock.rf[0][0x18u] & (1u << 11)) == 0u);
  CHECK(((mock.bb[0x4974u] >> 30) & 0x3u) == 2u); /* 80 MHz */
  CHECK(((mock.bb[0x4978u] >> 8) & 0xFu) == RTL8852A_SC_20_LOWEST);
  CHECK((mock.bb[0x2344u] & (1u << 31)) != 0u);   /* 5G 关闭 CCK CCA */
  CHECK((mock.bb[0x469Cu] & (1u << 12)) != 0u);   /* ch155 杂散陷波使能 */
  CHECK((mock.bb[0x469Cu] & 0xFFFu) == 0x2D0u);
  CHECK((mock.bb[0x42ACu] & 0x7FFu) == 0x740u);
  CHECK(((mock.bb[0x0734u] >> 16) & 0xFFu) == 149u);
  CHECK((mock.pwr[0xCE40u] & 1u) == 1u);
}

} /* namespace */

int main() {
  test_headline_selection();
  test_pri_ch_idx();
  test_bb_rf_and_channel_flow();
  std::printf("rtl8852a_test: all checks passed\n");
  return 0;
}
