// ---------------------------------------------------------------------------
// tb_sinc3.v -- vector-driven testbench for rtl/sinc3.v
//
// One vsim invocation runs ONE test case:
//     vsim -c -GOSR=64 +CASE=dc_mid +VECDIR=../vectors -do "run -all; quit" \
//          work.tb_sinc3
//
//   reads   <VECDIR>/<CASE>_stimulus.txt   one 0/1 per line   (from Python)
//   writes  <VECDIR>/<CASE>_rtl_out.txt    one %04x per line  (to Python)
//
// golden/sinc3_model.py compare then does the bit-exact diff against
// <VECDIR>/<CASE>_golden_out.txt.
//
// +GAPS=<n> inserts up to n pseudo-random idle cycles (DIN_VALID low) between
// input bits. The output stream must be BIT-IDENTICAL with and without gaps --
// that is the DIN_VALID gating test.
// ---------------------------------------------------------------------------

`timescale 1ns / 1ps

module tb_sinc3;

    parameter integer OSR = 64;         // override with vsim -GOSR=<n>

    localparam CLK_HALF = 5;            // 100 MHz sim clock

    reg         CLK = 1'b0;
    reg         RST_N;
    reg         DIN;
    reg         DIN_VALID;
    wire [15:0] DOUT;
    wire        DOUT_VALID;

    sinc3 #(.OSR(OSR)) dut (
        .CLK        (CLK),
        .RST_N      (RST_N),
        .DIN        (DIN),
        .DIN_VALID  (DIN_VALID),
        .DOUT       (DOUT),
        .DOUT_VALID (DOUT_VALID)
    );

    always #CLK_HALF CLK = ~CLK;

    // ---------------------------------------------------------------- files
    reg [8*128-1:0] casename;
    reg [8*512-1:0] vecdir;
    reg [8*640-1:0] stim_path;
    reg [8*640-1:0] out_path;

    integer fi, fo;
    integer code, bit_v;
    integer n_in, n_out;
    integer gaps, g, k;
    integer seed;
    reg     capturing;

    // ------------------------------------------------------------- capture
    // DOUT / DOUT_VALID are registered on posedge, so they are stable at the
    // following negedge -- sample there.
    always @(negedge CLK) begin
        if (capturing && RST_N && DOUT_VALID) begin
            $fwrite(fo, "%04x\n", DOUT);
            n_out = n_out + 1;
        end
    end

    // --------------------------------------------------------------- drive
    initial begin
        capturing = 1'b0;
        n_in      = 0;
        n_out     = 0;
        seed      = 32'h5EED_1234;

        if (!$value$plusargs("CASE=%s", casename)) begin
            $display("tb_sinc3 FATAL: +CASE=<name> not given");
            $finish;
        end
        if (!$value$plusargs("VECDIR=%s", vecdir)) vecdir = "../vectors";
        if (!$value$plusargs("GAPS=%d", gaps))     gaps   = 0;

        $sformat(stim_path, "%0s/%0s_stimulus.txt", vecdir, casename);
        $sformat(out_path,  "%0s/%0s_rtl_out.txt",  vecdir, casename);

        fi = $fopen(stim_path, "r");
        if (fi == 0) begin
            $display("tb_sinc3 FATAL: cannot open %0s", stim_path);
            $finish;
        end
        fo = $fopen(out_path, "w");
        if (fo == 0) begin
            $display("tb_sinc3 FATAL: cannot open %0s for write", out_path);
            $finish;
        end

        RST_N     = 1'b0;
        DIN       = 1'b0;
        DIN_VALID = 1'b0;
        repeat (4) @(negedge CLK);
        RST_N     = 1'b1;
        @(negedge CLK);
        capturing = 1'b1;

        code = $fscanf(fi, "%d", bit_v);
        while (code == 1) begin
            if (gaps > 0) begin
                g = {$random(seed)} % (gaps + 1);
                for (k = 0; k < g; k = k + 1) begin
                    DIN       = $random;    // must be ignored while !DIN_VALID
                    DIN_VALID = 1'b0;
                    @(negedge CLK);
                end
            end
            DIN       = bit_v[0];
            DIN_VALID = 1'b1;
            @(negedge CLK);
            n_in = n_in + 1;
            code = $fscanf(fi, "%d", bit_v);
        end

        DIN       = 1'b0;
        DIN_VALID = 1'b0;
        repeat (8) @(negedge CLK);
        capturing = 1'b0;

        $fclose(fi);
        $fclose(fo);
        $display("tb_sinc3: case=%0s OSR=%0d gaps=%0d in=%0d out=%0d",
                 casename, OSR, gaps, n_in, n_out);
        if (n_out != n_in / OSR)
            $display("tb_sinc3 WARNING: expected %0d output samples, got %0d",
                     n_in / OSR, n_out);
        $finish;
    end

endmodule
