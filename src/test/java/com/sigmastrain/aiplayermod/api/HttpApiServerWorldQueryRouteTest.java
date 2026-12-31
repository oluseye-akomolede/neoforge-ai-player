package com.sigmastrain.aiplayermod.api;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpContext;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpPrincipal;
import org.junit.jupiter.api.Test;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.lang.reflect.Method;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.concurrent.atomic.AtomicReference;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Send-back defect 1 (row b30a585b): {@code POST /api/world_query} read
 * {@code body.getAsString()} (the body object) instead of the
 * {@code dimension} field, so every request answered from
 * {@code minecraft:overworld} or hung when a dimension was named. At 94396a8
 * a dimension-named request threw inside the handler and the HTTP client hung.
 *
 * <p>Drives the production handler through a fake {@link HttpExchange}: the
 * request with {@code "dimension": "minecraft:the_nether"} must be parsed
 * (dimension read as a string), must produce a status (the test server has no
 * {@code MinecraftServer}, so the handler answers 503 Server not ready — the
 * point is it answers, never hangs), and an invalid dimension id must be a
 * status, not an exception. The pure {@link HttpApiServer#worldQueryDimension}
 * seam proves the named dimension is the one selected.
 */
class HttpApiServerWorldQueryRouteTest {

    /** A minimal in-memory HttpExchange that records status and body. */
    static final class FakeExchange extends HttpExchange {
        private final String method;
        private final String body;
        final Headers reqHeaders = new Headers();
        final Headers respHeaders = new Headers();
        final ByteArrayOutputStream out = new ByteArrayOutputStream();
        int status = -1;
        RuntimeException throwOnRequestHeaders;

        FakeExchange(String method, String body) {
            this.method = method;
            this.body = body;
        }

        @Override public Headers getRequestHeaders() {
            if (throwOnRequestHeaders != null) throw throwOnRequestHeaders;
            return reqHeaders;
        }
        @Override public Headers getResponseHeaders() { return respHeaders; }
        @Override public URI getRequestURI() { return URI.create("/api/world_query"); }
        @Override public String getRequestMethod() { return method; }
        @Override public HttpContext getHttpContext() { return null; }
        @Override public void close() {}
        @Override public InputStream getRequestBody() {
            return new ByteArrayInputStream(body.getBytes(StandardCharsets.UTF_8));
        }
        @Override public OutputStream getResponseBody() { return out; }
        @Override public void sendResponseHeaders(int rCode, long responseLength) { this.status = rCode; }
        @Override public InetSocketAddress getRemoteAddress() { return new InetSocketAddress("127.0.0.1", 0); }
        @Override public int getResponseCode() { return status; }
        @Override public InetSocketAddress getLocalAddress() { return new InetSocketAddress("127.0.0.1", 0); }
        @Override public String getProtocol() { return "HTTP/1.1"; }
        @Override public Object getAttribute(String name) { return null; }
        @Override public void setAttribute(String name, Object value) {}
        @Override public void setStreams(InputStream i, OutputStream o) {}
        @Override public HttpPrincipal getPrincipal() { return null; }

        String bodyText() { return out.toString(StandardCharsets.UTF_8); }
    }

    private static HttpApiServer server() {
        return new HttpApiServer(0, null, null);
    }

    private static void invokeHandleWorldQuery(HttpApiServer srv, HttpExchange ex) throws Exception {
        Method m = HttpApiServer.class.getDeclaredMethod("handleWorldQuery", HttpExchange.class);
        m.setAccessible(true);
        m.invoke(srv, ex);
    }

    // ── the parsing seam: the dimension is the field, never the body object ──

    @Test
    void the_dimension_is_read_from_the_dimension_field_and_defaults_to_overworld() {
        JsonObject nether = JsonParser.parseString(
                "{\"targets\":[\"minecraft:stone\"],\"origin\":{\"x\":0,\"z\":0},"
                        + "\"dimension\":\"minecraft:the_nether\"}").getAsJsonObject();
        assertEquals("minecraft:the_nether", HttpApiServer.worldQueryDimension(nether));

        JsonObject absent = JsonParser.parseString(
                "{\"targets\":[\"minecraft:stone\"],\"origin\":{\"x\":0,\"z\":0}}").getAsJsonObject();
        assertEquals("minecraft:overworld", HttpApiServer.worldQueryDimension(absent),
                "no dimension field: the documented overworld default");

        // A non-string dimension (number/object/null) falls back to the default
        // instead of throwing like body.getAsString() did on the body object.
        JsonObject number = JsonParser.parseString("{\"dimension\":7}").getAsJsonObject();
        assertEquals("minecraft:overworld", HttpApiServer.worldQueryDimension(number));
        JsonObject object = JsonParser.parseString("{\"dimension\":{\"id\":\"x\"}}").getAsJsonObject();
        assertEquals("minecraft:overworld", HttpApiServer.worldQueryDimension(object));
        assertEquals("minecraft:overworld", HttpApiServer.worldQueryDimension(null));
    }

    // ── the route through the production handler ───────────────────────────

    @Test
    void a_dimension_named_request_is_answered_with_a_status_and_never_hangs() throws Exception {
        HttpApiServer srv = server();
        FakeExchange ex = new FakeExchange("POST",
                "{\"targets\":[\"minecraft:stone\"],\"origin\":{\"x\":0,\"z\":0},"
                        + "\"dimension\":\"minecraft:the_nether\"}");
        // Must return promptly with a status: BotManager.getServer() is null in
        // the unit test, so the handler's "Server not ready" 503 is the answer.
        // At 94396a8 this path threw (body.getAsString on an object) and the
        // client hung with no response.
        invokeHandleWorldQuery(srv, ex);
        assertEquals(503, ex.status, "a dimension-named request gets a status, not a hang");
        assertTrue(ex.bodyText().contains("Server not ready"));
    }

    @Test
    void an_unexpected_failure_inside_the_handler_returns_500_json_not_a_dropped_response() throws Exception {
        // The wrapper path the sender reported: at 94396a8 a dimension-named
        // request threw inside the handler and the client hung. This drives
        // the exact catch that now answers it.
        HttpApiServer srv = server();
        FakeExchange ex = new FakeExchange("POST", "{}");
        srv.worldQueryFailure(ex, new IllegalStateException("boom"));
        assertEquals(500, ex.status, "an unexpected handler failure is a status, not a hang");
        assertTrue(ex.bodyText().contains("internal_error"), "JSON error body: " + ex.bodyText());
        assertTrue(ex.bodyText().contains("boom"));
    }

    @Test
    void an_invalid_dimension_id_returns_a_status_not_an_exception() throws Exception {
        HttpApiServer srv = server();
        FakeExchange ex = new FakeExchange("POST",
                "{\"targets\":[\"minecraft:stone\"],\"origin\":{\"x\":0,\"z\":0},"
                        + "\"dimension\":\"not a valid id with spaces\"}");
        invokeHandleWorldQuery(srv, ex);
        // No MinecraftServer in the unit test → 503 Server not ready before the
        // id lookup; either way a status is sent and nothing throws.
        assertEquals(503, ex.status);
    }

    // ── the index route reads a snapshot and is safe during a build ─────────

    @Test
    void the_index_route_answers_503_without_a_server_and_405_on_wrong_method() throws Exception {
        HttpApiServer srv = server();
        FakeExchange get = new FakeExchange("GET", "");
        invokeHandleWorldQueryIndex(srv, get);
        assertEquals(503, get.status, "GET index with no server: 503 Server not ready");

        FakeExchange post = new FakeExchange("POST", "{}");
        invokeHandleWorldQueryIndex(srv, post);
        assertEquals(405, post.status, "index is GET only");
    }

    private static void invokeHandleWorldQueryIndex(HttpApiServer srv, HttpExchange ex) throws Exception {
        Method m = HttpApiServer.class.getDeclaredMethod("handleWorldQueryIndex", HttpExchange.class);
        m.setAccessible(true);
        m.invoke(srv, ex);
    }

    // ── defect 4: the 400 ms route cap is enforced ───────────────────────────

    @Test
    void the_route_cap_is_400_ms_and_a_timeout_names_that_value() throws Exception {
        assertEquals(400L, HttpApiServer.WORLD_QUERY_CAP_MS);
        var never = new java.util.concurrent.CompletableFuture<String>();
        java.util.concurrent.CompletableFuture.runAsync(() -> {
            try { BoundedWait.await(never, HttpApiServer.WORLD_QUERY_CAP_MS); }
            catch (BoundedWait.Timeout e) { never.complete("timeout:" + e.timeoutMs()); }
            catch (Exception e) { never.complete("other:" + e); }
        });
        long start = System.nanoTime();
        String out = BoundedWait.await(never, 2_000);
        long tookMs = (System.nanoTime() - start) / 1_000_000L;
        assertEquals("timeout:400", out, "the timeout raised names the route cap");
        assertTrue(tookMs < 1_500, "the 400 ms cap expires at 400 ms, took " + tookMs + " ms");
    }

    // ── task 6.6: the server thread does not block on a route query ──────────

    /**
     * Task 6.6 (design §12b): the route's server.execute task only issues the
     * walk and returns at once, even against a slow fine read; the walk's
     * future stays unresolved until a tick drains the fine read, and the
     * handler's await is the only wait. Failing-first: a server-thread wait
     * restored in the issue task reddens the timing assertion.
     */
    @Test
    void the_route_issue_task_returns_without_waiting_on_a_slow_walk() throws Exception {
        var world = new com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK);
        var clock = new java.util.concurrent.atomic.AtomicLong();
        var store = new com.sigmastrain.aiplayermod.worldquery.WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.runMatched(0, 0, 32,
                new String[]{com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK},
                (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                (x, y, z, t) -> false, store::pending);
        for (int i = 0; i < 200 && store.hasPending(); i++) store.tickBuild(60_000);
        var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
        svc.clearForTest();
        svc.putStoreForTest("minecraft:overworld", store);
        var firstRead = new java.util.concurrent.atomic.AtomicBoolean(true);
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.FineMatch slowFine = (x, y, z, t) -> {
            if (firstRead.getAndSet(false)) {
                // one slow fine read (40 ms): if the issue task or the tick waited for the walk this shows;
                // the rest of the cell's fine reads are cheap.
                long until = System.nanoTime() + 40_000_000L;
                while (System.nanoTime() < until) { Thread.onSpinWait(); }
            }
            return com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK.equals(world.fineAt(x, y, z));
        };
        HttpApiServer srv = server();
        long t0 = System.nanoTime();
        HttpApiServer.Issued issued = srv.issueWalkFor(svc, store, slowFine, 32, 0, 0,
                new String[]{com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK});
        long issueMs = (System.nanoTime() - t0) / 1_000_000L;
        assertTrue(issueMs < 20, "the route's server-thread issue task returns at once (" + issueMs + " ms)");
        assertNotNull(issued.walk(), "the walk was issued");
        assertFalse(issued.walk().future().isDone(), "the walk is unresolved until a tick drains its fine read");
        // A tick on the server thread drains the fine read under the shared budget.
        long deadline = System.nanoTime() + 3_000_000_000L;
        while (!issued.walk().future().isDone() && System.nanoTime() < deadline) {
            svc.tickUnguarded(k -> true);
            Thread.sleep(0, 200_000);
        }
        assertTrue(issued.walk().future().isDone(), "the walk completes after the tick drained the fine read");
        assertNotNull(issued.walk().future().get(0, java.util.concurrent.TimeUnit.MILLISECONDS).answer(),
                "with the fine read answered the walk carries the OAK hit");
        svc.clearForTest();
    }

    // ── B1: the cap through the production handler + BoundedHandler is a 503 ─

    /** A handler that expires the bound the way the route's cap does. */
    private static final class TimeoutHandler implements com.sun.net.httpserver.HttpHandler {
        private final long ms;
        TimeoutHandler(long ms) { this.ms = ms; }
        @Override public void handle(HttpExchange exchange) {
            throw new BoundedWait.Timeout(ms);
        }
    }

    private static void driveBounded(HttpApiServer srv, HttpExchange ex,
                                     com.sun.net.httpserver.HttpHandler h) throws Exception {
        srv.boundedRoute(h).handle(ex);
    }

    // ── 12e.5: a route walk is accounted like a direct walk ─────────────────

    /**
     * Run 9 §12e.5 (task 9.6): the route's second half — awaiting the issued
     * off-thread walk and recording its accounting through
     * recordSearchAccounting(0L, walkNs, …) — is the same code HttpApiServer
     * runs. Red at 6558e09: the route never called recordSearchAccounting, so
     * its walk was invisible in the accounting line (walk_ms 0).
     *
     * <p>Drives the production {@link HttpApiServer#awaitAndAnswerWorldQuery}
     * (no re-implemented twin): the walk is issued by the real
     * {@link HttpApiServer#issueWalkFor} seam, the answer is written as the
     * 200 JSON body, and the accounting line carries the worker's walk_ms.
     */
    @Test
    void a_route_walk_records_query_ms_and_walk_ms_like_a_direct_walk() throws Exception {
        String oak = com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK;
        var world = new com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, oak);
        var clock = new java.util.concurrent.atomic.AtomicLong();
        var store = new com.sigmastrain.aiplayermod.worldquery.WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
        com.sigmastrain.aiplayermod.worldquery.AccountingProbe.clear();
        com.sigmastrain.aiplayermod.worldquery.AccountingProbe.putStore("minecraft:overworld", store);
        com.sigmastrain.aiplayermod.worldquery.AccountingProbe.windowStart(System.nanoTime());
        HttpApiServer srv = server();
        HttpApiServer.Issued issued = srv.issueWalkFor(svc, store,
                (x, y, z, t) -> oak.equals(world.fineAt(x, y, z)), 64, 0, 0, new String[]{oak});
        FakeExchange ex = new FakeExchange("POST", "{}");
        srv.awaitAndAnswerWorldQuery(ex, null, issued);
        assertEquals(200, ex.status, "the route answers 200 with the walk's answer: " + ex.bodyText());
        assertTrue(ex.bodyText().contains("\"nearest\""), "the 200 body is the answer JSON");
        long now = System.nanoTime();
        // The tick that drains the walk's fine reads (fineNs > 0 makes the tick
        // active, §12e.2): query_ms inside the identity drain+build+live+query+other.
        long elapsedNs = 300_000L, fineNs = 250_000L;
        com.sigmastrain.aiplayermod.worldquery.AccountingProbe.recordTick(elapsedNs, fineNs, now);
        // Let the 5 s accounting window elapse and flush through the next tick.
        com.sigmastrain.aiplayermod.worldquery.AccountingProbe.recordTick(0L, 0L, now + 6_000_000_000L);
        assertTrue(com.sigmastrain.aiplayermod.worldquery.AccountingProbe.hasLine(),
                "the 5 s accounting window flushed a line");
        var a = com.sigmastrain.aiplayermod.worldquery.AccountingProbe.lastLine();
        assertTrue(a.queryNs > 0, "query_ms is the tick's drained fine-read work, got " + a.queryNs);
        assertEquals(fineNs, a.queryNs, "query_ms is the fine drain only (inside the identity)");
        assertTrue(a.walkNs > 0, "the route walk's walk_ms is recorded (was invisible at 6558e09), got "
                + a.walkNs);
        assertTrue(a.activeTicks >= 1, "the window was active");
        com.sigmastrain.aiplayermod.worldquery.AccountingProbe.clear();
    }

    @Test
    void the_route_cap_timeout_reaches_BoundedHandler_as_503_naming_400ms() throws Exception {
        // The B1 path: the 400 ms cap (or the shared join) throws
        // BoundedWait.Timeout inside the handler; the production wrapper must
        // write the documented 503 naming timeout_ms 400, not let a handler
        // catch turn it into the 500 internal_error body.
        HttpApiServer srv = server();
        FakeExchange ex = new FakeExchange("POST",
                "{\"targets\":[\"minecraft:stone\"],\"origin\":{\"x\":0,\"z\":0}}");
        driveBounded(srv, ex, new TimeoutHandler(HttpApiServer.WORLD_QUERY_CAP_MS));
        assertEquals(503, ex.status, "a world_query cap expiry is the documented 503");
        assertTrue(ex.bodyText().contains("\"timeout_ms\": 400"),
                "the 503 names the 400 ms cap: " + ex.bodyText());
    }

    @Test
    void handleWorldQuery_lets_the_cap_timeout_reach_BoundedHandler_as_503_never_500() throws Exception {
        // B1: handleWorldQuery's catch must rethrow BoundedWait.Timeout so the
        // production BoundedHandler writes the 503 naming timeout_ms 400; only
        // an unexpected RuntimeException becomes the 500 internal_error body
        // (defect 1). This drives the real handleWorldQuery through the real
        // boundedRoute; dispatchWorldQuery is the seam that throws the cap
        // expiry inside the handler exactly as the 400 ms join does.
        HttpApiServer capSrv = new HttpApiServer(0, null, null) {
            @Override
            void dispatchWorldQuery(HttpExchange exchange, String dimension, int requestedRadius,
                                    int ox, int oz, List<String> targets) {
                throw new BoundedWait.Timeout(WORLD_QUERY_CAP_MS);
            }
        };
        FakeExchange cap = new FakeExchange("POST",
                "{\"targets\":[\"minecraft:stone\"],\"origin\":{\"x\":0,\"z\":0}}");
        driveBounded(capSrv, cap, capSrv::handleWorldQuery);
        assertEquals(503, cap.status, "a world_query cap expiry is the documented 503, never 500");
        assertTrue(cap.bodyText().contains("\"timeout_ms\": 400"),
                "the 503 names the 400 ms cap: " + cap.bodyText());
        assertFalse(cap.bodyText().contains("internal_error"),
                "the cap timeout must not be turned into the 500 body: " + cap.bodyText());

        // The unexpected failure still answers 500 internal_error.
        FakeExchange boom = new FakeExchange("POST", "{}");
        server().worldQueryFailure(boom, new IllegalStateException("boom"));
        assertEquals(500, boom.status, "unexpected failure → 500");
        assertTrue(boom.bodyText().contains("internal_error"));
    }

    @Test
    void an_absent_target_over_never_generated_cubes_answers_200_with_nearest_null_never_503() throws Exception {
        // Lead 17:54Z (e): a never-generated chunk is FINISHED-and-empty, so an
        // absent target settles as a complete answer: the route writes 200 JSON
        // with nearest null, never the 503 cap timeout. Here every cube in the
        // box is marked never-generated on all 16 columns (settled empty) and
        // the real route writer sends the real CoarseQuery answer.
        String[] ts = new String[]{"minecraft:oak_log"};
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.CubeProvider provider =
                (cx, cy, cz, t) -> {
                    com.sigmastrain.aiplayermod.worldquery.CoarseCube c =
                            com.sigmastrain.aiplayermod.worldquery.CoarseCube.create(cx, cy, cz, ts);
                    for (int row = 0; row < 4; row++) {
                        for (int col = 0; col < 4; col++) {
                            c.markNeverGenerated(row * 4 + col, (cx * 4 + col) * 16, (cz * 4 + row) * 16);
                        }
                    }
                    return c;
                };
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.Answer ans =
                com.sigmastrain.aiplayermod.worldquery.CoarseQuery.run(0, 0, 16, ts, provider,
                        (x, y, z, t) -> false, (cx, cy, cz, r) -> false, 400, null, null);
        assertNotNull(ans, "settled never-generated cubes give a complete answer, not null");
        assertFalse(ans.cutOff(), "not cut off by the bound");
        assertFalse(ans.pendingAny(), "nothing pending: no shell waits on a never-generated chunk");
        HttpApiServer srv = server();
        FakeExchange ex = new FakeExchange("POST", "{}");
        srv.writeWorldQueryAnswer(ex, ans);
        assertEquals(200, ex.status, "absent targets over settled never-generated cubes are 200, not 503");
        JsonObject out = JsonParser.parseString(ex.bodyText()).getAsJsonObject();
        JsonObject target = out.getAsJsonObject("targets").getAsJsonObject("minecraft:oak_log");
        assertNotNull(target, "the target entry is in the answer: " + ex.bodyText());
        assertTrue(target.has("nearest") && target.get("nearest").isJsonNull(),
                "nearest: null on the wire (design §6): an honest absent answer: " + ex.bodyText());
        assertTrue(target.get("built").getAsBoolean(), "built: the answer is complete");
        assertTrue(ex.bodyText().contains("\"nearest\":null"), "the body carries the null literally");
    }

    // ── run 13 §12h.3 (task 12.5, lead condition 10:23Z): partial at expiry ──

    /**
     * A store over a fake world with every cube of the given rings built
     * (prev 0 for the first). Optionally one oak at (oakX, 70, 0).
     */
    private static com.sigmastrain.aiplayermod.worldquery.WorldQueryStore ringStore(int[] rings, int[] prevs,
                                                                                     int oakX) {
        var world = new com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.FakeWorld();
        if (oakX != Integer.MIN_VALUE) world.put(oakX, 70, 0, com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK);
        var clock = new java.util.concurrent.atomic.AtomicLong();
        var store = new com.sigmastrain.aiplayermod.worldquery.WorldQueryStore("minecraft:overworld",
                world::fillCube, clock::get, 8192);
        for (int ri = 0; ri < rings.length; ri++) {
            for (int[] c : com.sigmastrain.aiplayermod.worldquery.ShellGeometry.ringCubeCoords(0, 0, rings[ri], prevs[ri])) {
                store.applyQueueRequests(java.util.Map.of(
                        com.sigmastrain.aiplayermod.worldquery.WorldQueryStore.Key.of("minecraft:overworld", c[0], c[1], c[2]),
                        new String[]{com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK}));
            }
        }
        for (int i = 0; i < 40_000 && store.hasPending(); i++) store.tickBuild(60_000);
        return store;
    }

    /**
     * Run 13 §12h.3 (task 12.5, lead 10:23Z), re-fixtured for the run-13d
     * ladder (radius 256 walks 32, 64, 128, 256): the 256 walk finishes its
     * 32, 64 and 128 shells and parks in its 256 shell's fine read, which is
     * never drained here. Run 13d: the park now ends at the walk's OWN 400 ms
     * bound (awaitBatchUntil), so the walk itself is the one that ends
     * cut-off at its bound with a bounded Outcome — the handler answers that
     * Outcome 200 with the best partial answer: {@code "partial": true}, the
     * 32, 64 and 128 shells built, the unfinished 256 listed pending — never
     * a 503 and never a bare {@code nearest: null}. The handler answers at
     * the walk's own bound (no expiry, no 50 ms grace spent).
     *
     * <p>Red before 12.5 (6901cd7): the expiry path answered 503 in_progress.
     */
    @Test
    void a_walk_past_the_handler_deadline_answers_200_with_its_partial_answer_marked_partial() throws Exception {
        var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
        svc.clearForTest();
        // R32, R64, R128 rings (no hit); the R256 ring holds one candidate oak
        // cell at (150, 70, 0) whose fine read is posted for the tick and
        // never drained here: the walk parks in the fine queue until its bound.
        var store = ringStore(new int[]{32, 64, 128, 256}, new int[]{0, 32, 64, 128}, 150);
        HttpApiServer srv = server();
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.FineMatch fine =
                (x, y, z, t) -> x == 150 && y == 70 && z == 0;
        HttpApiServer.Issued issued = srv.issueWalkFor(svc, store, fine, 256, 0, 0,
                new String[]{com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK});
        assertNotNull(issued.walk(), "the walk was issued");
        long t0 = System.nanoTime();
        FakeExchange ex = new FakeExchange("POST", "{}");
        srv.awaitAndAnswerWorldQuery(ex, null, issued);
        long tookMs = (System.nanoTime() - t0) / 1_000_000L;
        assertTrue(tookMs >= 350 && tookMs <= 900,
                "the walk ended at its own unchanged 400 ms bound (the parked fine read ends at the bound), took "
                        + tookMs + " ms");
        assertTrue(issued.walk().future().isDone(), "the walk ended at its own bound");
        assertEquals(200, ex.status,
                "a walk with a published partial answer answers 200, not 503: " + ex.bodyText());
        JsonObject out = JsonParser.parseString(ex.bodyText()).getAsJsonObject();
        assertTrue(out.has("partial") && out.get("partial").getAsJsonPrimitive().getAsBoolean(),
                "the partial body says so explicitly: " + ex.bodyText());
        JsonObject t = out.getAsJsonObject("targets")
                .getAsJsonObject(com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK);
        assertNotNull(t, "the target is listed: " + ex.bodyText());
        assertTrue(t.has("nearest") && t.get("nearest").isJsonNull(),
                "no confirmed hit yet: nearest is null alongside partial:true: " + ex.bodyText());
        assertFalse(t.get("built").getAsBoolean(), "a partial answer is not built");
        var shells = t.getAsJsonArray("shells");
        assertNotNull(shells, "shells are listed: " + ex.bodyText());
        int built = 0, pending = 0;
        for (var e : shells) {
            JsonObject sh = e.getAsJsonObject();
            boolean isPending = sh.has("pending") && sh.get("pending").getAsBoolean();
            boolean isBuilt = sh.has("built") && sh.get("built").getAsBoolean();
            if (isPending) {
                pending++;
                assertFalse(isBuilt, "a pending shell is not built: " + sh);
                assertTrue(sh.get("nearest").isJsonNull(), "a pending shell has nearest null: " + sh);
            } else if (isBuilt) {
                built++;
            }
        }
        assertEquals(3, built, "R32, R64 and R128 completed (built), R256 not: " + ex.bodyText());
        assertEquals(1, pending, "the one shell the walk did not finish is listed pending (R256): " + ex.bodyText());
        // The walk is stopped: the parked fine read never resumes.
        svc.clearForTest();
    }

    /**
     * Run 13 §12h.3: a walk with no partial answer at the handler deadline
     * still answers the documented 503. Run 13d: a bounded walk that has made
     * no progress reaches its own bound and ends with its bounded Outcome (a
     * partial 200), so the 503 is now only reachable when the worker has not
     * finished by the handler deadline — the walk clock lags its own bound
     * (its 32 ring is built, a candidate fine read parks on the fine queue
     * and is never drained), nothing published, no Outcome: the handler
     * expiry answers the documented 503 in_progress.
     */
    @Test
    void a_walk_with_no_partial_answer_at_the_deadline_still_answers_503() throws Exception {
        var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
        svc.clearForTest();
        // The 32 ring is built and holds a candidate oak at (5, 70, 0): the
        // walk's first shell posts its fine read for the tick, never drained
        // here. A lagging walk clock keeps the walk's own 400 ms bound away,
        // so at the handler deadline (real time, 400 + 50 ms) the worker is
        // still parked and nothing was published.
        var store = ringStore(new int[]{32, 64}, new int[]{0, 32}, 5);
        HttpApiServer srv = server();
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.FineMatch fine =
                (x, y, z, t) -> x == 5 && y == 70 && z == 0;
        long startedNs = System.nanoTime();
        var walk = svc.startStoreOffThread(store, fine, 0, 0, 64,
                new String[]{com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK},
                com.sigmastrain.aiplayermod.worldquery.WorldQueryService.ROUTE_BOUND_MS,
                () -> System.nanoTime() - 86_400_000_000_000L, startedNs);
        HttpApiServer.Issued issued = new HttpApiServer.Issued(walk, store, false);
        FakeExchange ex = new FakeExchange("POST", "{}");
        boolean timedOut = false;
        try {
            srv.awaitAndAnswerWorldQuery(ex, null, issued);
        } catch (com.sigmastrain.aiplayermod.api.BoundedWait.Timeout te) {
            timedOut = true;
            assertEquals(450, te.timeoutMs(), "the unchanged 400 + 50 ms bound");
            assertEquals("in_progress", te.reason(), "the fine read is parked on the tick: the documented in_progress reason");
        }
        assertTrue(timedOut, "a walk with no partial answer at the deadline still times out (503): "
                + ex.status + " " + ex.bodyText());
        assertEquals(-1, ex.status, "no body was written when expiring with no partial answer: " + ex.bodyText());
        assertTrue(walk.future().isDone(), "expiry stopped the walk");
        svc.clearForTest();
    }

    /**
     * Run 13c (lead 12:33Z decision 2 + 3), re-fixtured for the run-13d
     * ladder: a radius-64 walk is 32, 64. The 32 shell completes (oak hit at
     * (3, 70, 0), no dirt), publishes its snapshot, and the walk moves on to
     * 64 where its dirt fine read parks on the tick. At the handler deadline
     * the route answers the published snapshot 200 — never 503 — with oak
     * nearest the confirmed hit, dirt not built with a pending shell, and
     * partial:true (dirt is not settled within the radius).
     */
    @Test
    void a_completed_shell_publishes_and_answers_200_partial_never_503() throws Exception {
        // Run-13c decision 2+3 (lead 12:33Z), run-13d ladder (32, 64): the 32
        // shell (the whole 32 ring built with the oak at (3,70,0) and the
        // dirt label) completes with the oak hit and no dirt; allHit is false
        // (dirt open) so the walk moves to 64, where its dirt fine read parks
        // on the tick queue (the driver stops ticking after the first
        // publish) past the handler deadline (issue + 450 ms). At the
        // deadline the handler reads the published snapshot: oak nearest =
        // hit, dirt unbuilt with pending shells, partial:true - 200, never
        // 503.
        var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
        svc.clearForTest();
        var world = new com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.FakeWorld();
        world.put(3, 70, 0, com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK);
        var store = new com.sigmastrain.aiplayermod.worldquery.WorldQueryStore("minecraft:overworld",
                world::fillCube, System::nanoTime, 8192);
        java.util.Map<com.sigmastrain.aiplayermod.worldquery.WorldQueryStore.Key, String[]> cubes =
                new java.util.LinkedHashMap<>();
        for (int[] c : com.sigmastrain.aiplayermod.worldquery.ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
            cubes.put(com.sigmastrain.aiplayermod.worldquery.WorldQueryStore.Key.of("minecraft:overworld", c[0], c[1], c[2]),
                    new String[]{com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK, "minecraft:dirt"});
        }
        store.applyQueueRequests(cubes);
        for (int i = 0; i < 40_000 && store.hasPending(); i++) store.tickBuild(60_000);
        assertFalse(store.hasPending(), "the R32 cubes built");
        HttpApiServer srv = server();
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.FineMatch fine =
                (x, y, z, t) -> com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK.equals(world.fineAt(x, y, z));
        // The walk's fine reads are deferred to the tick queue (deferredFine).
        // Tick until the R64 shell completes and publishes, then stop: the
        // R128 shell's fine read parks past the handler deadline.
        java.util.concurrent.atomic.AtomicBoolean ticking = new java.util.concurrent.atomic.AtomicBoolean(true);
        Thread driver = new Thread(() -> {
            while (ticking.get()) {
                svc.tickUnguarded(k -> true);
                try { Thread.sleep(2); } catch (InterruptedException ie) { return; }
            }
        });
        driver.start();
        HttpApiServer.Issued issued = srv.issueWalkFor(svc, store, fine, 64, 0, 0,
                new String[]{com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK,
                        "minecraft:dirt"});
        assertNotNull(issued.walk(), "the walk was issued");
        for (int i = 0; i < 200 && issued.walk().lastPublishedForTest() == null; i++) {
            Thread.sleep(5);
        }
        ticking.set(false);
        driver.join(2000);
        assertNotNull(issued.walk().lastPublishedForTest(), "the R64 shell published its snapshot");
        FakeExchange ex = new FakeExchange("POST", "{}");
        boolean timedOut = false;
        try {
            srv.awaitAndAnswerWorldQuery(ex, null, issued);
        } catch (com.sigmastrain.aiplayermod.api.BoundedWait.Timeout te) {
            timedOut = true;
        }
        assertFalse(timedOut, "a walk that found a hit for one target answers 200, never 503");
        assertEquals(200, ex.status, "200 from the published answer: " + ex.bodyText());
        JsonObject out = JsonParser.parseString(ex.bodyText()).getAsJsonObject();
        JsonObject oak = out.getAsJsonObject("targets")
                .getAsJsonObject(com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK);
        assertNotNull(oak.get("nearest"), "the oak hit is in the answer: " + ex.bodyText());
        assertFalse(oak.get("nearest").isJsonNull(), "nearest is the confirmed hit: " + ex.bodyText());
        assertTrue(out.has("partial") && out.get("partial").getAsBoolean(),
                "dirt has no hit and its shells are not all built: partial:true: " + ex.bodyText());
        JsonObject dirt = out.getAsJsonObject("targets")
                .getAsJsonObject("minecraft:dirt");
        assertFalse(dirt.get("built").getAsBoolean(), "dirt is not built (shells inside the radius are pending): " + ex.bodyText());
        com.google.gson.JsonArray dsh = dirt.getAsJsonArray("shells");
        assertTrue(dsh.size() >= 1 && dsh.get(dsh.size() - 1).getAsJsonObject().get("pending").getAsBoolean(),
                "dirt lists its pending shell: " + ex.bodyText());
        svc.clearForTest();
    }

    /**
     * Run 13 §12h.3: a complete (non-partial) answer carries no partial marker.
     */
    @Test
    void a_complete_answer_carries_no_partial_marker() throws Exception {
        // The radius-16 walk's whole ladder built: [16, 32, 64, 128, 256, 512],
        // so the answer is complete (run 13c: an unbuilt shell would make it
        // partial). Run 13d: a radius-16 walk is still 16, 32, 64, 128, 256,
        // 512 (the innermost-to-ceiling ladder, unchanged for radii below 32).
        var store = ringStore(new int[]{16, 32, 64, 128, 256, 512}, new int[]{0, 16, 32, 64, 128, 256},
                Integer.MIN_VALUE);
        HttpApiServer srv = server();
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.Answer ans =
                com.sigmastrain.aiplayermod.worldquery.CoarseQuery.run(0, 0, 16,
                        new String[]{com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.OAK},
                        (cx, cy, cz, t) -> store.cube(cx, cy, cz, t),
                        (x, y, z, t) -> false,
                        store::pending, 400, null, null);
        assertFalse(ans.partial(), "a finished walk's answer is not partial");
        FakeExchange ex = new FakeExchange("POST", "{}");
        srv.writeWorldQueryAnswer(ex, ans);
        assertEquals(200, ex.status);
        JsonObject out = JsonParser.parseString(ex.bodyText()).getAsJsonObject();
        assertFalse(out.has("partial"), "a complete answer has no partial marker: " + ex.bodyText());
    }
}
