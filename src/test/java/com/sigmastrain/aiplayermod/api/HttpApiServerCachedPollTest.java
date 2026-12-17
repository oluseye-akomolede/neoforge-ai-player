package com.sigmastrain.aiplayermod.api;

import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpHandler;
import com.sun.net.httpserver.HttpServer;
import org.junit.jupiter.api.Test;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * The cached status routes must answer while every server-thread hop thread is
 * blocked (r18o5: 41 agent read timeouts while a long scan ran, because the
 * brain/status polls queued behind {@code boundedJoin} hops in the shared
 * four-thread pool).
 *
 * <p>Drives the production dispatch wrapper {@link HttpApiServer#dispatch}
 * through a real {@link HttpServer} on loopback: the HTTP server hands the
 * request to the dispatch thread, a cached route answers inline, and every
 * other route is handed to the four-thread hop pool where a handler can wait
 * on the server thread.
 */
class HttpApiServerCachedPollTest {

    private static int freePort() throws IOException {
        try (ServerSocket s = new ServerSocket(0)) {
            return s.getLocalPort();
        }
    }

    // ---- the pure classification -------------------------------------------------

    @Test
    void cachedRoutesAreTheStatusFamilyOnly() {
        assertTrue(HttpApiServer.isCachedRequest("GET", "/bot/Alice/status"));
        assertTrue(HttpApiServer.isCachedRequest("GET", "/bot/Alice/brain"));
        assertTrue(HttpApiServer.isCachedRequest("GET", "/bot/Alice/voxel"));
        assertTrue(HttpApiServer.isCachedRequest("GET", "/bot/Alice/entities"));
        assertTrue(HttpApiServer.isCachedRequest("GET", "/bot/Alice/blocks"));
        assertTrue(HttpApiServer.isCachedRequest("GET", "/bot/Alice"), "a bare bot path is the status action");
        assertTrue(HttpApiServer.isCachedRequest("GET", "/bots"));

        // A write is never a cached route, whatever its path.
        assertFalse(HttpApiServer.isCachedRequest("POST", "/bot/Alice/status"));
        assertFalse(HttpApiServer.isCachedRequest("POST", "/bots"));
        // Server-thread routes stay on the hop pool.
        assertFalse(HttpApiServer.isCachedRequest("GET", "/bot/Alice/scan_data"));
        assertFalse(HttpApiServer.isCachedRequest("GET", "/bot/Alice/inventory"));
        assertFalse(HttpApiServer.isCachedRequest("GET", "/bot/Alice/directive"));
        assertFalse(HttpApiServer.isCachedRequest("GET", "/server/players"));
        assertFalse(HttpApiServer.isCachedRequest("GET", "/health"));
        assertFalse(HttpApiServer.isCachedRequest("GET", "/shop"));
    }

    // ---- the dispatch path, end to end -------------------------------------------

    @Test
    void aCachedRouteAnswersWhileEveryHopThreadIsBlockedOnTheServerThread() throws Exception {
        int port = freePort();
        ExecutorService hopPool = Executors.newFixedThreadPool(4);
        HttpServer api = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 0);
        // The HTTP server only runs the dispatch wrapper (never waits on the server).
        ExecutorService dispatchPool = Executors.newFixedThreadPool(4);
        api.setExecutor(dispatchPool);

        CountDownLatch release = new CountDownLatch(1);
        CountDownLatch allBlocked = new CountDownLatch(4);
        AtomicInteger cachedRuns = new AtomicInteger();

        // A server-thread route: stands in for boundedJoin onto a held server thread.
        HttpHandler serverThreadRoute = exchange -> {
            if (exchange.getRequestURI().getPath().endsWith("/status")) {
                // A cached route answered inline (only reached if classified cached).
                cachedRuns.incrementAndGet();
                byte[] body = "{\"status\":\"ok\"}".getBytes();
                exchange.getResponseHeaders().add("Content-Type", "application/json");
                exchange.sendResponseHeaders(200, body.length);
                exchange.getResponseBody().write(body);
                exchange.close();
                return;
            }
            allBlocked.countDown();
            try {
                release.await(30, TimeUnit.SECONDS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            exchange.sendResponseHeaders(200, -1);
            exchange.close();
        };
        // The production wrapper for both routes.
        api.createContext("/bot/", exchange -> HttpApiServer.dispatch(serverThreadRoute, hopPool, exchange));
        api.start();

        HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
        try {
            // Park all four hop threads on the server-thread route.
            for (int i = 0; i < 4; i++) {
                int idx = i;
                Thread.ofVirtual().start(() -> {
                    try {
                        client.send(HttpRequest.newBuilder()
                                .uri(URI.create("http://127.0.0.1:" + port + "/bot/Alice/scan_data?i=" + idx))
                                .timeout(Duration.ofSeconds(30)).GET().build(), HttpResponse.BodyHandlers.ofString());
                    } catch (Exception ignored) {
                    }
                });
            }
            assertTrue(allBlocked.await(10, TimeUnit.SECONDS), "the four hop threads must all be blocked");

            // A cached route answers promptly -- the hop pool is full and the
            // request must not queue behind it.
            long t0 = System.nanoTime();
            HttpResponse<String> status = client.send(HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:" + port + "/bot/Alice/status"))
                    .timeout(Duration.ofSeconds(5)).GET().build(), HttpResponse.BodyHandlers.ofString());
            long ms = (System.nanoTime() - t0) / 1_000_000;
            assertEquals(200, status.statusCode());
            assertTrue(cachedRuns.get() >= 1, "the cached route handler must have run");
            assertTrue(ms < 3000, "a cached status route must answer within the agent's 5 s timeout while hops wait, took " + ms + " ms");
        } finally {
            release.countDown();
            api.stop(0);
            hopPool.shutdownNow();
            dispatchPool.shutdownNow();
        }
    }

    @Test
    void theCachedRouteIsNotHandedToTheHopPool() throws Exception {
        // Direct proof of the routing rule: a cached request's handler runs on
        // the calling (dispatch) thread, never on the hop executor.
        int port = freePort();
        ExecutorService hopPool = Executors.newFixedThreadPool(4);
        HttpServer api = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 0);
        ExecutorService dispatchPool = Executors.newFixedThreadPool(2);
        api.setExecutor(dispatchPool);
        AtomicInteger hopRuns = new AtomicInteger();
        java.util.concurrent.Executor countingHop = command -> {
            hopRuns.incrementAndGet();
            hopPool.execute(command);
        };
        HttpHandler route = exchange -> {
            byte[] body = "{\"ok\":true}".getBytes();
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        };
        // /bot/ context: status is cached, scanner is not.
        api.createContext("/bot/", exchange -> HttpApiServer.dispatch(route, countingHop, exchange));
        api.start();
        HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
        try {
            client.send(HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:" + port + "/bot/Alice/status"))
                    .timeout(Duration.ofSeconds(5)).GET().build(), HttpResponse.BodyHandlers.ofString());
            assertEquals(0, hopRuns.get(), "a cached route must not be handed to the hop pool");

            client.send(HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:" + port + "/bot/Alice/scan_data"))
                    .timeout(Duration.ofSeconds(5)).GET().build(), HttpResponse.BodyHandlers.ofString());
            assertEquals(1, hopRuns.get(), "a server-thread route is handed to the hop pool");
        } finally {
            api.stop(0);
            hopPool.shutdownNow();
            dispatchPool.shutdownNow();
        }
    }

    @Test
    void fourBlockedHopsStillTimeOutAtTheBoundAndDoNotDelayCachedRoutes() throws Exception {
        // The unchanged half of the requirement: a hop that waits on a stalled
        // server thread still ends in the 503 timeout outcome at its bound, and
        // while it waits a cached route answers.
        int port = freePort();
        ExecutorService hopPool = Executors.newFixedThreadPool(4);
        ExecutorService dispatchPool = Executors.newFixedThreadPool(4);
        HttpServer api = HttpServer.create(new InetSocketAddress("127.0.0.1", port), 0);
        api.setExecutor(dispatchPool);

        long boundMs = 300;
        // A server-thread route: waits on a future that never completes.
        HttpHandler hopRoute = exchange -> BoundedWait.await(new java.util.concurrent.CompletableFuture<>(), boundMs);
        HttpHandler bounded = new BoundedHandler(hopRoute, boundMs, new com.google.gson.Gson(), m -> { });
        HttpHandler cached = exchange -> {
            byte[] body = "{\"status\":\"ok\"}".getBytes();
            exchange.getResponseHeaders().add("Content-Type", "application/json");
            exchange.sendResponseHeaders(200, body.length);
            exchange.getResponseBody().write(body);
            exchange.close();
        };
        api.createContext("/bot/", exchange -> {
            String path = exchange.getRequestURI().getPath();
            HttpApiServer.dispatch(HttpApiServer.isCachedRequest(exchange.getRequestMethod(), path) ? cached : bounded,
                    hopPool, exchange);
        });
        api.start();

        HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(2)).build();
        try {
            java.util.List<java.util.concurrent.CompletableFuture<Integer>> hops = new java.util.ArrayList<>();
            for (int i = 0; i < 4; i++) {
                int idx = i;
                hops.add(java.util.concurrent.CompletableFuture.supplyAsync(() -> {
                    try {
                        return client.send(HttpRequest.newBuilder()
                                .uri(URI.create("http://127.0.0.1:" + port + "/bot/Alice/scan_data?i=" + idx))
                                .timeout(Duration.ofSeconds(10)).GET().build(), HttpResponse.BodyHandlers.ofString()).statusCode();
                    } catch (Exception e) {
                        return -1;
                    }
                }));
            }
            // While the four hops wait, a cached route answers.
            long t0 = System.nanoTime();
            HttpResponse<String> status = client.send(HttpRequest.newBuilder()
                    .uri(URI.create("http://127.0.0.1:" + port + "/bot/Alice/status"))
                    .timeout(Duration.ofSeconds(3)).GET().build(), HttpResponse.BodyHandlers.ofString());
            long ms = (System.nanoTime() - t0) / 1_000_000;
            assertEquals(200, status.statusCode());
            assertTrue(ms < 2000, "cached route delayed behind awaiting hops: " + ms + " ms");
            // All four blocked handlers end in the 503 timeout outcome at the bound.
            for (var f : hops) {
                assertEquals(503, f.get(5, TimeUnit.SECONDS).intValue(), "a blocked hop must end in 503 at its bound");
            }
        } finally {
            api.stop(0);
            hopPool.shutdownNow();
            dispatchPool.shutdownNow();
        }
    }

    @Test
    void noCachedRouteCaseHopsToTheServerThread() throws Exception {
        // The classification alone is not enough: the handler the cached route
        // reaches must not call server.execute() or boundedJoin(). Read the
        // source of each cached case body and assert neither appears.
        java.nio.file.Path src = java.nio.file.Path.of("src/main/java/com/sigmastrain/aiplayermod/api/HttpApiServer.java");
        String text = java.nio.file.Files.readString(src);
        for (String action : List.of("status", "brain", "voxel", "entities", "blocks")) {
            int i = text.indexOf("case \"" + action + "\" ->");
            assertTrue(i >= 0, "missing case " + action);
            // The case body runs to the next `case "` (the switch arms are short).
            int next = text.indexOf("case \"", i + 1);
            String body = next > 0 ? text.substring(i, next) : text.substring(i);
            assertFalse(body.contains("server.execute"), action + " must not hop to the server thread");
            assertFalse(body.contains("boundedJoin"), action + " must not wait on the server thread");
            assertFalse(body.contains("CompletableFuture"), action + " must not await a server-thread result");
        }
    }
}
