idf_component_register(SRCS "wifi_sim.c"
                       PRIV_REQUIRES esp_wifi esp_netif esp_event nvs_flash
                                     esp_driver_uart lwip esp_timer)
