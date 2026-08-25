// ---------------------------------------------------------------------------
// sinc3.v -- sinc^3 (CIC N=3, M=1) decimator for a 1-bit sigma-delta stream
//
// TensorCollapse path 4 (FPGA / spatial-logic lowering).
// Golden oracle: golden/sinc3_model.py  --  this RTL is bit-exact against it.
//
// Verilog-2001, fully synchronous, NO vendor primitives, NO inferred RAM/DSP.
// Portable across Synplify Pro / Synopsys / Vivado / Yosys.
//
// Conventions (see golden/sinc3_model.py header for the full derivation):
//   DIN      1-bit sigma-delta stream. 1 => +1 (+FS), 0 => -1 (-FS).
//            Accumulated as unsigned 0/1, which is an affine change of
//            variable and produces the result directly in OFFSET BINARY.
//   W        = ceil(3*log2(OSR*M)) + 1  register width, all stages.
//            All arithmetic is modulo 2^W; integrator wraparound is correct
//            and intentional (Hogenauer) -- the comb chain undoes it exactly.
//   DOUT     16-bit OFFSET BINARY. 0x0000 = -FS, 0x8000 = mid, 0xFFFF = +FS.
//            signed sample = DOUT - 32768 ;  analog = DOUT/32768.0 - 1.0
//            Scaling: (y << SHL) >> SHR with SHL/SHR derived so that the CIC
//            full-scale gain OSR^3 lands on 2^16; plain truncation (floor),
//            NO rounding; saturates to 0xFFFF at the single +FS overflow code.
//
// Timing/latency:
//   DIN is consumed on every CLK edge where DIN_VALID is high; idle cycles
//   (DIN_VALID low) do not advance any state.  DOUT_VALID pulses for one CLK
//   every OSR accepted input bits, with DOUT valid in the same cycle and held
//   until the next pulse.
// ---------------------------------------------------------------------------

`timescale 1ns / 1ps

module sinc3 #(
    parameter integer OSR = 64          // decimation ratio R, 32..256
) (
    input  wire        CLK,
    input  wire        RST_N,           // active-low synchronous reset
    input  wire        DIN,             // 1-bit sigma-delta sample
    input  wire        DIN_VALID,       // strobe: consume DIN this cycle
    output reg  [15:0] DOUT,            // offset-binary decimated output
    output reg         DOUT_VALID       // one-cycle strobe, rate = fs/OSR
);

    // -----------------------------------------------------------------------
    // constant functions (elaboration-time only)
    // -----------------------------------------------------------------------

    // ceil(log2(v)), v >= 1
    function integer f_clog2;
        input integer v;
        integer i;
        begin
            f_clog2 = 0;
            for (i = v - 1; i > 0; i = i >> 1) f_clog2 = f_clog2 + 1;
        end
    endfunction

    // ceil(3 * log2(r))  ==  smallest g with 2^g >= r^3
    function integer f_gbits;
        input integer r;
        reg [63:0] cube;
        reg [63:0] pow;
        integer g;
        begin
            cube = r;
            cube = cube * r;
            cube = cube * r;
            g   = 0;
            pow = 64'd1;
            while (pow < cube) begin
                pow = pow << 1;
                g   = g + 1;
            end
            f_gbits = g;
        end
    endfunction

    function integer f_max;
        input integer a;
        input integer b;
        begin
            f_max = (a > b) ? a : b;
        end
    endfunction

    // -----------------------------------------------------------------------
    // derived parameters
    // -----------------------------------------------------------------------

    localparam integer GBITS = f_gbits(OSR);              // 3*log2(OSR) for 2^k
    localparam integer W     = GBITS + 1;                 // Hogenauer, B_in = 1
    localparam integer SHL   = (GBITS < 16) ? (16 - GBITS) : 0;
    localparam integer SHR   = (GBITS > 16) ? (GBITS - 16) : 0;
    localparam integer SW    = f_max(W + SHL, 17);        // scaled bus width
    localparam integer CW    = f_clog2(OSR);              // decimation counter

    // -----------------------------------------------------------------------
    // integrator section -- runs at the input rate
    // -----------------------------------------------------------------------

    reg [W-1:0]  i1, i2, i3;
    reg [CW-1:0] cnt;

    // -----------------------------------------------------------------------
    // comb section -- runs at the decimated rate (M = 1)
    // -----------------------------------------------------------------------

    reg [W-1:0] s_d1, c1_d1, c2_d1;

    wire [W-1:0] c1 = i3 - s_d1;        // modulo 2^W, by construction
    wire [W-1:0] c2 = c1 - c1_d1;
    wire [W-1:0] c3 = c2 - c2_d1;

    // -----------------------------------------------------------------------
    // output scaling: align CIC gain OSR^3 to 2^16, truncate, saturate
    // -----------------------------------------------------------------------

    wire [SW-1:0] c3_ext = c3;          // implicit zero-extension (SW >= W)
    wire [SW-1:0] scaled = (c3_ext << SHL) >> SHR;
    wire          ovf    = |scaled[SW-1:16];

    // -----------------------------------------------------------------------

    wire decimate = DIN_VALID && (cnt == OSR - 1);

    always @(posedge CLK) begin
        if (!RST_N) begin
            i1         <= {W{1'b0}};
            i2         <= {W{1'b0}};
            i3         <= {W{1'b0}};
            cnt        <= {CW{1'b0}};
            s_d1       <= {W{1'b0}};
            c1_d1      <= {W{1'b0}};
            c2_d1      <= {W{1'b0}};
            DOUT       <= 16'h0000;
            DOUT_VALID <= 1'b0;
        end else begin
            DOUT_VALID <= 1'b0;

            if (DIN_VALID) begin
                // three cascaded registered accumulators (z^-3 of the ideal
                // CIC integrator chain -- magnitude response unchanged)
                i1 <= i1 + DIN;
                i2 <= i2 + i1;
                i3 <= i3 + i2;

                if (decimate) begin
                    // comb chain consumes the PRE-update i3, matching the
                    // golden model's ordering exactly
                    s_d1       <= i3;
                    c1_d1      <= c1;
                    c2_d1      <= c2;
                    DOUT       <= ovf ? 16'hFFFF : scaled[15:0];
                    DOUT_VALID <= 1'b1;
                    cnt        <= {CW{1'b0}};
                end else begin
                    cnt <= cnt + 1'b1;
                end
            end
        end
    end

`ifdef SINC3_DEBUG
    initial $display("sinc3: OSR=%0d GBITS=%0d W=%0d SHL=%0d SHR=%0d SW=%0d CW=%0d",
                     OSR, GBITS, W, SHL, SHR, SW, CW);
`endif

endmodule
