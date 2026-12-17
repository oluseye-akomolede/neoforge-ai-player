package com.sigmastrain.aiplayermod.brain.behavior;

/**
 * A resumable, budgeted enumeration of the positions one search pass reads.
 *
 * <p>The unbudgeted search in {@link MineBehavior} reads whole cubic shells or
 * whole columns inside one server tick. At radius 128 that is tens of millions
 * of block reads in a tick; at 256, billions. This cursor holds the position
 * of the enumeration (shell radius, x/y/z counters, or the column x/z/y
 * counters) so the caller can stop after a fixed number of reads and resume
 * on the next tick, reading exactly the same positions in exactly the same
 * order as the unbudgeted scan.
 *
 * <p>It uses no Minecraft types so it can be unit-tested on the plain test
 * classpath: the caller supplies a visitor that reads the block at each
 * position and reports whether it matched.
 */
final class BlockScanCursor {

    enum Kind { SHELL, COLUMN }

    private final Kind kind;

    // Scan parameters (immutable for the cursor's life).
    private final int cx, cy, cz;
    private final int radius;       // SHELL: max shell radius; COLUMN: xz radius
    private final int minY;         // SHELL: build min height; COLUMN: lowest Y inspected
    private final int maxY;         // SHELL: build max height; COLUMN: unused

    // Enumeration state.
    private int r;                  // SHELL: current shell radius
    private int x, y, z;            // current candidate offsets
    private boolean started;
    private boolean exhausted;

    private BlockScanCursor(Kind kind, int cx, int cy, int cz, int radius, int minY, int maxY) {
        this.kind = kind;
        this.cx = cx;
        this.cy = cy;
        this.cz = cz;
        this.radius = radius;
        this.minY = minY;
        this.maxY = maxY;
        this.r = 1;
        this.started = false;
        this.exhausted = false;
    }

    /** Cubic-shell scan out to {@code radius} at the center's Y level. */
    static BlockScanCursor shell(int cx, int cy, int cz, int radius, int minBuildHeight, int maxBuildHeight) {
        return new BlockScanCursor(Kind.SHELL, cx, cy, cz, radius, minBuildHeight, maxBuildHeight);
    }

    /** Column scan: every block from the center's Y down to {@code minY}, within an XZ radius. */
    static BlockScanCursor column(int cx, int cy, int cz, int xzRadius, int minBuildHeight) {
        return new BlockScanCursor(Kind.COLUMN, cx, cy, cz, xzRadius, minBuildHeight, Integer.MAX_VALUE);
    }

    /**
     * Reads up to {@code budget} block positions. Returns the number of
     * positions actually read (0 once the scan is exhausted). The visitor is
     * called once per position read, in the unbudgeted scan's order.
     *
     * <p>{@code visitor} returns true when the block at the position matched
     * the search. The visitor receives absolute {@code (x, y, z)} coordinates.
     */
    int step(int budget, BlockVisitor visitor) {
        if (exhausted || budget <= 0) return 0;
        if (kind == Kind.SHELL) {
            return stepShell(budget, visitor);
        }
        return stepColumn(budget, visitor);
    }

    private int stepShell(int budget, BlockVisitor visitor) {
        if (!started) {
            started = true;
            x = -r; y = -r; z = -r;
        }
        int reads = 0;
        while (!exhausted && reads < budget) {
            // A lattice point is a block position only on the shell surface;
            // interior points are skipped without a read, exactly as the
            // unbudgeted nest does.
            if (onShellSurface()) {
                int ay = cy + y;
                if (ay >= minY && ay <= maxY) {
                    visitor.visit(cx + x, ay, cz + z);
                    reads++;
                }
            }
            advanceLattice();
        }
        return reads;
    }

    private boolean onShellSurface() {
        return Math.abs(x) == r || Math.abs(y) == r || Math.abs(z) == r;
    }

    private void advanceLattice() {
        // z is innermost, then y, then x (matches the unbudgeted nest's loop order).
        if (++z > r) {
            z = -r;
            if (++y > r) {
                y = -r;
                if (++x > r) {
                    advanceShell();
                }
            }
        }
    }

    private void advanceShell() {
        int next = r + (r < 64 ? 1 : 2);
        if (next > radius) {
            exhausted = true;
            return;
        }
        r = next;
        x = -r; y = -r; z = -r;
    }

    private int stepColumn(int budget, BlockVisitor visitor) {
        if (!started) {
            started = true;
            x = -radius; z = -radius; y = cy;
        }
        int reads = 0;
        while (!exhausted && reads < budget) {
            visitor.visit(cx + x, y, cz + z);
            reads++;
            if (y > minY) {
                y--;
            } else {
                y = cy;
                if (++z > radius) {
                    z = -radius;
                    if (++x > radius) {
                        exhausted = true;
                    }
                }
            }
        }
        return reads;
    }

    boolean isExhausted() {
        return exhausted;
    }

    @FunctionalInterface
    interface BlockVisitor {
        /** Called once per position read; return true if the block matched the search. */
        boolean visit(int x, int y, int z);
    }
}
