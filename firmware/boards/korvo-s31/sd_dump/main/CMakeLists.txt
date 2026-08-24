idf_component_register(SRCS "sd_dump.c"
                       PRIV_REQUIRES esp_driver_gpio esp_driver_uart esp_driver_sdmmc sdmmc fatfs vfs)
