package com.sigmastrain.aiplayermod.api;

import com.sigmastrain.aiplayermod.worldquery.CoarseQuery;
import com.sigmastrain.aiplayermod.worldquery.WorldQueryStore;

import java.util.List;
import java.util.concurrent.Executor;

/**
 * Run 11 test support: drives the real {@code POST /api/world_query} route
 * (boundedRoute -> handleWorldQuery -> dispatchWorldQuery -> issueWorldQuery
 * -> awaitAndAnswerWorldQuery) with a 50 ms tick-paced server-thread executor
 * in place of {@code MinecraftServer.execute}.
 *
 * <p>Two things cannot exist in a unit-test JVM without bootstrapping the game
 * (the Minecraft class initializers need the registries): a
 * {@code MinecraftServer} instance and a {@code ServerLevel}. So the driver
 * overrides exactly the two level/server seams on {@code HttpApiServer}:
 * {@link HttpApiServer#worldQueryServerExecutor} returns the tick driver's
 * executor, and {@link HttpApiServer#worldQueryInputs} returns the test's
 * store and fine match. It also overrides the dispatch step only to skip the
 * {@code worldQueryLevel} lookup (which would need a ServerLevel); the issue
 * hop ({@code issueWorldQuery}), the walk issue ({@code issueWalkFor}) and the
 * handler step ({@code awaitAndAnswerWorldQuery}, with its fire-and-forget
 * applyWalkRequests hop) are the production code.
 */
public final class WorldQueryRouteDriver {

    private WorldQueryRouteDriver() {}

    /** The response of one route call. */
    public static final class Result {
        public final int status;
        public final String body;

        Result(int status, String body) {
            this.status = status;
            this.body = body;
        }
    }

    /**
     * Send {@code POST /api/world_query} with {@code body} through the
     * production handleWorldQuery and bounded route, with {@code store} and
     * {@code fine} as the route walk's store and fine match, and
     * {@code serverThread} as the server-thread executor (the 50 ms tick
     * driver).
     */
    public static Result post(Executor serverThread, WorldQueryStore store, CoarseQuery.FineMatch fine,
                              String body) throws Exception {
        HttpApiServer srv = new HttpApiServer(0, null, null) {
            @Override
            Executor worldQueryServerExecutor(net.minecraft.server.MinecraftServer server) {
                // Production: server.execute; here: the tick driver's queue.
                return serverThread;
            }

            @Override
            WalkInputs worldQueryInputs(net.minecraft.server.level.ServerLevel level, String[] targets) {
                return new WalkInputs(store, fine);
            }

            /**
             * The production dispatchWorldQuery body minus the
             * worldQueryLevel lookup (a ServerLevel cannot be constructed in a
             * unit-test JVM). Everything from the issue hop on is production:
             * issueWorldQuery, issueWalkFor and awaitAndAnswerWorldQuery.
             */
            @Override
            void dispatchWorldQuery(com.sun.net.httpserver.HttpExchange exchange, String dimension,
                                    int requestedRadius, int ox, int oz, List<String> targets)
                    throws java.io.IOException {
                var server = worldQueryServer();
                var issued = issueWorldQuery(server, null, requestedRadius, ox, oz, targets);
                var walk = issued.walk();
                if (walk == null) {
                    throw new BoundedWait.Timeout(WORLD_QUERY_CAP_MS, issued.inProgress() ? "in_progress" : "cut_off");
                }
                awaitAndAnswerWorldQuery(exchange, server, issued);
            }
        };
        HttpApiServerWorldQueryRouteTest.FakeExchange ex =
                new HttpApiServerWorldQueryRouteTest.FakeExchange("POST", body);
        srv.boundedRoute(srv::handleWorldQuery).handle(ex);
        return new Result(ex.status, ex.bodyText());
    }
}
