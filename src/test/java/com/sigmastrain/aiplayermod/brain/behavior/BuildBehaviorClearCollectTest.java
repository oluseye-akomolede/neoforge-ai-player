package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.DirectiveType;
import com.sigmastrain.aiplayermod.brain.ProgressReport;
import org.junit.jupiter.api.Test;

import java.lang.reflect.Field;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Spec: "A marked clear delivers each removed block's drops" (change
 * clear-collects-drops-for-mining-order, bot-behaviors delta).
 *
 * <p>A BUILD clear with {@code extra.collect = "drops"} sets the behaviour's
 * collect mode; an unmarked clear, a clear with another collect value, and a
 * non-clear blueprint carrying collect are all left unmarked (today's
 * {@code destroyBlock(pos, false)}: no drops).
 *
 * <p>There is no server here: {@code start(null, ...)} sets the flags and the
 * blueprint and then NPEs on the null bot. That NPE is expected and caught;
 * the flags are read back reflectively, the same way the target guards are
 * tested in MineBehaviorTargetTest.
 */
class BuildBehaviorClearCollectTest {

    private static Directive clear(String collect) {
        Directive.Builder b = Directive.builder(DirectiveType.BUILD).target("clear");
        if (collect != null) b.extra("collect", collect);
        return b.build();
    }

    private static Directive shelter(String collect) {
        Directive.Builder b = Directive.builder(DirectiveType.BUILD).target("shelter");
        if (collect != null) b.extra("collect", collect);
        return b.build();
    }

    private static BuildBehavior started(Directive d) {
        BuildBehavior behavior = new BuildBehavior();
        // clearMode / collectDrops are set before bot.getPlayer() NPEs.
        assertThrows(NullPointerException.class, () -> behavior.start(null, d));
        return behavior;
    }

    private static boolean flag(BuildBehavior b, String name) throws Exception {
        Field f = BuildBehavior.class.getDeclaredField(name);
        f.setAccessible(true);
        return f.getBoolean(b);
    }

    @Test
    void a_marked_clear_sets_collect_mode() throws Exception {
        BuildBehavior b = started(clear("drops"));
        assertTrue(flag(b, "clearMode"), "clear target must enter clear mode");
        assertTrue(flag(b, "collectDrops"),
                "extra.collect=drops on a BUILD clear must turn on drop collection");
    }

    @Test
    void an_unmarked_clear_does_not_collect() throws Exception {
        BuildBehavior b = started(clear(null));
        assertTrue(flag(b, "clearMode"));
        assertFalse(flag(b, "collectDrops"),
                "an unmarked clear keeps today's no-drops behaviour");
    }

    @Test
    void a_clear_with_another_collect_value_does_not_collect() throws Exception {
        BuildBehavior b = started(clear("none"));
        assertTrue(flag(b, "clearMode"));
        assertFalse(flag(b, "collectDrops"));
    }

    @Test
    void collect_on_a_non_clear_blueprint_is_ignored() throws Exception {
        BuildBehavior b = started(shelter("drops"));
        assertFalse(flag(b, "clearMode"));
        assertFalse(flag(b, "collectDrops"),
                "collect is a clear-only mark; a shelter build never collects drops");
    }

    /**
     * Spec: "counts only delivered items in items_collected". The deliver
     * function ignores the stack, so no ItemStack (and no registry bootstrap)
     * is needed: the list holds nulls.
     */
    @Test
    void deliverDrops_counts_only_what_was_delivered() {
        ProgressReport p = new ProgressReport();
        java.util.List<net.minecraft.world.item.ItemStack> drops =
                java.util.Collections.nCopies(3, (net.minecraft.world.item.ItemStack) null);
        // First stack delivered 5, second 0 (bot could not receive it), third 3.
        int[] answers = {5, 0, 3};
        int[] i = {0};
        int total = BuildBehavior.deliverDrops(
                s -> answers[i[0]++], drops, p);
        assertEquals(8, total, "total is the sum of delivered amounts");
        assertEquals(8, p.getCounter("items_collected"),
                "items_collected counts only the delivered amounts (0 is skipped)");
    }

    /** Spec: a block that yields no drops does not fail the clear. */
    @Test
    void deliverDrops_with_nothing_delivered_counts_zero_and_does_not_fail() {
        ProgressReport p = new ProgressReport();
        int total = BuildBehavior.deliverDrops(
                s -> 0,
                java.util.Collections.nCopies(1, (net.minecraft.world.item.ItemStack) null), p);
        assertEquals(0, total);
        assertEquals(0, p.getCounter("items_collected"));
        assertFalse(p.toMap().containsKey("failure_reason"),
                "a clear whose drops never reach the bot is still cleared");
    }
}
