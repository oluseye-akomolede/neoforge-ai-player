package com.sigmastrain.aiplayermod.worldquery;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

/**
 * Pure geometry and limits of the coarse-to-fine world query (no Minecraft
 * types).
 *
 * <p>A query box is a square of half-side {@code s} blocks around the origin
 * in X and Z ({@code 2s+1} wide) and the full world height (384 blocks = 6
 * cubes of 64), tiled by 64³ query cubes. The number of cube columns per side
 * is {@code n(s) = ceil((2s+1)/64)} and the box holds {@code n(s)² × 6} cubes
 * — 24, 54, 150, 486, 1,734 at s = 32, 64, 128, 256, 512 (design §5). The
 * shells of the ladder are nested rings over that one box: a ring is the box
 * minus the inner box.
 */
public final class ShellGeometry {

    /** 64³ query cube side. */
    public static final int CUBE = 64;
    /** World height 384 blocks = 6 cubes of 64. */
    public static final int Y_CUBES = 6;
    /** Minimum world Y of the box. */
    public static final int MIN_Y = 0;
    /** Clamp for a supplied radius. */
    public static final int MAX_RADIUS = 1024;
    /** Ladder for a start radius below 512. */
    public static final int[] LADDER = {32, 64, 128, 256, 512};

    private ShellGeometry() {}

    /**
     * The shell ladder for a caller's radius. Matches
     * {@code WideSearchBehavior.shellSequence} exactly: a start above 0:
     * <ul>
     *   <li>start 16  → 16, 32, 64, 128, 256, 512</li>
     *   <li>start 64  → 64, 128, 256, 512</li>
     *   <li>start 512 → 32, 64, 128, 256, 512</li>
     *   <li>start 768 → 32, 64, 128, 256, 512, 768</li>
     *   <li>start 1024 → 32, 64, 128, 256, 512, 1024</li>
     * </ul>
     * A supplied radius below 512 escalates at most to 512. Lead ruling
     * (&gt;2.8-1fe0285): a supplied radius at or above 512 walks the ladder up
     * from 32 to the supplied radius (clamped to 1024), so a large radius
     * never misses a target a smaller radius would find (box(32) gives a hit
     * only within 32; the walk is the same ladder, started at its first
     * value). The sequence strictly increases so the escalation terminates.
     */
    public static int[] shellSequence(int startRadius) {
        int start = clampRadius(startRadius);
        int ceiling = Math.min(Math.max(start, LADDER[LADDER.length - 1]), MAX_RADIUS);
        int[] buf = new int[LADDER.length + 2];
        int n = 0;
        if (start < LADDER[0]) {
            // Below the ladder's first value (R<64 semantics unchanged): the
            // supplied radius itself, then the whole ladder to the 512 ceiling.
            buf[n++] = start;
            for (int ladder : LADDER) {
                if (ladder <= ceiling) buf[n++] = ladder;
            }
        } else if (start >= LADDER[LADDER.length - 1]) {
            // At or above the top ladder value: walk the ladder up from 32 to
            // the supplied radius (clamped to 1024), so a large radius never
            // misses a target a smaller radius would find (lead ruling
            // >2.8-1fe0285).
            for (int ladder : LADDER) {
                if (ladder <= ceiling) buf[n++] = ladder;
            }
            if (start > LADDER[LADDER.length - 1]) buf[n++] = start;
        } else {
            boolean onLadder = false;
            for (int ladder : LADDER) {
                if (ladder == start) onLadder = true;
            }
            if (!onLadder) buf[n++] = start;
            for (int ladder : LADDER) {
                if (ladder >= start && ladder <= ceiling) buf[n++] = ladder;
            }
        }
        return Arrays.copyOf(buf, n);
    }

    /** Clamp a supplied radius to [1, 1024]. */
    public static int clampRadius(int radius) {
        return Math.max(1, Math.min(MAX_RADIUS, radius));
    }

    /** Whether a supplied radius was clamped (the answer reports radius_clamped). */
    public static boolean radiusClamped(int requested) {
        return requested > MAX_RADIUS || requested < 1;
    }

    /** Cubes per horizontal side of the box of half-side {@code s}: ceil((2s+1)/64). */
    public static int cubesPerSide(int s) {
        return (int) Math.ceil((2.0 * s + 1) / CUBE);
    }

    /** Cubes in the box of half-side {@code s}: n(s)² × 6. */
    public static int boxCubes(int s) {
        int n = cubesPerSide(s);
        return n * n * Y_CUBES;
    }

    /** Cubes in the ring of half-side {@code s}: box(s) - box(previous shell). */
    public static int ringCubes(int s, int previousShell) {
        return boxCubes(s) - (previousShell > 0 ? boxCubes(previousShell) : 0);
    }

    /** First cube column (floorDiv by 64) of the box of half-side {@code s} along one axis. */
    public static int minCube(int origin, int s) {
        return Math.floorDiv(origin - s, CUBE);
    }

    /** Last cube column (floorDiv by 64) of the box of half-side {@code s} along one axis. */
    public static int maxCube(int origin, int s) {
        return Math.floorDiv(origin + s, CUBE);
    }

    /**
     * Cube coordinates of the box of half-side {@code s} around
     * {@code (originX, originZ)}: every 64³ cube whose footprint touches the
     * box's block span. Returns packed coordinates {@code (cx, cy, cz)} in
     * {@code int[3]}; the vertical band is the world height (cy = 0..5 for
     * 0..383).
     */
    public static List<int[]> boxCubeCoords(int originX, int originZ, int s) {
        int minCx = minCube(originX, s), maxCx = maxCube(originX, s);
        int minCz = minCube(originZ, s), maxCz = maxCube(originZ, s);
        List<int[]> out = new ArrayList<>();
        for (int cx = minCx; cx <= maxCx; cx++) {
            for (int cz = minCz; cz <= maxCz; cz++) {
                for (int cy = 0; cy < Y_CUBES; cy++) {
                    out.add(new int[]{cx, cy, cz});
                }
            }
        }
        return out;
    }

    /**
     * Whether cube column {@code (cx, cz)} lies in the ring of half-side
     * {@code s} (inside the s box, outside the inner box of half-side
     * {@code prev}; {@code prev <= 0} means the whole box). A cube column is
     * in the ring when any part of its 64×64 XZ footprint (or its block span
     * clipped to the box) is in the ring.
     */
    public static boolean inRing(int cx, int cz, int originX, int originZ, int s, int prev) {
        return inBoxColumn(cx, cz, originX, originZ, s)
                && (prev <= 0 || !inBoxColumn(cx, cz, originX, originZ, prev));
    }

    /** Whether the cube column's block span intersects the box of half-side {@code s}. */
    public static boolean inBoxColumn(int cx, int cz, int originX, int originZ, int s) {
        int minX = cx * CUBE, maxX = minX + CUBE - 1;
        int minZ = cz * CUBE, maxZ = minZ + CUBE - 1;
        return maxX >= originX - s && minX <= originX + s
                && maxZ >= originZ - s && minZ <= originZ + s;
    }

    /** A 64³ cube's world-space origin block position. */
    public static int[] cubeOrigin(int cx, int cy, int cz) {
        return new int[]{cx * CUBE, cy * CUBE, cz * CUBE};
    }

    /**
     * The horizontal distance from the origin to the nearest block of a cube
     * column: 0 when the origin's column is inside the cube's XZ footprint.
     */
    public static int cubeDistance(int cx, int cz, int originX, int originZ) {
        int minX = cx * CUBE, maxX = minX + CUBE - 1;
        int minZ = cz * CUBE, maxZ = minZ + CUBE - 1;
        int dx = originX < minX ? minX - originX : (originX > maxX ? originX - maxX : 0);
        int dz = originZ < minZ ? minZ - originZ : (originZ > maxZ ? originZ - maxZ : 0);
        return Math.max(dx, dz);
    }

    /** Chebyshev distance in XZ from the origin to a block position. */
    public static int chebyshevXZ(int x, int z, int originX, int originZ) {
        return Math.max(Math.abs(x - originX), Math.abs(z - originZ));
    }

    /** Euclidean distance in XZ from the origin to a block position. */
    public static double distance(int x, int z, int originX, int originZ) {
        double dx = x - originX;
        double dz = z - originZ;
        return Math.sqrt(dx * dx + dz * dz);
    }

    /**
     * Whether block column {@code (x, z)} is in the block ring of half-side
     * {@code s}: inside the s box ({@code |dx| <= s && |dz| <= s}) and
     * outside the inner box of half-side {@code prev} ({@code prev <= 0}
     * means the whole box). This is the unit a hit is reported in: a cube
     * straddling the ring border may hold blocks of both rings.
     */
    public static boolean inBlockRing(int x, int z, int originX, int originZ, int s, int prev) {
        int d = chebyshevXZ(x, z, originX, originZ);
        return d <= s && (prev <= 0 || d > prev);
    }

    /**
     * The 64³ cubes a shell reads: every cube of {@code box(s)} that holds at
     * least one block column of the block ring {@code (prev, s]} (i.e. of
     * {@code box(s)} but not wholly inside {@code box(prev)}). A cube that
     * straddles the ring border is therefore listed by every shell whose
     * block ring passes through it, and the per-block ring filter
     * {@link #inBlockRing} decides which blocks of it belong to the shell.
     *
     * <p>When {@code box(prev)} is made of whole cubes (the ladder 32, 64,
     * 128, 256, 512 from an on-cube origin) the lists are disjoint and have
     * {@link #ringCubes} cubes: 24, 30, 96, 336, 1,248. For an off-ladder
     * start (e.g. 16) or an origin not on a cube edge the inner box cuts
     * cubes and a straddling cube is read by the shells on either side of
     * the cut; nothing in the ring is skipped.
     */
    public static List<int[]> ringCubeCoords(int originX, int originZ, int s, int prev) {
        List<int[]> out = new ArrayList<>();
        int minCxS = minCube(originX, s), maxCxS = maxCube(originX, s);
        int minCzS = minCube(originZ, s), maxCzS = maxCube(originZ, s);
        for (int cx = minCxS; cx <= maxCxS; cx++) {
            for (int cz = minCzS; cz <= maxCzS; cz++) {
                if (!columnInRing(cx, cz, originX, originZ, s, prev)) continue;
                for (int cy = 0; cy < Y_CUBES; cy++) out.add(new int[]{cx, cy, cz});
            }
        }
        return out;
    }

    /**
     * Whether the 64×64 footprint of cube column {@code (cx, cz)} holds a
     * block column of the ring {@code (prev, s]}. The ring is the square of
     * half-side {@code s} minus the square of half-side {@code prev}; the
     * footprint is the block square {@code [cx*64, cx*64+63]} ×
     * {@code [cz*64, cz*64+63]}. The footprint is in the ring iff the part of
     * it inside box(s) reaches outside the inner square — whether it lies
     * wholly inside box(s) or straddles the outer border (the border row is
     * reached first, and it is outside the inner square whenever the outer
     * square is not itself inside the inner one, s &gt; prev).
     */
    public static boolean columnInRing(int cx, int cz, int originX, int originZ, int s, int prev) {
        int minX = cx * CUBE, maxX = minX + CUBE - 1;
        int minZ = cz * CUBE, maxZ = minZ + CUBE - 1;
        int sMinX = originX - s, sMaxX = originX + s, sMinZ = originZ - s, sMaxZ = originZ + s;
        int iMinX = originX - prev, iMaxX = originX + prev, iMinZ = originZ - prev, iMaxZ = originZ + prev;
        if (!(maxX >= sMinX && minX <= sMaxX && maxZ >= sMinZ && minZ <= sMaxZ)) return false;
        // footprint ∩ box(s) is [max(minX,sMinX), min(maxX,sMaxX)] × [max(minZ,sMinZ), min(maxZ,sMaxZ)];
        // the footprint holds a ring block iff that intersection leaves the inner square
        // (for s > prev the outer square is not inside the inner one, so the union is the
        // ring; for a single shell with prev = 0 the inner square is the origin only).
        int x0 = Math.max(minX, sMinX), x1 = Math.min(maxX, sMaxX);
        int z0 = Math.max(minZ, sMinZ), z1 = Math.min(maxZ, sMaxZ);
        return x0 < iMinX || x1 > iMaxX || z0 < iMinZ || z1 > iMaxZ;
    }

    /**
     * Whether a block position is inside the query box: the square of
     * half-side {@code s} around the origin, the world height band 0..383.
     */
    public static boolean inBox(int x, int y, int z, int originX, int originZ, int s) {
        return Math.abs(x - originX) <= s && Math.abs(z - originZ) <= s
                && y >= MIN_Y && y < Y_CUBES * CUBE;
    }

    /** The smallest shell in the ladder that contains the block column, or -1 if none. */
    public static int shellOf(int x, int z, int originX, int originZ, int[] shells) {
        int d = chebyshevXZ(x, z, originX, originZ);
        for (int s : shells) {
            if (d <= s) return s;
        }
        return -1;
    }

    /** Cube index of a block coordinate (floor division by 64). */
    public static int cubeIndex(int coord) {
        return Math.floorDiv(coord, CUBE);
    }
}
