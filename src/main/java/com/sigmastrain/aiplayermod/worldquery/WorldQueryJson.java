package com.sigmastrain.aiplayermod.worldquery;

import com.google.gson.Gson;
import com.google.gson.GsonBuilder;
import com.google.gson.JsonArray;
import com.google.gson.JsonNull;
import com.google.gson.JsonObject;

import java.util.Map;

/**
 * The wire format of {@code POST /api/world_query} (design §6): compact JSON
 * by the route's own serializer, at most {@link #MAX_BODY} bytes for a valid
 * call (≤ 8 targets, ≤ 6 shells).
 */
public final class WorldQueryJson {

    /** At most this many target ids per call; more are rejected with 400. */
    public static final int MAX_TARGETS = 8;
    /** The compact answer body is at most this many bytes. */
    public static final int MAX_BODY = 16_384;

    /** Serializes JSON nulls: the wire shape (design §6) carries {@code nearest: null},
     *  and plain {@code Gson} would drop every JsonNull member. */
    private static final Gson GSON = new GsonBuilder().serializeNulls().create();

    private WorldQueryJson() {}

    /** Build the 200 body for an answer. */
    public static JsonObject answer(CoarseQuery.Answer ans) {
        JsonObject root = new JsonObject();
        JsonObject targets = new JsonObject();
        for (Map.Entry<String, CoarseQuery.TargetResult> e : ans.targets().entrySet()) {
            targets.add(e.getKey(), target(e.getValue()));
        }
        root.add("targets", targets);
        JsonObject bytes = new JsonObject();
        bytes.addProperty("plain", ans.plainBytes());
        root.add("bytes", bytes);
        root.addProperty("ms", ans.ms());
        root.addProperty("radius_clamped", ans.radiusClamped());
        // Run 13 §12h.3: a partial answer says so explicitly, so a caller
        // never reads nearest:null in it as "absent".
        if (ans.partial()) root.addProperty("partial", true);
        return root;
    }

    private static JsonObject target(CoarseQuery.TargetResult tr) {
        JsonObject o = new JsonObject();
        if (tr.nearest() == null) {
            o.add("nearest", JsonNull.INSTANCE);
        } else {
            JsonObject n = new JsonObject();
            n.addProperty("x", tr.nearest().x());
            n.addProperty("y", tr.nearest().y());
            n.addProperty("z", tr.nearest().z());
            n.addProperty("dist", round1(tr.nearest().dist()));
            n.addProperty("shell", tr.nearest().shell());
            addSource(n, tr.nearest());
            o.add("nearest", n);
        }
        o.addProperty("hits", tr.hits());
        o.addProperty("first_shell", tr.firstShell() >= 0 && tr.firstShell() < tr.shells().size()
                ? tr.shells().get(tr.firstShell()).radius() : -1);
        JsonArray shells = new JsonArray();
        int shellUnloaded = 0;
        int shellUnloadedMixed = 0;
        int shellNeverGenerated = 0;
        int shellUnreadable = 0;
        int last = tr.shells().isEmpty() ? -1 : tr.shells().get(tr.shells().size() - 1).radius();
        for (CoarseQuery.ShellHit sh : tr.shells()) {
            JsonObject s = new JsonObject();
            s.addProperty("radius", sh.radius());
            if (sh.pending()) {
                s.add("nearest", JsonNull.INSTANCE);
                s.addProperty("hits", 0);
                s.addProperty("unloaded", sh.unloaded());
                if (sh.neverGenerated() > 0) s.addProperty("never_generated", sh.neverGenerated());
                if (sh.unreadable() > 0) s.addProperty("unreadable", sh.unreadable());
                s.addProperty("bytes", 0);
                s.addProperty("ms", 0);
                s.addProperty("built", false);
                s.addProperty("pending", true);
                shells.add(s);
                continue;
            }
            if (sh.nearest() == null) {
                s.add("nearest", JsonNull.INSTANCE);
            } else {
                JsonObject n = new JsonObject();
                n.addProperty("x", sh.nearest().x());
                n.addProperty("y", sh.nearest().y());
                n.addProperty("z", sh.nearest().z());
                n.addProperty("dist", round1(sh.nearest().dist()));
                addSource(n, sh.nearest());
                s.add("nearest", n);
            }
            s.addProperty("hits", sh.hits());
            s.addProperty("unloaded", sh.unloaded());
            if (sh.unloadedMixed() > 0) s.addProperty("unloaded_mixed", sh.unloadedMixed());
            if (sh.neverGenerated() > 0) s.addProperty("never_generated", sh.neverGenerated());
            if (sh.unreadable() > 0) s.addProperty("unreadable", sh.unreadable());
            s.addProperty("bytes", sh.bytes());
            s.addProperty("ms", sh.ms());
            // Run 13c: a shell the walk cut off mid-scan was recorded built=false
            // (pending=false): serialize its real flag, never a hardcoded true.
            s.addProperty("built", sh.built());
            if (sh.radius() == last) {
                shellUnloaded += sh.unloaded();
                shellUnloadedMixed += sh.unloadedMixed();
                shellNeverGenerated += sh.neverGenerated();
                shellUnreadable += sh.unreadable();
            }
            shells.add(s);
        }
        o.add("shells", shells);
        // ring.unloaded is the last (widest) shell's unloaded count: the whole extent.
        o.addProperty("ring.unloaded", shellUnloaded);
        if (shellUnloadedMixed > 0) o.addProperty("ring.unloaded_mixed", shellUnloadedMixed);
        if (shellNeverGenerated > 0) o.addProperty("ring.never_generated", shellNeverGenerated);
        if (shellUnreadable > 0) o.addProperty("ring.unreadable", shellUnreadable);
        o.addProperty("built", tr.built());
        return o;
    }

    /** The 400 body for a request that named more than {@link #MAX_TARGETS} target ids. */
    public static JsonObject tooManyTargets(int given) {
        JsonObject o = new JsonObject();
        o.addProperty("error", "too_many_targets");
        o.addProperty("message", "at most " + MAX_TARGETS + " target ids per call (got " + given + ")");
        return o;
    }

    /** Serialize compact JSON. */
    /** Bot sight: the same compact serializer for the {@code /api/sight} body. */
    public static String sightToCompactJson(JsonObject o) {
        return toCompactJson(o);
    }

    public static String toCompactJson(JsonObject o) {
        return GSON.toJson(o);
    }

    /** UTF-8 byte length of a serialized answer body. */
    public static int bodyBytes(JsonObject o) {
        return toCompactJson(o).getBytes(java.nio.charset.StandardCharsets.UTF_8).length;
    }

    private static double round1(double d) {
        return Math.round(d * 10.0) / 10.0;
    }

    /**
     * Mark a hit confirmed from an unloaded chunk's saved data (run 9 §12e.1):
     * {@code "source": "saved"}, possibly stale. A live-read hit carries no
     * source field (the normal case; the body stays as it was).
     */
    private static void addSource(JsonObject nearest, CoarseQuery.Hit hit) {
        if (hit.fromSaved()) nearest.addProperty("source", "saved");
    }
}
