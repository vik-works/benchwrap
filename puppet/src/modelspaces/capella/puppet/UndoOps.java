// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.List;

import org.eclipse.emf.common.command.CompoundCommand;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.edit.command.SetCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.session.Session;

/**
 * Multiplayer M5: per-user undo in one shared, linear history. "Undo my last change" picks the caller's latest
 * operation that is not undone and
 * <ul>
 * <li>refuses if someone else has since changed any of its elements or diagrams (says who and when),</li>
 * <li>if it is the latest operation overall, undoes it on the command stack (anything: layouts, creations, deletions),</li>
 * <li>otherwise applies its exact inverse when it consists of attribute / single-reference sets only (old values are
 * kept in memory by the change feed), as a new operation that names the one it undoes;</li>
 * <li>otherwise refuses: a structural change buried under other people's work is a job for an explicit revert.</li>
 * </ul>
 * Either way the undo is an ordinary operation: it goes through the change feed and becomes its own commit.
 */
final class UndoOps {

  private UndoOps() {
  }

  static Object undoMine(String aird, String user) {
    Session s = ModelService.session(aird);
    ChangeFeed.flush();
    ChangeFeed.Op op = ChangeFeed.lastOpOf(user);
    if (op == null) {
      return Json.obj("undone", false, "reason", "nothing of yours to undo");
    }
    List<ChangeFeed.Op> later = ChangeFeed.laterOverlapping(op);
    ChangeFeed.Op blocker = later.stream().filter(o -> !java.util.Objects.equals(o.user, user)).findFirst().orElse(null);
    if (blocker != null) {
      return Json.obj("undone", false, "seq", op.seq, "reason", "changed since by " + (blocker.user == null ? "someone"
          : java.net.URLDecoder.decode(blocker.user, java.nio.charset.StandardCharsets.UTF_8)) + " (#" + blocker.seq
          + ")", "blockedBy", blocker.user, "blockedSeq", blocker.seq);
    }
    if (ChangeFeed.isLatest(op)) {
      Object r = DiagramOps.undo(aird); // stack top: undo whatever it was (housekeeping folded in)
      DiagramOps.changes++;
      ChangeFeed.annotate("undoes", op.seq);
      ChangeFeed.annotate("how", "stack");
      ChangeFeed.flush();
      return Json.obj("undone", true, "seq", op.seq, "how", "stack", "result", r);
    }
    if (op.structural || op.inverses.isEmpty()) {
      return Json.obj("undone", false, "seq", op.seq, "reason",
          "others have worked since and this change is structural (created, deleted or laid out): it can only be undone while it is the latest change");
    }
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    CompoundCommand cc = new CompoundCommand("undo #" + op.seq);
    for (Object[] inv : op.inverses) {
      cc.append(SetCommand.create(domain, (EObject) inv[0], (EStructuralFeature) inv[1], inv[2]));
    }
    if (!cc.canExecute()) {
      return Json.obj("undone", false, "seq", op.seq, "reason", "Capella refused the inverse change");
    }
    domain.getCommandStack().execute(cc);
    DiagramOps.changes++;
    ChangeFeed.annotate("undoes", op.seq);
    ChangeFeed.flush();
    return Json.obj("undone", true, "seq", op.seq, "how", "inverse", "sets", op.inverses.size());
  }
}
