// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.puppet.core;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.common.command.CommandStack;
import org.eclipse.emf.common.command.CompoundCommand;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.edit.command.SetCommand;
import org.eclipse.emf.edit.domain.EditingDomain;

/**
 * Per-user undo in one shared, linear history. "Undo my last change" picks the caller's latest operation that is not
 * undone and
 * <ul>
 * <li>refuses if someone else has since changed any of its elements or diagrams (says who and when),</li>
 * <li>if it is the latest operation overall, undoes it on the command stack (anything: layouts, creations, deletions),</li>
 * <li>otherwise applies its exact inverse when it consists of attribute / single-reference sets only (old values are
 * kept in memory by the change feed), as a new operation that names the one it undoes;</li>
 * <li>otherwise refuses: a structural change buried under other people's work is a job for an explicit revert.</li>
 * </ul>
 * Either way the undo is an ordinary operation: it goes through the change feed and becomes its own commit.
 */
public final class Undo {

  /** The open model, as undo needs it. */
  public interface Target {
    /** Undo the top of the command stack (the tool's {@code /undo}); its result is reported. */
    Object undoTop() throws Exception;

    EditingDomain domain();

    CommandStack stack();

    /** For "&lt;tool&gt; refused the inverse change". */
    String toolName();

    /** After the undo changed the model (e.g. to refresh diagrams lazily). */
    default void changed() {
    }
  }

  private Undo() {
  }

  /**
   * UI thread. A group of operations that belong together (a scenario the assistant built in many tool calls, change
   * feed seqs {@code from..to}): if the caller's latest operation is one of them, all the caller's operations of the
   * group are undone, latest first, each as its own undo (stops at the first refusal, which is reported); otherwise
   * this is the ordinary {@link #undoMine(String, Target)}.
   */
  public static Object undoMine(String user, Target target, long from, long to) throws Exception {
    ChangeFeed.flush();
    ChangeFeed.Op op = ChangeFeed.lastOpOf(user);
    if (op == null || op.seq < from || op.seq > to) {
      return undoMine(user, target);
    }
    List<Object> results = new ArrayList<>();
    int n = 0;
    Object refused = null;
    for (ChangeFeed.Op o = op; o != null && o.seq >= from && o.seq <= to; o = ChangeFeed.lastOpOf(user)) {
      Object r = undoMine(user, target);
      if (!(r instanceof Map) || !Boolean.TRUE.equals(((Map<?, ?>) r).get("undone"))) {
        refused = r;
        break;
      }
      results.add(((Map<?, ?>) r).get("seq"));
      n++;
    }
    Map<String, Object> out = Json.obj("undone", n > 0, "seq", op.seq, "how", "group", "group",
        Json.obj("from", from, "to", to, "undone", n, "seqs", results));
    if (refused != null) {
      out.put("reason", ((Map<?, ?>) refused).get("reason"));
      out.put("complete", false);
    } else {
      out.put("complete", true);
    }
    return out;
  }

  /** UI thread. */
  public static Object undoMine(String user, Target target) throws Exception {
    ChangeFeed.flush();
    ChangeFeed.Op op = ChangeFeed.lastOpOf(user);
    if (op == null) {
      return Json.obj("undone", false, "reason", "nothing of yours to undo");
    }
    List<ChangeFeed.Op> later = ChangeFeed.laterOverlapping(op);
    ChangeFeed.Op blocker = later.stream().filter(o -> !java.util.Objects.equals(ChangeFeed.owner(o.user), ChangeFeed.owner(user)))
        .findFirst().orElse(null);
    if (blocker != null) {
      return Json.obj("undone", false, "seq", op.seq, "reason", "changed since by " + (blocker.user == null ? "someone"
          : java.net.URLDecoder.decode(blocker.user, java.nio.charset.StandardCharsets.UTF_8)) + " (#" + blocker.seq
          + ")", "blockedBy", blocker.user, "blockedSeq", blocker.seq);
    }
    if (ChangeFeed.isLatest(op)) {
      Object r = target.undoTop(); // stack top: undo whatever it was (housekeeping folded in)
      target.changed();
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
      cc.append(SetCommand.create(target.domain(), (EObject) inv[0], (EStructuralFeature) inv[1], inv[2]));
    }
    if (!cc.canExecute()) {
      return Json.obj("undone", false, "seq", op.seq, "reason", target.toolName() + " refused the inverse change");
    }
    target.stack().execute(cc);
    target.changed();
    ChangeFeed.annotate("undoes", op.seq);
    ChangeFeed.flush();
    return Json.obj("undone", true, "seq", op.seq, "how", "inverse", "sets", op.inverses.size());
  }
}
