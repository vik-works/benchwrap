// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import org.eclipse.draw2d.geometry.Point;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.gef.EditPart;
import org.eclipse.gef.RequestConstants;
import org.eclipse.gef.commands.Command;
import org.eclipse.gef.commands.CompoundCommand;
import org.eclipse.gmf.runtime.diagram.ui.commands.ICommandProxy;
import org.eclipse.gmf.runtime.diagram.ui.editparts.DiagramEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IGraphicalEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ShapeCompartmentEditPart;
import org.eclipse.gmf.runtime.diagram.ui.requests.CreateConnectionViewAndElementRequest;
import org.eclipse.gmf.runtime.diagram.ui.requests.CreateUnspecifiedTypeRequest;
import org.eclipse.gmf.runtime.emf.type.core.ElementTypeRegistry;
import org.eclipse.gmf.runtime.emf.type.core.IElementType;
import org.eclipse.gmf.runtime.emf.type.core.IHintedType;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.commands.wrappers.GEFtoEMFCommandWrapper;
import org.eclipse.papyrus.infra.core.architecture.RepresentationKind;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.ChildConfiguration;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.Configuration;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.DrawerConfiguration;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.ElementDescriptor;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.LeafConfiguration;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.PaletteConfiguration;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.StackConfiguration;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.ToolConfiguration;
import org.eclipse.papyrus.infra.gmfdiag.paletteconfiguration.ToolKind;
import org.eclipse.papyrus.infra.gmfdiag.representation.PapyrusDiagram;
import org.eclipse.uml2.uml.NamedElement;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * The diagram palette from the representation kind's Papyrus palette configurations ({@code .paletteconfiguration}:
 * drawers, stacks, tools, each tool a list of element types), and /tool, which does what the palette's tools do:
 * a creation tool sends a {@link CreateUnspecifiedTypeRequest} with the tool's element types to the container's edit
 * part (Papyrus' edit policies pick the type that fits), a connection tool runs the GEF connection protocol (start on
 * the source, end on the target). Shapes follow the Capella puppet's /palette and /tool.
 */
final class PaletteOps {

  private PaletteOps() {
  }

  private static List<PaletteConfiguration> palettes(Diagram d) {
    RepresentationKind k = ModelService.kind(d);
    return k instanceof PapyrusDiagram ? ((PapyrusDiagram) k).getPalettes() : List.of();
  }

  private static String icon(Configuration c) {
    if (c.getIcon() == null || c.getIcon().getPluginID() == null || c.getIcon().getIconPath() == null) {
      return null;
    }
    String path = c.getIcon().getIconPath();
    return Icons.keyOfUri(null, "platform:/plugin/" + c.getIcon().getPluginID() + (path.startsWith("/") ? "" : "/")
        + path);
  }

  /** /palette?uid → {diagram, sections:[{id, label, icon, tools:[{name, label, kind, group, enabled, icon, doc}]}]} */
  static Object palette(String di, String uid) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    List<Object> sections = new ArrayList<>();
    for (PaletteConfiguration p : palettes(d)) {
      for (DrawerConfiguration dr : p.getDrawerConfigurations()) {
        List<Object> tools = new ArrayList<>();
        for (ChildConfiguration c : dr.getOwnedConfigurations()) {
          if (c instanceof StackConfiguration) {
            for (LeafConfiguration l : ((StackConfiguration) c).getOwnedConfigurations()) {
              addTool(l, c.getLabel(), tools);
            }
          } else {
            addTool(c, null, tools);
          }
        }
        if (!tools.isEmpty()) {
          sections.add(Json.obj("id", dr.getId(), "label", dr.getLabel(), "icon", icon(dr), "tools", tools));
        }
      }
    }
    return Json.obj("diagram", uid, "sections", sections);
  }

  private static void addTool(Configuration c, String group, List<Object> out) {
    if (!(c instanceof ToolConfiguration) || types((ToolConfiguration) c).isEmpty()) {
      return;
    }
    ToolConfiguration t = (ToolConfiguration) c;
    boolean edge = t.getKind() == ToolKind.CONNECTION_TOOL;
    out.add(Json.obj("name", t.getId(), "label", t.getLabel(), "kind", edge ? "edge" : "node", "group", group,
        "enabled", true, "icon", icon(t), "doc", t.getDescription()));
  }

  private static List<IElementType> types(ToolConfiguration t) {
    List<IElementType> out = new ArrayList<>();
    for (ElementDescriptor e : t.getElementDescriptors()) {
      if (e.getElementType() != null) {
        IElementType et = ElementTypeRegistry.getInstance().getType(e.getElementType().getIdentifier());
        if (et != null) {
          out.add(et);
        }
      }
    }
    return out;
  }

  private static ToolConfiguration tool(Diagram d, String name) {
    for (PaletteConfiguration p : palettes(d)) {
      for (var it = p.eAllContents(); it.hasNext();) {
        EObject o = it.next();
        if (o instanceof ToolConfiguration && (name.equals(((ToolConfiguration) o).getId())
            || name.equals(((ToolConfiguration) o).getLabel()))) {
          return (ToolConfiguration) o;
        }
      }
    }
    throw new IllegalArgumentException("no tool " + name + " on this diagram's palette");
  }

  /**
   * /tool: {@code uid, tool}, then {@code container?} (view uid, absent/"" = the diagram) with {@code x, y} (absolute)
   * for a node tool, or {@code source, target} (view uids) for an edge tool; {@code name?} names the new element.
   */
  static Object apply(String di, String uid, String toolName, Map<String, String> q) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    ToolConfiguration t = tool(d, toolName);
    List<IElementType> types = types(t);
    Map<String, View> before = DiagramOps.primaryViews(d);
    int semBefore = DiagramOps.semanticCount(s);
    long t0 = System.nanoTime();
    String label = RenderOps.withEditParts(s, d, (dep, gen) -> t.getKind() == ToolKind.CONNECTION_TOOL
        ? connect(s, dep, types, view(dep, d, q.get("source")), view(dep, d, q.get("target")))
        : create(s, dep, types, container(dep, d, q.get("container")), q));
    List<View> fresh = new ArrayList<>();
    EObject newElement = null;
    for (Map.Entry<String, View> e : DiagramOps.primaryViews(d).entrySet()) {
      if (!before.containsKey(e.getKey())) {
        fresh.add(e.getValue());
        if (newElement == null && e.getValue().getElement() != null) {
          newElement = e.getValue().getElement();
        }
      }
    }
    String name = q.get("name");
    if (name != null && !name.isEmpty() && newElement instanceof NamedElement) {
      ModelService.rename(s, newElement, name); // same request: one undo step (StackGroups)
    }
    // Papyrus' own undo of a new stereotyped shape can roll back (see StackGroups.setInverse): the inverse destroys
    // the element the tool created (its views go with it) and deletes the views it added
    final EObject created = DiagramOps.semanticCount(s) > semBefore ? newElement : null;
    StackGroups.setInverse(() -> {
      org.eclipse.emf.common.command.CompoundCommand cc = new org.eclipse.emf.common.command.CompoundCommand(
          "undo tool");
      if (created != null && created.eResource() != null) {
        cc.append(DiagramOps.destroyCommand(s, created));
      }
      for (View v : fresh) {
        if (v.eResource() != null && (created == null || v.getElement() != created)) {
          cc.append(org.eclipse.papyrus.infra.emf.gmf.command.GMFtoEMFCommandWrapper.wrap(
              new org.eclipse.gmf.runtime.diagram.core.commands.DeleteCommand(s.domain, v)));
        }
      }
      return cc.isEmpty() ? null : cc.unwrap();
    });
    List<Object> added = new ArrayList<>();
    for (View v : fresh) {
      added.add(DiagramOps.describe(v));
    }
    if (newElement != null) {
      ChangeFeed.annotateTarget(ModelService.id(newElement));
    }
    ChangeFeed.annotate("summary", t.getLabel() + " on “" + d.getName() + "”");
    return Json.obj("op", "tool " + t.getLabel(), "commandLabel", label, "undoLabel", DiagramOps.undoLabel(s),
        "executed", true, "noop", added.isEmpty(), "ms", (System.nanoTime() - t0) / 1_000_000, "added", added,
        "removed", List.of(), "semanticDelta", DiagramOps.semanticCount(s) - semBefore, "dirty", DiagramOps.dirty(s),
        "interactions", Ui.drainEvents());
  }

  private static EditPart view(DiagramEditPart dep, Diagram d, String uid) {
    if (uid == null || uid.isEmpty()) {
      throw new IllegalArgumentException("an edge tool needs source and target (view uids)");
    }
    Object ep = dep.getViewer().getEditPartRegistry().get(DiagramOps.view(d, uid));
    if (!(ep instanceof EditPart)) {
      throw new IllegalArgumentException("view " + uid + " has no edit part");
    }
    return (EditPart) ep;
  }

  /** The container's first shape compartment (where children go), or the diagram. */
  private static EditPart container(DiagramEditPart dep, Diagram d, String uid) {
    if (uid == null || uid.isEmpty()) {
      return dep;
    }
    EditPart ep = view(dep, d, uid);
    for (Object c : ep.getChildren()) {
      if (c instanceof ShapeCompartmentEditPart) {
        return (EditPart) c;
      }
    }
    return ep;
  }

  private static String create(ModelService.Session s, DiagramEditPart dep, List<IElementType> types, EditPart target,
      Map<String, String> q) {
    CreateUnspecifiedTypeRequest req = new CreateUnspecifiedTypeRequest(types,
        ((IGraphicalEditPart) dep).getDiagramPreferencesHint());
    req.setLocation(new Point(num(q.get("x"), 40), num(q.get("y"), 40)));
    Command c = target.getCommand(req);
    if ((c == null || !c.canExecute()) && target instanceof ShapeCompartmentEditPart) {
      target = target.getParent(); // ports and other border items go on the shape itself, not into its compartment
      c = target.getCommand(req);
    }
    if (c == null || !c.canExecute()) {
      throw new IllegalArgumentException("the tool cannot create here");
    }
    s.stack().execute(GEFtoEMFCommandWrapper.wrap(c));
    dep.getViewer().flush();
    return c.getLabel();
  }

  private static String connect(ModelService.Session s, DiagramEditPart dep, List<IElementType> types, EditPart src,
      EditPart tgt) {
    for (IElementType t : types) {
      if (!(t instanceof IHintedType)) {
        continue;
      }
      CreateConnectionViewAndElementRequest req = new CreateConnectionViewAndElementRequest(t,
          ((IHintedType) t).getSemanticHint(), ((IGraphicalEditPart) dep).getDiagramPreferencesHint());
      req.setType(RequestConstants.REQ_CONNECTION_START);
      req.setSourceEditPart(src);
      req.setTargetEditPart(src);
      Command start = src.getCommand(req);
      if (start == null) {
        continue;
      }
      // GMF's end step expects the start command to be an ICommandProxy; Papyrus' policies may wrap it in a compound
      if (start instanceof CompoundCommand) {
        for (Object sc : ((CompoundCommand) start).getCommands()) {
          if (sc instanceof ICommandProxy) {
            start = (Command) sc;
            break;
          }
        }
      }
      req.setStartCommand(start);
      req.setTargetEditPart(tgt);
      req.setType(RequestConstants.REQ_CONNECTION_END);
      Command c = tgt.getCommand(req);
      if (c != null && c.canExecute()) {
        s.stack().execute(GEFtoEMFCommandWrapper.wrap(c));
        dep.getViewer().flush();
        return c.getLabel();
      }
    }
    throw new IllegalArgumentException("the tool cannot connect these two");
  }

  private static int num(String v, int dflt) {
    return v == null || v.isEmpty() ? dflt : (int) Math.round(Double.parseDouble(v));
  }
}
