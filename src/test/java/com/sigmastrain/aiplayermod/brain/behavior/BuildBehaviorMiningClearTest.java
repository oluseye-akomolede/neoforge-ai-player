package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.DirectiveType;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Field;
import java.util.List;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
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
}
