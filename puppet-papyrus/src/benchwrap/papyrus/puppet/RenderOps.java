// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0

package benchwrap.papyrus.puppet;

import java.io.ByteArrayOutputStream;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.BiFunction;

import org.eclipse.draw2d.Connection;
import org.eclipse.draw2d.IFigure;
import org.eclipse.draw2d.geometry.PointList;
import org.eclipse.draw2d.geometry.PrecisionRectangle;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.gef.LayerConstants;
import org.eclipse.gef.editparts.LayerManager;
import org.eclipse.gmf.runtime.diagram.core.listener.DiagramEventBroker;
import org.eclipse.gmf.runtime.diagram.ui.OffscreenEditPartFactory;
import org.eclipse.gmf.runtime.diagram.ui.editparts.AbstractBorderedShapeEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.DiagramEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IBorderItemEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.IGraphicalEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ShapeEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ConnectionEditPart;
import org.eclipse.gmf.runtime.diagram.ui.render.clipboard.DiagramSVGGenerator;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.papyrus.infra.gmfdiag.common.utils.DiagramUtils;
import org.eclipse.swt.graphics.Rectangle;
import org.eclipse.swt.widgets.Shell;
import org.eclipse.uml2.uml.NamedElement;

/**
 * SVG and hit-test map of a Papyrus GMF diagram, both from one offscreen edit-part tree built by GMF's public
 * {@link OffscreenEditPartFactory} (what {@code CopyToImageUtil} and Papyrus' "export all diagrams" use). The SVG comes
 * from {@link DiagramSVGGenerator} over the diagram's primary edit parts, clipped to
 * {@code calculateImageRectangle} (figures + 10px margin, printable-layer coordinates); the map gives every view's
 * figure in the same coordinates minus that rectangle's origin, i.e. in SVG user units.
 */
final class RenderOps {

  private RenderOps() {
  }

  static <T> T withEditParts(ModelService.Session s, Diagram d, BiFunction<DiagramEditPart, DiagramSVGGenerator, T> f) {
    Shell shell = new Shell();
    try {
      DiagramEditPart dep = OffscreenEditPartFactory.getInstance().createDiagramEditPart(d, shell);
      dep.getViewer().flush();
      dep.getFigure().validate();
      return f.apply(dep, new DiagramSVGGenerator(dep));
    } finally {
      shell.dispose();
      // offscreen edit parts register listeners with GMF's static broker; leaving them pins the model (see Capella
      // puppet, ModelService.close). The broker is per domain: only stop it when no editor shares this domain.
      if (s.editor == null) {
        DiagramEventBroker.stopListening(s.domain);
      }
    }
  }

  @SuppressWarnings("unchecked")
  static byte[] svg(String di, String uid) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    return withEditParts(s, d, (dep, gen) -> {
      List<IGraphicalEditPart> parts = dep.getPrimaryEditParts();
      Rectangle rect = gen.calculateImageRectangle(parts);
      gen.createSWTImageDescriptorForParts(parts, rect);
      ByteArrayOutputStream out = new ByteArrayOutputStream();
      gen.stream(out);
      return out.toByteArray();
    });
  }

  @SuppressWarnings("unchecked")
  static Object svgmap(String di, String uid) {
    ModelService.Session s = ModelService.session(di);
    Diagram d = ModelService.diagram(s, uid);
    return withEditParts(s, d, (dep, gen) -> {
      List<IGraphicalEditPart> parts = dep.getPrimaryEditParts();
      Rectangle rect = gen.calculateImageRectangle(parts);
      IFigure layer = parts.isEmpty() ? dep.getFigure()
          : LayerManager.Helper.find(parts.get(0)).getLayer(LayerConstants.PRINTABLE_LAYERS);
      List<Object> items = new ArrayList<>();
      for (Object o : dep.getViewer().getEditPartRegistry().entrySet()) {
        Map.Entry<?, ?> en = (Map.Entry<?, ?>) o;
        if (!(en.getKey() instanceof View) || !(en.getValue() instanceof IGraphicalEditPart)) {
          continue;
        }
        View v = (View) en.getKey();
        IGraphicalEditPart ep = (IGraphicalEditPart) en.getValue();
        boolean edge = ep instanceof ConnectionEditPart;
        // shapes and edges only: compartments and labels belong to their shape (as in the Capella map)
        if (!(ep instanceof ShapeEditPart) && !edge || v instanceof Diagram || !v.isVisible()) {
          continue;
        }
        if (ep.getFigure() == null || !ep.getFigure().isShowing()) {
          continue;
        }
        EObject sem = v.getElement();
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("uid", ModelService.id(v));
        m.put("semanticId", ModelService.id(sem));
        m.put("name", sem instanceof NamedElement ? ((NamedElement) sem).getName() : null);
        m.put("type", sem == null ? null : sem.eClass().getName());
        m.put("stereotypes", sem == null ? List.of() : ModelService.item(sem).get("stereotypes"));
        m.put("viewType", v.getType()); // Papyrus visual id, e.g. Class_Shape, Property_Shape, Association_Edge
        EObject pv = v.eContainer();
        while (pv instanceof View && !(pv instanceof Diagram) && !isShape(dep, (View) pv)) {
          pv = pv.eContainer();
        }
        m.put("parent", pv instanceof View && !(pv instanceof Diagram) ? ModelService.id(pv) : null);
        IFigure fig = ep.getFigure();
        if (edge) {
          PointList pl = ((Connection) fig).getPoints().getCopy();
          fig.translateToAbsolute(pl);
          layer.translateToRelative(pl);
          List<Object> pts = new ArrayList<>();
          for (int i = 0; i < pl.size(); i++) {
            pts.add(List.of(r2(pl.getPoint(i).preciseX() - rect.x), r2(pl.getPoint(i).preciseY() - rect.y)));
          }
          m.put("kind", "edge");
          View src = ((org.eclipse.gmf.runtime.notation.Edge) v).getSource();
          View tgt = ((org.eclipse.gmf.runtime.notation.Edge) v).getTarget();
          m.put("source", ModelService.id(src));
          m.put("target", ModelService.id(tgt));
          m.put("points", pts);
        } else {
          IFigure main = ep instanceof AbstractBorderedShapeEditPart && !(ep instanceof IBorderItemEditPart)
              ? ((AbstractBorderedShapeEditPart) ep).getMainFigure() : fig;
          PrecisionRectangle b = new PrecisionRectangle(main.getBounds());
          main.translateToAbsolute(b);
          layer.translateToRelative(b);
          m.put("kind", ep instanceof IBorderItemEditPart ? "port" : "node");
          m.put("box", List.of(r2(b.preciseX() - rect.x), r2(b.preciseY() - rect.y), r2(b.preciseWidth()),
              r2(b.preciseHeight())));
        }
        items.add(m);
      }
      return Json.obj("diagram", ModelService.describe(d), "context", ModelService.id(DiagramUtils.getOwner(d)), //
          "width", rect.width, "height", rect.height, "origin", List.of(rect.x, rect.y), "elements", items);
    });
  }

  private static boolean isShape(DiagramEditPart dep, View v) {
    Object ep = dep.getViewer().getEditPartRegistry().get(v);
    return ep instanceof ShapeEditPart;
  }

  private static double r2(double v) {
    return Math.round(v * 100) / 100.0;
  }
}
