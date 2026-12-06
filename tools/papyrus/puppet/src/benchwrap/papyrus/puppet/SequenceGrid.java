// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.concurrent.atomic.AtomicReference;

import org.eclipse.core.commands.operations.IOperationHistoryListener;
import org.eclipse.core.commands.operations.OperationHistoryEvent;
import org.eclipse.core.commands.operations.OperationHistoryFactory;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.gef.EditPolicy;
import org.eclipse.gmf.runtime.diagram.core.listener.DiagramEventBroker;
import org.eclipse.gmf.runtime.diagram.core.listener.NotificationListener;
import org.eclipse.gmf.runtime.diagram.ui.editparts.DiagramEditPart;

/**
 * Papyrus' sequence diagram grid management, quiet in the puppet's offscreen edit parts.
 *
 * <p>{@code GridManagementEditPolicy} (role {@code GRID_MANAGEMENT}, installed on every {@code SequenceDiagramEditPart})
 * listens to its diagram and to the <em>global</em> operation history: after every operation done anywhere it re-reads
 * the diagram's grid rows and columns, re-sets every lifeline's {@code coveredBy} and recomputes which operand owns
 * each fragment ({@code ComputeOwnerHelper.updateOwnedByInteractionOperand}), writing through {@code GMFUnsafe} in a
 * transaction of its own, whose notifications Sirius' and Papyrus' listeners filter again. The puppet keeps the edit
 * parts of every diagram it has rendered (see {@link RenderOps#withEditParts}), so with 40 sequence diagrams every
 * request ran 40 such updates and their consequences, and the UI thread ran past its 60 s limit after a handful of
 * diagrams (tools/papyrus/scripts/stress_sequence.py).
 *
 * <p>Besides the listeners, every {@code createRowTolisten}/{@code createColumnTolisten} (called when an operand's or a
 * fragment's {@code ConnectRectangleToGridEditPolicy} activates, i.e. when a combined fragment is shown) runs the
 * policy's {@code refreshGrillingStructure} and queues the same update: with only the listeners detached, the Light
 * Signal's sequence diagrams still stalled the UI thread (60 s) at the fifth diagram, inside such an update.
 *
 * <p>The client sets message positions and operand ownership itself, and the policy left them as they were. So a
 * {@link Handle} detaches the policy's two listeners, replaces the executor the update is queued on
 * ({@code coveredUpdateExecutor}, a {@code OneShotExecutor} whose pending task is dropped too) by one that drops it,
 * and puts one listener in their place that only re-reads the rows and columns (a walk over the grid's few decoration
 * nodes), which the other sequence edit policies look up; coverage and ownership are never rewritten. The policy stays
 * installed (those edit policies cast it and read its fields) and created the diagram's grid structure on activation
 * as in Papyrus. Its package ({@code referencialgrilling}) is not exported, hence reflection for the members used:
 * the fields {@code operationHistoryListener} and {@code coveredUpdateExecutor} and the public method
 * {@code updateRowsAndColumns}.
 */
final class SequenceGrid {
  private SequenceGrid() {
  }

  static final String ROLE = "GRID_MANAGEMENT"; // GridManagementEditPolicy.GRID_MANAGEMENT
  private static boolean logged;
  private static int dropped;

  /** The grid policy of one diagram edit part, kept quiet ({@link #check} after anything that may re-activate it). */
  static final class Handle {
    private final DiagramEditPart dep;
    private EditPolicy policy;
    private Object history; // the policy's operation history listener we detached (a new one = re-activated)
    private Runnable undo;

    Handle(DiagramEditPart dep) {
      this.dep = dep;
    }

    /** Quiets the policy if it is new or was activated again since; cheap otherwise. */
    void check() {
      EditPolicy p = dep.getEditPolicy(ROLE);
      if (!(p instanceof NotificationListener)) {
        return;
      }
      try {
        Object h = field(p.getClass(), "operationHistoryListener").get(p);
        if (p == policy && h == history) {
          return;
        }
        if (policy != null) {
          PuppetApplication.log("sequence grid management " + (p == policy ? "re-activated" : "replaced")
              + " on " + ModelService.id((EObject) dep.getModel()) + ": quiet again");
        }
        dispose();
        quiet(p, h);
        policy = p;
        history = h;
      } catch (ReflectiveOperationException | RuntimeException e) {
        PuppetApplication.log("sequence grid management left on (" + e + ")");
        policy = p;
      }
    }

    private void quiet(EditPolicy p, Object h) throws ReflectiveOperationException {
      EObject diagram = (EObject) dep.getModel();
      DiagramEventBroker broker = DiagramEventBroker.getInstance(dep.getEditingDomain());
      broker.removeNotificationListener(diagram, (NotificationListener) p);
      if (h instanceof IOperationHistoryListener) {
        OperationHistoryFactory.getOperationHistory().removeOperationHistoryListener((IOperationHistoryListener) h);
      }
      // the update its activation queued (asyncExec through a OneShotExecutor) does not run either
      Field exec = field(p.getClass(), "coveredUpdateExecutor");
      Object once = exec.get(p);
      if (once != null) {
        Object pending = field(once.getClass(), "pending").get(once);
        if (pending instanceof AtomicReference) {
          ((AtomicReference<?>) pending).set(null);
        }
      }
      // and none that anything else asks for later (the policy's private postRowColumnCoverageUpdate goes through it)
      exec.set(p, (java.util.concurrent.Executor) task -> {
        if (dropped++ == 0) { // e.g. createRowTolisten from an operand's ConnectRectangleToGridEditPolicy.activate
          PuppetApplication.log("sequence grid update dropped (first of its kind), asked by: "
              + java.util.Arrays.toString(java.util.Arrays.copyOfRange(new Throwable().getStackTrace(), 1, 6)));
        }
      });
      Method rows = p.getClass().getMethod("updateRowsAndColumns");
      Runnable reread = () -> {
        if (p.getHost() != null && p.getHost().isActive()) {
          try {
            rows.invoke(p);
          } catch (ReflectiveOperationException | RuntimeException e) {
            PuppetApplication.log("sequence grid rows: " + e);
          }
        }
      };
      NotificationListener onDiagram = n -> reread.run();
      IOperationHistoryListener onDone = e -> {
        if (e.getEventType() == OperationHistoryEvent.DONE) {
          reread.run();
        }
      };
      broker.addNotificationListener(diagram, onDiagram);
      OperationHistoryFactory.getOperationHistory().addOperationHistoryListener(onDone);
      undo = () -> {
        broker.removeNotificationListener(diagram, onDiagram);
        OperationHistoryFactory.getOperationHistory().removeOperationHistoryListener(onDone);
      };
      if (!logged) {
        logged = true;
        PuppetApplication.log("sequence diagrams: Papyrus' grid management quiet (only rows and columns follow)");
      }
    }

    /** Removes the replacement listeners (when the edit parts are disposed). */
    void dispose() {
      if (undo != null) {
        undo.run();
        undo = null;
      }
    }
  }

  private static Field field(Class<?> c, String name) throws NoSuchFieldException {
    for (Class<?> k = c; k != null; k = k.getSuperclass()) {
      try {
        Field f = k.getDeclaredField(name);
        f.setAccessible(true);
        return f;
      } catch (NoSuchFieldException e) {
        // up
      }
    }
    throw new NoSuchFieldException(name);
  }
}
