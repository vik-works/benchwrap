// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package modelspaces.capella.puppet;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.eclipse.draw2d.geometry.PointList;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.resource.Resource;
import org.eclipse.emf.ecore.util.EcoreUtil;
import org.eclipse.emf.ecore.xmi.XMLResource;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.emf.transaction.TransactionalEditingDomain;
import org.eclipse.gmf.runtime.diagram.core.services.ViewService;
import org.eclipse.gmf.runtime.notation.Bounds;
import org.eclipse.gmf.runtime.notation.DescriptionStyle;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.Edge;
import org.eclipse.gmf.runtime.notation.Node;
import org.eclipse.gmf.runtime.notation.NotationFactory;
import org.eclipse.gmf.runtime.notation.NotationPackage;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.sirius.business.api.session.Session;
import org.eclipse.sirius.diagram.DDiagram;
import org.eclipse.sirius.diagram.ui.business.api.view.SiriusGMFHelper;
import org.eclipse.sirius.diagram.ui.provider.DiagramUIPlugin;

import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;
import benchwrap.puppet.core.ChangeFeed;

/**
 * Notes and texts: pure GMF views on a diagram (no Sirius element, no semantic target), so they are edited on the
 * notation directly: text, place, size, delete, create. Addressed as {@code gmf:<xmi:id>} next to Sirius view uids.
 */
final class NoteOps {

  static final String PREFIX = "gmf:";
  private static final Set<String> SHAPES = Set.of("Note", "Text");

  private NoteOps() {
  }

  static String id(View v) {
    Resource r = v.eResource();
    String id = r instanceof XMLResource ? ((XMLResource) r).getID(v) : null;
    return id == null ? null : PREFIX + id;
  }

  static View view(Session s, DDiagram d, String uid) {
    if (uid == null || !uid.startsWith(PREFIX)) {
      throw new IllegalArgumentException("not a note: " + uid);
    }
    Diagram gmf = SiriusGMFHelper.getGmfDiagram(d);
    EObject o = gmf.eResource().getEObject(uid.substring(PREFIX.length()));
    if (!(o instanceof View) || ((View) o).getDiagram() != gmf) {
      throw new IllegalArgumentException("no note " + uid + " on this diagram");
    }
    return (View) o;
  }

  static boolean isNote(View v) {
    return v instanceof Node && SHAPES.contains(v.getType());
  }

  static String text(View v) {
    DescriptionStyle ds = (DescriptionStyle) v.getStyle(NotationPackage.Literals.DESCRIPTION_STYLE);
    return ds == null ? null : ds.getDescription();
  }

  /** Map entries for notes, texts and note attachments, in the coordinates of {@code svgmap} (origin ox, oy). */
  static List<Object> items(Map<View, LayoutOps.Geo> geo, double ox, double oy) {
    List<Object> out = new ArrayList<>();
    for (Map.Entry<View, LayoutOps.Geo> en : geo.entrySet()) {
      View v = en.getKey();
      LayoutOps.Geo g = en.getValue();
      if (isNote(v) && g.abs != null) {
        String t = text(v);
        String first = t == null ? "" : t.strip().split("\\R", 2)[0];
        out.add(Json.obj("uid", id(v), "name", first.length() > 60 ? first.substring(0, 60) + "…" : first, "text", t,
            "type", v.getType(), "kind", "note", "depth", 0, "parent", null, "box",
            List.of(r2(g.abs.preciseX() - ox), r2(g.abs.preciseY() - oy), r2(g.abs.preciseWidth()),
                r2(g.abs.preciseHeight()))));
      } else if (v instanceof Edge && "NoteAttachment".equals(v.getType()) && g.points != null) {
        PointList pl = g.points;
        List<Object> pts = new ArrayList<>();
        for (int i = 0; i < pl.size(); i++) {
          pts.add(List.of(r2(pl.getPoint(i).x - ox), r2(pl.getPoint(i).y - oy)));
        }
        Edge e = (Edge) v;
        out.add(Json.obj("uid", id(v), "name", "", "type", "NoteAttachment", "kind", "edge", "depth", 0, "points", pts,
            "source", e.getSource() == null ? null : id(e.getSource()), "target",
            e.getTarget() == null ? null : id(e.getTarget())));
      }
    }
    return out;
  }

  private static double r2(double v) {
    return Math.round(v * 100) / 100.0;
  }

  private static Object run(Session s, String label, Runnable r) {
    TransactionalEditingDomain domain = s.getTransactionalEditingDomain();
    domain.getCommandStack().execute(new RecordingCommand(domain, label) {
      @Override
      protected void doExecute() {
        r.run();
      }
    });
    DiagramOps.changes++;
    return Json.obj("ok", true, "interactions", Ui.drainEvents());
  }

  static Object setText(String aird, String rep, String uid, String text) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    View v = view(s, d, uid);
    Object r = run(s, "edit note", () -> {
      DescriptionStyle ds = (DescriptionStyle) v.getStyle(NotationPackage.Literals.DESCRIPTION_STYLE);
      if (ds == null) {
        ds = NotationFactory.eINSTANCE.createDescriptionStyle();
        v.getStyles().add(ds);
      }
      ds.setDescription(text);
    });
    ChangeFeed.annotate("summary", "Edit " + v.getType().toLowerCase() + " in diagram “" + d.getName() + "”");
    return r;
  }

  static Object delete(String aird, String rep, String uid) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    View v = view(s, d, uid);
    Object r = run(s, "delete note", () -> {
      for (Object e : new ArrayList<>(v.getSourceEdges())) {
        EcoreUtil.remove((EObject) e);
      }
      for (Object e : new ArrayList<>(v.getTargetEdges())) {
        EcoreUtil.remove((EObject) e);
      }
      EcoreUtil.remove(v);
    });
    ChangeFeed.annotate("summary", "Delete " + v.getType().toLowerCase() + " from diagram “" + d.getName() + "”");
    return r;
  }

  /** Move / resize to an absolute box; notes live at the top level, so their Bounds are relative to the diagram frame. */
  static Object move(String aird, String rep, String uid, double x, double y, Double w, Double h, String label) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    View v = view(s, d, uid);
    double[] frame = LayoutOps.withFigures(s, d, geo -> {
      LayoutOps.Geo g = geo.get(v);
      return g == null || g.frame == null ? new double[] { 0, 0 } : new double[] { g.frame.preciseX(), g.frame.preciseY() };
    });
    Object r = run(s, label, () -> {
      Node n = (Node) v;
      Bounds b = n.getLayoutConstraint() instanceof Bounds ? (Bounds) n.getLayoutConstraint() : null;
      if (b == null) {
        b = NotationFactory.eINSTANCE.createBounds();
        n.setLayoutConstraint(b);
      }
      b.setX((int) Math.round(x - frame[0]));
      b.setY((int) Math.round(y - frame[1]));
      if (w != null) {
        b.setWidth((int) Math.round(w));
      }
      if (h != null) {
        b.setHeight((int) Math.round(h));
      }
    });
    if (!label.startsWith("puppet:")) {
      ChangeFeed.annotate("summary", "Move " + v.getType().toLowerCase() + " in diagram “" + d.getName() + "”");
    }
    return r;
  }

  /** A new note at an absolute point (what the palette's Note tool does on the desktop). */
  static Object create(String aird, String rep, double x, double y, String text) {
    Session s = ModelService.session(aird);
    DDiagram d = DiagramOps.diagram(s, rep);
    Diagram gmf = SiriusGMFHelper.getGmfDiagram(d);
    View[] created = { null };
    run(s, "create note", () -> {
      Node n = ViewService.createNode(gmf, "Note", DiagramUIPlugin.DIAGRAM_PREFERENCES_HINT);
      DescriptionStyle ds = (DescriptionStyle) n.getStyle(NotationPackage.Literals.DESCRIPTION_STYLE);
      if (ds != null) {
        ds.setDescription(text == null ? "" : text);
      }
      Bounds b = NotationFactory.eINSTANCE.createBounds();
      b.setWidth(180);
      b.setHeight(70);
      n.setLayoutConstraint(b);
      created[0] = n;
    });
    if (created[0] == null) {
      throw new IllegalStateException("GMF did not create a note");
    }
    String uid = id(created[0]);
    move(aird, rep, uid, x, y, null, null, "puppet: place");
    ChangeFeed.annotate("summary", "Add note to diagram “" + d.getName() + "”");
    return Json.obj("uid", uid, "interactions", Ui.drainEvents());
  }
}
