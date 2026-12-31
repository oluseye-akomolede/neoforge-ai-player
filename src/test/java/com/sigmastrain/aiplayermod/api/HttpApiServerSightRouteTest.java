package com.sigmastrain.aiplayermod.api;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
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
}
