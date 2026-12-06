// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.core.commands.operations.IOperationHistory;
import org.eclipse.core.commands.operations.IUndoContext;
import org.eclipse.core.commands.operations.IUndoableOperation;
import org.eclipse.emf.workspace.IWorkspaceCommandStack;

import benchwrap.puppet.core.Json;

/**
 * One request = one undo step. Papyrus sometimes puts more than one operation on the stack for one gesture (a drop
 * executes the drop, then its edit policies execute their own follow-ups, such as the stereotype label views), and
 * rendering can add view bookkeeping of its own. The Capella puppet solves the same with "housekeeping" command labels;
 * here every request's new operations on the model's operation history ({@link IWorkspaceCommandStack}, public EMF
 * Workbench API) are remembered as a group, and an undo takes back the whole group of the request on top, after any
 * groups pushed by read-only requests (housekeeping). UI thread only.
 */
final class StackGroups {

  static final class Group {
    final String route;
    final boolean housekeeping;
    final List<IUndoableOperation> ops;
    /** an exact inverse to fall back on when Papyrus cannot undo the group (see {@link #setInverse}) */
    java.util.function.Supplier<org.eclipse.emf.common.command.Command> inverse;

    Group(String route, boolean housekeeping, List<IUndoableOperation> ops) {
      this.route = route;
      this.housekeeping = housekeeping;
      this.ops = ops;
    }
  }

  private static final Map<IUndoableOperation, Group> groupOf = Collections.synchronizedMap(new IdentityHashMap<>());
  private static Map<ModelService.Session, Set<IUndoableOperation>> before;
  private static java.util.function.Supplier<org.eclipse.emf.common.command.Command> pendingInverse;

  /**
   * The current request's inverse, used if Papyrus' own undo of it rolls back. Needed for drops of stereotyped
   * elements: Papyrus records changes to GMF's transient children (the stereotype comment views) that its edit parts
   * later rewrite outside any command, so the recorded undo no longer applies. The inverse of a drop is deleting the
   * views it added.
   */
  static void setInverse(java.util.function.Supplier<org.eclipse.emf.common.command.Command> inverse) {
    pendingInverse = inverse;
  }

  private StackGroups() {
  }

  static IWorkspaceCommandStack ws(ModelService.Session s) {
    return s.stack() instanceof IWorkspaceCommandStack ? (IWorkspaceCommandStack) s.stack() : null;
  }

  static IUndoableOperation[] undoHistory(ModelService.Session s) {
    IWorkspaceCommandStack w = ws(s);
    return w == null ? new IUndoableOperation[0] : w.getOperationHistory().getUndoHistory(w.getDefaultUndoContext());
  }

  /** Before a request's UI work. */
  static void begin() {
    pendingInverse = null;
    before = new IdentityHashMap<>();
    for (ModelService.Session s : ModelService.sessions.values()) {
      Set<IUndoableOperation> set = Collections.newSetFromMap(new IdentityHashMap<>());
      Collections.addAll(set, undoHistory(s));
      before.put(s, set);
    }
  }

  /** After a request's UI work: group what it pushed. */
  static void end(String route) {
    if (before == null) {
      return;
    }
    boolean housekeeping = route != null && PuppetServer.READ_ONLY.contains(route);
    for (ModelService.Session s : ModelService.sessions.values()) {
      Set<IUndoableOperation> was = before.get(s);
      List<IUndoableOperation> added = new ArrayList<>();
      for (IUndoableOperation op : undoHistory(s)) {
        if (was == null || !was.contains(op)) {
          added.add(op);
        }
      }
      if (!added.isEmpty() && "/autoRoute".equals(route)) {
        // auxiliary (contract §1.4): undone together with the request before it, never on its own
        IUndoableOperation[] h = undoHistory(s);
        Group prev = h.length > added.size() ? groupOf.get(h[h.length - added.size() - 1]) : null;
        if (prev != null && !prev.housekeeping) {
          prev.ops.addAll(added);
          for (IUndoableOperation op : added) {
            groupOf.put(op, prev);
          }
          continue;
        }
      }
      if (!added.isEmpty()) {
        Group g = new Group(route, housekeeping, added);
        g.inverse = pendingInverse;
        for (IUndoableOperation op : added) {
          groupOf.put(op, g);
        }
        if (housekeeping) {
          PuppetApplication.log("housekeeping on the stack from " + route + ": " + added.size() + " operation(s)");
        }
      }
    }
    before = null;
    pendingInverse = null;
    // forget operations the history no longer holds (flushed or beyond its limit)
    if (groupOf.size() > 2000) {
      Set<IUndoableOperation> live = Collections.newSetFromMap(new IdentityHashMap<>());
      for (ModelService.Session s : ModelService.sessions.values()) {
        IWorkspaceCommandStack w = ws(s);
        if (w != null) {
          Collections.addAll(live, w.getOperationHistory().getUndoHistory(w.getDefaultUndoContext()));
          Collections.addAll(live, w.getOperationHistory().getRedoHistory(w.getDefaultUndoContext()));
        }
      }
      groupOf.keySet().retainAll(live);
    }
  }

  /**
   * Undo the request on top of the stack, with everything it pushed, after any housekeeping groups above it.
   *
   * @return {label, housekeeping labels, undone count}
   */
  static Object[] undo(ModelService.Session s) {
    IWorkspaceCommandStack w = ws(s);
    List<String> housekeeping = new ArrayList<>();
    String label = null;
    int n = 0;
    if (w == null) {
      if (s.stack().canUndo()) {
        label = s.stack().getUndoCommand() == null ? null : s.stack().getUndoCommand().getLabel();
        s.stack().undo();
        n = 1;
      }
      return new Object[] { label, housekeeping, n };
    }
    IOperationHistory h = w.getOperationHistory();
    IUndoContext ctx = w.getDefaultUndoContext();
    // housekeeping first
    while (h.canUndo(ctx)) {
      IUndoableOperation op = h.getUndoOperation(ctx);
      Group g = groupOf.get(op);
      if (g == null || !g.housekeeping) {
        break;
      }
      housekeeping.add(op.getLabel());
      if (!undoOne(s, h, ctx, op)) {
        return new Object[] { null, housekeeping, n };
      }
      n++;
    }
    if (!h.canUndo(ctx)) {
      return new Object[] { null, housekeeping, n };
    }
    IUndoableOperation top = h.getUndoOperation(ctx);
    Group g = groupOf.get(top);
    label = top.getLabel();
    if (label == null || label.isEmpty()) {
      label = g == null ? "" : String.valueOf(g.route);
    }
    IUndoableOperation op = top;
    while (true) {
      if (!undoOne(s, h, ctx, op)) {
        if (g == null || g.inverse == null) {
          throw new IllegalStateException("Papyrus could not undo “" + label + "” (rolled back; see the log)");
        }
        applyInverse(s, h, ctx, g, label);
        return new Object[] { label, housekeeping, n + 1 };
      }
      n++;
      if (g == null || !h.canUndo(ctx) || groupOf.get(h.getUndoOperation(ctx)) != g) {
        break;
      }
      op = h.getUndoOperation(ctx);
    }
    return new Object[] { label, housekeeping, n };
  }

  /**
   * Papyrus could not undo (part of) a group: take its remaining operations off the history, apply the group's
   * inverse, and keep that off the history too, so the stack looks as if the operation had never happened.
   */
  private static void applyInverse(ModelService.Session s, IOperationHistory h, IUndoContext ctx, Group g,
      String label) {
    for (IUndoableOperation op : h.getUndoHistory(ctx)) {
      if (groupOf.get(op) == g) {
        h.replaceOperation(op, new IUndoableOperation[0]);
      }
    }
    org.eclipse.emf.common.command.Command inv = g.inverse.get();
    if (inv == null || !inv.canExecute()) {
      throw new IllegalStateException("Papyrus could not undo “" + label + "”, nor apply its inverse");
    }
    s.stack().execute(inv);
    if (h.canUndo(ctx)) {
      h.replaceOperation(h.getUndoOperation(ctx), new IUndoableOperation[0]);
    }
    PuppetApplication.log("undo of '" + label + "' rolled back; applied its inverse instead");
  }

  /** Undo the top operation; false if it stayed on top (its undo failed and was rolled back). */
  private static boolean undoOne(ModelService.Session s, IOperationHistory h, IUndoContext ctx, IUndoableOperation op) {
    s.stack().undo();
    boolean ok = !h.canUndo(ctx) || h.getUndoOperation(ctx) != op;
    if (!ok) {
      PuppetApplication.log("undo of '" + op.getLabel() + "' failed");
    }
    return ok;
  }

  /** Debug: the undo history, newest last, with the route that pushed each operation. */
  static Object describe(ModelService.Session s) {
    List<Object> out = new ArrayList<>();
    for (IUndoableOperation op : undoHistory(s)) {
      Group g = groupOf.get(op);
      out.add(Json.obj("label", op.getLabel(), "route", g == null ? null : g.route, "housekeeping",
          g != null && g.housekeeping, "group", g == null ? null : System.identityHashCode(g)));
    }
    return Json.obj("stackClass", s.stack().getClass().getName(), "undoHistory", out);
  }
}
