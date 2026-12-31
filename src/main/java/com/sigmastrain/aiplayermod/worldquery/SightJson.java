package com.sigmastrain.aiplayermod.worldquery;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonObject;

/**
 * The wire format of {@code POST /api/sight} (openspec/changes/bot-sight,
 * api-http Bot Sight Route): compact JSON by the route's own serializer, at
 * most {@link #MAX_BODY} bytes for a valid call.
 *
 * <p>Body: {@code {kinds:[{kind, nearest:{x,y,z,dist}, count}], partial,
 * radius_clamped, ring:{unloaded}, ms, bytes:{plain}}}. A kind without a
 * confirmed nearest fine hit is not emitted.
 */
public final class SightJson {

    /** The compact sight answer body is at most this many bytes. */
    public static final int MAX_BODY = SightQuery.MAX_BODY;
    /** At most this many kind entries (the answer never reports more than 12). */
    public static final int MAX_KINDS = SightQuery.MAX_TOP;

    private static final Gson GSON = new GsonBuilder().serializeNulls().create();

    private SightJson() {}

    /** Build the 200 body for a sight answer. */
    public static JsonObject answer(SightQuery.Answer ans) {
        JsonObject root = new JsonObject();
        JsonArray kinds = new JsonArray();
        for (SightQuery.Kind h : ans.kinds()) {
            JsonObject o = new JsonObject();
            o.addProperty("kind", h.kind());
            JsonObject n = new JsonObject();
            n.addProperty("x", h.x());
            n.addProperty("y", h.y());
            n.addProperty("z", h.z());
            n.addProperty("dist", round1(h.dist()));
            o.add("nearest", n);
            o.addProperty("count", h.count());
            kinds.add(o);
        }
        root.add("kinds", kinds);
        if (ans.partial()) root.addProperty("partial", true);
        if (ans.radiusClamped()) root.addProperty("radius_clamped", true);
        JsonObject ring = new JsonObject();
        ring.addProperty("unloaded", ans.unloadedCubes());
        root.add("ring", ring);
        root.addProperty("ms", ans.ms());
        JsonObject bytes = new JsonObject();
        bytes.addProperty("plain", bodyBytes(ans));
        root.add("bytes", bytes);
        return root;
    }

    /** The compact JSON of a sight answer. */
    public static String toCompactJson(SightQuery.Answer ans) {
        return GSON.toJson(answer(ans));
    }

    /** Byte length of the compact body for a sight answer (before the bytes field is filled). */
    public static int bodyBytes(SightQuery.Answer ans) {
        // The bytes.plain figure is the compact body's length; compute it on
        // the answer without the bytes field (the field is a report, not a
        // self-reference — 0 is a placeholder that keeps the length stable).
        return toCompactJsonForBytes(ans).getBytes(java.nio.charset.StandardCharsets.UTF_8).length;
    }

    private static String toCompactJsonForBytes(SightQuery.Answer ans) {
        JsonObject root = new JsonObject();
        JsonArray kinds = new JsonArray();
        for (SightQuery.Kind h : ans.kinds()) {
            JsonObject o = new JsonObject();
            o.addProperty("kind", h.kind());
            JsonObject n = new JsonObject();
            n.addProperty("x", h.x());
            n.addProperty("y", h.y());
            n.addProperty("z", h.z());
            n.addProperty("dist", round1(h.dist()));
            o.add("nearest", n);
            o.addProperty("count", h.count());
            kinds.add(o);
        }
        root.add("kinds", kinds);
        if (ans.partial()) root.addProperty("partial", true);
        if (ans.radiusClamped()) root.addProperty("radius_clamped", true);
        JsonObject ring = new JsonObject();
        ring.addProperty("unloaded", ans.unloadedCubes());
        root.add("ring", ring);
        root.addProperty("ms", ans.ms());
        return GSON.toJson(root);
    }

    private static double round1(double d) {
        return Math.round(d * 10.0) / 10.0;
    }
}
