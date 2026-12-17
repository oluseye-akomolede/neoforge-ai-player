package com.sigmastrain.aiplayermod.brain;

import net.minecraft.core.BlockPos;
import net.minecraft.resources.ResourceKey;
import net.minecraft.world.level.Level;

import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Thread-safe shared registry of bot-placed containers.
 * L1 behaviors read/write this in-memory map; L2 agent persists to PostgreSQL.
 * Exposed via HTTP API so the Python agent can sync on startup.
 */
public class ContainerRegistry {
    private static final ContainerRegistry INSTANCE = new ContainerRegistry();

    public static ContainerRegistry get() { return INSTANCE; }

    private final ConcurrentHashMap<Integer, ContainerEntry> containers = new ConcurrentHashMap<>();
    private final AtomicInteger nextId = new AtomicInteger(1);

    /**
     * One entry per position + dimension: an occupied position keeps its
     * existing id (no new entry, no mint); a free position mints {@code nextId++}.
     * The lookup and the put are one atomic step (synchronized), so two API
     * threads cannot both mint for the same position. Package-private monitor
     * shared with {@link #registerWithId}.
     */
    public synchronized int register(BlockPos pos, String dimension, String placedBy) {
        ContainerEntry existing = findAt(pos, dimension);
        if (existing != null) return existing.id();
        int id = nextId.getAndIncrement();
        containers.put(id, new ContainerEntry(id, pos, dimension, placedBy, System.currentTimeMillis()));
        return id;
    }

    /**
     * Atomic check-and-put for an explicit id (the DB's id for a synced row, or
     * the mod's own mint). Stays {@code void} (base signature): the caller reads
     * the registry back with {@link #get(int)} to tell "stored at this
     * position" from "id held by another position" (the HTTP handler answers
     * 409 for the latter). Rules:
     * <ul>
     *   <li>{@code id <= 0} is a no-op (never an entry, never a key);</li>
     *   <li>an occupied position keeps the first id (no second entry); the
     *       requested id is still honoured for {@code nextId}
     *       ({@code max(current, id + 1)});</li>
     *   <li>a free position stores the entry under {@code id} only when no
     *       other position already holds {@code id}; otherwise the registry is
     *       unchanged;</li>
     *   <li>on success {@code nextId} is raised to at least {@code id + 1}, so a
     *       startup sync (which posts every DB row) lifts the counter past the
     *       DB max and the next {@link #register} mints above it.</li>
     * </ul>
     */
    public synchronized void registerWithId(int id, BlockPos pos, String dimension, String placedBy) {
        if (id <= 0) return;
        ContainerEntry existingAtPos = findAt(pos, dimension);
        if (existingAtPos != null) {
            // First id wins; the requested id still lifts the counter.
            nextId.updateAndGet(current -> Math.max(current, id + 1));
            return;
        }
        if (containers.containsKey(id)) {
            // id already held by a different position: registry unchanged.
            return;
        }
        containers.put(id, new ContainerEntry(id, pos, dimension, placedBy, System.currentTimeMillis()));
        nextId.updateAndGet(current -> Math.max(current, id + 1));
    }

    /**
     * Atomic check-and-put for an explicit id, with the outcome returned from
     * the same monitor: the stored id when the position is occupied by
     * {@code id} or free (the entry is stored under {@code id}), or -1 when
     * {@code id} is held by a different position. Callers (the HTTP handler)
     * answer 409 for -1 and 200 with the returned id otherwise; nothing is
     * read back outside the monitor, so another thread cannot interleave.
     * Delegates to {@link #registerWithId} so the two never drift.
     */
    public synchronized int registerExplicit(int id, BlockPos pos, String dimension, String placedBy) {
        if (id <= 0) return -1;
        registerWithId(id, pos, dimension, placedBy);
        ContainerEntry atPos = findAt(pos, dimension);
        return atPos != null ? atPos.id() : -1;
    }

    /** The entry at a position + dimension, or null. Caller holds the monitor. */
    private ContainerEntry findAt(BlockPos pos, String dimension) {
        for (ContainerEntry e : containers.values()) {
            if (e.pos().equals(pos) && e.dimension().equals(dimension)) return e;
        }
        return null;
    }

    /** Atomically remove the entry under {@code id}. */
    public synchronized boolean remove(int id) {
        return containers.remove(id) != null;
    }

    public ContainerEntry get(int id) {
        return containers.get(id);
    }

    public ContainerEntry getByPos(BlockPos pos) {
        for (ContainerEntry e : containers.values()) {
            if (e.pos().equals(pos)) return e;
        }
        return null;
    }

    public List<ContainerEntry> getAll() {
        return new ArrayList<>(containers.values());
    }

    public List<ContainerEntry> getByDimension(String dimension) {
        List<ContainerEntry> result = new ArrayList<>();
        for (ContainerEntry e : containers.values()) {
            if (e.dimension().equals(dimension)) result.add(e);
        }
        return result;
    }

    public List<ContainerEntry> getRandom(String dimension, int count) {
        List<ContainerEntry> dimContainers = getByDimension(dimension);
        if (dimContainers.size() <= count) return dimContainers;
        Collections.shuffle(dimContainers);
        return dimContainers.subList(0, count);
    }

    public int size() { return containers.size(); }

    public synchronized void clear() { containers.clear(); }

    /** Test seam: reset the id counter (a fresh mod process / a fresh fixture). */
    public void resetNextIdForTest(int value) { nextId.set(value); }


    public List<Map<String, Object>> toMapList() {
        List<Map<String, Object>> list = new ArrayList<>();
        for (ContainerEntry e : containers.values()) {
            list.add(e.toMap());
        }
        return list;
    }

    public record ContainerEntry(int id, BlockPos pos, String dimension, String placedBy, long createdAt) {
        public Map<String, Object> toMap() {
            Map<String, Object> map = new LinkedHashMap<>();
            map.put("id", id);
            map.put("x", pos.getX());
            map.put("y", pos.getY());
            map.put("z", pos.getZ());
            map.put("dimension", dimension);
            map.put("placed_by", placedBy);
            map.put("created_at", createdAt);
            return map;
        }
    }
}
