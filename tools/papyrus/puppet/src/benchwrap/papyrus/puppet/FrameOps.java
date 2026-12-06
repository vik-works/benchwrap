// SPDX-FileCopyrightText: Copyright DB InfraGO AG and contributors
// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0
//
// The frame's creation in post() and kindFor() are adapted from DB InfraGO's EULYNX Papyrus plugin
// (https://github.com/dbinfrago/eulynx-papyrus-plugin, src/com/eulynx/papyrus/specification/frame/:
// DiagramFrameInserter.insertFrame, AddDiagramFrameHandler.guessKindPrefix; Apache-2.0), so a frame made here is the
// notation their plugin makes. Changed by vikworks: one file in the puppet's package with the /diagramFrame routes;
// default bounds around the drawn content; "sd" for sequence diagrams; an explicit title, kind, bounds and font set
// or the frame removed in one undo step.

package benchwrap.papyrus.puppet;

import java.util.List;
import java.util.Map;

import org.eclipse.emf.ecore.EAnnotation;
import org.eclipse.emf.ecore.EcoreFactory;
import org.eclipse.emf.transaction.RecordingCommand;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IGraphicalEditPart;
import org.eclipse.gmf.runtime.notation.Bounds;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.LayoutConstraint;
import org.eclipse.gmf.runtime.notation.NotationFactory;
import org.eclipse.gmf.runtime.notation.Shape;
import org.eclipse.gmf.runtime.notation.ShapeStyle;
import org.eclipse.gmf.runtime.notation.View;

import benchwrap.puppet.core.ChangeFeed;
import benchwrap.puppet.core.Json;
import benchwrap.puppet.core.Ui;

/**
 * {@code /diagramFrame}: a diagram's SysML frame ({@link DiagramFrameEditPart}), added, changed or removed. The
 * notation is what DB InfraGO's EULYNX plugin stores (its {@code DiagramFrameInserter}): a {@code Shape} of type
 * {@code PapyrusDiagramFrame} without element, with Bounds, a ShapeStyle and the kind annotation, first among the
 * diagram's children (behind the content, so the content stays clickable in a desktop editor). The explicit title is
 * an annotation of ours beside it.
 */
final class FrameOps {
  private FrameOps() {
  }

  /** The diagram's frame view (the first, should there be several), or null. */
  static Shape frame(Diagram d) {
    for (Object o : d.getPersistedChildren()) {
      if (o instanceof Shape && DiagramFrameEditPart.VISUAL_ID.equals(((Shape) o).getType())) {
        return (Shape) o;
      }
    }
    return null;
  }

  /** The kind prefix for a diagram: as the EULYNX plugin guesses it from the notation type. */
  static String kindFor(Diagram d) {
    switch (String.valueOf(d.getType())) {
      case "UseCase":
        return "uc";
      case "PapyrusUMLClassDiagram":
        return "bdd";
      case "CompositeStructure":
        return "ibd";
      case "PapyrusUMLStateMachineDiagram":
        return "stm";
      case "PapyrusUMLSequenceDiagram":
        return "sd";
      default:
        return "frame";
    }
  }

  /** {@code GET /diagramFrame?uid}: {@code {frame: {uid, title, kind, explicitTitle, bounds:[x,y,w,h]} | null}}. */
  static Object get(String di, String uid) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    return Json.obj("diagram", uid, "frame", describe(s, d, frame(d)));
  }

  /**
   * {@code POST /diagramFrame?uid} body {@code {title?, kind?, x?, y?, w?, h?, fontName?, fontHeight?, remove?}}: adds
   * the frame if the diagram has none (default bounds: around the content as drawn, 10 px off it), then sets what
   * is given; {@code title} null or "" goes back to the computed title, {@code remove: true} deletes the frame.
   * Coordinates absolute (the frame lies on the diagram, so they are its Bounds). One undo step.
   */
  @SuppressWarnings("unchecked")
  static Object post(String di, String uid, String body) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    Map<String, Object> in = (Map<String, Object>) Json.parse(body == null || body.isBlank() ? "{}" : body);
    long t0 = System.nanoTime();
    Shape existing = frame(d);
    boolean remove = Boolean.TRUE.equals(in.get("remove"));
    if (remove && existing == null) {
      return Json.obj("diagram", uid, "frame", null, "noop", true, "ms", 0, "interactions", Ui.drainEvents());
    }
    int[] around = existing == null && !remove ? contentBox(s, d) : null;
    String label = remove ? "Remove diagram frame" : existing == null ? "Add diagram frame" : "Edit diagram frame";
    Shape[] made = new Shape[1];
    RenderOps.withEditParts(s, d, (dep, gen) -> {
      s.stack().execute(new RecordingCommand(s.domain, label) {
        @Override
        protected void doExecute() {
          if (remove) {
            d.getPersistedChildren().remove(existing);
            return;
          }
          Shape f = existing;
          if (f == null) { // as the EULYNX plugin's DiagramFrameInserter makes it
            f = NotationFactory.eINSTANCE.createShape();
            f.setType(DiagramFrameEditPart.VISUAL_ID);
            f.setElement(null);
            Bounds b = NotationFactory.eINSTANCE.createBounds();
            b.setX(around[0]);
            b.setY(around[1]);
            b.setWidth(around[2]);
            b.setHeight(around[3]);
            f.setLayoutConstraint(b);
            f.getStyles().add(NotationFactory.eINSTANCE.createShapeStyle());
            setAnnotation(f, DiagramFrameEditPart.KIND_ANNOTATION_SOURCE, DiagramFrameEditPart.KIND_DETAIL_KEY,
                kindFor(d));
            d.getPersistedChildren().add(0, f); // behind the content
          }
          made[0] = f;
          LayoutConstraint lc = f.getLayoutConstraint();
          Bounds b = lc instanceof Bounds ? (Bounds) lc : NotationFactory.eINSTANCE.createBounds();
          if (in.get("x") instanceof Number) {
            b.setX((int) Math.round(((Number) in.get("x")).doubleValue()));
          }
          if (in.get("y") instanceof Number) {
            b.setY((int) Math.round(((Number) in.get("y")).doubleValue()));
          }
          if (in.get("w") instanceof Number) {
            b.setWidth((int) Math.round(((Number) in.get("w")).doubleValue()));
          }
          if (in.get("h") instanceof Number) {
            b.setHeight((int) Math.round(((Number) in.get("h")).doubleValue()));
          }
          if (lc != b) {
            f.setLayoutConstraint(b);
          }
          if (in.containsKey("kind")) {
            setAnnotation(f, DiagramFrameEditPart.KIND_ANNOTATION_SOURCE, DiagramFrameEditPart.KIND_DETAIL_KEY,
                (String) in.get("kind"));
          }
          if (in.containsKey("title")) {
            setAnnotation(f, DiagramFrameEditPart.TITLE_SOURCE, DiagramFrameEditPart.TITLE_KEY, (String) in.get("title"));
          }
          ShapeStyle st = (ShapeStyle) f.getStyle(org.eclipse.gmf.runtime.notation.NotationPackage.Literals.SHAPE_STYLE);
          if (st != null && in.get("fontName") instanceof String) {
            st.setFontName((String) in.get("fontName"));
          }
          if (st != null && in.get("fontHeight") instanceof Number) {
            st.setFontHeight(((Number) in.get("fontHeight")).intValue());
          }
        }
      });
      dep.getViewer().flush();
      return null;
    });
    ChangeFeed.annotate("summary", label + " of " + d.getName());
    return Json.obj("diagram", uid, "frame", remove ? null : describe(s, d, made[0]), "created", existing == null
        && !remove, "removed", remove, "ms", (System.nanoTime() - t0) / 1_000_000, "interactions", Ui.drainEvents());
  }

  /** Replace an annotation as a whole (so the edit part hears an eAnnotations change); empty value: remove it. */
  private static void setAnnotation(View v, String source, String key, String value) {
    EAnnotation old = v.getEAnnotation(source);
    if (old != null) {
      v.getEAnnotations().remove(old);
    }
    if (value != null && !value.isEmpty()) {
      EAnnotation a = EcoreFactory.eINSTANCE.createEAnnotation();
      a.setSource(source);
      a.getDetails().put(key, value);
      v.getEAnnotations().add(a);
    }
  }

  /** The content as drawn, 10 px around it (a new frame's default bounds); 20,20 300×200 for an empty diagram. */
  private static int[] contentBox(ModelService.Session s, Diagram d) {
    return RenderOps.withEditParts(s, d, (dep, gen) -> {
      org.eclipse.swt.graphics.Rectangle r = gen.calculateImageRectangle(dep.getPrimaryEditParts());
      if (dep.getPrimaryEditParts().isEmpty() || r.width <= 20 || r.height <= 20) {
        return new int[] { 20, 20, 300, 200 };
      }
      return new int[] { r.x, r.y, r.width, r.height }; // figures + GMF's 10 px margin
    });
  }

  private static Object describe(ModelService.Session s, Diagram d, Shape f) {
    if (f == null || f.eContainer() == null) {
      return null;
    }
    String title = DiagramFrameEditPart.title(f);
    List<Integer> box = RenderOps.withEditParts(s, d, (dep, gen) -> {
      Object ep = dep.getViewer().getEditPartRegistry().get(f);
      if (ep instanceof IGraphicalEditPart) {
        org.eclipse.draw2d.geometry.PrecisionRectangle b = RenderOps.absBox((IGraphicalEditPart) ep,
            RenderOps.layer(dep));
        return List.of((int) Math.round(b.preciseX()), (int) Math.round(b.preciseY()),
            (int) Math.round(b.preciseWidth()), (int) Math.round(b.preciseHeight()));
      }
      Bounds b = (Bounds) f.getLayoutConstraint();
      return List.of(b.getX(), b.getY(), b.getWidth(), b.getHeight());
    });
    return Json.obj("uid", ModelService.id(f), "title", title, "kind", DiagramFrameEditPart.kind(f),
        "explicitTitle", DiagramFrameEditPart.detail(f, DiagramFrameEditPart.TITLE_SOURCE,
            DiagramFrameEditPart.TITLE_KEY) != null, "bounds", box);
  }
}
