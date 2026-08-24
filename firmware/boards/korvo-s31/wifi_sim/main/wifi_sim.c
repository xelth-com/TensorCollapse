/*
 * wifi_sim — simulated WiFi measurement instrument for ESP32-S31-Korvo-1.
 *
 * Streams JSON-lines over a TCP client connection to a collector (K230 board).
 * See ../README.md for the wire protocol.
 */

#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <math.h>
#include <errno.h>

#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "freertos/event_groups.h"

#include "esp_system.h"
#include "esp_log.h"
#include "esp_attr.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_mac.h"
#include "esp_event.h"
#include "esp_netif.h"
#include "esp_wifi.h"
#include "nvs.h"
#include "nvs_flash.h"

#include "driver/uart.h"

#include "lwip/sockets.h"
#include "lwip/netdb.h"

static const char *TAG = "wifi_sim";

#define FW_VERSION       "wifi_sim-1.0.0"
#define PROTO_VERSION    1
#define DEV_NAME         "korvo-1"

#define WIFI_SSID        "123456789"
#define WIFI_PASS        "aJmemem6tta87"

#define DEF_HOST         "192.168.0.123"
#define DEF_PORT         7700

#define NVS_NS           "wifi_sim"
#define NVS_KEY_HOST     "host"
#define NVS_KEY_PORT     "port"

#define HB_PERIOD_US     (5 * 1000000LL)     /* heartbeat every 5 s            */
#define FAULT_PERIOD_S   20.0f               /* fault scenario: every 20 s ... */
#define FAULT_LEN_S      3.0f                /* ... hold the fault for 3 s     */
#define BURST_PERIOD_S   30.0f               /* burst scenario: every 30 s ... */
#define BURST_LEN_S      5.0f                /* ... at 200 Hz for 5 s          */
#define BURST_HZ         200

#define LOAD_CYCLE_S     60.0f
#define LOAD_RAMP_S      2.0f
#define LOAD_HOLD_S      30.0f

#define RING_MAX_LINES   1000                /* spec: buffer last <=1000 frames */
#define RING_MAX_BYTES   (96 * 1024)         /* extra safety cap on heap use    */
#define FRAME_MAX         256

/* ------------------------------------------------------------------ */
/* seq — monotonic across soft reset, zeroed only on power-on          */
/* ------------------------------------------------------------------ */

#define SEQ_MAGIC 0xC0FFEE01u

RTC_NOINIT_ATTR static uint32_t s_seq_magic;
RTC_NOINIT_ATTR static uint32_t s_seq;

static void seq_init(void)
{
    esp_reset_reason_t rr = esp_reset_reason();
    if (s_seq_magic != SEQ_MAGIC) {
        s_seq_magic = SEQ_MAGIC;
        s_seq = 0;
        ESP_LOGI(TAG, "seq: cold start (reset reason %d), seq=0", (int)rr);
    } else {
        ESP_LOGI(TAG, "seq: warm start (reset reason %d), resuming at seq=%" PRIu32,
                 (int)rr, s_seq);
    }
}

static inline uint32_t seq_next(void) { return s_seq++; }

/* ------------------------------------------------------------------ */
/* Ring buffer of formatted lines                                     */
/* ------------------------------------------------------------------ */

typedef struct {
    char    *line[RING_MAX_LINES];
    uint16_t head;          /* next write slot */
    uint16_t count;
    size_t   bytes;
    uint32_t dropped;
    SemaphoreHandle_t lock;
} ring_t;

static ring_t s_ring;

static void ring_init(void)
{
    memset(&s_ring, 0, sizeof(s_ring));
    s_ring.lock = xSemaphoreCreateMutex();
}

static void ring_drop_oldest_locked(void)
{
    uint16_t tail = (s_ring.head + RING_MAX_LINES - s_ring.count) % RING_MAX_LINES;
    s_ring.bytes -= strlen(s_ring.line[tail]);
    free(s_ring.line[tail]);
    s_ring.line[tail] = NULL;
    s_ring.count--;
    s_ring.dropped++;
}

static void ring_push(const char *line)
{
    size_t len = strlen(line);
    char *copy = malloc(len + 1);
    if (!copy) {
        return;
    }
    memcpy(copy, line, len + 1);

    xSemaphoreTake(s_ring.lock, portMAX_DELAY);
    while (s_ring.count >= RING_MAX_LINES ||
           (s_ring.count > 0 && s_ring.bytes + len > RING_MAX_BYTES)) {
        ring_drop_oldest_locked();
    }
    s_ring.line[s_ring.head] = copy;
    s_ring.head = (s_ring.head + 1) % RING_MAX_LINES;
    s_ring.count++;
    s_ring.bytes += len;
    xSemaphoreGive(s_ring.lock);
}

/* Returns a malloc'd line the caller must free, or NULL when empty. */
static char *ring_pop(void)
{
    char *out = NULL;
    xSemaphoreTake(s_ring.lock, portMAX_DELAY);
    if (s_ring.count > 0) {
        uint16_t tail = (s_ring.head + RING_MAX_LINES - s_ring.count) % RING_MAX_LINES;
        out = s_ring.line[tail];
        s_ring.line[tail] = NULL;
        s_ring.bytes -= strlen(out);
        s_ring.count--;
    }
    xSemaphoreGive(s_ring.lock);
    return out;
}

/* Put a line back at the tail (send failed) — keeps ordering. */
static void ring_unpop(char *line)
{
    size_t len = strlen(line);
    xSemaphoreTake(s_ring.lock, portMAX_DELAY);
    if (s_ring.count >= RING_MAX_LINES) {
        xSemaphoreGive(s_ring.lock);
        free(line);
        return;
    }
    uint16_t tail = (s_ring.head + RING_MAX_LINES - s_ring.count - 1) % RING_MAX_LINES;
    s_ring.line[tail] = line;
    s_ring.count++;
    s_ring.bytes += len;
    xSemaphoreGive(s_ring.lock);
}

/* ------------------------------------------------------------------ */
/* Runtime state                                                       */
/* ------------------------------------------------------------------ */

typedef enum { SC_NORMAL = 0, SC_FAULT, SC_BURST, SC_SILENT } scenario_t;

static const char *scenario_name(scenario_t s)
{
    switch (s) {
    case SC_FAULT:  return "fault";
    case SC_BURST:  return "burst";
    case SC_SILENT: return "silent";
    default:        return "normal";
    }
}

static volatile scenario_t s_scenario = SC_NORMAL;
/* Scenario phase origin: reset when the scenario changes, so a fault/burst
 * window starts immediately on selection rather than on the next 20/30 s
 * boundary of absolute uptime. */
static volatile float      s_scenario_t0 = 0.0f;
static volatile int        s_hz       = 10;     /* requested rate    */
static volatile int        s_hz_eff   = 10;     /* effective rate    */

static char     s_host[64] = DEF_HOST;
static uint16_t s_port     = DEF_PORT;
static volatile bool s_host_changed = false;

static SemaphoreHandle_t s_sock_lock;
static volatile int s_sock = -1;                /* -1 = not connected */

static inline int64_t uptime_ms(void) { return esp_timer_get_time() / 1000; }
static inline float   uptime_s(void)  { return (float)esp_timer_get_time() / 1e6f; }

/* ------------------------------------------------------------------ */
/* Frame emitters                                                      */
/* ------------------------------------------------------------------ */

static void emit_data(float temp, float imp50, float imp250, float load)
{
    char buf[FRAME_MAX];
    snprintf(buf, sizeof(buf),
             "{\"type\":\"data\",\"seq\":%" PRIu32 ",\"t_ms\":%lld,"
             "\"temp\":%.3f,\"imp50\":%.3f,\"imp250\":%.3f,\"load\":%.3f}\n",
             seq_next(), (long long)uptime_ms(), temp, imp50, imp250, load);
    ring_push(buf);
}

static void emit_event(const char *name, const char *detail_json)
{
    char buf[FRAME_MAX];
    snprintf(buf, sizeof(buf),
             "{\"type\":\"event\",\"seq\":%" PRIu32 ",\"t_ms\":%lld,"
             "\"name\":\"%s\",\"detail\":%s}\n",
             seq_next(), (long long)uptime_ms(), name,
             detail_json ? detail_json : "{}");
    ring_push(buf);
    ESP_LOGI(TAG, "event %s", name);
}

static void emit_hb(void)
{
    wifi_ap_record_t ap;
    int rssi = 0;
    if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) {
        rssi = ap.rssi;
    }
    char buf[FRAME_MAX];
    snprintf(buf, sizeof(buf),
             "{\"type\":\"hb\",\"seq\":%" PRIu32 ",\"t_ms\":%lld,"
             "\"rssi\":%d,\"free_heap\":%" PRIu32 "}\n",
             seq_next(), (long long)uptime_ms(), rssi,
             (uint32_t)esp_get_free_heap_size());
    ring_push(buf);
}

/* ------------------------------------------------------------------ */
/* Signal generation                                                   */
/* ------------------------------------------------------------------ */

/* Uniform in [-0.5, 0.5). */
static inline float urand(void)
{
    return (float)esp_random() / 4294967296.0f - 0.5f;
}

/* Gaussian-ish: sum of 4 uniforms has sigma 1/sqrt(12)*2 = 0.5774. */
static inline float noise(float sigma)
{
    float s = urand() + urand() + urand() + urand();
    return s * sigma * 1.7320508f;
}

static float load_target = 75.0f;
static int32_t load_cycle_idx = -1;

static float gen_load(float t)
{
    int32_t cycle = (int32_t)(t / LOAD_CYCLE_S);
    if (cycle != load_cycle_idx) {
        load_cycle_idx = cycle;
        /* pick the plateau target once per cycle: 75.0 +/- 0.5 */
        load_target = 75.0f + urand();
    }
    float p = fmodf(t, LOAD_CYCLE_S);
    if (p < LOAD_RAMP_S) {
        return load_target * (p / LOAD_RAMP_S);
    }
    if (p < LOAD_RAMP_S + LOAD_HOLD_S) {
        return load_target;
    }
    if (p < 2 * LOAD_RAMP_S + LOAD_HOLD_S) {
        float d = p - (LOAD_RAMP_S + LOAD_HOLD_S);
        return load_target * (1.0f - d / LOAD_RAMP_S);
    }
    return 0.0f;
}

/* ------------------------------------------------------------------ */
/* Sampler task                                                        */
/* ------------------------------------------------------------------ */

static void sampler_task(void *arg)
{
    (void)arg;
    int64_t next_us = esp_timer_get_time();
    int64_t next_hb = esp_timer_get_time() + HB_PERIOD_US;
    bool in_fault = false;
    bool in_burst = false;
    int  hz_before_burst = 10;

    while (1) {
        float t = uptime_s();
        scenario_t sc = s_scenario;
        float ts = t - s_scenario_t0;   /* time since the scenario was selected */
        if (ts < 0.0f) ts = 0.0f;

        /* --- scenario state machines ------------------------------- */
        if (sc == SC_FAULT) {
            bool want = fmodf(ts, FAULT_PERIOD_S) < FAULT_LEN_S;
            if (want && !in_fault) {
                emit_event("electrode_open", "{}");
            } else if (!want && in_fault) {
                emit_event("electrode_close", "{}");
            }
            in_fault = want;
        } else if (in_fault) {
            emit_event("electrode_close", "{}");
            in_fault = false;
        }

        if (sc == SC_BURST) {
            bool want = fmodf(ts, BURST_PERIOD_S) < BURST_LEN_S;
            if (want && !in_burst) {
                hz_before_burst = s_hz;
                s_hz_eff = BURST_HZ;
                emit_event("burst_start", "{\"hz\":200}");
            } else if (!want && in_burst) {
                s_hz_eff = hz_before_burst;
                char d[48];
                snprintf(d, sizeof(d), "{\"hz\":%d}", hz_before_burst);
                emit_event("burst_end", d);
            }
            in_burst = want;
        } else if (in_burst) {
            s_hz_eff = hz_before_burst;
            emit_event("burst_end", "{}");
            in_burst = false;
        }
        if (!in_burst) {
            s_hz_eff = s_hz;
        }

        /* --- signals ------------------------------------------------ */
        if (sc != SC_SILENT) {
            float temp   = 36.6f + 0.3f * sinf(2.0f * (float)M_PI * t / 60.0f) + noise(0.02f);
            float i50c   = 500.0f + 20.0f * sinf(2.0f * (float)M_PI * t / 8.0f);
            float imp50  = i50c + noise(1.0f);
            float imp250 = 0.85f * i50c + noise(1.0f);
            float load   = gen_load(t);
            if (in_fault) {
                imp50  = 9999.0f;
                imp250 = 9999.0f;
            }
            emit_data(temp, imp50, imp250, load);
        }

        /* --- heartbeat ---------------------------------------------- */
        int64_t now = esp_timer_get_time();
        if (now >= next_hb) {
            emit_hb();
            next_hb += HB_PERIOD_US;
            if (next_hb < now) {
                next_hb = now + HB_PERIOD_US;
            }
        }

        /* --- pace --------------------------------------------------- */
        int hz = s_hz_eff;
        if (hz < 1)   hz = 1;
        if (hz > 200) hz = 200;
        next_us += 1000000LL / hz;
        int64_t sleep_us = next_us - esp_timer_get_time();
        if (sleep_us < 0) {
            next_us = esp_timer_get_time();
            sleep_us = 0;
        }
        int ticks = (int)(sleep_us / 1000 / portTICK_PERIOD_MS);
        vTaskDelay(ticks > 0 ? ticks : 1);
    }
}

/* ------------------------------------------------------------------ */
/* Socket send helpers                                                 */
/* ------------------------------------------------------------------ */

static int sock_send_all(int sock, const char *buf, size_t len)
{
    size_t off = 0;
    while (off < len) {
        int n = send(sock, buf + off, len - off, 0);
        if (n < 0) {
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                vTaskDelay(pdMS_TO_TICKS(5));
                continue;
            }
            return -1;
        }
        off += n;
    }
    return 0;
}

/* Send an out-of-band reply (ack/pong) immediately, bypassing the ring. */
static void reply_now(const char *line)
{
    xSemaphoreTake(s_sock_lock, portMAX_DELAY);
    int sock = s_sock;
    if (sock >= 0) {
        sock_send_all(sock, line, strlen(line));
    }
    xSemaphoreGive(s_sock_lock);
}

/* ------------------------------------------------------------------ */
/* Command parsing (lenient: string search, no full JSON parser)       */
/* ------------------------------------------------------------------ */

/* Extract the string value of "key":"value" into out. */
static bool json_str(const char *s, const char *key, char *out, size_t outlen)
{
    char pat[32];
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    const char *p = strstr(s, pat);
    if (!p) return false;
    p = strchr(p + strlen(pat), ':');
    if (!p) return false;
    p = strchr(p, '"');
    if (!p) return false;
    p++;
    const char *e = strchr(p, '"');
    if (!e) return false;
    size_t n = (size_t)(e - p);
    if (n >= outlen) n = outlen - 1;
    memcpy(out, p, n);
    out[n] = 0;
    return true;
}

static bool json_int(const char *s, const char *key, int *out)
{
    char pat[32];
    snprintf(pat, sizeof(pat), "\"%s\"", key);
    const char *p = strstr(s, pat);
    if (!p) return false;
    p = strchr(p + strlen(pat), ':');
    if (!p) return false;
    return sscanf(p + 1, " %d", out) == 1;
}

static void handle_command(const char *line)
{
    char cmd[32];
    char buf[192];

    if (!json_str(line, "cmd", cmd, sizeof(cmd))) {
        ESP_LOGW(TAG, "rx: not a command: %s", line);
        return;
    }
    ESP_LOGI(TAG, "cmd <- %s", line);

    if (strcmp(cmd, "set") == 0) {
        int hz;
        if (json_int(line, "hz", &hz) && hz >= 1 && hz <= 200) {
            s_hz = hz;
            ESP_LOGI(TAG, "hz -> %d", hz);
            snprintf(buf, sizeof(buf),
                     "{\"type\":\"ack\",\"cmd\":\"set\",\"ok\":true}\n");
        } else {
            snprintf(buf, sizeof(buf),
                     "{\"type\":\"ack\",\"cmd\":\"set\",\"ok\":false,"
                     "\"err\":\"hz must be an integer in 1..200\"}\n");
        }
        reply_now(buf);
    } else if (strcmp(cmd, "scenario") == 0) {
        char name[32];
        scenario_t sc;
        bool ok = true;
        if (!json_str(line, "name", name, sizeof(name))) {
            ok = false;
        } else if (strcmp(name, "normal") == 0)      sc = SC_NORMAL;
        else if (strcmp(name, "fault") == 0)         sc = SC_FAULT;
        else if (strcmp(name, "burst") == 0)         sc = SC_BURST;
        else if (strcmp(name, "silent") == 0)        sc = SC_SILENT;
        else                                          ok = false;

        if (ok) {
            s_scenario_t0 = uptime_s();
            s_scenario = sc;
            ESP_LOGI(TAG, "scenario -> %s", scenario_name(sc));
            snprintf(buf, sizeof(buf),
                     "{\"type\":\"ack\",\"cmd\":\"scenario\",\"ok\":true}\n");
        } else {
            snprintf(buf, sizeof(buf),
                     "{\"type\":\"ack\",\"cmd\":\"scenario\",\"ok\":false,"
                     "\"err\":\"name must be normal|fault|burst|silent\"}\n");
        }
        reply_now(buf);
    } else if (strcmp(cmd, "ping") == 0) {
        snprintf(buf, sizeof(buf), "{\"type\":\"pong\",\"seq\":%" PRIu32 "}\n",
                 seq_next());
        reply_now(buf);
    } else {
        snprintf(buf, sizeof(buf),
                 "{\"type\":\"ack\",\"cmd\":\"%s\",\"ok\":false,"
                 "\"err\":\"unknown command\"}\n", cmd);
        reply_now(buf);
        ESP_LOGW(TAG, "unknown command: %s", cmd);
    }
}

/* ------------------------------------------------------------------ */
/* NVS host override                                                   */
/* ------------------------------------------------------------------ */

static void host_load(void)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READONLY, &h) != ESP_OK) {
        return;
    }
    size_t len = sizeof(s_host);
    if (nvs_get_str(h, NVS_KEY_HOST, s_host, &len) != ESP_OK) {
        strcpy(s_host, DEF_HOST);
    }
    uint16_t p;
    if (nvs_get_u16(h, NVS_KEY_PORT, &p) == ESP_OK) {
        s_port = p;
    }
    nvs_close(h);
}

static void host_store(const char *host, uint16_t port)
{
    nvs_handle_t h;
    if (nvs_open(NVS_NS, NVS_READWRITE, &h) != ESP_OK) {
        ESP_LOGE(TAG, "nvs_open failed");
        return;
    }
    nvs_set_str(h, NVS_KEY_HOST, host);
    nvs_set_u16(h, NVS_KEY_PORT, port);
    nvs_commit(h);
    nvs_close(h);
}

/* ------------------------------------------------------------------ */
/* UART0 console                                                       */
/* ------------------------------------------------------------------ */

#define CONSOLE_UART UART_NUM_0

static void console_line(char *line)
{
    while (*line == ' ') line++;
    size_t n = strlen(line);
    while (n && (line[n - 1] == '\r' || line[n - 1] == ' ')) line[--n] = 0;
    if (n == 0) return;

    if (strcmp(line, "HOST?") == 0) {
        printf("HOST %s %u\n", s_host, (unsigned)s_port);
        return;
    }
    if (strncmp(line, "HOST ", 5) == 0) {
        char host[64];
        unsigned port;
        if (sscanf(line + 5, "%63s %u", host, &port) == 2 &&
            port > 0 && port < 65536) {
            strncpy(s_host, host, sizeof(s_host) - 1);
            s_host[sizeof(s_host) - 1] = 0;
            s_port = (uint16_t)port;
            host_store(s_host, s_port);
            s_host_changed = true;
            ESP_LOGI(TAG, "target -> %s:%u (stored in NVS), reconnecting",
                     s_host, (unsigned)s_port);
            printf("OK HOST %s %u\n", s_host, (unsigned)s_port);
        } else {
            printf("ERR usage: HOST <ip> <port>\n");
        }
        return;
    }
    if (strcmp(line, "HOSTCLR") == 0) {
        nvs_handle_t h;
        if (nvs_open(NVS_NS, NVS_READWRITE, &h) == ESP_OK) {
            nvs_erase_all(h);
            nvs_commit(h);
            nvs_close(h);
        }
        strcpy(s_host, DEF_HOST);
        s_port = DEF_PORT;
        s_host_changed = true;
        ESP_LOGI(TAG, "target reset to default %s:%u", s_host, (unsigned)s_port);
        printf("OK HOST %s %u\n", s_host, (unsigned)s_port);
        return;
    }
    if (strcmp(line, "RESET") == 0) {
        printf("OK RESET\n");
        fflush(stdout);
        vTaskDelay(pdMS_TO_TICKS(50));
        esp_restart();
    }
    printf("ERR unknown console command "
           "(try HOST?, HOST <ip> <port>, HOSTCLR, RESET)\n");
}

static void console_task(void *arg)
{
    (void)arg;
    static char buf[128];
    size_t len = 0;
    uint8_t c;

    while (1) {
        int n = uart_read_bytes(CONSOLE_UART, &c, 1, portMAX_DELAY);
        if (n != 1) continue;
        if (c == '\n' || c == '\r') {
            if (len) {
                buf[len] = 0;
                console_line(buf);
                len = 0;
            }
        } else if (len < sizeof(buf) - 1) {
            buf[len++] = (char)c;
        }
    }
}

static void console_init(void)
{
    uart_config_t cfg = {
        .baud_rate  = CONFIG_ESP_CONSOLE_UART_BAUDRATE,
        .data_bits  = UART_DATA_8_BITS,
        .parity     = UART_PARITY_DISABLE,
        .stop_bits  = UART_STOP_BITS_1,
        .flow_ctrl  = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    ESP_ERROR_CHECK(uart_driver_install(CONSOLE_UART, 512, 0, 0, NULL, 0));
    ESP_ERROR_CHECK(uart_param_config(CONSOLE_UART, &cfg));
    xTaskCreate(console_task, "console", 4096, NULL, 4, NULL);
}

/* ------------------------------------------------------------------ */
/* WiFi                                                                */
/* ------------------------------------------------------------------ */

static EventGroupHandle_t s_wifi_events;
#define WIFI_GOT_IP BIT0

static void wifi_event_handler(void *arg, esp_event_base_t base,
                               int32_t id, void *data)
{
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_START) {
        esp_wifi_connect();
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) {
        xEventGroupClearBits(s_wifi_events, WIFI_GOT_IP);
        ESP_LOGW(TAG, "wifi disconnected, reconnecting");
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        ip_event_got_ip_t *e = (ip_event_got_ip_t *)data;
        ESP_LOGI(TAG, "wifi got IP " IPSTR, IP2STR(&e->ip_info.ip));
        xEventGroupSetBits(s_wifi_events, WIFI_GOT_IP);
    }
}

static void wifi_start(void)
{
    s_wifi_events = xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();

    wifi_init_config_t ic = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&ic));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(
        WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event_handler, NULL, NULL));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(
        IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event_handler, NULL, NULL));

    wifi_config_t wc = { 0 };
    strncpy((char *)wc.sta.ssid, WIFI_SSID, sizeof(wc.sta.ssid));
    strncpy((char *)wc.sta.password, WIFI_PASS, sizeof(wc.sta.password));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_LOGI(TAG, "wifi starting, ssid=%s", WIFI_SSID);
}

/* ------------------------------------------------------------------ */
/* Network task                                                        */
/* ------------------------------------------------------------------ */

static void send_hello(int sock)
{
    char buf[FRAME_MAX];
    snprintf(buf, sizeof(buf),
             "{\"type\":\"hello\",\"dev\":\"" DEV_NAME "\",\"fw\":\"" FW_VERSION "\","
             "\"proto\":%d,\"sensors\":[\"temp\",\"imp50\",\"imp250\",\"load\"],"
             "\"hz\":%d}\n", PROTO_VERSION, s_hz);
    sock_send_all(sock, buf, strlen(buf));
}

static void net_task(void *arg)
{
    (void)arg;
    int backoff_ms = 1000;
    static char rx[512];
    static char cmdline[512];
    size_t cmdlen = 0;

    while (1) {
        xEventGroupWaitBits(s_wifi_events, WIFI_GOT_IP, pdFALSE, pdTRUE, portMAX_DELAY);

        char host[64];
        uint16_t port;
        strcpy(host, s_host);
        port = s_port;
        s_host_changed = false;

        struct sockaddr_in dest = { 0 };
        dest.sin_family = AF_INET;
        dest.sin_port   = htons(port);
        if (inet_pton(AF_INET, host, &dest.sin_addr) != 1) {
            ESP_LOGE(TAG, "bad host address '%s'", host);
            vTaskDelay(pdMS_TO_TICKS(5000));
            continue;
        }

        int sock = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (sock < 0) {
            ESP_LOGE(TAG, "socket() failed: errno %d", errno);
            vTaskDelay(pdMS_TO_TICKS(backoff_ms));
            continue;
        }

        ESP_LOGI(TAG, "connecting to %s:%u ...", host, (unsigned)port);
        if (connect(sock, (struct sockaddr *)&dest, sizeof(dest)) != 0) {
            ESP_LOGW(TAG, "connect to %s:%u failed (errno %d), retry in %d ms",
                     host, (unsigned)port, errno, backoff_ms);
            close(sock);
            vTaskDelay(pdMS_TO_TICKS(backoff_ms));
            backoff_ms *= 2;
            if (backoff_ms > 10000) backoff_ms = 10000;
            continue;
        }

        backoff_ms = 1000;
        ESP_LOGI(TAG, "connected to %s:%u", host, (unsigned)port);

        /* non-blocking reads, so the drain loop keeps running */
        struct timeval tv = { .tv_sec = 0, .tv_usec = 1000 };
        setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        int one = 1;
        setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));

        send_hello(sock);

        xSemaphoreTake(s_sock_lock, portMAX_DELAY);
        s_sock = sock;
        xSemaphoreGive(s_sock_lock);

        cmdlen = 0;
        bool alive = true;
        while (alive) {
            /* 1. drain the ring (backlog first, then live frames) */
            int budget = 64;
            while (budget-- > 0) {
                char *line = ring_pop();
                if (!line) break;
                xSemaphoreTake(s_sock_lock, portMAX_DELAY);
                int rc = sock_send_all(sock, line, strlen(line));
                xSemaphoreGive(s_sock_lock);
                if (rc != 0) {
                    ESP_LOGW(TAG, "send failed: errno %d", errno);
                    ring_unpop(line);
                    alive = false;
                    break;
                }
                free(line);
            }
            if (!alive) break;

            /* 2. read commands */
            int n = recv(sock, rx, sizeof(rx), 0);
            if (n > 0) {
                for (int i = 0; i < n; i++) {
                    char c = rx[i];
                    if (c == '\n' || c == '\r') {
                        if (cmdlen) {
                            cmdline[cmdlen] = 0;
                            handle_command(cmdline);
                            cmdlen = 0;
                        }
                    } else if (cmdlen < sizeof(cmdline) - 1) {
                        cmdline[cmdlen++] = c;
                    }
                }
            } else if (n == 0) {
                ESP_LOGW(TAG, "server closed the connection");
                alive = false;
            } else if (errno != EAGAIN && errno != EWOULDBLOCK && errno != ETIMEDOUT) {
                ESP_LOGW(TAG, "recv failed: errno %d", errno);
                alive = false;
            }

            if (s_host_changed) {
                ESP_LOGI(TAG, "target changed, dropping connection");
                alive = false;
            }
        }

        xSemaphoreTake(s_sock_lock, portMAX_DELAY);
        s_sock = -1;
        xSemaphoreGive(s_sock_lock);
        shutdown(sock, 0);
        close(sock);
        ESP_LOGW(TAG, "disconnected; buffering frames (ring: %u lines, %u dropped)",
                 (unsigned)s_ring.count, (unsigned)s_ring.dropped);
        vTaskDelay(pdMS_TO_TICKS(200));
    }
}

/* ------------------------------------------------------------------ */

void app_main(void)
{
    seq_init();

    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);

    host_load();
    ESP_LOGI(TAG, "WIFI_SIM_BOOT fw=%s target=%s:%u",
             FW_VERSION, s_host, (unsigned)s_port);

    s_sock_lock = xSemaphoreCreateMutex();
    ring_init();
    console_init();
    wifi_start();

    xTaskCreate(sampler_task, "sampler", 4096, NULL, 5, NULL);
    xTaskCreate(net_task,     "net",     6144, NULL, 5, NULL);
}
