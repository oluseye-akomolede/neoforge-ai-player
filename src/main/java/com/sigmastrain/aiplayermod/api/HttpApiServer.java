package com.sigmastrain.aiplayermod.api;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sigmastrain.aiplayermod.AIPlayerMod;
import com.sigmastrain.aiplayermod.actions.*;
import com.sigmastrain.aiplayermod.bot.BotManager;
import com.sigmastrain.aiplayermod.bot.BotPlayer;
import com.sigmastrain.aiplayermod.shop.BotShop;
import com.sigmastrain.aiplayermod.shop.EnchantmentRegistry;
import com.sigmastrain.aiplayermod.shop.TransmuteRegistry;
import com.sigmastrain.aiplayermod.brain.skill.SkillRegistry;
import com.sigmastrain.aiplayermod.brain.skill.SkillOutputResolver;
import com.sigmastrain.aiplayermod.brain.skill.SkillSpec;
import com.sigmastrain.aiplayermod.brain.skill.SkillValidator;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;

import java.io.*;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.*;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import com.sigmastrain.aiplayermod.telemetry.ScriptReportStore;

public class HttpApiServer {
    private final int port;
    private final String apiKey;
    private final TickHeartbeat heartbeat;
    private final Gson gson = new GsonBuilder().setPrettyPrinting().create();
    /**
     * The writer for /health only. "No tick yet" has to reach the client as a real
     * JSON null, and Gson's writer drops null fields unless serializeNulls is on.
     * The shared gson above must stay as it is: turning serializeNulls on for every
     * endpoint would add null fields across the whole API.
     */
    static final Gson HEALTH_GSON = new GsonBuilder().setPrettyPrinting().serializeNulls().create();
    private HttpServer server;

    /**
     * The routes whose handlers read cached state and never hop to the server
     * thread. They are answered on the HTTP dispatch thread itself; every other
     * route runs on the hop pool held by {@link #requestPools}, where a handler
     * may wait for the server thread up to {@link #joinTimeoutMs}. The two pools do not share threads,
     * so a stalled server thread (all four hop threads waiting) cannot delay a
     * cached route: the dispatch thread is free, and the route never calls
     * {@code server.execute()}.
     */
    private static final Set<String> CACHED_ACTIONS =
            Set.of("status", "brain", "voxel", "entities", "blocks");

    /**
     * Threads that run handlers which may wait on the server thread. This is the
     * four-thread pool the 2026-10-27 incident starved; it no longer serves the
     * cached routes.
     */
    private final RequestPools requestPools = new RequestPools();

    /**
     * The two fixed pools this server hands requests to. Threads in the hop
     * pool may wait on the server thread; threads in the dispatch pool run the
     * wrapper and the cached routes, which never do. TickHeartbeatTest's guard
     * walks nested types too and allows these two fields by identity (the only
     * executor fields HttpApiServer may own); the /health listener owns its own
     * executor and borrows neither pool.
     */
    private static final class RequestPools {
        final ExecutorService hopPool = Executors.newFixedThreadPool(4);
        final ExecutorService dispatchPool = Executors.newFixedThreadPool(4);
    }

    /**
     * Whether a request is answered from cached state without touching the
     * server thread: {@code GET /bot/{name}/status|brain|voxel|entities|blocks}
     * (a bare {@code /bot/{name}} means {@code status}) and {@code GET /bots}.
     * Pure, so it is testable without a Minecraft classpath.
     */
    static boolean isCachedRequest(String method, String path) {
        if (path == null) return false;
        if ("/bots".equals(path)) return "GET".equalsIgnoreCase(method);
        if (!"GET".equalsIgnoreCase(method)) return false;
        String[] parts = path.split("/");
        if (parts.length < 3 || !"bot".equals(parts[1])) return false;
        String action = parts.length >= 4 ? parts[3] : "status";
        return CACHED_ACTIONS.contains(action);
    }

    /**
     * How long a handler may wait for the main server thread before giving up.
     * The value and its rationale live in {@link BoundedWait}; this is the
     * default this server is constructed with.
     */
    public static final int DEFAULT_JOIN_TIMEOUT_MS = BoundedWait.DEFAULT_TIMEOUT_MS;

    private final long joinTimeoutMs;

    public HttpApiServer(int port, String apiKey, TickHeartbeat heartbeat) {
        this(port, apiKey, heartbeat, DEFAULT_JOIN_TIMEOUT_MS);
    }

    public HttpApiServer(int port, String apiKey, TickHeartbeat heartbeat, long joinTimeoutMs) {
        this.port = port;
        this.apiKey = apiKey;
        this.heartbeat = heartbeat;
        this.joinTimeoutMs = joinTimeoutMs;
    }

    /**
     * Wait for {@code future}, but not past {@link #joinTimeoutMs}. Throws
     * {@link BoundedWait.Timeout} on expiry, which {@link #registerBounded}
     * turns into the 503 the api-http spec defines.
     */
    private <T> T boundedJoin(java.util.concurrent.CompletableFuture<T> future) {
        return BoundedWait.await(future, joinTimeoutMs);
    }

    /**
     * The world_query route's hard cap (spec "The 400 ms cap is enforced"):
     * the route waits at most this long for the server thread; past it the
     * request is answered with the documented 503 (naming timeout_ms 400),
     * never a partial 200, and the caller runs its scan fallback.
     */
    static final long WORLD_QUERY_CAP_MS = 400;

    private <T> T boundedJoin(java.util.concurrent.CompletableFuture<T> future, long timeoutMs) {
        return BoundedWait.await(future, timeoutMs);
    }

    public void start() {
        try {
            server = HttpServer.create(new InetSocketAddress("0.0.0.0", port), 0);
            // The HTTP server executor only runs the short dispatch wrapper
            // below: cached routes answer inline, everything else is handed to
            // the hop pool. It never waits on the server thread.
            server.setExecutor(requestPools.dispatchPool);

            // /health is NOT registered here. It lives on its own listener
            // (HealthProbeListener) with its own executor: sharing this fixed
            // pool with routes that hop to the server thread and block is what
            // silently defeated the probe during the 2026-10-27 and 2026-10-28
            // stalls - it queued behind the very stall it was meant to report.
            registerApiRoutes(server);
            server.start();
        } catch (IOException e) {
            AIPlayerMod.LOGGER.error("Failed to start API server on port {}", port, e);
        }
    }

    /**
     * Register a handler so that a bounded-wait expiry becomes the 503 the api-http
     * spec defines, rather than a dropped connection or a 500.
     *
     * <p>The catch lives here, at the single point every route passes through, so it
     * cannot be forgotten at one of the 47 waiting call sites. An extension route
     * registered through {@link ApiExtensions} is wrapped too: it runs on the same
     * pool and is bounded by the same value.
     */
    private void registerBounded(HttpServer server, String path,
                                 com.sun.net.httpserver.HttpHandler handler) {
        final com.sun.net.httpserver.HttpHandler bounded = boundedRoute(handler);
        server.createContext(path, exchange -> dispatch(bounded, requestPools.hopPool, exchange));
    }

    /**
     * The wrapper every bounded route passes through: a handler whose
     * {@link BoundedWait.Timeout} becomes the documented 503. Package-private
     * so a test can drive a route handler through the exact production wrapper
     * and observe the status (the B1 send-back: the world_query cap gave 500
     * because the handler's own catch turned the Timeout into internal_error).
     */
    com.sun.net.httpserver.HttpHandler boundedRoute(com.sun.net.httpserver.HttpHandler handler) {
        return new BoundedHandler(handler, joinTimeoutMs, gson,
                msg -> AIPlayerMod.LOGGER.warn("{}", msg));
    }

    /**
     * Sends one request to its executor: a cached route answers inline on the
     * dispatch thread (never queued behind a server-thread hop); every other
     * route is handed to the hop pool, where a handler may wait on the server
     * thread. Package-private and static so a test can drive the exact wrapper.
     */
    static void dispatch(com.sun.net.httpserver.HttpHandler bounded,
                         java.util.concurrent.Executor hopExecutor, HttpExchange exchange) throws IOException {
        if (isCachedRequest(exchange.getRequestMethod(), exchange.getRequestURI().getPath())) {
            bounded.handle(exchange);
        } else {
            hopExecutor.execute(() -> {
                try {
                    bounded.handle(exchange);
                } catch (IOException e) {
                    AIPlayerMod.LOGGER.debug("API handler failed: {}", e.toString());
                    exchange.close();
                }
            });
        }
    }

    private void registerApiRoutes(HttpServer server) {
        registerBounded(server, "/bots", this::handleBots);
        registerBounded(server, "/bot/", this::handleBotAction);
        registerBounded(server, "/shop", this::handleShop);
        registerBounded(server, "/transmute/names", this::handleTransmuteNames);
        registerBounded(server, "/transmute", this::handleTransmute);
        registerBounded(server, "/enchantments", this::handleEnchantments);
        registerBounded(server, "/containers", this::handleContainers);
        registerBounded(server, "/telemetry/event", this::handleTelemetryEvent);
        registerBounded(server, "/telemetry/escalation", this::handleEscalation);
        registerBounded(server, "/telemetry/talk", this::handleTalk);
        registerBounded(server, "/telemetry/schemas", this::handleSchemas);
        registerBounded(server, "/telemetry/orders", this::handleOrders);
        registerBounded(server, "/telemetry/standing", this::handleStanding);
        registerBounded(server, "/server/items", this::handleServerItems);
        registerBounded(server, "/server/structures", this::handleServerStructures);
        registerBounded(server, "/server/tempad", this::handleTempadList);
        registerBounded(server, "/server/mark", this::handleMark);
        registerBounded(server, "/server/dimensions", this::handleDimensions);
        registerBounded(server, "/server/me_networks", this::handleMeNetworks);
        registerBounded(server, "/server/players", this::handlePlayers);
        registerBounded(server, "/skills", this::handleSkills);
        registerBounded(server, "/skills/resolve", this::handleSkillResolve);
        registerBounded(server, "/api/world_query", this::handleWorldQuery);
        registerBounded(server, "/api/world_query/index", this::handleWorldQueryIndex);
        registerBounded(server, "/api/sight", this::handleSight);

        for (ApiExtensions.Route r : ApiExtensions.routes()) {
            registerBounded(server, r.path(), r.handler());
        }
    }

    public void stop() {
        if (server != null) {
            server.stop(0);
        }
        requestPools.hopPool.shutdownNow();
        requestPools.dispatchPool.shutdownNow();
    }

    private boolean checkAuth(HttpExchange exchange) throws IOException {
        // Agent-tagged requests (api.py sets X-Agent-Id) feed the overlay's
        // agent-liveness banner. Dashboard/player traffic never carries the
        // header, so a dead agent can't hide behind a live dashboard.
        if (exchange.getRequestHeaders().getFirst("X-Agent-Id") != null) {
            com.sigmastrain.aiplayermod.telemetry.AgentPresence.touch();
        }
        if (apiKey == null || apiKey.isEmpty()) return true;
        String provided = exchange.getRequestHeaders().getFirst("X-Api-Key");
        if (!apiKey.equals(provided)) {
            sendJson(exchange, 401, Map.of("error", "Invalid API key"));
            return false;
        }
        return true;
    }

    // ── /health ──

    /**
     * Answers from the heartbeat on this HTTP thread. It must never hop to the
     * server thread: a hop would queue behind the stall it is meant to detect
     * and time out instead of answering.
     */
    private void handleHealth(HttpExchange exchange) throws IOException {
        TickHeartbeat.Probe probe = heartbeat.probe();
        sendJson(exchange, probe.httpStatus(),
                healthBody(probe, AIPlayerMod.MOD_ID, BotManager.getAllBots().size()),
                HEALTH_GSON);
    }

    /**
     * The same answer, handed to the dedicated listener. One implementation, so
     * the two can never drift; the only difference between the two call sites is
     * which executor the request is already running on.
     */
    public HealthHandler healthHandler() {
        return this::handleHealth;
    }

    /** {@link com.sun.net.httpserver.HttpHandler} without the checked exception. */
    @FunctionalInterface
    public interface HealthHandler {
        void handle(HttpExchange exchange) throws IOException;
    }

    /** The /health body. Pure: its only inputs are the probe and two values. */
    static Map<String, Object> healthBody(TickHeartbeat.Probe probe, String modId, int botCount) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("status", probe.status());
        body.put("mod", modId);
        body.put("bots", botCount);
        // JsonNull is what "no age yet" means here. It only survives to the wire
        // because handleHealth serialises this body with HEALTH_GSON: the shared
        // gson's writer drops null values, key and all.
        body.put("tick_age_seconds", probe.ageSeconds() == null
                ? com.google.gson.JsonNull.INSTANCE : probe.ageSeconds());
        if (probe.reason() != null) {
            body.put("reason", probe.reason());
        }
        return body;
    }

    /**
     * The answer a search verb sends. Pure: its only inputs are the list key, the
     * result list, and whatever Throwable the off-loop call raised (null on success).
     *
     * A failed search must not be indistinguishable from an empty one. When a
     * failure is present the answer carries a non-blank {@code error} string, the
     * same key {@code scan_data} uses for its own failures; when it is absent the
     * answer is just {@code {<listKey>: [...]}} with no error key at all. A genuine
     * empty result therefore stays a success, and an empty failed result does not.
     */
    static Map<String, Object> searchAnswer(String listKey, List<Map<String, Object>> values, Throwable failure) {
        Map<String, Object> answer = new LinkedHashMap<>();
        answer.put(listKey, values == null ? List.of() : values);
        if (failure != null) {
            String detail = failure.getMessage();
            if (detail == null || detail.isBlank()) {
                detail = failure.getClass().getSimpleName();
            }
            answer.put("error", detail);
        }
        return answer;
    }

    // ── /skills ── (GET = catalog, POST = off-loop register)

    private void handleSkills(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        String method = exchange.getRequestMethod();
        if ("GET".equals(method)) {
            // SkillRegistry is concurrent; no server.execute hop needed.
            sendJson(exchange, 200, Map.of("skills", SkillRegistry.catalog()));
            return;
        }
        if ("POST".equals(method)) {
            handleSkillRegister(exchange);
            return;
        }
        sendJson(exchange, 405, Map.of("error", "Method not allowed"));
    }

    /** Off-loop author register: validate + store a proposed SkillSpec
     *  server-globally WITHOUT executing it. Mirrors SkillBehavior.resolveSpec's
     *  inline-spec register (a gen~ key guards curated seeds) but is standalone,
     *  so the off-loop DeepSeek author never occupies a bot's directive slot or
     *  triggers world actions on one. */
    private void handleSkillRegister(HttpExchange exchange) throws IOException {
        JsonObject body = readBody(exchange);
        if (!body.has("spec")) {
            sendJson(exchange, 400, Map.of("error", "'spec' (SkillSpec JSON string) required"));
            return;
        }
        String specJson = body.get("spec").getAsString();
        SkillSpec spec;
        try {
            spec = SkillSpec.parse(specJson);
        } catch (RuntimeException e) {
            sendJson(exchange, 200, Map.of("status", "rejected",
                    "error", "spec unparsable: " + e.getMessage()));
            return;
        }
        java.util.List<String> errors = SkillValidator.validate(spec, SkillRegistry::get);
        if (!errors.isEmpty()) {
            sendJson(exchange, 200, Map.of("status", "rejected",
                    "error", "skill '" + spec.id + "' rejected: " + String.join("; ", errors)));
            return;
        }
        String id = body.has("id") && !body.get("id").getAsString().isBlank()
                ? body.get("id").getAsString() : spec.id;
        if (SkillRegistry.has(id)) {
            id = "gen~" + spec.id + "~" + Integer.toHexString(specJson.hashCode());
        }
        String err = SkillRegistry.register(id, spec);
        if (err != null) {
            sendJson(exchange, 200, Map.of("status", "rejected", "error", err));
            return;
        }
        sendJson(exchange, 200, Map.of("status", "registered", "id", id));
    }

    // ── /skills/resolve ── (GET = deterministic skill-output resolution)

    private void handleSkillResolve(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if (!"GET".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
        String skillId = params.get("skill");
        if (skillId == null || skillId.isBlank()) {
            sendJson(exchange, 400, Map.of("error", "skill query parameter required"));
            return;
        }
        SkillSpec spec = SkillRegistry.get(skillId);
        if (spec == null) {
            sendJson(exchange, 404, Map.of("error", "unknown skill: " + skillId));
            return;
        }
        // Everything after `skill` is a skill parameter (the SKILL directive's
        // extra map). Resolve is deterministic mod-side code — no execute hop.
        Map<String, String> skillParams = new LinkedHashMap<>(params);
        skillParams.remove("skill");
        String output = SkillOutputResolver.resolve(skillId, skillParams);
        String resolvedBy = spec.produces != null ? "override" : (output != null ? "inference" : "none");
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("skill", skillId);
        body.put("output", output);
        body.put("resolved_by", resolvedBy);
        sendJson(exchange, 200, body);
    }

    // ── /bots ── (GET = list, POST = spawn)

    /**
     * coded-agents 6.4: the bot's cached status plus the script report the agent
     * last sent, rendered by {@link ScriptReportStore#toJson}.
     *
     * <p>A stale report is rendered as state {@code "stale"}, not dropped and
     * not shown as its old state: an agent that stopped reporting must not read
     * as {@code "script"}. The store owns that rule; this only attaches it.
     */
    private static Map<String, Object> withScriptReport(String botName,
                                                        Map<String, Object> cached) {
        Map<String, Object> out = new LinkedHashMap<>(cached);
        out.put("script_report",
                ScriptReportStore.toJson(botName,
                        ScriptReportStore.get(botName), System.currentTimeMillis()));
        return out;
    }

    private void handleBots(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if ("GET".equals(exchange.getRequestMethod())) {
            List<Map<String, Object>> botList = new ArrayList<>();
            for (var entry : BotManager.getAllBots().entrySet()) {
                botList.add(entry.getValue().getCachedStatus());
            }
            sendJson(exchange, 200, Map.of("bots", botList));
        } else if ("POST".equals(exchange.getRequestMethod())) {
            JsonObject body = readBody(exchange);
            String name = body.has("name") ? body.get("name").getAsString() : "AIBot";
            try {
                BotManager.getServer().execute(() -> BotManager.spawn(name));
                sendJson(exchange, 200, Map.of("status", "spawned", "name", name));
            } catch (Exception e) {
                sendJson(exchange, 500, Map.of("error", e.getMessage()));
            }
        } else if ("DELETE".equals(exchange.getRequestMethod())) {
            JsonObject body = readBody(exchange);
            String name = body.has("name") ? body.get("name").getAsString() : "";
            BotManager.getServer().execute(() -> BotManager.despawn(name));
            sendJson(exchange, 200, Map.of("status", "despawned", "name", name));
        } else {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
        }
    }

    // ── /bot/{name}/{action} ──

    private void handleBotAction(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;

        String path = exchange.getRequestURI().getPath();
        // /bot/{name}/{action}
        String[] parts = path.split("/");
        if (parts.length < 3) {
            sendJson(exchange, 400, Map.of("error", "Expected /bot/{name}/{action}"));
            return;
        }
        String botName = parts[2];
        String action = parts.length >= 4 ? parts[3] : "status";

        BotPlayer bot = BotManager.getBot(botName);
        if (bot == null) {
            sendJson(exchange, 404, Map.of("error", "Bot not found: " + botName));
            return;
        }

        JsonObject body = "GET".equals(exchange.getRequestMethod()) ? new JsonObject() : readBody(exchange);

        try {
        switch (action) {
            case "status" -> sendJson(exchange, 200, withScriptReport(botName, bot.getCachedStatus()));
            // coded-agents 5.7: the agent reports its script state and usage
            // here; the status surface reads it back from the same route. The
            // bot is already resolved above, so an unknown name is the existing
            // 404 and nothing new is stored for it.
            case "script_report" -> {
                if ("GET".equals(exchange.getRequestMethod())) {
                    var e = com.sigmastrain.aiplayermod.telemetry.ScriptReportStore.get(botName);
                    sendJson(exchange, 200,
                            com.sigmastrain.aiplayermod.telemetry.ScriptReportStore.toJson(
                                    botName, e, System.currentTimeMillis()));
                    return;
                }
                if (!com.sigmastrain.aiplayermod.telemetry.ScriptReportStore.record(
                        botName, body, System.currentTimeMillis())) {
                    sendJson(exchange, 400, Map.of("error", "invalid report"));
                    return;
                }
                sendJson(exchange, 200, Map.of("ok", true));
            }
            case "voxel" -> sendJson(exchange, 200, bot.getCachedVoxel());
            case "chat" -> {
                String message = body.get("message").getAsString();
                BotManager.getServer().execute(() -> bot.chat(message));
                sendJson(exchange, 200, Map.of("status", "sent"));
            }
            case "system_chat" -> {
                String message = body.get("message").getAsString();
                String color = body.has("color") ? body.get("color").getAsString() : "gray";
                BotManager.getServer().execute(() -> bot.systemChat(message, color));
                sendJson(exchange, 200, Map.of("status", "sent"));
            }
            case "goto" -> {
                double x = body.get("x").getAsDouble();
                double y = body.get("y").getAsDouble();
                double z = body.get("z").getAsDouble();
                double dist = body.has("distance") ? body.get("distance").getAsDouble() : 2.0;
                boolean sprint = body.has("sprint") && body.get("sprint").getAsBoolean();
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new GoToAction(x, y, z, dist, sprint)));
                sendJson(exchange, 200, Map.of("status", "moving", "target", Map.of("x", x, "y", y, "z", z)));
            }
            case "fly_to" -> {
                double x = body.get("x").getAsDouble();
                double y = body.get("y").getAsDouble();
                double z = body.get("z").getAsDouble();
                double dist = body.has("distance") ? body.get("distance").getAsDouble() : 2.0;
                double speed = body.has("speed") ? body.get("speed").getAsDouble() : 0.5;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new FlyToAction(x, y, z, dist, speed)));
                sendJson(exchange, 200, Map.of("status", "flying", "target", Map.of("x", x, "y", y, "z", z)));
            }
            case "attack" -> {
                String target = body.get("target").getAsString();
                double radius = body.has("radius") ? body.get("radius").getAsDouble() : 16.0;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new AttackAction(target, radius)));
                sendJson(exchange, 200, Map.of("status", "attacking", "target", target));
            }
            case "mine" -> {
                int x = body.get("x").getAsInt();
                int y = body.get("y").getAsInt();
                int z = body.get("z").getAsInt();
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new MineBlockAction(x, y, z)));
                sendJson(exchange, 200, Map.of("status", "mining", "position", Map.of("x", x, "y", y, "z", z)));
            }
            case "place" -> {
                int x = body.get("x").getAsInt();
                int y = body.get("y").getAsInt();
                int z = body.get("z").getAsInt();
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new PlaceBlockAction(x, y, z)));
                sendJson(exchange, 200, Map.of("status", "placing", "position", Map.of("x", x, "y", y, "z", z)));
            }
            case "look" -> {
                double x = body.get("x").getAsDouble();
                double y = body.get("y").getAsDouble();
                double z = body.get("z").getAsDouble();
                BotManager.getServer().execute(() -> bot.lookAt(x, y, z));
                sendJson(exchange, 200, Map.of("status", "looking"));
            }
            case "teleport" -> {
                double x = body.get("x").getAsDouble();
                double y = body.get("y").getAsDouble();
                double z = body.get("z").getAsDouble();
                String dim = body.has("dimension") ? body.get("dimension").getAsString() : null;
                if (dim != null) {
                    var dimKey = net.minecraft.resources.ResourceKey.create(
                            net.minecraft.core.registries.Registries.DIMENSION,
                            net.minecraft.resources.ResourceLocation.parse(dim));
                    var future = new java.util.concurrent.CompletableFuture<Boolean>();
                    BotManager.getServer().execute(() -> {
                        try { future.complete(bot.teleportToDimension(dimKey, x, y, z)); }
                        catch (Exception e) { future.complete(false); AIPlayerMod.LOGGER.error("teleportDimension error", e); }
                    });
                    boolean ok = boundedJoin(future);
                    sendJson(exchange, ok ? 200 : 500, Map.of("status", ok ? "teleported" : "failed", "dimension", dim));
                } else {
                    BotManager.getServer().execute(() -> bot.teleport(x, y, z));
                    sendJson(exchange, 200, Map.of("status", "teleported"));
                }
            }
            case "inventory" -> {
                if ("POST".equals(exchange.getRequestMethod())) {
                    var items = body.getAsJsonArray("items");
                    if (items == null) {
                        // Refuse loudly. This endpoint RESTORES an inventory —
                        // clearing first — so a malformed body must never
                        // reach the clear.
                        sendJson(exchange, 400, Map.of("error",
                                "restore requires items:[{slot,item_id,count}]"));
                        return;
                    }
                    var future = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                    BotManager.getServer().execute(() -> {
                      try {
                        var player = bot.getPlayer();
                        player.getInventory().clearContent();
                        int restored = 0;
                        for (var elem : items) {
                            var obj = elem.getAsJsonObject();
                            int slot = obj.get("slot").getAsInt();
                            String itemId = obj.get("item_id").getAsString();
                            int count = obj.has("count") ? obj.get("count").getAsInt() : 1;
                            var item = BuiltInRegistries.ITEM.get(ResourceLocation.parse(itemId));
                            if (item != Items.AIR && slot >= 0 && slot < player.getInventory().getContainerSize()) {
                                var stack = new ItemStack(item, count);
                                if (obj.has("nbt") && obj.get("nbt").isJsonObject()) {
                                    // NBT restoration could be expanded for enchantments etc.
                                }
                                player.getInventory().setItem(slot, stack);
                                restored++;
                            }
                        }
                        future.complete(Map.of("status", "inventory_restored", "items_set", restored));
                      } catch (Exception e) {
                        future.complete(Map.of("error", String.valueOf(e)));
                      }
                    });
                    sendJson(exchange, 200, boundedJoin(future));
                } else {
                    sendJson(exchange, 200, Map.of("inventory", bot.getCachedInventory()));
                }
            }
            case "give" -> {
                var items = body.getAsJsonArray("items");
                if (items == null) {
                    sendJson(exchange, 400, Map.of("error",
                            "give requires items:[{item_id,count}]"));
                    return;
                }
                var future = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                  try {
                    var player = bot.getPlayer();
                    int given = 0;
                    for (var elem : items) {
                        var obj = elem.getAsJsonObject();
                        String itemId = obj.get("item_id").getAsString();
                        int count = obj.has("count") ? obj.get("count").getAsInt() : 1;
                        var item = BuiltInRegistries.ITEM.get(ResourceLocation.parse(itemId));
                        if (item != Items.AIR) {
                            var stack = new ItemStack(item, count);
                            if (!player.getInventory().add(stack)) {
                                player.drop(stack, false);
                            }
                            given++;
                        }
                    }
                    future.complete(Map.of("status", "given", "items_given", given));
                  } catch (Exception e) {
                    future.complete(Map.of("error", String.valueOf(e)));
                  }
                });
                sendJson(exchange, 200, boundedJoin(future));
            }
            case "entities" -> sendJson(exchange, 200, Map.of("entities", bot.getCachedEntities()));
            case "blocks" -> sendJson(exchange, 200, Map.of("blocks", bot.getCachedBlocks()));
            case "vault" -> {
                var vf = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    var v = bot.getVault();
                    vf.complete(Map.of("vault", v.manifest(),
                            "total_items", v.totalItems(),
                            "distinct_items", v.distinctItems()));
                });
                sendJson(exchange, 200, boundedJoin(vf));
            }
            case "vault_search" -> {
                String query = body.has("query") ? body.get("query").getAsString() : "";
                var vsf = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
                BotManager.getServer().execute(() -> vsf.complete(bot.getVault().search(query)));
                sendJson(exchange, 200, Map.of("results", boundedJoin(vsf)));
            }
            case "effective_inventory" -> {
                var eif = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
                BotManager.getServer().execute(() -> eif.complete(bot.getEffectiveInventory()));
                sendJson(exchange, 200, Map.of("inventory", boundedJoin(eif)));
            }
            case "vault_store" -> {
                // Page carried items into the vault. No item = flush everything
                // evictable; item = store that item specifically.
                String item = body.has("item") ? body.get("item").getAsString() : null;
                int amount = body.has("count") ? body.get("count").getAsInt() : Integer.MAX_VALUE;
                var vstf = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try {
                        vstf.complete(bot.storeToVault(item, amount));
                    } catch (Exception e) {
                        vstf.complete(Map.of("error", String.valueOf(e.getMessage())));
                    }
                });
                sendJson(exchange, 200, boundedJoin(vstf));
            }
            case "vault_withdraw" -> {
                String item = body.get("item").getAsString();
                int amount = body.has("count") ? body.get("count").getAsInt() : 1;
                var vwf = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    int moved = bot.getVault().withdrawInto(
                            bot.getPlayer().getInventory(), item, amount);
                    vwf.complete(Map.of("withdrawn", moved, "item", item));
                });
                sendJson(exchange, 200, boundedJoin(vwf));
            }
            case "block_at" -> {
                int bx = body.get("x").getAsInt();
                int by = body.get("y").getAsInt();
                int bz = body.get("z").getAsInt();
                var blockAtFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try { blockAtFuture.complete(bot.blockAt(bx, by, bz)); }
                    catch (Exception e) { blockAtFuture.complete(Map.of("error", String.valueOf(e.getMessage()))); }
                });
                sendJson(exchange, 200, boundedJoin(blockAtFuture));
            }
            case "fusiondrain" -> {   // DEBUG: verify extractForce on a block (drains a small amount)
                int fx = body.get("x").getAsInt(), fy = body.get("y").getAsInt(), fz = body.get("z").getAsInt();
                long amt = body.has("amount") ? body.get("amount").getAsLong() : 1000L;
                var fdFut = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try {
                        var lvl = (net.minecraft.server.level.ServerLevel) bot.getPlayer().level();
                        var fp = new net.minecraft.core.BlockPos(fx, fy, fz);
                        long before = com.sigmastrain.aiplayermod.compat.blockfusion.BlockFusionCompat.longStored(lvl, fp);
                        long drained = com.sigmastrain.aiplayermod.compat.blockfusion.BlockFusionCompat.extractForce(lvl, fp, amt);
                        long after = com.sigmastrain.aiplayermod.compat.blockfusion.BlockFusionCompat.longStored(lvl, fp);
                        fdFut.complete(Map.of("stored_before", before, "drained", drained, "stored_after", after, "amount", amt));
                    } catch (Exception e) { fdFut.complete(Map.of("error", String.valueOf(e))); }
                });
                sendJson(exchange, 200, boundedJoin(fdFut));
            }
            case "locate" -> {
                // Synchronous structure lookup — same query as the LOCATE
                // directive, without the plan pipeline. Lets L2 resolve a
                // waypoint directly and keeps the directive verifiable in
                // isolation.
                String structure = body.has("target") ? body.get("target").getAsString() : "";
                int chunkRadius = body.has("chunk_radius") ? body.get("chunk_radius").getAsInt() : 100;
                final int cr = Math.max(1, Math.min(256, chunkRadius));
                var locFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try {
                        var level = bot.getPlayer().serverLevel();
                        String dim = level.dimension().location().toString();
                        var res = com.sigmastrain.aiplayermod.world.StructureLookup
                                .resolveInDimension(level, structure);
                        if (!res.ok()) {
                            locFuture.complete(Map.of("found", false, "error", res.error()));
                            return;
                        }
                        var found = com.sigmastrain.aiplayermod.world.StructureLookup.findNearest(
                                level, res.holders(), bot.getPlayer().blockPosition(), cr);
                        if (found == null) {
                            locFuture.complete(Map.of("found", false,
                                    "error", "no '" + structure + "' within " + cr + " chunks",
                                    "candidates", res.matchedIds()));
                            return;
                        }
                        var out = new LinkedHashMap<String, Object>();
                        out.put("found", true);
                        out.put("structure", found.structureId());
                        out.put("x", found.pos().getX());
                        out.put("y", found.pos().getY());
                        out.put("z", found.pos().getZ());
                        out.put("dimension", dim);
                        out.put("distance", (int) found.distance());
                        out.put("search_ms", found.elapsedMs());
                        out.put("resolved_by", res.method());
                        locFuture.complete(out);
                    } catch (Exception e) {
                        locFuture.complete(Map.of("found", false, "error", String.valueOf(e.getMessage())));
                    }
                });
                sendJson(exchange, 200, boundedJoin(locFuture));
            }
            case "tempad_share" -> {
                // Write an arbitrary waypoint into a player's TemPad. The bot
                // is the courier; the coordinates need not come from LOCATE.
                String player = body.has("player") ? body.get("player").getAsString() : "";
                double wx = body.has("x") ? body.get("x").getAsDouble() : bot.getPlayer().getX();
                double wy = body.has("y") ? body.get("y").getAsDouble() : bot.getPlayer().getY();
                double wz = body.has("z") ? body.get("z").getAsDouble() : bot.getPlayer().getZ();
                String label = body.has("name") ? body.get("name").getAsString() : "Waypoint";
                String dimStr = body.has("dimension") ? body.get("dimension").getAsString() : null;
                Integer color = body.has("color") ? body.get("color").getAsInt() : null;
                var shareFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try {
                        var srv = BotManager.getServer();
                        var profile = com.sigmastrain.aiplayermod.compat.TempadBridge
                                .resolveProfile(srv, player);
                        if (profile == null) {
                            shareFuture.complete(Map.of("ok", false,
                                    "error", "no player named '" + player + "'"));
                            return;
                        }
                        var dimKey = dimStr != null
                                ? net.minecraft.resources.ResourceKey.create(
                                        net.minecraft.core.registries.Registries.DIMENSION,
                                        net.minecraft.resources.ResourceLocation.parse(dimStr))
                                : bot.getPlayer().level().dimension();
                        String err = com.sigmastrain.aiplayermod.compat.TempadBridge.addWaypoint(
                                profile, label,
                                new net.minecraft.world.phys.Vec3(wx, wy, wz), dimKey,
                                color != null ? color
                                        : com.sigmastrain.aiplayermod.compat.TempadBridge.DEFAULT_COLOR);
                        if (err == null) {
                            shareFuture.complete(Map.of("ok", true, "player", profile.getName(),
                                    "name", label, "x", (int) wx, "y", (int) wy, "z", (int) wz,
                                    "dimension", dimKey.location().toString()));
                        } else {
                            shareFuture.complete(Map.of("ok", false, "error", err));
                        }
                    } catch (Exception e) {
                        shareFuture.complete(Map.of("ok", false, "error", String.valueOf(e.getMessage())));
                    }
                });
                sendJson(exchange, 200, boundedJoin(shareFuture));
            }
            case "tempad_remove" -> {
                String player = body.has("player") ? body.get("player").getAsString() : "";
                String wid = body.has("id") ? body.get("id").getAsString() : "";
                var remFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try {
                        var srv = BotManager.getServer();
                        var profile = com.sigmastrain.aiplayermod.compat.TempadBridge
                                .resolveProfile(srv, player);
                        if (profile == null) {
                            remFuture.complete(Map.of("ok", false,
                                    "error", "no player named '" + player + "'"));
                            return;
                        }
                        String err = com.sigmastrain.aiplayermod.compat.TempadBridge
                                .removeWaypoint(profile, java.util.UUID.fromString(wid));
                        remFuture.complete(err == null
                                ? Map.of("ok", true, "player", profile.getName(), "id", wid)
                                : Map.of("ok", false, "error", err));
                    } catch (Exception e) {
                        remFuture.complete(Map.of("ok", false, "error", String.valueOf(e.getMessage())));
                    }
                });
                sendJson(exchange, 200, boundedJoin(remFuture));
            }
            case "diag" -> {
                // v7 Phase 0 probes. Temporary — remove once the answers are
                // recorded in the proposal.
                String which = body.has("probe") ? body.get("probe").getAsString() : "all";
                var diagFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try {
                        var p = bot.getPlayer();
                        Map<String, Object> res = switch (which) {
                            case "curios" -> com.sigmastrain.aiplayermod.compat.SpikeDiagnostics.probeCurios(p);
                            case "me" -> com.sigmastrain.aiplayermod.compat.SpikeDiagnostics.probeMEWireless(p);
                            case "link" -> com.sigmastrain.aiplayermod.compat.SpikeDiagnostics.probeLink(p,
                                    new net.minecraft.core.BlockPos(
                                            body.get("x").getAsInt(),
                                            body.get("y").getAsInt(),
                                            body.get("z").getAsInt()));
                            case "access_point" -> com.sigmastrain.aiplayermod.compat.SpikeDiagnostics
                                    .probeAccessPoint(p, body.has("radius") ? body.get("radius").getAsInt() : 24);
                            // Husk crash-regression probe: a bot IS a
                            // ServerPlayer, so it can jack into another bot
                            // through the real path, leaving a real husk in
                            // level.players() where TrainerMobs can scan it.
                            case "husk_in" -> {
                                String target = body.has("target")
                                        ? body.get("target").getAsString() : "";
                                String err = com.sigmastrain.aiplayermod.jack
                                        .JackInManager.jackIn(p, target);
                                yield err == null ? Map.of("ok", true, "target", target)
                                        : Map.of("ok", false, "error", err);
                            }
                            case "husk_out" -> {
                                String err = com.sigmastrain.aiplayermod.jack
                                        .JackInManager.eject(p, false);
                                yield err == null ? Map.of("ok", true)
                                        : Map.of("ok", false, "error", err);
                            }
                            default -> com.sigmastrain.aiplayermod.compat.SpikeDiagnostics.runAll(p);
                        };
                        diagFuture.complete(res);
                    } catch (Exception e) {
                        diagFuture.complete(Map.of("error", String.valueOf(e.getMessage())));
                    }
                });
                sendJson(exchange, 200, boundedJoin(diagFuture));
            }
            case "me_craftables" -> {
                String q = body.has("query") ? body.get("query").getAsString() : "";
                var mcFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try {
                        mcFuture.complete(Map.of("craftables",
                                com.sigmastrain.aiplayermod.compat.ae2.WirelessMECrafting
                                        .listCraftables(bot.getPlayer(), q, 300)));
                    } catch (Exception e) {
                        mcFuture.complete(Map.of("craftables", List.of(),
                                "error", String.valueOf(e.getMessage())));
                    }
                });
                sendJson(exchange, 200, boundedJoin(mcFuture));
            }
            case "anchor_on" -> {
                var aFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    String err = com.sigmastrain.aiplayermod.bot.AnchorManager.enable(bot);
                    aFuture.complete(err == null
                            ? Map.of("ok", true, "xp_per_hour",
                                    com.sigmastrain.aiplayermod.bot.AnchorManager.xpPerHour())
                            : Map.of("ok", false, "error", err));
                });
                sendJson(exchange, 200, boundedJoin(aFuture));
            }
            case "anchor_off" -> {
                var aoFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    com.sigmastrain.aiplayermod.bot.AnchorManager.disable(bot);
                    aoFuture.complete(Map.of("ok", true));
                });
                sendJson(exchange, 200, boundedJoin(aoFuture));
            }
            case "provision_terminal" -> {
                // network: "dim@x,y,z"; empty = first/random available.
                String network = body.has("network") ? body.get("network").getAsString() : "";
                var ptFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try {
                        String dim = "";
                        net.minecraft.core.BlockPos pos = null;
                        if (!network.isEmpty() && network.contains("@")) {
                            String[] halves = network.split("@", 2);
                            String[] xyz = halves[1].split(",");
                            dim = halves[0];
                            pos = new net.minecraft.core.BlockPos(
                                    Integer.parseInt(xyz[0].trim()),
                                    Integer.parseInt(xyz[1].trim()),
                                    Integer.parseInt(xyz[2].trim()));
                        } else {
                            var nets = com.sigmastrain.aiplayermod.compat.ae2.WirelessME.listNetworks();
                            if (!nets.isEmpty()) {
                                var pick = nets.get(new java.util.Random().nextInt(nets.size()));
                                dim = String.valueOf(pick.get("dimension"));
                                pos = new net.minecraft.core.BlockPos(
                                        (Integer) pick.get("x"), (Integer) pick.get("y"),
                                        (Integer) pick.get("z"));
                            }
                        }
                        if (pos == null) {
                            ptFuture.complete(Map.of("ok", false,
                                    "error", "no ME network with an access point found"));
                            return;
                        }
                        String err = com.sigmastrain.aiplayermod.compat.ae2.WirelessME
                                .provision(bot.getPlayer(), dim, pos);
                        ptFuture.complete(err == null
                                ? Map.of("ok", true, "network", dim + "@" + pos.toShortString())
                                : Map.of("ok", false, "error", err));
                    } catch (Exception e) {
                        ptFuture.complete(Map.of("ok", false, "error", String.valueOf(e.getMessage())));
                    }
                });
                sendJson(exchange, 200, boundedJoin(ptFuture));
            }
            case "vehicle" -> {
                var vf = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    Map<String, Object> info = bot.getVehicleInfo();
                    Map<String, Object> out = new LinkedHashMap<>();
                    out.put("aboard", info != null);
                    if (info != null) out.put("vehicle", info);
                    var aboardV = com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat.vehicleOf(bot.getPlayer());
                    if (aboardV != null) out.put("drive_debug", com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat.driveDebug(aboardV));
                    // Nearby SW vehicles the bot could board.
                    List<Map<String, Object>> near = new ArrayList<>();
                    var lvl = bot.getPlayer().serverLevel();
                    var pos = bot.getPlayer().position();
                    for (var e : lvl.getEntities((net.minecraft.world.entity.Entity) null,
                            bot.getPlayer().getBoundingBox().inflate(32),
                            com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat::isVehicle)) {
                        near.add(Map.of(
                                "id", e.getUUID().toString(),
                                "name", com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat.displayName(e),
                                "type", com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat.typeName(e),
                                "distance", Math.round(e.position().distanceTo(pos) * 10) / 10.0,
                                "energy", com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat.energy(e),
                                "max_energy", com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat.maxEnergy(e),
                                "free_seat", com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat.firstFreeSeat(e),
                                "drivable", com.sigmastrain.aiplayermod.compat.superbwarfare.SwVehicleCompat.drivable(e)));
                    }
                    out.put("nearby", near);
                    vf.complete(out);
                });
                sendJson(exchange, 200, boundedJoin(vf));
            }
            case "fuse_block", "unfuse_block", "manage_fusion", "fusion" -> {
                var ff = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                final String act = action;
                BotManager.getServer().execute(() -> ff.complete(
                        com.sigmastrain.aiplayermod.api.FusionApi.act(bot, act, body)));
                sendJson(exchange, 200, boundedJoin(ff));
            }
            case "vehicle_mount", "vehicle_dismount", "vehicle_seat", "vehicle_weapon", "vehicle_charge", "vehicle_input", "vehicle_repair" -> {
                var vf = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                final String act = action;
                BotManager.getServer().execute(() -> {
                    vf.complete(com.sigmastrain.aiplayermod.api.VehicleApi.act(bot, act, body));
                });
                sendJson(exchange, 200, boundedJoin(vf));
            }
            case "vehicle_inventory" -> {
                var vf = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                final boolean get = "GET".equals(exchange.getRequestMethod());
                BotManager.getServer().execute(() -> {
                    vf.complete(com.sigmastrain.aiplayermod.api.VehicleApi.inventory(bot, get ? null : body));
                });
                sendJson(exchange, 200, boundedJoin(vf));
            }
            case "curios_list" -> {
                var clFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    List<Map<String, Object>> rows = new ArrayList<>();
                    for (var w : com.sigmastrain.aiplayermod.compat.curios.CuriosCompat
                            .list(bot.getPlayer())) {
                        if (w.stack().isEmpty()) continue;
                        rows.add(Map.of("slot", w.slotType(), "index", w.index(),
                                "item", net.minecraft.core.registries.BuiltInRegistries.ITEM
                                        .getKey(w.stack().getItem()).toString(),
                                "name", w.stack().getHoverName().getString()));
                    }
                    clFuture.complete(Map.of(
                            "available", com.sigmastrain.aiplayermod.compat.curios
                                    .CuriosCompat.isAvailable(),
                            "worn", rows));
                });
                sendJson(exchange, 200, boundedJoin(clFuture));
            }
            case "curios_equip" -> {
                String item = body.has("item") ? body.get("item").getAsString() : "";
                var ceFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    String err = com.sigmastrain.aiplayermod.compat.curios.CuriosCompat
                            .equip(bot.getPlayer(), item);
                    ceFuture.complete(err == null
                            ? Map.of("ok", true, "equipped", item)
                            : Map.of("ok", false, "error", err));
                });
                sendJson(exchange, 200, boundedJoin(ceFuture));
            }
            case "curios_unequip" -> {
                String slot = body.has("slot") ? body.get("slot").getAsString() : "";
                int index = body.has("index") ? body.get("index").getAsInt() : 0;
                var cuFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    String err = com.sigmastrain.aiplayermod.compat.curios.CuriosCompat
                            .unequip(bot.getPlayer(), slot, index);
                    cuFuture.complete(err == null
                            ? Map.of("ok", true, "slot", slot)
                            : Map.of("ok", false, "error", err));
                });
                sendJson(exchange, 200, boundedJoin(cuFuture));
            }
            case "me_status" -> {
                // Superset of the old interface-scan status: wireless access
                // state PLUS the legacy nearest-interface fields.
                var meFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    var result = new LinkedHashMap<String, Object>();
                    boolean available = com.sigmastrain.aiplayermod.compat.ModCompat.isAE2Loaded();
                    result.put("ae2_available", available);
                    var access = com.sigmastrain.aiplayermod.compat.ae2.WirelessME
                            .resolve(bot.getPlayer());
                    result.put("online", access.online());
                    result.put("status", access.status());
                    result.put("grid", com.sigmastrain.aiplayermod.compat.ae2.WirelessME
                            .diagnostics(bot.getPlayer()));
                    if (available) {
                        var pos = com.sigmastrain.aiplayermod.compat.ae2.AE2Compat.findNearestMEInterfacePos(
                                bot.getPlayer().serverLevel(), bot.getPlayer().blockPosition(), 16);
                        result.put("nearest_interface", pos == null ? null
                                : Map.of("x", pos.getX(), "y", pos.getY(), "z", pos.getZ()));
                    }
                    meFuture.complete(result);
                });
                sendJson(exchange, 200, boundedJoin(meFuture));
            }
            case "me_search" -> {
                String q = body.has("query") ? body.get("query").getAsString() : "";
                var msFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    var access = com.sigmastrain.aiplayermod.compat.ae2.WirelessME
                            .resolve(bot.getPlayer());
                    if (!access.online()) {
                        msFuture.complete(Map.of("online", false, "status", access.status()));
                        return;
                    }
                    msFuture.complete(Map.of("online", true,
                            "results", com.sigmastrain.aiplayermod.compat.ae2.WirelessME
                                    .search(access, q, 50)));
                });
                sendJson(exchange, 200, boundedJoin(msFuture));
            }
            case "me_push" -> {
                // Carried → network, via the worn terminal.
                String item = body.has("item") ? body.get("item").getAsString() : "";
                int count = body.has("count") ? body.get("count").getAsInt() : 64;
                var mpFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    var access = com.sigmastrain.aiplayermod.compat.ae2.WirelessME
                            .resolve(bot.getPlayer());
                    if (!access.online()) {
                        mpFuture.complete(Map.of("pushed", 0, "error", access.status()));
                        return;
                    }
                    var p = bot.getPlayer();
                    var rl = net.minecraft.resources.ResourceLocation.tryParse(
                            item.contains(":") ? item : "minecraft:" + item);
                    int pushed = 0;
                    for (int i = 0; i < p.getInventory().getContainerSize() && pushed < count; i++) {
                        var stack = p.getInventory().getItem(i);
                        if (stack.isEmpty() || stack == access.terminal()) continue;
                        if (rl == null || !BuiltInRegistries.ITEM.getKey(stack.getItem()).equals(rl)) continue;
                        var take = stack.copy();
                        take.setCount(Math.min(stack.getCount(), count - pushed));
                        int in = com.sigmastrain.aiplayermod.compat.ae2.WirelessME.insert(access, take);
                        if (in > 0) {
                            stack.shrink(in);
                            p.getInventory().setItem(i, stack.isEmpty()
                                    ? net.minecraft.world.item.ItemStack.EMPTY : stack);
                            pushed += in;
                        }
                    }
                    mpFuture.complete(Map.of("pushed", pushed, "item", item));
                });
                sendJson(exchange, 200, boundedJoin(mpFuture));
            }
            case "me_pull" -> {
                // Network → carried (vault overflow), via the worn terminal.
                String item = body.has("item") ? body.get("item").getAsString() : "";
                int count = body.has("count") ? body.get("count").getAsInt() : 64;
                var mlFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    var access = com.sigmastrain.aiplayermod.compat.ae2.WirelessME
                            .resolve(bot.getPlayer());
                    if (!access.online()) {
                        mlFuture.complete(Map.of("pulled", 0, "error", access.status()));
                        return;
                    }
                    int pulled = 0;
                    for (var stack : com.sigmastrain.aiplayermod.compat.ae2.WirelessME
                            .extract(access, item, count)) {
                        pulled += com.sigmastrain.aiplayermod.bot.BotPlayer
                                .deliverTo(bot.getPlayer(), stack);
                    }
                    mlFuture.complete(Map.of("pulled", pulled, "item", item));
                });
                sendJson(exchange, 200, boundedJoin(mlFuture));
            }
            case "actions" -> {
                String lastResult = bot.getActionQueue().consumeLastResult();
                var actionMap = new LinkedHashMap<String, Object>();
                actionMap.put("current", bot.getActionQueue().currentAction());
                actionMap.put("queued", bot.getActionQueue().queueSize());
                if (lastResult != null) actionMap.put("last_result", lastResult);
                sendJson(exchange, 200, actionMap);
            }
            case "craft" -> {
                String item = body.get("item").getAsString();
                int count = body.has("count") ? body.get("count").getAsInt() : 1;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new CraftAction(item, count)));
                sendJson(exchange, 200, Map.of("status", "crafting", "item", item, "count", count));
            }
            case "equip" -> {
                int slot = body.get("slot").getAsInt();
                var equipFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    new EquipAction(slot).tick(bot);
                    var equip = bot.getEquipment();
                    equipFuture.complete(Map.of("status", "equipped", "slot", slot, "equipment", equip));
                });
                try {
                    sendJson(exchange, 200, equipFuture.get(5, java.util.concurrent.TimeUnit.SECONDS));
                } catch (Exception e) {
                    sendJson(exchange, 200, Map.of("status", "equipped", "slot", slot));
                }
            }
            case "equip_all" -> {
                var equipAllFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    EquipAllAction equipAllAction = new EquipAllAction();
                    equipAllAction.tick(bot);
                    var equip = bot.getEquipment();
                    equipAllFuture.complete(Map.of(
                            "status", "equipped_all",
                            "description", equipAllAction.describe(),
                            "equipment", equip));
                });
                try {
                    sendJson(exchange, 200, equipAllFuture.get(5, java.util.concurrent.TimeUnit.SECONDS));
                } catch (Exception e) {
                    sendJson(exchange, 200, Map.of("status", "equipped_all"));
                }
            }
            case "use" -> {
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new UseItemAction()));
                sendJson(exchange, 200, Map.of("status", "using_item"));
            }
            case "drop" -> {
                int slot = body.get("slot").getAsInt();
                int count = body.has("count") ? body.get("count").getAsInt() : 64;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new DropAction(slot, count)));
                sendJson(exchange, 200, Map.of("status", "dropping", "slot", slot));
            }
            case "collect" -> {
                double radius = body.has("radius") ? body.get("radius").getAsDouble() : 16.0;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new CollectAction(radius)));
                sendJson(exchange, 200, Map.of("status", "collecting", "radius", radius));
            }
            case "follow" -> {
                String target = body.get("target").getAsString();
                double dist = body.has("distance") ? body.get("distance").getAsDouble() : 3.0;
                double radius = body.has("radius") ? body.get("radius").getAsDouble() : 32.0;
                boolean fSprint = body.has("sprint") && body.get("sprint").getAsBoolean();
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new FollowAction(target, dist, radius, fSprint)));
                sendJson(exchange, 200, Map.of("status", "following", "target", target));
            }
            case "find_blocks" -> {
                String block = body.get("block").getAsString();
                int radius = body.has("radius") ? body.get("radius").getAsInt() : 32;
                int max = body.has("max") ? body.get("max").getAsInt() : 10;
                var blockFuture = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
                var blockFailure = new java.util.concurrent.atomic.AtomicReference<Throwable>();
                BotManager.getServer().execute(() -> {
                    try { blockFuture.complete(bot.findBlocks(block, radius, max)); }
                    catch (Exception e) { blockFailure.set(e); blockFuture.complete(List.of()); AIPlayerMod.LOGGER.error("findBlocks error", e); }
                });
                sendJson(exchange, 200, searchAnswer("blocks", boundedJoin(blockFuture), blockFailure.get()));
            }
            case "find_entities" -> {
                String target = body.get("target").getAsString();
                double radius = body.has("radius") ? body.get("radius").getAsDouble() : 32.0;
                var entityFuture = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
                var entityFailure = new java.util.concurrent.atomic.AtomicReference<Throwable>();
                BotManager.getServer().execute(() -> {
                    try { entityFuture.complete(bot.findEntities(target, radius)); }
                    catch (Exception e) { entityFailure.set(e); entityFuture.complete(List.of()); AIPlayerMod.LOGGER.error("findEntities error", e); }
                });
                sendJson(exchange, 200, searchAnswer("entities", boundedJoin(entityFuture), entityFailure.get()));
            }
            case "swap" -> {
                int from = body.get("from").getAsInt();
                int to = body.get("to").getAsInt();
                BotManager.getServer().execute(() -> bot.swapSlot(from, to));
                sendJson(exchange, 200, Map.of("status", "swapped", "from", from, "to", to));
            }
            case "chat_inbox" -> sendJson(exchange, 200, Map.of("messages", bot.drainChatInbox()));
            case "inject_chat" -> {
                String sender = body.get("sender").getAsString();
                String message = body.get("message").getAsString();
                bot.addChatMessage(sender, message);
                sendJson(exchange, 200, Map.of("status", "injected", "sender", sender, "message", message));
            }
            case "container" -> {
                int x = body.get("x").getAsInt();
                int y = body.get("y").getAsInt();
                int z = body.get("z").getAsInt();
                var contFuture = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
                BotManager.getServer().execute(() -> {
                    try { contFuture.complete(bot.readContainer(x, y, z)); }
                    catch (Exception e) { contFuture.complete(List.of()); AIPlayerMod.LOGGER.error("readContainer error", e); }
                });
                sendJson(exchange, 200, Map.of("items", boundedJoin(contFuture), "position", Map.of("x", x, "y", y, "z", z)));
            }
            case "container_insert" -> {
                int x = body.get("x").getAsInt();
                int y = body.get("y").getAsInt();
                int z = body.get("z").getAsInt();
                int slot = body.get("slot").getAsInt();
                int count = body.has("count") ? body.get("count").getAsInt() : 64;
                var insFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try { insFuture.complete(bot.insertIntoContainer(x, y, z, slot, count)); }
                    catch (Exception e) { insFuture.complete(Map.of("error", e.getMessage())); AIPlayerMod.LOGGER.error("insertContainer error", e); }
                });
                sendJson(exchange, 200, boundedJoin(insFuture));
            }
            case "container_extract" -> {
                int x = body.get("x").getAsInt();
                int y = body.get("y").getAsInt();
                int z = body.get("z").getAsInt();
                int count = body.has("count") ? body.get("count").getAsInt() : 64;
                var extFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                if (body.has("item")) {
                    String item = body.get("item").getAsString();
                    BotManager.getServer().execute(() -> {
                        try { extFuture.complete(bot.extractFromContainerByItem(x, y, z, item, count)); }
                        catch (Exception e) { extFuture.complete(Map.of("error", e.getMessage())); AIPlayerMod.LOGGER.error("extractContainer error", e); }
                    });
                } else {
                    int slot = body.get("slot").getAsInt();
                    BotManager.getServer().execute(() -> {
                        try { extFuture.complete(bot.extractFromContainer(x, y, z, slot, count)); }
                        catch (Exception e) { extFuture.complete(Map.of("error", e.getMessage())); AIPlayerMod.LOGGER.error("extractContainer error", e); }
                    });
                }
                sendJson(exchange, 200, boundedJoin(extFuture));
            }
            case "list_recipes" -> {
                String filter = body.has("filter") ? body.get("filter").getAsString() : "";
                boolean craftableOnly = body.has("craftable_only") && body.get("craftable_only").getAsBoolean();
                var recFuture = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
                BotManager.getServer().execute(() -> {
                    try { recFuture.complete(bot.listRecipes(filter, craftableOnly)); }
                    catch (Exception e) { recFuture.complete(List.of()); AIPlayerMod.LOGGER.error("listRecipes error", e); }
                });
                sendJson(exchange, 200, Map.of("recipes", boundedJoin(recFuture)));
            }
            case "craft_chain" -> {
                String item = body.get("item").getAsString();
                int count = body.has("count") ? body.get("count").getAsInt() : 1;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new CraftChainAction(item, count)));
                sendJson(exchange, 200, Map.of("status", "crafting_chain", "item", item, "count", count));
            }
            case "equipment" -> {
                var eqFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    try { eqFuture.complete(bot.getEquipment()); }
                    catch (Exception e) { eqFuture.complete(Map.of("error", e.getMessage())); }
                });
                sendJson(exchange, 200, boundedJoin(eqFuture));
            }
            case "extended_inventory" -> {
                var extInvFuture = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
                BotManager.getServer().execute(() -> {
                    try { extInvFuture.complete(bot.getExtendedInventoryItems()); }
                    catch (Exception e) { extInvFuture.complete(List.of()); }
                });
                sendJson(exchange, 200, Map.of("items", boundedJoin(extInvFuture)));
            }
            case "combat_mode" -> {
                double radius = body.has("radius") ? body.get("radius").getAsDouble() : 24.0;
                boolean hostileOnly = !body.has("hostile_only") || body.get("hostile_only").getAsBoolean();
                String target = body.has("target") ? body.get("target").getAsString() : null;
                BotManager.getServer().execute(() -> {
                    bot.getActionQueue().clear();
                    bot.getActionQueue().enqueue(new CombatModeAction(radius, hostileOnly, target));
                });
                sendJson(exchange, 200, Map.of("status", "combat_mode", "radius", radius,
                        "hostile_only", hostileOnly, "target", target != null ? target : "any hostile"));
            }
            case "stop" -> {
                AIPlayerMod.LOGGER.warn("[{}] HTTP /stop called", bot.getPlayer().getName().getString());
                BotManager.getServer().execute(() -> {
                    bot.getBrain().cancelDirective();
                    bot.getActionQueue().clear();
                });
                sendJson(exchange, 200, Map.of("status", "stopped"));
            }
            case "anvil" -> {
                int inputSlot = body.get("input_slot").getAsInt();
                int materialSlot = body.has("material_slot") ? body.get("material_slot").getAsInt() : -1;
                String newName = body.has("name") ? body.get("name").getAsString() : null;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new AnvilAction(inputSlot, materialSlot, newName)));
                sendJson(exchange, 200, Map.of("status", "anvil", "input_slot", inputSlot));
            }
            case "smithing" -> {
                int templateSlot = body.get("template_slot").getAsInt();
                int baseSlot = body.get("base_slot").getAsInt();
                int additionSlot = body.get("addition_slot").getAsInt();
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new SmithingAction(templateSlot, baseSlot, additionSlot)));
                sendJson(exchange, 200, Map.of("status", "smithing",
                        "template", templateSlot, "base", baseSlot, "addition", additionSlot));
            }
            case "brew" -> {
                int ingredientSlot = body.get("ingredient_slot").getAsInt();
                int fuelSlot = body.has("fuel_slot") ? body.get("fuel_slot").getAsInt() : -1;
                var bottleArr = body.getAsJsonArray("bottle_slots");
                int[] bottleSlots = new int[bottleArr.size()];
                for (int i = 0; i < bottleArr.size(); i++) bottleSlots[i] = bottleArr.get(i).getAsInt();
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new BrewAction(ingredientSlot, bottleSlots, fuelSlot)));
                sendJson(exchange, 200, Map.of("status", "brewing",
                        "ingredient", ingredientSlot, "bottles", bottleSlots.length));
            }
            case "enchant" -> {
                int itemSlot = body.get("item_slot").getAsInt();
                int lapisSlot = body.get("lapis_slot").getAsInt();
                int option = body.has("option") ? body.get("option").getAsInt() : 2;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new EnchantAction(itemSlot, lapisSlot, option)));
                sendJson(exchange, 200, Map.of("status", "enchanting",
                        "item_slot", itemSlot, "option", option));
            }
            case "xp" -> {
                String method = exchange.getRequestMethod();
                if ("GET".equals(method)) {
                    var xpFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                    BotManager.getServer().execute(() -> {
                        var player = bot.getPlayer();
                        xpFuture.complete(Map.of(
                                "level", player.experienceLevel,
                                "progress", player.experienceProgress,
                                "total", player.totalExperience,
                                "next_level_cost", player.getXpNeededForNextLevel()
                        ));
                    });
                    sendJson(exchange, 200, boundedJoin(xpFuture));
                } else {
                    int amount = body.has("levels") ? body.get("levels").getAsInt() : 0;
                    int points = body.has("points") ? body.get("points").getAsInt() : 0;
                    BotManager.getServer().execute(() -> {
                        if (amount != 0) bot.getPlayer().giveExperienceLevels(amount);
                        if (points != 0) bot.getPlayer().giveExperiencePoints(points);
                    });
                    sendJson(exchange, 200, Map.of("status", "xp_updated",
                            "levels_added", amount, "points_added", points));
                }
            }
            case "meditate" -> {
                int levels = body.has("levels") ? body.get("levels").getAsInt() : 10;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new MeditateAction(levels)));
                sendJson(exchange, 200, Map.of("status", "meditating", "target_levels", levels));
            }
            case "conjure" -> {
                String item = body.get("item").getAsString();
                int count = body.has("count") ? body.get("count").getAsInt() : 1;
                boolean toVehicle = body.has("deliver") && "vehicle".equalsIgnoreCase(body.get("deliver").getAsString());
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new ConjureAction(item, count, toVehicle)));
                sendJson(exchange, 200, Map.of("status", "conjuring", "item", item, "count", count));
            }
            case "repair" -> {
                int slot = body.get("slot").getAsInt();
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new RepairAction(slot)));
                sendJson(exchange, 200, Map.of("status", "repairing", "slot", slot));
            }
            case "smelt" -> {
                int inputSlot = body.get("input_slot").getAsInt();
                int fuelSlot = body.get("fuel_slot").getAsInt();
                int count = body.has("count") ? body.get("count").getAsInt() : 1;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new SmeltAction(inputSlot, fuelSlot, count)));
                sendJson(exchange, 200, Map.of("status", "smelting",
                        "input_slot", inputSlot, "fuel_slot", fuelSlot, "count", count));
            }
            case "trade" -> {
                int tradeIndex = body.has("trade_index") ? body.get("trade_index").getAsInt() : -1;
                int times = body.has("times") ? body.get("times").getAsInt() : 1;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new TradeAction(tradeIndex, times)));
                sendJson(exchange, 200, Map.of("status", "trading",
                        "trade_index", tradeIndex, "times", times));
            }
            case "shop_list" -> {
                sendJson(exchange, 200, Map.of("items", BotShop.listAll()));
            }
            case "shop_buy" -> {
                String item = body.get("item").getAsString();
                int count = body.has("count") ? body.get("count").getAsInt() : 1;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new ShopBuyAction(item, count)));
                sendJson(exchange, 200, Map.of("status", "purchasing", "item", item, "count", count));
            }
            case "send_item" -> {
                int slot = body.get("slot").getAsInt();
                String target = body.get("target").getAsString();
                int count = body.has("count") ? body.get("count").getAsInt() : 64;
                BotManager.getServer().execute(() ->
                        bot.getActionQueue().enqueue(new SendItemAction(slot, target, count)));
                sendJson(exchange, 200, Map.of("status", "sending", "slot", slot, "target", target));
            }
            case "directive" -> {
                if ("DELETE".equals(exchange.getRequestMethod())) {
                    long expectedId = body != null && body.has("id") ? body.get("id").getAsLong() : -1;
                    AIPlayerMod.LOGGER.warn("[{}] HTTP DELETE /directive called (id={})",
                            bot.getPlayer().getName().getString(), expectedId);
                    BotManager.getServer().execute(() -> bot.getBrain().cancelDirective(expectedId));
                    sendJson(exchange, 200, Map.of("status", "cancelled"));
                } else if ("GET".equals(exchange.getRequestMethod())) {
                    var dirFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                    BotManager.getServer().execute(() -> dirFuture.complete(bot.getBrain().toMap()));
                    sendJson(exchange, 200, boundedJoin(dirFuture));
                } else {
                    String type = body.get("type").getAsString().toUpperCase();
                    var builder = com.sigmastrain.aiplayermod.brain.Directive.builder(
                            com.sigmastrain.aiplayermod.brain.DirectiveType.valueOf(type));
                    if (body.has("target")) builder.target(body.get("target").getAsString());
                    if (body.has("radius")) builder.radius(body.get("radius").getAsInt());
                    if (body.has("count")) builder.count(body.get("count").getAsInt());
                    if (body.has("x") && body.has("y") && body.has("z")) {
                        builder.location(body.get("x").getAsDouble(), body.get("y").getAsDouble(), body.get("z").getAsDouble());
                    }
                    if (body.has("extra")) {
                        var extraObj = body.getAsJsonObject("extra");
                        for (var entry : extraObj.entrySet()) {
                            builder.extra(entry.getKey(), entry.getValue().getAsString());
                        }
                    }
                    var directive = builder.build();
                    bot.getBrain().setDirective(directive);
                    sendJson(exchange, 200, Map.of("status", "accepted", "directive", directive.toMap()));
                }
            }
            case "brain" -> {
                // Served from the per-tick snapshot (BotPlayer.refreshCache): a
                // cached route must not hop to the server thread, or a long
                // block scan would stall the agent's poll.
                sendJson(exchange, 200, bot.getCachedBrain());
            }
            case "scan_data" -> {
                var sdFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    var brainMap = bot.getBrain().toMap();
                    var progressObj = brainMap.get("progress");
                    // Access the live progress report to drain scan data
                    try {
                        var brainField = bot.getBrain().getClass().getDeclaredField("activeBehavior");
                        brainField.setAccessible(true);
                        var behavior = (com.sigmastrain.aiplayermod.brain.behavior.Behavior) brainField.get(bot.getBrain());
                        if (behavior != null) {
                            var data = behavior.getProgress().drainScanData();
                            var dim = bot.getPlayer().level().dimension().location().toString();
                            sdFuture.complete(Map.of("blocks", data, "dimension", dim, "count", data.size()));
                        } else {
                            sdFuture.complete(Map.of("blocks", java.util.List.of(), "count", 0));
                        }
                    } catch (Exception e) {
                        sdFuture.complete(Map.of("blocks", java.util.List.of(), "count", 0, "error", e.getMessage()));
                    }
                });
                sendJson(exchange, 200, boundedJoin(sdFuture));
            }
            case "surface_scan" -> {
                int radius = body.has("radius") ? body.get("radius").getAsInt() : 12;
                var scanFuture = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    int capped = Math.min(radius, 16);
                    var blocks = bot.surfaceScan(capped);
                    var dim = bot.getPlayer().level().dimension().location().toString();
                    scanFuture.complete(Map.of("blocks", blocks, "dimension", dim));
                });
                sendJson(exchange, 200, boundedJoin(scanFuture));
            }
            case "nearby_containers" -> {
                int radius = body.has("radius") ? body.get("radius").getAsInt() : 8;
                var future = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
                BotManager.getServer().execute(() -> {
                    int capped = Math.min(radius, 16);
                    var containers = bot.nearbyContainers(capped);
                    var dim = bot.getPlayer().level().dimension().location().toString();
                    future.complete(Map.of("containers", containers, "dimension", dim));
                });
                sendJson(exchange, 200, boundedJoin(future));
            }
            default -> sendJson(exchange, 400, Map.of("error", "Unknown action: " + action));
        }
        } catch (Exception e) {
            AIPlayerMod.LOGGER.error("API error in /bot/{}/{}: {}", botName, action, e.getMessage(), e);
            try {
                sendJson(exchange, 500, Map.of("error", e.getMessage() != null ? e.getMessage() : e.getClass().getName()));
            } catch (Exception ignored) {}
        }
    }

    // ── /shop ── (GET = list, POST = add, DELETE = remove)

    private void handleShop(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;

        String method = exchange.getRequestMethod();
        switch (method) {
            case "GET" -> sendJson(exchange, 200, Map.of("items", BotShop.listAll(), "count", BotShop.size()));
            case "POST" -> {
                JsonObject body = readBody(exchange);
                String item = body.get("item").getAsString();
                int price = body.get("price").getAsInt();
                int maxPer = body.has("max_per_purchase") ? body.get("max_per_purchase").getAsInt() : 64;
                String category = body.has("category") ? body.get("category").getAsString() : "general";
                BotShop.add(item, price, maxPer, category);
                sendJson(exchange, 200, Map.of("status", "added", "item", item, "price", price));
            }
            case "DELETE" -> {
                JsonObject body = readBody(exchange);
                String item = body.get("item").getAsString();
                boolean removed = BotShop.remove(item);
                sendJson(exchange, 200, Map.of("status", removed ? "removed" : "not_found", "item", item));
            }
            default -> sendJson(exchange, 405, Map.of("error", "Method not allowed"));
        }
    }

    // ── /enchantments ── (GET = list known enchantments)

    private void handleEnchantments(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if (!"GET".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        sendJson(exchange, 200, Map.of(
                "enchantments", EnchantmentRegistry.listAll(),
                "count", EnchantmentRegistry.size()));
    }

    // ── /transmute ── (GET = list/lookup, POST = register/update, DELETE = remove)

    /**
     * Full item registry — every item the server actually has, modded
     * included. The L2 translation layer resolves bot-emitted item names
     * against this instead of guessing a "minecraft:" namespace.
     *
     * ?namespace=<mod>  restrict to one mod
     * ?query=<substr>   substring filter on id or display name
     */
    private void handleServerItems(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if (!"GET".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
        String ns = params.getOrDefault("namespace", "").toLowerCase();
        String query = params.getOrDefault("query", "").toLowerCase();

        List<String> ids = new ArrayList<>();
        Set<String> namespaces = new java.util.TreeSet<>();
        for (var key : BuiltInRegistries.ITEM.keySet()) {
            String id = key.toString();
            namespaces.add(key.getNamespace());
            if (!ns.isEmpty() && !key.getNamespace().equalsIgnoreCase(ns)) continue;
            if (!query.isEmpty() && !id.toLowerCase().contains(query)) continue;
            ids.add(id);
        }
        java.util.Collections.sort(ids);
        sendJson(exchange, 200, Map.of(
                "items", ids,
                "count", ids.size(),
                "namespaces", new ArrayList<>(namespaces)));
    }

    /**
     * Full structure registry — every structure and structure tag the running
     * server has, modded included.
     *
     * <p>Same reasoning as /server/items: a hand-written list of structure
     * names cannot cover a 300+ mod pack, so L2 resolves against ground truth.
     *
     * ?namespace=&lt;mod&gt;  restrict to one mod
     * ?query=&lt;substr&gt;   substring filter on the id
     */
    private void handleServerStructures(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if (!"GET".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        var server = BotManager.getServer();
        if (server == null) {
            sendJson(exchange, 503, Map.of("error", "Server not ready"));
            return;
        }
        Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
        String ns = params.getOrDefault("namespace", "");
        String query = params.getOrDefault("query", "");

        var future = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
        server.execute(() -> {
            try {
                future.complete(com.sigmastrain.aiplayermod.world.StructureLookup.listAll(
                        server.overworld(),
                        ns.isEmpty() ? null : ns,
                        query.isEmpty() ? null : query));
            } catch (Exception e) {
                future.complete(Map.of("error", String.valueOf(e.getMessage())));
            }
        });
        sendJson(exchange, 200, boundedJoin(future));
    }

    /**
     * A player's TemPad waypoints. ?player=&lt;name&gt; required.
     *
     * <p>Read-back for verification and the dashboard: whether a bot's waypoint
     * actually landed in the device is not something to take on faith.
     */
    /**
     * Agent → mod thought stream. The agent pushes plan/criteria/verdict
     * transitions here; the overlay's Mind tab renders them.
     *
     * Body: {"bot": "...", "type": "...", "text": "..."} — type is an open
     * vocabulary so the agent can add transitions without a mod release.
     */
    private void handleTelemetryEvent(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if ("GET".equals(exchange.getRequestMethod())) {
            // Read-back for verification and the web dashboard: ?bot=<name>
            Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
            String qbot = params.getOrDefault("bot", "");
            List<Map<String, Object>> rows = new ArrayList<>();
            for (var t : com.sigmastrain.aiplayermod.telemetry.TelemetryStore.recent(qbot, 50)) {
                rows.add(Map.of("at", t.atMillis(), "type", t.type(), "text", t.text()));
            }
            sendJson(exchange, 200, Map.of("bot", qbot, "events", rows, "count", rows.size()));
            return;
        }
        if (!"POST".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        JsonObject body = readBody(exchange);
        String bot = body.has("bot") ? body.get("bot").getAsString() : "";
        String type = body.has("type") ? body.get("type").getAsString() : "event";
        String text = body.has("text") ? body.get("text").getAsString() : "";
        if (bot.isEmpty() || text.isEmpty()) {
            sendJson(exchange, 400, Map.of("error", "bot and text required"));
            return;
        }
        com.sigmastrain.aiplayermod.telemetry.TelemetryStore.push(
                bot, type, text.length() > 240 ? text.substring(0, 240) : text);
        sendJson(exchange, 200, Map.of("ok", true));
    }

    /**
     * L4 escalation channel.
     *
     * POST   — agent submits a question: {"id","bot","kind","question","options":[...]}
     * GET    — agent polls an answer:   ?id=<id> → {"answered", "action", "text"}
     *          or lists pending:        (no id) → {"pending": [...]}
     * DELETE — agent withdraws:         {"id"} (timeout / plan died)
     */
    private void handleEscalation(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        switch (exchange.getRequestMethod()) {
            case "POST" -> {
                JsonObject body = readBody(exchange);
                String id = body.has("id") ? body.get("id").getAsString() : "";
                String bot = body.has("bot") ? body.get("bot").getAsString() : "";
                String kind = body.has("kind") ? body.get("kind").getAsString() : "ask";
                String question = body.has("question") ? body.get("question").getAsString() : "";
                if (id.isEmpty() || question.isEmpty()) {
                    sendJson(exchange, 400, Map.of("error", "id and question required"));
                    return;
                }
                List<String> options = new ArrayList<>();
                if (body.has("options")) {
                    for (var el : body.getAsJsonArray("options")) options.add(el.getAsString());
                }
                com.sigmastrain.aiplayermod.telemetry.EscalationStore.submit(
                        id, bot, kind, question, options,
                    body.has("directive") ? body.get("directive").toString() : "");
                AIPlayerMod.LOGGER.info("[L4] escalation from {}: {} ({} options)",
                        bot, question, options.size());
                sendJson(exchange, 200, Map.of("ok", true));
            }
            case "GET" -> {
                Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
                String id = params.getOrDefault("id", "");
                if (id.isEmpty()) {
                    List<Map<String, Object>> rows = new ArrayList<>();
                    for (var e : com.sigmastrain.aiplayermod.telemetry.EscalationStore.pending()) {
                        rows.add(Map.of("id", e.id(), "bot", e.bot(), "kind", e.kind(),
                                "question", e.question(), "options", e.options(), "at", e.atMillis()));
                    }
                    sendJson(exchange, 200, Map.of("pending", rows));
                    return;
                }
                var resp = com.sigmastrain.aiplayermod.telemetry.EscalationStore.takeResponse(id);
                if (resp == null) {
                    sendJson(exchange, 200, Map.of("answered", false));
                } else {
                    sendJson(exchange, 200, Map.of("answered", true,
                            "action", resp.action(), "text", resp.text()));
                }
            }
            case "DELETE" -> {
                JsonObject body = readBody(exchange);
                String id = body.has("id") ? body.get("id").getAsString() : "";
                com.sigmastrain.aiplayermod.telemetry.EscalationStore.withdraw(id);
                sendJson(exchange, 200, Map.of("ok", true));
            }
            case "PUT" -> {
                // The ruling, over HTTP — the web dashboard is the player's
                // phone, and L4 should be answerable from the couch too.
                JsonObject body = readBody(exchange);
                String id = body.has("id") ? body.get("id").getAsString() : "";
                String action = body.has("action") ? body.get("action").getAsString() : "answer";
                String text = body.has("text") ? body.get("text").getAsString() : "";
                boolean ok = com.sigmastrain.aiplayermod.telemetry.EscalationStore
                        .respond(id, action, text);
                sendJson(exchange, 200, Map.of("ok", ok));
            }
            default -> sendJson(exchange, 405, Map.of("error", "Method not allowed"));
        }
    }

    /**
     * Talk channel.
     *
     * POST /telemetry/talk         {"bot","player","text"} — enqueue a message
     *                              (used by the C2S handler AND the dashboard)
     * POST /telemetry/talk/reply   {"bot","text"} — agent posts the L3 reply
     * GET  /telemetry/talk         → {"pending": [...]} (agent poll, consumes)
     * GET  /telemetry/talk?bot=X   → {"history": [...]}
     */
    private void handleTalk(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        String path = exchange.getRequestURI().getPath();
        if ("POST".equals(exchange.getRequestMethod())) {
            JsonObject body = readBody(exchange);
            String bot = body.has("bot") ? body.get("bot").getAsString() : "";
            String text = body.has("text") ? body.get("text").getAsString() : "";
            if (bot.isEmpty() || text.isEmpty()) {
                sendJson(exchange, 400, Map.of("error", "bot and text required"));
                return;
            }
            if (path.endsWith("/reply")) {
                com.sigmastrain.aiplayermod.telemetry.TalkStore.botReply(bot, text);
            } else {
                String player = body.has("player") ? body.get("player").getAsString() : "player";
                com.sigmastrain.aiplayermod.telemetry.TalkStore.playerMessage(bot, player, text);
            }
            sendJson(exchange, 200, Map.of("ok", true));
            return;
        }
        if ("GET".equals(exchange.getRequestMethod())) {
            Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
            String bot = params.getOrDefault("bot", "");
            if (!bot.isEmpty()) {
                List<Map<String, Object>> rows = new ArrayList<>();
                for (var l : com.sigmastrain.aiplayermod.telemetry.TalkStore.history(bot)) {
                    rows.add(Map.of("at", l.atMillis(), "who", l.who(), "text", l.text()));
                }
                sendJson(exchange, 200, Map.of("bot", bot, "history", rows));
            } else {
                List<Map<String, Object>> rows = new ArrayList<>();
                for (var m : com.sigmastrain.aiplayermod.telemetry.TalkStore.drainPending()) {
                    rows.add(Map.of("id", m.id(), "bot", m.bot(),
                            "player", m.player(), "text", m.text()));
                }
                sendJson(exchange, 200, Map.of("pending", rows));
            }
            return;
        }
        sendJson(exchange, 405, Map.of("error", "Method not allowed"));
    }

    /** Agent pushes its directive schemas at startup; GET is the readback
     *  (used by the overlay relay indirectly and by headless verification). */
    private void handleSchemas(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if ("POST".equals(exchange.getRequestMethod())) {
            String raw = new String(exchange.getRequestBody().readAllBytes(),
                    java.nio.charset.StandardCharsets.UTF_8);
            if (raw.isEmpty()) {
                sendJson(exchange, 400, Map.of("error", "empty schema document"));
                return;
            }
            try {
                com.google.gson.JsonParser.parseString(raw); // reject non-JSON loudly
            } catch (Exception e) {
                sendJson(exchange, 400, Map.of("error", "not valid JSON"));
                return;
            }
            com.sigmastrain.aiplayermod.telemetry.SchemaStore.put(raw);
            AIPlayerMod.LOGGER.info("[schemas] agent pushed {} chars, version {}",
                    raw.length(), com.sigmastrain.aiplayermod.telemetry.SchemaStore.version());
            sendJson(exchange, 200, Map.of("ok", true,
                    "version", com.sigmastrain.aiplayermod.telemetry.SchemaStore.version()));
            return;
        }
        if ("GET".equals(exchange.getRequestMethod())) {
            var out = new LinkedHashMap<String, Object>();
            out.put("version", com.sigmastrain.aiplayermod.telemetry.SchemaStore.version());
            out.put("schemas_chars", com.sigmastrain.aiplayermod.telemetry.SchemaStore.json().length());
            sendJson(exchange, 200, out);
            return;
        }
        sendJson(exchange, 405, Map.of("error", "Method not allowed"));
    }

    /** Order queue: GET drains pending (agent), POST reports status back. */
    private void handleOrders(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if ("GET".equals(exchange.getRequestMethod())) {
            List<Map<String, Object>> rows = new ArrayList<>();
            for (var o : com.sigmastrain.aiplayermod.telemetry.OrderStore.drainPending()) {
                rows.add(Map.of("id", o.id(), "bot", o.bot(), "player", o.player(),
                        "kind", o.kind(), "params", o.params(),
                        "fleet", o.fleetId(), "at", o.atMillis()));
            }
            sendJson(exchange, 200, Map.of("pending", rows));
            return;
        }
        if ("POST".equals(exchange.getRequestMethod())) {
            JsonObject body = readBody(exchange);
            String id = body.has("id") ? body.get("id").getAsString() : "";
            String bot = body.has("bot") ? body.get("bot").getAsString() : "";
            String kind = body.has("kind") ? body.get("kind").getAsString() : "";
            String status = body.has("status") ? body.get("status").getAsString() : "";
            String detail = body.has("detail") ? body.get("detail").getAsString() : "";
            if (status.isEmpty()) {
                // No status = a SUBMISSION (dashboard / headless parity with
                // the overlay packet).
                if (bot.isEmpty() || kind.isEmpty()) {
                    sendJson(exchange, 400, Map.of("error", "bot and kind required"));
                    return;
                }
                // params may arrive as a JSON object (dashboard) or as a JSON
                // object STRING (agent squad/fleet fan-out re-injection and
                // overlay parity). Re-serializing a string primitive with
                // .toString() double-encodes it ("{\"...\"}"), which the agent's
                // _order_text later json.loads into a *string* and then .items()
                // crashes on — killing the order-worker thread. Preserve a
                // primitive as its raw string; objects/arrays stay compact JSON.
                String params = "{}";
                if (body.has("params") && !body.get("params").isJsonNull()) {
                    var pe = body.get("params");
                    params = pe.isJsonPrimitive() ? pe.getAsString() : pe.toString();
                }
                String player = body.has("player") ? body.get("player").getAsString() : "api";
                String fleet = body.has("fleet") ? body.get("fleet").getAsString() : "";
                String oid = com.sigmastrain.aiplayermod.telemetry.OrderStore
                        .submit(bot, player, kind, params, fleet);
                sendJson(exchange, oid != null ? 200 : 429,
                        oid != null ? Map.of("ok", true, "id", oid)
                                    : Map.of("ok", false, "error", "order queue full"));
                return;
            }
            if (id.isEmpty() || bot.isEmpty()) {
                sendJson(exchange, 400, Map.of("error", "id, bot, status required"));
                return;
            }
            com.sigmastrain.aiplayermod.telemetry.OrderStore.setStatus(
                    id, bot, kind, status, detail);
            sendJson(exchange, 200, Map.of("ok", true));
            return;
        }
        sendJson(exchange, 405, Map.of("error", "Method not allowed"));
    }

    /** Every AP-bearing ME network — the "pick a network" dropdown data. */
    private void handleMeNetworks(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        var future = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
        BotManager.getServer().execute(() -> {
            try {
                future.complete(com.sigmastrain.aiplayermod.compat.ae2.WirelessME.listNetworks());
            } catch (Exception e) {
                future.complete(List.of());
            }
        });
        sendJson(exchange, 200, Map.of("networks", boundedJoin(future)));
    }

    /** Standing orders: GET = definitions (agent poll); POST = reading/result
     *  report; PUT = create (dashboard parity). */
    private void handleStanding(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if ("DELETE".equals(exchange.getRequestMethod())) {
            String id = parseQuery(exchange.getRequestURI().getQuery()).get("id");
            boolean ok = id != null && com.sigmastrain.aiplayermod.telemetry.StandingStore.delete(id);
            sendJson(exchange, ok ? 200 : 404, Map.of("ok", ok, "id", id == null ? "" : id));
            return;
        }
        if ("GET".equals(exchange.getRequestMethod())) {
            List<Map<String, Object>> rows = new ArrayList<>();
            for (var st : com.sigmastrain.aiplayermod.telemetry.StandingStore.all()) {
                rows.add(Map.of("id", st.id(), "bot", st.bot(),
                        "watchType", st.watchType(), "item", st.item(),
                        "threshold", st.threshold(), "comparator", st.comparator(),
                        "actionKind", st.actionKind(), "actionParams", st.actionParams(),
                        "enabled", st.enabled(), "lastFired", st.lastFired()));
            }
            sendJson(exchange, 200, Map.of("standing", rows));
            return;
        }
        if ("POST".equals(exchange.getRequestMethod())) {
            JsonObject body = readBody(exchange);
            String id = body.has("id") ? body.get("id").getAsString() : "";
            if (id.isEmpty()) {
                sendJson(exchange, 400, Map.of("error", "id required"));
                return;
            }
            com.sigmastrain.aiplayermod.telemetry.StandingStore.report(id,
                    body.has("reading") ? body.get("reading").getAsLong() : -1,
                    body.has("fired_at") ? body.get("fired_at").getAsLong() : null,
                    body.has("result") ? body.get("result").getAsString() : null);
            sendJson(exchange, 200, Map.of("ok", true));
            return;
        }
        if ("PUT".equals(exchange.getRequestMethod())) {
            JsonObject body = readBody(exchange);
            String sid = com.sigmastrain.aiplayermod.telemetry.StandingStore.create(
                    body.get("bot").getAsString(),
                    body.get("watchType").getAsString(),
                    body.has("item") ? body.get("item").getAsString() : "",
                    body.get("threshold").getAsLong(),
                    body.has("comparator") ? body.get("comparator").getAsString() : "gte",
                    body.get("actionKind").getAsString(),
                    body.has("actionParams") ? body.get("actionParams").toString() : "{}");
            sendJson(exchange, sid != null ? 200 : 429,
                    sid != null ? Map.of("ok", true, "id", sid)
                                : Map.of("ok", false, "error", "per-bot cap reached ("
                                        + com.sigmastrain.aiplayermod.telemetry.StandingStore.PER_BOT_CAP + ")"));
            return;
        }
        sendJson(exchange, 405, Map.of("error", "Method not allowed"));
    }

    private void handleTempadList(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        var server = BotManager.getServer();
        if (server == null) {
            sendJson(exchange, 503, Map.of("error", "Server not ready"));
            return;
        }
        Map<String, String> params = parseQuery(exchange.getRequestURI().getQuery());
        String player = params.getOrDefault("player", "");
        if (player.isEmpty()) {
            sendJson(exchange, 400, Map.of("error", "player query parameter required"));
            return;
        }
        var future = new java.util.concurrent.CompletableFuture<Map<String, Object>>();
        server.execute(() -> {
            if (!com.sigmastrain.aiplayermod.compat.TempadBridge.isAvailable()) {
                future.complete(Map.of("available", false,
                        "reason", com.sigmastrain.aiplayermod.compat.TempadBridge.unavailableReason(),
                        "waypoints", List.of()));
                return;
            }
            var profile = com.sigmastrain.aiplayermod.compat.TempadBridge
                    .resolveProfile(server, player);
            if (profile == null) {
                future.complete(Map.of("available", true, "error",
                        "no player named '" + player + "'", "waypoints", List.of()));
                return;
            }
            var rows = com.sigmastrain.aiplayermod.compat.TempadBridge.listWaypoints(profile);
            future.complete(Map.of("available", true, "player", profile.getName(),
                    "waypoints", rows, "count", rows.size()));
        });
        sendJson(exchange, 200, boundedJoin(future));
    }

    private static Map<String, String> parseQuery(String raw) {
        Map<String, String> out = new LinkedHashMap<>();
        if (raw == null || raw.isEmpty()) return out;
        for (String pair : raw.split("&")) {
            int eq = pair.indexOf('=');
            if (eq <= 0) continue;
            try {
                out.put(java.net.URLDecoder.decode(pair.substring(0, eq), StandardCharsets.UTF_8),
                        java.net.URLDecoder.decode(pair.substring(eq + 1), StandardCharsets.UTF_8));
            } catch (Exception ignored) {
            }
        }
        return out;
    }

    private void handleTransmuteNames(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if (!"GET".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        Map<String, String> names = new LinkedHashMap<>();
        for (var entry : TransmuteRegistry.listAll()) {
            String itemId = (String) entry.get("item");
            var rl = ResourceLocation.tryParse(itemId);
            if (rl != null) {
                var item = BuiltInRegistries.ITEM.get(rl);
                if (item != null && item != Items.AIR) {
                    names.put(itemId, item.getDescription().getString());
                }
            }
        }
        // Guns are channelled by gun id (TaCZ) or gun item (SW) — list them so the
        // Channel dropdown / L3 vocab can name them.
        names.putAll(com.sigmastrain.aiplayermod.compat.guns.GunConjure.catalogue());
        sendJson(exchange, 200, Map.of("names", names, "count", names.size()));
    }

    private void handleTransmute(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;

        String method = exchange.getRequestMethod();
        String query = exchange.getRequestURI().getQuery();

        switch (method) {
            case "GET" -> {
                if (query != null && query.contains("item=")) {
                    String itemId = query.split("item=")[1].split("&")[0];
                    var entry = TransmuteRegistry.get(itemId);
                    if (entry != null) {
                        sendJson(exchange, 200, Map.of(
                                "item", entry.itemId(),
                                "xp_cost", entry.xpCost(),
                                "source", entry.source(),
                                "discovered_tick", entry.discoveredTick()));
                    } else {
                        sendJson(exchange, 404, Map.of("error", "Item not in transmute registry: " + itemId));
                    }
                } else {
                    sendJson(exchange, 200, Map.of(
                            "items", TransmuteRegistry.listAll(),
                            "count", TransmuteRegistry.size()));
                }
            }
            case "POST" -> {
                JsonObject body = readBody(exchange);
                String item = body.get("item").getAsString();
                int cost = body.get("xp_cost").getAsInt();
                String source = body.has("source") ? body.get("source").getAsString() : "api";
                TransmuteRegistry.register(item, cost, source, 0);
                sendJson(exchange, 200, Map.of("status", "registered", "item", item, "xp_cost", cost));
            }
            case "DELETE" -> {
                JsonObject body = readBody(exchange);
                String item = body.get("item").getAsString();
                boolean removed = TransmuteRegistry.remove(item);
                sendJson(exchange, 200, Map.of("status", removed ? "removed" : "not_found", "item", item));
            }
            default -> sendJson(exchange, 405, Map.of("error", "Method not allowed"));
        }
    }

    private void handleContainers(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;

        var registry = com.sigmastrain.aiplayermod.brain.ContainerRegistry.get();
        String method = exchange.getRequestMethod();

        switch (method) {
            case "GET" -> {
                sendJson(exchange, 200, Map.of(
                        "containers", registry.toMapList(),
                        "count", registry.size()));
            }
            case "POST" -> {
                JsonObject body = readBody(exchange);
                int x = body.get("x").getAsInt();
                int y = body.get("y").getAsInt();
                int z = body.get("z").getAsInt();
                String dimension = body.has("dimension") ? body.get("dimension").getAsString() : "minecraft:overworld";
                String placedBy = body.has("placed_by") ? body.get("placed_by").getAsString() : "unknown";
                var pos = new net.minecraft.core.BlockPos(x, y, z);
                int id;
                if (body.has("id")) {
                    id = body.get("id").getAsInt();
                    if (id <= 0) {
                        sendJson(exchange, 400, Map.of("error", "id must be a positive integer"));
                        return;
                    }
                    // One atomic registry call: check-and-put plus the read-back decision
                    // under the registry monitor (no get-then-register interleaving, no
                    // read-back outside it). At an occupied position the first id wins:
                    // the response names that existing id; an id held by another
                    // position comes back as -1 -> 409.
                    int stored = registry.registerExplicit(id, pos, dimension, placedBy);
                    if (stored <= 0) {
                        sendJson(exchange, 409, Map.of("error", "id already held by another position", "id", id));
                        return;
                    }
                    id = stored;
                } else {
                    id = registry.register(pos, dimension, placedBy);
                }
                sendJson(exchange, 200, Map.of("status", "registered", "id", id));
            }
            case "DELETE" -> {
                JsonObject body = readBody(exchange);
                int id = body.get("id").getAsInt();
                boolean removed = registry.remove(id);
                sendJson(exchange, 200, Map.of("status", removed ? "removed" : "not_found", "id", id));
            }
            default -> sendJson(exchange, 405, Map.of("error", "Method not allowed"));
        }
    }

    // ── /server/dimensions ──

    private void handleDimensions(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        var server = BotManager.getServer();
        if (server == null) {
            sendJson(exchange, 503, Map.of("error", "Server not ready"));
            return;
        }
        List<String> dims = new ArrayList<>();
        for (var key : server.levelKeys()) {
            dims.add(key.location().toString());
        }
        dims.sort(String::compareTo);
        sendJson(exchange, 200, Map.of("dimensions", dims));
    }

    // ── /server/players ──

    private void handlePlayers(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        var server = BotManager.getServer();
        if (server == null) {
            sendJson(exchange, 503, Map.of("error", "Server not ready"));
            return;
        }
        var future = new java.util.concurrent.CompletableFuture<List<Map<String, Object>>>();
        server.execute(() -> {
            List<Map<String, Object>> players = new ArrayList<>();
            for (var sp : server.getPlayerList().getPlayers()) {
                if (BotManager.getBot(sp.getName().getString()) != null) continue;
                Map<String, Object> p = new java.util.LinkedHashMap<>();
                p.put("name", sp.getName().getString());
                p.put("x", sp.getX());
                p.put("y", sp.getY());
                p.put("z", sp.getZ());
                p.put("dimension", sp.level().dimension().location().toString());
                p.put("gamemode", sp.gameMode.getGameModeForPlayer().getName());
                p.put("health", sp.getHealth());
                players.add(p);
            }
            future.complete(players);
        });
        sendJson(exchange, 200, Map.of("players", boundedJoin(future)));
    }

    // ── /server/mark ──

    /** The operator's marked block — {@code {"marked":true,x,y,z,dimension,player}}
     *  or {@code {"marked":false}}. The agent resolves "the marked area" from
     *  this when a location-taking directive references it. */
    private void handleMark(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if (!"GET".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        sendJson(exchange, 200, com.sigmastrain.aiplayermod.telemetry.MarkStore.toMap());
    }

    /**
     * Coarse-to-fine world query (design §6).
     *
     * <p>POST body: {@code {"targets":["minecraft:oak_log"], "origin":{"x":0,
     * "y":64,"z":0}, "radius":512, "dimension":"minecraft:overworld"}}. Runs on
     * the server thread through {@link #boundedJoin} like every other world
     * observation; an expired bound is the documented 503. At most 8 target
     * ids (more are rejected with 400); radius above 1024 is clamped to 1024
     * and the answer says {@code radius_clamped:true}. The compact 200 body is
     * at most 16,384 bytes through {@link WorldQueryJson}.
     */
    void handleWorldQuery(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        // Every request gets a status: an unexpected failure is a 500 JSON
        // error body, never a dropped connection or a hang (the send-back at
        // 94396a8: a dimension-named request threw inside the handler and the
        // client hung). The handler's own 4xx/5xx answers are sent before any
        // throw, so only a genuinely unexpected exception reaches here.
        try {
            handleWorldQueryInner(exchange);
        } catch (IOException e) {
            throw e;
        } catch (BoundedWait.Timeout e) {
            // The 400 ms route cap (or the shared join timeout) is the
            // documented 503: rethrow it to BoundedHandler, which names the
            // expired bound (timeout_ms 400). Only a genuinely unexpected
            // exception is a 500.
            throw e;
        } catch (RuntimeException e) {
            worldQueryFailure(exchange, e);
        }
    }

    /** The 500 JSON body for an unexpected world_query handler failure. */
    void worldQueryFailure(HttpExchange exchange, RuntimeException e) {
        AIPlayerMod.LOGGER.warn("world_query handler failed: {}", e.toString());
        try {
            sendJson(exchange, 500, Map.of("error", "internal_error",
                    "message", String.valueOf(e.getMessage())));
        } catch (IOException | RuntimeException unanswered) {
            AIPlayerMod.LOGGER.debug("world_query error reply could not be sent: {}", unanswered.toString());
        }
    }

    private void handleWorldQueryInner(HttpExchange exchange) throws IOException {
        if (!"POST".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        JsonObject body = readBody(exchange);
        List<String> targets = new ArrayList<>();
        if (body.has("targets") && body.get("targets").isJsonArray()) {
            for (var el : body.getAsJsonArray("targets")) {
                if (el.isJsonPrimitive()) targets.add(el.getAsString());
            }
        }
        if (targets.isEmpty()) {
            sendJson(exchange, 400, Map.of("error", "targets is required (a non-empty array of block ids)"));
            return;
        }
        if (targets.size() > com.sigmastrain.aiplayermod.worldquery.WorldQueryJson.MAX_TARGETS) {
            Map<String, Object> err = new java.util.LinkedHashMap<>();
            err.put("error", "too_many_targets");
            err.put("message", "at most " + com.sigmastrain.aiplayermod.worldquery.WorldQueryJson.MAX_TARGETS
                    + " target ids per call (got " + targets.size() + ")");
            sendJson(exchange, 400, err);
            return;
        }
        JsonObject origin = body.has("origin") && body.get("origin").isJsonObject()
                ? body.getAsJsonObject("origin") : null;
        if (origin == null || !origin.has("x") || !origin.has("z")) {
            sendJson(exchange, 400, Map.of("error", "origin {x,y,z} is required"));
            return;
        }
        int ox, oy = 64, oz;
        try {
            ox = origin.get("x").getAsInt();
            oz = origin.get("z").getAsInt();
            if (origin.has("y")) oy = origin.get("y").getAsInt();
        } catch (Exception e) {
            sendJson(exchange, 400, Map.of("error", "origin coordinates must be integers"));
            return;
        }
        int requestedRadius = 512;
        if (body.has("radius")) {
            try { requestedRadius = body.get("radius").getAsInt(); }
            catch (Exception e) {
                sendJson(exchange, 400, Map.of("error", "radius must be an integer"));
                return;
            }
        }
        // CoarseQuery clamps the radius itself (shellSequence -> clampRadius)
        // and reports radius_clamped from the requested value; pass the
        // requested radius through so a clamped request is reported as such.
        // The dimension is the request's `dimension` field (a JSON string),
        // not the body object: at 94396a8 body.getAsString() threw on an
        // object, so every request answered from minecraft:overworld or hung.
        String dimension = worldQueryDimension(body);
        dispatchWorldQuery(exchange, dimension, requestedRadius, ox, oz, targets);
    }

    /**
     * Resolve the dimension, run the server-thread call under the 400 ms cap,
     * and answer. Package-private seam: the B1 test overrides it to throw
     * {@link BoundedWait#Timeout} from inside the real handler, proving the
     * handler's catch rethrows the cap expiry to {@link #boundedRoute} (503
     * naming timeout_ms 400) rather than swallowing it into a 500.
     */
    void dispatchWorldQuery(HttpExchange exchange, String dimension, int requestedRadius,
                            int ox, int oz, List<String> targets) throws IOException {
        var server = worldQueryServer();
        if (server == null) {
            sendJson(exchange, 503, Map.of("error", "Server not ready"));
            return;
        }
        var location = net.minecraft.resources.ResourceLocation.tryParse(dimension);
        if (location == null) {
            sendJson(exchange, 404, Map.of("error", "Unknown dimension: " + dimension));
            return;
        }
        var level = worldQueryLevel(server, location);
        if (level == null) {
            sendJson(exchange, 404, Map.of("error", "Unknown dimension: " + dimension));
            return;
        }
        // Task 6.2 (design §12b): the server.execute() task only ISSUES the
        // walk and returns; the HTTP handler thread awaits the walk's future
        // under the single configured timeout value (WORLD_QUERY_CAP_MS, the
        // observation-route bound) and answers 200 or the documented 503.
        var issued = issueWorldQuery(server, level, requestedRadius, ox, oz, targets);
        var walk = issued.walk();
        if (walk == null) {
            throw new BoundedWait.Timeout(WORLD_QUERY_CAP_MS, issued.inProgress() ? "in_progress" : "cut_off");
        }
        awaitAndAnswerWorldQuery(exchange, server, issued);
    }

    /**
     * The second half of {@link #dispatchWorldQuery}: await the issued walk
     * under the cap, record the route walk's accounting (run 9 §12e.5, task
     * 9.6), and write the answer. Package-private seam so the route
     * accounting test drives this exact code with an already-issued walk and
     * a fake exchange (no MinecraftServer in the unit test).
     */
    void awaitAndAnswerWorldQuery(HttpExchange exchange,
                                  net.minecraft.server.MinecraftServer server,
                                  Issued issued) throws IOException {
        var walk = issued.walk();
        var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.Answer answer = null;
        boolean expired = false;
        // Run 11 (design §12f.3, task 10.6): whether the walk had no Outcome at
        // the handler deadline — captured at the deadline, not re-read later.
        boolean noOutcome = false;
        var hop = worldQueryServerExecutor(server);
        try {
            // Run 11 A (design §12f.1, spec "The World Query Handler Waits
            // for the Walk's Own Bounded Answer"): the handler waits until the
            // walk's start (stamped on the issuing thread) + the route bound +
            // the fixed grace for the walk's Outcome. One clock: the walk's
            // own bound ends at start + bound, so the wait outlives it by the
            // grace and the walk's bounded Outcome is read instead of a 503
            // firing before the walk's bound has ended.
            long deadlineNs = walk.startedNs()
                    + (WORLD_QUERY_CAP_MS + com.sigmastrain.aiplayermod.worldquery.WorldQueryService.WALK_OUTCOME_GRACE_MS)
                    * 1_000_000L;
            long remainingNs = deadlineNs - System.nanoTime();
            var outcome = remainingNs > 0L
                    ? walk.future().get(remainingNs, java.util.concurrent.TimeUnit.NANOSECONDS)
                    : walk.future().getNow(null);
            // Apply the walk's queue requests on the server thread: the
            // handler never mutates the store, so hop it to the server thread
            // as a tiny task and do not wait on it (fire-and-forget).
            if (hop != null) {
                hop.execute(() -> svc.applyWalkRequests(issued.store(), walk));
            }
            // Run 11 §12f.3 (task 10.6): walk_ms is recorded once by the
            // worker at completion (QueryEngine.start), whether the handler
            // read the Outcome or not; the route records no second copy.
            answer = outcome == null ? null : outcome.answer();
            // getNow(null) returned null: the deadline passed with no Outcome.
            noOutcome = expired || outcome == null;
        } catch (java.util.concurrent.TimeoutException te) {
            expired = true;
            noOutcome = true;
        } catch (java.util.concurrent.ExecutionException ee) {
            expired = true;
            noOutcome = true;
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
            expired = true;
            noOutcome = !walk.future().isDone();
        }
        // The deadline passed (or the wait was interrupted) without an
        // Outcome. Expiry is evaluated once, at the handler deadline: a walk
        // with no Outcome at that instant is counted once in walks_expired,
        // even if its worker completes afterwards.
        if (expired || answer == null) {
            // The walk produced no Outcome by the handler deadline (start +
            // bound + grace) and is counted once in walks_expired here.
            if (noOutcome) svc.recordWalkExpired(System.nanoTime());
            // Run 13 §12h.3 (task 12.5, lead approved 2026-12-29 10:23Z): a
            // walk that has published a partial answer by the deadline
            // answers 200 with it (marked "partial": true, unfinished shells
            // pending), and expiry stops the walk. The documented 503 is
            // returned only when nothing was walked yet (no partial answer);
            // its reasons stay "in_progress" (a fine read was queued for the
            // tick when the handler gave up) and "cut_off" (the worker was
            // still walking with nothing queued).
            com.sigmastrain.aiplayermod.worldquery.CoarseQuery.Answer partial = walk.partialAnswer();
            boolean inProgress = walk.expire();
            if (partial != null) {
                writeWorldQueryAnswer(exchange, partial);
                return;
            }
            throw new BoundedWait.Timeout(WORLD_QUERY_CAP_MS
                    + com.sigmastrain.aiplayermod.worldquery.WorldQueryService.WALK_OUTCOME_GRACE_MS,
                    inProgress ? "in_progress" : "cut_off");
        }
        writeWorldQueryAnswer(exchange, answer);
    }

    /** Seam: the running server (null in a unit test without a server). */
    net.minecraft.server.MinecraftServer worldQueryServer() {
        return BotManager.getServer();
    }

    /**
     * Seam (run 11, task 10.1): the server-thread hop for the world_query
     * route ({@code server.execute} in production; overridden by the run-11
     * route test with its 50 ms tick driver — a MinecraftServer cannot be
     * constructed in a unit-test JVM). Null when there is no server.
     */
    java.util.concurrent.Executor worldQueryServerExecutor(net.minecraft.server.MinecraftServer server) {
        return server == null ? null : server::execute;
    }

    /** The store and fine match a route walk reads at its level (production: the level's store and fineFor). */
    record WalkInputs(com.sigmastrain.aiplayermod.worldquery.WorldQueryStore store,
                      com.sigmastrain.aiplayermod.worldquery.CoarseQuery.FineMatch fine) {}

    /**
     * Seam (run 11, task 10.1): the level-dependent store/fine lookup of a
     * route walk. Production resolves the level's store and fine match; the
     * run-11 route test overrides it with its store seams (a ServerLevel
     * cannot be constructed in a unit-test JVM).
     */
    WalkInputs worldQueryInputs(net.minecraft.server.level.ServerLevel level, String[] targets) {
        var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
        return new WalkInputs(svc.storeFor(level), svc.fineFor(level, targets));
    }

    /** Seam: resolve the request's dimension against the server (null = unknown). */
    net.minecraft.server.level.ServerLevel worldQueryLevel(net.minecraft.server.MinecraftServer server,
                                                            net.minecraft.resources.ResourceLocation location) {
        var levelKey = net.minecraft.resources.ResourceKey.create(
                net.minecraft.core.registries.Registries.DIMENSION, location);
        return levelKey == null ? null : server.getLevel(levelKey);
    }

    /** The issued world_query walk (null walk = issue failed; inProgress carries the 503 reason). */
    record Issued(com.sigmastrain.aiplayermod.worldquery.QueryEngine.Walk walk,
                  com.sigmastrain.aiplayermod.worldquery.WorldQueryStore store, boolean inProgress) {}

    /**
     * Issue the world_query walk off the server thread (task 6.2, design
     * §12b): the {@code server.execute()} task only starts the walk on a
     * worker over the store's published snapshot and returns — it never waits
     * on the server thread. The HTTP handler thread awaits the walk future
     * under the single configured timeout value. Package-private seam (the
     * B1 test overrides it without a MinecraftServer).
     */
    Issued issueWorldQuery(net.minecraft.server.MinecraftServer server,
                           net.minecraft.server.level.ServerLevel level,
                           int requestedRadius, int ox, int oz, List<String> targets) {
        final int fRadius = requestedRadius;
        final int fOx = ox, fOz = oz;
        final String[] fTargets = targets.toArray(new String[0]);
        // Run 11 A (design §12f.1): the walk's bound origin is stamped here
        // on the issuing (server) thread, before the hop's queue wait — the
        // walk's bound and the handler's wait are on this one clock.
        final long fStartedNs = System.nanoTime();
        var issued = new java.util.concurrent.CompletableFuture<Issued>();
        var hop = worldQueryServerExecutor(server);
        if (hop == null) {
            return new Issued(null, null, false);
        }
        hop.execute(() -> {
            try {
                var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
                var in = worldQueryInputs(level, fTargets);
                issued.complete(issueWalkFor(svc, in.store(), in.fine(), fRadius, fOx, fOz, fTargets, fStartedNs));
            } catch (Exception e) {
                issued.complete(new Issued(null, null, false));
            }
        });
        try {
            // The issue hop is bounded by the issue bound (the walk's origin
            // already ticks), not by a fresh full cap.
            long leftNs = fStartedNs + WORLD_QUERY_CAP_MS * 1_000_000L - System.nanoTime();
            if (leftNs <= 0L) return new Issued(null, null, false);
            return issued.get(leftNs, java.util.concurrent.TimeUnit.NANOSECONDS);
        } catch (Exception e) {
            return new Issued(null, null, false);
        }
    }

    /**
     * The body of the route's {@code server.execute} task (task 6.2, design
     * §12b): issue the walk off-thread and return at once — never waits the
     * walk, never polls or spins. Package-private seam for the server-thread
     * probe without a MinecraftServer.
     */
    Issued issueWalkFor(com.sigmastrain.aiplayermod.worldquery.WorldQueryService svc,
                        com.sigmastrain.aiplayermod.worldquery.WorldQueryStore store,
                        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.FineMatch fine,
                        int radius, int ox, int oz, String[] targets) {
        return issueWalkFor(svc, store, fine, radius, ox, oz, targets, System.nanoTime());
    }

    /**
     * Run 11 A (design §12f.1, task 10.3): issue the walk with its bound
     * origin already stamped on the issuing thread ({@code startedNs}) — the
     * walk's bound and the handler's wait share that clock.
     */
    Issued issueWalkFor(com.sigmastrain.aiplayermod.worldquery.WorldQueryService svc,
                        com.sigmastrain.aiplayermod.worldquery.WorldQueryStore store,
                        com.sigmastrain.aiplayermod.worldquery.CoarseQuery.FineMatch fine,
                        int radius, int ox, int oz, String[] targets, long startedNs) {
        var walk = svc.startStoreOffThread(store, fine, ox, oz, radius, targets,
                com.sigmastrain.aiplayermod.worldquery.WorldQueryService.ROUTE_BOUND_MS, null, startedNs);
        return new Issued(walk, store, false);
    }

    /** Write a world_query answer as the 200 JSON body (or the 413 cap error). */
    void writeWorldQueryAnswer(HttpExchange exchange,
                               com.sigmastrain.aiplayermod.worldquery.CoarseQuery.Answer answer) throws IOException {
        JsonObject out = com.sigmastrain.aiplayermod.worldquery.WorldQueryJson.answer(answer);
        String compact = com.sigmastrain.aiplayermod.worldquery.WorldQueryJson.toCompactJson(out);
        int n = com.sigmastrain.aiplayermod.worldquery.WorldQueryJson.bodyBytes(out);
        if (n > com.sigmastrain.aiplayermod.worldquery.WorldQueryJson.MAX_BODY) {
            sendJson(exchange, 413, Map.of("error", "Answer exceeds the 16,384-byte response cap; narrow the box or ask fewer targets"));
            return;
        }
        byte[] bytes = compact.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(200, bytes.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(bytes);
        }
    }

    /**
     * Wait for the world_query server-thread future under the 400 ms cap.
     * Package-private seam: tests override it to expire the bound without a
     * MinecraftServer (B1 — prove the Timeout thrown at the cap reaches
     * {@link #boundedRoute} as the 503, not the 500).
     */
    <T> T worldQueryJoin(java.util.concurrent.CompletableFuture<T> future) {
        return boundedJoin(future, WORLD_QUERY_CAP_MS);
    }

    /**
     * The dimension id of a world_query request body: the {@code dimension}
     * field when it is a JSON string, {@code minecraft:overworld} when absent
     * or not a string. Never reads the body object itself (the 94396a8 defect:
     * {@code body.getAsString()} threw on an object, so every dimension-named
     * request answered from the overworld or hung).
     */
    static String worldQueryDimension(JsonObject body) {
        if (body != null && body.has("dimension")) {
            var d = body.get("dimension");
            if (d.isJsonPrimitive() && d.getAsJsonPrimitive().isString()) {
                return d.getAsString();
            }
        }
        return "minecraft:overworld";
    }

    /**
     * Opt-in mask-map footprint for a dimension: the bytes of the coarse masks
     * currently held, and the number of cubes. The masks themselves are not in
     * this body (design §6: the route only reports their bytes).
     */
    private void handleWorldQueryIndex(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if (!"GET".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        var server = BotManager.getServer();
        if (server == null) {
            sendJson(exchange, 503, Map.of("error", "Server not ready"));
            return;
        }
        sendJson(exchange, 200, com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get()
                .index(server));
    }

    // ── Bot sight: POST /api/sight (openspec/changes/bot-sight, api-http) ──

    /**
     * Bot sight route (openspec/changes/bot-sight, api-http "Bot Sight Route"):
     * "what block kinds are around this origin out to a radius, with nearest
     * position/distance and a rough count" from the world-query coarse map,
     * under the same handler contract as {@code POST /api/world_query} (the
     * same 400 ms walk bound, the 50 ms grace, fine reads in the shared
     * per-tick budget, the walk off the server thread; no timeout is widened).
     */
    void handleSight(HttpExchange exchange) throws IOException {
        if (!checkAuth(exchange)) return;
        if (!"POST".equals(exchange.getRequestMethod())) {
            sendJson(exchange, 405, Map.of("error", "Method not allowed"));
            return;
        }
        JsonObject body = readBodyStrict(exchange);
        if (body == null) {
            sendJson(exchange, 400, Map.of("error", "malformed JSON body"));
            return;
        }
        // origin: {x,y,z} or [x,y,z], required.
        int ox, oy, oz;
        try {
            int[] origin = sightOrigin(body);
            if (origin == null) {
                sendJson(exchange, 400, Map.of("error", "origin {x,y,z} or [x,y,z] is required"));
                return;
            }
            ox = origin[0]; oy = origin[1]; oz = origin[2];
        } catch (Exception e) {
            sendJson(exchange, 400, Map.of("error", "origin coordinates must be three integers"));
            return;
        }
        // radius: required integer >= 1; above 128 is clamped (reported).
        if (!body.has("radius") || !body.get("radius").isJsonPrimitive()
                || !body.getAsJsonPrimitive("radius").isNumber()) {
            sendJson(exchange, 400, Map.of("error", "radius is required (an integer >= 1)"));
            return;
        }
        int requestedRadius;
        try {
            double rv = body.get("radius").getAsDouble();
            if (rv != Math.rint(rv)) {
                sendJson(exchange, 400, Map.of("error", "radius must be an integer"));
                return;
            }
            requestedRadius = (int) rv;
        } catch (Exception e) {
            sendJson(exchange, 400, Map.of("error", "radius must be an integer"));
            return;
        }
        if (requestedRadius < 1) {
            sendJson(exchange, 400, Map.of("error", "radius must be at least 1"));
            return;
        }
        int top = com.sigmastrain.aiplayermod.worldquery.SightQuery.DEFAULT_TOP;
        if (body.has("top")) {
            try {
                top = body.get("top").getAsInt();
            } catch (Exception e) {
                sendJson(exchange, 400, Map.of("error", "top must be an integer"));
                return;
            }
            top = Math.max(1, Math.min(com.sigmastrain.aiplayermod.worldquery.SightQuery.MAX_TOP, top));
        }
        String dimension = worldQueryDimension(body);
        dispatchSight(exchange, dimension, requestedRadius, top, ox, oy, oz);
    }

    /** Parse a sight origin from the body: {x,y,z} or [x,y,z]; null when absent/malformed. */
    static int[] sightOrigin(JsonObject body) {
        if (body == null || !body.has("origin")) return null;
        var o = body.get("origin");
        if (o.isJsonArray()) {
            var a = o.getAsJsonArray();
            if (a.size() != 3) return null;
            for (var e : a) if (!e.isJsonPrimitive() || !e.getAsJsonPrimitive().isNumber()) return null;
            return new int[]{a.get(0).getAsInt(), a.get(1).getAsInt(), a.get(2).getAsInt()};
        }
        if (o.isJsonObject()) {
            var j = o.getAsJsonObject();
            if (!j.has("x") || !j.has("y") || !j.has("z")) return null;
            for (String k : new String[]{"x", "y", "z"}) {
                var v = j.get(k);
                if (!v.isJsonPrimitive() || !v.getAsJsonPrimitive().isNumber()) return null;
            }
            return new int[]{j.get("x").getAsInt(), j.get("y").getAsInt(), j.get("z").getAsInt()};
        }
        return null;
    }

    /** Strict body read: null on a malformed/empty body (the sight route 400s). */
    private JsonObject readBodyStrict(HttpExchange exchange) {
        try (InputStream is = exchange.getRequestBody()) {
            String body = new String(is.readAllBytes(), StandardCharsets.UTF_8);
            if (body.isBlank()) return null;
            return JsonParser.parseString(body).getAsJsonObject();
        } catch (Exception e) {
            return null;
        }
    }

    void dispatchSight(HttpExchange exchange, String dimension, int requestedRadius, int top,
                       int ox, int oy, int oz) throws IOException {
        var server = worldQueryServer();
        if (server == null) {
            sendJson(exchange, 503, Map.of("error", "Server not ready"));
            return;
        }
        var location = net.minecraft.resources.ResourceLocation.tryParse(dimension);
        if (location == null) {
            sendJson(exchange, 400, Map.of("error", "Unknown dimension: " + dimension));
            return;
        }
        var level = worldQueryLevel(server, location);
        if (level == null) {
            sendJson(exchange, 400, Map.of("error", "Unknown dimension: " + dimension));
            return;
        }
        var issued = issueSight(server, level, requestedRadius, top, ox, oy, oz);
        var walk = issued.walk();
        if (walk == null) {
            AIPlayerMod.LOGGER.info("bot_sight trace=1 outcome=issue-failed origin=({},{},{}) radius={} in_progress={}",
                    ox, oy, oz, requestedRadius, issued.inProgress());
            throw new BoundedWait.Timeout(WORLD_QUERY_CAP_MS, issued.inProgress() ? "in_progress" : "cut_off");
        }
        awaitAndAnswerSight(exchange, server, issued);
    }

    /** The issued sight walk (null walk = issue failed; inProgress carries the 503 reason). */
    record IssuedSight(com.sigmastrain.aiplayermod.worldquery.SightQuery.SightWalk walk,
                       com.sigmastrain.aiplayermod.worldquery.WorldQueryStore store,
                       boolean inProgress) {}

    /** Seam: the level-dependent store/kind-probe lookup of a sight walk. */
    com.sigmastrain.aiplayermod.worldquery.SightQuery.KindProbe sightProbe(
            net.minecraft.server.level.ServerLevel level) {
        return com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get().sightProbeFor(level);
    }

    /** Seam: the store a sight walk reads for a level. */
    com.sigmastrain.aiplayermod.worldquery.WorldQueryStore sightStore(
            net.minecraft.server.level.ServerLevel level) {
        return com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get().storeFor(level);
    }

    /** Issue the sight walk off the server thread (same hop as world_query). */
    IssuedSight issueSight(net.minecraft.server.MinecraftServer server,
                           net.minecraft.server.level.ServerLevel level,
                           int requestedRadius, int top, int ox, int oy, int oz) {
        final long startedNs = System.nanoTime();
        var issued = new java.util.concurrent.CompletableFuture<IssuedSight>();
        var hop = worldQueryServerExecutor(server);
        if (hop == null) return new IssuedSight(null, null, false);
        hop.execute(() -> {
            try {
                var svc = com.sigmastrain.aiplayermod.worldquery.WorldQueryService.get();
                var store = sightStore(level);
                var probe = sightProbe(level);
                var walk = svc.startSightOffThread(store, probe, ox, oy, oz, requestedRadius, top,
                        WORLD_QUERY_CAP_MS, null, startedNs);
                issued.complete(new IssuedSight(walk, store, false));
            } catch (Exception e) {
                issued.complete(new IssuedSight(null, null, false));
            }
        });
        try {
            long leftNs = startedNs + WORLD_QUERY_CAP_MS * 1_000_000L - System.nanoTime();
            if (leftNs <= 0L) return new IssuedSight(null, null, false);
            return issued.get(leftNs, java.util.concurrent.TimeUnit.NANOSECONDS);
        } catch (Exception e) {
            return new IssuedSight(null, null, false);
        }
    }

    /** Await the issued sight walk under the cap + grace, publish partial, or 503. */
    void awaitAndAnswerSight(HttpExchange exchange, net.minecraft.server.MinecraftServer server,
                             IssuedSight issued) throws IOException {
        var walk = issued.walk();
        long deadlineNs = walk.startedNs()
                + (WORLD_QUERY_CAP_MS + com.sigmastrain.aiplayermod.worldquery.WorldQueryService.WALK_OUTCOME_GRACE_MS)
                * 1_000_000L;
        long remainingNs = deadlineNs - System.nanoTime();
        com.sigmastrain.aiplayermod.worldquery.SightQuery.Answer answer = null;
        try {
            answer = remainingNs > 0L
                    ? walk.future().get(remainingNs, java.util.concurrent.TimeUnit.NANOSECONDS)
                    : walk.future().getNow(null);
        } catch (java.util.concurrent.TimeoutException | java.util.concurrent.ExecutionException te) {
            answer = null;
        } catch (InterruptedException ie) {
            Thread.currentThread().interrupt();
            answer = walk.future().getNow(null);
        }
        if (answer == null) {
            // The await found no answer: the walk either expired its own
            // bound (published a partial — the partial-publish path) or was
            // still parked when the grace ran out (expire() cancels it; a
            // partial published before the cancel is still answerable).
            var partial = walk.partialAnswer();
            boolean inProgress = walk.expire();
            var trace = walk.trace();
            long waitedMs = (System.nanoTime() - walk.startedNs()) / 1_000_000L;
            if (partial != null) {
                traceSight("expired-with-partial", issued, partial, trace, "in_progress=" + inProgress
                        + " waited_ms=" + waitedMs + " partial=published");
                writeSightAnswer(exchange, partial);
                return;
            }
            traceSight("timeout", issued, null, trace, "in_progress=" + inProgress
                    + " waited_ms=" + waitedMs + " partial=null");
            throw new BoundedWait.Timeout(WORLD_QUERY_CAP_MS
                    + com.sigmastrain.aiplayermod.worldquery.WorldQueryService.WALK_OUTCOME_GRACE_MS,
                    inProgress ? "in_progress" : "cut_off");
        }
        traceSight("answer", issued, answer, walk.trace(),
                "waited_ms=" + (System.nanoTime() - walk.startedNs()) / 1_000_000L);
        writeSightAnswer(exchange, answer);
    }

    /**
     * The sight handler's debug trace (one INFO line per answered or failed
     * request): how the request ended, the walk's lifecycle (path, outcome,
     * phase, wait, stop, end text), the request shape and how long it waited.
     * Position and radius only — never headers or the API key.
     */
    void traceSight(String outcome, IssuedSight issued,
                    com.sigmastrain.aiplayermod.worldquery.SightQuery.Answer answer,
                    java.util.Map<String, Object> trace, String detail) {
        var walk = issued.walk();
        if (walk == null) return;
        AIPlayerMod.LOGGER.info("{}", sightTraceLine(outcome, walk, answer, trace, detail));
    }

    /** The sight trace line: outcome, request, walk lifecycle, detail (no headers, no key). */
    static String sightTraceLine(String outcome, com.sigmastrain.aiplayermod.worldquery.SightQuery.SightWalk walk,
                                 com.sigmastrain.aiplayermod.worldquery.SightQuery.Answer answer,
                                 java.util.Map<String, Object> trace, String detail) {
        Object end = trace.get(com.sigmastrain.aiplayermod.worldquery.SightQuery.TRACE_END);
        return String.format(
                "bot_sight trace=1 outcome=%s origin=(%d,%d,%d) radius=%d path=%s walk=%s wait=%s end=[%s] kinds=%s counts=%s unloaded=%s partial=%s %s",
                outcome, walk.originX(), walk.originY(), walk.originZ(), walk.requestedRadius(),
                trace.getOrDefault(com.sigmastrain.aiplayermod.worldquery.SightQuery.TRACE_WALK_PATH, "?"),
                trace.getOrDefault(com.sigmastrain.aiplayermod.worldquery.SightQuery.TRACE_WALK_OUTCOME, "?"),
                trace.getOrDefault(com.sigmastrain.aiplayermod.worldquery.SightQuery.TRACE_BATCH_WAIT, "?"),
                end != null ? end : "none",
                answer != null ? answer.kinds().size()
                        : com.sigmastrain.aiplayermod.worldquery.SightQuery.traceField(end, "kinds"),
                com.sigmastrain.aiplayermod.worldquery.SightQuery.traceField(end, "counts"),
                answer != null ? answer.ringUnloaded()
                        : com.sigmastrain.aiplayermod.worldquery.SightQuery.traceField(end, "unloaded"),
                answer != null ? answer.partial()
                        : com.sigmastrain.aiplayermod.worldquery.SightQuery.traceField(end, "partial"),
                detail);
    }

    /** Write a sight answer as the 200 JSON body (at most 8,192 bytes). */
    void writeSightAnswer(HttpExchange exchange,
                          com.sigmastrain.aiplayermod.worldquery.SightQuery.Answer answer) throws IOException {
        JsonObject out = com.sigmastrain.aiplayermod.worldquery.SightJson.answer(answer);
        String compact = com.sigmastrain.aiplayermod.worldquery.WorldQueryJson.toCompactJson(out);
        byte[] bytes = compact.getBytes(StandardCharsets.UTF_8);
        if (bytes.length > com.sigmastrain.aiplayermod.worldquery.SightJson.MAX_BODY) {
            sendJson(exchange, 413, Map.of("error", "sight answer exceeds the 8,192-byte response cap"));
            return;
        }
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(200, bytes.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(bytes);
        }
    }

    // ── Helpers ──

    private JsonObject readBody(HttpExchange exchange) {
        try (InputStream is = exchange.getRequestBody()) {
            String body = new String(is.readAllBytes(), StandardCharsets.UTF_8);
            if (body.isBlank()) return new JsonObject();
            return JsonParser.parseString(body).getAsJsonObject();
        } catch (Exception e) {
            return new JsonObject();
        }
    }

    private void sendJson(HttpExchange exchange, int status, Object data) throws IOException {
        sendJson(exchange, status, data, gson);
    }

    private void sendJson(HttpExchange exchange, int status, Object data, Gson serializer)
            throws IOException {
        String json = serializer.toJson(data);
        byte[] bytes = json.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json");
        exchange.sendResponseHeaders(status, bytes.length);
        try (OutputStream os = exchange.getResponseBody()) {
            os.write(bytes);
        }
    }

    private void sendJson(HttpExchange exchange, int status, Map<String, Object> data) throws IOException {
        sendJson(exchange, status, (Object) data);
    }

}
