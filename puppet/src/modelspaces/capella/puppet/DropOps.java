// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.sirius.business.api.helper.task.TaskHelper;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.common.tools.api.interpreter.IInterpreterSiriusVariables;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.DDiagramElement;
import org.eclipse.sirius.diagram.DEdge;
import org.eclipse.sirius.diagram.DragAndDropTarget;
import org.eclipse.sirius.diagram.EdgeTarget;
import org.eclipse.sirius.diagram.business.api.query.IEdgeMappingQuery;
import org.eclipse.sirius.diagram.business.api.query.ReconnectEdgeDescriptionQuery;
import org.eclipse.sirius.diagram.business.internal.metamodel.operations.DDiagramElementContainerWithInterpreterOperations;
import org.eclipse.sirius.diagram.description.DragAndDropTargetDescription;
import org.eclipse.sirius.diagram.description.EdgeMapping;
import org.eclipse.sirius.diagram.description.tool.ContainerDropDescription;
import org.eclipse.sirius.diagram.description.tool.ReconnectEdgeDescription;
import org.eclipse.sirius.diagram.description.tool.ReconnectionKind;
import org.eclipse.sirius.diagram.tools.api.command.IDiagramCommandFactory;
import org.eclipse.sirius.diagram.tools.api.interpreter.IInterpreterSiriusDiagramVariables;
import org.eclipse.sirius.diagram.tools.api.layout.PinHelper;
import org.eclipse.sirius.viewpoint.DSemanticDecorator;
import org.eclipse.sirius.viewpoint.description.tool.DragSource;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.ChangeFeed;

/**
 * Drag and drop and reconnect, the way the Sirius editor decides them: the odesign's drop tools
 * ({@code ContainerDropDescription}, chosen by Sirius' own best-tool lookup with the drag source, old and new
 * container) and reconnect tools ({@code ReconnectEdgeDescription}, chosen like {@code SiriusGraphicalNodeEditPolicy}
 * does: kind, precondition, authorized end). Capella's drop tools carry the semantics: dropping a function into
 * another component re-allocates it, dropping a component deploys it, and so on. Plus pins: Sirius' own arrange
 * constraints, so the desktop (pin badge, Arrange All) and our layouts agree on what the user placed by hand.
 */
final class DropOps {

  private DropOps() {
  }

  // ---------------------------------------------------------------- drop

  private static EObject semanticContainer(DDiagramElement e) {
    for (EObject c = e.eContainer(); c != null; c = c.eContainer()) {
      if (c instanceof DSemanticDecorator) {
        return ((DSemanticDecorator) c).getTarget();
      }
    }
    return null;
  }

  /** Sirius' choice of drop tool for this drop, or null if the target does not accept it. */
  private static ContainerDropDescription dropTool(DragAndDropTarget target, EObject dropped, DDiagramElement view) {
    DragAndDropTargetDescription desc = target.getDragAndDropDescription();
    if (desc == null || !(target instanceof DSemanticDecorator)) {
      return null;
    }
    try {
      // internal static helper (the editor's DragAndDropValidator uses it): tracked touchpoint
      return DDiagramElementContainerWithInterpreterOperations.getBestDropDescription(desc, dropped,
          view == null ? null : semanticContainer(view), ((DSemanticDecorator) target).getTarget(), target,
          view == null ? DragSource.PROJECT_EXPLORER_LITERAL : DragSource.DIAGRAM_LITERAL, view);
    } catch (RuntimeException ex) {
      return null;
    }
  }

  private static Command dropCommand(IDiagramCommandFactory f, DragAndDropTarget target, EObject dropped,
      DDiagramElement view) {
    ContainerDropDescription tool = dropTool(target, dropped, view);
    if (tool == null) {
      return null;
    }
    Command c = view != null ? f.buildDropInContainerCommandFromTool(target, view, tool)
        : f.buildDropInContainerCommandFromTool(target, dropped, tool);
    return c != null && c.canExecute() ? c : null;
  }

  private static DragAndDropTarget targetOf(DDiagram d, String uid) {
    Object t = uid == null || uid.isEmpty() ? d : DiagramOps.element(d, uid);
    if (!(t instanceof DragAndDropTarget)) {
      throw new IllegalArgumentException("not a drop target: " + uid);
    }
    return (DragAndDropTarget) t;
  }

  /**
   * Where the dragged thing may be dropped: {@code element} = a view on this diagram (re-allocation by moving it to
   * another container), {@code id} = a model element from the tree. "" stands for the diagram background. A view's
   * own container is not listed: dropping there is a plain move.
   */
  static Object dropTargets(String aird, String rep, String elementUid, String id) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    IDiagramCommandFactory f = DiagramOps.factory(s);
    DDiagramElement view = elementUid == null ? null : DiagramOps.element(d, elementUid);
    EObject dropped = view != null ? view.getTarget() : ModelTree.find(s, id);
    long t0 = System.nanoTime();
    Set<EObject> excluded = new HashSet<>();
    if (view != null) {
      excluded.add(view);
      view.eAllContents().forEachRemaining(excluded::add);
      excluded.add(view.eContainer()); // same container: a move, not a drop
    }
    List<String> ok = new ArrayList<>();
    List<DragAndDropTarget> candidates = new ArrayList<>();
    candidates.add((DragAndDropTarget) d);
    for (DDiagramElement e : d.getDiagramElements()) {
      if (e.isVisible() && e instanceof DragAndDropTarget && !(e instanceof DEdge)) {
        candidates.add((DragAndDropTarget) e);
      }
    }
    for (DragAndDropTarget c : candidates) {
      if (excluded.contains(c)) {
        continue;
      }
      try {
        if (dropCommand(f, c, dropped, view) != null) {
          ok.add(c instanceof DDiagram ? "" : ((DDiagramElement) c).getUid());
        }
      } catch (RuntimeException ex) {
        // a broken precondition on one candidate must not hide the others
      }
    }
    return Json.obj("element", elementUid, "id", id, "targets", ok, "ms", (System.nanoTime() - t0) / 1_000_000);
  }

  /** Drop, then put the dropped view's top-left at {@code x,y} (absolute) and pin it there: the user placed it. */
  static Object drop(String aird, String rep, String elementUid, String id, String target, Map<String, String> p) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    DDiagramElement view = elementUid == null ? null : DiagramOps.element(d, elementUid);
    EObject dropped = view != null ? view.getTarget() : ModelTree.find(s, id);
    Command cmd = dropCommand(DiagramOps.factory(s), targetOf(d, target), dropped, view);
    if (cmd == null) {
      throw new IllegalArgumentException("Capella does not accept this drop here");
    }
    EObject into = targetOf(d, target) instanceof DSemanticDecorator ? ((DSemanticDecorator) targetOf(d, target)).getTarget() : null;
    String what = dropped.eClass().getName() + " “" + DiagramOps.semanticName(dropped) + "”";
    Map<String, Object> r = DiagramOps.execute(s, d, "drop", cmd, p);
    ChangeFeed.annotateTarget(org.eclipse.emf.ecore.util.EcoreUtil.getID(dropped));
    ChangeFeed.annotate("summary", (view != null ? "Move " : "Show ") + what + (view != null ? " into “" : " in “")
        + DiagramOps.semanticName(partType(into)) + "”");
    if (p.get("x") != null && Boolean.TRUE.equals(r.get("executed"))) {
      // the dropped view: newly created in the target, or the same view moved there
      String placed = null;
      for (Object a : (List<?>) r.get("added")) {
        Map<?, ?> m = (Map<?, ?>) a;
        if (!"DEdge".equals(m.get("kind")) && dropped.equals(byUid(d, (String) m.get("uid")))) {
          placed = (String) m.get("uid");
          break;
        }
      }
      if (placed == null && elementUid != null && exists(d, elementUid)) {
        placed = elementUid;
      }
      if (placed != null) {
        String body = Json.write(Json.obj("nodes", Json.obj(placed, Json.obj("x", Double.parseDouble(p.get("x")),
            "y", Double.parseDouble(p.get("y"))))));
        r.put("place", LayoutOps.apply(aird, rep, body, "puppet: place"));
        r.put("placed", placed);
        pin(s, d, List.of(placed), true, "puppet: pin");
      }
    }
    return r;
  }

  /** Capella mono-part boxes are Parts; people think of their component. */
  private static EObject partType(EObject o) {
    org.eclipse.emf.ecore.EStructuralFeature f = o == null ? null : o.eClass().getEStructuralFeature("abstractType");
    return f != null && o.eGet(f) instanceof EObject ? (EObject) o.eGet(f) : o;
  }

  private static EObject byUid(DDiagram d, String uid) {
    for (DDiagramElement e : d.getDiagramElements()) {
      if (e.getUid().equals(uid)) {
        return e.getTarget();
      }
    }
    return null;
  }

  private static boolean exists(DDiagram d, String uid) {
    return d.getDiagramElements().stream().anyMatch(e -> e.getUid().equals(uid));
  }

  // ---------------------------------------------------------------- reconnect

  /** The editor's reconnect tool choice (SiriusGraphicalNodeEditPolicy#getBestTool, private there). */
  private static ReconnectEdgeDescription reconnectTool(DEdge edge, boolean source, EdgeTarget newEnd) {
    org.eclipse.sirius.ext.base.Option<EdgeMapping> em = new IEdgeMappingQuery(edge.getActualMapping()).getEdgeMapping();
    if (!em.some()) {
      return null;
    }
    EdgeTarget oldEnd = source ? edge.getSourceNode() : edge.getTargetNode();
    EdgeTarget otherEnd = source ? edge.getTargetNode() : edge.getSourceNode();
    if (oldEnd == newEnd || otherEnd == null) {
      return null;
    }
    EObject semanticElement = edge.getTarget();
    for (ReconnectEdgeDescription tool : em.get().getReconnections()) {
      ReconnectionKind k = tool.getReconnectionKind();
      if (source && k == ReconnectionKind.RECONNECT_TARGET_LITERAL
          || !source && k == ReconnectionKind.RECONNECT_SOURCE_LITERAL) {
        continue;
      }
      Map<String, EObject> v = new HashMap<>();
      v.put(IInterpreterSiriusVariables.DIAGRAM, edge.getParentDiagram());
      v.put(IInterpreterSiriusVariables.SOURCE, oldEnd instanceof DSemanticDecorator ? ((DSemanticDecorator) oldEnd).getTarget() : null);
      v.put(IInterpreterSiriusVariables.SOURCE_VIEW, oldEnd);
      v.put(IInterpreterSiriusVariables.TARGET, newEnd instanceof DSemanticDecorator ? ((DSemanticDecorator) newEnd).getTarget() : null);
      v.put(IInterpreterSiriusVariables.TARGET_VIEW, newEnd);
      v.put(IInterpreterSiriusVariables.ELEMENT, semanticElement);
      v.put(IInterpreterSiriusDiagramVariables.EDGE_VIEW_VARIABLE_NAME, edge);
      v.put(IInterpreterSiriusDiagramVariables.OTHER_END_VARIABLE_NAME, otherEnd);
      try {
        if (TaskHelper.checkPrecondition(semanticElement, tool, v, false, false)
            && new ReconnectEdgeDescriptionQuery(tool).isEndAuthorized(source, newEnd)) {
          return tool;
        }
      } catch (RuntimeException ex) {
        // precondition failed to evaluate: not a candidate
      }
    }
    return null;
  }

  private static Command reconnectCommand(IDiagramCommandFactory f, DEdge edge, boolean source, EdgeTarget newEnd) {
    ReconnectEdgeDescription tool = reconnectTool(edge, source, newEnd);
    if (tool == null) {
      return null;
    }
    EdgeTarget oldEnd = source ? edge.getSourceNode() : edge.getTargetNode();
    Command c = f.buildReconnectEdgeCommandFromTool(tool, edge, oldEnd, newEnd);
    return c != null && c.canExecute() ? c : null;
  }

  /** Where an edge's source ({@code end=source}) or target end may be moved to. */
  static Object reconnectTargets(String aird, String rep, String edgeUid, boolean source) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    DDiagramElement e = DiagramOps.element(d, edgeUid);
    if (!(e instanceof DEdge)) {
      throw new IllegalArgumentException("not an edge: " + edgeUid);
    }
    long t0 = System.nanoTime();
    IDiagramCommandFactory f = DiagramOps.factory(s);
    List<String> ok = new ArrayList<>();
    for (DDiagramElement c : d.getDiagramElements()) {
      if (c.isVisible() && c instanceof EdgeTarget && c != e) {
        try {
          if (reconnectTool((DEdge) e, source, (EdgeTarget) c) != null) {
            ok.add(c.getUid());
          }
        } catch (RuntimeException ex) {
          // skip
        }
      }
    }
    return Json.obj("edge", edgeUid, "end", source ? "source" : "target", "targets", ok, "ms",
        (System.nanoTime() - t0) / 1_000_000);
  }

  static Object reconnect(String aird, String rep, String edgeUid, boolean source, String to, Map<String, String> p) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    DDiagramElement e = DiagramOps.element(d, edgeUid);
    DDiagramElement end = DiagramOps.element(d, to);
    if (!(e instanceof DEdge) || !(end instanceof EdgeTarget)) {
      throw new IllegalArgumentException("reconnect needs an edge and an element");
    }
    Command cmd = reconnectCommand(DiagramOps.factory(s), (DEdge) e, source, (EdgeTarget) end);
    if (cmd == null) {
      throw new IllegalArgumentException("Capella does not allow reconnecting this edge there");
    }
    EObject sem = e.getTarget();
    Map<String, Object> r = DiagramOps.execute(s, d, "reconnect " + (source ? "source" : "target"), cmd, p);
    ChangeFeed.annotateTarget(sem == null ? null : org.eclipse.emf.ecore.util.EcoreUtil.getID(sem));
    ChangeFeed.annotate("summary", "Reconnect " + (sem == null ? "edge" : sem.eClass().getName() + " “"
        + DiagramOps.semanticName(sem) + "”") + " " + (source ? "from" : "to") + " “"
        + DiagramOps.semanticName(partType(end.getTarget())) + "”");
    return r;
  }

  // ---------------------------------------------------------------- pins

  static boolean pinned(DDiagramElement e) {
    return new PinHelper().isPinned(e);
  }

  /** Pin or unpin views with Sirius' own constraints (KEEP_LOCATION, KEEP_SIZE, KEEP_RATIO). */
  static int pin(Session s, DDiagram d, List<String> uids, boolean pin, String label) {
    PinHelper h = new PinHelper();
    List<DDiagramElement> todo = new ArrayList<>();
    for (String uid : uids) {
      DDiagramElement e = DiagramOps.element(d, uid);
      if (PinHelper.allowsPinUnpin(e) && h.isPinned(e) != pin) {
        todo.add(e);
      }
    }
    if (todo.isEmpty()) {
      return 0; // no empty command on the stack (it would be what a later stack undo takes back)
    }
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, label) {
      @Override
      protected void doExecute() {
        for (DDiagramElement e : todo) {
          if (pin) {
            h.markAsPinned(e);
          } else {
            h.markAsUnpinned(e);
          }
        }
      }
    });
    return todo.size();
  }

  static Object pin(String aird, String rep, List<String> uids, boolean pin) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    int n = pin(s, d, uids, pin, pin ? "pin" : "unpin");
    DiagramOps.changes++;
    return Json.obj("changed", n, "pinned", pin);
  }
}
