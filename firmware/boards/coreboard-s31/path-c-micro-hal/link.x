/* ESP32-S31 micro-HAL RAM image layout.
 *
 * HP SRAM: 0x2F000000 .. 0x2F080000 (512 KB, soc.h ESP-IDF master).
 * We occupy 0x2F010000 + 256 KB, leaving the first 64 KB and the top of SRAM
 * to the ROM (ROM bss/stack traditionally live at the SRAM top). UNVERIFIED
 * until the TRM appears — if load_ram misbehaves, move ORIGIN and retry.
 * Image is executed in place via `esptool load_ram` (no bootloader, no
 * app-image format, no flash).
 */

MEMORY
{
  RAM : ORIGIN = 0x2F010000, LENGTH = 256K
}

ENTRY(_start)

SECTIONS
{
  .text : {
    KEEP(*(.init));
    *(.text .text.*);
  } > RAM

  .rodata : ALIGN(4) {
    *(.rodata .rodata.*);
  } > RAM

  .data : ALIGN(4) {
    *(.data .data.* .sdata .sdata.*);
  } > RAM

  .bss (NOLOAD) : ALIGN(4) {
    _sbss = .;
    *(.bss .bss.* .sbss .sbss.*);
    . = ALIGN(4);
    _ebss = .;
  } > RAM

  /DISCARD/ : { *(.eh_frame) *(.riscv.attributes) *(.comment) }
}

PROVIDE(_stack_top = ORIGIN(RAM) + LENGTH(RAM));
