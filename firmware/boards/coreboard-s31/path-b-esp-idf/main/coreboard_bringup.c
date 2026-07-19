/*
 * ESP32-S31-Function-CoreBoard-1 bring-up — PATH B: ESP-IDF (C).
 *
 * Same behavior schema and UART protocol as path A (esp-hal Rust) and
 * path C (micro-HAL Rust): drive GPIO2 with 500 ms / 50%, measure it on
 * GPIO3 through a jumper, print TC_EXPECT once and TCOBS every 4 cycles.
 * Verdict: python scripts/bring_up_coreboard.py --port COMx --label esp-idf
 *
 * Build (ESP-IDF master required; esp32s31 is a PREVIEW target — the
 * --preview flag is mandatory, otherwise IDF silently falls back to esp32):
 *   idf.py --preview set-target esp32s31 && idf.py --preview build
 *   image: build/coreboard_bringup.bin  (flash offset per build/flash_args)
 */

#include <stdio.h>
#include "driver/gpio.h"
#include "esp_timer.h"

#define OUT_PIN GPIO_NUM_2
#define IN_PIN GPIO_NUM_3

#define TARGET_PERIOD_MS 500
#define TARGET_DUTY_PCT 50
#define REPORT_EVERY_CYCLES 4

void app_main(void)
{
    gpio_config_t out_cfg = {
        .pin_bit_mask = 1ULL << OUT_PIN,
        .mode = GPIO_MODE_OUTPUT,
    };
    gpio_config(&out_cfg);
    gpio_config_t in_cfg = {
        .pin_bit_mask = 1ULL << IN_PIN,
        .mode = GPIO_MODE_INPUT,
        .pull_down_en = GPIO_PULLDOWN_ENABLE,
    };
    gpio_config(&in_cfg);

    const int64_t high_us = TARGET_PERIOD_MS * 1000LL * TARGET_DUTY_PCT / 100;
    const int64_t low_us = TARGET_PERIOD_MS * 1000LL - high_us;

    printf(">>> TENSOR COLLAPSE S31 COREBOARD BRING-UP (PATH B: ESP-IDF) <<<\n");
    printf("TC_EXPECT {\"period_ms\":%d,\"duty_pct\":%d}\n", TARGET_PERIOD_MS, TARGET_DUTY_PCT);

    bool out_high = false;
    int64_t next_toggle = esp_timer_get_time();

    bool prev_level = gpio_get_level(IN_PIN);
    int64_t last_rising = -1;
    int64_t high_start = -1;
    int64_t acc_period_us = 0;
    int64_t acc_high_us = 0;
    uint32_t cycles = 0;

    for (;;) {
        int64_t now = esp_timer_get_time();

        if (now >= next_toggle) {
            out_high = !out_high;
            gpio_set_level(OUT_PIN, out_high);
            next_toggle = now + (out_high ? high_us : low_us);
        }

        bool level = gpio_get_level(IN_PIN);
        if (level != prev_level) {
            if (level) {
                if (last_rising >= 0) {
                    acc_period_us += now - last_rising;
                    cycles++;
                }
                last_rising = now;
                high_start = now;

                if (cycles >= REPORT_EVERY_CYCLES) {
                    int64_t period_us = acc_period_us / cycles;
                    int64_t hus = acc_high_us / cycles;
                    int64_t duty = period_us > 0 ? hus * 100 / period_us : 0;
                    printf("TCOBS {\"period_ms\":%lld,\"period_us\":%lld,\"duty_pct\":%lld,\"cycles\":%lu}\n",
                           period_us / 1000, period_us, duty, (unsigned long)cycles);
                    acc_period_us = 0;
                    acc_high_us = 0;
                    cycles = 0;
                }
            } else {
                if (high_start >= 0) {
                    acc_high_us += now - high_start;
                }
            }
            prev_level = level;
        }
    }
}
