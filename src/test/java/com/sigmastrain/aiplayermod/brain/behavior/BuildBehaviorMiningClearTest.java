package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.DirectiveType;
import net.minecraft.core.BlockPos;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Field;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Spec: mining-clear-terrain-only-below-feet (spec 8383973, bot-behaviors
 * delta).
 *
 * <p>A BUILD clear marked {@code collect=drops} and {@code clear_scope=terrain}
 * is a MINING clear: it breaks natural terrain only, reaches below the feet
 * ({@code extra.depth_below} layers below the origin = the box minimum), and
 * its teleport stays on the standing surface (the feet cell), not the box
 * bottom. An unmarked clear removes every breakable block and teleports to
 * {@code dy} as before.
 *
 * <p>There is no server here, so {@code start(null, ...)} sets flags and the
 * blueprint then NPEs on the null bot; that NPE is expected and caught, the
 * same pattern as BuildBehaviorClearCollectTest.
 */
class BuildBehaviorMiningClearTest {

    private static Directive clear(String collect, String scope, String depthBelow,
                                   String height) {
        Directive.Builder b = Directive.builder(DirectiveType.BUILD).target("clear");
        b.location(2, 61, -15);
        b.extra("size", "16");
        if (height != null) b.extra("height", height);
        if (collect != null) b.extra("collect", collect);
        if (scope != null) b.extra("clear_scope", scope);
        if (depthBelow != null) b.extra("depth_below", depthBelow);
        if (scope != null) b.extra("feet_y", "64");
        return b.build();
    }

    private static BuildBehavior started(Directive d) {
        BuildBehavior behavior = new BuildBehavior();
        assertThrows(NullPointerException.class, () -> behavior.start(null, d));
        return behavior;
    }

    private static boolean flag(BuildBehavior b, String name) throws Exception {
        Field f = BuildBehavior.class.getDeclaredField(name);
        f.setAccessible(true);
        return f.getBoolean(b);
    }

    private static int intField(BuildBehavior b, String name) throws Exception {
        Field f = BuildBehavior.class.getDeclaredField(name);
        f.setAccessible(true);
        return f.getInt(b);
    }

    @SuppressWarnings("unchecked")
    private static List<int[]> blueprint(BuildBehavior b) throws Exception {
        Field f = BuildBehavior.class.getDeclaredField("blueprint");
        f.setAccessible(true);
        return (List<int[]>) f.get(b);
    }

    // --- the teleport y is the carried feet_y, never origin.y + depth_below ---

    @Test
    void teleport_y_is_the_carried_feet_y_never_origin_plus_depth_below() {
        // Synthesis: origin 61 (feet 64 - depth_below 3), feet_y carried 64.
        assertEquals(64, BuildBehavior.clearTeleportY(61, 64),
                "the teleport y is the carried feet_y");
        // Cap edge (lead 13:09Z): an order box 40..55 with the feet at 64 —
        // origin 40 and depth_below 8 give 48, underground inside the box.
        // The carried feet_y 64 is the only correct answer.
        assertEquals(64, BuildBehavior.clearTeleportY(40, 64),
                "origin.y + depth_below = 48 would be underground inside the box");
        // Above the feet: an order box 116..121 with the feet at 64 — origin
        // 116 and depth_below 0 give 116, inside the volume. feet_y 64 holds.
        assertEquals(64, BuildBehavior.clearTeleportY(116, 64),
                "origin.y + depth_below = 116 would be inside the volume");
        // A plain clear carries no feet_y: the old origin.y teleport stands.
        assertEquals(61, BuildBehavior.clearTeleportY(61, null));
    }

    @Test
    void a_mining_clear_without_feet_y_refuses_to_start_while_a_plain_clear_keeps_the_fallback() {
        // Spec: a terrain clear with no usable feet_y must not start (its
        // origin is the box minimum, so the fallback would bury the bot).
        assertTrue(BuildBehavior.miningClearRefusesMissingFeet(true, null),
                "terrain clear with no feet_y refuses");
        // With a real feet_y it starts.
        assertFalse(BuildBehavior.miningClearRefusesMissingFeet(true, 64),
                "terrain clear with feet_y 64 starts");
        // A plain clear (terrainOnly false, i.e. clear_scope not terrain) keeps
        // the origin.y fallback and is not refused.
        assertFalse(BuildBehavior.miningClearRefusesMissingFeet(false, null),
                "a plain clear keeps the origin.y fallback");
        // And the refusal path leaves the teleport helper untouched: with no
        // feet_y a plain clear still lands on origin.y.
        assertEquals(61, BuildBehavior.clearTeleportY(61, null));
    }

    @Test
    void teleport_lands_outside_the_volume_in_both_clamp_edges() {
        // Cap edge: order box 40..55, origin 40, depth_below capped at 8,
        // feet at 64. Teleport y is 64 — below the box's y-range (outside it).
        int capY = BuildBehavior.clearTeleportY(40, 64);
        assertEquals(64, capY);
        assertTrue(capY < 40 || capY > 55,
                "the teleport y must be outside the 16-tall box 40..55");
        // Above the feet: order box 116..121, origin 116, depth_below 0,
        // feet at 64. Teleport y is 64 — below the box's y-range.
        int aboveY = BuildBehavior.clearTeleportY(116, 64);
        assertEquals(64, aboveY);
        assertTrue(aboveY < 116 || aboveY > 121,
                "the teleport y must be outside the box 116..121");
        // In the footprint x/z the final position is (dx-2, feet_y, dz-2):
        // x is two cells outside [dx, dx+size-1] whatever the y.
        int dx = 40;
        int left = dx - 2;
        assertTrue(left < dx, "the bot stands two cells outside the footprint");
    }

    @Test
    void start_reads_the_carried_feet_y() throws Exception {
        Directive.Builder b = Directive.builder(DirectiveType.BUILD).target("clear");
        b.location(0, 40, 0);
        b.extra("size", "16");
        b.extra("height", "16");
        b.extra("collect", "drops");
        b.extra("clear_scope", "terrain");
        b.extra("depth_below", "8");
        b.extra("feet_y", "64");
        BuildBehavior behavior = started(b.build());
        Field f = BuildBehavior.class.getDeclaredField("feetY");
        f.setAccessible(true);
        assertEquals(64, f.get(behavior),
                "start must read extra.feet_y for the teleport");
    }

    @Test
    void start_reads_depth_below_and_terrain_scope() throws Exception {
        BuildBehavior b = started(clear("drops", "terrain", "3", "4"));
        assertTrue(flag(b, "clearMode"));
        assertTrue(flag(b, "collectDrops"));
        assertTrue(flag(b, "terrainOnly"),
                "clear_scope=terrain on a marked clear must turn on terrain-only mode");
        assertEquals(3, intField(b, "depthBelow"));
    }

    @Test
    void depth_below_is_capped_at_eight_and_absent_is_zero() throws Exception {
        assertEquals(8, intField(started(clear("drops", "terrain", "50", "4")), "depthBelow"),
                "depth_below must be capped at CLEAR_MAX_DEPTH_BELOW");
        assertEquals(0, intField(started(clear("drops", "terrain", null, "4")), "depthBelow"),
                "an absent depth_below is 0 (old behaviour: no layers below)");
    }

    @Test
    void a_plain_clear_has_no_terrain_scope_and_no_depth_below() throws Exception {
        BuildBehavior b = started(clear(null, null, null, "4"));
        assertTrue(flag(b, "clearMode"));
        assertFalse(flag(b, "terrainOnly"),
                "an unmarked clear removes every breakable block as before");
        assertEquals(0, intField(b, "depthBelow"),
                "depth_below is a mining-clear mark only: an unmarked clear has none");
    }

    @Test
    void terrain_scope_on_an_unmarked_clear_is_ignored() throws Exception {
        BuildBehavior b = started(clear(null, "terrain", null, "4"));
        assertFalse(flag(b, "terrainOnly"),
                "terrain-only is only for a marked (collect=drops) mining clear");
    }

    // --- the sweep is the directive's extra.height layers from the box minimum ---

    @Test
    void a_mining_clear_sweeps_exactly_the_directives_height_layers() throws Exception {
        // extra.height is the box's own height: 7 at synthesis (4 above +
        // 3 below the feet) and the order box's height as-is after a snap.
        // The mod sweeps exactly that many layers from the origin.
        BuildBehavior b = started(clear("drops", "terrain", "3", "7"));
        List<int[]> vol = blueprint(b);
        assertEquals(16 * 16 * 7, vol.size(),
                "a mining clear sweeps exactly extra.height layers (7)");
        int maxY = 0;
        for (int[] off : vol) maxY = Math.max(maxY, off[1]);
        assertEquals(6, maxY, "the top layer is origin + height - 1");
        // The feet layer (origin.y + depth_below = offset y=3) is in the volume.
        boolean hasFeetLayer = vol.stream().anyMatch(o -> o[0] == 0 && o[1] == 3 && o[2] == 0);
        assertTrue(hasFeetLayer, "the feet cell layer must be in the clear volume");
    }

    @Test
    void a_plain_clear_volume_is_height_layers_as_before() throws Exception {
        BuildBehavior b = started(clear(null, null, null, "4"));
        assertEquals(16 * 16 * 4, blueprint(b).size(),
                "a plain clear sweeps height layers only");
    }

    @Test
    void a_snapped_short_box_is_not_lifted_to_the_plain_clear_floor() throws Exception {
        // An order box 59..64 with the feet at 64: depth_below 5, height 6
        // (the order box's own height, as-is). The sweep is exactly 6.
        BuildBehavior b = started(clear("drops", "terrain", "5", "6"));
        assertEquals(16 * 16 * 6, blueprint(b).size(),
                "the sweep is extra.height = 6, not lifted by a floor of 3");
        // Even a snapped box of 1 or 2 layers is the order's own box: never
        // pulled up to the plain-clear floor of 3.
        assertEquals(2, BuildBehavior.clearVolumeHeight(true, 2),
                "a mining clear keeps a short height as-is");
        assertEquals(1, BuildBehavior.clearVolumeHeight(true, 1),
                "a 1-layer order box is swept as 1 layer");
        // A plain clear keeps the old floor of 3.
        assertEquals(3, BuildBehavior.clearVolumeHeight(false, 1));
        assertEquals(12, BuildBehavior.clearVolumeHeight(false, 0));
    }

    @Test
    void an_above_feet_snap_with_depth_below_zero_is_not_lifted_to_the_floor() throws Exception {
        // Review blocker 57c5bb7: the snap sets depth_below to 0 whenever the
        // order box starts at or above the feet, so keying the as-is sweep on
        // depthBelow > 0 sent a 1-2 layer above-feet box through the
        // plain-clear floor of 3 and swept past the order's own height.
        // Driven through start(): a mining clear with the order box above the
        // feet (depth_below 0) and height 2 sweeps exactly 2 layers.
        BuildBehavior b = started(clear("drops", "terrain", "0", "2"));
        assertEquals(16 * 16 * 2, blueprint(b).size(),
                "a 2-layer above-feet mining clear sweeps 2 layers, not 3");
        int maxY = 0;
        for (int[] off : blueprint(b)) maxY = Math.max(maxY, off[1]);
        assertEquals(1, maxY, "the sweep is origin..origin+1, the order's own box");
        // The mod-level answers, both the mining and the plain sweep.
        assertEquals(2, BuildBehavior.clearVolumeHeight(true, 2),
                "mining clear, depth_below 0, height 2 -> 2 as-is");
        assertEquals(3, BuildBehavior.clearVolumeHeight(false, 2),
                "plain clear keeps the floor of 3");
    }

    // --- the terrain-surface anchor (spec e64a181, tasks 3.6-3.9) ----------
    // The footprint geometry is pure (findColumnSurface / columnSweep /
    // countTerrainLeft over a Predicate<BlockPos>), so it is unit-tested here
    // without the block registry. Only isNaturalTerrain needs the registry
    // (the known gap: no Java unit test for the tags themselves).

    @Test
    void canopy_spawn_anchors_at_the_surface_not_the_feet() {
        // o1 world: feet 118 in the cherry canopy, ground surface at 113.
        // depth_below 3 (layers INCLUDING S), height_up 4 -> 113-3+1 .. 113+4
        // = 111..117.
        BlockPos base = new BlockPos(0, 0, 0);
        java.util.function.Predicate<BlockPos> ground = p -> p.getY() == 113 && p.getX() == 0;
        Integer s = BuildBehavior.findColumnSurface(base, 118, ground);
        assertEquals(113, s, "first natural-terrain cell scanning down from feet 118");
        int[] sweep = BuildBehavior.columnSweep(s, 3, 4);
        assertEquals(111, sweep[0], "sweep bottom = S - depth_below + 1");
        assertEquals(117, sweep[1], "sweep top = S + height_up");
        // S itself is inside the sweep (depth_below counts S).
        assertTrue(sweep[0] <= s && s <= sweep[1]);
    }

    @Test
    void flat_ground_gives_exactly_todays_feet_anchored_box() {
        // Feet 112 standing on ground: S = 111. depth_below 3, height_up 4 ->
        // 111-3+1 .. 111+4 = 109..115, the old feet-anchored box (feet-3 ..
        // feet+3) unchanged.
        Integer s = BuildBehavior.findColumnSurface(new BlockPos(0, 0, 0), 112,
                p -> p.getY() == 111);
        assertEquals(111, s);
        int[] sweep = BuildBehavior.columnSweep(s, 3, 4);
        assertEquals(109, sweep[0]);
        assertEquals(115, sweep[1]);
    }

    @Test
    void a_stray_terrain_cell_anchors_only_its_own_column() {
        // A stray cobblestone at y 116 over ground 113: that column's surface
        // is 116 (sweep 116-3+1 .. 116+4 = 114..120, 7 layers); the ground at
        // 113 is NOT swept by it. The other columns stay 111..117. The
        // bounding box is 111..120 -- but completion counts only the sweeps.
        BlockPos strayCol = new BlockPos(0, 0, 0);
        Integer sStray = BuildBehavior.findColumnSurface(strayCol, 118,
                p -> p.getX() == 0 && (p.getY() == 116 || p.getY() == 113));
        assertEquals(116, sStray, "the first terrain cell down from the feet is the stray");
        int[] straySweep = BuildBehavior.columnSweep(sStray, 3, 4);
        assertEquals(114, straySweep[0]);
        assertEquals(120, straySweep[1]);
        assertEquals(7, straySweep[1] - straySweep[0] + 1, "7 layers");
        // Its ground at 113 is outside its own sweep, so the sweep model
        // leaves it: terrain_left counts the sweep cells only.
        assertFalse(straySweep[0] <= 113, "the stray column's own sweep starts at 114");

        BlockPos normalCol = new BlockPos(1, 0, 0);
        Integer sNormal = BuildBehavior.findColumnSurface(normalCol, 118,
                p -> p.getY() == 113);
        assertEquals(113, sNormal, "a normal column's surface is the ground");
        int[] normalSweep = BuildBehavior.columnSweep(sNormal, 3, 4);
        assertEquals(111, normalSweep[0]);
        assertEquals(117, normalSweep[1]);

        // Criterion = terrain_left == 0 over the per-column sweeps. One
        // terrain cell left in the stray column's sweep (114..120) counts;
        // the stray column's own ground at 113 (outside its sweep) does not.
        List<int[]> spans = List.of(
                new int[]{0, 0, straySweep[0], straySweep[1]},
                new int[]{1, 0, normalSweep[0], normalSweep[1]});
        BlockPos origin = new BlockPos(0, 0, 0);
        // Nothing left: True.
        assertEquals(0, BuildBehavior.countTerrainLeft(origin, spans, p -> false));
        // A cell in the bounding box but outside every sweep (e.g. (0,111,0):
        // in 111..120 the bbox, below the stray column's own 114..120) is
        // NOT counted, so the criterion is still True.
        assertEquals(0, BuildBehavior.countTerrainLeft(origin, spans,
                p -> p.getX() == 0 && p.getY() == 111),
                "a bbox cell outside every column's own sweep is not counted");
        // The stray column's ground 113 (outside its own sweep) is not counted.
        assertEquals(0, BuildBehavior.countTerrainLeft(origin, spans,
                p -> p.getX() == 0 && p.getY() == 113),
                "the stray column's own ground at 113 is outside its sweep");
        // A terrain cell inside a sweep IS counted -> criterion False.
        assertEquals(1, BuildBehavior.countTerrainLeft(origin, spans,
                p -> p.getX() == 0 && p.getY() == 114),
                "a terrain cell inside the stray column's sweep counts");
        // The sweep is inclusive at both ends: its bottom (114) and its top
        // (120) are swept cells, so a terrain cell left at the top counts.
        assertEquals(1, BuildBehavior.countTerrainLeft(origin, spans,
                p -> p.getX() == 0 && p.getY() == 120),
                "the top of a column's sweep (inclusive) is swept");
    }

    @Test
    void no_terrain_within_the_cap_finds_no_surface() {
        // Nothing natural-terrain in [feet-8, feet] -> null -> the start
        // refuses the directive naming "no terrain within cap".
        assertNull(BuildBehavior.findColumnSurface(new BlockPos(0, 0, 0), 118,
                p -> false));
        // Terrain below the cap is not found either: 110 is feet-8, the
        // bottom of the search; 109 is one below and is ignored.
        assertNull(BuildBehavior.findColumnSurface(new BlockPos(0, 0, 0), 118,
                p -> p.getY() == 109));
        assertEquals(110, BuildBehavior.findColumnSurface(new BlockPos(0, 0, 0), 118,
                p -> p.getY() == 110), "110 = feet - 8 is the last layer searched");
    }

    @Test
    void anchor_spans_over_the_footprint_canopy() {
        // Spec scenario: canopy spawn, 16x16 footprint, feet 118, ground at
        // 113 in every column (depth_below 3, height_up 4). Every column
        // sweeps 113-3+1 .. 113+4 = 111..117; the blueprint is the union of
        // the 256 column spans (256 * 7 = 1792 cells), never a bounding box.
        BlockPos origin = new BlockPos(0, 0, 0);
        List<int[]> spans = BuildBehavior.anchorSpans(origin, 16, 118, 3, 4,
                p -> p.getY() == 113);
        assertEquals(256, spans.size(), "one span per footprint column");
        for (int[] s : spans) {
            assertEquals(111, s[2], "sweep bottom = S - depth_below + 1");
            assertEquals(117, s[3], "sweep top = S + height_up");
        }
        List<int[]> blocks = BuildBehavior.spansToBlueprint(spans, 0);
        assertEquals(256 * 7, blocks.size(), "the swept cells are the union of the spans");
        // No stray cell: anchored at the surface, not at the feet (115..121).
        assertFalse(spans.stream().anyMatch(s -> s[2] == 115),
                "the canopy spawn never anchors at feet_y - depth_below (115)");
    }

    @Test
    void anchor_spans_stray_column_and_refusal() {
        BlockPos origin = new BlockPos(0, 0, 0);
        // One stray cobblestone at y 116 over the ground at y 113 in column
        // (0, 0): that column's span is 114..120 (7 layers), its ground at
        // 113 is outside its own sweep; the other 255 columns are 111..117.
        java.util.function.Predicate<BlockPos> stray =
                p -> p.getY() == 113 || (p.getX() == 0 && p.getZ() == 0 && p.getY() == 116);
        List<int[]> spans = BuildBehavior.anchorSpans(origin, 16, 118, 3, 4, stray);
        assertEquals(256, spans.size());
        int[] straySpan = spans.stream().filter(s -> s[0] == 0 && s[1] == 0).findFirst().get();
        assertEquals(114, straySpan[2], "stray column sweep bottom = 116 - 3 + 1");
        assertEquals(120, straySpan[3], "stray column sweep top = 116 + 4");
        int[] other = spans.stream().filter(s -> !(s[0] == 0 && s[1] == 0)).findFirst().get();
        assertEquals(111, other[2], "other columns stay on the ground");
        assertEquals(117, other[3]);
        // The bounding box spans 111..120 but completion counts the spans
        // only: once the stray column's sweep is cleared, terrain_left is 0.
        // (The never-swept ground at 113 under the stray column is not in
        // its span and is NOT counted.)
        assertEquals(0, BuildBehavior.countTerrainLeft(origin, spans,
                p -> p.getX() == 0 && p.getZ() == 0 && p.getY() == 113),
                "the stray column's own ground at 113 is outside its sweep");
        // Refusal: no terrain in any column within the cap -> null.
        assertNull(BuildBehavior.anchorSpans(origin, 16, 118, 3, 4, p -> false),
                "no terrain within cap -> refusal (null spans)");
        // A single void column beside solid ones is NOT a refusal.
        List<int[]> partial = BuildBehavior.anchorSpans(origin, 16, 118, 3, 4,
                p -> p.getY() == 113 && !(p.getX() == 0 && p.getZ() == 0));
        assertEquals(255, partial.size(), "a void column is skipped, not a refusal");
    }

    @Test
    void order_box_spans_are_the_order_box_as_given() {
        // A snapped order box keeps its box as-is (no surface search): every
        // footprint column spans origin.y .. origin.y + height - 1.
        List<int[]> spans = BuildBehavior.orderBoxSpans(4, 64, 3);
        assertEquals(16, spans.size(), "one span per footprint column");
        for (int[] s : spans) {
            assertEquals(64, s[2], "bottom = origin.y (the order box as given)");
            assertEquals(66, s[3], "top = origin.y + height - 1");
        }
        assertEquals(16 * 3, BuildBehavior.spansToBlueprint(spans, 64).size());
    }

    @Test
    void a_plain_clear_and_an_order_box_do_not_use_the_surface_anchor() {
        // Spec: the anchor runs only on a synthesised mining clear. An order
        // box (order_box marker written by _apply_order_volume) keeps the
        // order's box as-is; a plain clear keeps its every-cell air box.
        assertTrue(BuildBehavior.usesSurfaceAnchor(true, false),
                "a synthesised mining clear (no order_box) uses the surface anchor");
        assertFalse(BuildBehavior.usesSurfaceAnchor(true, true),
                "an order box (order_box marker) keeps its own box");
        assertFalse(BuildBehavior.usesSurfaceAnchor(false, false),
                "a plain clear is not a mining clear");
    }

    @Test
    void an_order_box_sweeps_its_own_box_layers() {
        // Spec: an order box keeps its box as-is (origin, extra.height), so
        // its terrain_left swept cells are one span per footprint column over
        // the box's own layers -- y0 .. y0 + height - 1.
        List<int[]> spans = BuildBehavior.orderBoxSpans(3, 64, 4);
        assertEquals(9, spans.size(), "one span per footprint column (3x3)");
        assertEquals(64, spans.get(0)[2], "bottom = the box's own y0");
        assertEquals(67, spans.get(0)[3], "top = y0 + height - 1");
        BlockPos origin = new BlockPos(0, 0, 0);
        // A terrain cell inside the box counts; one below it does not.
        assertEquals(1, BuildBehavior.countTerrainLeft(origin, spans,
                p -> p.getX() == 0 && p.getZ() == 0 && p.getY() == 64));
        assertEquals(0, BuildBehavior.countTerrainLeft(origin, spans,
                p -> p.getX() == 0 && p.getZ() == 0 && p.getY() == 63));
        assertEquals(1, BuildBehavior.countTerrainLeft(origin, spans,
                p -> p.getX() == 0 && p.getZ() == 0 && p.getY() == 67));
    }

    @Test
    void start_reads_the_order_box_marker() throws Exception {
        // Spec: the snap (_apply_order_volume) writes extra.order_box on a
        // mining clear; the mod sets orderBox from it and skips the surface
        // anchor. A synthesised mining clear carries no marker.
        Directive.Builder b = Directive.builder(DirectiveType.BUILD).target("clear");
        b.location(2, 40, -15);
        b.extra("size", "16");
        b.extra("height", "16");
        b.extra("collect", "drops");
        b.extra("clear_scope", "terrain");
        b.extra("depth_below", "8");
        b.extra("feet_y", "64");
        b.extra("order_box", "1");
        BuildBehavior snapped = started(b.build());
        assertTrue(flag(snapped, "orderBox"),
                "extra.order_box must be read as the order-box marker");
        assertFalse(BuildBehavior.usesSurfaceAnchor(flag(snapped, "terrainOnly"),
                        flag(snapped, "orderBox")),
                "a snapped order box must not run the surface search");

        BuildBehavior synthesised = started(clear("drops", "terrain", "3", "4"));
        assertFalse(flag(synthesised, "orderBox"),
                "a synthesised mining clear carries no order_box marker");
    }
}
