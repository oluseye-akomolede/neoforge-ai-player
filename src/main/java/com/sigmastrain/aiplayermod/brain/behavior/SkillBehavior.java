package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.bot.BotPlayer;
import com.sigmastrain.aiplayermod.brain.BehaviorResult;
import com.sigmastrain.aiplayermod.brain.Directive;
import com.sigmastrain.aiplayermod.brain.DirectiveType;
import com.sigmastrain.aiplayermod.brain.ProgressReport;
import com.sigmastrain.aiplayermod.brain.skill.SkillCondition;
import com.sigmastrain.aiplayermod.brain.skill.SkillNode;
import com.sigmastrain.aiplayermod.brain.skill.SkillParams;
import com.sigmastrain.aiplayermod.brain.skill.SkillRegistry;
import com.sigmastrain.aiplayermod.brain.skill.SkillSpec;
import com.sigmastrain.aiplayermod.brain.skill.SkillValidator;

import java.util.ArrayDeque;
import java.util.Deque;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * The meta-behavior that runs a declarative skill (Decision 2 of the v10
 * design). A skill is a tree of {@link SkillNode}s over ordinary directives;
 * this class is a small tick-budgeted interpreter that walks the tree and
 * drives one child {@link Behavior} at a time — the same {@code BehaviorFactory}
 * the brain uses for a single directive.
 *
 * Execution model: a stack of composite frames (sequence / fallback / loop);
 * {@code if} and skill-ref nodes are transparent. A directive leaf starts a
 * child behavior; each tick drives that child until it settles, then the result
 * is propagated up the frame stack. Termination is guaranteed because every
 * loop carries {@code max_iterations}, self-references are rejected at
 * validation, and two runtime backstops (a synchronous skill-ref depth cap and
 * a total leaf-execution budget) bound pathological specs.
 */
public class SkillBehavior implements Behavior {

    private static final int MAX_SKILL_DEPTH = 32;      // nested synchronous skill-ref recursion
    private static final int MAX_LEAF_EXECUTIONS = 500; // total directive leaves per skill run

    private final ProgressReport progress = new ProgressReport();

    private final java.util.function.Function<DirectiveType, Behavior> behaviorFactory;

    private BotPlayer bot;
    private Directive directive;
    private SkillSpec spec;
    private Map<String, String> params = Map.of();

    private final Deque<Frame> stack = new ArrayDeque<>();
    private Behavior child;

    /** Test seam: whether a child handle is still held. */
    boolean hasChildForTest() { return child != null; }

    private SkillNode leafNode;
    private int skillDepth;
    private int leavesExecuted;

    private boolean finished;
    private BehaviorResult terminal = BehaviorResult.FAILED;

    public SkillBehavior() {
        this(BehaviorFactory::create);
    }

    /** Test seam: inject stub child behaviors so the interpreter runs headless. */
    SkillBehavior(java.util.function.Function<DirectiveType, Behavior> behaviorFactory) {
        this.behaviorFactory = behaviorFactory;
    }

    private enum EnterResult { STARTED, EMPTY_SUCCESS, FAILED }

    private static final class Frame {
        final SkillNode node;
        int index;       // next child index (sequence / fallback)
        int iterations;  // loop iterations completed
        Frame(SkillNode node) { this.node = node; }
    }

    @Override
    public void start(BotPlayer bot, Directive directive) {
        this.bot = bot;
        this.directive = directive;
        this.progress.reset();
        this.stack.clear();
        this.child = null;
        this.leafNode = null;
        this.skillDepth = 0;
        this.leavesExecuted = 0;
        this.finished = false;

        String skillId = directive.getTarget();
        this.params = directive.getExtra() == null ? Map.of()
                : new LinkedHashMap<>(directive.getExtra());
        this.spec = resolveSpec(skillId);
        if (spec == null) {
            return; // resolveSpec already recorded the failure reason
        }

        progress.setPhase("skill:" + skillId);
        progress.logEvent("skill: " + skillId);
        EnterResult r = enterNode(spec.root);
        if (r == EnterResult.EMPTY_SUCCESS) finish(true);
        else if (r == EnterResult.FAILED) { /* reason already set */ }
        // STARTED → child behavior is running; wait for tick()
    }

    /** Resolve the skill to run: an inline {@code extra.spec} (validated, and
     *  optionally registered when {@code extra.register} is truthy) takes
     *  precedence over a registry lookup by {@code skillId}. Returns null after
     *  calling {@link #fail} on any rejection. */
    private SkillSpec resolveSpec(String skillId) {
        String inline = params.get("spec");
        if (inline == null || inline.isBlank()) {
            return SkillRegistry.get(skillId);
        }
        SkillSpec s;
        try {
            s = SkillSpec.parse(inline);
        } catch (RuntimeException e) {
            fail("inline spec unparsable: " + e.getMessage());
            return null;
        }
        List<String> errors = SkillValidator.validate(s, SkillRegistry::get);
        if (!errors.isEmpty()) {
            fail("inline spec rejected: " + String.join("; ", errors));
            return null;
        }
        if (isTruthy(params.get("register"))) {
            // Generated key: a proposed spec can never clobber a curated seed.
            String id = s.id;
            if (SkillRegistry.has(id)) {
                id = "gen~" + s.id + "~" + Integer.toHexString(inline.hashCode());
            }
            String err = SkillRegistry.register(id, s);
            if (err != null) {
                fail(err);
                return null;
            }
            progress.logEvent("skill: registered " + id);
        }
        return s;
    }

    private static boolean isTruthy(String v) {
        return v != null && ("true".equalsIgnoreCase(v.trim()) || "1".equals(v.trim()));
    }

    @Override
    public BehaviorResult tick(BotPlayer bot) {
        if (finished) return terminal;
        if (child == null) {
            // A skill whose root resolved synchronously in start() is finished;
            // anything else mid-run always has a child. Guard defensively.
            finish(false);
            return terminal;
        }

        BehaviorResult r;
        try {
            r = child.tick(bot);
        } catch (RuntimeException e) {
            // A child that throws leaves no failure reason of its own. Record the
            // message as the reason so the operator sees the cause, not "skill failed".
            String msg = e.getMessage() == null ? e.getClass().getSimpleName() : e.getMessage();
            // The child was still running when it threw, and nothing downstream stops
            // it (BotBrain's FAILED branch never calls stop()). Stop it here or it
            // stays running behind the idle behaviour.
            if (child != null) {
                child.stop();
                progress.logEvent("stopped child " + child.getClass().getSimpleName() + " after throw");
                // Clear it, or BotBrain.cancelDirective:59 (which has no !=idle check)
                // reaches this child a second time through activeBehavior.stop().
                child = null;
            }
            fail("child threw: " + msg);
            return terminal;
        }
        if (r == BehaviorResult.RUNNING) return BehaviorResult.RUNNING;

        boolean success = r == BehaviorResult.SUCCESS;
        if (!success) carryChildFailureReason();
        if (leafNode != null) {
            progress.logEvent(leafNode.kind() + (success ? " ✓" : " ✗"));
        }
        child.stop();
        child = null;
        leafNode = null;

        consumeResult(success);
        return finished ? terminal : BehaviorResult.RUNNING;
    }

    // ── interpreter ────────────────────────────────────────────────────────

    /** Descend to the first executable directive leaf, pushing composite frames. */
    private EnterResult enterNode(SkillNode node) {
        switch (node.type()) {
            case DIRECTIVE -> {
                return startLeaf(node) ? EnterResult.STARTED : EnterResult.FAILED;
            }
            case SEQUENCE -> {
                var kids = node.children();
                if (kids.isEmpty()) return EnterResult.EMPTY_SUCCESS;
                Frame f = new Frame(node);
                stack.push(f);
                for (int i = 0; i < kids.size(); i++) {
                    f.index = i;
                    EnterResult r = enterNode(kids.get(i));
                    if (r == EnterResult.STARTED) return EnterResult.STARTED;
                    if (r == EnterResult.FAILED) { stack.pop(); return EnterResult.FAILED; }
                    // EMPTY_SUCCESS → next child
                }
                stack.pop();
                return EnterResult.EMPTY_SUCCESS;
            }
            case FALLBACK -> {
                var kids = node.children();
                if (kids.isEmpty()) return EnterResult.EMPTY_SUCCESS;
                Frame f = new Frame(node);
                stack.push(f);
                for (int i = 0; i < kids.size(); i++) {
                    f.index = i;
                    EnterResult r = enterNode(kids.get(i));
                    if (r == EnterResult.STARTED) return EnterResult.STARTED;
                    if (r == EnterResult.EMPTY_SUCCESS) { stack.pop(); return EnterResult.EMPTY_SUCCESS; }
                    // FAILED → try next child
                }
                stack.pop();
                return EnterResult.FAILED;
            }
            case LOOP -> {
                if (node.condition() != null && !node.condition().evaluate(bot, params)) {
                    return EnterResult.EMPTY_SUCCESS; // zero iterations
                }
                Frame f = new Frame(node);
                stack.push(f);
                int iters = 0;
                while (true) {
                    EnterResult r = enterNode(node.body());
                    if (r == EnterResult.STARTED) { f.iterations = iters; return EnterResult.STARTED; }
                    if (r == EnterResult.FAILED) { stack.pop(); return EnterResult.FAILED; }
                    iters++; // body empty-succeeded → one iteration done
                    if (iters >= node.maxIterations()
                            || (node.condition() != null && !node.condition().evaluate(bot, params))) {
                        stack.pop();
                        return EnterResult.EMPTY_SUCCESS;
                    }
                }
            }
            case IF -> {
                boolean c = node.condition() != null && node.condition().evaluate(bot, params);
                SkillNode branch = c ? node.thenBranch() : node.elseBranch();
                if (branch == null) return EnterResult.EMPTY_SUCCESS;
                return enterNode(branch);
            }
            case SKILL_REF -> {
                if (skillDepth >= MAX_SKILL_DEPTH) {
                    fail("skill-ref depth exceeded (" + node.ref() + ")");
                    return EnterResult.FAILED;
                }
                SkillSpec ref = SkillRegistry.get(node.ref());
                if (ref == null) {
                    fail("unknown skill ref: " + node.ref());
                    return EnterResult.FAILED;
                }
                skillDepth++;
                progress.logEvent("skill: " + node.ref());
                EnterResult r = enterNode(ref.root);
                skillDepth--;
                return r;
            }
        }
        return EnterResult.FAILED;
    }

    /** Consume a completed leaf's result and advance the frame stack. */
    private void consumeResult(boolean success) {
        boolean s = success;
        while (child == null && !finished) {
            if (stack.isEmpty()) {
                finish(s);
                return;
            }
            Frame f = stack.peek();
            EnterResult entered = null;
            switch (f.node.type()) {
                case SEQUENCE -> {
                    if (!s) {
                        stack.pop();
                    } else {
                        f.index++;
                        if (f.index >= f.node.children().size()) stack.pop();
                        else entered = enterNode(f.node.children().get(f.index));
                    }
                }
                case FALLBACK -> {
                    if (s) {
                        stack.pop();
                    } else {
                        f.index++;
                        if (f.index >= f.node.children().size()) stack.pop();
                        else entered = enterNode(f.node.children().get(f.index));
                    }
                }
                case LOOP -> {
                    if (!s) {
                        stack.pop();
                    } else {
                        f.iterations++;
                        if (f.iterations >= f.node.maxIterations()
                                || (f.node.condition() != null && !f.node.condition().evaluate(bot, params))) {
                            stack.pop();
                        } else {
                            entered = enterNode(f.node.body());
                        }
                    }
                }
                default -> stack.pop();
            }
            if (entered == null) continue; // frame popped → propagate same s
            if (entered == EnterResult.STARTED) return; // leaf running
            s = (entered == EnterResult.EMPTY_SUCCESS); // empty subtree → propagate its result
        }
    }

    private boolean startLeaf(SkillNode node) {
        if (leavesExecuted >= MAX_LEAF_EXECUTIONS) {
            fail("skill leaf budget exceeded");
            return false;
        }
        Directive leaf;
        try {
            leaf = buildDirective(node);
        } catch (RuntimeException e) {
            fail("bad leaf directive: " + e.getMessage());
            return false;
        }
        Behavior b = behaviorFactory.apply(leaf.getType());
        leafNode = node;
        leavesExecuted++;
        progress.setPhase(node.kind().toLowerCase());
        progress.logEvent(node.kind());
        b.start(bot, leaf);
        child = b;
        return true;
    }

    private Directive buildDirective(SkillNode node) {
        DirectiveType type = DirectiveType.valueOf(node.kind());
        Directive.Builder b = Directive.builder(type);

        String target = SkillParams.substitute(node.target(), params);
        if (target != null && !target.isEmpty()) b.target(target);
        if (node.count() != null) {
            String v = SkillParams.substitute(node.count(), params);
            if (!v.isBlank()) b.count((int) Double.parseDouble(v.trim()));
        }
        if (node.radius() != null) {
            String v = SkillParams.substitute(node.radius(), params);
            if (!v.isBlank()) b.radius((int) Double.parseDouble(v.trim()));
        }
        if (node.hasLocation()) {
            double x = Double.parseDouble(SkillParams.substitute(node.x(), params).trim());
            double y = Double.parseDouble(SkillParams.substitute(node.y(), params).trim());
            double z = Double.parseDouble(SkillParams.substitute(node.z(), params).trim());
            b.location(x, y, z);
        }
        for (var e : node.extra().entrySet()) {
            b.extra(e.getKey(), SkillParams.substitute(e.getValue(), params));
        }
        return b.build();
    }

    private void finish(boolean success) {
        if (success && spec != null && spec.verify != null) {
            boolean verified = spec.verify.evaluate(bot, params);
            if (!verified) {
                progress.setFailureReason("verify failed: " + spec.verify.predicate);
                progress.setPhase("skill:verify_failed");
                finished = true;
                terminal = BehaviorResult.FAILED;
                return;
            }
        }
        finished = true;
        terminal = success ? BehaviorResult.SUCCESS : BehaviorResult.FAILED;
        progress.setPhase(success ? "skill:done" : "skill:failed");
        if (!success && progress.toMap().get("failure_reason") == null) {
            progress.setFailureReason("skill failed");
        }
    }

    private void fail(String reason) {
        progress.setFailureReason(reason);
        progress.setPhase("skill:failed");
        finished = true;
        terminal = BehaviorResult.FAILED;
    }

    // ── Behavior surface ───────────────────────────────────────────────────

    @Override
    public String describeState() {
        String base = "skill" + (spec != null ? " " + spec.id : "");
        if (finished) return base + " (done)";
        if (child != null) return base + " → " + child.describeState();
        return base;
    }

    @Override
    public ProgressReport getProgress() {
        return progress;
    }

    @Override
    public void stop() {
        stop("stop() called");
    }

    /**
     * Stop the skill, naming why. A skill stopped while its child was still
     * running otherwise looks exactly like a child that failed silently: both end
     * with no reason of their own. The record is what tells them apart.
     */
    public void stop(String why) {
        if (child != null) {
            // A child still holding a non-terminal state here was RUNNING: the
            // wrapper clears it the moment it returns anything terminal.
            logStopOfRunningChild(why);
            child.stop();
            child = null;
        }
        leafNode = null;
        finished = true;
        terminal = BehaviorResult.FAILED;
    }

    private void logStopOfRunningChild(String why) {
        String what = leafNode != null ? leafNode.kind() : "child";
        progress.logEvent("stopped running " + what + ": " + why);
        com.sigmastrain.aiplayermod.AIPlayerMod.LOGGER.warn(
                "SkillBehaviour{}: stopped running child {} - {}", spec != null ? " " + spec.id : "",
                what, why);
    }

    /** Carry a failed child's own reason up, so finish() does not substitute the generic one. */
    private void carryChildFailureReason() {
        if (child == null) return;
        Object raw = child.getProgress().toMap().get("failure_reason");
        if (raw != null && progress.toMap().get("failure_reason") == null) {
            progress.setFailureReason(raw.toString());
        }
    }
}
