package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.brain.BehaviorResult;
import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.DirectiveType;
import com.sigmastrain.aiplayermod.brain.ProgressReport;
import com.sigmastrain.aiplayermod.bot.BotPlayer;
import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * A skill must not collapse every ending into {@code skill failed}. A child that
 * names its own failure keeps that name; a child that throws records the throw;
 * a running child that is stopped says so, with the caller's reason.
 *
 * <p>Driven through the real interpreter with stub children, using the plan shape
 * the planner actually emitted in r3a1-4: one sequence of CONTAINER_PLACE then
 * CONTAINER_STORE, both carrying the same x/y/z. A fixture that pre-populates the
 * answer would prove nothing about that shape.
 */
class SkillFailureReasonTest {

    private static final String PLACE_STORE_SPEC =
            "{\"id\": \"gen_container_place_container_store\", \"nodes\": {\"type\": \"sequence\", "
            + "\"children\": ["
            + "{\"type\": \"directive\", \"kind\": \"CONTAINER_PLACE\", \"target\": \"minecraft:chest\", "
            + "\"x\": 1, \"y\": 118, \"z\": 0},"
            + "{\"type\": \"directive\", \"kind\": \"CONTAINER_STORE\", \"target\": \"minecraft:cobblestone\", "
            + "\"count\": 32, \"x\": 1, \"y\": 118, \"z\": 0}]}}";

    /** A child that fails on its first tick, naming why. */
    private static Behavior failingChild(String reason) {
        return new StubChild(BehaviorResult.FAILED, reason);
    }

    private static SkillBehavior skillWith(Behavior child) {
        return new SkillBehavior(type -> child);
    }

    private static SkillBehavior started(Behavior child) {
        SkillBehavior skill = skillWith(child);
        Directive d = Directive.builder(DirectiveType.SKILL)
                .target("gen_container_place_container_store")
                .extra("spec", PLACE_STORE_SPEC)
                .build();
        skill.start(null, d);
        return skill;
    }

    @Test
    void a_childs_named_failure_reaches_the_skill() {
        String named = "cannot place container at 1, 118, 0: block is minecraft:stone";

        SkillBehavior skill = started(failingChild(named));
        BehaviorResult r = skill.tick(null);

        assertEquals(BehaviorResult.FAILED, r);
        Object reason = skill.getProgress().toMap().get("failure_reason");
        assertNotNull(reason, "the skill must state a reason, not fail silently");
        assertEquals(named, reason.toString(),
                "the place child's own reason must survive the wrapper");
    }

    @Test
    void a_child_failure_is_not_replaced_by_the_generic_word() {
        SkillBehavior skill = started(failingChild("No container at 1, 118, 0"));
        skill.tick(null);

        Object reason = skill.getProgress().toMap().get("failure_reason");
        assertFalse("skill failed".equals(reason),
                "a named child failure must not collapse into 'skill failed'");
    }

    @Test
    void an_exception_from_a_child_becomes_the_reason() {
        StubChild thrower = new StubChild(null, null);
        thrower.thrown = new IllegalStateException("container_registry_pkey duplicate");

        SkillBehavior skill = started(thrower);
        BehaviorResult r = skill.tick(null);

        assertEquals(BehaviorResult.FAILED, r);
        Object reason = skill.getProgress().toMap().get("failure_reason");
        assertNotNull(reason, "a throwing child must leave a reason");
        assertTrue(reason.toString().contains("container_registry_pkey"),
                "the exception's message must be carried, not swallowed: " + reason);
        assertTrue(thrower.stopCalled,
                "a child that threw was still running and nothing downstream stops it");
        // Pin the log line: without this, a mutant removing only the logEvent
        // survives, and the evidence that we stopped a running child is gone
        // from the operator's view even though the code still stops it.
        Object events = skill.getProgress().toMap().get("recent_events");
        assertNotNull(events, "the throw must log that the child was stopped");
        assertTrue(events.toString().contains("stopped child"),
                "the log must say a running child was stopped after a throw: " + events);
        // The catch must clear the handle: BotBrain.cancelDirective:59 stops
        // activeBehavior with no idle guard, so a cancel after this throw would
        // reach the same child a second time.
        assertFalse(skill.hasChildForTest(),
                "a stopped child must be dropped, or cancelDoubleStop stops it again");
    }

    @Test
    void stopping_a_running_child_is_recorded_with_the_callers_reason() {
        StubChild runner = new StubChild(BehaviorResult.RUNNING, null);

        SkillBehavior skill = started(runner);
        skill.tick(null);                 // leaves the child RUNNING
        skill.stop("cancelDirective called");

        Object reason = skill.getProgress().toMap().get("failure_reason");
        String events = String.valueOf(skill.getProgress().toMap().get("recent_events"));
        assertTrue(events.contains("stopped running"),
                "stopping a running child must be recorded: " + events);
        assertTrue(events.contains("cancelDirective called"),
                "the record must carry the caller's reason: " + events);
        assertFalse("skill failed".equals(reason),
                "a stop is not a silent child failure");
    }

    /** Minimal stand-in for a directive behaviour; returns a fixed result. */
    private static final class StubChild implements Behavior {
        private final ProgressReport progress = new ProgressReport();
        private final BehaviorResult result;
        private final String reason;
        RuntimeException thrown;

        StubChild(BehaviorResult result, String reason) {
            this.result = result;
            this.reason = reason;
        }

        @Override
        public void start(BotPlayer bot, Directive directive) {
            if (reason != null) progress.setFailureReason(reason);
        }

        @Override
        public BehaviorResult tick(BotPlayer bot) {
            if (thrown != null) throw thrown;
            return result;
        }

        @Override
        public String describeState() { return "stub (" + result + ")"; }

        @Override
        public ProgressReport getProgress() { return progress; }

        boolean stopCalled;

        @Override
        public void stop() { stopCalled = true; }
    }
}
