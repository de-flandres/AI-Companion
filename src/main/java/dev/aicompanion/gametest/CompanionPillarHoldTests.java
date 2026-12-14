package dev.aicompanion.gametest;

import dev.aicompanion.AICompanionMod;
import dev.aicompanion.entity.CompanionEntity;
import dev.aicompanion.entity.CompanionEvents;
import dev.aicompanion.entity.CompanionPillar;
import net.minecraft.core.BlockPos;
import net.minecraft.gametest.framework.GameTest;
import net.minecraft.gametest.framework.GameTestHelper;
import net.minecraft.world.entity.item.ItemEntity;
import net.minecraft.world.item.Item;
import net.minecraft.world.item.ItemStack;
import net.minecraft.world.item.Items;
import net.minecraft.world.level.block.Blocks;
import net.neoforged.neoforge.gametest.GameTestHolder;
import net.neoforged.neoforge.gametest.PrefixGameTestTemplate;

import java.util.List;

/** A column held for the drop it was the way to, and a climb held for a fight: the hold ends, the climb goes on. */
@GameTestHolder(AICompanionMod.MOD_ID)
@PrefixGameTestTemplate(false)
public final class CompanionPillarHoldTests {
    private static int count(CompanionEntity companion, Item item) {
        int have = 0;
        for (int slot = 0; slot < companion.getContainerSize(); slot++) if (companion.getItem(slot).is(item)) have += companion.getItem(slot).getCount();
        return have;
    }

public static void aStandHeldForItsDropComesDownOnceTheDropIsTaken(GameTestHelper h) {
        for (int x = 0; x < 32; x++) for (int z = 0; z < 32; z++) h.setBlock(new BlockPos(x, 0, z), Blocks.STONE);
        CompanionEntity c = h.spawn(AICompanionMod.COMPANION.get(), 16, 1, 16);
        var owner = h.makeMockServerPlayerInLevel();
        owner.teleportTo(c.getX() - 3, c.getY(), c.getZ() - 3);
        c.setOwnerId(owner.getUUID());
        owner.getPersistentData().putUUID("aicompanion:canonical_companion", c.getUUID());
        CompanionEvents.getOwnedCompanion(owner);
        c.setSearchRadius(16);
        c.setItem(0, new ItemStack(Items.COBBLESTONE, 16));
        c.setItem(1, new ItemStack(Items.STONE_PICKAXE));
        int stone = count(c, Items.COBBLESTONE);
        long begun = h.getTick();
        boolean[] stood = {false}, claimed = {false};
        ItemEntity[] drop = {null};
        h.onEachTick(() -> {
            if (!stood[0]) {
                if (c.temporaryPillar().tickUp(2) == CompanionPillar.Outcome.READY) stood[0] = true;
                return;
            }
            if (!claimed[0]) {
                claimed[0] = true;
                // The drop of the fight lies on the stand's own top, within his reach: the column standing is the way to it.
                drop[0] = new ItemEntity(h.getLevel(), c.getX(), c.getY() + .6, c.getZ(), new ItemStack(Items.ROTTEN_FLESH));
                drop[0].setPickUpDelay(0);
                h.assertTrue(h.getLevel().addFreshEntity(drop[0]), "The drop of the fight was not added");
                c.claimDrops(List.of(drop[0]));
                // The goal that raised the stand asks for the descent while the column is held for that drop.
                c.temporaryPillar().requestCleanupAfterFight();
                h.assertTrue(c.temporaryPillar().isHeld() && c.getTemporarySupportCount() == 2,
                        "The stand was not held for the drop: held " + c.temporaryPillar().isHeld()
                                + ", supports " + c.getTemporarySupportCount() + ", recovering " + c.isRecoveringSupports()
                                + ", drop at " + drop[0].blockPosition().toShortString() + ", he at " + c.blockPosition().toShortString());
                return;
            }
            h.assertTrue(c.isAlive(), "Died while the stand waited for its drop");
            if (drop[0] != null && drop[0].isAlive()) {
                h.assertTrue(c.getTemporarySupportCount() > 0 && c.temporaryPillar().isHeld(),
                        "The stand came down before the drop was in his bag: supports " + c.getTemporarySupportCount()
                                + ", held " + c.temporaryPillar().isHeld() + ", recovering " + c.isRecoveringSupports()
                                + ", drop at " + drop[0].blockPosition().toShortString() + " onGround " + drop[0].onGround()
                                + ", he at " + c.blockPosition().toShortString() + ", pending " + c.hasPendingLoot());
                return;
            }
            h.assertTrue(h.getTick() - begun < 850, "The drop is gone but the stand is still there: supports "
                    + c.getTemporarySupportCount() + ", recovering " + c.isRecoveringSupports() + ", held " + c.temporaryPillar().isHeld()
                    + ", onGround " + c.onGround() + ", cobblestone " + count(c, Items.COBBLESTONE) + " of " + stone
                    + ", he at " + c.blockPosition().toShortString());
            if (c.getTemporarySupportCount() == 0 && !c.isRecoveringSupports() && c.onGround() && count(c, Items.COBBLESTONE) >= stone) h.succeed();
        });
    }

public static void aFightHoldsTheClimbAndTheClimbGoesOnAfterIt(GameTestHelper h) {
        for (int x = 0; x < 32; x++) for (int z = 0; z < 32; z++) h.setBlock(new BlockPos(x, 0, z), Blocks.STONE);
        CompanionEntity c = h.spawn(AICompanionMod.COMPANION.get(), 16, 1, 16);
        var owner = h.makeMockServerPlayerInLevel();
        owner.teleportTo(c.getX() - 3, c.getY(), c.getZ() - 3);
        c.setOwnerId(owner.getUUID());
        owner.getPersistentData().putUUID("aicompanion:canonical_companion", c.getUUID());
        CompanionEvents.getOwnedCompanion(owner);
        c.setSearchRadius(16);
        c.setItem(0, new ItemStack(Items.DIRT, 16));
        c.setItem(1, new ItemStack(Items.STONE_PICKAXE));
        // Beside the column line: a block in the column's own cells is no clear column to plan from. The pillar takes absolute
        // cells, the helper's setBlock relative ones.
        BlockPos relative = new BlockPos(17, 7, 16);
        BlockPos block = h.absolutePos(relative);
        h.setBlock(relative, Blocks.PUMPKIN);
        var zombie = h.spawn(net.minecraft.world.entity.EntityType.ZOMBIE, 19, 1, 16);
        zombie.setNoAi(true);
        int[] stage = {0};
        int[] pausedTicks = {0};
        boolean[] spent = {false};
        boolean[] climbedInFight = {false};
        int[] refused = {0};
        String[] why = {""};
        h.onEachTick(() -> {
            zombie.setHealth(zombie.getMaxHealth());
            switch (stage[0]) {
                case 0 -> {
                    c.setTarget(zombie);
                    var out = c.temporaryPillar().tickToward(block, false, 8);
                    h.assertTrue(out == CompanionPillar.Outcome.WORKING, "The climb went on in a fight: " + out
                            + ", supports " + c.getTemporarySupportCount() + ", target " + c.getTarget());
                    h.assertTrue(c.getTemporarySupportCount() == 0, "A support was laid in a fight: " + c.getTemporarySupportCount());
                    h.assertTrue(c.temporaryPillar().waitingForFight(), "The column does not know it waits for a fight");
                    if (h.getTick() >= 40) stage[0] = 1;
                }
                case 1 -> {
                    // The foe stays alive: the pause must be spent after its bound, and the column then climbs with the foe there.
                    c.setTarget(zombie);
                    var out = c.temporaryPillar().tickToward(block, false, 8);
                    if (c.temporaryPillar().waitingForFight()) pausedTicks[0]++;
                    else if (pausedTicks[0] >= 800) spent[0] = true;
                    h.assertTrue(pausedTicks[0] <= 1100, "The pause outlived its bound: " + pausedTicks[0]);
                    climbedInFight[0] |= spent[0] && c.getTemporarySupportCount() > 0;
                    if (spent[0] && c.getTemporarySupportCount() > 0) { zombie.discard(); c.setTarget(null); stage[0] = 2; }
                }
                case 2 -> {
                    var out = c.temporaryPillar().tickToward(block, false, 8);
                    if (out == CompanionPillar.Outcome.READY) { stage[0] = 3; h.succeed(); }
                    else if (out == CompanionPillar.Outcome.FAILED) { refused[0]++; why[0] = c.temporaryPillar().failureReason(); }
                    h.assertTrue(refused[0] < 60, "The climb never went on after the fight: " + why[0]
                            + ", supports " + c.getTemporarySupportCount() + ", at " + c.blockPosition());
                }
                default -> { }
            }
        });
    }
}
