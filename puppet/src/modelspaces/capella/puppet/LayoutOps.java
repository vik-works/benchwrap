// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.function.Function;

import org.eclipse.draw2d.Connection;
import org.eclipse.draw2d.IFigure;
import org.eclipse.draw2d.geometry.PointList;
import org.eclipse.draw2d.geometry.PrecisionPoint;
import org.eclipse.draw2d.geometry.PrecisionRectangle;
import org.eclipse.draw2d.geometry.Rectangle;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EStructuralFeature;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.gef.GraphicalEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.DiagramEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IBorderItemEditPart;
import org.eclipse.gmf.runtime.notation.Bounds;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.Edge;
import org.eclipse.gmf.runtime.notation.IdentityAnchor;
import org.eclipse.gmf.runtime.notation.LayoutConstraint;
import org.eclipse.gmf.runtime.notation.Node;
import org.eclipse.gmf.runtime.notation.NotationFactory;
import org.eclipse.gmf.runtime.notation.RelativeBendpoints;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.gmf.runtime.notation.datatype.RelativeBendpoint;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.DDiagramElement;
import org.eclipse.sirius.diagram.DEdge;
import org.eclipse.sirius.diagram.EdgeStyle;
import org.eclipse.sirius.diagram.ui.business.api.view.SiriusGMFHelper;
import org.eclipse.sirius.diagram.ui.provider.DiagramUIPlugin;
import org.eclipse.sirius.diagram.ui.tools.internal.part.OffscreenEditPartFactory;
import org.eclipse.swt.widgets.Shell;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * Spike 3: layout write-back. Reads the stored GMF notation together with the geometry the real Sirius figures give it
 * (offscreen edit parts, the same ones the SVG export builds), and writes an externally computed layout (ELK) back
 * into the notation in absolute diagram coordinates. The puppet owns the coordinate conversion (container insets,
 * compartment origins, border-node frames, relative bendpoints, identity anchors), so clients only ever speak
 * absolute diagram coordinates, the same space as the SVG.
 */
final class LayoutOps {

  private LayoutOps() {
  }

  /** Geometry of one view as the figures draw it, in absolute diagram coordinates. */
  static final class Geo {
    PrecisionRectangle abs;
    /** Origin of the coordinate system the view's notation Bounds live in (absolute). */
    PrecisionPoint frame;
    boolean border;
    PointList points;
    String text;
  }

  // ---------------------------------------------------------------- offscreen figures

  static <T> T withFigures(Session s, DDiagram d, Function<Map<View, Geo>, T> f) {
    return withFigures(s, d, (dep, geo) -> f.apply(geo));
  }

  static <T> T withFigures(Session s, DDiagram d, java.util.function.BiFunction<DiagramEditPart, Map<View, Geo>, T> f) {
    Diagram gmf = SiriusGMFHelper.getGmfDiagram(d);
    if (gmf == null) {
      throw new IllegalStateException("diagram has no GMF notation: " + d.getUid());
    }
    Shell shell = new Shell();
    try {
      DiagramEditPart dep = OffscreenEditPartFactory.getInstance().createDiagramEditPart(gmf, shell,
          DiagramUIPlugin.DIAGRAM_PREFERENCES_HINT);
      dep.getViewer().flush();
      dep.getFigure().validate();
      IFigure root = dep.getFigure();
      Map<View, Geo> geo = new HashMap<>();
      for (Object o : dep.getViewer().getEditPartRegistry().entrySet()) {
        Map.Entry<?, ?> en = (Map.Entry<?, ?>) o;
        if (!(en.getKey() instanceof View) || !(en.getValue() instanceof GraphicalEditPart)) {
          continue;
        }
        View v = (View) en.getKey();
        GraphicalEditPart ep = (GraphicalEditPart) en.getValue();
        IFigure fig = ep.getFigure();
        Geo g = new Geo();
        if (fig instanceof Connection) {
          PointList pl = ((Connection) fig).getPoints().getCopy();
          fig.translateToAbsolute(pl);
          root.translateToRelative(pl);
          root.translateFromParent(pl);
          g.points = pl;
        } else if (v instanceof Node) {
          g.border = ep instanceof IBorderItemEditPart;
          // Border items are drawn by a wrapper figure; the main figure is what notation Bounds describe.
          IFigure main = ep instanceof IBorderItemEditPart ? fig
              : (ep instanceof org.eclipse.gmf.runtime.diagram.ui.editparts.AbstractBorderedShapeEditPart
                  ? ((org.eclipse.gmf.runtime.diagram.ui.editparts.AbstractBorderedShapeEditPart) ep).getMainFigure()
                  : fig);
          g.abs = abs(main, main.getBounds(), root);
          g.text = text(fig); // WrappingLabel, SiriusWrapLabel, draw2d Label: all have getText()
          IFigure frameFig = (ep instanceof org.eclipse.gmf.runtime.diagram.ui.editparts.AbstractBorderedShapeEditPart)
              ? fig.getParent() : main.getParent();
          if (frameFig != null) {
            PrecisionPoint p = new PrecisionPoint(0, 0);
            frameFig.translateToParent(p);
            frameFig.translateToAbsolute(p);
            root.translateToRelative(p);
            root.translateFromParent(p);
            g.frame = p;
          }
        }
        geo.put(v, g);
      }
      return f.apply(dep, geo);
    } finally {
      shell.dispose();
      DiagramOps.disposeRenderOperations(s);
    }
  }

  private static String text(IFigure fig) {
    if (fig == null) {
      return null;
    }
    try {
      Object t = fig.getClass().getMethod("getText").invoke(fig);
      return t instanceof String ? (String) t : null;
    } catch (ReflectiveOperationException | RuntimeException e) {
      return null;
    }
  }

  private static PrecisionRectangle abs(IFigure fig, Rectangle r, IFigure root) {
    PrecisionRectangle p = new PrecisionRectangle(r);
    fig.translateToAbsolute(p);
    root.translateToRelative(p);
    root.translateFromParent(p);
    return p;
  }

  // ---------------------------------------------------------------- dump

  static Object notation(String aird, String rep) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    return withFigures(s, d, geo -> {
      List<Object> nodes = new ArrayList<>();
      List<Object> edges = new ArrayList<>();
      for (DDiagramElement e : d.getDiagramElements()) {
        View v = SiriusGMFHelper.getGmfView(e);
        if (v == null) {
          continue;
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("uid", e.getUid());
        m.put("kind", e.eClass().getName());
        m.put("mapping", e.getDiagramElementMapping() == null ? null : e.getDiagramElementMapping().getName());
        m.put("name", e.getName());
        m.put("visible", e.isVisible());
        EObject t = e.getTarget();
        m.put("targetId", t == null ? null : org.eclipse.emf.ecore.util.EcoreUtil.getID(t));
        m.put("targetType", t == null ? null : t.eClass().getName());
        m.put("viewType", v.getType());
        Geo g = geo.get(v);
        if (e instanceof DEdge) {
          DEdge de = (DEdge) e;
          m.put("source", de.getSourceNode() instanceof DDiagramElement ? ((DDiagramElement) de.getSourceNode()).getUid() : null);
          m.put("target", de.getTargetNode() instanceof DDiagramElement ? ((DDiagramElement) de.getTargetNode()).getUid() : null);
          if (de.getOwnedStyle() instanceof EdgeStyle) {
            m.put("routing", ((EdgeStyle) de.getOwnedStyle()).getRoutingStyle().getLiteral());
          }
          Edge ev = (Edge) v;
          m.put("sourceAnchor", ev.getSourceAnchor() instanceof IdentityAnchor ? ((IdentityAnchor) ev.getSourceAnchor()).getId() : null);
          m.put("targetAnchor", ev.getTargetAnchor() instanceof IdentityAnchor ? ((IdentityAnchor) ev.getTargetAnchor()).getId() : null);
          if (ev.getBendpoints() instanceof RelativeBendpoints) {
            List<Object> bps = new ArrayList<>();
            for (Object o : ((RelativeBendpoints) ev.getBendpoints()).getPoints()) {
              RelativeBendpoint b = (RelativeBendpoint) o;
              bps.add(List.of(b.getSourceX(), b.getSourceY(), b.getTargetX(), b.getTargetY()));
            }
            m.put("bendpoints", bps);
          }
          m.put("points", g == null || g.points == null ? null : points(g.points));
          edges.add(m);
        } else {
          EObject parent = e.eContainer();
          m.put("parent", parent instanceof DDiagramElement ? ((DDiagramElement) parent).getUid() : null);
          m.put("border", "ownedBorderedNodes".equals(e.eContainingFeature().getName()));
          if (DropOps.pinned(e)) {
            m.put("pinned", true);
          }
          LayoutConstraint lc = ((Node) v).getLayoutConstraint();
          if (lc instanceof Bounds) {
            Bounds b = (Bounds) lc;
            m.put("notation", List.of(b.getX(), b.getY(), b.getWidth(), b.getHeight()));
          }
          if (g != null && g.abs != null) {
            m.put("abs", rect(g.abs));
            m.put("frame", g.frame == null ? null : List.of(r2(g.frame.preciseX()), r2(g.frame.preciseY())));
          }
          nodes.add(m);
        }
      }
      List<Object> labels = new ArrayList<>();
      for (DDiagramElement e : d.getDiagramElements()) {
        View v = SiriusGMFHelper.getGmfView(e);
        if (v == null || !e.isVisible()) {
          continue;
        }
        for (Node lv : labelViews(v)) {
          Geo g = geo.get(lv);
          if (g == null || g.abs == null || g.abs.preciseWidth() <= 0) {
            continue;
          }
          String text = g.text;
          if (text == null || text.isBlank()) {
            continue;
          }
          int[] off = offset(lv);
          labels.add(Json.obj("id", e.getUid() + ":" + lv.getType(), "owner", e.getUid(), "viewType", lv.getType(),
              "text", text, "offset", List.of(off[0], off[1]), "abs", rect(g.abs)));
        }
      }
      return Json.obj("diagram", d.getName(), "uid", d.getUid(), "nodes", nodes, "edges", edges, "labels", labels);
    });
  }

  private static Map<String, double[]> measureLabels(Session s, DDiagram d, java.util.Set<String> ids,
      Map<String, Node> viewsOut) {
    Map<String, double[]> out = new HashMap<>();
    withFigures(s, d, geo -> {
      for (DDiagramElement e : d.getDiagramElements()) {
        View v = SiriusGMFHelper.getGmfView(e);
        if (v == null) {
          continue;
        }
        for (Node lv : labelViews(v)) {
          String id = e.getUid() + ":" + lv.getType();
          Geo g = geo.get(lv);
          if (ids.contains(id) && g != null && g.abs != null) {
            out.put(id, new double[] { g.abs.preciseX(), g.abs.preciseY() });
            viewsOut.put(id, lv);
          }
        }
      }
      return null;
    });
    return out;
  }

  /**
   * Hit-test map for the exported SVG: every visible diagram element with its box (or polyline) in SVG coordinates.
   * The export crops to GMF's image rectangle (all primary edit parts + 10px margin); use the same computation.
   */
  @SuppressWarnings("unchecked")
  static Object svgmap(String aird, String rep) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    return withFigures(s, d, (dep, geo) -> {
      List<org.eclipse.gmf.runtime.diagram.ui.editparts.IGraphicalEditPart> parts = new ArrayList<>(dep.getPrimaryEditParts());
      Rectangle img = org.eclipse.gmf.runtime.diagram.ui.render.util.DiagramImageUtils.calculateImageRectangle(parts, 10,
          new org.eclipse.draw2d.geometry.Dimension(100, 100));
      // calculateImageRectangle works in absolute coordinates; convert to our diagram coordinates
      PrecisionRectangle r0 = new PrecisionRectangle(img);
      dep.getFigure().translateToRelative(r0);
      dep.getFigure().translateFromParent(r0);
      double ox = r0.preciseX(), oy = r0.preciseY();
      List<Object> items = new ArrayList<>();
      for (DDiagramElement e : d.getDiagramElements()) {
        View v = SiriusGMFHelper.getGmfView(e);
        Geo g = v == null ? null : geo.get(v);
        if (g == null || !e.isVisible()) {
          continue;
        }
        EObject t = e.getTarget();
        EObject sem = t;
        if (t != null && "Part".equals(t.eClass().getName())) { // Capella: a PC on a diagram is a Part; show its type
          EStructuralFeature at = t.eClass().getEStructuralFeature("abstractType");
          Object type = at == null ? null : t.eGet(at);
          if (type instanceof EObject) {
            sem = (EObject) type;
          }
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("uid", e.getUid());
        m.put("name", e.getName());
        m.put("targetId", t == null ? null : org.eclipse.emf.ecore.util.EcoreUtil.getID(t));
        m.put("semanticId", sem == null ? null : org.eclipse.emf.ecore.util.EcoreUtil.getID(sem));
        m.put("type", sem == null ? null : sem.eClass().getName());
        m.put("icon", Icons.key(sem));
        int depth = 0;
        for (EObject p = e.eContainer(); p instanceof DDiagramElement; p = p.eContainer()) {
          depth++;
        }
        m.put("depth", depth);
        m.put("parent", e.eContainer() instanceof DDiagramElement ? ((DDiagramElement) e.eContainer()).getUid() : null);
        if (DropOps.pinned(e)) {
          m.put("pinned", true);
        }
        if (e instanceof org.eclipse.sirius.diagram.DEdge) {
          org.eclipse.sirius.diagram.DEdge de = (org.eclipse.sirius.diagram.DEdge) e;
          m.put("source", de.getSourceNode() instanceof DDiagramElement ? ((DDiagramElement) de.getSourceNode()).getUid() : null);
          m.put("target", de.getTargetNode() instanceof DDiagramElement ? ((DDiagramElement) de.getTargetNode()).getUid() : null);
        }
        if (g.points != null) {
          m.put("kind", "edge");
          List<Object> pts = new ArrayList<>();
          for (int i = 0; i < g.points.size(); i++) {
            pts.add(List.of(r2(g.points.getPoint(i).x - ox), r2(g.points.getPoint(i).y - oy)));
          }
          m.put("points", pts);
        } else if (g.abs != null) {
          m.put("kind", "ownedBorderedNodes".equals(e.eContainingFeature().getName()) ? "port" : "node");
          m.put("box", List.of(r2(g.abs.preciseX() - ox), r2(g.abs.preciseY() - oy), r2(g.abs.preciseWidth()),
              r2(g.abs.preciseHeight())));
        } else {
          continue;
        }
        items.add(m);
      }
      items.addAll(NoteOps.items(geo, ox, oy)); // notes, texts, note attachments (GMF-only views)
      return Json.obj("width", img.width, "height", img.height, "origin", List.of(r2(ox), r2(oy)), "elements", items);
    });
  }

  /** Externally placed label views of an element: edge name labels (Bounds offsets) and node labels with a Location. */
  static List<Node> labelViews(View v) {
    List<Node> out = new ArrayList<>();
    for (Object o : v.getChildren()) {
      if (!(o instanceof Node) || !((Node) o).isVisible()) {
        continue;
      }
      Node n = (Node) o;
      boolean edgeLabel = v instanceof Edge && n.getLayoutConstraint() instanceof Bounds;
      boolean nodeLabel = v instanceof Node && n.getLayoutConstraint() instanceof org.eclipse.gmf.runtime.notation.Location
          && !(n.getLayoutConstraint() instanceof Bounds) && n.getElement() == null;
      if (edgeLabel || nodeLabel) {
        out.add(n);
      }
    }
    return out;
  }

  private static int[] offset(Node lv) {
    org.eclipse.gmf.runtime.notation.Location l = (org.eclipse.gmf.runtime.notation.Location) lv.getLayoutConstraint();
    return new int[] { l.getX(), l.getY() };
  }

  private static List<Object> points(PointList pl) {
    List<Object> out = new ArrayList<>();
    for (int i = 0; i < pl.size(); i++) {
      out.add(List.of(pl.getPoint(i).x, pl.getPoint(i).y));
    }
    return out;
  }

  private static List<Object> rect(PrecisionRectangle r) {
    return List.of(r2(r.preciseX()), r2(r.preciseY()), r2(r.preciseWidth()), r2(r.preciseHeight()));
  }

  private static double r2(double v) {
    return Math.round(v * 100) / 100.0;
  }

  // ---------------------------------------------------------------- apply

  /**
   * Apply a layout given in absolute diagram coordinates:
   *
   * <pre>
   * {"nodes": {"&lt;diagram element uid&gt;": {"x":..,"y":..,"w":..,"h":..}},   w/h optional (-1 = auto size)
   *  "edges": {"&lt;uid&gt;": {"points": [[x,y],...]}}}                       first/last = attach points on the ends
   * </pre>
   *
   * Notation is relative: a node's Bounds live in its parent's content frame (below the header, inside the border),
   * border nodes in the parent figure's frame. The frame offset of every parent is measured on the real figures before
   * the change, so header heights and insets come from Sirius itself, not from constants.
   */
  @SuppressWarnings("unchecked")
  static Object apply(String aird, String rep, String body) {
    return apply(aird, rep, body, "layout: apply");
  }

  /** @param label command label; a "puppet: …" label folds the move into the preceding user command for undo */
  static Object apply(String aird, String rep, String body, String label) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    DiagramOps.ensureFresh(s, d);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body);
    Map<String, Object> nodesIn = (Map<String, Object>) in.getOrDefault("nodes", Map.of());
    Map<String, Object> edgesIn = (Map<String, Object>) in.getOrDefault("edges", Map.of());

    Map<String, DDiagramElement> byUid = new HashMap<>();
    for (DDiagramElement e : d.getDiagramElements()) {
      byUid.put(e.getUid(), e);
    }
    // 1. measure frames on the current figures
    Map<String, double[]> frameOffset = new HashMap<>(); // node uid -> (frame - parentAbs)
    Map<String, double[]> absBefore = new HashMap<>();
    withFigures(s, d, geo -> {
      for (DDiagramElement e : d.getDiagramElements()) {
        View v = SiriusGMFHelper.getGmfView(e);
        Geo g = v == null ? null : geo.get(v);
        if (g == null || g.abs == null) {
          continue;
        }
        absBefore.put(e.getUid(), new double[] { g.abs.preciseX(), g.abs.preciseY(), g.abs.preciseWidth(), g.abs.preciseHeight() });
      }
      for (DDiagramElement e : d.getDiagramElements()) {
        View v = SiriusGMFHelper.getGmfView(e);
        Geo g = v == null ? null : geo.get(v);
        if (g == null || g.frame == null) {
          continue;
        }
        if (g.border) {
          // GMF convention: border item Bounds are relative to the parent's main figure (top-left).
          frameOffset.put(e.getUid(), new double[] { 0, 0 });
          continue;
        }
        double px = 0, py = 0;
        if (e.eContainer() instanceof DDiagramElement) {
          double[] pa = absBefore.get(((DDiagramElement) e.eContainer()).getUid());
          if (pa != null) {
            px = pa[0];
            py = pa[1];
          }
        }
        frameOffset.put(e.getUid(), new double[] { g.frame.preciseX() - px, g.frame.preciseY() - py });
      }
      return null;
    });

    // target absolute rectangles: input where given, else current geometry
    Map<String, double[]> target = new HashMap<>(absBefore);
    for (Map.Entry<String, Object> en : nodesIn.entrySet()) {
      Map<String, Object> r = (Map<String, Object>) en.getValue();
      double[] old = absBefore.getOrDefault(en.getKey(), new double[] { 0, 0, -1, -1 });
      target.put(en.getKey(), new double[] { num(r, "x", old[0]), num(r, "y", old[1]), num(r, "w", old[2]), num(r, "h", old[3]) });
    }

    List<String> unknown = new ArrayList<>();
    int[] counts = new int[2];
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    long t0 = System.nanoTime();
    // edges only (routing): no empty node command on the stack; the settle command carries the label instead, so a
    // stack undo takes back exactly this operation
    java.util.Set<String> shifted = new java.util.LinkedHashSet<>(); // containers grown + boxes pushed aside
    Map<String, int[]> setAt = new java.util.LinkedHashMap<>(); // relative bounds x/y as placed, per moved node
    Map<String, double[]> intended = new java.util.HashMap<>(); // absolute box as asked, per moved node
    RecordingCommand nodeCmd = new RecordingCommand(domain, label) {
      @Override
      protected void doExecute() {
        for (Map.Entry<String, Object> en : nodesIn.entrySet()) {
          DDiagramElement e = byUid.get(en.getKey());
          View v = e == null ? null : SiriusGMFHelper.getGmfView(e);
          if (!(v instanceof Node) || !frameOffset.containsKey(en.getKey())) {
            unknown.add(en.getKey());
            continue;
          }
          Map<String, Object> r = (Map<String, Object>) en.getValue();
          double[] tr = target.get(en.getKey());
          double[] off = frameOffset.get(en.getKey());
          double px = 0, py = 0;
          if (e.eContainer() instanceof DDiagramElement) {
            double[] pt = target.get(((DDiagramElement) e.eContainer()).getUid());
            px = pt[0];
            py = pt[1];
          }
          Node n = (Node) v;
          Bounds b = n.getLayoutConstraint() instanceof Bounds ? (Bounds) n.getLayoutConstraint() : null;
          if (b == null) {
            b = NotationFactory.eINSTANCE.createBounds();
            n.setLayoutConstraint(b);
          }
          b.setX((int) Math.round(tr[0] - px - off[0]));
          b.setY((int) Math.round(tr[1] - py - off[1]));
          if (r.containsKey("w")) {
            b.setWidth((int) Math.round(tr[2]));
          }
          if (r.containsKey("h")) {
            b.setHeight((int) Math.round(tr[3]));
          }
          counts[0]++;
          setAt.put(en.getKey(), new int[] { b.getX(), b.getY() });
          intended.put(en.getKey(), tr.clone());
        }
        // before growing: where the placed boxes' containers are (grow() may push one aside to make room)
        Map<String, double[]> before = new java.util.HashMap<>();
        for (String uid : setAt.keySet()) {
          for (EObject pe = byUid.get(uid).eContainer(); pe instanceof DDiagramElement; pe = pe.eContainer()) {
            String pu = ((DDiagramElement) pe).getUid();
            if (target.get(pu) != null) {
              before.putIfAbsent(pu, target.get(pu).clone());
            }
          }
        }
        grow(nodesIn.keySet(), byUid, target, shifted);
        // several boxes placed at once (a group move): one container growing may push another placed box's container;
        // the user put that box somewhere, so it stays there (if it still fits), and its containers grow around it
        java.util.Set<String> corrected = new java.util.LinkedHashSet<>();
        for (Map.Entry<String, int[]> en : setAt.entrySet()) {
          DDiagramElement e = byUid.get(en.getKey());
          double dx = 0, dy = 0;
          for (EObject pe = e.eContainer(); pe instanceof DDiagramElement; pe = pe.eContainer()) {
            String pu = ((DDiagramElement) pe).getUid();
            double[] b0 = before.get(pu), b1 = target.get(pu);
            if (b0 != null && b1 != null) {
              dx += b1[0] - b0[0];
              dy += b1[1] - b0[1];
            }
          }
          Bounds b = (Bounds) ((Node) SiriusGMFHelper.getGmfView(e)).getLayoutConstraint();
          int nx = (int) Math.round(en.getValue()[0] - dx);
          int ny = (int) Math.round(en.getValue()[1] - dy);
          // pushed itself (beside a grown box) or carried by a pushed container: back to where it was put
          if ((b.getX() != nx || b.getY() != ny) && nx >= 0 && ny >= 0) {
            b.setX(nx);
            b.setY(ny);
            target.put(en.getKey(), intended.get(en.getKey()));
            corrected.add(en.getKey());
          }
        }
        if (!corrected.isEmpty()) {
          grow(corrected, byUid, target, shifted);
        }
      }
    };
    if (!nodesIn.isEmpty()) {
      domain.getCommandStack().execute(nodeCmd);
    }

    // 2. settle: Sirius' border locator has the last word on where a port is drawn (left/top ports 2px outside, right/
    // bottom ports flush inside). Write what it draws back into the notation, as an interactive drop would, so stored
    // and drawn geometry agree. Then route edges against the drawn boxes: GMF clips each end to the face of the
    // source/target box that looks at the next point, so do the same and compute identity anchors from it.
    Map<String, double[]> drawn = new HashMap<>();
    withFigures(s, d, geo -> {
      for (DDiagramElement e : d.getDiagramElements()) {
        View v = SiriusGMFHelper.getGmfView(e);
        Geo g = v == null ? null : geo.get(v);
        if (g != null && g.abs != null) {
          drawn.put(e.getUid(), new double[] { g.abs.preciseX(), g.abs.preciseY(), g.abs.preciseWidth(), g.abs.preciseHeight() });
        }
      }
      return null;
    });
    int[] snapped = { 0 };
    List<Object> edgesOut = new ArrayList<>();
    domain.getCommandStack().execute(new RecordingCommand(domain, nodesIn.isEmpty() ? label : "puppet: layout settle") {
      @Override
      protected void doExecute() {
        for (String uid : nodesIn.keySet()) {
          DDiagramElement e = byUid.get(uid);
          View v = e == null ? null : SiriusGMFHelper.getGmfView(e);
          if (!(v instanceof Node) || !"ownedBorderedNodes".equals(e.eContainingFeature().getName())) {
            continue;
          }
          double[] me = drawn.get(uid);
          double[] pa = drawn.get(((DDiagramElement) e.eContainer()).getUid());
          Bounds b = (Bounds) ((Node) v).getLayoutConstraint();
          if (me == null || pa == null || b == null) {
            continue;
          }
          int x = (int) Math.round(me[0] - pa[0]);
          int y = (int) Math.round(me[1] - pa[1]);
          if (x != b.getX() || y != b.getY()) {
            b.setX(x);
            b.setY(y);
            snapped[0]++;
          }
        }
        for (Map.Entry<String, Object> en : edgesIn.entrySet()) {
          DDiagramElement e = byUid.get(en.getKey());
          View v = e == null ? null : SiriusGMFHelper.getGmfView(e);
          if (!(v instanceof Edge) || !(e instanceof DEdge)) {
            unknown.add(en.getKey());
            continue;
          }
          List<Object> raw = (List<Object>) ((Map<String, Object>) en.getValue()).get("points");
          if (raw == null || raw.size() < 2) {
            unknown.add(en.getKey() + " (needs >= 2 points)");
            continue;
          }
          List<double[]> pts = new ArrayList<>();
          for (Object o : raw) {
            pts.add(pt(o));
          }
          DEdge de = (DEdge) e;
          double[] src = drawn.get(((DDiagramElement) de.getSourceNode()).getUid());
          double[] tgt = drawn.get(((DDiagramElement) de.getTargetNode()).getUid());
          clip(pts.get(0), pts.get(1), src);
          clip(pts.get(pts.size() - 1), pts.get(pts.size() - 2), tgt);
          double[] first = pts.get(0);
          double[] last = pts.get(pts.size() - 1);
          Edge ev = (Edge) v;
          List<RelativeBendpoint> bps = new ArrayList<>();
          List<Object> outPts = new ArrayList<>();
          for (double[] p : pts) {
            bps.add(new RelativeBendpoint((int) Math.round(p[0] - first[0]), (int) Math.round(p[1] - first[1]),
                (int) Math.round(p[0] - last[0]), (int) Math.round(p[1] - last[1])));
            outPts.add(List.of(Math.round(p[0]), Math.round(p[1])));
          }
          RelativeBendpoints rb = ev.getBendpoints() instanceof RelativeBendpoints ? (RelativeBendpoints) ev.getBendpoints()
              : NotationFactory.eINSTANCE.createRelativeBendpoints();
          rb.setPoints(bps);
          if (ev.getBendpoints() != rb) {
            ev.setBendpoints(rb);
          }
          ev.setSourceAnchor(anchor(ev.getSourceAnchor(), src, first));
          ev.setTargetAnchor(anchor(ev.getTargetAnchor(), tgt, last));
          edgesOut.add(Json.obj("uid", en.getKey(), "points", outPts));
          counts[1]++;
        }
      }
    });
    // 3. labels: their notation is an offset from a reference point GMF computes (edge midpoint, port, ...), for edge
    // labels in a frame rotated with the edge segment. Instead of re-implementing each locator, measure the drawn
    // label, probe how a known offset change moves it, and solve for the offset that lands on the requested spot.
    Map<String, Object> labelsIn = (Map<String, Object>) in.getOrDefault("labels", Map.of());
    int[] labelsMoved = { 0 };
    if (!labelsIn.isEmpty()) {
      Map<String, Node> labelView = new HashMap<>();
      Map<String, double[]> d0 = measureLabels(s, d, labelsIn.keySet(), labelView);
      Map<String, int[]> o0 = new HashMap<>();
      // probe: GMF keeps edge label offsets in a frame aligned with the edge segment at the label's reference point
      // (rotated for vertical / right-to-left segments). Shift every offset by (+100, 0), see where it goes.
      domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: layout labels probe") {
        @Override
        protected void doExecute() {
          for (Map.Entry<String, Node> en : labelView.entrySet()) {
            org.eclipse.gmf.runtime.notation.Location l = (org.eclipse.gmf.runtime.notation.Location) en.getValue().getLayoutConstraint();
            o0.put(en.getKey(), new int[] { l.getX(), l.getY() });
            l.setX(l.getX() + 100);
          }
        }
      });
      Map<String, double[]> d1 = measureLabels(s, d, labelsIn.keySet(), new HashMap<>());
      domain.getCommandStack().execute(new RecordingCommand(domain, "puppet: layout labels") {
        @Override
        protected void doExecute() {
          for (Map.Entry<String, Object> en : labelsIn.entrySet()) {
            Node lv = labelView.get(en.getKey());
            double[] a = d0.get(en.getKey());
            double[] b = d1.get(en.getKey());
            if (lv == null || a == null || b == null) {
              unknown.add(en.getKey());
              continue;
            }
            Map<String, Object> r = (Map<String, Object>) en.getValue();
            double vx = b[0] - a[0], vy = b[1] - a[1];
            double len = Math.hypot(vx, vy);
            int[] o = o0.get(en.getKey());
            org.eclipse.gmf.runtime.notation.Location l = (org.eclipse.gmf.runtime.notation.Location) lv.getLayoutConstraint();
            if (len < 1) { // offset has no effect on this label: leave it
              l.setX(o[0]);
              l.setY(o[1]);
              continue;
            }
            // drawn = ref + M * offset with M = s * R(theta); invert on the requested delta
            double c = vx / len, sn = vy / len, k = 100.0 / len;
            double dx = num(r, "x", a[0]) - a[0], dy = num(r, "y", a[1]) - a[1];
            double ox = k * (c * dx + sn * dy), oy = k * (-sn * dx + c * dy);
            l.setX((int) Math.round(o[0] + ox));
            l.setY((int) Math.round(o[1] + oy));
            if (Math.round(ox) != 0 || Math.round(oy) != 0) {
              labelsMoved[0]++;
            }
          }
        }
      });
    }
    long ms = (System.nanoTime() - t0) / 1_000_000;
    return Json.obj("nodes", counts[0], "shifted", new ArrayList<>(shifted), "edges", counts[1], "portsSnapped", snapped[0], "labelsMoved", labelsMoved[0], "unknown", unknown, "ms", ms,
        "dirty", s.getStatus().toString(), "applied", Json.obj("edges", edgesOut), "interactions", Ui.drainEvents());
  }

  /**
   * Move end point {@code p} onto the face of {@code box} that looks at {@code next}, keeping it on the segment's line
   * (orthogonal routes: only the coordinate along the segment changes).
   */
  private static final double GROW_PAD = 12;

  /**
   * A box placed by hand (or by a drop / creation) must fit in its containers: grow them right and down, never
   * shrink or move them. Containers that size themselves (Bounds -1) are left to the figure. Inside the caller's
   * transaction, so it is part of the same operation.
   */
  private static void grow(java.util.Set<String> placed, Map<String, DDiagramElement> byUid, Map<String, double[]> target,
      java.util.Set<String> shifted) {
    for (String uid : placed) {
      DDiagramElement e = byUid.get(uid);
      if (e == null || "ownedBorderedNodes".equals(e.eContainingFeature().getName())) {
        continue;
      }
      double[] child = target.get(uid);
      for (EObject pe = e.eContainer(); pe instanceof DDiagramElement && child != null; pe = pe.eContainer()) {
        DDiagramElement p = (DDiagramElement) pe;
        double[] pr = target.get(p.getUid());
        Bounds pb = bounds(p);
        if (pr == null || pb == null) {
          break;
        }
        double[] old = pr.clone();
        pr = pr.clone();
        double needW = child[0] + child[2] + GROW_PAD - pr[0];
        double needH = child[1] + child[3] + GROW_PAD - pr[1];
        double dw = Math.max(0, needW - pr[2]);
        double dh = Math.max(0, needH - pr[3]);
        if (dw == 0 && dh == 0) {
          break;
        }
        if (pb.getWidth() > 0 && dw > 0) {
          pb.setWidth(pb.getWidth() + (int) Math.ceil(dw));
        }
        if (pb.getHeight() > 0 && dh > 0) {
          pb.setHeight(pb.getHeight() + (int) Math.ceil(dh));
        }
        pr[2] += dw;
        pr[3] += dh;
        target.put(p.getUid(), pr);
        // make room: siblings to the right of / below the grown box move along (keeps the picture's arrangement)
        double[] union = pr.clone();
        EObject container = p.eContainer();
        List<DDiagramElement> siblings = new ArrayList<>();
        if (container instanceof DDiagramElement) {
          for (EObject o : container.eContents()) {
            if (o instanceof DDiagramElement) {
              siblings.add((DDiagramElement) o);
            }
          }
        } else if (container instanceof DDiagram) {
          siblings.addAll(((DDiagram) container).getOwnedDiagramElements());
        }
        for (DDiagramElement sib : siblings) {
          double[] sr = target.get(sib.getUid());
          Bounds sb = bounds(sib);
          if (sib == p || sr == null || sb == null || sib instanceof org.eclipse.sirius.diagram.DEdge
              || "ownedBorderedNodes".equals(sib.eContainingFeature().getName())) {
            continue;
          }
          boolean right = dw > 0 && sr[0] >= old[0] + old[2] - 1 && sr[1] < old[1] + old[3] + dh && sr[1] + sr[3] > old[1];
          boolean below = dh > 0 && sr[1] >= old[1] + old[3] - 1 && sr[0] < old[0] + old[2] + dw && sr[0] + sr[2] > old[0];
          if (!right && !below) {
            continue;
          }
          double[] nr = sr.clone();
          if (right) {
            sb.setX(sb.getX() + (int) Math.ceil(dw));
            nr[0] += Math.ceil(dw);
          }
          if (below) {
            sb.setY(sb.getY() + (int) Math.ceil(dh));
            nr[1] += Math.ceil(dh);
          }
          target.put(sib.getUid(), nr);
          shifted.add(sib.getUid());
          union = new double[] { Math.min(union[0], nr[0]), Math.min(union[1], nr[1]),
              Math.max(union[0] + union[2], nr[0] + nr[2]) - Math.min(union[0], nr[0]),
              Math.max(union[1] + union[3], nr[1] + nr[3]) - Math.min(union[1], nr[1]) };
        }
        shifted.add(p.getUid());
        child = union; // the next container must hold the grown box and everything it pushed
      }
    }
  }

  private static Bounds bounds(DDiagramElement e) {
    View v = SiriusGMFHelper.getGmfView(e);
    return v instanceof Node && ((Node) v).getLayoutConstraint() instanceof Bounds ? (Bounds) ((Node) v).getLayoutConstraint()
        : null;
  }

  private static void clip(double[] p, double[] next, double[] box) {
    if (box == null) {
      return;
    }
    boolean horizontal = Math.abs(p[1] - next[1]) < 0.5;
    boolean vertical = Math.abs(p[0] - next[0]) < 0.5;
    if (horizontal && !vertical) {
      p[0] = next[0] < box[0] + box[2] / 2 ? box[0] : box[0] + box[2];
      if (next[0] > box[0] && next[0] < box[0] + box[2]) {
        p[0] = next[0];
      }
    } else if (vertical && !horizontal) {
      p[1] = next[1] < box[1] + box[3] / 2 ? box[1] : box[1] + box[3];
      if (next[1] > box[1] && next[1] < box[1] + box[3]) {
        p[1] = next[1];
      }
    }
  }

  private static IdentityAnchor anchor(Object existing, double[] owner, double[] p) {
    IdentityAnchor a = existing instanceof IdentityAnchor ? (IdentityAnchor) existing
        : NotationFactory.eINSTANCE.createIdentityAnchor();
    if (owner == null || owner[2] <= 0 || owner[3] <= 0) {
      a.setId("(0.5,0.5)");
      return a;
    }
    double fx = clamp((p[0] - owner[0]) / owner[2]);
    double fy = clamp((p[1] - owner[1]) / owner[3]);
    a.setId(String.format(Locale.ROOT, "(%s,%s)", fmt(fx), fmt(fy)));
    return a;
  }

  private static String fmt(double v) {
    String s = String.format(Locale.ROOT, "%.6f", v);
    s = s.replaceAll("0+$", "");
    return s.endsWith(".") ? s + "0" : s;
  }

  private static double clamp(double v) {
    return Math.max(0, Math.min(1, v));
  }

  private static double[] pt(Object o) {
    List<?> l = (List<?>) o;
    return new double[] { ((Number) l.get(0)).doubleValue(), ((Number) l.get(1)).doubleValue() };
  }

  private static double num(Map<String, Object> m, String k, double dflt) {
    Object v = m.get(k);
    return v instanceof Number ? ((Number) v).doubleValue() : dflt;
  }
}
