#ifndef STM32_SCOPE_PROTOCOL_H
#define STM32_SCOPE_PROTOCOL_H
#include <stdint.h>

#define SCOPE_CMD_MAGIC0      0xAAu
#define SCOPE_CMD_MAGIC1      0x55u
#define SCOPE_CMD_RUN_CFG     0x01u
#define SCOPE_CMD_STOP        0x02u
#define SCOPE_CMD_SINGLE      0x03u
#define SCOPE_FRAME_MAGIC     0x504F4353u  /* "SCOP" little-endian */

#pragma pack(push, 1)
typedef struct {
    uint8_t  magic[2];        /* 0xAA, 0x55 */
    uint8_t  cmd;             /* 1=Run, 2=Stop, 3=Single */
    uint8_t  ch_mask;         /* bit0=CH1 .. bit3=CH4 */
    uint8_t  vdiv_idx[4];     /* 0=1V, 1=2V, 2=5V */
    uint8_t  coupling_idx[4]; /* 0=DC, 1=AC, 2=GND */
    uint32_t sample_rate_hz;
} stm32_scope_cmd_t;

typedef struct {
    uint32_t magic;           /* 0x504F4353 ("SCOP") */
    uint8_t  ch_mask;
    uint8_t  adc_bits;        /* 12 or 16 */
    uint16_t flags;
    uint32_t sample_rate_hz;
    uint32_t samples_per_ch;
    uint32_t uv_per_lsb[4];
} stm32_scope_hdr_t;
#pragma pack(pop)
#endif
