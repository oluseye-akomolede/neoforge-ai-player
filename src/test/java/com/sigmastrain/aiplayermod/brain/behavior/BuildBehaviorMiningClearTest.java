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

    // --- the teleport lands at the feet cell, not the box bottom ---

    @Test
    void teleport_y_is_the_feet_cell_on_a_mining_clear() {
        // origin y = 61, depth_below 3 -> feet cell 64 (the standing surface).
        assertEquals(64, BuildBehavior.clearTeleportY(61, 3),
                "a mining clear must land at origin.y + depth_below, not the box bottom");
        assertEquals(61, BuildBehavior.clearTeleportY(61, 0),
                "a plain clear (depth_below 0) keeps the old dy teleport");
        assertEquals(61, BuildBehavior.clearTeleportY(61, -4),
                "a negative depth_below is treated as 0");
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

    // --- the sweep is height + depth_below layers from the box minimum ---

    @Test
    void the_clear_volume_sweeps_height_plus_depth_below_layers() throws Exception {
        // size 16, height 4, depth_below 3 -> 7 layers: y 0..6 from origin.
        BuildBehavior b = started(clear("drops", "terrain", "3", "4"));
        List<int[]> vol = blueprint(b);
        assertEquals(16 * 16 * 7, vol.size(),
                "a mining clear sweeps height + depth_below layers (4 + 3)");
        int maxY = 0;
        for (int[] off : vol) maxY = Math.max(maxY, off[1]);
        assertEquals(6, maxY, "the top layer is origin + depth_below + height - 1");
        // The feet cell (origin.y + depth_below) is in the volume at offset y=3.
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
    void a_snapped_box_with_a_small_remainder_does_not_overshoot() throws Exception {
        // Spec: a snapped mining clear's height is the order box's height
        // minus depth_below — it can be 0 or 1 (a box 59..64 with the feet at
        // 64: depth_below 5, height 1). The sweep must be exactly the order
        // box's 6 layers, not lifted to the plain-clear floor of 3 above the
        // feet (which would sweep 8).
        BuildBehavior b = started(clear("drops", "terrain", "5", "1"));
        assertEquals(16 * 16 * 6, blueprint(b).size(),
                "the sweep is height + depth_below = 1 + 5 = 6, not clamped up");
        // The remainder can be 0 too: box ends at the feet cell (59..64 with
        // height 6, depth_below 6 -> 0 above the feet). The aggregate is
        // still the order box's 6 layers.
        assertEquals(6, BuildBehavior.clearVolumeHeight(0, 6),
                "height 0 + depth_below 6 is the whole box, never the 12 fallback");
        assertEquals(1 + 5, BuildBehavior.clearVolumeHeight(1, 5));
        // A plain clear keeps the old floor of 3.
        assertEquals(3, BuildBehavior.clearVolumeHeight(1, 0));
        assertEquals(12, BuildBehavior.clearVolumeHeight(0, 0));
    }
}
