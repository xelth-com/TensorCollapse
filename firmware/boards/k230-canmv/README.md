# HiWonder CanMV-K230 (2 GB) — TensorCollapse node

01Studio CanMV-K230 design, 2 GB LPDDR4, K230 (dual RV64 + 6 TOPS NPU). Runs the
vendor Linux SDK daily image `k230_canmv_01studio_defconfig` (Buildroot, kernel 6.6,
nncase 2.11 runtime). Full findings, flashing and recovery notes: project memory
`k230-board-and-linux.md`.

- **Flash over USB** (~5 min): hold BOOT + RESET → `k230-flash -m SDCARD --auto-reboot 0x0 <img[.gz]>`.
- **Display**: shipped 3.5" ST7701 module is defective (RMA'd); `/boot/force_dtb` pins the
  HDMI DTB. `tc-screen/` = Rust DRM status screen: draws on HDMI when connected,
  exits silently when headless. Deployed to `/usr/local/bin/tc-k230-screen`, autostarts
  via `/etc/init.d/S99tcscreen`. Also serves marker mode (`/tmp/tc_marker.json`) and
  snapshot-on-request (`/tmp/tc_snapshot.json` -> raw BGRA + `.dims`); see
  `tc-screen/README-marker.md` sections 2 and 5.
- **Access**: ADB over USB (`adb shell`, root) — note `adb push` is broken on this adbd
  (transfer via `adb forward tcp:5555` + socket, or WiFi). WiFi RTL8189FS: `S45wifi` +
  `/etc/wpa_supplicant.conf`; sshd with key auth (PC key installed).
- **Rust**: build host-side for `riscv64gc-unknown-linux-musl` (static, rust-lld);
  build dir `../../../../tc-k230-screen` mirrors `tc-screen/`. NPU via nncase C API FFI.
