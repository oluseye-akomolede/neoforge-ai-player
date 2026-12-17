package com.sigmastrain.aiplayermod.api;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sigmastrain.aiplayermod.brain.ContainerRegistry;
import net.minecraft.core.BlockPos;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * container-registry-ids: the HTTP contract of POST /containers, driven end to
 * end through the real {@link HttpApiServer} on loopback (the api-http delta's
 * four scenarios and the two 409 paths the lead's code GO named: an id held
 * by another position, and a no-id POST that mints an id then claimed by a
 * different position).
 *
 * <p>No Minecraft server is needed: the handler only touches
 * {@link ContainerRegistry#get()} and plain JSON.
 */
class ContainerPostContractTest {

    private static final String KEY = "test-key";
    private static final String OW = "minecraft:overworld";

    private static HttpApiServer server;
    private static int port;
    private static final HttpClient client = HttpClient.newBuilder()
            .connectTimeout(Duration.ofSeconds(5)).build();

    @BeforeAll
    static void start() throws IOException {
        try (ServerSocket s = new ServerSocket(0)) {
            port = s.getLocalPort();
        }
        server = new HttpApiServer(port, KEY, new TickHeartbeat(30, System::nanoTime));
        server.start();
    }

    @AfterAll
    static void stop() {
        if (server != null) server.stop();
    }

    @BeforeEach
    void fresh() {
        ContainerRegistry r = ContainerRegistry.get();
        r.clear();
        r.resetNextIdForTest(1);
    }

    @AfterEach
    void clear() {
        ContainerRegistry.get().clear();
    }

    private static HttpResponse<String> post(String json) throws Exception {
        return client.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/containers"))
                .header("X-Api-Key", KEY)
                .header("Content-Type", "application/json")
                .timeout(Duration.ofSeconds(10))
                .POST(HttpRequest.BodyPublishers.ofString(json))
                .build(), HttpResponse.BodyHandlers.ofString());
    }

    private static HttpResponse<String> get() throws Exception {
        return client.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/containers"))
                .header("X-Api-Key", KEY)
                .timeout(Duration.ofSeconds(10)).GET().build(), HttpResponse.BodyHandlers.ofString());
    }

    private static JsonObject json(HttpResponse<String> r) {
        return JsonParser.parseString(r.body()).getAsJsonObject();
    }

    // ---- scenario: a negative or zero id is rejected (400) ----------------

    @Test
    void negative_and_zero_ids_are_rejected_with_400_and_leave_the_registry_empty() throws Exception {
        for (String body : new String[]{
                "{\"id\": -1, \"x\": 0, \"y\": 117, \"z\": 12}",
                "{\"id\": 0, \"x\": 0, \"y\": 117, \"z\": 12}"}) {
            HttpResponse<String> r = post(body);
            assertEquals(400, r.statusCode(), body + " -> " + r.body());
            assertTrue(json(r).has("error"), "400 body must carry an error: " + r.body());
        }
        assertEquals(0, ContainerRegistry.get().size(), "neither request may touch the registry");
        HttpResponse<String> list = get();
        assertEquals(200, list.statusCode());
        assertEquals(0, json(list).get("count").getAsInt(), list.body());
    }

    // ---- scenario: a repeated POST for the same position is idempotent ---

    @Test
    void repeated_post_for_the_same_position_is_idempotent_and_keeps_the_first_id() throws Exception {
        // GIVEN the registry holds the barrel at (0, 117, 12) under id 3
        ContainerRegistry r = ContainerRegistry.get();
        r.registerWithId(3, new BlockPos(0, 117, 12), OW, "sync");
        // WHEN POST with id 3, then POST without an id at the same position
        HttpResponse<String> withId = post("{\"id\": 3, \"x\": 0, \"y\": 117, \"z\": 12}");
        HttpResponse<String> noId = post("{\"x\": 0, \"y\": 117, \"z\": 12, \"dimension\": \"" + OW + "\"}");
        // THEN both 200 with id 3, one entry, size did not grow
        assertEquals(200, withId.statusCode(), withId.body());
        assertEquals(3, json(withId).get("id").getAsInt());
        assertEquals(200, noId.statusCode(), noId.body());
        assertEquals(3, json(noId).get("id").getAsInt(), "a no-id POST at an occupied position returns the existing id");
        assertEquals(1, r.size());
        assertEquals(3, r.getByPos(new BlockPos(0, 117, 12)).id());
    }

    @Test
    void repeated_post_with_a_different_id_at_an_occupied_position_keeps_the_first_id() throws Exception {
        ContainerRegistry r = ContainerRegistry.get();
        r.registerWithId(3, new BlockPos(0, 117, 12), OW, "sync");
        HttpResponse<String> r2 = post("{\"id\": 9, \"x\": 0, \"y\": 117, \"z\": 12}");
        // occupied position: first id wins, the response names the existing id
        assertEquals(200, r2.statusCode(), r2.body());
        assertEquals(3, json(r2).get("id").getAsInt(), "the existing id, not 9: " + r2.body());
        assertEquals(1, r.size());
        assertEquals(3, r.getByPos(new BlockPos(0, 117, 12)).id());
    }

    // ---- scenario: an id already held by another position (409, path 1) ---

    @Test
    void post_with_an_id_held_by_another_position_is_409_and_registry_unchanged() throws Exception {
        ContainerRegistry r = ContainerRegistry.get();
        r.registerWithId(4, new BlockPos(0, 117, 12), OW, "sync");
        HttpResponse<String> resp = post("{\"id\": 4, \"x\": 0, \"y\": 117, \"z\": 14}");
        assertEquals(409, resp.statusCode(), resp.body());
        assertTrue(json(resp).has("error"), "409 body must carry an error: " + resp.body());
        assertEquals(1, r.size(), "registry unchanged");
        assertEquals(new BlockPos(0, 117, 12), r.get(4).pos(), "id 4 is still at its first position");
        assertEquals(null, r.getByPos(new BlockPos(0, 117, 14)), "no entry created at the new position");
    }

    // ---- scenario: a POST without id at a free position mints above the synced max (409, path 2) ---

    @Test
    void no_id_post_mints_above_the_synced_max_and_the_minted_id_cannot_be_claimed_elsewhere() throws Exception {
        // GIVEN startup sync posted ids 1, 2 and 3 -> nextId is 4
        ContainerRegistry r = ContainerRegistry.get();
        r.registerWithId(1, new BlockPos(1, 117, 12), OW, "sync");
        r.registerWithId(2, new BlockPos(2, 117, 12), OW, "sync");
        r.registerWithId(3, new BlockPos(3, 117, 12), OW, "sync");
        // WHEN POST without id arrives for a free position
        HttpResponse<String> minted = post("{\"x\": 0, \"y\": 117, \"z\": 12, \"dimension\": \"" + OW + "\"}");
        assertEquals(200, minted.statusCode(), minted.body());
        int id = json(minted).get("id").getAsInt();
        assertEquals(4, id, "the mint is above the synced max");
        assertEquals(new BlockPos(0, 117, 12), r.get(4).pos());
        // AND a later POST with id 4 for a different position is 409
        HttpResponse<String> steal = post("{\"id\": 4, \"x\": 0, \"y\": 117, \"z\": 14}");
        assertEquals(409, steal.statusCode(), steal.body());
        assertEquals(new BlockPos(0, 117, 12), r.get(4).pos(), "id 4 does not move");
        assertEquals(null, r.getByPos(new BlockPos(0, 117, 14)));
    }

    // ---- same coordinates in another dimension is a different position ----

    @Test
    void post_with_an_id_held_in_another_dimension_is_409_and_the_same_position_in_that_dimension_is_free() throws Exception {
        ContainerRegistry r = ContainerRegistry.get();
        r.registerWithId(6, new BlockPos(0, 117, 12), OW, "sync");
        // id 6 at the same x/y/z in the nether: the id is held by the overworld position -> 409
        HttpResponse<String> steal = post("{\"id\": 6, \"x\": 0, \"y\": 117, \"z\": 12, \"dimension\": \"minecraft:the_nether\"}");
        assertEquals(409, steal.statusCode(), steal.body());
        assertEquals(OW, r.get(6).dimension(), "id 6 does not move dimension");
        assertEquals(1, r.size());
        // the same x/y/z in the nether with its own free id stores there
        HttpResponse<String> ok = post("{\"id\": 7, \"x\": 0, \"y\": 117, \"z\": 12, \"dimension\": \"minecraft:the_nether\"}");
        assertEquals(200, ok.statusCode(), ok.body());
        assertEquals(7, json(ok).get("id").getAsInt(), ok.body());
        assertEquals(2, r.size(), "one entry per dimension at the same coordinates");
        assertEquals(OW, r.get(6).dimension());
        assertEquals("minecraft:the_nether", r.get(7).dimension());
    }

    // ---- the loser of a race on an explicit id sees 409 -------------------

    @Test
    void two_posts_with_the_same_id_at_different_positions_one_wins_one_409() throws Exception {
        HttpResponse<String> a = post("{\"id\": 5, \"x\": 10, \"y\": 70, \"z\": 10}");
        HttpResponse<String> b = post("{\"id\": 5, \"x\": 10, \"y\": 70, \"z\": 12}");
        int ok = (a.statusCode() == 200 ? 1 : 0) + (b.statusCode() == 200 ? 1 : 0);
        int conflict = (a.statusCode() == 409 ? 1 : 0) + (b.statusCode() == 409 ? 1 : 0);
        assertEquals(1, ok, "exactly one stores id 5: " + a.statusCode() + " " + b.statusCode());
        assertEquals(1, conflict, "exactly one sees 409: " + a.statusCode() + " " + b.statusCode());
        assertEquals(1, ContainerRegistry.get().size());
        assertNotNull(ContainerRegistry.get().get(5));
    }
}
