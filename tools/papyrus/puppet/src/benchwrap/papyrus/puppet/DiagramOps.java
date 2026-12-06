// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

import org.eclipse.emf.common.command.BasicCommandStack;
import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.common.command.CommandStack;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.gmf.runtime.common.core.command.ICommand;
import org.eclipse.gmf.runtime.diagram.core.commands.DeleteCommand;
import org.eclipse.gmf.runtime.emf.type.core.requests.DestroyElementRequest;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.Edge;
import org.eclipse.gmf.runtime.notation.Node;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.infra.emf.gmf.command.GMFtoEMFCommandWrapper;
import org.eclipse.papyrus.infra.services.edit.service.ElementEditServiceUtils;
import org.eclipse.papyrus.infra.services.edit.service.IElementEditService;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * Diagram edits in the Capella puppet's route shapes: /delete (view from the diagram, or its element from the model),
 * /deleteElement. Results follow Capella's ToolResult ({op, commandLabel, undoLabel, executed, noop, ms, added,
 * removed, semanticDelta, dirty, interactions}) with view uids = GMF View xmi:ids. /move is {@link LayoutOps}.
 */
final class DiagramOps {

  private DiagramOps() {
  }

  // ---------------------------------------------------------------- views of a diagram

  /** The views a user sees as diagram elements: shapes and edges, not their labels and compartments. */
  static Map<String, View> primaryViews(Diagram d) {
    Map<String, View> out = new LinkedHashMap<>();
    d.eAllContents().forEachRemaining(o -> {
      if (o instanceof View && isPrimary((View) o)) {
        out.put(ModelService.id((View) o), (View) o);
      }
    });
    return out;
  }

  static boolean isPrimary(View v) {
    if (String.valueOf(v.getType()).startsWith("Stereotype")) {
      return false; // Papyrus' stereotype comment shapes and links
    }
    if (v instanceof Edge) {
      return true;
    }
    if (!(v instanceof Node)) {
      return false;
    }
    EObject parent = v.eContainer();
    if (parent instanceof Diagram) {
      return true;
    }
    return v.getElement() != null && parent instanceof View && ((View) parent).getElement() != v.getElement();
  }

  /** Nearest primary ancestor view. */
  static View primaryParent(View v) {
    for (EObject p = v.eContainer(); p instanceof View && !(p instanceof Diagram); p = p.eContainer()) {
      if (isPrimary((View) p)) {
        return (View) p;
      }
    }
    return null;
  }

  static Map<String, Object> describe(View v) {
    EObject t = v.getElement();
    View parent = primaryParent(v);
    Map<String, Object> m = Json.obj("uid", ModelService.id(v), "kind", v instanceof Edge ? "edge" : "node", "name",
        t == null ? null : ModelService.name(t), "targetId", t == null ? null : ModelService.id(t), "parent",
        parent == null ? null : ModelService.id(parent), "viewType", v.getType());
    if (v instanceof Edge) {
      m.put("source", ModelService.id(((Edge) v).getSource()));
      m.put("target", ModelService.id(((Edge) v).getTarget()));
    }
    return m;
  }

  static View view(Diagram d, String uid) {
    EObject o = d.eResource() == null ? null : d.eResource().getEObject(uid);
    if (!(o instanceof View) || ((View) o).getDiagram() != d) {
      throw new IllegalArgumentException("no view " + uid + " on diagram " + ModelService.id(d));
    }
    return (View) o;
  }

  static int semanticCount(ModelService.Session s) {
    int[] n = new int[1];
    for (Resource r : new ArrayList<>(s.modelSet.getResources())) {
      if (r.getURI().isPlatformResource() && "uml".equals(r.getURI().fileExtension())) {
        r.getAllContents().forEachRemaining(o -> n[0]++);
      }
    }
    return n[0];
  }

  static String dirty(ModelService.Session s) {
    CommandStack st = s.stack();
    return st instanceof BasicCommandStack && ((BasicCommandStack) st).isSaveNeeded() ? "DIRTY" : "SYNC";
  }

  static String undoLabel(ModelService.Session s) {
    CommandStack st = s.stack();
    return st.canUndo() && st.getUndoCommand() != null ? st.getUndoCommand().getLabel() : null;
  }

  /** Execute on the model's stack and report like Capella's ToolResult (views added/removed on {@code d}). */
  static Map<String, Object> execute(ModelService.Session s, Diagram d, String what, Command cmd) {
    Map<String, View> before = d == null ? Map.of() : primaryViews(d);
    int semanticBefore = semanticCount(s);
    long t = System.nanoTime();
    boolean executable = cmd != null && cmd.canExecute();
    if (executable) {
      s.stack().execute(cmd);
    }
    long ms = (System.nanoTime() - t) / 1_000_000;
    Map<String, View> after = d == null || d.eResource() == null ? Map.of() : primaryViews(d);
    List<Object> added = new ArrayList<>();
    List<Object> removed = new ArrayList<>();
    after.forEach((k, v) -> {
      if (!before.containsKey(k)) {
        added.add(describe(v));
      }
    });
    before.forEach((k, v) -> {
      if (!after.containsKey(k)) {
        removed.add(k);
      }
    });
    return Json.obj("op", what, "commandLabel", cmd == null ? null : cmd.getLabel(), "undoLabel", undoLabel(s),
        "executed", executable, "noop", false, "ms", ms, "added", added, "removed", removed, "semanticDelta",
        semanticCount(s) - semanticBefore, "dirty", dirty(s), "interactions", Ui.drainEvents());
  }

  // ---------------------------------------------------------------- delete

  /** The edit service's destroy command for a model element (Papyrus' advice removes its views everywhere). */
  static Command destroyCommand(ModelService.Session s, EObject o) {
    IElementEditService svc = ElementEditServiceUtils.getCommandProvider(o);
    if (svc == null) {
      throw new IllegalArgumentException("no edit service for " + o.eClass().getName());
    }
    ICommand c = svc.getEditCommand(new DestroyElementRequest(s.domain, o, false));
    return c == null ? null : GMFtoEMFCommandWrapper.wrap(c);
  }

  /** /delete: a view from its diagram ({@code fromModel=false}), or the element it shows from the model. */
  static Object delete(String di, String uid, String viewUid, boolean fromModel) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    RenderOps.withEditParts(s, d, (dep, gen) -> null); // edit parts first, as in an open editor
    View v = view(d, viewUid);
    EObject target = v.getElement();
    if (!fromModel || target == null) {
      return execute(s, d, "delete from diagram", GMFtoEMFCommandWrapper.wrap(new DeleteCommand(s.domain, v)));
    }
    String targetId = ModelService.id(target);
    String name = ModelService.name(target);
    String type = ModelService.typeName(target);
    Map<String, Object> r = execute(s, d, "delete from model", destroyCommand(s, target));
    ChangeFeed.annotateTarget(targetId);
    ChangeFeed.annotate("summary", "Delete " + type + " “" + name + "” from the model");
    return r;
  }

  /** /deleteElement: destroy a model element (and, through Papyrus' advice, its views). */
  static Object deleteElement(String di, String id) {
    ModelService.Session s = ModelService.session(di);
    EObject o = ModelService.find(s, id);
    ResourceOps.guard(s, o, "delete");
    if (o instanceof Diagram) {
      Command c = GMFtoEMFCommandWrapper.wrap(new DeleteCommand(s.domain, (Diagram) o));
      s.stack().execute(c);
      return Json.obj("executed", true, "interactions", Ui.drainEvents());
    }
    String name = ModelService.name(o);
    String type = ModelService.typeName(o);
    Command cmd = destroyCommand(s, o);
    if (cmd == null || !cmd.canExecute()) {
      return Json.obj("executed", false, "interactions", Ui.drainEvents());
    }
    s.stack().execute(cmd);
    ChangeFeed.annotateTarget(id);
    ChangeFeed.annotate("summary", "Delete " + type + " “" + name + "” from the model");
    return Json.obj("executed", true, "interactions", Ui.drainEvents());
  }
}
