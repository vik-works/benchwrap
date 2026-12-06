// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

import org.eclipse.core.runtime.IAdaptable;
import org.eclipse.core.runtime.IProgressMonitor;
import org.eclipse.draw2d.Connection;
import org.eclipse.draw2d.IFigure;
import org.eclipse.draw2d.geometry.Point;
import org.eclipse.draw2d.geometry.PointList;
import org.eclipse.draw2d.geometry.PrecisionPoint;
import org.eclipse.draw2d.geometry.PrecisionRectangle;
import org.eclipse.draw2d.geometry.Rectangle;
import org.eclipse.emf.ecore.EAnnotation;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EcoreFactory;
import org.eclipse.gmf.runtime.common.core.command.CommandResult;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ConnectionEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.DiagramEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IBorderItemEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IGraphicalEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.LabelEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ShapeEditPart;
import org.eclipse.gmf.runtime.draw2d.ui.internal.routers.ForestRouter;
import org.eclipse.gmf.runtime.draw2d.ui.internal.routers.OrthogonalRouter;
import org.eclipse.gmf.runtime.emf.commands.core.command.AbstractTransactionalCommand;
import org.eclipse.gmf.runtime.notation.Bounds;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.Edge;
import org.eclipse.gmf.runtime.notation.IdentityAnchor;
import org.eclipse.gmf.runtime.notation.Location;
import org.eclipse.gmf.runtime.notation.Node;
import org.eclipse.gmf.runtime.notation.NotationFactory;
import org.eclipse.gmf.runtime.notation.NotationPackage;
import org.eclipse.gmf.runtime.notation.RelativeBendpoints;
import org.eclipse.gmf.runtime.notation.Routing;
import org.eclipse.gmf.runtime.notation.RoutingStyle;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.gmf.runtime.notation.datatype.RelativeBendpoint;
import org.eclipse.papyrus.infra.emf.gmf.command.GMFtoEMFCommandWrapper;
import org.eclipse.papyrus.infra.gmfdiag.common.editpart.PapyrusLabelEditPart;
import org.eclipse.papyrus.infra.gmfdiag.common.helper.PapyrusLabelHelper;
import org.eclipse.papyrus.uml.diagram.statemachine.edit.parts.StateEditPart;
import org.eclipse.papyrus.uml.diagram.statemachine.edit.parts.StateMachineEditPart;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * Diagram geometry in the Capella puppet's layout contract (core/docs/puppet-api.md §1.3/1.4, the Capella LayoutOps
 * is the template): {@code /notation} reads the stored GMF notation together with what the figures draw, and
 * {@code /layout}, {@code /route}, {@code /autoRoute} and {@code /move} write absolute diagram coordinates (the SVG's,
 * plus svgmap's {@code origin}) back into the notation. The puppet owns every coordinate conversion: compartment
 * origins (measured on the live offscreen figures, never constants), relative bendpoints, identity anchors, label
 * offsets in GMF's edge-aligned frame.
 *
 * <p>State machine specifics (Papyrus' own rules, applied in the same command so nothing is left for Papyrus to
 * "repair" afterwards):
 * <ul>
 * <li>a State/StateMachine shape is a name-label zone on top of a region compartment; Papyrus'
 * {@code CustomStateNameEditPart.refreshVisuals} (and its StateMachine twin) re-imposes
 * {@code shape.height = labelZone + compartment.height} on every refresh, with an unprotected resize outside the
 * command stack. A bare SetBounds (the old /move) left the compartment height stale, so the next refresh, typically
 * caused by the next drop, recomputed the shape's height from it and the state collapsed. Here every resize also sets
 * the label zone and the compartment the way Papyrus' {@code CustomStateResizeCommand} does, with the label zone
 * height measured on the figure laid out at the new size, so the invariant holds and Papyrus has nothing to write.</li>
 * <li>its Region views follow: one region fills the compartment; several keep their relative split (proportional to
 * their current drawn boxes). A region uid given explicitly in the same request wins.</li>
 * <li>transition labels: edge label offsets are solved with Papyrus' own {@link PapyrusLabelHelper} (the inverse of
 * its label locator), and a label width ({@code w}) is stored as the EULYNX plugin's wrap-width annotation, shown by
 * {@link WrapGuardLabelEditPart}.</li>
 * </ul>
 */
final class LayoutOps {

  private LayoutOps() {
  }

  // ---------------------------------------------------------------- reading

  /** GET /notation: stored geometry and drawn geometry of every shape, edge and placed label, absolute. */
  static Object notation(String di, String uid) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    return RenderOps.withEditParts(s, d, (dep, gen) -> {
      IFigure layer = RenderOps.layer(dep);
      List<Object> nodes = new ArrayList<>();
      List<Object> edges = new ArrayList<>();
      List<Object> labels = new ArrayList<>();
      for (Map.Entry<View, IGraphicalEditPart> en : parts(dep).entrySet()) {
        View v = en.getKey();
        IGraphicalEditPart ep = en.getValue();
        if (v instanceof Diagram || ep.getFigure() == null) {
          continue;
        }
        boolean showing = v.isVisible() && ep.getFigure().isShowing();
        boolean pseudoName = pseudostateNameLabel(v, ep);
        if (!showing && !pseudoName) {
          continue;
        }
        if (ep instanceof ConnectionEditPart && v instanceof Edge && DiagramOps.isPrimary(v)) {
          edges.add(edgeEntry((Edge) v, (ConnectionEditPart) ep, layer));
        } else if (ep instanceof ShapeEditPart && v instanceof Node && DiagramOps.isPrimary(v)) {
          nodes.add(nodeEntry((Node) v, ep, layer));
        } else if (ep instanceof LabelEditPart && v instanceof Node && ((Node) v).getLayoutConstraint() instanceof Location
            && !(((Node) v).getLayoutConstraint() instanceof Bounds)) {
          String text = text(ep.getFigure());
          View owner = DiagramOps.primaryParent(v);
          if (owner == null || !pseudoName && (text == null || text.isBlank())) {
            continue;
          }
          Location l = (Location) ((Node) v).getLayoutConstraint();
          Map<String, Object> m = Json.obj("id", ModelService.id(owner) + ":" + v.getType(), "uid", ModelService.id(v),
              "owner", ModelService.id(owner), "viewType", v.getType(), "text", text, "offset",
              List.of(l.getX(), l.getY()), "abs", rect(figBox(ep.getFigure(), layer)));
          int w = WrapGuardLabelEditPart.width(v);
          if (w > 0) {
            m.put("width", w);
          }
          if (!showing) {
            m.put("visible", false);
          }
          labels.add(m);
        }
      }
      return Json.obj("diagram", d.getName(), "uid", ModelService.id(d), "nodes", nodes, "edges", edges, "labels",
          labels);
    });
  }

  private static Map<String, Object> nodeEntry(Node v, IGraphicalEditPart ep, IFigure layer) {
    EObject t = v.getElement();
    View parent = DiagramOps.primaryParent(v);
    boolean border = ep instanceof IBorderItemEditPart;
    // a SysML diagram frame has no element: its name is its title (as in /svgmap)
    String name = t != null ? ModelService.name(t)
        : DiagramFrameEditPart.VISUAL_ID.equals(v.getType()) ? DiagramFrameEditPart.title(v) : null;
    Map<String, Object> m = Json.obj("uid", ModelService.id(v), "kind", border ? "port" : "node", "name",
        name, "visible", v.isVisible(), "targetId", t == null ? null : ModelService.id(t),
        "targetType", t == null ? null : t.eClass().getName(), "type", t == null ? null : ModelService.typeName(t),
        "viewType", v.getType(), "parent", parent == null ? null : ModelService.id(parent), "border", border);
    PrecisionRectangle abs = RenderOps.absBox(ep, layer);
    m.put("abs", rect(abs));
    if (v.getLayoutConstraint() instanceof Bounds) {
      Bounds b = (Bounds) v.getLayoutConstraint();
      m.put("notation", List.of(b.getX(), b.getY(), b.getWidth(), b.getHeight()));
      m.put("frame", List.of(r2(abs.preciseX() - b.getX()), r2(abs.preciseY() - b.getY())));
    }
    return m;
  }

  private static Map<String, Object> edgeEntry(Edge v, ConnectionEditPart ep, IFigure layer) {
    EObject t = v.getElement();
    Map<String, Object> m = Json.obj("uid", ModelService.id(v), "kind", "edge", "name",
        t == null ? null : ModelService.name(t), "visible", v.isVisible(), "targetId", t == null ? null : ModelService.id(t),
        "targetType", t == null ? null : t.eClass().getName(), "type", t == null ? null : ModelService.typeName(t),
        "viewType", v.getType(), "source", ModelService.id(v.getSource()), "target", ModelService.id(v.getTarget()),
        "routing", routing(ep));
    m.put("sourceAnchor", v.getSourceAnchor() instanceof IdentityAnchor ? ((IdentityAnchor) v.getSourceAnchor()).getId() : null);
    m.put("targetAnchor", v.getTargetAnchor() instanceof IdentityAnchor ? ((IdentityAnchor) v.getTargetAnchor()).getId() : null);
    List<Object> bps = new ArrayList<>();
    if (v.getBendpoints() instanceof RelativeBendpoints) {
      for (Object o : ((RelativeBendpoints) v.getBendpoints()).getPoints()) {
        RelativeBendpoint b = (RelativeBendpoint) o;
        bps.add(List.of(b.getSourceX(), b.getSourceY(), b.getTargetX(), b.getTargetY()));
      }
    }
    m.put("bendpoints", bps);
    m.put("points", points(ep, layer));
    return m;
  }

  /** What the figure draws: GMF's router class (Papyrus' CSS can set the routing without a notation value). */
  private static String routing(ConnectionEditPart ep) {
    Object r = ep.getConnectionFigure().getConnectionRouter();
    return r instanceof ForestRouter ? "tree" : r instanceof OrthogonalRouter ? "rectilinear" : "oblique";
  }

  // ---------------------------------------------------------------- writing

  /**
   * /layout (and /route, /autoRoute, /move): body in absolute diagram coordinates,
   *
   * <pre>
   * {"nodes":  {"&lt;view uid&gt;": {"x","y","w"?,"h"?}},                    w/h absent = keep, -1 = auto size
   *  "edges":  {"&lt;edge uid&gt;": {"points": [[x,y],...],                  first/last = the ends on the boxes (Capella)
   *                         | "bendpoints": [[x,y],...], "source"?: [x,y], "target"?: [x,y],   interior points + ends
   *                         "routing"?: "rectilinear"|"oblique"|"tree"}},
   *  "labels": {"&lt;owner uid&gt;:&lt;viewType&gt;" | "&lt;label view uid&gt;": {"x"?,"y"?, "w"?}}}   top-left; w = wrap width
   * </pre>
   *
   * Nodes first (parents before children; regions follow their state), then edges against the boxes as drawn, then
   * label widths, then label positions against the edges as drawn. Each phase is a command on the model's stack; the
   * request is one undo step (StackGroups).
   */
  @SuppressWarnings("unchecked")
  static Object apply(String di, String uid, String body, String op) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body);
    Map<String, Object> nodesIn = (Map<String, Object>) in.getOrDefault("nodes", Map.of());
    Map<String, Object> edgesIn = (Map<String, Object>) in.getOrDefault("edges", Map.of());
    Map<String, Object> labelsIn = (Map<String, Object>) in.getOrDefault("labels", Map.of());
    long t0 = System.nanoTime();
    Result res = new Result();
    RenderOps.withEditParts(s, d, (dep, gen) -> {
      if (!nodesIn.isEmpty()) {
        applyNodes(s, d, dep, nodesIn, op, res);
      }
      if (!edgesIn.isEmpty()) {
        applyEdges(s, d, dep, edgesIn, op, res);
      }
      if (!labelsIn.isEmpty()) {
        applyLabels(s, d, dep, labelsIn, op, res);
      }
      return null;
    });
    Map<String, Object> out = Json.obj("nodes", res.nodes, "shifted", List.of(), "edges", res.edges, "portsSnapped", 0,
        "labelsMoved", res.labelsMoved, "unknown", res.unknown, "ms", (System.nanoTime() - t0) / 1_000_000, "dirty",
        DiagramOps.dirty(s), "applied", Json.obj("edges", res.appliedEdges, "labels", res.appliedLabels), "regions",
        new ArrayList<>(res.regions));
    if (!res.corrected.isEmpty()) {
      out.put("corrected", res.corrected);
    }
    if ("move".equals(op)) {
      out.put("pinned", List.of());
    }
    out.put("interactions", Ui.drainEvents());
    return out;
  }

  private static final class Result {
    int nodes;
    int edges;
    int labelsMoved;
    final List<String> unknown = new ArrayList<>();
    final List<Object> appliedEdges = new ArrayList<>();
    final List<Object> appliedLabels = new ArrayList<>();
    final Set<String> regions = new LinkedHashSet<>();
    final List<Object> corrected = new ArrayList<>();
  }

  /** One transactional step on the model's stack (undo groups per request: StackGroups). */
  private static void run(ModelService.Session s, DiagramEditPart dep, String label, Runnable r) {
    s.stack().execute(GMFtoEMFCommandWrapper.wrap(new AbstractTransactionalCommand(s.domain, label, null) {
      @Override
      protected CommandResult doExecuteWithResult(IProgressMonitor monitor, IAdaptable info) {
        r.run();
        return CommandResult.newOKCommandResult();
      }
    }));
    dep.getViewer().flush();
    dep.getFigure().invalidateTree();
    dep.getFigure().validate();
  }

  // ---------------------------------------------------------------- nodes

  /** A State or StateMachine shape: name-label zone + region compartment, kept consistent like Papyrus does. */
  private static final class Composite {
    Node label;
    Node compartment;
    int zone;
    /** regions of the compartment and their drawn box as fractions of the compartment (x0, y0, x1, y1) */
    final Map<Node, double[]> fractions = new LinkedHashMap<>();
    /** region frame (compartment content origin) relative to the shape, at the new size */
    double[] regionFrame;
  }

  @SuppressWarnings("unchecked")
  private static void applyNodes(ModelService.Session s, Diagram d, DiagramEditPart dep, Map<String, Object> nodesIn,
      String op, Result res) {
    IFigure layer = RenderOps.layer(dep);
    Map<View, IGraphicalEditPart> parts = parts(dep);
    Map<View, double[]> abs = new HashMap<>();
    parts.forEach((v, ep) -> {
      if (v instanceof Node && !(ep instanceof LabelEditPart) && ep.getFigure() != null) {
        abs.put(v, box(RenderOps.absBox(ep, layer)));
      }
    });
    // resolve and order: parents before children
    List<Node> order = new ArrayList<>();
    for (String k : nodesIn.keySet()) {
      EObject o = d.eResource().getEObject(k);
      if (!(o instanceof Node) || ((View) o).getDiagram() != d || !(((Node) o).getLayoutConstraint() instanceof Bounds)
          || !abs.containsKey(o)) {
        res.unknown.add(k);
        continue;
      }
      order.add((Node) o);
    }
    order.sort((a, b) -> depth(a) - depth(b));
    Set<Node> explicit = new java.util.HashSet<>(order);
    Map<View, double[]> target = new HashMap<>(abs); // absolute boxes after the change
    // the writes, computed now (figures are only measured), executed in one command
    Map<Node, int[]> bounds = new LinkedHashMap<>(); // node -> x, y, w, h (relative, notation)
    Map<Node, Composite> composites = new LinkedHashMap<>();
    for (Node n : order) {
      Map<String, Object> want = (Map<String, Object>) nodesIn.get(ModelService.id(n));
      Bounds b = (Bounds) n.getLayoutConstraint();
      double[] old = abs.get(n);
      double x = num(want.get("x"), old[0]);
      double y = num(want.get("y"), old[1]);
      int w = want.get("w") == null ? b.getWidth() : (int) Math.round(num(want.get("w"), -1));
      int h = want.get("h") == null ? b.getHeight() : (int) Math.round(num(want.get("h"), -1));
      // the frame Bounds live in (measured: headers, insets, compartments), carried along when the primary parent
      // moves in this request; a region of a re-laid state sits below the state's new label zone
      View pp = DiagramOps.primaryParent(n);
      double fx = old[0] - b.getX(), fy = old[1] - b.getY();
      Composite pc = pp == null ? null : composites.get(pp);
      if (pc != null && pc.fractions.containsKey(n)) {
        fx = target.get(pp)[0] + pc.regionFrame[0];
        fy = target.get(pp)[1] + pc.regionFrame[1];
      } else if (pp != null && abs.containsKey(pp)) {
        double[] pa = abs.get(pp), pt = target.get(pp);
        fx += pt[0] - pa[0];
        fy += pt[1] - pa[1];
      }
      int rx = (int) Math.round(x - fx), ry = (int) Math.round(y - fy);
      bounds.put(n, new int[] { rx, ry, w, h });
      double[] tb = { fx + rx, fy + ry, w > 0 ? w : old[2], h > 0 ? h : old[3] };
      moveDescendants(n, target.get(n), tb, abs, target);
      target.put(n, tb);
      res.nodes++;
      Composite c = w > 0 && h > 0 ? composite(n, parts.get(n), w, h, layer, abs) : null;
      if (c != null && (w != b.getWidth() || h != b.getHeight() || stale(c, h))) {
        composites.put(n, c);
        // regions follow (unless given explicitly: those come later in the order and win)
        double cw = w, ch = h - c.zone;
        for (Map.Entry<Node, double[]> rf : c.fractions.entrySet()) {
          Node r = rf.getKey();
          if (explicit.contains(r)) {
            continue;
          }
          int[] rb = regionBox(rf.getValue(), cw, ch, c.fractions.size() == 1);
          bounds.put(r, rb);
          double[] rt = { tb[0] + c.regionFrame[0] + rb[0], tb[1] + c.regionFrame[1] + rb[1], rb[2], rb[3] };
          moveDescendants(r, target.get(r), rt, abs, target);
          target.put(r, rt);
          res.regions.add(ModelService.id(r));
        }
      }
    }
    run(s, dep, op, () -> {
      bounds.forEach((n, r) -> setBounds(n, r[0], r[1], r[2], r[3]));
      composites.forEach((n, c) -> writeComposite(n, c, bounds.get(n)[2], bounds.get(n)[3]));
      Set<EObject> compartments = new LinkedHashSet<>();
      bounds.keySet().forEach(n -> {
        if ("Region_Shape".equals(n.getType())) {
          compartments.add(n.eContainer());
        }
      });
      compartments.forEach(c -> zones((View) c));
    });
    // Papyrus' name edit parts re-check the invariant on refresh; if one still disagreed (and rewrote the shape outside
    // the stack), put the requested size back with the label zone it measures now
    Map<Node, Composite> again = new LinkedHashMap<>();
    composites.forEach((n, c) -> {
      int[] want = bounds.get(n);
      Bounds b = (Bounds) n.getLayoutConstraint();
      Composite now = composite(n, parts(dep).get(n), want[2], want[3], layer, abs);
      if (now != null && (b.getWidth() != want[2] || b.getHeight() != want[3] || now.zone != c.zone
          || stale(now, want[3]))) {
        again.put(n, now);
        res.corrected.add(Json.obj("uid", ModelService.id(n), "had", List.of(b.getWidth(), b.getHeight()), "zone",
            List.of(c.zone, now.zone)));
      }
    });
    if (!again.isEmpty()) {
      run(s, dep, "puppet: layout settle", () -> again.forEach((n, c) -> {
        int[] want = bounds.get(n);
        setBounds(n, want[0], want[1], want[2], want[3]);
        writeComposite(n, c, want[2], want[3]);
        for (Map.Entry<Node, double[]> rf : c.fractions.entrySet()) {
          if (!explicit.contains(rf.getKey())) {
            int[] rb = regionBox(rf.getValue(), want[2], want[3] - c.zone, c.fractions.size() == 1);
            setBounds(rf.getKey(), rb[0], rb[1], rb[2], rb[3]);
          }
        }
      }));
    }
  }

  /** Whether Papyrus' invariant (height = label zone + compartment) is broken already (e.g. by an earlier bare move). */
  private static boolean stale(Composite c, int h) {
    Bounds cb = c.compartment.getLayoutConstraint() instanceof Bounds ? (Bounds) c.compartment.getLayoutConstraint() : null;
    Bounds lb = c.label != null && c.label.getLayoutConstraint() instanceof Bounds ? (Bounds) c.label.getLayoutConstraint()
        : null;
    return cb == null || cb.getHeight() != h - c.zone || cb.getY() != c.zone || lb != null && lb.getHeight() != c.zone;
  }

  /** Shift the expected boxes of n's descendants by n's move (they are relative to it), so nested input resolves. */
  private static void moveDescendants(Node n, double[] old, double[] now, Map<View, double[]> abs,
      Map<View, double[]> target) {
    if (old == null) {
      return;
    }
    double dx = now[0] - old[0], dy = now[1] - old[1];
    if (dx == 0 && dy == 0) {
      return;
    }
    n.eAllContents().forEachRemaining(o -> {
      if (o instanceof View && abs.containsKey(o)) {
        double[] a = target.get(o);
        target.put((View) o, new double[] { a[0] + dx, a[1] + dy, a[2], a[3] });
      }
    });
  }

  /**
   * For a State or StateMachine shape about to be w x h: the label zone height Papyrus' name edit part will compute
   * (its formula: compartment figure top - shape top + 1, laid out at that size), where its regions' frame will be,
   * and its regions' current split. The figure is laid out at the new size and put back: only measured.
   */
  private static Composite composite(Node n, IGraphicalEditPart ep, int w, int h, IFigure layer, Map<View, double[]> abs) {
    IFigure shape;
    IFigure compFig;
    IFigure nameFig;
    if (ep instanceof StateEditPart) {
      shape = ((StateEditPart) ep).getPrimaryShape();
      compFig = ((StateEditPart) ep).getPrimaryShape().getStateCompartmentFigure();
      nameFig = ((StateEditPart) ep).getPrimaryShape().getNameLabel();
    } else if (ep instanceof StateMachineEditPart) {
      shape = ((StateMachineEditPart) ep).getPrimaryShape();
      compFig = ((StateMachineEditPart) ep).getPrimaryShape().getStateMachineCompartmentFigure();
      nameFig = ((StateMachineEditPart) ep).getPrimaryShape().getNameLabel();
    } else {
      return null;
    }
    Composite c = new Composite();
    for (Object o : n.getChildren()) {
      if (o instanceof Node) {
        String t = String.valueOf(((Node) o).getType());
        if (t.endsWith("_NameLabel") && c.label == null) {
          c.label = (Node) o;
        } else if (t.endsWith("_RegionCompartment")) {
          c.compartment = (Node) o;
        }
      }
    }
    if (c.compartment == null) {
      return null;
    }
    // current split of the regions, from what is drawn
    IGraphicalEditPart compEp = (IGraphicalEditPart) ep.getViewer().getEditPartRegistry().get(c.compartment);
    double[] ca = compEp == null ? null : box(RenderOps.absBox(compEp, layer));
    List<Node> regions = new ArrayList<>();
    for (Object o : c.compartment.getChildren()) {
      if (o instanceof Node && "Region_Shape".equals(((Node) o).getType())) {
        regions.add((Node) o);
      }
    }
    for (Node r : regions) {
      double[] ra = abs.get(r);
      if (regions.size() == 1 || ca == null || ra == null || ca[2] <= 0 || ca[3] <= 0) {
        c.fractions.put(r, new double[] { 0, 0, 1, 1 });
      } else {
        c.fractions.put(r, new double[] { clamp((ra[0] - ca[0]) / ca[2]), clamp((ra[1] - ca[1]) / ca[3]),
            clamp((ra[0] + ra[2] - ca[0]) / ca[2]), clamp((ra[1] + ra[3] - ca[1]) / ca[3]) });
      }
    }
    if (regions.size() > 1 && c.fractions.values().stream().allMatch(f -> f[0] == 0 && f[1] == 0 && f[2] == 1 && f[3] == 1)) {
      // nothing measurable: stack them, equal parts
      int i = 0;
      for (Node r : regions) {
        c.fractions.put(r, new double[] { 0, (double) i / regions.size(), 1, (double) (i + 1) / regions.size() });
        i++;
      }
    }
    // lay the figure out at the new size, measure, put it back
    Rectangle was = shape.getBounds().getCopy();
    try {
      shape.setBounds(new Rectangle(was.x, was.y, w, h));
      shape.invalidateTree();
      shape.validate();
      View compView = c.compartment;
      if (compView.isVisible() && compFig != null) {
        c.zone = Math.max(0, compFig.getBounds().y - shape.getBounds().y + 1);
      } else {
        c.zone = nameFig == null ? 0 : nameFig.getBounds().height;
      }
      c.regionFrame = new double[] { 0, c.zone };
      if (!regions.isEmpty()) {
        Node r = regions.get(0);
        IGraphicalEditPart rep = (IGraphicalEditPart) ep.getViewer().getEditPartRegistry().get(r);
        if (rep != null && r.getLayoutConstraint() instanceof Bounds) {
          PrecisionRectangle rr = RenderOps.absBox(rep, layer);
          PrecisionRectangle sr = new PrecisionRectangle(shape.getBounds());
          shape.translateToAbsolute(sr);
          layer.translateToRelative(sr);
          Bounds rb = (Bounds) r.getLayoutConstraint();
          c.regionFrame = new double[] { rr.preciseX() - rb.getX() - sr.preciseX(), rr.preciseY() - rb.getY() - sr.preciseY() };
        }
      }
    } finally {
      shape.setBounds(was);
      shape.invalidateTree();
      shape.validate();
    }
    return c;
  }

  /** A region's bounds in a compartment of cw x ch from its fractions; edges at the compartment's sides snap to them. */
  private static int[] regionBox(double[] f, double cw, double ch, boolean only) {
    if (only) {
      return new int[] { 0, 0, (int) Math.round(cw), (int) Math.round(ch) };
    }
    int x0 = (int) Math.round(f[0] * cw), y0 = (int) Math.round(f[1] * ch);
    int x1 = (int) Math.round(f[2] * cw), y1 = (int) Math.round(f[3] * ch);
    x0 = f[0] < 0.01 ? 0 : x0;
    y0 = f[1] < 0.01 ? 0 : y0;
    x1 = f[2] > 0.99 ? (int) Math.round(cw) : x1;
    y1 = f[3] > 0.99 ? (int) Math.round(ch) : y1;
    return new int[] { x0, y0, x1 - x0, y1 - y0 };
  }

  /**
   * Papyrus' region zones (annotation RegionAnnotationKey / RegionZoneKey on each Region view): the sequence of cuts
   * that tiles a compartment, T/B for a horizontal cut, L/R for a vertical one ("" = alone; two stacked: "T", "B";
   * side by side: "L", "R"; a third below the second: "T", "BT", "BB"). Its interactive region resize and region drop
   * read them, so they are recomputed from the region bounds whenever those are written. Left alone if the regions do
   * not form a guillotine tiling.
   */
  private static void zones(View compartment) {
    List<Node> regions = new ArrayList<>();
    for (Object o : compartment.getChildren()) {
      if (o instanceof Node && "Region_Shape".equals(((Node) o).getType()) && ((Node) o).getLayoutConstraint() instanceof Bounds
          && ((Node) o).getEAnnotation(ZONE_ANNOTATION) != null) {
        regions.add((Node) o);
      }
    }
    Map<Node, String> out = new HashMap<>();
    if (regions.isEmpty() || !cut(regions, "", out)) {
      return;
    }
    out.forEach((r, z) -> {
      EAnnotation a = r.getEAnnotation(ZONE_ANNOTATION);
      if (!z.equals(a.getDetails().get(ZONE_KEY))) {
        a.getDetails().put(ZONE_KEY, z);
      }
    });
  }

  private static final String ZONE_ANNOTATION = "RegionAnnotationKey";
  private static final String ZONE_KEY = "RegionZoneKey";

  private static boolean cut(List<Node> rs, String prefix, Map<Node, String> out) {
    if (rs.size() == 1) {
      out.put(rs.get(0), prefix);
      return true;
    }
    for (boolean horizontal : new boolean[] { true, false }) {
      List<Node> sorted = new ArrayList<>(rs);
      sorted.sort((a, b) -> horizontal ? ((Bounds) a.getLayoutConstraint()).getY() - ((Bounds) b.getLayoutConstraint()).getY()
          : ((Bounds) a.getLayoutConstraint()).getX() - ((Bounds) b.getLayoutConstraint()).getX());
      int end = Integer.MIN_VALUE;
      for (int k = 1; k < sorted.size(); k++) {
        Bounds p = (Bounds) sorted.get(k - 1).getLayoutConstraint();
        end = Math.max(end, horizontal ? p.getY() + p.getHeight() : p.getX() + p.getWidth());
        Bounds q = (Bounds) sorted.get(k).getLayoutConstraint();
        if ((horizontal ? q.getY() : q.getX()) >= end - 2) { // a straight cut between the first k and the rest
          return cut(sorted.subList(0, k), prefix + (horizontal ? "T" : "L"), out)
              && cut(sorted.subList(k, sorted.size()), prefix + (horizontal ? "B" : "R"), out);
        }
      }
    }
    return false;
  }

  /** What Papyrus' CustomStateResizeCommand writes besides the shape's own bounds. */
  private static void writeComposite(Node n, Composite c, int w, int h) {
    if (c.label != null) {
      Bounds lb = bounds(c.label);
      lb.setWidth(w);
      lb.setHeight(c.zone);
    }
    Bounds cb = bounds(c.compartment);
    cb.setY(c.zone);
    cb.setWidth(w);
    cb.setHeight(h - c.zone);
  }

  private static Bounds bounds(Node n) {
    if (n.getLayoutConstraint() instanceof Bounds) {
      return (Bounds) n.getLayoutConstraint();
    }
    Bounds b = NotationFactory.eINSTANCE.createBounds();
    n.setLayoutConstraint(b);
    return b;
  }

  private static void setBounds(Node n, int x, int y, int w, int h) {
    Bounds b = bounds(n);
    if (b.getX() != x) {
      b.setX(x);
    }
    if (b.getY() != y) {
      b.setY(y);
    }
    if (b.getWidth() != w) {
      b.setWidth(w);
    }
    if (b.getHeight() != h) {
      b.setHeight(h);
    }
  }

  private static int depth(View v) {
    int n = 0;
    for (View p = DiagramOps.primaryParent(v); p != null; p = DiagramOps.primaryParent(p)) {
      n++;
    }
    return n;
  }

  // ---------------------------------------------------------------- edges

  @SuppressWarnings("unchecked")
  private static void applyEdges(ModelService.Session s, Diagram d, DiagramEditPart dep, Map<String, Object> edgesIn,
      String op, Result res) {
    IFigure layer = RenderOps.layer(dep);
    Map<View, IGraphicalEditPart> parts = parts(dep);
    List<Runnable> writes = new ArrayList<>();
    List<Edge> done = new ArrayList<>();
    for (Map.Entry<String, Object> en : edgesIn.entrySet()) {
      EObject o = d.eResource().getEObject(en.getKey());
      if (!(o instanceof Edge) || ((View) o).getDiagram() != d) {
        res.unknown.add(en.getKey());
        continue;
      }
      Edge e = (Edge) o;
      Map<String, Object> spec = (Map<String, Object>) en.getValue();
      // the boxes the anchors are relative to and clip against: the anchors' owner figures (Papyrus' node plates can
      // be a pixel off the drawn shape), else the shapes
      IGraphicalEditPart ce = parts.get(e);
      Connection conn = ce instanceof ConnectionEditPart ? ((ConnectionEditPart) ce).getConnectionFigure() : null;
      double[] src = anchorBox(conn == null ? null : conn.getSourceAnchor(), parts.get(e.getSource()), layer);
      double[] tgt = anchorBox(conn == null ? null : conn.getTargetAnchor(), parts.get(e.getTarget()), layer);
      List<double[]> pts = new ArrayList<>();
      boolean full = spec.get("points") instanceof List;
      for (Object p : (List<Object>) (full ? spec.get("points") : spec.getOrDefault("bendpoints", List.of()))) {
        pts.add(pt(p));
      }
      if (!full) {
        double[] first = pts.isEmpty() ? center(tgt) : pts.get(0);
        double[] last = pts.isEmpty() ? center(src) : pts.get(pts.size() - 1);
        pts.add(0, spec.get("source") instanceof List ? pt(spec.get("source")) : end(src, first));
        pts.add(spec.get("target") instanceof List ? pt(spec.get("target")) : end(tgt, last));
      }
      if (pts.size() < 2 || src == null || tgt == null) {
        res.unknown.add(en.getKey() + " (needs >= 2 points and both ends on the diagram)");
        continue;
      }
      clip(pts.get(0), pts.get(1), src);
      clip(pts.get(pts.size() - 1), pts.get(pts.size() - 2), tgt);
      Routing routing = routing(spec.get("routing"));
      if (spec.get("routing") != null && routing == null) {
        res.unknown.add(en.getKey() + " (routing " + spec.get("routing") + ")");
        continue;
      }
      double[] first = pts.get(0), last = pts.get(pts.size() - 1);
      List<RelativeBendpoint> bps = new ArrayList<>();
      for (double[] p : pts) {
        bps.add(new RelativeBendpoint((int) Math.round(p[0] - first[0]), (int) Math.round(p[1] - first[1]),
            (int) Math.round(p[0] - last[0]), (int) Math.round(p[1] - last[1])));
      }
      String sa = anchorId(src, first), ta = anchorId(tgt, last);
      writes.add(() -> {
        if (routing != null) {
          RoutingStyle rs = e instanceof RoutingStyle ? (RoutingStyle) e
              : (RoutingStyle) e.getStyle(NotationPackage.Literals.ROUTING_STYLE);
          if (rs == null) {
            rs = (RoutingStyle) e.createStyle(NotationPackage.Literals.ROUTING_STYLE);
          }
          rs.setRouting(routing); // Papyrus' CSS notation marks a set value as forced (ForceValueHelper)
        }
        RelativeBendpoints rb = e.getBendpoints() instanceof RelativeBendpoints ? (RelativeBendpoints) e.getBendpoints()
            : NotationFactory.eINSTANCE.createRelativeBendpoints();
        rb.setPoints(bps);
        if (e.getBendpoints() != rb) {
          e.setBendpoints(rb);
        }
        e.setSourceAnchor(anchor(e.getSourceAnchor(), sa));
        e.setTargetAnchor(anchor(e.getTargetAnchor(), ta));
      });
      done.add(e);
    }
    if (writes.isEmpty()) {
      return;
    }
    run(s, dep, op, () -> writes.forEach(Runnable::run));
    Map<View, IGraphicalEditPart> now = parts(dep);
    for (Edge e : done) {
      IGraphicalEditPart ep = now.get(e);
      res.appliedEdges.add(Json.obj("uid", ModelService.id(e), "points",
          ep instanceof ConnectionEditPart ? points((ConnectionEditPart) ep, layer) : null, "routing",
          ep instanceof ConnectionEditPart ? routing((ConnectionEditPart) ep) : null));
      res.edges++;
    }
  }

  private static double[] anchorBox(org.eclipse.draw2d.ConnectionAnchor a, IGraphicalEditPart ep, IFigure layer) {
    if (a != null && a.getOwner() != null) {
      return box(figBox(a.getOwner(), layer));
    }
    return ep == null ? null : box(RenderOps.absBox(ep, layer));
  }

  private static Routing routing(Object o) {
    if (o == null) {
      return null;
    }
    switch (String.valueOf(o).toLowerCase(Locale.ROOT)) {
    case "rectilinear":
    case "orthogonal":
    case "manhattan":
      return Routing.RECTILINEAR_LITERAL;
    case "oblique":
    case "straight":
    case "manual":
      return Routing.MANUAL_LITERAL;
    case "tree":
      return Routing.TREE_LITERAL;
    default:
      return null;
    }
  }

  /** The end on a box for the next point: straight across the facing side when the point is level with the box. */
  private static double[] end(double[] box, double[] next) {
    if (box == null) {
      return next.clone();
    }
    boolean inX = next[0] > box[0] && next[0] < box[0] + box[2];
    boolean inY = next[1] > box[1] && next[1] < box[1] + box[3];
    if (inX && !inY) {
      return new double[] { next[0], next[1] < box[1] ? box[1] : box[1] + box[3] };
    }
    if (inY && !inX) {
      return new double[] { next[0] < box[0] ? box[0] : box[0] + box[2], next[1] };
    }
    return center(box); // oblique: GMF clips the line from the centre at the outline
  }

  private static double[] center(double[] box) {
    return box == null ? new double[] { 0, 0 } : new double[] { box[0] + box[2] / 2, box[1] + box[3] / 2 };
  }

  /** Move end point p onto the face of box that looks at next, along the segment (orthogonal segments only). */
  private static void clip(double[] p, double[] next, double[] box) {
    boolean horizontal = Math.abs(p[1] - next[1]) < 0.5;
    boolean vertical = Math.abs(p[0] - next[0]) < 0.5;
    if (horizontal && !vertical && next[1] >= box[1] && next[1] <= box[1] + box[3]) {
      if (!(next[0] > box[0] && next[0] < box[0] + box[2])) {
        p[0] = next[0] < box[0] + box[2] / 2 ? box[0] : box[0] + box[2];
      }
    } else if (vertical && !horizontal && next[0] >= box[0] && next[0] <= box[0] + box[2]) {
      if (!(next[1] > box[1] && next[1] < box[1] + box[3])) {
        p[1] = next[1] < box[1] + box[3] / 2 ? box[1] : box[1] + box[3];
      }
    }
  }

  private static String anchorId(double[] owner, double[] p) {
    if (owner == null || owner[2] <= 0 || owner[3] <= 0) {
      return "(0.5,0.5)";
    }
    // GMF truncates the anchor point to whole pixels: aim a tenth of a pixel past the point, so 250.99997 cannot
    // become 250 (a pixel step in an orthogonal route)
    return String.format(Locale.ROOT, "(%s,%s)", fmt(clamp((p[0] + 0.1 - owner[0]) / owner[2])),
        fmt(clamp((p[1] + 0.1 - owner[1]) / owner[3])));
  }

  private static IdentityAnchor anchor(Object existing, String id) {
    IdentityAnchor a = existing instanceof IdentityAnchor ? (IdentityAnchor) existing
        : NotationFactory.eINSTANCE.createIdentityAnchor();
    a.setId(id);
    return a;
  }

  // ---------------------------------------------------------------- labels

  @SuppressWarnings("unchecked")
  private static void applyLabels(ModelService.Session s, Diagram d, DiagramEditPart dep, Map<String, Object> labelsIn,
      String op, Result res) {
    IFigure layer = RenderOps.layer(dep);
    Map<String, Node> views = new LinkedHashMap<>();
    for (String k : labelsIn.keySet()) {
      Node lv = labelView(d, k);
      if (lv == null) {
        res.unknown.add(k);
      } else {
        views.put(k, lv);
      }
    }
    // 1. wrap widths (the label's size depends on it, so before placing)
    Map<Node, Integer> widths = new LinkedHashMap<>();
    views.forEach((k, lv) -> {
      Map<String, Object> spec = (Map<String, Object>) labelsIn.get(k);
      if (!spec.containsKey("w")) {
        return;
      }
      if (!WrapGuardLabelEditPart.wrappable(lv)) {
        res.unknown.add(k + " (no wrap width for " + lv.getType() + ")");
        return;
      }
      int w = spec.get("w") == null ? -1 : (int) Math.round(num(spec.get("w"), -1));
      if (w != WrapGuardLabelEditPart.width(lv)) {
        widths.put(lv, w);
      }
    });
    if (!widths.isEmpty()) {
      run(s, dep, "label width", () -> widths.forEach((lv, w) -> {
        // replaced as a whole: the edit part hears it as a change of the view's eAnnotations
        EAnnotation old = lv.getEAnnotation(WrapGuardLabelEditPart.SOURCE);
        if (old != null) {
          lv.getEAnnotations().remove(old);
        }
        if (w > 0) {
          EAnnotation a = EcoreFactory.eINSTANCE.createEAnnotation();
          a.setSource(WrapGuardLabelEditPart.SOURCE);
          a.getDetails().put(WrapGuardLabelEditPart.KEY, String.valueOf(w));
          lv.getEAnnotations().add(a);
        }
      }));
    }
    // 2. positions: the offset Papyrus' locator turns into the requested top-left, against the edge as drawn now
    Map<Node, int[]> offsets = new LinkedHashMap<>();
    Map<Node, double[]> wanted = new LinkedHashMap<>();
    for (int pass = 0; pass < 2; pass++) {
      Map<View, IGraphicalEditPart> parts = parts(dep);
      offsets.clear();
      views.forEach((k, lv) -> {
        Map<String, Object> spec = (Map<String, Object>) labelsIn.get(k);
        IGraphicalEditPart ep = parts.get(lv);
        if (!(spec.get("x") instanceof Number || spec.get("y") instanceof Number) || !(ep instanceof LabelEditPart)
            || !(lv.getLayoutConstraint() instanceof Location)) {
          return;
        }
        IFigure fig = ep.getFigure();
        PrecisionRectangle cur = figBox(fig, layer);
        double[] want = wanted.computeIfAbsent(lv, x -> new double[] { num(spec.get("x"), cur.preciseX()),
            num(spec.get("y"), cur.preciseY()) });
        if (Math.abs(cur.preciseX() - want[0]) < 1 && Math.abs(cur.preciseY() - want[1]) < 1) {
          return;
        }
        Location l = (Location) lv.getLayoutConstraint();
        int[] off;
        if (ep.getParent() instanceof ConnectionEditPart && ep instanceof PapyrusLabelEditPart) {
          // the inverse of PapyrusLabelLocator (what Papyrus' own label drag policy does)
          PrecisionRectangle r = new PrecisionRectangle(want[0], want[1], cur.preciseWidth(), cur.preciseHeight());
          layer.translateToAbsolute(r);
          fig.translateToRelative(r);
          Rectangle rr = r.getCopy();
          int align = ((PapyrusLabelEditPart) ep).getTextAlignment();
          if (align == org.eclipse.draw2d.PositionConstants.LEFT) {
            rr.translate(-fig.getBounds().width / 2, 0);
          } else if (align == org.eclipse.draw2d.PositionConstants.RIGHT) {
            rr.translate(fig.getBounds().width / 2, 0);
          }
          Point ref = ((PapyrusLabelEditPart) ep).getPapyrusLabelLocator() != null
              ? ((PapyrusLabelEditPart) ep).getPapyrusLabelLocator().getReferencePoint()
              : ((LabelEditPart) ep).getReferencePoint();
          Point o = PapyrusLabelHelper.offsetFromRelativeCoordinate(fig, rr, ref);
          off = new int[] { o.x, o.y };
        } else {
          // node labels: the offset is a plain translation
          off = new int[] { (int) Math.round(l.getX() + want[0] - cur.preciseX()),
              (int) Math.round(l.getY() + want[1] - cur.preciseY()) };
        }
        if (off[0] != l.getX() || off[1] != l.getY()) {
          offsets.put(lv, off);
        }
      });
      if (offsets.isEmpty()) {
        break;
      }
      run(s, dep, pass == 0 ? op + " labels" : "puppet: labels settle",
          () -> offsets.forEach((lv, o) -> {
            Location l = (Location) lv.getLayoutConstraint();
            l.setX(o[0]);
            l.setY(o[1]);
          }));
      if (pass == 0) {
        res.labelsMoved = offsets.size();
      }
    }
    Map<View, IGraphicalEditPart> parts = parts(dep);
    views.forEach((k, lv) -> {
      IGraphicalEditPart ep = parts.get(lv);
      if (ep != null) {
        res.appliedLabels.add(Json.obj("id", k, "uid", ModelService.id(lv), "abs", rect(figBox(ep.getFigure(), layer)),
            "text", text(ep.getFigure())));
      }
    });
  }

  /** A label view by "&lt;owner uid&gt;:&lt;viewType&gt;" (the contract's label id) or by its own uid. */
  private static Node labelView(Diagram d, String id) {
    EObject o = d.eResource().getEObject(id);
    if (o instanceof Node && ((View) o).getDiagram() == d && ((Node) o).getLayoutConstraint() instanceof Location) {
      return (Node) o;
    }
    int i = id.lastIndexOf(':');
    if (i <= 0) {
      return null;
    }
    EObject owner = d.eResource().getEObject(id.substring(0, i));
    if (!(owner instanceof View) || ((View) owner).getDiagram() != d) {
      return null;
    }
    for (Object c : ((View) owner).getChildren()) {
      if (c instanceof Node && id.substring(i + 1).equals(((Node) c).getType())) {
        return (Node) c;
      }
    }
    return null;
  }

  // ---------------------------------------------------------------- helpers

  static Map<View, IGraphicalEditPart> parts(DiagramEditPart dep) {
    Map<View, IGraphicalEditPart> out = new LinkedHashMap<>();
    for (Object o : dep.getViewer().getEditPartRegistry().entrySet()) {
      Map.Entry<?, ?> en = (Map.Entry<?, ?>) o;
      if (en.getKey() instanceof View && en.getValue() instanceof IGraphicalEditPart) {
        out.put((View) en.getKey(), (IGraphicalEditPart) en.getValue());
      }
    }
    return out;
  }

  private static List<Object> points(ConnectionEditPart ep, IFigure layer) {
    IFigure fig = ep.getFigure();
    PointList pl = ((Connection) fig).getPoints().getCopy();
    fig.translateToAbsolute(pl);
    layer.translateToRelative(pl);
    List<Object> pts = new ArrayList<>();
    for (int i = 0; i < pl.size(); i++) {
      PrecisionPoint p = new PrecisionPoint(pl.getPoint(i));
      pts.add(List.of(r2(p.preciseX()), r2(p.preciseY())));
    }
    return pts;
  }

  private static PrecisionRectangle figBox(IFigure fig, IFigure layer) {
    PrecisionRectangle b = new PrecisionRectangle(fig.getBounds());
    fig.translateToAbsolute(b);
    layer.translateToRelative(b);
    return b;
  }

  /**
   * A pseudostate's name label ({@code Pseudostate_*FloatingNameLabel}) on a shown pseudostate: listed by /notation
   * also with an empty name or hidden (then {@code visible: false}), so that a layout can always place it.
   */
  private static boolean pseudostateNameLabel(View v, IGraphicalEditPart ep) {
    View owner = v.eContainer() instanceof View ? (View) v.eContainer() : null;
    return ep instanceof LabelEditPart && v instanceof Node && v.getType() != null
        && v.getType().startsWith("Pseudostate_") && v.getType().endsWith("FloatingNameLabel")
        && v.getElement() instanceof org.eclipse.uml2.uml.Pseudostate && owner != null && owner.isVisible()
        && ep.getParent() instanceof IGraphicalEditPart
        && ((IGraphicalEditPart) ep.getParent()).getFigure().isShowing();
  }

  private static String text(IFigure fig) {
    if (fig == null) {
      return null;
    }
    if (fig instanceof ColouredLabel) {
      return ((ColouredLabel) fig).getDisplayedText(); // as painted, with the wrap's line breaks
    }
    try {
      Object t = fig.getClass().getMethod("getText").invoke(fig);
      return t instanceof String ? (String) t : null;
    } catch (ReflectiveOperationException | RuntimeException e) {
      return null;
    }
  }

  private static double[] box(PrecisionRectangle r) {
    return new double[] { r.preciseX(), r.preciseY(), r.preciseWidth(), r.preciseHeight() };
  }

  private static List<Object> rect(PrecisionRectangle r) {
    return List.of(r2(r.preciseX()), r2(r.preciseY()), r2(r.preciseWidth()), r2(r.preciseHeight()));
  }

  private static double r2(double v) {
    return Math.round(v * 100) / 100.0;
  }

  private static String fmt(double v) {
    String s = String.format(Locale.ROOT, "%.6f", v).replaceAll("0+$", "");
    return s.endsWith(".") ? s + "0" : s;
  }

  private static double clamp(double v) {
    return Math.max(0, Math.min(1, v));
  }

  private static double[] pt(Object o) {
    List<?> l = (List<?>) o;
    return new double[] { ((Number) l.get(0)).doubleValue(), ((Number) l.get(1)).doubleValue() };
  }

  private static double num(Object v, double dflt) {
    return v instanceof Number ? ((Number) v).doubleValue() : v == null ? dflt : Double.parseDouble(String.valueOf(v));
  }
}
