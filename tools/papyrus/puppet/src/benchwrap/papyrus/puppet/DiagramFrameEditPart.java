// SPDX-FileCopyrightText: Copyright DB InfraGO AG and contributors
// SPDX-FileCopyrightText: 2026 vikworks UG (haftungsbeschränkt)
//
// SPDX-License-Identifier: Apache-2.0
//
// Adapted from DB InfraGO's EULYNX Papyrus plugin (https://github.com/dbinfrago/eulynx-papyrus-plugin,
// src/com/eulynx/papyrus/specification/frame/: DiagramFrameEditPart, DiagramFrameEditPartProvider,
// DiagramFrameFigure; Apache-2.0). Changed by vikworks: one file in the puppet's package; an explicit title
// (annotation benchwrap.papyrus.diagramFrame/title) before the computed one; the tab drawn as the EULYNX PDFs draw
// it (SysML's pentagon with the cut at its lower right, white, sized to the title as the SVG export measures it); the
// title painted by the figure instead of a draw2d Label (no ellipsis when SWT and AWT metrics differ).

package benchwrap.papyrus.puppet;

import org.eclipse.draw2d.ColorConstants;
import org.eclipse.draw2d.FigureUtilities;
import org.eclipse.draw2d.Graphics;
import org.eclipse.draw2d.geometry.Dimension;
import org.eclipse.draw2d.geometry.PointList;
import org.eclipse.draw2d.geometry.Rectangle;
import org.eclipse.emf.common.notify.Notification;
import org.eclipse.emf.common.util.EList;
import org.eclipse.emf.ecore.EAnnotation;
import org.eclipse.emf.ecore.EObject;
import org.eclipse.emf.ecore.EcorePackage;
import org.eclipse.gef.EditPolicy;
import org.eclipse.gef.editpolicies.AbstractEditPolicy;
import org.eclipse.gmf.runtime.diagram.core.listener.DiagramEventBroker;
import org.eclipse.gmf.runtime.diagram.core.listener.NotificationListener;
import org.eclipse.gmf.runtime.diagram.ui.editparts.ShapeNodeEditPart;
import org.eclipse.gmf.runtime.diagram.ui.editpolicies.EditPolicyRoles;
import org.eclipse.gmf.runtime.diagram.ui.editpolicies.ResizableShapeEditPolicy;
import org.eclipse.gmf.runtime.diagram.ui.editpolicies.ViewComponentEditPolicy;
import org.eclipse.gmf.runtime.diagram.ui.services.editpart.AbstractEditPartProvider;
import org.eclipse.gmf.runtime.gef.ui.figures.DefaultSizeNodeFigure;
import org.eclipse.gmf.runtime.gef.ui.figures.NodeFigure;
import org.eclipse.gmf.runtime.notation.Diagram;
import org.eclipse.gmf.runtime.notation.View;
import org.eclipse.swt.graphics.Font;
import org.eclipse.uml2.uml.Stereotype;

/**
 * A SysML diagram frame: a rectangle with a name tab in its upper left corner ({@code stm [State Machine] …}), a
 * notation-only node (no model element) of DB InfraGO's EULYNX Papyrus plugin, with the same notation: a
 * {@code Shape} of type {@value #VISUAL_ID}, element null, Bounds, a ShapeStyle, and the kind prefix in an EAnnotation
 * ({@value #KIND_ANNOTATION_SOURCE} / {@value #KIND_DETAIL_KEY}). So a frame made here shows in a desktop Papyrus with
 * their plugin (which titles it {@code <kind> [<owner type>] <diagram name>}), and theirs show here.
 *
 * <p>The title: the explicit one ({@value #TITLE_SOURCE} / {@value #TITLE_KEY}, written by {@code /diagramFrame}), else
 * computed as their plugin computes it. Registered through {@link Provider} (plugin.xml, priority Highest; with their
 * plugin in the same runtime both claim the type and GMF picks one).
 */
public class DiagramFrameEditPart extends ShapeNodeEditPart {

  /** Notation View#getType() of a frame (theirs). */
  public static final String VISUAL_ID = "PapyrusDiagramFrame";
  /** EAnnotation with the kind prefix ("stm", "bdd", …); theirs, the name kept from their first release. */
  public static final String KIND_ANNOTATION_SOURCE = "com.eulynx.papyrus.statemachine.labels.frameKind";
  public static final String KIND_DETAIL_KEY = "kind";
  /** EAnnotation with an explicit title (ours; their plugin ignores it and shows the computed title). */
  public static final String TITLE_SOURCE = "benchwrap.papyrus.diagramFrame";
  public static final String TITLE_KEY = "title";

  private final NotificationListener diagramNameListener = n -> refreshTitle();
  private Diagram listenedDiagram;

  public DiagramFrameEditPart(View view) {
    super(view);
  }

  @Override
  protected NodeFigure createNodeFigure() {
    return new Figure(200, 150);
  }

  public Figure getPrimaryShape() {
    return (Figure) getFigure();
  }

  @Override
  protected void createDefaultEditPolicies() {
    super.createDefaultEditPolicies();
    // no model element: nothing semantic to edit, deleted as a view (like GMF's notes)
    installEditPolicy(EditPolicyRoles.SEMANTIC_ROLE, new AbstractEditPolicy() {
    });
    installEditPolicy(EditPolicy.COMPONENT_ROLE, new ViewComponentEditPolicy());
    installEditPolicy(EditPolicy.PRIMARY_DRAG_ROLE, new ResizableShapeEditPolicy());
    // a decoration, not a container (else containment logic may keep it from shrinking)
    removeEditPolicy(EditPolicy.CONTAINER_ROLE);
  }

  @Override
  public void activate() {
    super.activate();
    // the computed title depends on the diagram's name and owner, not on this view's (absent) element
    Diagram diagram = ((View) getModel()).getDiagram();
    if (diagram != null) {
      listenedDiagram = diagram;
      DiagramEventBroker.getInstance(getEditingDomain()).addNotificationListener(diagram, diagramNameListener);
    }
    refreshTitle();
  }

  @Override
  public void deactivate() {
    if (listenedDiagram != null) {
      DiagramEventBroker.getInstance(getEditingDomain()).removeNotificationListener(listenedDiagram,
          diagramNameListener);
      listenedDiagram = null;
    }
    super.deactivate();
  }

  /** The kind and title annotations are replaced as a whole (FrameOps): eAnnotations events on the view. */
  @Override
  protected void handleNotificationEvent(Notification n) {
    super.handleNotificationEvent(n);
    if (n.getFeature() == EcorePackage.Literals.EMODEL_ELEMENT__EANNOTATIONS) {
      refreshTitle();
    }
  }

  @Override
  protected void refreshFont() {
    super.refreshFont();
    getPrimaryShape().revalidate();
  }

  private void refreshTitle() {
    getPrimaryShape().setTitle(title((View) getModel()));
  }

  /** The title a frame view shows: the explicit one, else {@code <kind> [<owner type>] <diagram name>}. */
  static String title(View frame) {
    String explicit = detail(frame, TITLE_SOURCE, TITLE_KEY);
    if (explicit != null && !explicit.isEmpty()) {
      return explicit;
    }
    Diagram diagram = frame.getDiagram();
    String name = diagram != null ? diagram.getName() : null;
    if (name == null || name.isEmpty()) {
      name = "(unnamed)";
    }
    StringBuilder text = new StringBuilder(kind(frame)).append(' ');
    EObject element = diagram != null ? diagram.getElement() : null;
    if (element != null) {
      text.append('[').append(elementTypeLabel(element)).append("] ");
    }
    return text.append(name).toString();
  }

  /** The kind prefix of a frame view ("frame" when none is stored). */
  static String kind(View frame) {
    String k = detail(frame, KIND_ANNOTATION_SOURCE, KIND_DETAIL_KEY);
    return k == null || k.isEmpty() ? "frame" : k;
  }

  static String detail(View v, String source, String key) {
    EAnnotation a = v.getEAnnotation(source);
    return a == null ? null : a.getDetails().get(key);
  }

  /** "Block" or "ConstraintBlock" when the owner has that SysML stereotype, else its UML metaclass (theirs). */
  private static String elementTypeLabel(EObject element) {
    if (element instanceof org.eclipse.uml2.uml.Element) {
      EList<Stereotype> stereotypes = ((org.eclipse.uml2.uml.Element) element).getAppliedStereotypes();
      for (Stereotype st : stereotypes) {
        if ("Block".equals(st.getName()) || "ConstraintBlock".equals(st.getName())) {
          return st.getName();
        }
      }
    }
    return element.eClass().getName();
  }

  /**
   * The frame's figure: its border, and the name tab (white, the title inside, the lower right corner cut) in the
   * upper left. The body is not filled: the frame lies behind the diagram's content.
   */
  public static class Figure extends DefaultSizeNodeFigure {
    static final int PAD_H = 4;
    static final int PAD_V = 3;
    static final int CUT = 4;
    private String title = "";

    public Figure(int w, int h) {
      super(w, h);
      setOpaque(false);
    }

    void setTitle(String t) {
      title = t == null ? "" : t;
      repaint();
    }

    String getTitle() {
      return title;
    }

    @Override
    public Dimension getMinimumSize(int wHint, int hHint) {
      return new Dimension(40, 30); // nothing inside constrains a shrink
    }

    /** The tab's size: the title as the SVG export measures it (AWT), at least as SWT measures it, plus padding. */
    Dimension tab() {
      Font f = getFont();
      if (f == null || title.isEmpty()) {
        return new Dimension(0, 0);
      }
      double w = Math.max(ColouredLabel.width(title, f), FigureUtilities.getTextWidth(title, f));
      int h = FigureUtilities.getFontMetrics(f).getHeight();
      return new Dimension((int) Math.ceil(w) + 2 * PAD_H + CUT / 2, h + 2 * PAD_V);
    }

    @Override
    protected void paintFigure(Graphics g) {
      Rectangle r = getBounds().getCopy();
      r.width -= 1;
      r.height -= 1;
      g.setLineWidth(1);
      g.drawRectangle(r);
      Dimension t = tab();
      if (t.width == 0) {
        return;
      }
      int tw = Math.min(t.width, r.width);
      int th = Math.min(t.height, r.height);
      int cut = Math.min(CUT, Math.min(tw, th));
      PointList p = new PointList();
      p.addPoint(r.x, r.y);
      p.addPoint(r.x + tw, r.y);
      p.addPoint(r.x + tw, r.y + th - cut);
      p.addPoint(r.x + tw - cut, r.y + th);
      p.addPoint(r.x, r.y + th);
      g.setBackgroundColor(ColorConstants.white);
      g.fillPolygon(p);
      g.drawPolygon(p);
      g.setFont(getFont());
      g.drawText(title, r.x + PAD_H, r.y + PAD_V);
    }
  }

  /** Supplies {@link DiagramFrameEditPart} for every node of type {@value #VISUAL_ID} (plugin.xml). */
  public static class Provider extends AbstractEditPartProvider {
    @Override
    @SuppressWarnings("rawtypes")
    protected Class getNodeEditPartClass(View view) {
      return VISUAL_ID.equals(view.getType()) ? DiagramFrameEditPart.class : null;
    }
  }
}
