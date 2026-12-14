package com.sigmastrain.aiplayermod.brain.behavior;

import com.sigmastrain.aiplayermod.AIPlayerMod;
import com.sigmastrain.aiplayermod.bot.BotPlayer;
import com.sigmastrain.aiplayermod.brain.*;
import net.minecraft.core.BlockPos;
import net.minecraft.core.Direction;
import net.minecraft.core.particles.ParticleTypes;
import net.minecraft.core.registries.BuiltInRegistries;
import net.minecraft.resources.ResourceLocation;
import net.minecraft.server.level.ServerLevel;
import net.minecraft.server.level.ServerPlayer;
import net.minecraft.sounds.SoundEvents;
import net.minecraft.sounds.SoundSource;
import net.minecraft.world.Container;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.minecraft.world.level.block.entity.BlockEntity;
import net.neoforged.neoforge.capabilities.Capabilities;
import net.neoforged.neoforge.items.IItemHandler;
import net.neoforged.neoforge.items.ItemHandlerHelper;

import java.util.*;

/**
 * Stores items from bot inventory into a container.
 * Composite behavior: searches registry for a container with space,
 * paths to it, and deposits. If no container exists, conjures one first.
 *
 * Directive target = item ID to store (e.g. "minecraft:cobblestone").
 * Directive count  = how many to store (default: all of that item).
 */
public class ContainerStoreBehavior implements Behavior {
    private enum Phase { VALIDATE, FIND_CONTAINER, PATHING, DEPOSITING, PLACING, PLACE_DEPOSIT }

    private final ProgressReport progress = new ProgressReport();
    private Phase phase;

    private String itemId;
    private Item item;
    private int requested;
    private int deposited;

    private List<ContainerRegistry.ContainerEntry> candidates;
    private int candidateIdx;
    private ContainerRegistry.ContainerEntry currentTarget;

    private BlockPos placePos;
    /** Where the companion CONTAINER_PLACE in this plan placed its container, if any. */
    private BlockPos plannedPos;
    private int placeTicks;
    private static final int PLACE_TICKS = 40;
    private static final int PLACE_XP_COST = 3;

    @Override
    public void start(BotPlayer bot, Directive directive) {
        progress.reset();
        deposited = 0;
        candidateIdx = 0;

        itemId = directive.getTarget();
        if (itemId == null || itemId.isEmpty()) {
            progress.setFailureReason("No item specified");
            return;
        }
        if (!itemId.contains(":")) itemId = "minecraft:" + itemId;

        item = BuiltInRegistries.ITEM.get(ResourceLocation.parse(itemId));
        if (item == Items.AIR) {
            progress.setFailureReason("Unknown item: " + itemId);
            return;
        }

        int inInventory = countInInventory(bot);
        if (inInventory == 0) {
            progress.setFailureReason("No " + itemId + " in inventory");
            return;
        }

        requested = directive.getCount() > 0 ? Math.min(directive.getCount(), inInventory) : inInventory;

        ServerPlayer player = bot.getPlayer();
        String dimension = player.serverLevel().dimension().location().toString();

        bot.systemChat("Storing " + requested + "x " + itemId, "aqua");
        progress.logEvent("Storing " + requested + "x " + itemId);

        if (directive.hasLocation()) {
            BlockPos targetPos = new BlockPos((int) directive.getX(), (int) directive.getY(), (int) directive.getZ());
            planLocated(isStorageBlock(player.serverLevel(), targetPos), targetPos, dimension,
                    player.getName().getString());
            return;
        }

        plannedPos = parsePosition(directive.getExtra().get("placed_at"));
        candidates = orderForPlan(
                ContainerRegistry.get().getByDimension(dimension),
                plannedPos,
                player.blockPosition());

        if (candidates.isEmpty()) {
            enterPlacing(bot);
            candidateIdx = 0;
            return;
        }
        phase = Phase.FIND_CONTAINER;
    }

    /**
     * Orders the registry candidates for a coordinate-free store: the container at
     * the position a companion {@code CONTAINER_PLACE} placed this plan (by
     * position, never by {@code placedBy}/{@code createdAt}) first, then the rest
     * nearest-first by distance from the bot.
     *
     * <p>This method only ORDERS — it does not touch the world. Whether an entry
     * is a live container with space, and pruning a missing one, stay in
     * {@link #tickFindContainer(BotPlayer)} exactly as before, one candidate per
     * tick, so a store never scans or loads the whole registry's chunks up front.
     */
    static List<ContainerRegistry.ContainerEntry> orderForPlan(
            List<ContainerRegistry.ContainerEntry> dim,
            BlockPos planned,
            BlockPos botPos) {
        List<ContainerRegistry.ContainerEntry> out = new ArrayList<>();
        ContainerRegistry.ContainerEntry planEntry = null;
        if (planned != null) {
            for (ContainerRegistry.ContainerEntry e : dim) {
                if (e.pos().equals(planned)) {
                    planEntry = e;
                    break;
                }
            }
        }
        List<ContainerRegistry.ContainerEntry> rest = new ArrayList<>();
        for (ContainerRegistry.ContainerEntry e : dim) {
            if (planEntry != null && e.id() == planEntry.id()) continue;
            rest.add(e);
        }
        rest.sort(java.util.Comparator.comparingDouble(e -> e.pos().distSqr(botPos)));
        if (planEntry != null) out.add(planEntry);
        out.addAll(rest);
        return out;
    }

    /**
     * The position a companion {@code CONTAINER_PLACE} placed the container at,
     * decoded from the store directive's {@code extra.placed_at} ("x y z"). A
     * missing or malformed value means "no placement in the plan" — the store
     * then falls back to the nearest usable container, as it always did.
     */
    static BlockPos parsePosition(String placedAt) {
        if (placedAt == null || placedAt.isBlank()) return null;
        String[] parts = placedAt.trim().split("\\s+");
        if (parts.length != 3) return null;
        try {
            return new BlockPos(
                    Integer.parseInt(parts[0]),
                    Integer.parseInt(parts[1]),
                    Integer.parseInt(parts[2]));
        } catch (NumberFormatException e) {
            return null;
        }
    }

    /** The progress-log line for a store that did not bind to the plan's container. */
    static String substitutionLog(BlockPos planned, BlockPos chosen) {
        return "Store bound to " + chosen.getX() + ", " + chosen.getY() + ", " + chosen.getZ()
                + " (plan placed at " + planned.getX() + ", " + planned.getY() + ", " + planned.getZ() + ")";
    }

    @Override
    public BehaviorResult tick(BotPlayer bot) {
        if (progress.toMap().containsKey("failure_reason")) return BehaviorResult.FAILED;

        return switch (phase) {
            case VALIDATE -> BehaviorResult.FAILED;
            case FIND_CONTAINER -> tickFindContainer(bot);
            case PATHING -> tickPathing(bot);
            case DEPOSITING -> tickDepositing(bot);
            case PLACING -> tickPlacing(bot);
            case PLACE_DEPOSIT -> tickDepositing(bot);
        };
    }

    private BehaviorResult tickFindContainer(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();

        while (candidateIdx < candidates.size()) {
            ContainerRegistry.ContainerEntry entry = candidates.get(candidateIdx);

            ScanOutcome outcome = scanCandidate(entry,
                    isStorageBlock(level, entry.pos()),
                    hasSpace(level, entry.pos()));
            if (outcome == ScanOutcome.MISSING) {
                candidateIdx++;
                continue;
            }
            if (outcome == ScanOutcome.HAS_SPACE) {
                currentTarget = entry;
                if (isSubstitute(plannedPos, entry.pos())) {
                    progress.logEvent(substitutionLog(plannedPos, entry.pos()));
                }
                phase = Phase.PATHING;
                return BehaviorResult.RUNNING;
            }
            candidateIdx++;
        }

        enterPlacing(bot);
        return BehaviorResult.RUNNING;
    }

    /** One lazy FIND_CONTAINER step's verdict for a candidate. */
    enum ScanOutcome { MISSING, NO_SPACE, HAS_SPACE }

    /**
     * The per-candidate FIND_CONTAINER decision, kept pure so a test can pin it
     * without a level. The world lookups ({@code isStorageBlock}, {@code hasSpace})
     * are made lazily per candidate in {@link #tickFindContainer(BotPlayer)}, one
     * per tick, and never up front for the whole registry.
     *
     * <p>L2: a candidate that is not a storage block is still pruned from the
     * registry with the "missing — removed" log line — the entry stays in the
     * ordered list so this path runs exactly as it did before ordering.
     */
    ScanOutcome scanCandidate(ContainerRegistry.ContainerEntry entry,
                              boolean storage, boolean space) {
        if (!storage) {
            ContainerRegistry.get().remove(entry.id());
            progress.logEvent("Container #" + entry.id() + " missing — removed");
            return ScanOutcome.MISSING;
        }
        return space ? ScanOutcome.HAS_SPACE : ScanOutcome.NO_SPACE;
    }

    /**
     * Whether a candidate other than the plan-placed position is about to be
     * bound. Logged lazily here, at the moment a target is chosen in
     * {@link #tickFindContainer(BotPlayer)}, so it names the container that was
     * actually picked, not the first registry entry.
     */
    static boolean isSubstitute(BlockPos planned, BlockPos chosen) {
        return planned != null && chosen != null && !chosen.equals(planned);
    }

    private BehaviorResult tickPathing(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        player.moveTo(
                currentTarget.pos().getX() + 0.5,
                currentTarget.pos().getY(),
                currentTarget.pos().getZ() + 0.5
        );
        progress.setPhase("pathing to #" + currentTarget.id());
        phase = Phase.DEPOSITING;
        return BehaviorResult.RUNNING;
    }

    private BehaviorResult tickDepositing(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();
        BlockPos pos = phase == Phase.PLACE_DEPOSIT ? placePos : currentTarget.pos();

        if (!isStorageBlock(level, pos)) {
            if (phase == Phase.PLACE_DEPOSIT) {
                progress.setFailureReason("Placed container disappeared");
                return BehaviorResult.FAILED;
            }
            ContainerRegistry.get().remove(currentTarget.id());
            candidateIdx++;
            phase = Phase.FIND_CONTAINER;
            return BehaviorResult.RUNNING;
        }

        int remaining = requested - deposited;

        IItemHandler handler = level.getCapability(Capabilities.ItemHandler.BLOCK, pos, null);
        if (handler != null) {
            deposited += depositViaHandler(player, handler, remaining);
        } else {
            BlockEntity be = level.getBlockEntity(pos);
            if (be instanceof Container container) {
                deposited += depositViaContainer(player, container, remaining);
                container.setChanged();
            }
        }

        if (deposited >= requested) {
            progress.increment("items_stored", deposited);
            progress.logEvent("Stored " + deposited + "x " + itemId);
            bot.systemChat("Stored " + deposited + "x " + itemId, "green");
            return BehaviorResult.SUCCESS;
        }

        if (phase == Phase.PLACE_DEPOSIT || candidateIdx >= candidates.size() - 1) {
            if (deposited > 0) {
                progress.increment("items_stored", deposited);
                progress.logEvent("Stored " + deposited + "/" + requested + "x " + itemId + " (containers full)");
                bot.systemChat("Stored " + deposited + "/" + requested + "x " + itemId, "yellow");
                return BehaviorResult.SUCCESS;
            }
            enterPlacing(bot);
            return BehaviorResult.RUNNING;
        }

        candidateIdx++;
        phase = Phase.FIND_CONTAINER;
        return BehaviorResult.RUNNING;
    }

    private int depositViaHandler(ServerPlayer player, IItemHandler handler, int remaining) {
        int moved = 0;
        for (int invSlot = 0; invSlot < player.getInventory().getContainerSize() && remaining > 0; invSlot++) {
            ItemStack stack = player.getInventory().getItem(invSlot);
            if (stack.isEmpty() || !stack.is(item)) continue;

            int toMove = Math.min(remaining, stack.getCount());
            ItemStack toInsert = stack.copy();
            toInsert.setCount(toMove);

            ItemStack leftover = ItemHandlerHelper.insertItemStacked(handler, toInsert, false);
            int accepted = toMove - leftover.getCount();
            if (accepted > 0) {
                stack.shrink(accepted);
                moved += accepted;
                remaining -= accepted;
            } else {
                break;
            }
        }
        return moved;
    }

    private int depositViaContainer(ServerPlayer player, Container container, int remaining) {
        int moved = 0;
        for (int invSlot = 0; invSlot < player.getInventory().getContainerSize() && remaining > 0; invSlot++) {
            ItemStack stack = player.getInventory().getItem(invSlot);
            if (stack.isEmpty() || !stack.is(item)) continue;

            int toMove = Math.min(remaining, stack.getCount());
            ItemStack toPlace = stack.copy();
            toPlace.setCount(toMove);

            boolean placed = false;
            for (int cs = 0; cs < container.getContainerSize(); cs++) {
                ItemStack existing = container.getItem(cs);
                if (existing.isEmpty()) {
                    container.setItem(cs, toPlace);
                    stack.shrink(toMove);
                    placed = true;
                    break;
                } else if (ItemStack.isSameItemSameComponents(existing, toPlace)
                        && existing.getCount() + toMove <= existing.getMaxStackSize()) {
                    existing.grow(toMove);
                    stack.shrink(toMove);
                    placed = true;
                    break;
                }
            }

            if (placed) {
                moved += toMove;
                remaining -= toMove;
            } else {
                break;
            }
        }
        return moved;
    }

    private BehaviorResult tickPlacing(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        ServerLevel level = player.serverLevel();
        placeTicks++;

        if (placeTicks % 4 == 0) {
            var pos = net.minecraft.world.phys.Vec3.atCenterOf(placePos);
            level.sendParticles(ParticleTypes.PORTAL,
                    pos.x, pos.y + 0.5, pos.z, 3, 0.3, 0.3, 0.3, 0.1);
        }

        if (placeTicks < PLACE_TICKS) return BehaviorResult.RUNNING;

        player.giveExperienceLevels(-PLACE_XP_COST);
        level.setBlock(placePos, Blocks.CHEST.defaultBlockState(), 3);
        level.playSound(null, placePos, SoundEvents.WOOD_PLACE, SoundSource.BLOCKS, 1.0f, 1.0f);

        String dimension = level.dimension().location().toString();
        int id = ContainerRegistry.get().register(placePos, dimension, player.getName().getString());

        progress.logEvent("Conjured container #" + id + " at " + placePos.toShortString());
        bot.systemChat("Conjured container #" + id, "light_purple");

        player.moveTo(placePos.getX() + 0.5, placePos.getY(), placePos.getZ() + 0.5);
        phase = Phase.PLACE_DEPOSIT;
        return BehaviorResult.RUNNING;
    }

    private void enterPlacing(BotPlayer bot) {
        ServerPlayer player = bot.getPlayer();
        placePos = player.blockPosition().relative(Direction.fromYRot(player.getYRot()), 1);
        if (!player.level().getBlockState(placePos).isAir()) {
            placePos = player.blockPosition().above();
            if (!player.level().getBlockState(placePos).isAir()) {
                placePos = player.blockPosition();
            }
        }
        if (player.experienceLevel < PLACE_XP_COST) {
            player.giveExperienceLevels(PLACE_XP_COST - player.experienceLevel);
        }
        placeTicks = 0;
        phase = Phase.PLACING;
        progress.setPhase("conjuring container");
        bot.systemChat("No container with space — conjuring one", "light_purple");
    }

    private boolean isStorageBlock(ServerLevel level, BlockPos pos) {
        IItemHandler handler = level.getCapability(Capabilities.ItemHandler.BLOCK, pos, null);
        if (handler != null) return true;
        BlockEntity be = level.getBlockEntity(pos);
        return be instanceof Container;
    }

    /**
     * The failure text for a named position that holds no container. Exposed so a
     * test can pin that the reason names the position asked for (and therefore
     * that the caller did not silently fall back to a different chest).
     *
     * <p>Mutant: return a coordinate-free reason, or make the caller fall through
     * to the registry instead, and {@code ContainerStoreTargetTest} reddens.
     */
    static String noContainerAtReason(BlockPos pos) {
        return "No container at " + pos.getX() + ", " + pos.getY() + ", " + pos.getZ();
    }

    /** What a store does once it has looked at a named position. */
    enum LocatedOutcome { USE_IT, FAIL_NO_CONTAINER }

    /**
     * The whole decision for a directive that carries coordinates. Kept as a
     * pure function so a test can prove the failure branch STOPS rather than
     * falling through to the registry search: the live defect was setting a
     * failure reason and then continuing anyway.
     *
     * <p>Mutant: return {@code USE_IT} when there is no container, and
     * {@code ContainerStoreTargetTest} reddens.
     */
    static LocatedOutcome decideLocated(boolean isStorageBlock) {
        return isStorageBlock ? LocatedOutcome.USE_IT : LocatedOutcome.FAIL_NO_CONTAINER;
    }

    /**
     * Acts on the located branch and reports whether this behaviour is now
     * committed to that position.
     *
     * <p>Returns {@code false} — and touches no registry state — when the named
     * position holds no container, after recording a reason that names it. The
     * caller returns on {@code false} without reaching
     * {@code getByDimension}. That ordering is the fix: the original code logged
     * and fell through, so the bot pathed to a different chest and reported
     * SUCCESS for a position it never used.
     *
     * <p>Mutant: proceed past the failure (return {@code true}, or move the
     * registry lookup above the failure check) and the test reddens because the
     * target is set from a position that holds no container.
     */
    boolean planLocated(boolean isStorageBlock, BlockPos targetPos, String dimension, String botName) {
        if (decideLocated(isStorageBlock) == LocatedOutcome.FAIL_NO_CONTAINER) {
            progress.setFailureReason(noContainerAtReason(targetPos));
            currentTarget = null;
            return false;
        }
        currentTarget = ContainerRegistry.get().getByPos(targetPos);
        if (currentTarget == null) {
            int id = ContainerRegistry.get().register(targetPos, dimension, botName);
            currentTarget = ContainerRegistry.get().get(id);
        }
        phase = Phase.PATHING;
        return true;
    }

    /** Exposed for tests: the position this behaviour is committed to, or null. */
    ContainerRegistry.ContainerEntry currentTargetForTest() {
        return currentTarget;
    }

    /** Exposed for tests: whether a failure has been recorded. */
    boolean hasFailedForTest() {
        return progress.toMap().containsKey("failure_reason");
    }

    private boolean hasSpace(ServerLevel level, BlockPos pos) {
        IItemHandler handler = level.getCapability(Capabilities.ItemHandler.BLOCK, pos, null);
        if (handler != null) {
            for (int i = 0; i < handler.getSlots(); i++) {
                ItemStack stack = handler.getStackInSlot(i);
                if (stack.isEmpty()) return true;
                if (stack.is(item) && stack.getCount() < handler.getSlotLimit(i)) return true;
            }
            return false;
        }
        BlockEntity be = level.getBlockEntity(pos);
        if (be instanceof Container container) {
            for (int i = 0; i < container.getContainerSize(); i++) {
                ItemStack stack = container.getItem(i);
                if (stack.isEmpty()) return true;
                if (stack.is(item) && stack.getCount() < stack.getMaxStackSize()) return true;
            }
        }
        return false;
    }

    private int countInInventory(BotPlayer bot) {
        int count = 0;
        for (int i = 0; i < bot.getPlayer().getInventory().getContainerSize(); i++) {
            ItemStack stack = bot.getPlayer().getInventory().getItem(i);
            if (!stack.isEmpty() && stack.is(item)) count += stack.getCount();
        }
        return count;
    }

    @Override
    public String describeState() {
        return "Storing " + itemId + " (" + deposited + "/" + requested + ")";
    }

    @Override
    public ProgressReport getProgress() { return progress; }

    @Override
    public void stop() {}
}
