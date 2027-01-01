package com.sigmastrain.aiplayermod.api;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sigmastrain.aiplayermod.worldquery.QueryEngine;
import com.sigmastrain.aiplayermod.worldquery.SightJson;
import com.sigmastrain.aiplayermod.worldquery.SightQuery;
import com.sun.net.httpserver.Headers;
import com.sun.net.httpserver.HttpContext;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpPrincipal;
import org.junit.jupiter.api.Test;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.List;

import static org.junit.jupiter.api.Assertions.*;

/**
 * The {@code POST /api/sight} route contract (openspec/changes/bot-sight,
 * api-http Bot Sight Route): required origin and radius (400 otherwise),
 * radius range, top clamp, method and server gates, the 200 body shape and
 * its 8,192-byte cap, and 503 when no answer can be produced.
 */
class HttpApiServerSightRouteTest {

    static final class FakeExchange extends HttpExchange {
        private final String method;
        private final String body;
        final Headers reqHeaders = new Headers();
        final Headers respHeaders = new Headers();
        final ByteArrayOutputStream out = new ByteArrayOutputStream();
        int status = -1;

        FakeExchange(String method, String body) {
            this.method = method;
            this.body = body;
        }

        @Override public Headers getRequestHeaders() { return reqHeaders; }
        @Override public Headers getResponseHeaders() { return respHeaders; }
        @Override public URI getRequestURI() { return URI.create("/api/sight"); }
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

    private static FakeExchange post(HttpApiServer srv, String body) throws Exception {
        FakeExchange ex = new FakeExchange("POST", body);
        srv.handleSight(ex);
        return ex;
    }

    // ── input contract ───────────────────────────────────────────────────────

    @Test
    void a_missing_or_bad_radius_is_400() throws Exception {
        HttpApiServer srv = server();
        assertEquals(400, post(srv, "{\"origin\":[0,64,0]}").status, "missing radius");
        assertEquals(400, post(srv, "{\"origin\":[0,64,0],\"radius\":0}").status, "radius 0");
        assertEquals(400, post(srv, "{\"origin\":[0,64,0],\"radius\":-3}").status, "negative radius");
        assertEquals(400, post(srv, "{\"origin\":[0,64,0],\"radius\":2.5}").status, "non-integer radius");
        assertEquals(400, post(srv, "{\"origin\":[0,64,0],\"radius\":\"64\"}").status, "string radius");
    }

    @Test
    void a_missing_or_bad_origin_is_400() throws Exception {
        HttpApiServer srv = server();
        assertEquals(400, post(srv, "{\"radius\":64}").status, "missing origin");
        assertEquals(400, post(srv, "{\"origin\":{\"x\":1,\"y\":2},\"radius\":64}").status, "origin missing z");
        assertEquals(400, post(srv, "{\"origin\":[1,2],\"radius\":64}").status, "origin array of 2");
        assertEquals(400, post(srv, "{\"origin\":\"here\",\"radius\":64}").status, "origin not a point");
    }

    @Test
    void a_malformed_json_body_is_400() throws Exception {
        assertEquals(400, post(server(), "{not json").status);
        assertEquals(400, post(server(), "").status);
    }

    @Test
    void a_non_post_method_is_405() throws Exception {
        HttpApiServer srv = server();
        FakeExchange ex = new FakeExchange("GET", "");
        srv.handleSight(ex);
        assertEquals(405, ex.status);
    }

    @Test
    void sight_origin_accepts_object_and_array() {
        assertArrayEquals(new int[]{1, 2, -3},
                HttpApiServer.sightOrigin(JsonParser.parseString("{\"origin\":{\"x\":1,\"y\":2,\"z\":-3}}").getAsJsonObject()));
        assertArrayEquals(new int[]{1, 2, -3},
                HttpApiServer.sightOrigin(JsonParser.parseString("{\"origin\":[1,2,-3]}").getAsJsonObject()));
        assertNull(HttpApiServer.sightOrigin(JsonParser.parseString("{\"origin\":[1,2]}").getAsJsonObject()));
        assertNull(HttpApiServer.sightOrigin(JsonParser.parseString("{}").getAsJsonObject()));
    }

    // ── server gate ──────────────────────────────────────────────────────────

    @Test
    void without_a_server_a_valid_call_is_503_not_an_exception() throws Exception {
        // handleSight runs to dispatchSight with a well-formed body; the sight
        // server seam is null on a serverless instance -> 503 Server not ready.
        HttpApiServer srv = server();
        FakeExchange ex = post(srv, "{\"origin\":[0,64,0],\"radius\":64}");
        assertEquals(503, ex.status, "no server: 503, never a dropped response");
    }

    @Test
    void a_radius_above_128_is_clamped_and_reported() {
        assertTrue(SightQuery.radiusClamped(512));
        assertFalse(SightQuery.radiusClamped(128));
        assertEquals(128, SightQuery.clampRadius(512));
        assertEquals(64, SightQuery.clampRadius(64));
        assertEquals(1, SightQuery.clampRadius(1));
    }

    // ── 200 body shape ───────────────────────────────────────────────────────

    private static SightQuery.Answer answer(boolean partial, boolean clamped, List<SightQuery.Kind> kinds) {
        return new SightQuery.Answer(kinds, partial, clamped, 64, 0, 64, 0, 12L, 0);
    }

    @Test
    void a_complete_answer_body_carries_kinds_nearest_count_and_no_partial_marker() {
        var ans = answer(false, false, List.of(
                new SightQuery.Kind("minecraft:stone", 1, 64, 0, 1.0, 120)));
        JsonObject out = SightJson.answer(ans);
        assertFalse(out.has("partial"), "a complete answer carries no partial marker");
        assertFalse(out.has("radius_clamped"));
        var k = out.getAsJsonArray("kinds").get(0).getAsJsonObject();
        assertEquals("minecraft:stone", k.get("kind").getAsString());
        assertEquals(120, k.get("count").getAsInt());
        var n = k.getAsJsonObject("nearest");
        assertEquals(1, n.get("x").getAsInt());
        assertEquals(1.0, n.get("dist").getAsDouble(), 1e-9);
        assertTrue(out.has("ms"));
        assertTrue(out.getAsJsonObject("ring").has("unloaded"));
    }

    @Test
    void a_partial_or_clamped_answer_says_so() {
        var ans = answer(true, true, List.of(
                new SightQuery.Kind("minecraft:dirt", 0, 62, 0, 2.0, 3)));
        JsonObject out = SightJson.answer(ans);
        assertTrue(out.get("partial").getAsBoolean());
        assertTrue(out.get("radius_clamped").getAsBoolean());
    }

    @Test
    void the_200_writer_sends_compact_json_under_the_cap() throws Exception {
        HttpApiServer srv = server();
        var ans = answer(false, false, List.of(
                new SightQuery.Kind("minecraft:stone", 1, 64, 0, 1.0, 120),
                new SightQuery.Kind("minecraft:dirt", 0, 62, 0, 2.0, 35)));
        FakeExchange ex = new FakeExchange("POST", "");
        srv.writeSightAnswer(ex, ans);
        assertEquals(200, ex.status);
        assertTrue(ex.respHeaders.getFirst("Content-Type").startsWith("application/json"));
        byte[] body = ex.out.toByteArray();
        assertTrue(body.length <= SightJson.MAX_BODY, "a valid answer fits 8,192 bytes");
        JsonObject parsed = JsonParser.parseString(new String(body, StandardCharsets.UTF_8)).getAsJsonObject();
        assertEquals(2, parsed.getAsJsonArray("kinds").size());
        assertFalse(parsed.has("partial"));
    }

    @Test
    void the_body_cap_is_8192_bytes() {
        assertEquals(8_192, SightJson.MAX_BODY);
    }

    // ── handler debug trace (run-1 measurement send-back A) ──────────────────

    @Test
    void the_sight_trace_line_names_the_outcome_path_wait_and_end() throws Exception {
        QueryEngine.FineReadQueue q = new QueryEngine.FineReadQueue();
        var fw = new com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.FakeWorld();
        fw.put(0, 70, 0, "minecraft:stone");
        var wstore = new com.sigmastrain.aiplayermod.worldquery.WorldQueryStore(
                "minecraft:overworld", fw::fillCube, System::nanoTime, 8192);
        // Build the 32 ring with stone under the origin.
        var req = new java.util.LinkedHashMap<com.sigmastrain.aiplayermod.worldquery.WorldQueryStore.Key, String[]>();
        for (int[] c : com.sigmastrain.aiplayermod.worldquery.ShellGeometry.ringCubeCoords(0, 0, 32, 0)) {
            req.put(com.sigmastrain.aiplayermod.worldquery.WorldQueryStore.Key.of("minecraft:overworld", c[0], c[1], c[2]),
                    new String[]{"minecraft:stone"});
        }
        wstore.applyQueueRequests(req);
        while (wstore.hasPending()) wstore.tickBuild(200_000);
        // A parked batch: the walk ends at its own 300 ms bound with a partial.
        SightQuery.SightWalk walk = SightQuery.start(wstore, q, fw::fineAt, 0, 70, 0, 32, 8,
                300, System::nanoTime, System.nanoTime());
        SightQuery.Answer out = walk.future().get(3, java.util.concurrent.TimeUnit.SECONDS);
        assertEquals(0, q.depth(), "the parked batch was withdrawn");
        String line = HttpApiServer.sightTraceLine("answer", walk, out, walk.trace(), "waited_ms=300");
        assertTrue(line.startsWith("bot_sight trace=1 outcome=answer origin=(0,70,0) radius=32 "), line);
        assertTrue(line.contains("path=partial-at-nearest "), line);
        assertTrue(line.contains("walk=partial "), line);
        assertTrue(line.contains("wait=bound "), line);
        assertTrue(line.contains("end=[ms="), "the end text carries the walk's numbers: " + line);
        assertTrue(line.contains("kinds=" + out.kinds().size() + " "), line);
        assertTrue(line.contains("unloaded=0 partial=true "), line);
        assertTrue(line.contains("waited_ms=300"), line);
        assertFalse(line.contains("kinds=?"), "kinds comes from the answer: " + line);
    }

    @Test
    void the_sight_trace_line_falls_back_to_the_end_text_when_no_answer_arrived() {
        // The timeout path has no answer: kinds and ms come from the walk's
        // last trace text, and a walk's request shape still shows.
        QueryEngine.FineReadQueue q = new QueryEngine.FineReadQueue();
        var fw = new com.sigmastrain.aiplayermod.worldquery.WorldQueryCoreTest.FakeWorld();
        var wstore = new com.sigmastrain.aiplayermod.worldquery.WorldQueryStore(
                "minecraft:overworld", fw::fillCube, System::nanoTime, 8192);
        SightQuery.SightWalk walk = SightQuery.start(wstore, q, fw::fineAt, 5, 64, -3, 128, 8,
                10, System::nanoTime, 0L);
        try { walk.future().get(2, java.util.concurrent.TimeUnit.SECONDS); } catch (Exception ignored) {}
        java.util.Map<String, Object> keys = java.util.Map.of(
                SightQuery.TRACE_WALK_PATH, SightQuery.PATH_PARTIAL_AT_TALLY,
                SightQuery.TRACE_END, "ms=10 radius=128 cells=0 done=0 batches=0 kinds=0 counts=0 unloaded=0 partial=true stop=none@-1 next=none");
        String line = HttpApiServer.sightTraceLine("timeout", walk, null, keys, "partial=null");
        assertTrue(line.contains("outcome=timeout origin=(5,64,-3) radius=128 path=partial-at-tally "), line);
        assertTrue(line.contains("kinds=0 counts=0 unloaded=0 partial=true "), "end-text fallback: " + line);
        assertTrue(line.contains("end=[ms=10 "), "end text echoed: " + line);
    }
}
