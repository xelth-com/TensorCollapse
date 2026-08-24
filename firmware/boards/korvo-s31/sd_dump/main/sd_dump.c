/*
 * Korvo-1 SD card dumper: brings up the microSD (SDMMC slot 0, 4-bit, pins from
 * esp-bsp esp32_s31_korvo_1: CLK24 CMD25 D0-3=20..23, SD_EN=GPIO39 active-low),
 * mounts FAT if there is one (raw block access otherwise), and serves a tiny
 * protocol on UART0 (the Type-C "UART" CP2102N port). Boot log is at 115200,
 * then the app switches UART0 to 2 Mbps before printing SDDUMP_READY.
 *
 *   host: "INFO\n"           -> "INFO name=.. size_mb=.. sectors=.. fs=fat|none\n"
 *   host: "CARD\n"           -> sdmmc_card_print_info() text ... "END\n"
 *   host: "LIST\n"           -> "D <path>\n" | "F <size> <path>\n" ... "END\n"   (FAT only)
 *   host: "GET <path>\n"     -> "SIZE <n>\n" + n raw bytes + "CRC <hex8>\n"      (FAT only)
 *   host: "READ <lba> <n>\n" -> "SIZE <n*512>\n" + raw sectors + "CRC <hex8>\n"  (any card)
 *   host: "WRITE <lba> <n>\n" -> "GO\n"; host streams n*512 raw bytes; board writes
 *                               them and answers "CRC <hex8>\n" of what it received
 *                               (host compares) or "ERR <msg>\n"
 *
 * Host side: scripts/korvo_sd_pull.py (files) / scripts/korvo_sd_raw.py (sectors).
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <dirent.h>
#include <sys/stat.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_rom_crc.h"
#include "esp_vfs_fat.h"
#include "driver/gpio.h"
#include "driver/sdmmc_host.h"
#include "driver/uart.h"
#include "sdmmc_cmd.h"

#define MOUNT "/sd"
#define SD_EN GPIO_NUM_39
#define UART UART_NUM_0
#define CHUNK 16384
#define BAUD 2000000

static sdmmc_card_t *card;
static bool fs_ok;
static char line[1024];
static uint8_t chunk[CHUNK];

static void out(const char *s) { uart_write_bytes(UART, s, strlen(s)); }

static void walk(const char *dir)
{
    DIR *d = opendir(dir);
    if (!d) { snprintf(line, sizeof line, "ERR opendir %s\n", dir); out(line); return; }
    struct dirent *e;
    while ((e = readdir(d))) {
        char path[600];
        snprintf(path, sizeof path, "%s/%s", dir, e->d_name);
        struct stat st;
        if (stat(path, &st) != 0) continue;
        const char *rel = path + strlen(MOUNT);
        if (S_ISDIR(st.st_mode)) {
            snprintf(line, sizeof line, "D %s\n", rel); out(line);
            walk(path);
        } else {
            snprintf(line, sizeof line, "F %ld %s\n", (long)st.st_size, rel); out(line);
        }
    }
    closedir(d);
}

static void send_file(const char *rel)
{
    char path[600];
    snprintf(path, sizeof path, "%s%s", MOUNT, rel);
    FILE *f = fopen(path, "rb");
    if (!f) { out("ERR open\n"); return; }
    struct stat st; stat(path, &st);
    snprintf(line, sizeof line, "SIZE %ld\n", (long)st.st_size); out(line);
    uint32_t crc = 0; size_t n;
    while ((n = fread(chunk, 1, CHUNK, f)) > 0) {
        crc = esp_rom_crc32_le(crc, chunk, n);
        uart_write_bytes(UART, chunk, n);
    }
    fclose(f);
    uart_wait_tx_done(UART, portMAX_DELAY);
    snprintf(line, sizeof line, "CRC %08lx\n", (unsigned long)crc); out(line);
}

static void send_sectors(uint32_t lba, uint32_t n)
{
    snprintf(line, sizeof line, "SIZE %lu\n", (unsigned long)n * 512); out(line);
    uint32_t crc = 0;
    while (n) {
        uint32_t k = n < CHUNK / 512 ? n : CHUNK / 512;
        if (sdmmc_read_sectors(card, chunk, lba, k) != ESP_OK) memset(chunk, 0, k * 512);
        crc = esp_rom_crc32_le(crc, chunk, k * 512);
        uart_write_bytes(UART, chunk, k * 512);
        lba += k; n -= k;
    }
    uart_wait_tx_done(UART, portMAX_DELAY);
    snprintf(line, sizeof line, "CRC %08lx\n", (unsigned long)crc); out(line);
}

static void recv_sectors(uint32_t lba, uint32_t n)
{
    out("GO\n");
    uint32_t crc = 0;
    bool bad = false;
    while (n) {
        uint32_t k = n < CHUNK / 512 ? n : CHUNK / 512;
        size_t need = k * 512, got = 0;
        while (got < need) {
            int r = uart_read_bytes(UART, chunk + got, need - got, pdMS_TO_TICKS(10000));
            if (r <= 0) { out("ERR timeout\n"); return; }
            got += r;
        }
        crc = esp_rom_crc32_le(crc, chunk, need);
        if (!bad && sdmmc_write_sectors(card, chunk, lba, k) != ESP_OK) bad = true;
        lba += k; n -= k;
    }
    if (bad) { out("ERR write\n"); return; }
    snprintf(line, sizeof line, "CRC %08lx\n", (unsigned long)crc); out(line);
}

static int readline(char *buf, int max)
{
    int n = 0;
    while (n < max - 1) {
        uint8_t c;
        if (uart_read_bytes(UART, &c, 1, portMAX_DELAY) != 1) continue;
        if (c == '\r') continue;
        if (c == '\n') break;
        buf[n++] = c;
    }
    buf[n] = 0;
    return n;
}

static void info_line(const char *prefix)
{
    snprintf(line, sizeof line, "%s name=%s size_mb=%llu sectors=%lu sector_size=%d fs=%s\n", prefix,
             card->cid.name,
             ((uint64_t)card->csd.capacity) * card->csd.sector_size / (1024 * 1024),
             (unsigned long)card->csd.capacity, card->csd.sector_size, fs_ok ? "fat" : "none");
    out(line);
}

void app_main(void)
{
    // SD power enable (active low, per esp-bsp bsp_feature_en.c)
    gpio_config_t io = { .pin_bit_mask = BIT64(SD_EN), .mode = GPIO_MODE_OUTPUT };
    gpio_config(&io);
    gpio_set_level(SD_EN, 0);
    vTaskDelay(pdMS_TO_TICKS(50));

    sdmmc_host_t host = SDMMC_HOST_DEFAULT();
    sdmmc_slot_config_t slot = SDMMC_SLOT_CONFIG_DEFAULT();
    slot.clk = GPIO_NUM_24; slot.cmd = GPIO_NUM_25;
    slot.d0 = GPIO_NUM_20; slot.d1 = GPIO_NUM_21; slot.d2 = GPIO_NUM_22; slot.d3 = GPIO_NUM_23;
    slot.width = 4;
    esp_vfs_fat_sdmmc_mount_config_t mcfg = { .format_if_mount_failed = false, .max_files = 4, .allocation_unit_size = 16 * 1024 };
    esp_err_t err = esp_vfs_fat_sdmmc_mount(MOUNT, &host, &slot, &mcfg, &card);
    fs_ok = (err == ESP_OK);
    if (!fs_ok) {
        // No FAT (e.g. a Linux ext4 card): bring the card up raw for block access.
        card = calloc(1, sizeof(sdmmc_card_t));
        err = sdmmc_host_init();
        if (err == ESP_OK) err = sdmmc_host_init_slot(SDMMC_HOST_SLOT_0, &slot);
        if (err == ESP_OK) err = sdmmc_card_init(&host, card);
    }

    uart_driver_install(UART, 65536, 0, 0, NULL, 0);
    uart_wait_tx_done(UART, portMAX_DELAY);
    uart_set_baudrate(UART, BAUD);
    esp_log_level_set("*", ESP_LOG_NONE);

    if (err != ESP_OK) {
        snprintf(line, sizeof line, "SDDUMP_FAIL %s\n", esp_err_to_name(err));
        while (1) { out(line); vTaskDelay(pdMS_TO_TICKS(1000)); }
    }
    info_line("SDDUMP_READY");

    while (1) {
        readline(line, sizeof line);
        if (!strcmp(line, "LIST")) { if (fs_ok) walk(MOUNT); else out("ERR nofs\n"); out("END\n"); }
        else if (!strncmp(line, "GET ", 4)) {
            if (!fs_ok) { out("ERR nofs\n"); continue; }
            char rel[600]; strlcpy(rel, line + 4, sizeof rel); send_file(rel);
        }
        else if (!strcmp(line, "INFO")) info_line("INFO");
        else if (!strcmp(line, "CARD")) {
            sdmmc_card_print_info(stdout, card); fflush(stdout);
            uart_wait_tx_done(UART, portMAX_DELAY); out("END\n");
        }
        else if (!strncmp(line, "READ ", 5)) {
            unsigned long lba, n;
            if (sscanf(line + 5, "%lu %lu", &lba, &n) == 2 && n > 0) send_sectors(lba, n);
            else out("ERR args\n");
        }
        else if (!strncmp(line, "WRITE ", 6)) {
            unsigned long lba, n;
            if (sscanf(line + 6, "%lu %lu", &lba, &n) == 2 && n > 0) recv_sectors(lba, n);
            else out("ERR args\n");
        }
        else if (line[0]) out("ERR unknown\n");
    }
}
