package com.sigmastrain.aiplayermod.worldquery;

import java.util.List;

/**
 * Test-only bridge to {@link WorldQueryService}'s package-private accounting
 * seams, so a test in another package ({@code api}) can drive the production
 * route handler's accounting path and read the line it flushes.
 */
public final class AccountingProbe {
    private AccountingProbe() {}

    public static void clear() {
        WorldQueryService.get().clearForTest();
    }

    public static void putStore(String dimension, WorldQueryStore store) {
        WorldQueryService.get().putStoreForTest(dimension, store);
    }

    public static void windowStart(long startNs) {
        WorldQueryService.get().accWindowStartForTest(startNs);
    }

    public static void recordTick(long elapsedNs, long fineNs, long nowNs) {
        WorldQueryService.get().recordTickAccounting(elapsedNs, 0, 0, 0, fineNs, 0L, 0L, 0L, nowNs);
    }

    /** The public view of the last flushed accounting line. */
    public static final class Line {
        public final long queryNs, walkNs, drainNs, buildNs, liveNs, otherNs, activeTicks;

        Line(WorldQueryService.Accounting a) {
            this.queryNs = a.queryNs;
            this.walkNs = a.walkNs;
            this.drainNs = a.drainNs;
            this.buildNs = a.buildNs;
            this.liveNs = a.liveNs;
            this.otherNs = a.otherNs;
            this.activeTicks = a.activeTicks;
        }
    }

    public static boolean hasLine() {
        return !WorldQueryService.get().accountingLines().isEmpty();
    }

    public static Line lastLine() {
        List<WorldQueryService.Accounting> lines = WorldQueryService.get().accountingLines();
        return new Line(lines.get(lines.size() - 1));
    }

    public static List<WorldQueryService.Accounting> lines() {
        return WorldQueryService.get().accountingLines();
    }
}
