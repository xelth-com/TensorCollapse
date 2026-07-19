cmake_minimum_required(VERSION 3.16)
# Bring-up needs only main (+ its driver/esp_timer deps); pruning also dodges
# C++-heavy components while the preview toolchain's libstdc++ is in flux.
set(COMPONENTS main)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(coreboard_bringup)
