// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.capella.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.core.runtime.NullProgressMonitor;
import org.eclipse.emf.common.command.Command;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.jface.resource.ImageDescriptor;
import org.eclipse.sirius.business.api.dialect.DialectManager;
import org.eclipse.sirius.business.api.dialect.command.CreateRepresentationCommand;
import org.eclipse.sirius.business.api.query.DRepresentationQuery;
import org.eclipse.sirius.business.api.query.IdentifiedElementQuery;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.DDiagramElement;
import org.eclipse.sirius.diagram.DEdge;
import org.eclipse.sirius.diagram.EdgeTarget;
import org.eclipse.sirius.diagram.description.DiagramElementMapping;
import org.eclipse.sirius.diagram.description.tool.ContainerCreationDescription;
import org.eclipse.sirius.diagram.description.tool.DirectEditLabel;
import org.eclipse.sirius.diagram.description.tool.EdgeCreationDescription;
import org.eclipse.sirius.diagram.description.tool.NodeCreationDescription;
import org.eclipse.sirius.diagram.description.tool.ToolSection;
import org.eclipse.sirius.diagram.DiagramPlugin; // Capella 5.1 (Sirius 6.5)
import org.eclipse.sirius.diagram.tools.api.command.IDiagramCommandFactory;
import org.eclipse.sirius.diagram.ui.provider.DiagramUIPlugin;
import org.eclipse.sirius.diagram.ui.tools.internal.palette.PaletteImageProvider;
import org.eclipse.sirius.viewpoint.DRepresentation;
import org.eclipse.sirius.viewpoint.DRepresentationDescriptor;
import org.eclipse.sirius.viewpoint.ToolGroupInstance;
import org.eclipse.sirius.viewpoint.ToolInstance;
import org.eclipse.sirius.viewpoint.ToolSectionInstance;
import org.eclipse.sirius.viewpoint.description.RepresentationDescription;
import org.eclipse.sirius.viewpoint.description.tool.AbstractToolDescription;
import org.eclipse.sirius.viewpoint.description.tool.ToolDescription;
import org.eclipse.sirius.viewpoint.description.tool.ToolEntry;
import org.eclipse.swt.graphics.Image;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * The diagram palette, headless. Sirius computes the palette itself ({@code ToolManagement}: sections, groups, layer
 * activation, tool filters), exactly as the desktop editor does when it opens; we only read the result. Tools run
 * through the same command factory as in the editor (see {@link DiagramOps#buildCommand}); "where can this tool be
 * used" is answered by building the command for each candidate target and asking Sirius {@code canExecute()}, so the
 * odesign preconditions decide, not us.
 */
final class PaletteOps {

  private static final PaletteImageProvider IMAGES = new PaletteImageProvider(); // internal: tracked touchpoint

  private PaletteOps() {
  }

  // ---------------------------------------------------------------- palette

  static Object palette(String aird, String rep, boolean all) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    // what DDiagramEditorImpl does when it builds its palette (an UpdateToolRecordingCommand on the stack)
    domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: palette") {
      @Override
      protected void doExecute() {
        DiagramPlugin.getPlugin().getToolManagement(d).updateTools(true);
      }
    });
    List<Object> sections = new ArrayList<>();
    for (ToolSectionInstance si : d.getUiState().getToolSections()) {
      List<Object> tools = new ArrayList<>();
      collect(si.getTools(), null, tools, all);
      if (tools.isEmpty()) {
        continue;
      }
      EObject sec = si.getSection();
      String label = sec instanceof ToolSection ? label((ToolSection) sec) : "General";
      String icon = sec instanceof ToolSection ? iconOfPath(((ToolSection) sec).getIcon()) : null;
      sections.add(Json.obj("id", si.getId(), "label", label, "icon", icon, "tools", tools));
    }
    return Json.obj("diagram", rep, "sections", sections);
  }

  private static void collect(List<? extends ToolInstance> instances, String group, List<Object> out,
      boolean all) {
    for (ToolInstance ti : instances) {
      if (ti instanceof ToolGroupInstance) { // a group's own flags are not maintained: its tools carry the filtering
        ToolEntry g = ti.getToolEntry();
        collect(((ToolGroupInstance) ti).getTools(), g == null ? ti.getId() : label(g), out, all);
        continue;
      }
      if (!all && (ti.isFiltered() || !ti.isVisible())) {
        continue;
      }
      ToolEntry te = ti.getToolEntry();
      if (!(te instanceof AbstractToolDescription)) {
        continue; // GEF tools (selection, zoom, note…): the web client has its own
      }
      AbstractToolDescription t = (AbstractToolDescription) te;
      String kind = kind(t);
      if (kind == null) {
        continue;
      }
      out.add(Json.obj("name", t.getName(), "label", label(t), "kind", kind, "group",
          group, "enabled", ti.isEnabled(), "filtered", ti.isFiltered() || !ti.isVisible(), "icon", icon(t), "doc", blankToNull(t.getDocumentation())));
    }
  }

  /** Labels as the editor shows them: odesigns carry NLS keys ("%pa.pab.physical.link"), translated per plugin. */
  static String label(org.eclipse.sirius.viewpoint.description.IdentifiedElement e) {
    return org.eclipse.sirius.common.tools.api.util.MessageTranslator.INSTANCE.getMessage(e,
        new IdentifiedElementQuery(e).getLabel());
  }

  static String kind(AbstractToolDescription t) {
    if (t instanceof NodeCreationDescription) {
      return "node";
    }
    if (t instanceof ContainerCreationDescription) {
      return "container";
    }
    if (t instanceof EdgeCreationDescription) {
      return "edge";
    }
    if (t instanceof ToolDescription) {
      return "tool";
    }
    return null; // selection wizards etc.: not offered until supported
  }

  private static String icon(AbstractToolDescription t) {
    try {
      ImageDescriptor desc = IMAGES.getImageDescriptor(t);
      Image img = desc == null ? null : DiagramUIPlugin.getPlugin().getImage(desc);
      return Icons.key(img);
    } catch (RuntimeException e) {
      return null;
    }
  }

  private static String iconOfPath(String path) {
    if (path == null || path.isBlank()) {
      return null;
    }
    try {
      ImageDescriptor desc = DiagramUIPlugin.Implementation.findImageDescriptor(path);
      return desc == null ? null : Icons.key(DiagramUIPlugin.getPlugin().getImage(desc));
    } catch (RuntimeException e) {
      return null;
    }
  }

  private static String blankToNull(String s) {
    return s == null || s.isBlank() ? null : s.trim();
  }

  // ---------------------------------------------------------------- targets

  /**
   * Where the tool can be used. Node/container/generic tools: the diagram ("" in the list) and every element on which
   * Sirius would execute it. Edge tools without {@code source}: elements that can start the edge (mapping-wise); with
   * {@code source}: the elements it can end on (full command check, preconditions included).
   */
  static Object targets(String aird, String rep, String toolName, String source) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    AbstractToolDescription t = DiagramOps.tool(s, d, toolName);
    IDiagramCommandFactory f = DiagramOps.factory(s);
    long t0 = System.nanoTime();
    List<String> ok = new ArrayList<>();
    String kind = kind(t);
    if (t instanceof EdgeCreationDescription) {
      EdgeCreationDescription et = (EdgeCreationDescription) t;
      if (source == null) {
        org.eclipse.sirius.diagram.business.api.query.EdgeCreationDescriptionQuery eq = new org.eclipse.sirius.diagram.business.api.query.EdgeCreationDescriptionQuery(et);
        for (DDiagramElement e : d.getDiagramElements()) {
          if (e.isVisible() && e instanceof EdgeTarget && eq.isValidAsSourceElement(e)) {
            ok.add(e.getUid());
          }
        }
      } else {
        for (DDiagramElement e : d.getDiagramElements()) {
          if (e.isVisible() && e instanceof EdgeTarget
              && executable(f, d, t, Map.of("source", source, "target", e.getUid()))) {
            ok.add(e.getUid());
          }
        }
      }
    } else if (kind != null) {
      if (executable(f, d, t, Map.of())) {
        ok.add("");
      }
      for (DDiagramElement e : d.getDiagramElements()) {
        if (e.isVisible() && (!(e instanceof DEdge) || t instanceof ToolDescription)
            && executable(f, d, t, Map.of("container", e.getUid()))) {
          ok.add(e.getUid());
        }
      }
    }
    return Json.obj("tool", toolName, "kind", kind, "source", source, "targets", ok, "ms",
        (System.nanoTime() - t0) / 1_000_000);
  }

  private static boolean executable(IDiagramCommandFactory f, DDiagram d, AbstractToolDescription t,
      Map<String, String> p) {
    try {
      Command c = DiagramOps.buildCommand(f, d, t, p);
      return c != null && c.canExecute();
    } catch (RuntimeException e) {
      return false;
    }
  }

  // ---------------------------------------------------------------- placement, move, direct edit

  /**
   * After a creation tool ran with a drop point ({@code x,y}: absolute diagram coordinates, i.e. SVG coordinates +
   * the svgmap origin), move the created node there. Same request and a "puppet: …" command, so the history shows one
   * operation and undo takes creation and placement back together.
   */
  @SuppressWarnings("unchecked")
  static void place(String aird, String rep, Map<String, Object> result, Map<String, String> p) {
    if (p.get("x") == null || p.get("y") == null || !Boolean.TRUE.equals(result.get("executed"))) {
      return;
    }
    List<Object> added = (List<Object>) result.get("added");
    Set<String> addedUids = new java.util.HashSet<>();
    added.forEach(a -> addedUids.add((String) ((Map<String, Object>) a).get("uid")));
    for (Object a : added) {
      Map<String, Object> m = (Map<String, Object>) a;
      String parent = (String) m.get("parent");
      if ("DEdge".equals(m.get("kind")) || (parent != null && addedUids.contains(parent))) {
        continue; // the top-level created node only; its children come along
      }
      double x = Double.parseDouble(p.get("x")), y = Double.parseDouble(p.get("y"));
      String body = Json.write(Json.obj("nodes", Json.obj((String) m.get("uid"), Json.obj("x", x, "y", y))));
      result.put("placed", m.get("uid"));
      result.put("place", LayoutOps.apply(aird, rep, body, "puppet: place"));
      return;
    }
  }

  /** Move / resize nodes: {@code {"nodes": {uid: {x, y, w?, h?}}}} in absolute diagram coordinates. */
  @SuppressWarnings("unchecked")
  static Object move(String aird, String rep, String body) {
    Map<String, Object> r = (Map<String, Object>) LayoutOps.apply(aird, rep, body, "move");
    // the user placed (or sized) these by hand: pin them, so automatic layouts leave them where they are
    Map<String, Object> nodes = (Map<String, Object>) ((Map<String, Object>) Json.parse(body)).get("nodes");
    Session s = ModelService.session(aird);
    r.put("pinned", DropOps.pin(s, DiagramOps.diagram(s, rep), new ArrayList<>(nodes.keySet()), true, "puppet: pin"));
    return r;
  }

  /** Edit an element's label in place, with the mapping's own direct-edit tool (what F2 does in the editor). */
  static Object directEdit(String aird, String rep, String elementUid, String text) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DDiagramElement e = DiagramOps.element(d, elementUid);
    DiagramElementMapping m = e.getDiagramElementMapping();
    DirectEditLabel tool = m == null ? null : m.getLabelDirectEdit();
    if (tool == null) {
      throw new IllegalArgumentException("this element's label cannot be edited on the diagram");
    }
    Command cmd = DiagramOps.factory(s).buildDirectEditLabelFromTool(e, tool, text);
    return DiagramOps.execute(s, d, "direct edit", cmd, Map.of("name", text));
  }

  // ---------------------------------------------------------------- new diagrams

  /** Diagram kinds that can be created on a model element (the "New Representation" menu). */
  static Object kinds(String aird, String id) {
    Session s = ModelService.session(aird);
    EObject o = ModelTree.find(s, id);
    List<Object> out = new ArrayList<>();
    for (RepresentationDescription rd : DialectManager.INSTANCE.getAvailableRepresentationDescriptions(
        s.getSelectedViewpoints(false), o)) {
      if (DialectManager.INSTANCE.canCreate(o, rd)) {
        out.add(Json.obj("name", rd.getName(), "label", label(rd), "diagram",
            rd instanceof org.eclipse.sirius.diagram.description.DiagramDescription));
      }
    }
    return Json.obj("id", id, "kinds", out);
  }

  /** Create a representation of {@code kind} on element {@code id}; the odesign's initial operation populates it. */
  static Object create(String aird, String id, String kind, String name) {
    Session s = ModelService.session(aird);
    EObject o = ModelTree.find(s, id);
    RepresentationDescription rd = null;
    for (RepresentationDescription x : DialectManager.INSTANCE.getAvailableRepresentationDescriptions(
        s.getSelectedViewpoints(false), o)) {
      if (kind.equals(x.getName()) || kind.equals(label(x))) {
        rd = x;
      }
    }
    if (rd == null || !DialectManager.INSTANCE.canCreate(o, rd)) {
      throw new IllegalArgumentException("cannot create " + kind + " on " + id);
    }
    String n = name == null || name.isBlank()
        ? "[" + abbreviation(rd) + "] " + DiagramOps.semanticName(o) : name;
    long t = System.nanoTime();
    CreateRepresentationCommand cmd = new CreateRepresentationCommand(s, rd, o, n, new NullProgressMonitor());
    s.getTransactionalEditingDomain().getCommandStack().execute(cmd);
    DRepresentation r = cmd.getCreatedRepresentation();
    if (r == null) {
      throw new IllegalStateException("Sirius did not create the representation");
    }
    DiagramOps.changes++;
    DRepresentationDescriptor desc = new DRepresentationQuery(r).getRepresentationDescriptor();
    if (r instanceof DDiagram) {
      DiagramOps.ensureFresh(s, (DDiagram) r);
    }
    return Json.obj("uid", desc.getUid(), "name", desc.getName(), "kind", rd.getName(), "ms",
        (System.nanoTime() - t) / 1_000_000, "elements",
        r instanceof DDiagram ? ((DDiagram) r).getDiagramElements().size() : null, "interactions", Ui.drainEvents());
  }

  /** Capella's naming convention: "[PAB] Owner". The label initials are a good-enough stand-in for the prefix. */
  private static String abbreviation(RepresentationDescription rd) {
    String label = label(rd);
    Map<String, String> known = new HashMap<>();
    known.put("Physical Architecture Blank", "PAB");
    known.put("Logical Architecture Blank", "LAB");
    known.put("System Architecture Blank", "SAB");
    known.put("Operational Architecture Blank", "OAB");
    String k = known.get(label);
    if (k != null) {
      return k;
    }
    StringBuilder b = new StringBuilder();
    for (String w : label.split("[\\s-]+")) {
      if (!w.isEmpty() && Character.isUpperCase(w.charAt(0))) {
        b.append(w.charAt(0));
      }
    }
    return b.length() == 0 ? label : b.toString();
  }
}
