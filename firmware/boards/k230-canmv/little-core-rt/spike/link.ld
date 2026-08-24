/*
 * link.ld - K230 little-core spike.
 *
 * Everything lives in the RT window carved out of the top of DRAM
 * (RESEARCH.md sec. 2.3):  0x78000000 .. 0x7F000000.
 * We only use the first 2 MiB.  Stack top is 0x78200000, growing down;
 * .text/.rodata/.data/.bss grow up from 0x78000000.  A link-time ASSERT
 * guarantees they cannot meet.
 */

OUTPUT_ARCH(riscv)
OUTPUT_FORMAT("elf64-littleriscv")
ENTRY(_start)

_rt_base     = 0x78000000;
_rt_limit    = 0x78200000;      /* 2 MiB */
_stack_size  = 0x8000;          /* 32 KiB */
_stack_top   = _rt_limit;
_stack_bottom = _rt_limit - _stack_size;

SECTIONS
{
    . = _rt_base;

    .text.init : { KEEP(*(.text.init)) }
    .text      : { *(.text .text.*) }

    . = ALIGN(16);
    .rodata    : { *(.rodata .rodata.*) *(.srodata .srodata.*) }

    . = ALIGN(16);
    .data      : { *(.data .data.*) *(.sdata .sdata.*) *(.got) *(.got.plt) }

    . = ALIGN(16);
    _bss_start = .;
    .bss (NOLOAD) : { *(.sbss .sbss.*) *(.bss .bss.*) *(COMMON) }
    . = ALIGN(16);
    _bss_end = .;

    _end = .;

    /DISCARD/ : {
        *(.comment)
        *(.note)
        *(.note.*)
        *(.eh_frame)
        *(.eh_frame_hdr)
        *(.riscv.attributes)
    }

    ASSERT(_end <= _stack_bottom, "spike image + bss collides with the stack")
    ASSERT(_end <= _rt_limit,     "spike image overruns the 2 MiB RT window")
}
