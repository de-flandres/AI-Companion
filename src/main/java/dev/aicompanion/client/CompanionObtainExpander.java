package dev.aicompanion.client;

import dev.aicompanion.entity.CompanionEntity;
import net.minecraft.server.level.ServerLevel;

import java.util.List;
import java.util.Set;

/** Turns an obtain_item into the steps that get the item, resolving leaves, beds and groups against the companion and the world. */
final class CompanionObtainExpander {
    private CompanionObtainExpander() { }

    static CompanionPlanRunner.Expansion expand(CompanionEntity companion, PlannedAction action, boolean newOnly, boolean ownBuilds, Set<String> barren) {
        // The bag that meets the order is the answer whatever tree stands by: sixteen oak leaves beside a spruce are not cut
        // from the spruce (the owner, 17.11). «Листва» is no item of its own: else the leaf block of a tree he can really
        // gather from, whatever species grows here (CompanionLeaves).
        ServerLevel level = (ServerLevel) companion.level();
        if ("obtain_item".equals(action.type()) && action.count() == dev.aicompanion.entity.CompanionWork.ALL_VISIBLE) {
            var counts = dev.aicompanion.entity.CompanionGroupLookup.visibleCounts(companion, action.item());
            counts.entrySet().removeIf(entry -> entry.getValue() <= 0);
            if (counts.isEmpty()) return new CompanionPlanRunner.Expansion(List.of(), "Не нашёл рядом подходящих блоков.");
            // «Все такие блоки»: only the blocks that stand, of every member of the kind, with no craft ahead of them.
            List<PlannedAction> all = new java.util.ArrayList<>();
            for (var entry : counts.entrySet()) {
                all.add(new PlannedAction("gather_block", 0, entry.getValue(), entry.getKey()));
                all.add(new PlannedAction("verify_item", 0, entry.getValue(), entry.getKey()));
            }
            return new CompanionPlanRunner.Expansion(List.copyOf(all), null);
        }
        int asked = action.count();
        boolean family = dev.aicompanion.entity.CompanionLeaves.isFamily(action.item());
        // A leaf order is leaves of any kind, whatever species the order named: the bag that meets it answers, else the
        // species named when its leaves can be come at, else the leaves of any other tree or hedge about (any #minecraft:leaves).
        boolean leafOrder = family || dev.aicompanion.entity.CompanionLeaves.isLeaf(action.item());
        boolean newOnlyOrder = newOnly && !leafOrder && !"minecraft:obsidian".equals(action.item());
        String item = leafOrder ? dev.aicompanion.entity.CompanionLeaves.inBag(companion, asked) : action.item();
        boolean byTheBag = item != null;
        if (item == null) item = leafOrder ? dev.aicompanion.entity.CompanionLeaves.leafTarget(companion, level, action.item(), Math.max(1, asked - dev.aicompanion.entity.CompanionLeaves.carried(companion)))
                : dev.aicompanion.entity.CompanionLeaves.resolve(companion, level, action.item());
        // A species the order named that no other tree or hedge about answers is left to the chain: it says what it sees
        // («Рядом не вижу …»), as it did before the leaves of any kind were tried.
        if (item == null) item = dev.aicompanion.entity.CompanionLeaves.resolve(companion, level, action.item());
        // Nothing to take and not enough carried: the reason and the count he holds — never a flat refusal that hides the part he did bring.
        if (item == null) return new CompanionPlanRunner.Expansion(List.of(), dev.aicompanion.entity.CompanionLeaves.refusal(companion, level, asked));
        // «Кровать» of no colour is the bed the bag makes or holds, rather than a sheep sought for white wool (BEDCR).
        item = dev.aicompanion.entity.CompanionBeds.forBag(companion, item, asked);
        if (item != null && item.startsWith("#")) {
            String member = dev.aicompanion.entity.CompanionGroupLookup.memberOf(companion, item, Math.max(1, asked));
            if (member == null) return new CompanionPlanRunner.Expansion(List.of(), "Не понял, какой предмет нужен.");
            item = member;
        }
        // A bag of several kinds meets the leaf order as one count: the check counts them all, and no tree is cut for it.
        if (byTheBag && dev.aicompanion.entity.CompanionLeaves.isFamily(item))
            return new CompanionPlanRunner.Expansion(List.of(
                    new PlannedAction("verify_item", 0, asked, dev.aicompanion.entity.CompanionLeaves.FAMILY)), null);
        // A leaf order short of its count takes only the part the bag lacks — the leaves of every kind he carries count
        // toward it — and is checked as one count of leaves, not as the species of the tree he came at.
        String check = item;
        int need = asked;
        if (leafOrder && !byTheBag) {
            need = asked - dev.aicompanion.entity.CompanionLeaves.carried(companion) + companion.carriedCount(item);
            check = dev.aicompanion.entity.CompanionLeaves.FAMILY;
        }
        var plan = companion.obtainPlan(item, need, newOnlyOrder, ownBuilds, barren);
        if (plan.refused()) return new CompanionPlanRunner.Expansion(List.of(), dev.aicompanion.entity.CompanionLookAround.told(companion, item, plan.refusal()));
        List<PlannedAction> steps = new java.util.ArrayList<>();
        // A crown above every stand cell is climbed on soil he digs himself: the dirt for the column comes first, and
        // «дай земли» is left for a world with no soil about him (the owner, 18.11: «до листвы не достану — дай земли»
        // over dirt he could dig). Sized for the leaves the order will come at, not only the first: a stair that serves part
        // of a crown still needs the soil for the far leaves (19.11).
        int soil = dev.aicompanion.entity.CompanionLeaves.isLeaf(item)
                ? dev.aicompanion.entity.CompanionLeaves.soilToDig(companion, level, item, Math.max(1, asked - dev.aicompanion.entity.CompanionLeaves.carried(companion))) : 0;
        // No gather left in the chain (the bag meets the order): the soil for a column is not dug for nothing.
        if (soil > 0 && !plan.steps().isEmpty()) steps.add(new PlannedAction("gather_dirt", 0, soil, ""));
        for (var step : plan.steps()) steps.add(new PlannedAction(step.type(), 0, step.count(), step.item()));
        steps.add(new PlannedAction("verify_item", 0, asked, check));
        return new CompanionPlanRunner.Expansion(List.copyOf(steps), null);
    }
}
