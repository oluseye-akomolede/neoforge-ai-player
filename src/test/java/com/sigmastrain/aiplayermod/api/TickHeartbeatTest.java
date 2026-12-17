package com.sigmastrain.aiplayermod.api;

import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import org.junit.jupiter.api.Test;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicLong;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Unit tests for the /health tick heartbeat: the four states of the endpoint,
 * the threshold rules, and the property that the answer never waits on the
 * server thread.
 */
class TickHeartbeatTest {

    private static final long S = 1_000_000_000L; // one second in nanos

    /** A heartbeat whose clock the test controls. */
    private static final class Clock {
        final AtomicLong now = new AtomicLong(1_000_000_000_000L);
        final TickHeartbeat heartbeat = new TickHeartbeat(120, now::get);

        void advanceSeconds(long seconds) {
            now.addAndGet(seconds * S);
        }
    }

    @Test
    void freshTickInTimeIsOk() {
        Clock c = new Clock();
        c.heartbeat.recordTick();
        c.advanceSeconds(5);

        TickHeartbeat.Probe p = c.heartbeat.probe();

        assertEquals(200, p.httpStatus());
        assertEquals("ok", p.status());
        assertNull(p.reason());
        assertEquals(5L, p.ageSeconds());
    }

    @Test
    void ageBeyondThresholdIsStalled() {
        Clock c = new Clock();
        c.heartbeat.recordTick();
        c.advanceSeconds(121);

        TickHeartbeat.Probe p = c.heartbeat.probe();

        assertEquals(503, p.httpStatus());
        assertEquals("stalled", p.status());
        assertEquals(121L, p.ageSeconds());
        assertTrue(p.reason().contains("121"), "reason names the age: " + p.reason());
        assertTrue(p.reason().contains("120"), "reason names the threshold: " + p.reason());
    }

    @Test
    void ageExactlyAtThresholdIsStillOk() {
        Clock c = new Clock();
        c.heartbeat.recordTick();
        c.advanceSeconds(120);

        assertEquals(200, c.heartbeat.probe().httpStatus());
    }

    @Test
    void neverTickedInsideTheStartupBudgetIsStarting() {
        Clock c = new Clock();
        c.advanceSeconds(TickHeartbeat.STARTUP_BUDGET_SECONDS - 1);

        TickHeartbeat.Probe p = c.heartbeat.probe();

        assertEquals(200, p.httpStatus());
        assertEquals("starting", p.status());
        assertNull(p.ageSeconds());
        assertNull(p.reason());
    }

    @Test
    void neverTickedPastTheStartupBudgetFails() {
        Clock c = new Clock();
        c.advanceSeconds(TickHeartbeat.STARTUP_BUDGET_SECONDS);

        TickHeartbeat.Probe p = c.heartbeat.probe();

        assertEquals(503, p.httpStatus());
        assertEquals("stalled", p.status());
        assertEquals("never ticked", p.reason());
        assertNull(p.ageSeconds());
    }

    @Test
    void aBackwardsClockStepNeitherGoesNegativeNorFabricatesAStall() {
        Clock c = new Clock();
        c.heartbeat.recordTick();
        c.advanceSeconds(-600); // what a wall-clock step would look like

        TickHeartbeat.Probe p = c.heartbeat.probe();

        assertEquals(200, p.httpStatus());
        assertEquals(0L, p.ageSeconds());
    }

    @Test
    void aTickThatLandsClearsTheNeverTickedState() {
        Clock c = new Clock();
        c.advanceSeconds(TickHeartbeat.STARTUP_BUDGET_SECONDS); // would be "never ticked"
        c.heartbeat.recordTick();

        assertEquals(200, c.heartbeat.probe().httpStatus());
        assertEquals("ok", c.heartbeat.probe().status());
    }

    // ── threshold resolution ──

    private static int resolve(String property, String env, List<String> warnings) {
        return TickHeartbeat.resolveThresholdSeconds(property, env,
                TickHeartbeat.DEFAULT_STALL_SECONDS, warnings::add);
    }

    @Test
    void thresholdDefaultsTo120() {
        List<String> warnings = new ArrayList<>();
        assertEquals(120, resolve(null, null, warnings));
        assertEquals(120, resolve("  ", "", warnings));
        assertTrue(warnings.isEmpty(), "no warnings for an absent value");
    }

    @Test
    void thresholdComesFromPropertyOrDefaultEnvWithPropertyWinning() {
        List<String> warnings = new ArrayList<>();
        assertEquals(45, resolve("45", null, warnings));
        assertEquals(45, resolve(null, "45", warnings));
        assertEquals(60, resolve("60", "45", warnings));
        assertTrue(warnings.isEmpty());
    }

    @Test
    void invalidThresholdsFallBackWithExactlyOneWarning() {
        for (String bad : List.of("0", "-3", "abc", "1.5")) {
            List<String> warnings = new ArrayList<>();
            assertEquals(120, resolve(bad, null, warnings), "value " + bad);
            assertEquals(1, warnings.size(), "exactly one WARN for " + bad);
            assertTrue(warnings.get(0).contains(bad), "the warning names the value: " + warnings.get(0));
        }
    }

    // ── the response body and the no-hop property ──

    @Test
    void healthBodyKeepsTheOldFieldsAndAddsTheAge() {
        Map<String, Object> ok = HttpApiServer.healthBody(
                new TickHeartbeat.Probe(200, "ok", null, 7L), "aiplayermod", 3);

        assertEquals("ok", ok.get("status"));
        assertEquals("aiplayermod", ok.get("mod"));
        assertEquals(3, ok.get("bots"));
        assertEquals(7L, ok.get("tick_age_seconds"));
        assertFalse(ok.containsKey("reason"), "no reason on a healthy answer");
    }

    @Test
    void theStartingBodyKeepsAnExplicitNullAgeOnTheWire() {
        Map<String, Object> starting = HttpApiServer.healthBody(
                new TickHeartbeat.Probe(200, "starting", null, null), "aiplayermod", 0);

        // The map holding JsonNull proves nothing: only the serialised bytes reach
        // the client. Use the writer /health actually uses.
        String wire = HttpApiServer.HEALTH_GSON.toJson(starting);
        JsonObject parsed = JsonParser.parseString(wire).getAsJsonObject();

        assertTrue(parsed.has("tick_age_seconds"), "the wire body keeps the key: " + wire);
        assertTrue(parsed.get("tick_age_seconds").isJsonNull(), "and it is a JSON null: " + wire);
        assertEquals("starting", parsed.get("status").getAsString());
        assertEquals(0, parsed.get("bots").getAsInt());
    }

    @Test
    void theSharedWriterWouldDropTheNullWhichIsWhyHealthHasItsOwn() {
        // Pins the trap this endpoint hit: with the shared config the field name is
        // dropped entirely, not sent as null. If Gson ever changes this, the
        // dedicated HEALTH_GSON above is no longer needed - and this test says so.
        Map<String, Object> starting = HttpApiServer.healthBody(
                new TickHeartbeat.Probe(200, "starting", null, null), "aiplayermod", 0);

        String sharedWire = new GsonBuilder().setPrettyPrinting().create().toJson(starting);

        assertFalse(sharedWire.contains("tick_age_seconds"),
                "the shared writer still drops a null field: " + sharedWire);
    }

    @Test
    void healthBodyCarriesTheReasonOnAFailure() {
        TickHeartbeat.Probe stalled = new TickHeartbeat.Probe(503, "stalled",
                "tick age 130 s exceeds threshold 120 s", 130L);

        Map<String, Object> body = HttpApiServer.healthBody(stalled, "aiplayermod", 0);

        assertEquals("stalled", body.get("status"));
        assertEquals("tick age 130 s exceeds threshold 120 s", body.get("reason"));
    }

    @Test
    void theStalledAnswerIsComputedWithoutWaitingOnAnything() {
        // A server thread stalled for an hour must still produce an answer
        // immediately: probe() reads one volatile field and does arithmetic, and
        // is a pure function of the instant it is given.
        Clock c = new Clock();
        c.heartbeat.recordTick();
        long stalledNow = c.now.get() + 3_600 * S;

        long t0 = System.nanoTime();
        TickHeartbeat.Probe first = c.heartbeat.probe(stalledNow);
        TickHeartbeat.Probe second = c.heartbeat.probe(stalledNow);
        long elapsedMillis = (System.nanoTime() - t0) / 1_000_000L;

        assertEquals(503, first.httpStatus());
        assertEquals(first, second);
        assertTrue(elapsedMillis < 100, "two probes took " + elapsedMillis + " ms");
    }

    /**
     * The two request pools HttpApiServer owns, by declaring type and field
     * name. They are the only executor fields the API server may hold: the
     * dispatch pool runs the short wrapper and the cached (never-hopping)
     * routes, the hop pool runs routes that may wait on the server thread. The
     * allowlist is by identity, not by type, so a new executor field on
     * HttpApiServer or on any nested class it owns still fails the walk.
     */
    private static boolean isKnownRequestPool(Class<?> owner, java.lang.reflect.Field field) {
        if (owner != HttpApiServer.class) return false;
        return field.getName().equals("requestPools")
                && field.getType().getName().equals("com.sigmastrain.aiplayermod.api.HttpApiServer$RequestPools");
    }

    /** Field names on RequestPools that must be the two pools, and nothing else executor-typed. */
    private static final java.util.Set<String> KNOWN_POOL_FIELDS =
            java.util.Set.of("hopPool", "dispatchPool");

    @Test
    void theHealthPathCannotReachTheServerThreadEvenIfSomebodyTries() {
        // Permanent guard, so the no-hop property outlives the temporary stall
        // hook: nothing the health answer depends on is allowed to hold a server
        // or an executor handed in from outside. Partial by construction: it sees
        // signatures, not bodies, so a static server accessor inside a method would
        // pass it. The wire-level test above covers the other half.
        //
        // The walk follows nested types recursively (2026-12-17 review): it used
        // to scan only HttpApiServer's own declared fields, so moving an executor
        // into a nested holder made it invisible. The two request pools are in a
        // nested RequestPools holder because HttpApiServer needs two pools; they
        // are allowed by identity (isKnownRequestPool) and nothing else is.
        // The /health listener is asserted separately to own its own executor.
        for (var ctor : HttpApiServer.class.getDeclaredConstructors()) {
            for (var param : ctor.getParameterTypes()) {
                assertFalse(isServerOrExecutor(param),
                        "constructor parameter " + param.getName() + " can reach the server thread");
            }
        }
        java.util.Set<String> poolFieldsSeen = new java.util.HashSet<>();
        walkForServerOrExecutors(HttpApiServer.class, new java.util.HashSet<>(), poolFieldsSeen);
        assertEquals(KNOWN_POOL_FIELDS, poolFieldsSeen,
                "the only executor fields HttpApiServer may own are its two request pools");
        assertTrue(java.lang.reflect.Modifier.isStatic(method(HttpApiServer.class, "healthBody").getModifiers()),
                "healthBody must be a static function of its arguments");
        for (var m : TickHeartbeat.class.getDeclaredMethods()) {
            if (m.getName().equals("probe")) {
                for (var param : m.getParameterTypes()) {
                    assertFalse(isServerOrExecutor(param),
                            "probe parameter " + param.getName() + " can reach the server thread");
                }
            }
        }
        // The /health listener owns its executor and takes no executor or server
        // from outside: its constructor has only (int, HealthHandler).
        for (var ctor : HealthProbeListener.class.getDeclaredConstructors()) {
            for (var param : ctor.getParameterTypes()) {
                assertFalse(isServerOrExecutor(param),
                        "HealthProbeListener constructor parameter " + param.getName() + " can reach the server thread");
            }
        }
        boolean listenerHasOwnExecutor = false;
        for (var field : HealthProbeListener.class.getDeclaredFields()) {
            if (java.util.concurrent.Executor.class.isAssignableFrom(field.getType())) {
                listenerHasOwnExecutor = true;
            }
        }
        assertTrue(listenerHasOwnExecutor, "HealthProbeListener must own its own executor field");
    }

    /**
     * Walk {@code type} and every type it can reach through declared fields and
     * nested classes (within the API package plus the JDK executor types):
     * fail on any executor/server field that is not one of the two known
     * request pools, and record the known pool fields seen.
     */
    private static void walkForServerOrExecutors(Class<?> type, java.util.Set<Class<?>> seen,
                                                 java.util.Set<String> poolFieldsSeen) {
        if (type == null || !seen.add(type)) return;
        if (!type.getName().startsWith("com.sigmastrain.aiplayermod.api.")) return;
        for (var field : type.getDeclaredFields()) {
            Class<?> ft = field.getType();
            if (isServerOrExecutor(ft)) {
                if (isKnownRequestPool(type, field)) {
                    // Enter the holder so its own fields are checked too.
                    walkForServerOrExecutors(ft, seen, poolFieldsSeen);
                    continue;
                }
                if (type.getName().equals("com.sigmastrain.aiplayermod.api.HttpApiServer$RequestPools")) {
                    // Only the two named pool fields may be executor-typed.
                    if (KNOWN_POOL_FIELDS.contains(field.getName())) {
                        poolFieldsSeen.add(field.getName());
                    } else {
                        fail("RequestPools has an executor field that is not one of the two known pools: "
                                + field.getName());
                    }
                    continue;
                }
                fail("field " + type.getSimpleName() + "." + field.getName()
                        + " (" + ft.getName() + ") can reach the server thread");
            }
            if (ft.getName().startsWith("com.sigmastrain.aiplayermod.api.")) {
                walkForServerOrExecutors(ft, seen, poolFieldsSeen);
            }
        }
        for (var nested : type.getDeclaredClasses()) {
            walkForServerOrExecutors(nested, seen, poolFieldsSeen);
        }
    }

    private static void fail(String msg) {
        throw new AssertionError(msg);
    }

    private static boolean isServerOrExecutor(Class<?> type) {
        return type.getName().equals("net.minecraft.server.MinecraftServer")
                || java.util.concurrent.Executor.class.isAssignableFrom(type);
    }

    private static java.lang.reflect.Method method(Class<?> owner, String name) {
        for (var m : owner.getDeclaredMethods()) {
            if (m.getName().equals(name)) {
                return m;
            }
        }
        throw new AssertionError(owner.getSimpleName() + "." + name + " is gone");
    }

    // ── probe port resolution ──

    private static int resolveProbePort(String property, String env, int resolvedApiPort, List<String> warnings) {
        return TickHeartbeat.resolveProbePort(property, env, resolvedApiPort, 3101, warnings::add);
    }

    @Test
    void blankPropertyFallsBackSilently() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3101, resolveProbePort("   ", null, 3100, warnings));
        assertTrue(warnings.isEmpty(), "no warnings for a blank property");
    }

    @Test
    void blankEnvFallsBackSilently() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3101, resolveProbePort(null, "", 3100, warnings));
        assertTrue(warnings.isEmpty(), "no warnings for a blank env");
    }

    @Test
    void collidesWithResolvedApiPort() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3101, resolveProbePort("3200", null, 3200, warnings));
        assertEquals(1, warnings.size(), "exactly one warning for a collision");
        assertTrue(warnings.get(0).contains("3101"), "the warning names the fallback: " + warnings.get(0));
    }

    @Test
    void doesNotCollideWithDefaultApiPort() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3100, resolveProbePort("3100", null, 3200, warnings));
        assertTrue(warnings.isEmpty(), "3100 is legal when the API moved off it");
    }

    @Test
    void outOfRangePort() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3101, resolveProbePort("70000", null, 3100, warnings));
        assertEquals(1, warnings.size(), "exactly one warning for an out-of-range port");
    }

    @Test
    void zeroPort() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3101, resolveProbePort("0", null, 3100, warnings));
        assertEquals(1, warnings.size(), "exactly one warning for port 0");
    }

    @Test
    void unparseablePort() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3101, resolveProbePort("abc", null, 3100, warnings));
        assertEquals(1, warnings.size(), "exactly one warning for an unparseable port");
    }

    @Test
    void propertyWinsOverEnv() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3201, resolveProbePort("3201", "3202", 3100, warnings));
        assertTrue(warnings.isEmpty(), "no warnings when property is valid and wins");
    }

    @Test
    void envUsedWhenPropertyAbsent() {
        List<String> warnings = new ArrayList<>();
        assertEquals(3202, resolveProbePort(null, "3202", 3100, warnings));
        assertTrue(warnings.isEmpty(), "no warnings when env is valid and used");
    }
}
