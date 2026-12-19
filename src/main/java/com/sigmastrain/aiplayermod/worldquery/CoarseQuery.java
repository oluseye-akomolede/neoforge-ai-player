package com.sigmastrain.aiplayermod.worldquery;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Pure-Java coarse-to-fine query over a set of coarse cubes (design §5).
 *
 * <p>Walks the shells of {@link ShellGeometry#shellSequence} and for each
 * shell collects the 64³ cubes of the ring (box(s) minus box(prev)). Per
 * target id the coarse masks of those cubes select candidate 8³ cells; only
 * the candidate cells are read at block resolution through {@link FineProbe},
 * and a hit is reported only when the live block states confirm a block of
 * the target inside the shell's block ring.
 *
 * <p>Load state: a cube with no loaded chunk column is counted in the shell's
 * {@code unloaded} and contributes no candidates (unknown, not absent); a
 * mixed cube is read from its loaded columns, counted as {@code unloaded: 1}
 * and as {@code unloaded_mixed}; a fully loaded cube with no mask bit is an
 * absent cube.
 *
 * <p>A cube a shell has not built yet ({@link CubeProvider} returns
 * {@code null} and {@link PendingProbe} says pending) makes the shell answer
 * {@code built:false}, not a false {@code none}.
 */
public final class CoarseQuery {

    /** One fine hit confirmed by the live block states. */
    public record Hit(int x, int y, int z, double dist, int shell) {}

    /** One shell's answer for one target. */
    public record ShellHit(int radius, Hit nearest, int hits, int unloaded, int unloadedMixed,
                           long bytes, int ms, boolean built, boolean pending) {}

    /** One target's whole answer. */
    public record TargetResult(String target, Hit nearest, int firstShell, int hits,
                               List<ShellHit> shells, boolean built) {}

    /** The whole answer. */
    public record Answer(Map<String, TargetResult> targets, long plainBytes, int ms,
                         boolean radiusClamped) {}

    /** Provider of the coarse cube at a coordinate for {@code targets}, or null when not built. */
    @FunctionalInterface
    public interface CubeProvider {
        CoarseCube cube(int cx, int cy, int cz, String[] targets);
    }

    /**
     * Reads live block states at block resolution: the block id at
     * {@code (x, y, z)} or {@code null} when the position is in an unloaded
     * chunk. Called only for candidate 8³ cells.
     */
    @FunctionalInterface
    public interface FineProbe {
        String blockAt(int x, int y, int z);
    }

    /** Whether a cube a provider returned null for is still waiting for its build. */
    @FunctionalInterface
    public interface PendingProbe {
        boolean pending(int cx, int cy, int cz, int shellRadius);
    }

    private CoarseQuery() {}

    public static Answer run(int originX, int originZ, int startRadius, String[] targets,
                             CubeProvider provider, FineProbe fine, PendingProbe pending) {
        int[] shells = ShellGeometry.shellSequence(startRadius);
        boolean clamped = ShellGeometry.radiusClamped(startRadius);
        int n = targets.length;

        Hit[] overall = new Hit[n];
        int[] firstShell = new int[n];
        int[] totalHits = new int[n];
        @SuppressWarnings("unchecked")
        List<ShellHit>[] shellList = new List[n];
        for (int t = 0; t < n; t++) {
            firstShell[t] = -1;
            shellList[t] = new ArrayList<>();
        }

        long plain = 0;
        long t0 = System.nanoTime();
        int prev = 0;
        boolean anyPending = false;

        for (int si = 0; si < shells.length; si++) {
            int s = shells[si];
            List<int[]> ring = ShellGeometry.ringCubeCoords(originX, originZ, s, prev);
            boolean shellPending = false;
            List<CoarseCube> cubes = new ArrayList<>(ring.size());
            int unloaded = 0;
            int unloadedMixed = 0;
            for (int[] c : ring) {
                CoarseCube cube = provider.cube(c[0], c[1], c[2], targets);
                if (cube == null || pending.pending(c[0], c[1], c[2], s)) {
                    // Not built, or a rebuild is queued (dirty): the shell is
                    // pending, and nothing in it is served as a final answer.
                    shellPending = true;
                    continue;
                }
                if (cube.noneLoaded()) {
                    unloaded++;
                    continue;
                }
                if (cube.mixed()) {
                    unloaded++;
                    unloadedMixed++;
                }
                cubes.add(cube);
            }
            long shellBytes = 0;
            for (CoarseCube cube : cubes) shellBytes += cube.zlibBytesAll();
            plain += shellBytes;

            if (shellPending) {
                anyPending = true;
                for (int t = 0; t < n; t++) {
                    shellList[t].add(new ShellHit(s, null, 0, unloaded, unloadedMixed,
                            0, 0, false, true));
                }
                prev = s;
                continue;
            }

            Hit[] shellNearest = new Hit[n];
            int[] shellHits = new int[n];
            for (CoarseCube cube : cubes) {
                for (int t = 0; t < n; t++) {
                    for (int cell : cube.hitCellIndices(t)) {
                        int[] o = cube.cellOrigin(cell);
                        Hit h = nearestInCell(o[0], o[1], o[2], targets[t], originX, originZ,
                                s, prev, fine);
                        if (h == null) continue;
                        shellHits[t]++;
                        if (better(h, shellNearest[t])) shellNearest[t] = h;
                    }
                }
            }

            long shellMs = (System.nanoTime() - t0) / 1_000_000L;
            for (int t = 0; t < n; t++) {
                Hit hit = shellNearest[t];
                shellList[t].add(new ShellHit(s, hit, shellHits[t], unloaded, unloadedMixed,
                        shellBytes, (int) shellMs, true, false));
                totalHits[t] += shellHits[t];
                if (hit != null && overall[t] == null) {
                    overall[t] = hit;
                    firstShell[t] = si;
                }
            }
            prev = s;
        }

        int totalMs = (int) Math.max(1, (System.nanoTime() - t0) / 1_000_000L);
        Map<String, TargetResult> results = new LinkedHashMap<>();
        for (int t = 0; t < n; t++) {
            results.put(targets[t], new TargetResult(targets[t], overall[t], firstShell[t],
                    totalHits[t], shellList[t], !anyPending));
        }
        return new Answer(results, plain, totalMs, clamped);
    }

    /** Nearest confirmed hit of {@code target} in the 8³ cell at {@code (ox, oy, oz)}, inside the ring. */
    static Hit nearestInCell(int ox, int oy, int oz, String target, int originX, int originZ,
                             int s, int prev, FineProbe fine) {
        Hit best = null;
        for (int dy = 0; dy < 8; dy++) {
            for (int dz = 0; dz < 8; dz++) {
                for (int dx = 0; dx < 8; dx++) {
                    int x = ox + dx, y = oy + dy, z = oz + dz;
                    if (!ShellGeometry.inBlockRing(x, z, originX, originZ, s, prev)) continue;
                    if (!target.equals(fine.blockAt(x, y, z))) continue;
                    double d = ShellGeometry.distance(x, z, originX, originZ);
                    Hit h = new Hit(x, y, z, d, s);
                    if (better(h, best)) best = h;
                }
            }
        }
        return best;
    }

    /** Distance, then lower x, then lower z, then lower y (design §5.2). */
    public static boolean better(Hit a, Hit b) {
        if (a == null) return false;
        if (b == null) return true;
        if (a.dist() != b.dist()) return a.dist() < b.dist();
        if (a.x() != b.x()) return a.x() < b.x();
        if (a.z() != b.z()) return a.z() < b.z();
        return a.y() < b.y();
    }
}
