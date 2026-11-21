// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.List;

import org.eclipse.emf.common.command.CompoundCommand;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.edit.command.SetCommand;

/**
 * Per-user undo in one shared, linear history; the Capella puppet's rules (UndoOps there), on the Papyrus model's
 * command stack. "Undo my last change" picks the caller's latest operation that is not undone and
 * <ul>
 * <li>refuses if someone else has since changed any of its elements or diagrams,</li>
 * <li>if it is the latest operation overall, undoes it on the command stack (anything),</li>
 * <li>otherwise applies its exact inverse when it consists of attribute / single-reference sets only,</li>
 * <li>otherwise refuses.</li>
 * </ul>
 */
final class UndoOps {

  private UndoOps() {
  }

  static Object undoMine(String di, String user) {
    ModelService.Session s = ModelService.session(di);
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
      Object r = ModelService.undo(di);
      ChangeFeed.annotate("undoes", op.seq);
      ChangeFeed.annotate("how", "stack");
      ChangeFeed.flush();
      return Json.obj("undone", true, "seq", op.seq, "how", "stack", "result", r);
    }
    if (op.structural || op.inverses.isEmpty()) {
      return Json.obj("undone", false, "seq", op.seq, "reason",
          "others have worked since and this change is structural (created, deleted or laid out): it can only be undone while it is the latest change");
    }
    CompoundCommand cc = new CompoundCommand("undo #" + op.seq);
    for (Object[] inv : op.inverses) {
      cc.append(SetCommand.create(s.domain, (EObject) inv[0], (EStructuralFeature) inv[1], inv[2]));
    }
    if (!cc.canExecute()) {
      return Json.obj("undone", false, "seq", op.seq, "reason", "Papyrus refused the inverse change");
    }
    s.stack().execute(cc);
    ChangeFeed.annotate("undoes", op.seq);
    ChangeFeed.flush();
    return Json.obj("undone", true, "seq", op.seq, "how", "inverse", "sets", op.inverses.size());
  }
}
